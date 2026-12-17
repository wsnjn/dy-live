# -*- coding: utf-8 -*-
"""Pulse Console —— Web 控制台服务端。

职责：
    1. 8765 端口：提供静态前端页面（pulse/static）。
    2. 8766 端口：WebSocket 实时推送直播间结构化事件，接收控制指令。
    3. SQLite 持久化（pulse.store）：每场直播的观众、事件、身份、话术。
    4. 身份解析（pulse.identity）：sec_uid → 主页资料；榜单 → 消费等级。
    5. 榜单轮询：每 60 秒拉贡献榜 / 千票榜，抓"从没发过弹幕的大R"。

启动：
    .venv\\Scripts\\python -m pulse.server
    （或） python pulse/server.py
"""
import asyncio
import json
import os
import re
import sys
import threading
import time
import urllib.parse
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
HTTP_PORT = 8765
WS_PORT = 8766

from dy_live.server import DouyinLive  # noqa: E402
import utils.common_util as common_util  # noqa: E402
from dy_apis.douyin_api import DouyinAPI  # noqa: E402
from dy_apis.douyin_recv_msg import DouyinRecvMsg  # noqa: E402
from pulse import identity, rules, speech  # noqa: E402
from pulse.store import Store  # noqa: E402
from utils.data_util import handle_work_info  # noqa: E402
from utils.user_util import short_key  # noqa: E402


# 认证：只在 .env 存在 DY_COOKIES 时才构建 Auth，避免触发扫码登录流程卡住启动。
def _try_load_auth():
    try:
        from dotenv import load_dotenv
        load_dotenv(os.path.join(_ROOT, ".env"))
        if not (os.getenv("DY_COOKIES") or "").strip():
            return None
        common_util.load_env()  # 设置 dy_auth + dy_live_auth
        return common_util.get_live_auth()
    except Exception:
        return None


def _looks_like_room_id(value):
    """内部 room_id 是 19 位数字（7714628600323541760）；web_rid 是 11 位左右。"""
    value = str(value or "").strip()
    return value.isdigit() and len(value) >= 17


def _viewer_public(row, online=False, online_rank=0):
    """把库里的一行观众记录压成前端够用的形状。"""
    name = row.get("real_nickname") or row.get("nickname") or "匿名"
    return {
        "viewer_key": row.get("viewer_key"),
        "short_id": short_key(row.get("viewer_key"), 8),
        "name": name,
        "online": bool(online),
        "online_rank": int(online_rank or 0),
        "nickname": row.get("nickname") or "",
        "avatar": row.get("avatar") or "",
        "club_name": row.get("club_name") or "",
        "club_level": int(row.get("club_level") or 0),
        "real_nickname": row.get("real_nickname") or "",
        "masked": bool(row.get("masked")),
        "identity_status": row.get("identity_status") or ("known" if row.get("real_nickname") else ""),
        "identity_source": row.get("identity_source") or "",
        "uid": row.get("uid") or "",
        "sec_uid": row.get("sec_uid") or "",
        # 有 sec_uid 就给出可直接打开的主页地址，前端渲染成可点链接
        "profile_url": ("https://www.douyin.com/user/" + row["sec_uid"]) if row.get("sec_uid") else "",
        "webcast_uid": row.get("webcast_uid") or "",
        "visits_30d": int(row.get("visits_30d") or 0),
        "diamond": int(row.get("diamond") or 0),
        # 平台贡献值：1 是"名次占位/隐私房间"的无意义值，只认 >1 的真实数据
        "contrib": int(row.get("rank_score") or 0) if int(row.get("rank_score") or 0) > 1 else 0,
        "diamond_30d": int(row.get("diamond_30d") or 0),
        "gift_count": int(row.get("gift_count") or 0),
        "chat_count": int(row.get("chat_count") or 0),
        "event_count": int(row.get("event_count") or 0),
        "like_count": int(row.get("like_count") or 0),
        "last_text": row.get("last_text") or "",
        "last_seen": int(row.get("s_last") or row.get("last_seen") or 0),
        "first_seen": int(row.get("s_first") or row.get("first_seen") or 0),
        "pay_grade_level": int(row.get("pay_grade_level") or 0),
        "honor_level": int(row.get("honor_level") or 0),
        "fan_club_level": int(row.get("fan_club_level") or 0),
        "follower_count": int(row.get("follower_count") or -1),
        "rank_no": int(row.get("rank_no") or 0),
        "rank_score": int(row.get("rank_score") or 0),
        "tags": [{"key": t["key"], "label": t["label"], "cls": t["cls"]} for t in row.get("tags") or []],
    }


def _split_targets(raw):
    """把「web_rid / 链接 / 抖音号」混在一起的输入拆成列表（逗号、空格、换行、分号都行）。"""
    if not raw:
        return []
    if isinstance(raw, (list, tuple)):
        parts = [str(x) for x in raw]
    else:
        parts = re.split(r"[,，\s;；]+", str(raw))
    return [p.strip() for p in parts if p and p.strip()]


