# -*- coding: utf-8 -*-
"""身份解析：把直播间里的 User 变成"能在人群里认出来的人"。

实测结论（docs/live-identity-findings.md）：

    普通房间   uid 真实 + sec_uid 真实 + 昵称未脱敏  →  sec_uid 查主页闭环
    神秘人房间 uid=111111 + sec_uid 空 + 昵称「小***」 →  webcast_uid 就是匿名身份证

所以这里做三件事：
    1. normalize_user：统一字段，算 viewer_key（u:/w:/s:/n: 前缀），识别脱敏
    2. IdentityResolver：sec_uid → 主页资料（限速 + 缓存 + 失败退避）
    3. parse_*_rank：把榜单接口的 user 变成 viewer，补消费等级/粉丝团/榜单名次
"""
import heapq
import json
import queue
import threading
import time

from utils.user_util import (  # noqa: E402
    ANON_UID, display_name, fan_club_level, honor_level, is_masked_user,
    short_key, viewer_key,
)

# 榜单/主页请求的默认限速：抖音接口对高频请求敏感，这里保守一点。
# 实测：被 bdturing 人机验证挡过一次之后，保守参数更稳（1.2s/次，30 次/分）。
DEFAULT_MIN_INTERVAL = 1.2
DEFAULT_PER_MINUTE = 30
FAIL_RETRY_SECONDS = 1800
RISK_COOLDOWN = 600        # 撞上人机验证后静默 10 分钟

is_masked = is_masked_user


def _s(val):
    return (val if isinstance(val, str) else str(val or "")).strip()


def normalize_user(user, ts=None):
    """把 dy_live 的 _user_info 输出整理成落库/推流用的观众记录。"""
    user = user or {}
    ts = int(ts or time.time())
    uid = _s(user.get("uid"))
    masked = is_masked(user)
    return {
        "viewer_key": viewer_key(user),
        "uid": "" if (masked or uid in ("0", ANON_UID)) else uid,
        "sec_uid": _s(user.get("sec_uid")),
        "webcast_uid": _s(user.get("webcast_uid")),
        "nickname": _s(user.get("nickname")),
        "display_name": display_name(user),
        "masked": masked,
        "honor_level": honor_level(user),
        "fan_club_level": fan_club_level(user),
        "pay_grade_level": int(user.get("pay_grade_level") or 0),
        "real_nickname": "",
        "identity_source": "",
        "follower_count": -1,
        "signature": "",
        "note": "",
        "first_seen": ts,
        "last_seen": ts,
    }


def platform_rank_to_viewer(row):
    """把 WS 榜单（RoomRank）里的一行转成观众记录。

    row 来自 dy_live.wire.decode_room_rank：
        {uid, nickname, sec_uid, webcast_uid, score, rank, fan_club, honor_level, avatar}
    """
    base = {
        "uid": str(row.get("uid") or ""),
        "nickname": row.get("nickname") or "",
        "desensitized_nickname": row.get("nickname") or "",
        "sec_uid": row.get("sec_uid") or "",
        "webcast_uid": row.get("webcast_uid") or "",
        "is_anonymous": bool(row.get("is_anonymous")),
        "mystery_man": int(row.get("mystery_man") or 0),
        "badges": [],
        "honor_level": int(row.get("honor_level") or 0),
    }
    viewer = normalize_user(base)
    viewer["fan_club_level"] = max(int(viewer.get("fan_club_level") or 0),
                                   int(row.get("fan_club") or 0))
    viewer["honor_level"] = max(int(viewer.get("honor_level") or 0),
                                int(row.get("honor_level") or 0))
    if row.get("avatar"):
        viewer["avatar"] = row["avatar"]
    return viewer


# ---------------- 榜单解析 ----------------
def _pay_grade_level(user):
    pg = user.get("pay_grade") or {}
    return int(pg.get("level") or 0)


def _fan_club_from_rank(user):
    club = user.get("fans_club") or {}
    data = club.get("data") if isinstance(club.get("data"), dict) else club
    try:
        return int((data or {}).get("level") or 0)
    except Exception:
        return 0


def _badge_honor(user):
    """榜单 user 的 badge_image_list 结构与事件里的不同（可能是对象/列表混合）。"""
    best = 0
    badges = user.get("badge_image_list") or []
    if isinstance(badges, dict):
        badges = [badges]
    for badge in badges:
        if not isinstance(badge, dict):
            continue
        text = json.dumps(badge, ensure_ascii=False)
        if "荣誉" in text:
            content = badge.get("content") or badge
            try:
                best = max(best, int(content.get("level") or 0))
            except Exception:
                pass
    return best




