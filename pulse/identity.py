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
import json
import queue
import threading
import time

from utils.user_util import (  # noqa: E402
    ANON_UID, display_name, fan_club_level, honor_level, is_masked_user,
    short_key, viewer_key,
)

# 榜单/主页请求的默认限速：抖音接口对高频请求敏感，这里保守一点。
DEFAULT_MIN_INTERVAL = 0.8
DEFAULT_PER_MINUTE = 60
FAIL_RETRY_SECONDS = 1800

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

    def __init__(self, store, auth_getter, on_identity=None,
                 min_interval=DEFAULT_MIN_INTERVAL, per_minute=DEFAULT_PER_MINUTE):
        self.store = store
        self.auth_getter = auth_getter      # 可调用对象，返回当前 Auth（可能为 None）
        self.on_identity = on_identity      # callable(viewer_key, identity dict)
        self.min_interval = min_interval
        self.per_minute = per_minute
        self._q = queue.Queue()
        self._queued = set()
        self._failed = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._last_request = 0.0
        self._window = []                   # 最近一分钟的请求时间戳
        self.stats = {"queued": 0, "ok": 0, "fail": 0, "skipped": 0}

    # ---------- 入队 ----------
    def consider(self, viewer):
        """事件里遇到一个新观众时调用；只对有 sec_uid 且未解析的人入队。"""
        if not viewer:
            return
        key = viewer.get("viewer_key")
        sec = viewer.get("sec_uid")
        # 关键：匿名房间里平台偶尔会下发 sec_uid（实测 19:05 那一批），
        # 这种「昵称脱敏但有 sec_uid」的人必须照常解析，否则就永远认不出来。
        if not key or not sec:
            return
        # 队列太长说明积压了：先清掉旧场次留下的排队，再把自己加进去。
        # 否则新场次的人会排在几百个旧用户后面，界面上永远是"待解析"。
        if self._q.qsize() >= 800:
            self.clear_queue()
        with self._lock:
            if key in self._queued:
                return
            failed_at = self._failed.get(key, 0)
            if failed_at and time.time() - failed_at < FAIL_RETRY_SECONDS:
                return
            self._queued.add(key)
        self._q.put((key, sec))
        self.stats["queued"] += 1
        self._ensure_thread()

    def clear_queue(self):
        """停止监听时清掉积压：下一场不用替上一场的人排队。"""
        dropped = 0
        while True:
            try:
                self._q.get_nowait()
                dropped += 1
            except queue.Empty:
                break
        with self._lock:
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
            try:
                key, sec = self._q.get(timeout=1.0)
            except queue.Empty:
                continue
            try:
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
        auth = self.auth_getter() if callable(self.auth_getter) else self.auth_getter
        if auth is None:
            return None
        from dy_apis.douyin_api import DouyinAPI
        res = DouyinAPI.get_user_info(auth, "https://www.douyin.com/user/" + sec_uid) or {}
        user = res.get("user") or {}
        if not user.get("nickname"):
            return None
        return profile_to_identity(user)

    def resolve_now(self, viewer_key_, sec_uid=None):
        """同步解析一个人（前端「重新解析」按钮 / 手工触发）。"""
        if not sec_uid:
            row = self.store.viewer(viewer_key_) or {}
            sec_uid = row.get("sec_uid") or ""
        if not sec_uid:
            return {"ok": False, "reason": "这个人没有 sec_uid，无法查主页（匿名用户需后台标注）"}
        self._rate_limit()          # 人工点开身份卡也会查主页，同样要排队，别把接口打爆
        identity = self.fetch_profile(sec_uid)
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
            "worker_alive": bool(thread and thread.is_alive()),
            "failed_cache": len(self._failed),
            "window": len(self._window),
            "min_interval": self.min_interval,
            "per_minute": self.per_minute,
        }

    def stop(self):
        self._stop.set()