class LiveHub:
    """直播事件中心：把监听线程的结构化事件广播给所有 WebSocket 客户端。"""

    def __init__(self, store=None):
        self.loop = None
        self.clients = set()
        self.lock = threading.Lock()
        self.lives = {}       # live_id -> DouyinLive
        self.threads = {}     # live_id -> Thread
        self.states = {}      # live_id -> state
        self.msgs = {}        # live_id -> 状态文案
        self.room_ids = {}    # live_id -> 内部 room_id
        self.labels = {}      # live_id -> 标签页显示名（主播昵称）
        self.anchor_info = {}  # live_id -> {name, sec_uid, uid}（给"主播"入口用）
        self.pending_meta = {}  # live_id -> 搜索接口带的标题/主播信息
        self.anchors = {}     # live_id -> (anchor_uid, anchor_sec)
        self.rank_threads = {}
        self.seq = 0
        self.auth = None       # 直播会话（DouyinLive 用）
        self.main_auth = None  # 主站会话（私信 / 数据采集用）
        self.auth_ready = False
        self.auth_error = ""
        self.active_live = None
        self.store = store or Store()
        self.rules_cfg = rules.load_config()
        self.viewer_push_ts = {}
        self.online = {}
        self.like_totals = {}          # live_id -> {viewer_key: 在线排序}（来自平台在线观众列表）
        self.audience_tabs = {}   # live_id -> {"contrib1000": {...}, "high_level": {...}}
        self._anon_warned = set()  # live_id 提示过"全房匿名"
        self._last_detail_resolve = 0.0
        self._cue_seen = {}          # (live_id, kind) -> ts，事件驱动提词的节流
        self.started_at = time.time()
        # 身份解析：用同一个直播 Auth 查主页
        self.resolver = identity.IdentityResolver(
            self.store, auth_getter=lambda: self.main_auth or self.auth,
            on_identity=self.on_identity, on_risk=self.push_risk,
            # 撞过 bdturing 人机验证后要更慢：默认 1.2s/30 每分钟，
            # 可用环境变量降到 2.5s/18 每分钟，避免风控升级。
            min_interval=float(os.getenv("PULSE_RESOLVE_INTERVAL", "1.2")),
            per_minute=int(os.getenv("PULSE_RESOLVE_PER_MINUTE", "30")))
        # 私信（IM）状态
        self.im = None
        self.im_thread = None
        self.im_state = "off"   # off / connecting / connected / error
        # 直播巡场（自动发弹幕）：状态 + 停止信号
        self.livebot_state = {"running": False, "text": "", "sent": 0, "tried": 0, "log": []}
        self.livebot_stop = None
        # 身份回填：库里有 sec_uid 但还没解析过的观众，后台慢慢补齐
        self._backfill_thread = None
        self._backfill_started = False
        self._backfill_seen = set()

    # ---------------- 基础 ----------------
    def _ensure_auth(self):
        if self.auth is None:
            self.auth = _try_load_auth()
            self.auth_ready = self.auth is not None
        if self.main_auth is None:
            self.main_auth = getattr(common_util, "dy_auth", None) or self.auth
        return self.auth_ready

    def probe_auth(self, notify=True):
        """登录态探活：Cookie 失效时页面顶部要能看到红条。"""
        if not self._ensure_auth():
            self.auth_error = "未配置 DY_COOKIES"
            if notify:
                self.push_auth(False, "未登录：请在 .env 配置 DY_COOKIES 后重启服务")
            return False
        try:
            uid = DouyinAPI.get_my_uid(self.main_auth or self.auth)
            self.auth_error = ""
            if notify:
                self.push_auth(True, f"登录态正常（uid={uid}）")
            return True
        except Exception as exc:  # noqa: BLE001
            self.auth_error = f"登录态失效：{type(exc).__name__}: {str(exc)[:120]}"
            if notify:
                self.push_auth(False, self.auth_error)
            return False

    def push_auth(self, ok, message=""):
        self._enqueue({"type": "auth", "ok": bool(ok), "message": message, "ts": time.time()})

    def push_risk(self, message):
        """撞上抖音人机验证：页面顶部直接提示，别让运营白等。"""
        self._enqueue({"type": "risk", "ok": False, "message": message, "ts": time.time()})

    # ---------------- 单场报告（自动归档） ----------------
    def _report_dir(self):
        return os.path.join(_ROOT, "datas", "reports")

    def archive_report(self, room_id, reason="", now=None):
        """把一场直播写成 datas/reports/<room_id>.md + .json（可重复调用，覆盖刷新）。

        只在真实数据上生成：先把 Store 缓冲 flush 掉，再读库分析。出错只打日志，
        不能影响监听线程的收尾流程。
        """
        room_id = str(room_id or "").strip()
        if not room_id:
            return None
        try:
            from pulse import report
            self.store.flush()
            meta = report.archive(room_id, db=self.store.path, out_dir=self._report_dir(),
                                  reason=reason, now=now)
            if meta:
                self._enqueue({"type": "report_ready", "room_id": room_id,
                               "report": meta, "ts": time.time()})
            return meta
        except Exception as exc:  # noqa: BLE001
            print(f"[report] 单场报告归档失败: {type(exc).__name__}: {exc}")
            return None

    # ---------------- 事件驱动提词（规则版） ----------------
    def _emit_cue(self, live_id, cue):
        """按 kind 节流后把提词推给前端。只推「建议」，绝不自动发送。"""
        if not cue:
            return False
        now = time.time()
        key = (live_id, cue.get("kind") or "")
        gap = float(cue.get("throttle") or 0)
        if gap and now - self._cue_seen.get(key, 0) < gap:
            return False
        self._cue_seen[key] = now
        data = dict(cue)
        data["ts"] = int(now)
        data["live_id"] = live_id
        self._enqueue({"type": "cue", "live_id": live_id, "cue": data, "ts": now})
        return True

    # ---------------- 身份回填 ----------------
    def start_backend_sync(self, interval=30):
        """定时把运营后台的实名观众同步进库（小房间/全匿名房的救命通道）。"""
        if getattr(self, "_bsync_started", False):
            return
        self._bsync_started = True

        def loop():
            from pulse import backend_chat
            while True:
                try:
                    rooms = list(self.room_ids.values())
                    total = 0
                    for room_id in rooms:
                        try:
                            total += backend_chat.sync_to_store(room_id)
                        except Exception as exc:  # noqa: BLE001
                            print("[bsync] 同步失败:", str(exc)[:80])
                    if total:
                        print(f"[bsync] 后台实名同步 {total} 人")
                        try:
                            for live_id in list(self.lives):
                                self.push_viewers(live_id, force=True)
                        except Exception:  # noqa: BLE001
                            pass
                except Exception as exc:  # noqa: BLE001
                    print("[bsync] 循环异常:", str(exc)[:80])
                time.sleep(interval)

        import threading as _th
        _th.Thread(target=loop, daemon=True).start()

    def start_watcher(self):
        """主播巡检：名单里谁开播就自动开标签监听，下播自动停。"""
        if getattr(self, "_watcher_started", False):
            return
        self._watcher_started = True

        def loop():
            from pulse import anchors
            while True:
                try:
                    data = anchors.patrol()
                    del data  # patrol 已把最新状态写回名单文件
                    import json as _json
                    from pathlib import Path as _Path
                    listing = _json.loads(
                        (_Path(__file__).resolve().parent.parent / "datas" / "anchors.json")
                        .read_text(encoding="utf-8")).get("anchors") or []
                    for a in listing:
                        room_id = str(a.get("room_id") or "")
                        name = a.get("name") or "主播"
                        live = bool(a.get("live_status"))
                        if live and room_id:
                            if room_id in self.room_ids.values():
                                continue
                            lid = str(a.get("web_rid") or room_id)
                            print(f"[watch] {name} 开播 → 自动监听 {room_id}")
                            self.start(lid, room_id=room_id, keep_others=True,
                                       meta={"title": name, "anchor_name": name})
                        elif not live and room_id:
                            for lid, rid in list(self.room_ids.items()):
                                if rid == room_id and lid in self.lives:
                                    print(f"[watch] {name} 下播 → 停止监听")
                                    self.stop(lid)
                except Exception as exc:  # noqa: BLE001
                    print("[watch] 巡检失败:", exc)
                time.sleep(60)

        import threading as _th
        _th.Thread(target=loop, daemon=True).start()

    def start_backfill(self):
        """把库里「有 sec_uid 但没解析过」的观众排进解析队列。

        现状（实测）：库里 7.4k 条有 sec_uid，只有 693 条解析过主页 —— 剩下
        6.7k 条不是拿不到身份，是排不上解析队列。这里按「消费等级 + 最近出现」
        优先，让大R 先变成真名。
        """
        if os.getenv("PULSE_BACKFILL", "1") == "0":
            print("  [backfill] 已按 PULSE_BACKFILL=0 关闭（避免主页接口触发人机验证）")
            return
        if self._backfill_started:
            return
        self._backfill_started = True
        self._backfill_thread = threading.Thread(target=self._backfill_loop,
                                                 daemon=True, name="identity-backfill")
        self._backfill_thread.start()

    def _pending_identity(self, limit=40):
        """按重要度挑出「有 sec_uid、没真实名、不是脱敏」的记录。

        实测待解析 1.7 万人里绝大多数 pay_grade_level=0（只出现在旧房间的观众列表里，
        没留下消费等级），所以光按 pay 排等于没排。真正的价值信号是账本上的行为：
            1. 送过礼物的人（按累计钻石从高到低）—— 刷客，最该先出真名
            2. 发过言的人（按弹幕数）—— 活跃互动
            3. 消费等级高的人
            4. 最近还出现过的人
        """
        rows = []
        try:
            with self.store._lock:  # noqa: SLF001 - 同模块内部读
                cur = self.store._conn.execute(  # noqa: SLF001
                    """
                    select v.viewer_key, v.sec_uid, v.nickname, v.pay_grade_level, v.uid,
                           (select coalesce(sum(s.diamond), 0) from visits s
                              where s.viewer_key = v.viewer_key) as dia,
                           (select coalesce(sum(s.chat_count), 0) from visits s
                              where s.viewer_key = v.viewer_key) as chats
                    from viewers v
                    where v.sec_uid <> ''
                      and ifnull(v.pay_grade_level, 0) > 0
                      and (v.real_nickname is null or v.real_nickname = '')
                      and (v.masked = 0 or v.masked is null)
                    order by (dia > 0) desc,
                             dia desc,
                             v.pay_grade_level desc,
                             chats desc,
                             v.last_seen desc
                    limit ?
                    """, (int(limit),))
                rows = [dict(r) for r in cur.fetchall()]
        except Exception:  # noqa: BLE001
            return []
        return rows

    def _backfill_loop(self):
        while True:
            time.sleep(3.0)
            if not (self.main_auth or self.auth):
                continue
            # 每轮顺手给匿名观众做一次本地搭桥：同一 webcast_uid 在别处已破解就抄过来
            try:
                now_ts = time.time()
                if now_ts - getattr(self, "_last_bridge_scan", 0) > 600:
                    self._last_bridge_scan = now_ts
                    scanned, fixed = self.store.bridge_anon_batch(2000)
                    if fixed:
                        print(f"[bridge] 扫描 {scanned} 个匿名，搭桥成功 {fixed} 个")
                        self._broadcast_bridge(fixed)
            except Exception as exc:  # noqa: BLE001
                print("[bridge] 搭桥失败:", exc)
            pending = self._pending_identity(40)
            if not pending:
                time.sleep(20)
                continue
            for row in pending:
                key = row.get("viewer_key")
                if not key or key in self._backfill_seen:
                    continue
                self._backfill_seen.add(key)
                pay = int(row.get("pay_grade_level") or 0)
                dia = int(row.get("dia") or 0)
                # 送过礼物的（刷客）插队到 2；其余历史回填保持最低 3
                prio = 2 if (dia > 0 or pay >= 30) else 3
                self.resolver.consider({
                    "viewer_key": key,
                    "sec_uid": row.get("sec_uid"),
                    "nickname": row.get("nickname") or "",
                    "masked": False,
                }, priority=prio)

    def push_auth_ok(self):  # 兼容占位（保留旧调用点）
        pass

    def _enqueue(self, payload):
        text = json.dumps(payload, ensure_ascii=False)
        if self.loop is None:
            return
        try:
            self.loop.call_soon_threadsafe(self._broadcast_text, text)
        except Exception:
            pass

    def _broadcast_text(self, text):
        for ws in list(self.clients):
            asyncio.create_task(self._send(ws, text))

    async def _send(self, ws, text):
        try:
            await ws.send(text)
        except Exception:
            pass

    def rooms_payload(self):
        out = []
        for lid in sorted(self.states):
            st = self.states.get(lid, "idle")
            if st == "stopped":
                continue
            out.append({"live_id": lid, "state": st, "message": self.msgs.get(lid, ""),
                        "room_id": self.room_ids.get(lid, ""),
                        "label": self.labels.get(lid, ""),
                        "anchor": self.anchor_info.get(lid, {})})
        return out

    def push_rooms(self):
        self._enqueue({"type": "rooms", "rooms": self.rooms_payload(), "ts": time.time()})

    def push_status(self, live_id, state=None, message=None):
        if state is not None:
            self.states[live_id] = state
        if message is not None:
            self.msgs[live_id] = message
        self._enqueue({
            "type": "status", "live_id": live_id,
            "state": self.states.get(live_id, "idle"),
            "message": self.msgs.get(live_id, ""), "ts": time.time(),
        })

    def register(self, ws):
        with self.lock:
            self.clients.add(ws)

    def unregister(self, ws):
        with self.lock:
            self.clients.discard(ws)

    # ---------------- 直播控制 ----------------
    def start(self, live_id, room_id=None, keep_others=False, meta=None):
        live_id = (live_id or "").strip()
        room_id = (room_id or "").strip()
        meta = meta or {}
        if not live_id and room_id:
            live_id = room_id
        if not live_id:
            self._enqueue({"type": "error", "message": "直播间 ID 为空"})
            return
        # 直接贴内部 room_id（19 位数字）也能连：实测 WS 只需要 room_id
        if not room_id and _looks_like_room_id(live_id):
            room_id = live_id
        if not self.auth_ready:
            self._ensure_auth()
        if not self.auth_ready:
            self._enqueue({"type": "error", "live_id": live_id,
                           "message": "未登录：请在 .env 配置 DY_COOKIES 后重启服务"})
            return
        # 控制台是"一次盯一个场子"：开新的就关掉旧的，免得标签页越堆越多。
        # （想同时盯多个房间再传 keep_others=true）
        if not keep_others:
            for lid in list(self.lives):
                if lid != live_id:
                    self.stop(lid)
            # 换场次就把上一场排队的身份查询清掉，别让新观众排在几百人后面
            self.resolver.clear_queue()
        self.stop(live_id, quiet=True)
        # 注意：要放在 stop(live_id) 之后 —— stop 会清掉这个房间的 labels/pending_meta
        if meta:
            self.pending_meta[live_id] = dict(meta)
            if meta.get("anchor_name"):
                self.labels[live_id] = str(meta["anchor_name"])[:24]
        self.active_live = live_id
        self.states[live_id] = "connecting"
        self.msgs[live_id] = f"正在连接直播间 {live_id} ..."
        self.push_status(live_id, state="connecting", message=self.msgs[live_id])
        self.push_rooms()

        def work():
            live = DouyinLive(
                live_id=live_id if not room_id else None,
                auth_=self.auth,
                room_id=room_id or None,
                on_live_event=lambda ev, lid=live_id: self.on_live_event(lid, ev),
                on_pk_event=lambda ev, lid=live_id: self.on_pk_event(lid, ev),
                on_status=lambda st, msg, lid=live_id: self.on_status(lid, st, msg),
                on_room=lambda info, lid=live_id: self.on_room(lid, info),
            )
            self.lives[live_id] = live
            try:
                live.start_ws()
            except Exception as e:
                self.push_status(live_id, state="error", message=f"直播间连接失败：{e}")
            finally:
                # 只有"当前这个 live"才算数：重启房间后，旧线程退出时不能把新房间的状态改掉
                if self.lives.get(live_id) is live:
                    self.lives.pop(live_id, None)
                    room_id = self.room_ids.get(live_id) or ""
                    if room_id:
                        # 下播 / 断线结束：先把这一场自动归档成单场报告
                        self.archive_report(room_id, reason="ended")
                    self.push_status(live_id, state="stopped",
                                     message=f"监听已结束（直播间 {live_id}）")
                    # 这一场真正结束了：清掉运行时映射，否则主播巡检下次会拿旧 room_id 一直跳过
                    self.rank_threads.pop(live_id, None)
                    if self.active_live == live_id:
                        self.active_live = None
                    self.room_ids.pop(live_id, None)
                    self.anchors.pop(live_id, None)
                    self.viewer_push_ts.pop(live_id, None)
                    self.online.pop(live_id, None)
                    self.audience_tabs.pop(live_id, None)
                    self.labels.pop(live_id, None)
                    self.anchor_info.pop(live_id, None)
                    self.pending_meta.pop(live_id, None)

        t = threading.Thread(target=work, daemon=True, name=f"live-{live_id}")
        self.threads[live_id] = t
        t.start()

    def on_status(self, live_id, state, message):
        if state == "stopped":
            return      # finally 分支会统一报 stopped
        self.push_status(live_id, state=state, message=message)
        if state == "error":
            self._enqueue({"type": "error", "live_id": live_id, "message": message})

    def on_room(self, live_id, info):
        """解析出直播间信息：落库 + 启动榜单轮询。"""
        room_id = str(info.get("room_id") or "").strip()
        if not room_id:
            return
        self.room_ids[live_id] = room_id
        meta = self.pending_meta.get(live_id) or {}
        anchor_uid = str(info.get("anchor_id") or meta.get("anchor_uid") or "")
        anchor_sec = str(info.get("sec_uid") or meta.get("anchor_sec") or "")
        title = (info.get("room_title") or meta.get("title") or "")[:80]
        self.anchors[live_id] = (anchor_uid, anchor_sec)
        anchor_name = str(info.get("anchor_name") or meta.get("anchor_name") or "")
        self.anchor_info[live_id] = {
            "name": anchor_name,
            "uid": anchor_uid,
            "sec_uid": anchor_sec,
            "profile_url": ("https://www.douyin.com/user/" + anchor_sec) if anchor_sec else "",
        }
        if anchor_name and not self.labels.get(live_id):
            self.labels[live_id] = anchor_name[:24]
        self.store.ensure_room(
            room_id,
            title=title,
            anchor_uid=anchor_uid,
            anchor_sec=anchor_sec,
            anchor_name=str(meta.get("anchor_name") or ""),
            # 记下 web_rid（live.douyin.com/<这串>）：房间结束后内部 room_id 会失效，
            # 「房间记录」页要靠 web_rid 才能一键重新监听
            web_rid=("" if _looks_like_room_id(live_id) else str(live_id)),
        )
        if live_id not in self.rank_threads or not self.rank_threads[live_id].is_alive():
            t = threading.Thread(target=self._rank_loop, args=(live_id,), daemon=True,
                                 name=f"rank-{live_id}")
            self.rank_threads[live_id] = t
            t.start()
        self.push_rooms()

    def stop(self, live_id=None, quiet=False):
        if live_id is None:
            for lid in list(self.lives):
                self.stop(lid, quiet=True)
            self.active_live = None
            self.resolver.clear_queue()
            self.push_rooms()
            return
        live = self.lives.get(live_id)
        room_id = self.room_ids.get(live_id) or ""
        if live is not None:
            live.stop()
            # 必须一起摘掉：rank_loop 用它判断"这个房间还活着吗"，
            # 不摘的话停了还在后台轮询榜单，页面会出现"0 个房间但榜单一直跳"。
            self.lives.pop(live_id, None)
            if room_id:
                # 手动停止 / 换房间 / 巡检发现下播：自动生成（或刷新）这场报告
                self.archive_report(room_id, reason="manual" if not quiet else "switch")
        self.rank_threads.pop(live_id, None)
        if self.active_live == live_id:
            self.active_live = None
        if not quiet:
            self.push_status(live_id, state="stopped", message="已停止监听")
        # 停掉的房间不再留在内存里，避免下次连上来又被"复活"成一个标签页
        self.states.pop(live_id, None)
        self.msgs.pop(live_id, None)
        self.room_ids.pop(live_id, None)
        self.anchors.pop(live_id, None)
        self.viewer_push_ts.pop(live_id, None)
        self.online.pop(live_id, None)
        self.audience_tabs.pop(live_id, None)
        self.labels.pop(live_id, None)
        self.anchor_info.pop(live_id, None)
        self.pending_meta.pop(live_id, None)
        self.push_rooms()

    # ---------------- 事件 ----------------
    def on_live_event(self, live_id, ev):
        self.seq += 1
        self._enqueue({
            "type": "event", "seq": self.seq, "ts": time.time(),
            "live_id": live_id, "data": ev,
        })
        room_id = self.room_ids.get(live_id)
        etype = (ev or {}).get("type") or ""
        try:
            if etype == "like":
                self._count_like(live_id, ev)
                return
            if etype == "room":
                online = ev.get("online")
                if room_id and online:
                    self.store.record_room_stat(room_id, online=int(online))
                return
            if etype == "room_rank":
                # 平台贡献榜：这才是"直播间在线观众列表里本来就有"的贡献值，
                # 包含我们开始监听之前送的礼物，不用自己累加。
                ts = int(ev.get("ts") or time.time())
                rows = ev.get("ranks") or []
                if not room_id or not rows:
                    return
                for idx, row in enumerate(rows):
                    viewer = identity.platform_rank_to_viewer(row)
                    viewer.update({"first_seen": ts, "last_seen": ts})
                    self.store.record_rank(room_id, {
                        **viewer,
                        "rank_no": int(row.get("rank") or 0),
                        "rank_score": int(row.get("score") or 0),
                    })
                    if idx < 10:
                        self.resolver.consider(viewer, priority=1)   # 当前场次榜单
                self.push_viewers(live_id, force=True)
                return
            user = ev.get("user") or {}
            if not room_id or not user:
                return
            viewer = identity.normalize_user(user, ts=ev.get("ts"))
            self.store.record_event(room_id, viewer, ev)
            # 事件驱动提词（规则版）：进场 / 送礼 / 关注 / 弹幕意图 → 推一条建议
            if etype in ("chat", "gift", "follow", "member"):
                try:
                    from pulse import cues
                    self._emit_cue(live_id, cues.from_event(ev, viewer))
                except Exception as exc:  # noqa: BLE001
                    print(f"[cue] 提词生成失败: {type(exc).__name__}: {exc}")
            # 查主页有限速：优先给"有互动的人"（进场事件量最大，先不排）
            if etype in ("chat", "gift", "follow"):
                self.resolver.consider(viewer, priority=2)   # 当前场次互动用户
            now = time.time()
            if now - self.viewer_push_ts.get(live_id, 0) >= 2.5:
                self.viewer_push_ts[live_id] = now
                self.push_viewers(live_id)
        except Exception as exc:  # noqa: BLE001
            print(f"[hub] 事件入库失败: {type(exc).__name__}: {exc}")

    def _gift_price(self, name):
        """礼物价目表兜底：平台礼物消息没带钻石数时，用本地表估。"""
        try:
            if not hasattr(self, "_gift_prices"):
                import json as _json, os as _os
                path = _os.path.join(_os.path.dirname(__file__), "gift_prices.json")
                with open(path, encoding="utf-8") as fh:
                    self._gift_prices = _json.load(fh)
            return int(self._gift_prices.get(str(name or "").strip()) or 0)
        except Exception:  # noqa: BLE001
            return 0

    def on_pk_event(self, live_id, ev):
        self.seq += 1
        self._enqueue({
            "type": "pk", "seq": self.seq, "ts": time.time(),
            "live_id": live_id, "data": ev,
        })
        # PK 名单里带真实 uid（实测 17 位数字，不是 111111）：这是匿名房间
        # 除「在线观众列表」之外的第二个身份来源，直接收进观众档案。
        try:
            self._harvest_pk_users(live_id, ev)
        except Exception:  # noqa: BLE001
            pass
        try:
            from pulse import cues
            self._emit_cue(live_id, cues.from_pk(ev))
        except Exception:  # noqa: BLE001
            pass

    def _harvest_pk_users(self, live_id, ev):
        """从 PK 事件（armies/finish）里把 {uid, nickname, score} 收进库。"""
        if not isinstance(ev, dict):
            return
        groups = []
        for anchor in ev.get("anchors") or []:
            if isinstance(anchor, dict):
                groups.append(anchor.get("users") or [])
        for army in ev.get("unassigned_armies") or []:
            groups.append(army if isinstance(army, list) else [])
        rows = [u for g in groups for u in g if isinstance(u, dict)]
        if not rows:
            return
        now = int(time.time())
        picked = 0
        for u in rows:
            uid = str(u.get("uid") or "").strip()
            nick = str(u.get("nickname") or "").strip()
            if not uid or uid in ("0", "111111") or not nick:
                continue
            try:
                self.store.record_viewer({
                    "viewer_key": "u:" + uid,
                    "uid": uid,
                    "sec_uid": "",
                    "webcast_uid": "",
                    "nickname": nick,
                    "masked": "*" in nick,
                    "real_nickname": "",
                    "identity_source": "pk",
                    "follower_count": -1,
                    "signature": "",
                    "note": "PK 名单（UID 可见）",
                    "first_seen": now,
                    "last_seen": now,
                })
                picked += 1
            except Exception:  # noqa: BLE001
                continue
        if picked:
            self._enqueue({"type": "room_notice", "level": "info", "live_id": live_id,
                           "ts": time.time(),
                           "message": f"PK 名单带回 {picked} 个真实 UID，已入库"})

    def on_identity(self, viewer_key, ident):
        """主页资料拿到了：先把身份同步到同一个人的所有行，再推给前端。"""
        ident = ident or {}
        # 关键：解析结果落在 u:<uid> 行，界面读的是 w:<webcast_uid> 行，
        # 不横向同步的话前端只会收到一个"匹配不上"的 key，名单永远不变。
        webcast_uid = ""
        try:
            row = self.store.viewer(viewer_key) or {}
            webcast_uid = row.get("webcast_uid") or ""
            if webcast_uid:
                self.store.propagate_identity(
                    webcast_uid,
                    real_nickname=ident.get("real_nickname") or "",
                    sec_uid=ident.get("sec_uid") or row.get("sec_uid") or "",
                    uid=ident.get("uid") or row.get("uid") or "",
                    signature=ident.get("signature") or "",
                    follower_count=(ident.get("follower_count")
                                    if ident.get("follower_count") is not None else -1),
                    identity_source="profile",
                )
        except Exception:  # noqa: BLE001
            pass
        self._enqueue({
            "type": "identity_found", "ts": time.time(),
            "viewer_key": viewer_key, "webcast_uid": webcast_uid,
            "short_id": short_key(viewer_key, 8),
            "real_nickname": ident.get("real_nickname") or "",
            "follower_count": ident.get("follower_count"),
            "signature": ident.get("signature") or "",
            "profile_url": ("https://www.douyin.com/user/" + ident["sec_uid"])
                           if ident.get("sec_uid") else "",
        })
        # 解析是后台连续发生的，全量名单别每次都推：每个房间最多 2.5 秒一次
        now = time.time()
        for lid in list(self.room_ids):
            if now - self.viewer_push_ts.get(lid, 0) < 2.5:
                continue
            self.viewer_push_ts[lid] = now
            self.push_viewers(lid, force=True)

    def push_viewers(self, live_id, force=False):
        room_id = self.room_ids.get(live_id)
        if not room_id:
            return
        rows = rules.decorate(self.store.room_viewers(room_id), self.rules_cfg)
        rows, _snap_hit, _snap_total = self._merge_snapshot_contrib(rows, room_id)
        summary = self.store.room_summary(room_id) or {}
        online = self.online.get(live_id) or {}
        identified = sum(1 for r in rows if r.get("identity_source"))
        self._enqueue({
            "type": "viewers",
            "ts": time.time(),
            "live_id": live_id,
            "room_id": room_id,
            "viewers": [_viewer_public(r, r.get("viewer_key") in online,
                                       online.get(r.get("viewer_key"), 0)) for r in rows],
            "tabs": self._tabs_with_snapshot(live_id, rows),
            "kpi": {
                "viewers": self.store.room_viewer_count(room_id),
                "listed": len(rows),
                "online": int((self._page_snap() or {}).get("online") or (len(online) if online else (summary.get("peak_online") or 0))),
                "online_exact": bool(online),
                "identified": identified,
                "masked": sum(1 for r in rows if r.get("masked")),
                "chat": summary.get("chat_count") or 0,
                "gift": summary.get("gift_count") or 0,
                "diamond": summary.get("gift_diamond") or 0,
                "like_total": int((self.like_totals.get(live_id) or 0)),
            },
        })

    # ---------------- 榜单轮询 ----------------
    def _merge_snapshot_contrib(self, rows, room_id=None):
        """把页面快照里的真实贡献值贴到对应观众身上（页面含不在场的人）。"""
        snap = self._page_snap() or {}
        contrib = snap.get("contribution") or []
        if not contrib:
            return rows, 0, 0
        by_name = {str(c.get("name") or ""): int(c.get("diamond") or 0) for c in contrib}
        hit = 0
        pairs = []
        for r in rows:
            name = str(r.get("nickname") or "")
            val = by_name.get(name)
            if val:
                r["rank_score"] = val
                pairs.append((r.get("viewer_key"), val))
                hit += 1
        if pairs and room_id:
            try:
                self.store.save_rank_scores(room_id, pairs)
            except Exception as exc:  # noqa: BLE001
                print("[contrib] 落库失败:", exc)
        total = sum(by_name.values())
        return rows, hit, total

    def _tabs_with_snapshot(self, live_id, rows):
        """观众分组：接口给不出时，用页面快照（真实 1000 贡献用户）兜底。"""
        tabs = dict(self.audience_tabs.get(live_id) or {})
        try:
            snap = self._page_snap() or {}
            contrib = snap.get("contribution") or []
            if contrib:
                by_name = {str(r.get("nickname") or ""): r.get("viewer_key") for r in rows}
                keys = []
                for c in contrib:
                    key = by_name.get(str(c.get("name") or ""))
                    if key and key not in keys:
                        keys.append(key)
                if keys:
                    tabs["contrib1000"] = {"count": int(snap.get("contrib_count") or len(contrib)),
                                           "total_diamond": sum(int(c.get("diamond") or 0) for c in contrib),
                                           "keys": keys,
                                           "source": "page"}
        except Exception as exc:  # noqa: BLE001
            print("[tabs] 快照兜底失败:", exc)
        return tabs

    def _page_snap(self):
        """页面快照（本场点赞/在线观众/1000贡献用户），60 秒缓存。"""
        import time as _t
        now = _t.time()
        cached = getattr(self, "_snap_cache", None)
        if cached and now - cached[0] < 60:
            return cached[1]
        data = {}
        try:
            from pulse import page_snapshot
            data = page_snapshot.load(max_age=180) or {}
            if not data and now - getattr(self, "_snap_try", 0) > 60:
                self._snap_try = now
                data = page_snapshot.save() or {}
        except Exception as exc:  # noqa: BLE001
            print("[snap] 页面快照失败:", exc)
        self._snap_cache = (now, data)
        return data

    def _broadcast_bridge(self, fixed):
        """搭桥成功：推给所有前端，状态栏闪 + toast 提示。"""
        try:
            self._enqueue({"type": "bridge_notice", "count": int(fixed),
                           "ts": time.time()})
        except Exception:  # noqa: BLE001
            pass

    def _count_like(self, live_id, ev):
        """本场点赞：LikeMessage.total 是本场累计，取最大值防回退。"""
        total = int((ev or {}).get("total") or 0)
        if total <= 0:
            return
        if total > int(self.like_totals.get(live_id) or 0):
            self.like_totals[live_id] = total

    def _hunt_leak(self, live_id, room_id, web_rid, anchor_uid, anchor_sec):
        """匿名房间里试几组参数，看平台这次是否放行 sec_uid。

        19:05 实测过同一接口在匿名房间返回 16/16 带 sec_uid，说明"脱敏"不是绝对
        开关，会随请求参数/时间变化。这里每次轮询换一组参数试，命中就解析。
        """
        variants = [
            ("", "", "30"),
            ("", "", "1"),
            (anchor_uid or "", anchor_sec or "", "30"),
        ]
        for au, asec, rt in variants:
            try:
                payload = DouyinAPI.get_live_contribution_rank(
                    self.auth, room_id, au, asec, web_rid=web_rid, rank_type=rt)
                rows = identity.parse_audience_list(payload)
                hit = [r for r in rows if r.get("sec_uid")]
                if not hit:
                    continue
                now = int(time.time())
                for row in hit:
                    row.update({"first_seen": now, "last_seen": now})
                    self.store.record_viewer({**row, "real_nickname": "", "identity_source": "",
                                              "follower_count": -1, "signature": "", "note": ""})
                    self.resolver.consider(row, priority=0)   # 平台放行的 sec_uid，最高优先
                self._enqueue({"type": "room_notice", "level": "info", "live_id": live_id,
                               "ts": time.time(),
                               "message": f"抓到平台放行：本次拿到 {len(hit)} 个 sec_uid，正在查主页"})
                return True
            except Exception:  # noqa: BLE001
                continue
        return False

    def _harvest_pk_rank(self, live_id, web_rid):
        """拉 PK 榜单（HTTP），把 rank_list 里的真实 UID 收进库。

        实测（2026-12-02 房间 563689302709）：
          battle_armies[].rank_list[] → {nickname, user_id, user_id_str, webcast_uid, open_id}
          普通人 user_id 是真实数字（如 77688341215），「神秘人」才是 111111。
        这条通道比在线观众列表更抗匿名：弹幕被抹的那个 uid，这里还在。
        """
        if not web_rid:
            return
        try:
            data = DouyinAPI.get_live_pk_rank(self.auth, web_rid)
        except Exception:  # noqa: BLE001
            return
        if not isinstance(data, dict):
            return
        now = int(time.time())
        picked = 0
        for army in data.get("battle_armies") or []:
            for u in (army.get("rank_list") or []) + (army.get("rank_list_v2") or []):
                if not isinstance(u, dict):
                    continue
                uid = str(u.get("user_id_str") or u.get("user_id") or "").strip()
                nick = str(u.get("nickname") or "").strip()
                if not uid or uid in ("0", "111111") or not nick:
                    continue
                try:
                    self.store.record_viewer({
                        "viewer_key": "u:" + uid, "uid": uid, "sec_uid": "",
                        "webcast_uid": str(u.get("webcast_uid") or ""),
                        "nickname": nick, "masked": "*" in nick,
                        "real_nickname": "", "identity_source": "pk_rank",
                        "follower_count": -1, "signature": "",
                        "note": "PK 榜单（UID 可见）",
                        "first_seen": now, "last_seen": now,
                    })
                    picked += 1
                except Exception:  # noqa: BLE001
                    continue
        if picked:
            self._enqueue({"type": "room_notice", "level": "info", "live_id": live_id,
                           "ts": time.time(),
                           "message": f"PK 榜单拿到 {picked} 个真实 UID（含 111111 以外的用户）"})

    def _rank_loop(self, live_id):
        """每 20 秒拉一次"在线观众列表"，每 60 秒拉一次千票榜。

        实测 `/webcast/ranklist/audience/` 就是平台页面上的"在线观众"面板：
        页面显示 14 人在线时它正好返回 14 条，且昵称/等级/排序完全对得上。
        所以这份数据用来做"当前在线"，不是贡献值（贡献值看 WS 的 RoomRank）。
        """
        tick = 0
        while True:
            live = self.lives.get(live_id)
            if live is None:
                return
            if tick:
                # 轮询间隔：匿名房间的 sec_uid 是「间歇下发」的（实测 19:05 有 16 个，
                # 19:13 只剩 1 个），间隔越短越容易抢到。默认 8 秒，可用环境变量覆盖。
                gap = int(os.getenv("PULSE_RANK_INTERVAL", "8") or 8)
                for _ in range(max(3, gap)):
                    if self.lives.get(live_id) is not live:
                        return
                    time.sleep(1)
            tick += 1
            room_id = self.room_ids.get(live_id)
            anchor_uid, anchor_sec = self.anchors.get(live_id, ("", ""))
            if not room_id:
                continue
            web_rid = live_id if not _looks_like_room_id(live_id) else ""
            try:
                payload = DouyinAPI.get_live_contribution_rank(
                    self.auth, room_id, anchor_uid, anchor_sec, web_rid=web_rid)
                rows = identity.parse_audience_list(payload)
                # 这份名单就是"现在还在房间里的人"
                self.online[live_id] = {row["viewer_key"]: row.get("rank_no") or 0 for row in rows}
                now = int(time.time())
                for idx, row in enumerate(rows):
                    row.update({"first_seen": now, "last_seen": now})
                    self.store.record_viewer({**row, "real_nickname": "", "identity_source": "",
                                              "follower_count": -1, "signature": "", "note": ""})
                    # 在线名单里的等级/昵称也写进 viewers（不动贡献值）
                    if idx < 20:
                        self.resolver.consider(row, priority=1)   # 当前在线观众
                # 全房匿名提示：平台不给 sec_uid 时，自动识别注定为 0，
                # 早点告诉用户「只能靠后台标注」，别等播完才发现。
                if rows and live_id not in self._anon_warned:
                    masked_n = sum(1 for r in rows if r.get("masked") or not r.get("sec_uid"))
                    if masked_n >= max(2, int(len(rows) * 0.95)):
                        self._anon_warned.add(live_id)
                        self._enqueue({
                            "type": "room_notice", "level": "warn", "live_id": live_id,
                            "ts": time.time(),
                            "message": ("这个房间平台不下发身份（%d/%d 人只有脱敏名、没有 sec_uid）。"
                                        "自动识别会一直是 0，需要在后台确认后用『标注』补身份。"
                                        % (masked_n, len(rows))),
                        })
                if rows:
                    self._enqueue({"type": "rank", "live_id": live_id, "ts": time.time(),
                                   "kind": "audience", "count": len(rows),
                                   "top": [{"rank_no": r["rank_no"], "nickname": r["nickname"],
                                            "pay_grade_level": r["pay_grade_level"]}
                                           for r in rows[:10]]})
                # 泄露猎手：匿名房间偶尔会下发 sec_uid（实测 19:05 有 16/16），
                # 换一组参数再拉一次，命中就立刻入队解析。只在"一个 sec_uid 都没有"时跑，
                # 不增加正常房间的请求量。
                has_sec = any(r.get("sec_uid") for r in rows)
                if rows and not has_sec:
                    self._hunt_leak(live_id, room_id, web_rid, anchor_uid, anchor_sec)
                # PK 榜单：battle_armies[].rank_list[] 里，普通人带真实 user_id，
                # 只有「神秘人」才是 111111 —— 这是匿名房间目前最稳的 uid 来源。
                if tick % 2 == 0:
                    self._harvest_pk_rank(live_id, web_rid)
            except Exception as exc:  # noqa: BLE001
                print(f"[audience] 在线观众列表失败: {type(exc).__name__}: {str(exc)[:100]}")
            # 平台在线观众面板的另外两个 tab（变化慢，每 3 次循环拉一次）：
            #   seats_type=2 → 1000贡献用户    seats_type=1 → 高等级用户（按等级区间分组）
            if tick % 3 == 1:
                try:
                    nickname_map = {
                        r["nickname"]: r["viewer_key"]
                        for r in self.store.room_viewers(room_id)
                        if r.get("nickname") and not r["viewer_key"].startswith("n:")
                    }
                    seats = identity.parse_paygrade_seats(
                        DouyinAPI.get_live_thousand_ticket_rank(
                            self.auth, room_id, web_rid=web_rid, seats_type="2"))
                    high = identity.parse_paygrade_seats(
                        DouyinAPI.get_live_thousand_ticket_rank(
                            self.auth, room_id, web_rid=web_rid, seats_type="1"))
                    for row in seats["rows"] + high["rows"]:
                        # 神秘人房间里，平台的"1000贡献用户/高等级用户"只给昵称（J***），
                        # 没有 uid/webcast_uid，所以按昵称对回事件里那个人，避免同一个人出现两行
                        if row["viewer_key"].startswith("n:") and row.get("nickname"):
                            row["viewer_key"] = nickname_map.get(row["nickname"],
                                                                 row["viewer_key"])
                        row.update({"first_seen": now, "last_seen": now})
                        self.store.record_rank(room_id, row)
                        # 平台最重要的两拨人：1000贡献用户 / 高等级用户 → 最高优先解析
                        self.resolver.consider(row, priority=0)
                    self.audience_tabs[live_id] = {
                        "contrib1000": {
                            "count": len(seats["rows"]),
                            "keys": [r["viewer_key"] for r in seats["rows"]],
                        },
                        "high_level": {
                            "count": sum(g["count"] for g in high["groups"]),
                            "groups": high["groups"],
                            "keys": [r["viewer_key"] for r in high["rows"]],
                        },
                    }
                except Exception as exc:  # noqa: BLE001
                    print(f"[audience] 贡献/高等级榜失败: {type(exc).__name__}: {str(exc)[:100]}")
            self.push_viewers(live_id, force=True)

    # ---------------- 查询指令（只回给发起方） ----------------
    async def send_viewers(self, ws, live_id=None):
        live_id = live_id or self.active_live
        room_id = self.room_ids.get(live_id) if live_id else None
        if not room_id:
            await self._send(ws, json.dumps({"type": "viewers", "live_id": live_id,
                                             "viewers": [], "kpi": {}}, ensure_ascii=False))
            return
        rows = rules.decorate(self.store.room_viewers(room_id), self.rules_cfg)
        rows, _snap_hit, _snap_total = self._merge_snapshot_contrib(rows, room_id)
        summary = self.store.room_summary(room_id) or {}
        online = self.online.get(live_id) or {}
        await self._send(ws, json.dumps({
            "type": "viewers", "live_id": live_id, "room_id": room_id,
            "viewers": [_viewer_public(r, r.get("viewer_key") in online,
                                       online.get(r.get("viewer_key"), 0)) for r in rows],
            "tabs": self._tabs_with_snapshot(live_id, rows) or {},
            "kpi": {
                "viewers": self.store.room_viewer_count(room_id),
                "listed": len(rows),
                "online": len(online) if online else (summary.get("peak_online") or 0),
                "online_exact": bool(online),
                "identified": sum(1 for r in rows if r.get("identity_source")),
                "with_uid": sum(1 for r in rows if r.get("uid") or r.get("webcast_uid") or r.get("sec_uid")),
                "masked": sum(1 for r in rows if r.get("masked")),
                "chat": summary.get("chat_count") or 0,
                "gift": summary.get("gift_count") or 0,
                "diamond": summary.get("gift_diamond") or 0,
                "like_total": int((self._page_snap() or {}).get("like_total") or self.like_totals.get(live_id) or 0),
            },
            "ts": time.time(),
        }, ensure_ascii=False))

    async def send_viewer_detail(self, ws, viewer_key, room_id=None):
        detail = self.store.viewer_detail(viewer_key) or {}
        if detail:
            room_id = room_id or self.room_ids.get(self.active_live) or ""
            detail["room"] = self.store.visit_detail(room_id, viewer_key)
            detail["room_id"] = room_id
            tags = rules.tag_row(detail, self.rules_cfg)
            detail["tags"] = tags
            detail["main_tag"] = rules.main_tag(tags)
            detail["visits_30d"] = detail.get("visits_30d") or 0
            detail["speech"] = speech.recommend(detail, self.store.list_templates(),
                                                room_title=detail.get("nickname") or "直播")
            detail["short_id"] = short_key(viewer_key, 8)
            # 点开身份卡时如果还没有真名，顺手查一次主页（内部有限速，2 秒最多一次）
            if not detail.get("identity_source") and detail.get("sec_uid"):
                now = time.time()
                if now - self._last_detail_resolve > 2.0:
                    self._last_detail_resolve = now
                    threading.Thread(target=self.resolver.resolve_now,
                                     args=(viewer_key,), daemon=True).start()
        await self._send(ws, json.dumps({"type": "viewer_detail", "viewer_key": viewer_key,
                                         "detail": detail, "ts": time.time()},
                                        ensure_ascii=False))

    async def send_history(self, ws, viewer_key, days=30):
        await self._send(ws, json.dumps({
            "type": "history", "viewer_key": viewer_key, "days": days,
            "rows": self.store.viewer_history(viewer_key, days), "ts": time.time(),
        }, ensure_ascii=False))

    async def send_speech(self, ws, viewer_key):
        detail = self.store.viewer_detail(viewer_key) or {}
        tags = rules.tag_row(detail, self.rules_cfg)
        detail["tags"] = tags
        result = speech.recommend(detail, self.store.list_templates())
        await self._send(ws, json.dumps({"type": "speech", "viewer_key": viewer_key,
                                         "speech": result, "ts": time.time()},
                                        ensure_ascii=False))

    def annotate(self, viewer_key, payload):
        """手工标注身份（后台确认后永久记录）。"""
        payload = payload or {}
        row = self.store.viewer(viewer_key) or {}
        profile = None
        if payload.get("real_nickname") or payload.get("level"):
            profile = {
                "nickname": payload.get("real_nickname") or "",
                "follower_count": int(payload.get("follower_count") or -1),
                "signature": payload.get("signature") or "",
                "uid": payload.get("uid") or row.get("uid") or "",
                "sec_uid": payload.get("sec_uid") or row.get("sec_uid") or "",
            }
        self.store.set_identity(
            viewer_key,
            real_nickname=(payload.get("real_nickname") or "").strip(),
            source="manual",
            uid=(payload.get("uid") or "").strip(),
            sec_uid=(payload.get("sec_uid") or "").strip(),
            profile=profile,
            note=(payload.get("note") or "").strip() or None,
            pay_grade_level=int(payload.get("pay_grade_level") or 0),
            honor_level=int(payload.get("honor_level") or 0),
            fan_club_level=int(payload.get("fan_club_level") or 0),
        )
        self.push_viewers(self.active_live, force=True) if self.active_live else None
        self._enqueue({"type": "identity_saved", "viewer_key": viewer_key,
                       "ok": True, "ts": time.time()})

    def resolve(self, viewer_key):
        def work():
            result = self.resolver.resolve_now(viewer_key)
            self._enqueue({"type": "resolve_result", "viewer_key": viewer_key,
                           "result": result, "ts": time.time()})
            if result.get("ok"):
                self.push_viewers(self.active_live, force=True) if self.active_live else None
        threading.Thread(target=work, daemon=True).start()

    def export_identity(self):
        path = os.path.join(_ROOT, "datas", "identity_export.csv")
        count = self.store.export_csv(path)
        self._enqueue({"type": "export_done", "ok": True, "path": path, "count": count,
                       "ts": time.time()})

    # ---------------- 私信（IM） ----------------
    def on_im_message(self, data):
        try:
            self.store.save_im_message(data)
        except Exception:  # noqa: BLE001
            pass
        self._enqueue({"type": "im_msg", "ts": time.time(), "data": data})

    def push_im_status(self, state, message=""):
        self.im_state = state
        self._enqueue({"type": "im_status", "state": state,
                       "message": message, "ts": time.time()})

    def start_im(self):
        if not self._ensure_auth():
            self.push_im_status("error", "未登录：请在 .env 配置 DY_COOKIES 后重启服务")
            return
        if self.im is not None:
            self.push_im_status(self.im_state, "私信连接已存在")
            return
        self.push_im_status("connecting", "正在连接私信 WebSocket ...")
        try:
            im = DouyinRecvMsg(
                self.main_auth,
                on_message=self.on_im_message,
                on_status=lambda st: self.push_im_status(
                    (st or {}).get("state", "unknown"),
                    (st or {}).get("message", "")),
            )
        except Exception as e:
            self.push_im_status("error", f"私信连接初始化失败：{e}")
            return
        self.im = im

        def work():
            try:
                im.start()
            except Exception as e:
                self.push_im_status("error", f"私信连接异常：{e}")
            finally:
                self.im = None

        self.im_thread = threading.Thread(target=work, daemon=True)
        self.im_thread.start()

    def stop_im(self):
        im = self.im
        if im is not None:
            try:
                im.stop()
            except Exception:
                pass
        self.im = None
        self.push_im_status("off", "已停止私信监听")

    def _resolve_user_id(self, to):
        to = str(to or "").strip()
        if to.isdigit():
            return int(to)
        if to.startswith("http"):
            info = DouyinAPI.get_user_info(self.main_auth, to)
            return int(info["user"]["uid"])
        raise ValueError("私信对象需要是数字 uid 或用户主页 URL")

    # ---------------- 直播巡场（自动发弹幕） ----------------
    def livebot_start(self, text, max_rooms=20, interval_min=12, interval_max=30,
                      exclude=None, mode="recommend", targets=None, skip=None, dry_run=False):
        """用 CDP 驱动已登录浏览器：逐个进直播间，在输入框里发一句弹幕。

        只走「推荐流」+ 可选「聊天」分类，并按 exclude 排除团播/连麦/游戏等；
        targets（web_rid/链接/抖音号/昵称）优先巡；
        **skip 是「不进的直播间」，优先级最高**；
        dry_run=True 时只解析判断、不发送。
        """
        text = (text or "").strip()
        if not text:
            self._enqueue({"type": "livebot", "ok": False, "reason": "弹幕内容为空"})
            return
        if self.livebot_state.get("running"):
            self._enqueue({"type": "livebot", "ok": False, "reason": "已经在跑了"})
            return
        stop_event = threading.Event()
        self.livebot_stop = stop_event
        self.livebot_state = {"running": True, "text": text, "sent": 0, "tried": 0,
                              "started_at": time.time(), "log": []}
        self._enqueue({"type": "livebot_state", **self._livebot_public()})

        def on_log(rec):
            st = self.livebot_state
            if rec.get("stage") == "target":
                if rec.get("ok"):
                    self._push_livebot_line(
                        f"指定直播间 {rec.get('token')} → {rec.get('room')}（{rec.get('how')}）")
                else:
                    self._push_livebot_line(
                        f"指定直播间 {rec.get('token')} 跳过：{rec.get('reason')}")
                return
            if rec.get("stage") == "discover":
                self._push_livebot_line(
                    f"房间池 {rec.get('rooms')} 间 · 本轮可用 {rec.get('fresh')} 间"
                    f"（已过滤 {rec.get('filtered') or 0} 间团播/其他、"
                    f"{rec.get('blacklisted') or 0} 间黑名单，"
                    f"今日已发 {rec.get('skipped_today') or 0} 间已跳过）"
                    f" · 已发 {rec.get('sent')}/{rec.get('target')}")
                return
            if rec.get("stage") == "done":
                st["running"] = False
                self._push_livebot_line(
                    f"巡场结束：发出 {rec.get('sent')} 条，跳过 {rec.get('skipped')} 个房间")
                self._enqueue({"type": "livebot_state", **self._livebot_public()})
                return
            st["tried"] += 1
            if rec.get("ok"):
                st["sent"] += 1
                mark = "✅ 已发" + ("（有回显）" if rec.get("confirmed") else "")
            elif rec.get("dry_run"):
                mark = "🔍 预览（未发送）"
            else:
                mark = "⚠️ " + str(rec.get("reason") or "失败")[:30]
            self._push_livebot_line(f"{rec.get('title') or rec.get('room')} · {mark}")
            self._enqueue({"type": "livebot_state", **self._livebot_public()})

        def work():
            try:
                from pulse import livebot as livebot_mod
                livebot_mod.walk(text, max_rooms=int(max_rooms),
                                 interval=(float(interval_min), float(interval_max)),
                                 stop_event=stop_event, on_log=on_log,
                                 exclude=exclude or livebot_mod.DEFAULT_EXCLUDE,
                                 mode=mode or "recommend",
                                 targets=targets or [],
                                 skip=skip or [],
                                 dry_run=bool(dry_run))
            except Exception as exc:  # noqa: BLE001
                self._push_livebot_line(f"巡场异常：{type(exc).__name__}: {str(exc)[:80]}")
            finally:
                self.livebot_state["running"] = False
                self._enqueue({"type": "livebot_state", **self._livebot_public()})

        threading.Thread(target=work, daemon=True, name="pulse-livebot").start()

    def _livebot_public(self):
        st = self.livebot_state or {}
        try:
            from pulse.livebot import load_skip
            skip = load_skip()
        except Exception:  # noqa: BLE001
            skip = []
        return {"running": bool(st.get("running")), "text": st.get("text", ""),
                "sent": st.get("sent", 0), "tried": st.get("tried", 0),
                "skip": skip,
                "log": (st.get("log") or [])[-40:]}

    def _push_livebot_line(self, line):
        entry = f"[{time.strftime('%H:%M:%S')}] {line}"
        st = self.livebot_state
        st.setdefault("log", []).append(entry)
        st["log"] = st["log"][-200:]
        self._enqueue({"type": "livebot_log", "line": entry, **self._livebot_public()})

    def livebot_stop_run(self):
        ev = self.livebot_stop
        if ev is not None:
            ev.set()
        self.livebot_state["running"] = False
        self._push_livebot_line("已请求停止巡场（当前这一间发完就停）")

    def im_send(self, to, content):
        if not self._ensure_auth():
            self._enqueue({"type": "im_sent", "ok": False, "error": "未登录"})
            return

        def work():
            try:
                to_user_id = self._resolve_user_id(to)
                conv_id, short_id, ticket = DouyinAPI.create_conversation(
                    self.main_auth, to_user_id)
                ok = DouyinAPI.send_msg(
                    self.main_auth, conv_id, short_id, ticket, content)
                self._enqueue({"type": "im_sent", "ok": bool(ok),
                               "to_user_id": to_user_id, "ts": time.time()})
            except Exception as e:
                self._enqueue({"type": "im_sent", "ok": False,
                               "error": str(e), "ts": time.time()})
        threading.Thread(target=work, daemon=True).start()

    # ---------------- 数据采集 ----------------
    def crawl(self, payload):
        if not self._ensure_auth():
            self._enqueue({"type": "crawl_result",
                           "error": "未登录", "ts": time.time()})
            return
        kind = (payload.get("kind") or "work").strip()
        query = (payload.get("query") or "").strip()
        num = max(1, min(int(payload.get("num") or 10), 50))
        sort_type = str(payload.get("sort_type") or "0")
        publish_time = str(payload.get("publish_time") or "0")
        filter_duration = str(payload.get("filter_duration") or "")
        search_range = str(payload.get("search_range") or "0")
        content_type = str(payload.get("content_type") or "0")

        def work():
            try:
                if kind == "work":
                    items = DouyinAPI.search_some_general_work(
                        self.main_auth, query, num, sort_type, publish_time,
                        filter_duration, search_range, content_type)
                    results = self._works(items)
                elif kind == "user":
                    items = DouyinAPI.search_some_user(self.main_auth, query, num)
                    results = self._users(items)
                elif kind == "live":
                    items = DouyinAPI.search_some_live(self.main_auth, query, num)
                    results = self._lives(items)
                elif kind == "user_works":
                    items = DouyinAPI.get_user_all_work_info(self.main_auth, query)
                    results = self._works(items)
                else:
                    raise ValueError("不支持的采集类型：%s" % kind)
                self._enqueue({"type": "crawl_result", "kind": kind,
                               "query": query, "count": len(results),
                               "items": results, "ts": time.time()})
            except Exception as e:
                self._enqueue({"type": "crawl_result", "kind": kind,
                               "query": query, "count": 0, "items": [],
                               "error": str(e), "ts": time.time()})
        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def _works(items):
        out = []
        for w in items or []:
            info = w.get("aweme_info") if isinstance(w, dict) else w
            if not isinstance(info, dict):
                continue
            try:
                out.append(handle_work_info(info))
            except Exception:
                continue
        return out

    @staticmethod
    def _users(items):
        out = []
        for u in items or []:
            if not isinstance(u, dict):
                continue
            info = u.get("user_info") if isinstance(u.get("user_info"), dict) else u
            if not isinstance(info, dict):
                continue

            def g(*keys, default=""):
                for k in keys:
                    if info.get(k) not in (None, ""):
                        return info[k]
                return default
            uid = g("uid", "user_id")
            sec_uid = g("sec_uid")
            nickname = g("nickname")
            avatar_thumb = g("avatar_thumb", "avatar_medium", "avatar_168x168",
                             default=None)
            avatar = ""
            if isinstance(avatar_thumb, dict):
                avatar = (avatar_thumb.get("url_list") or [""])[0] or ""
            out.append({
                "uid": str(uid), "sec_uid": str(sec_uid),
                "nickname": nickname, "signature": g("signature"),
                "avatar": avatar,
                "follower_count": g("follower_count", default=0),
                "aweme_count": g("aweme_count", default=0),
                "user_url": ("https://www.douyin.com/user/" + str(sec_uid))
                            if sec_uid else "",
            })
        return out

    @staticmethod
    def _lives(items):
        out = []
        for l in items or []:
            if not isinstance(l, dict):
                continue
            room = l.get("room") if isinstance(l.get("room"), dict) else l
            if not isinstance(room, dict):
                continue

            def g(*keys, default=""):
                for k in keys:
                    if room.get(k) not in (None, ""):
                        return room[k]
                return default
            room_id = g("room_id", "id_str", "id")
            cover = ""
            cover_obj = g("cover", default=None)
            if isinstance(cover_obj, dict):
                cover = (cover_obj.get("url_list") or [""])[0] or ""
            stats = room.get("stats") if isinstance(room.get("stats"), dict) else {}
            out.append({
                "room_id": str(room_id), "title": g("title"), "cover": cover,
                "user_count": stats.get("user_count", g("user_count", default=0)),
                "live_url": ("https://live.douyin.com/" + str(room_id))
                            if room_id else "",
            })
        return out