def _avatar_url(user):
    """取头像 URL（榜单返回 avatar_thumb.url_list[0]，匿名用户是 mosaic 马赛克图）。"""
    for key in ("avatar_thumb", "avatar_medium", "avatar_larger"):
        node = user.get(key) if isinstance(user, dict) else None
        if isinstance(node, dict):
            urls = node.get("url_list") or []
            if urls:
                return str(urls[0])
    return ""



def _fans_club(user):
    """粉丝团信息：{club_name, level}；没有返回空。"""
    node = user.get("fans_club") if isinstance(user, dict) else None
    inner = (node or {}).get("data") if isinstance(node, dict) else None
    if isinstance(inner, dict):
        return {"club_name": str(inner.get("club_name") or "")[:20],
                "club_level": int(inner.get("level") or 0)}
    return {"club_name": "", "club_level": 0}


def parse_audience_list(payload):
    """REST /webcast/ranklist/audience/ → **当前在线观众列表**。

    实测（2026-12-02）：页面显示"14在线观众"时，这个接口正好返回 14 条，
    rank 顺序、昵称、等级（pay_grade.level = 用户等级 24/24/19）与页面
    "在线观众"面板完全一致。所以它不是贡献榜，是**在线名单**：
        data.ranks[].user.{id,id_str,nickname,sec_uid,webcast_uid,pay_grade.level}
        data.ranks[].rank = 在线排序

    注意：它的 score 恒为 0/1，不是贡献值（贡献值看 RoomRankMessage）。
    """
    out = []
    data = (payload or {}).get("data") or {}
    for row in (data.get("ranks") or []):
        user = row.get("user") or {}
        if not isinstance(user, dict):
            continue
        uid = _s(user.get("id_str") or user.get("id"))
        if uid == "0":
            uid = ""
        item = {
            "uid": "" if uid == ANON_UID else uid,
            "sec_uid": _s(user.get("sec_uid")),
            "webcast_uid": _s(user.get("webcast_uid")),
            "avatar": _avatar_url(user),
            "club_name": (_fans_club(user) or {}).get("club_name", ""),
            "club_level": (_fans_club(user) or {}).get("club_level", 0),
            "nickname": _s(user.get("nickname")),
            "masked": uid == ANON_UID,
            "pay_grade_level": _pay_grade_level(user),
            "fan_club_level": _fan_club_from_rank(user),
            "honor_level": _badge_honor(user),
            "rank_no": int(row.get("rank") or 0),
            "source": "audience",
        }
        if not (item["uid"] or item["webcast_uid"] or item["sec_uid"] or item["nickname"]):
            continue
        item["viewer_key"] = viewer_key(item)
        out.append(item)
    return out


def parse_contribution_rank(payload):
    """兼容旧名字：这个接口其实是在线观众列表，别再拿它的 score 当贡献值。"""
    return parse_audience_list(payload)


def parse_paygrade_seats(payload):
    """REST /webcast/ranklist/paygrade_seats/ → 平台"1000贡献用户 / 高等级用户"两个 tab。

    seats_type=2 → 1000贡献用户：每个 seat 带 score / rank
    seats_type=1 → 高等级用户：stalls 是等级区间（51级及以上观众 / 41级到50级观众…）

    返回 {"rows": [...], "groups": [{"desc","count","audience_num"}]}
    """
    data = (payload or {}).get("data") or {}
    rows, groups = [], []
    seq = 0
    for stall in (data.get("stalls") or []):
        seats = stall.get("seats") or []
        groups.append({
            "desc": _s(stall.get("stall_desc")),
            "count": len(seats),
            "audience_num": int(stall.get("stall_audience_num") or 0),
        })
        for seat in seats:
            info = seat.get("user_info") or {}
            if not isinstance(info, dict):
                continue
            seq += 1
            uid = _s(info.get("user_id"))
            if uid == "0":
                uid = ""
            item = {
                "uid": "" if uid == ANON_UID else uid,
                "sec_uid": "",
                "webcast_uid": "",
                "nickname": _s(info.get("nick_name")),
                "masked": uid == ANON_UID,
                "pay_grade_level": int(info.get("level") or 0),
                "fan_club_level": 0,
                "honor_level": 0,
                "rank_no": int(seat.get("rank") or seq),
                "rank_score": int(seat.get("score") or 0),
                "source": "paygrade_seats",
            }
            if not (item["uid"] or item["nickname"]):
                continue
            item["viewer_key"] = viewer_key(item)
            rows.append(item)
    return {"rows": rows, "groups": groups}