async def ws_handler(hub, ws):
    hub.register(ws)
    try:
        await ws.send(json.dumps({
            "type": "hello", "rooms": hub.rooms_payload(), "ts": time.time(),
            "auth": {"ok": hub.auth_ready and not hub.auth_error,
                     "message": hub.auth_error},
            "resolver": hub.resolver.stats_payload(),
            "stats": hub.store.stats(),
        }, ensure_ascii=False))
        if hub.auth_ready and not hub.auth_error:
            await hub.send_viewers(ws)
        async for raw in ws:
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            t = (msg or {}).get("type")
            if t == "start":
                hub.start(msg.get("live_id") or "", msg.get("room_id") or None,
                          keep_others=bool(msg.get("keep_others")),
                          meta=msg.get("meta") or None)
            elif t == "stop":
                hub.stop(msg.get("live_id") or None)
            elif t == "rooms":
                hub.push_rooms()
            elif t == "viewers":
                await hub.send_viewers(ws, msg.get("live_id"))
            elif t == "viewer_detail":
                await hub.send_viewer_detail(ws, msg.get("viewer_key") or "", msg.get("room_id"))
            elif t == "history":
                await hub.send_history(ws, msg.get("viewer_key") or "", int(msg.get("days") or 30))
            elif t == "speech":
                await hub.send_speech(ws, msg.get("viewer_key") or "")
            elif t == "identity":
                hub.annotate(msg.get("viewer_key") or "", msg.get("payload") or {})
            elif t == "resolve":
                hub.resolve(msg.get("viewer_key") or "")
            elif t == "export":
                hub.export_identity()
            elif t == "im_import_conversations":
                n = hub.store.import_conversations(msg.get("rows") or [])
                await hub._send(ws, json.dumps({"type": "im_conversations",
                    "imported": n, "rows": hub.store.list_conversations(),
                    "ts": time.time()}, ensure_ascii=False))
            elif t == "im_conversations":
                await hub._send(ws, json.dumps({"type": "im_conversations",
                    "rows": hub.store.list_conversations(),
                    "ts": time.time()}, ensure_ascii=False))
            elif t == "im_refresh":
                try:
                    import hashlib
                    from pulse.im_bridge import ImBridge
                    rows_raw = await asyncio.to_thread(ImBridge().list_conversations)
                    now = int(time.time())
                    rows = []
                    # 抖音列表本身按最近活跃排序，用序号当时间（越靠前越新）保住这个顺序
                    for idx, r in enumerate(rows_raw):
                        key = hashlib.md5((r.get("avatar") or r.get("name") or "").encode()).hexdigest()[:16]
                        rows.append({"cid": "im:" + key, "name": r.get("name") or "",
                                     "last_msg": r.get("last_msg") or "",
                                     "ts": now - idx, "avatar": r.get("avatar") or ""})
                    hub.store.import_conversations(rows)
                    await hub._send(ws, json.dumps({"type": "im_conversations",
                        "imported": len(rows), "rows": hub.store.list_conversations(),
                        "refreshed": True, "ts": time.time()}, ensure_ascii=False))
                except Exception as exc:  # noqa: BLE001
                    await hub._send(ws, json.dumps({"type": "im_conversations",
                        "imported": 0, "rows": hub.store.list_conversations(),
                        "error": f"{type(exc).__name__}: {exc}"[:160],
                        "ts": time.time()}, ensure_ascii=False))
            elif t == "im_open":
                name = str(msg.get("name") or "").strip()
                try:
                    from pulse.im_bridge import ImBridge
                    br = ImBridge()
                    opened = br.open_conversation(name)
                    if opened != "OK":
                        await hub._send(ws, json.dumps({"type": "im_thread", "name": name,
                            "ok": False, "reason": opened, "rows": [],
                            "ts": time.time()}, ensure_ascii=False))
                        return
                    import time as _t
                    _t.sleep(1.8)
                    data = br.read_messages(limit=int(msg.get("limit") or 80))
                    await hub._send(ws, json.dumps({"type": "im_thread", "name": name,
                        "ok": True, "title": data.get("title") or name,
                        "total": data.get("total") or 0,
                        "rows": data.get("rows") or [], "ts": time.time()}, ensure_ascii=False))
                except Exception as exc:  # noqa: BLE001
                    await hub._send(ws, json.dumps({"type": "im_thread", "name": name,
                        "ok": False, "reason": f"{type(exc).__name__}: {exc}"[:160],
                        "rows": [], "ts": time.time()}, ensure_ascii=False))
            elif t == "im_text_send":
                text = str(msg.get("text") or "").strip()
                try:
                    from pulse.im_bridge import ImBridge
                    br = ImBridge()
                    res = br.send_message(text, confirm=True)
                    await hub._send(ws, json.dumps({"type": "im_sent_text", "ok": bool(res.get("ok")),
                        "detail": res.get("detail") or res.get("reason") or "",
                        "text": text, "ts": time.time()}, ensure_ascii=False))
                except Exception as exc:  # noqa: BLE001
                    await hub._send(ws, json.dumps({"type": "im_sent_text", "ok": False,
                        "detail": f"{type(exc).__name__}: {exc}"[:160], "text": text,
                        "ts": time.time()}, ensure_ascii=False))
            elif t == "im_history":
                await hub._send(ws, json.dumps({"type": "im_history",
                                               "messages": hub.store.im_history(int(msg.get("limit") or 200)),
                                               "ts": time.time()}, ensure_ascii=False))
            elif t == "anchors_list":
                from pulse import anchors as _anchors
                await hub._send(ws, json.dumps({
                    "type": "anchors_list",
                    "anchors": _anchors.list_anchors(),
                    "choices": _anchors.TAG_CHOICES,
                    "ts": time.time()}, ensure_ascii=False))
            elif t == "anchor_tag":
                from pulse import anchors as _anchors
                n = _anchors.set_tags(str(msg.get("target") or ""),
                                      list(msg.get("tags") or []))
                await hub._send(ws, json.dumps({
                    "type": "anchors_list", "updated": n,
                    "anchors": _anchors.list_anchors(),
                    "choices": _anchors.TAG_CHOICES,
                    "ts": time.time()}, ensure_ascii=False))
            elif t == "anchor_add":
                from pulse import anchors as _anchors
                try:
                    item = await asyncio.to_thread(_anchors.add, str(msg.get("url") or ""))
                    err = "" if item else "解析失败：只支持抖音主播主页 / 直播间链接"
                except Exception as exc:  # noqa: BLE001
                    item = None
                    err = f"{type(exc).__name__}: {exc}"[:160]
                await hub._send(ws, json.dumps({
                    "type": "anchors_list", "added": bool(item),
                    "error": err,
                    "anchors": _anchors.list_anchors(),
                    "choices": _anchors.TAG_CHOICES,
                    "ts": time.time()}, ensure_ascii=False))
            elif t == "aggregate":
                await hub._send(ws, json.dumps({
                    "type": "aggregate",
                    "rows": hub.store.aggregate_viewers(int(msg.get("limit") or 60)),
                    "stats": hub.store.stats(),
                    "ts": time.time()}, ensure_ascii=False))
            elif t == "rooms_history":
                rows = hub.store.recent_rooms(int(msg.get("limit") or 60))
                listening = set(hub.lives.keys())
                for r in rows:
                    r["listening"] = (r.get("room_id") in listening) or (r.get("web_rid") in listening)
                    r["live_target"] = r.get("web_rid") or r.get("room_id") or ""
                    if not r.get("viewer_count"):
                        try:
                            n = hub.store.room_viewer_count(r.get("room_id"))
                            r["viewer_count"] = int(n or 0)
                        except Exception:  # noqa: BLE001
                            r["viewer_count"] = 0
                    try:
                        from pulse import report as _report
                        meta = _report.report_meta(r.get("room_id"), out_dir=hub._report_dir())
                        r["has_report"] = bool(meta)
                        r["report_generated_at"] = int((meta or {}).get("generated_at") or 0)
                    except Exception:  # noqa: BLE001
                        r["has_report"] = False
                        r["report_generated_at"] = 0
                await hub._send(ws, json.dumps({"type": "rooms_history", "rooms": rows,
                                               "ts": time.time()}, ensure_ascii=False))
            elif t == "reports_list":
                from pulse import report as _report
                await hub._send(ws, json.dumps({
                    "type": "reports_list",
                    "reports": _report.list_reports(out_dir=hub._report_dir()),
                    "ts": time.time()}, ensure_ascii=False))
            elif t == "report_get":
                from pulse import report as _report
                room_id = str(msg.get("room_id") or "").strip()
                payload = _report.read_report(room_id, out_dir=hub._report_dir())
                if payload:
                    await hub._send(ws, json.dumps({
                        "type": "report", "ok": True, "room_id": room_id,
                        "report": {**payload["meta"], "text": payload["text"]},
                        "ts": time.time()}, ensure_ascii=False))
                else:
                    await hub._send(ws, json.dumps({
                        "type": "report", "ok": False, "room_id": room_id,
                        "reason": "这场还没有归档报告，点「生成报告」",
                        "ts": time.time()}, ensure_ascii=False))
            elif t == "report_generate":
                from pulse import report as _report
                room_id = str(msg.get("room_id") or "").strip()
                await ws.send(json.dumps({
                    "type": "report_busy", "room_id": room_id,
                    "ts": time.time()}, ensure_ascii=False))
                meta = await asyncio.to_thread(hub.archive_report, room_id, "manual")
                payload = _report.read_report(room_id, out_dir=hub._report_dir())
                await hub._send(ws, json.dumps({
                    "type": "report", "ok": bool(payload), "room_id": room_id,
                    "report": ({**(meta or {}), "text": payload.get("text") or ""} if payload else None),
                    "reason": "" if payload else "库里没有这个房间的数据",
                    "ts": time.time()}, ensure_ascii=False))
            elif t == "speech_used":
                viewer_key = str(msg.get("viewer_key") or "")
                text = str(msg.get("text") or "").strip()
                live_id = str(msg.get("live_id") or "")
                room_id = hub.room_ids.get(live_id) or ""
                if not room_id and viewer_key:
                    room_id = hub.store.latest_room_for_viewer(viewer_key)
                if room_id and text and viewer_key:
                    hub.store.record_speech_use(room_id, viewer_key,
                                                str(msg.get("scene") or ""), text)
            elif t == "pk_identity":
                await hub._send(ws, json.dumps({
                    "type": "pk_identity",
                    "rows": hub.store.pk_identity_rows(int(msg.get("limit") or 60)),
                    "stats": hub.store.stats(),
                    "ts": time.time()}, ensure_ascii=False))
            elif t == "stats":
                await hub._send(ws, json.dumps({"type": "stats", "stats": hub.store.stats(),
                                                "resolver": hub.resolver.stats_payload(),
                                                "ts": time.time()}, ensure_ascii=False))
            elif t == "resolver":
                await hub._send(ws, json.dumps({"type": "resolver",
                                                "resolver": hub.resolver.stats_payload(),
                                                "rooms": hub.rooms_payload(),
                                                "ts": time.time()}, ensure_ascii=False))
            elif t == "templates":
                await hub._send(ws, json.dumps({"type": "templates",
                                                "templates": hub.store.list_templates(),
                                                "ts": time.time()}, ensure_ascii=False))
            elif t == "template_add":
                hub.store.add_template(msg.get("scene") or "welcome",
                                       msg.get("template") or "", msg.get("tag") or "")
                await hub._send(ws, json.dumps({"type": "templates",
                                                "templates": hub.store.list_templates(),
                                                "ts": time.time()}, ensure_ascii=False))
            elif t == "template_update":
                hub.store.update_template(msg.get("id"), msg.get("template"),
                                          msg.get("enabled"), msg.get("tag"))
                await hub._send(ws, json.dumps({"type": "templates",
                                                "templates": hub.store.list_templates(),
                                                "ts": time.time()}, ensure_ascii=False))
            elif t == "rules":
                await hub._send(ws, json.dumps({"type": "rules", "rules": hub.rules_cfg,
                                                "ts": time.time()}, ensure_ascii=False))
            elif t == "rules_save":
                hub.rules_cfg.update(msg.get("rules") or {})
                rules.save_config(hub.rules_cfg)
                hub.push_viewers(hub.active_live, force=True) if hub.active_live else None
            elif t == "im_start":
                hub.start_im()
            elif t == "im_stop":
                hub.stop_im()
            elif t == "im_send":
                hub.im_send(msg.get("to") or "", msg.get("content") or "")
            elif t == "livebot_start":
                hub.livebot_start(msg.get("text") or "",
                                  max_rooms=int(msg.get("max_rooms") or 20),
                                  interval_min=float(msg.get("interval_min") or 12),
                                  interval_max=float(msg.get("interval_max") or 30),
                                  exclude=msg.get("exclude"),
                                  mode=msg.get("mode") or "recommend",
                                  targets=_split_targets(msg.get("targets")),
                                  skip=_split_targets(msg.get("skip")),
                                  dry_run=bool(msg.get("dry_run")))
            elif t == "livebot_stop":
                hub.livebot_stop_run()
            elif t == "livebot_status":
                await ws.send(json.dumps({"type": "livebot_state", **hub._livebot_public()},
                                         ensure_ascii=False))
            elif t == "crawl":
                hub.crawl(msg)
    finally:
        hub.unregister(ws)


_CTYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".png": "image/png",
    ".json": "application/json; charset=utf-8",
}


class StaticHandler(BaseHTTPRequestHandler):
    static_dir = STATIC_DIR

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path in ("/", ""):
            path = "/index.html"
        if path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        full = os.path.normpath(os.path.join(self.static_dir, path.lstrip("/")))
        if not full.startswith(self.static_dir) or not os.path.isfile(full):
            self.send_error(404)
            return
        try:
            with open(full, "rb") as f:
                body = f.read()
        except OSError:
            self.send_error(404)
            return
        ctype = _CTYPES.get(os.path.splitext(full)[1].lower(), "application/octet-stream")
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


async def _async_main(hub):
    import websockets
    hub.loop = asyncio.get_running_loop()
    async with websockets.serve(partial(ws_handler, hub), "0.0.0.0", WS_PORT):
        await asyncio.Future()  # 永久运行


def main():
    print("=" * 56)
    print("  Pulse Console · 直播数据监听与 AI 陪伴中台")
    print("=" * 56)
    print(f"  控制台页面 :  http://localhost:{HTTP_PORT}")
    print(f"  WebSocket  :  ws://localhost:{WS_PORT}/ws")

    httpd = ThreadingHTTPServer(("0.0.0.0", HTTP_PORT), StaticHandler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    hub = LiveHub()
    hub.auth = _try_load_auth()
    hub.main_auth = getattr(common_util, "dy_auth", None) or hub.auth
    hub.auth_ready = hub.auth is not None
    if hub.auth_ready:
        print("  已加载 .env 登录态 —— 可监听直播间 / 私信 / 数据采集")
        threading.Thread(target=hub.probe_auth, daemon=True).start()
        # 身份回填：库里 6.7k 条「有 sec_uid 但没解析过」的观众，后台慢慢补成真名
        hub.start_backfill()
        hub.start_watcher()
        hub.start_backend_sync()
    else:
        print("  未检测到 DY_COOKIES —— 页面为空态（无数据）。")
        print("  配置 .env 的 DY_COOKIES 后重启即可监听直播间、收发私信、采集数据。")
    stats = hub.store.stats()
    print(f"  本地库 : {stats['path']}（{stats['rooms']} 场 / {stats['viewers']} 人）")
    print("  按 Ctrl+C 退出")
    print("-" * 56)

    try:
        asyncio.run(_async_main(hub))
    except KeyboardInterrupt:
        pass
    finally:
        hub.resolver.stop()
        hub.store.close()


if __name__ == "__main__":
    main()