def parse_thousand_ticket(payload):
    """千票榜（1000 贡献用户）→ viewer 列表。

    实测字段：data.stalls[].seats[].user_info.{user_id,nick_name,level,Avatar}
    """
    out = []
    data = (payload or {}).get("data") or {}
    rank_no = 0
    for stall in (data.get("stalls") or []):
        for seat in (stall.get("seats") or []):
            info = seat.get("user_info") or {}
            if not isinstance(info, dict):
                continue
            rank_no += 1
            uid = _s(info.get("user_id"))
            if uid == "0":
                uid = ""
            item = {
                "uid": "" if uid == ANON_UID else uid,
                "sec_uid": "",
                "webcast_uid": "",
                "nickname": _s(info.get("nick_name")),
                "masked": uid == ANON_UID,
                "pay_grade_level": int(info.get("level") or 0),
                "fan_club_level": 0,
                "honor_level": 0,
                "rank_score": 0,
                "rank_no": rank_no,
                "source": "rank_seats",
            }
            if not item["uid"] and not item["nickname"]:
                continue
            item["viewer_key"] = viewer_key(item)
            out.append(item)
    return out


# ---------------- 主页解析器 ----------------
def profile_to_identity(profile):
    """get_user_info 的 user → identity 补丁。"""
    profile = profile or {}
    return {
        "real_nickname": _s(profile.get("nickname"))[:60],
        "follower_count": int(profile.get("follower_count") or -1),
        "signature": (_s(profile.get("signature")) or "")[:200],
        "uid": _s(profile.get("uid")),
        "sec_uid": _s(profile.get("sec_uid")),
        "aweme_count": int(profile.get("aweme_count") or 0),
        "unique_id": _s(profile.get("unique_id") or profile.get("short_id")),
        "avatar": ((profile.get("avatar_thumb") or {}).get("url_list") or [""])[0]
        if isinstance(profile.get("avatar_thumb"), dict) else "",
    }


class IdentityResolver:
    """后台线程：给 sec_uid 补齐主页资料，结果写库并回调给前端。

    限速策略：
        * 相邻请求至少 min_interval 秒
        * 每分钟最多 per_minute 个
        * 失败的人 30 分钟内不再重试
    """

    def __init__(self, store, auth_getter, on_identity=None, on_risk=None,
                 min_interval=DEFAULT_MIN_INTERVAL, per_minute=DEFAULT_PER_MINUTE):
        self.store = store
        self.auth_getter = auth_getter      # 可调用对象，返回当前 Auth（可能为 None）
        self.on_identity = on_identity      # callable(viewer_key, identity dict)
        self.on_risk = on_risk              # callable(message)：撞人机验证时通知前端
        self.min_interval = min_interval
        self.per_minute = per_minute
        self.blocked_until = 0.0            # 撞风控后的静默期
        self.blocked_reason = ""
        self.profile_blocked_until = 0.0    # 主页接口单独被挡时，只用作品列表
        self._q = queue.Queue()
        self._heap = []                     # 高优先级队列：(priority, seq, key, sec)
        self._heap_seq = 0
        self._queued = set()
        self._failed = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._last_request = 0.0
        self._window = []                   # 最近一分钟的请求时间戳
        self.stats = {"queued": 0, "ok": 0, "fail": 0, "skipped": 0}

    # ---------- 入队 ----------
    def _blocked(self):
        return time.time() < self.blocked_until

    def _note_risk(self, exc):
        """撞上人机验证：静默 10 分钟，别再往里撞，免得风控升级。"""
        if self._blocked():
            return
        self.blocked_until = time.time() + RISK_COOLDOWN
        self.blocked_reason = (
            "抖音要求人机验证（bdturing slide），身份查询已暂停 10 分钟。"
            "请在已登录的浏览器里打开任意用户主页完成验证，然后点「重新解析」。")
        print(f"[identity] 触发风控，暂停解析 10 分钟：{str(exc)[:120]}")
        if self.on_risk:
            try:
                self.on_risk(self.blocked_reason)
            except Exception:
                pass

    def consider(self, viewer, priority=3):
        """把一个人排进解析队列。

        priority 越小越先解析（实测需求：正在看的这场直播最重要）：
            0 = 当前场次的 1000贡献用户 / 高等级用户
            1 = 当前场次的在线观众列表
            2 = 当前场次的弹幕/礼物/关注用户
            3 = 历史回填（其它场次，闲时才做）
        """
        if not viewer or self._blocked():
            return
        key = viewer.get("viewer_key")
        sec = viewer.get("sec_uid")
        # 关键：匿名房间里平台偶尔会下发 sec_uid（实测 19:05 那一批），
        # 这种「昵称脱敏但有 sec_uid」的人必须照常解析，否则就永远认不出来。
        if not key or not sec:
            return
        # 低优先队列积压太多时先丢旧的（通常都是历史回填），别让当前直播间排到几百人后面
        if self._q.qsize() >= 800:
            self._trim_low(400)
        with self._lock:
            if key in self._queued:
                return
            failed_at = self._failed.get(key, 0)
            if failed_at and time.time() - failed_at < FAIL_RETRY_SECONDS:
                return
            self._queued.add(key)
            if priority < 3:
                self._heap_seq += 1
                heapq.heappush(self._heap, (priority, self._heap_seq, key, sec))
                self._q.put(None)          # 唤醒工作线程
            else:
                self._q.put((key, sec))
        self.stats["queued"] += 1
        self._ensure_thread()

    def _pop_high(self):
        with self._lock:
            if self._heap:
                _, _, key, sec = heapq.heappop(self._heap)
                return key, sec
        return None

    def _trim_low(self, count):
        """只丢低优先队列里的旧任务，保住当前直播间的排队位置。"""
        dropped = 0
        while dropped < count:
            try:
                item = self._q.get_nowait()
            except queue.Empty:
                break
            if item is None:
                continue
            with self._lock:
                self._queued.discard(item[0])
            dropped += 1
        if dropped:
            print(f"[identity] 丢掉 {dropped} 个旧的低优先任务（给当前直播间让位）")
        return dropped

    def clear_queue(self):
        """停止监听时清掉积压：下一场不用替上一场的人排队。"""
        dropped = 0
        while True:
            try:
                item = self._q.get_nowait()
                if item is not None:
                    dropped += 1
            except queue.Empty:
                break
        with self._lock:
            dropped += len(self._heap)
            self._heap = []
            self._queued.clear()
        if dropped:
            print(f"[identity] 清掉 {dropped} 个待解析（换场次）")
        return dropped

    def _ensure_thread(self):
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._loop, daemon=True, name="pulse-identity")
        self._thread.start()

    def _rate_limit(self):
        now = time.time()
        wait = self.min_interval - (now - self._last_request)
        if wait > 0:
            time.sleep(wait)
            now = time.time()
        with self._lock:
            self._window = [t for t in self._window if now - t < 60]
            if len(self._window) >= self.per_minute:
                sleep_for = 60 - (now - self._window[0]) + 0.2
            else:
                sleep_for = 0
        if sleep_for > 0:
            time.sleep(sleep_for)
        self._last_request = time.time()
        with self._lock:
            self._window.append(self._last_request)

    def _loop(self):
        while not self._stop.is_set():
            item = self._pop_high()
            if item is None:
                try:
                    item = self._q.get(timeout=1.0)
                except queue.Empty:
                    continue
                if item is None:          # 唤醒哨兵
                    continue
            key, sec = item
            try:
                if self._blocked():
                    # 风控静默期：不要继续撞接口，等冷却或人工过验证
                    continue
                if self._already_resolved(key):
                    self.stats["skipped"] += 1
                    continue
                self._rate_limit()
                identity = self.fetch_profile(sec)
                if identity:
                    self.store.set_identity(key, real_nickname=identity["real_nickname"],
                                            source="profile", uid=identity.get("uid", ""),
                                            sec_uid=identity.get("sec_uid", ""),
                                            profile=identity)
                    self.stats["ok"] += 1
                    if self.on_identity:
                        try:
                            self.on_identity(key, identity)
                        except Exception:
                            pass
                else:
                    self._failed[key] = time.time()
                    self.stats["fail"] += 1
            except Exception as exc:  # noqa: BLE001
                self._failed[key] = time.time()
                self.stats["fail"] += 1
                print(f"[identity] {key} 解析失败: {type(exc).__name__}: {str(exc)[:120]}")
            finally:
                with self._lock:
                    self._queued.discard(key)

    def _already_resolved(self, key):
        try:
            row = self.store.viewer(key)
        except Exception:
            return False
        return bool(row and row.get("identity_source") == "profile" and row.get("real_nickname"))

    def fetch_profile(self, sec_uid):
        """sec_uid → 主页资料。

        实测（2026-12-03）：`/aweme/v1/web/user/profile/other/` 被 bdturing 人机验证
        挡住时，**用户作品列表接口没被挡**，`aweme_list[].author` 里有真实昵称。
        所以顺序反过来：先查作品列表（便宜且没被挡），拿不到再走主页接口；
        主页接口单独被挡时只暂停它 30 分钟，不影响作品列表这条路继续认人。
        """
        auth = self.auth_getter() if callable(self.auth_getter) else self.auth_getter
        if auth is None:
            return None
        from dy_apis.douyin_api import DouyinAPI
        url = "https://www.douyin.com/user/" + sec_uid

        # 1) 作品列表里的 author（实测更宽松）
        try:
            works = DouyinAPI.get_user_work_info(auth, url, max_cursor="0") or {}
            items = works.get("aweme_list") or []
            author = (items[0].get("author") or {}) if items else {}
            if author.get("nickname"):
                profile = dict(author)
                profile["sec_uid"] = author.get("sec_uid") or sec_uid
                return profile_to_identity(profile)
        except Exception as exc:  # noqa: BLE001
            text = str(exc)
            if "人机验证" in text or "bdturing" in text.lower():
                self._note_risk(exc)
                raise
            # 其它错误（没作品/私密）继续走主页接口

        # 2) 主页接口（可能单独被 bdturing 挡，挡住就冷却 30 分钟）
        if time.time() < getattr(self, "profile_blocked_until", 0.0):
            return None
        try:
            res = DouyinAPI.get_user_info(auth, url) or {}
            user = res.get("user") or {}
            if not user.get("nickname"):
                return None
            return profile_to_identity(user)
        except Exception as exc:  # noqa: BLE001
            text = str(exc)
            if "人机验证" in text or "bdturing" in text.lower():
                self.profile_blocked_until = time.time() + 1800
                print(f"[identity] 主页接口被人机验证挡了，改为只用作品列表 30 分钟：{text[:80]}")
            raise

    def resolve_now(self, viewer_key_, sec_uid=None):
        """同步解析一个人（前端「重新解析」按钮 / 手工触发）。"""
        if not sec_uid:
            row = self.store.viewer(viewer_key_) or {}
            sec_uid = row.get("sec_uid") or ""
        if not sec_uid:
            return {"ok": False, "reason": "这个人没有 sec_uid，无法查主页（匿名用户需后台标注）"}
        if self._blocked():
            return {"ok": False, "reason": self.blocked_reason or "风控静默期，稍后再试"}
        self._rate_limit()          # 人工点开身份卡也会查主页，同样要排队，别把接口打爆
        try:
            identity = self.fetch_profile(sec_uid)
        except Exception as exc:  # noqa: BLE001
            if self._blocked():
                return {"ok": False, "reason": self.blocked_reason}
            return {"ok": False, "reason": f"查主页失败：{type(exc).__name__}: {str(exc)[:80]}"}
        if not identity:
            return {"ok": False, "reason": "主页接口没返回昵称（可能被封/已注销）"}
        self.store.set_identity(viewer_key_, real_nickname=identity["real_nickname"],
                                source="profile", uid=identity.get("uid", ""),
                                sec_uid=identity.get("sec_uid", ""), profile=identity)
        if self.on_identity:
            try:
                self.on_identity(viewer_key_, identity)
            except Exception:
                pass
        return {"ok": True, "identity": identity}

    def stats_payload(self):
        """给排查用的快照：队列、线程、失败缓存。"""
        thread = self._thread
        return {
            "queued_total": self.stats["queued"],
            "resolved": self.stats["ok"],
            "failed": self.stats["fail"],
            "skipped": self.stats["skipped"],
            "queue_size": self._q.qsize(),
            "high_queue": len(self._heap),
            "worker_alive": bool(thread and thread.is_alive()),
            "failed_cache": len(self._failed),
            "window": len(self._window),
            "min_interval": self.min_interval,
            "per_minute": self.per_minute,
            "blocked_seconds": max(0, int(self.blocked_until - time.time())),
            "blocked_reason": self.blocked_reason,
        }

    def stop(self):
        self._stop.set()
