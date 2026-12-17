# -*- coding: utf-8 -*-
"""Pulse Console 的 SQLite 持久化层。

设计要点：
    * 单写连接 + WAL + 线程锁：直播事件是高频写入，用队列攒批、1 秒 flush 一次，
      不让 protobuf 回调线程等磁盘。
    * 三层粒度：rooms（一场直播）/ visits（人 × 场）/ viewers（人，跨场身份登记）。
    * 身份表与行为表分开：viewers 存"这个人是谁"，visits 存"这场他干了什么"，
      这样同一个匿名身份证换场次还能接上。
    * 表结构全部 IF NOT EXISTS，可直接对老库增量升级。

路径：datas/pulse.db（.gitignore 已忽略 datas/）
"""
import csv
import json
import os
import sqlite3
import threading
import time

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DB = os.path.join(_ROOT, "datas", "pulse.db")

# 匿名用户的占位 uid：抖音在神秘人模式下把真实 uid 全部替换成这个值。
ANON_UID = "111111"

SCHEMA = """
CREATE TABLE IF NOT EXISTS rooms (
    room_id       TEXT PRIMARY KEY,
    title         TEXT DEFAULT '',
    anchor_uid    TEXT DEFAULT '',
    anchor_sec    TEXT DEFAULT '',
    anchor_name   TEXT DEFAULT '',
    first_seen    INTEGER DEFAULT 0,
    last_seen     INTEGER DEFAULT 0,
    peak_online   INTEGER DEFAULT 0,
    chat_count    INTEGER DEFAULT 0,
    gift_count    INTEGER DEFAULT 0,
    gift_diamond  INTEGER DEFAULT 0,
    event_count   INTEGER DEFAULT 0,
    viewer_count  INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS viewers (
    viewer_key       TEXT PRIMARY KEY,   -- u:<uid> / w:<webcast_uid> / s:<sec_uid> / n:<昵称>
    uid              TEXT DEFAULT '',
    sec_uid          TEXT DEFAULT '',
    webcast_uid      TEXT DEFAULT '',
    nickname         TEXT DEFAULT '',    -- 直播间里看到的显示名（可能脱敏）
    masked           INTEGER DEFAULT 0,  -- 1 = 神秘人 / 脱敏
    real_nickname    TEXT DEFAULT '',    -- 解析或标注出来的真实昵称
    identity_source  TEXT DEFAULT '',    -- profile | rank | manual
    identity_json    TEXT DEFAULT '',    -- 主页资料快照（JSON）
    pay_grade_level  INTEGER DEFAULT 0,  -- 消费等级（榜单 pay_grade.level）
    honor_level      INTEGER DEFAULT 0,  -- 荣誉等级（badge_image_list）
    fan_club_level   INTEGER DEFAULT 0,  -- 粉丝团等级
    follower_count   INTEGER DEFAULT -1,
    signature        TEXT DEFAULT '',
    note             TEXT DEFAULT '',
    first_seen       INTEGER DEFAULT 0,
    last_seen        INTEGER DEFAULT 0,
    seen_days        INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_viewers_uid ON viewers(uid);
CREATE INDEX IF NOT EXISTS idx_viewers_webcast ON viewers(webcast_uid);

CREATE TABLE IF NOT EXISTS visits (
    room_id      TEXT NOT NULL,
    viewer_key   TEXT NOT NULL,
    first_seen   INTEGER DEFAULT 0,
    last_seen    INTEGER DEFAULT 0,
    event_count  INTEGER DEFAULT 0,
    chat_count   INTEGER DEFAULT 0,
    gift_count   INTEGER DEFAULT 0,
    diamond      INTEGER DEFAULT 0,
    like_count   INTEGER DEFAULT 0,
    last_text    TEXT DEFAULT '',
    rank_no      INTEGER DEFAULT 0,   -- 榜单名次（0 = 没上榜）
    rank_score   INTEGER DEFAULT 0,   -- 榜单贡献分
    PRIMARY KEY (room_id, viewer_key)
);
CREATE INDEX IF NOT EXISTS idx_visits_viewer ON visits(viewer_key, last_seen);

CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    room_id     TEXT,
    viewer_key  TEXT,
    kind        TEXT,
    content     TEXT,
    gift_name   TEXT,
    diamond     INTEGER DEFAULT 0,
    ts          INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_events_room ON events(room_id, id);
CREATE INDEX IF NOT EXISTS idx_events_viewer ON events(viewer_key, id);

CREATE TABLE IF NOT EXISTS im_conversations (
    cid        TEXT PRIMARY KEY,
    name       TEXT DEFAULT '',
    last_msg   TEXT DEFAULT '',
    ts         INTEGER DEFAULT 0,
    avatar     TEXT DEFAULT '',
    raw        TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS im_messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT DEFAULT '',
    sender_id       TEXT DEFAULT '',
    msg_type        INTEGER DEFAULT 0,
    text            TEXT DEFAULT '',
    ts              INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_im_ts ON im_messages(ts);
CREATE TABLE IF NOT EXISTS speech_templates (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    scene     TEXT DEFAULT 'welcome',   -- welcome 欢迎 / qi Q人 / maintain 维护
    tag       TEXT DEFAULT '',          -- 命中标签（空 = 通用）
    template  TEXT NOT NULL,
    enabled   INTEGER DEFAULT 1
);

-- 话术使用记录：身份卡里点「复制」时写一条，单场报告里统计「话术使用」
CREATE TABLE IF NOT EXISTS speech_usage (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    room_id    TEXT DEFAULT '',
    viewer_key TEXT DEFAULT '',
    scene      TEXT DEFAULT '',
    text       TEXT DEFAULT '',
    ts         INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_speech_usage_room ON speech_usage(room_id, ts);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""

# 每个场次保留的原始事件条数（聊天/礼物用于"最近发言"与复盘，不需要无限留）
MAX_EVENTS_PER_ROOM = 4000

DEFAULT_TEMPLATES = [
    ("welcome", "", "欢迎 {name} 来到直播间，今天气色真好~"),
    ("welcome", "常客", "{name} 又来啦，今天想听哪首歌？还是老规矩给你留着~"),
    ("welcome", "大R", "{name} 大哥来了！刚上线就看到你，今天有想看的吗？"),
    ("welcome", "新客", "欢迎 {name}，第一次来吧？随便坐，想聊什么都行~"),
    ("qi", "", "{name}，最近在忙什么呀？上次你说的事后来怎么样了？"),
    ("qi", "常客", "{name}，好久没听你说话了，{topic} 这事你还关注吗？"),
    ("qi", "话痨", "{name} 今天怎么这么安静~ 你上次聊的 {topic} 我记着呢"),
    ("qi", "大R", "{name} 大哥，今天要不要一起看个热闹？"),
    ("maintain", "大R", "谢谢 {name} 一直照顾着，今天这点心意记下了，有个位置一直给你留~"),
    ("maintain", "大R", "{name} 大哥，上次的{gift}我还记着呢，今天人来就行，别破费"),
    ("maintain", "常客", "{name} 谢谢你天天来，直播间有你才热闹~"),
    ("maintain", "", "{name} 谢谢你陪到现在，早点休息，明天这个点见~"),
    ("maintain", "潜水", "{name}，看到你在~ 冒个泡嘛，不用刷礼物，聊聊天就好"),
]


def _now():
    return int(time.time())


class Store:
    """线程安全的 SQLite 封装。"""

    def __init__(self, path=None, flush_interval=1.0, autostart=True):
        self.path = path or DEFAULT_DB
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.executescript(SCHEMA)
            self._migrate()
            self._conn.commit()
            self._seed_templates()
        # 待写入缓冲
        self._events = []            # [(room_id, viewer_key, kind, content, gift_name, diamond, ts)]
        self._visits = {}            # (room_id, viewer_key) -> delta dict
        self._viewers = {}           # viewer_key -> viewer dict（后写覆盖）
        self._identity = {}          # viewer_key -> 身份字段缓存（跨 flush 保留，避免被事件覆盖）
        self._webcast_identity = {}  # webcast_uid -> (ts, identity)，同一人跨行复用身份
        self._rooms = {}             # room_id -> delta dict
        self._since_prune = 0
        self._flush_interval = flush_interval
        self._stop = threading.Event()
        self._thread = None
        if autostart:
            self.start()

    # ---------------- 生命周期 ----------------
    def _seed_templates(self):
        row = self._conn.execute("SELECT COUNT(*) AS n FROM speech_templates").fetchone()
        if row and row["n"]:
            return
        self._conn.executemany(
            "INSERT INTO speech_templates (scene, tag, template) VALUES (?,?,?)",
            DEFAULT_TEMPLATES,
        )
        self._conn.commit()

    def _migrate(self):
        """老库增量升级：补上后来加的列，不丢已有数据。"""
        wanted = {
            "visits": [("rank_no", "INTEGER DEFAULT 0"), ("rank_score", "INTEGER DEFAULT 0")],
            "viewers": [("seen_days", "INTEGER DEFAULT 0"), ("avatar", "TEXT DEFAULT ''"),
                        ("club_name", "TEXT DEFAULT ''"), ("club_level", "INTEGER DEFAULT 0")],
            "rooms": [("viewer_count", "INTEGER DEFAULT 0"), ("web_rid", "TEXT DEFAULT ''")],
        }
        for table, columns in wanted.items():
            try:
                existing = {row["name"] for row in
                            self._conn.execute(f"PRAGMA table_info({table})").fetchall()}
            except Exception:
                continue
            for name, ddl in columns:
                if name in existing:
                    continue
                try:
                    self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
                except Exception as exc:  # noqa: BLE001
                    print(f"[store] 迁移 {table}.{name} 失败: {exc}")

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._loop, daemon=True, name="pulse-store-flush")
        self._thread.start()

    def _loop(self):
        while not self._stop.wait(self._flush_interval):
            try:
                self.flush()
            except Exception as exc:  # noqa: BLE001
                print(f"[store] flush 失败: {type(exc).__name__}: {exc}")

    def close(self):
        self._stop.set()
        try:
            self.flush()
        finally:
            with self._lock:
                self._conn.close()

    # ---------------- 写入（缓冲） ----------------
    def ensure_room(self, room_id, title="", anchor_uid="", anchor_sec="", anchor_name="", web_rid=""):
        room_id = str(room_id or "").strip()
        if not room_id:
            return
        ts = _now()
        with self._lock:
            try:
                self._conn.execute(
                    "INSERT INTO rooms (room_id, title, anchor_uid, anchor_sec, anchor_name,"
                    " web_rid, first_seen, last_seen) VALUES (?,?,?,?,?,?,?,?)"
                    " ON CONFLICT(room_id) DO UPDATE SET"
                    " title=COALESCE(NULLIF(excluded.title,''), rooms.title),"
                    " anchor_uid=COALESCE(NULLIF(excluded.anchor_uid,''), rooms.anchor_uid),"
                    " anchor_sec=COALESCE(NULLIF(excluded.anchor_sec,''), rooms.anchor_sec),"
                    " anchor_name=COALESCE(NULLIF(excluded.anchor_name,''), rooms.anchor_name),"
                    " web_rid=COALESCE(NULLIF(excluded.web_rid,''), rooms.web_rid),"
                    " last_seen=excluded.last_seen",
                    (room_id, title or "", anchor_uid or "", anchor_sec or "", anchor_name or "",
                     web_rid or "", ts, ts),
                )
                self._conn.commit()
            except Exception as exc:  # noqa: BLE001
                print(f"[store] ensure_room 失败: {exc}")

    def record_event(self, room_id, viewer, event):
        """记一条直播事件。viewer 为 identity.normalize_user 的输出，event 是事件字典。

        规则：没消费等级、也没送礼的用户不记录（用户明确要求，长期生效）。
        """
        if not viewer or not viewer.get("viewer_key"):
            return
        # 只挡「完全无凭据」的噪音：没等级、没送礼、也没 uid/sec_uid
        if (not int(viewer.get("pay_grade_level") or 0)
                and not int((event or {}).get("diamond") or 0)
                and not viewer.get("uid") and not viewer.get("sec_uid")):
            return
        ts = int(event.get("ts") or _now())
        kind = (event.get("type") or "unknown").strip()
        diamond = 0
        gift_name = ""
        content = ""
        if kind == "gift":
            gift_name = (event.get("gift_name") or "").strip()
            diamond = int(event.get("diamond_count") or 0) * int(event.get("gift_count") or 0)
            content = gift_name
        elif kind == "chat":
            content = (event.get("content") or "").strip()
        elif kind == "like":
            content = str(int(event.get("count") or 0))
        with self._lock:
            viewer = self._merge_identity(viewer)
            self._viewers[viewer["viewer_key"]] = viewer
            key = (room_id, viewer["viewer_key"])
            d = self._visits.get(key)
            if d is None:
                d = self._visits[key] = {
                    "first_seen": ts, "last_seen": ts, "event_count": 0,
                    "chat_count": 0, "gift_count": 0, "diamond": 0,
                    "like_count": 0, "last_text": "",
                }
            d["last_seen"] = max(d["last_seen"], ts)
            if not d["first_seen"]:
                d["first_seen"] = ts
            d["first_seen"] = min(d["first_seen"], ts)
            d["event_count"] += 1
            if kind == "chat":
                d["chat_count"] += 1
                if content:
                    d["last_text"] = content[:120]
            elif kind == "gift":
                d["gift_count"] += int(event.get("gift_count") or 1)
                d["diamond"] += diamond
                if content:
                    d["last_text"] = f"🎁 {content}×{int(event.get('gift_count') or 1)}"
            elif kind == "like":
                d["like_count"] += int(event.get("count") or 1)
            self._events.append((room_id, viewer["viewer_key"], kind, content[:300], gift_name,
                                 diamond, ts))
            r = self._rooms.setdefault(room_id, {
                "chat_count": 0, "gift_count": 0, "gift_diamond": 0, "event_count": 0,
                "peak_online": 0, "viewer_count": 0, "last_seen": 0,
            })
            r["last_seen"] = max(r["last_seen"], ts)
            r["event_count"] += 1
            if kind == "chat":
                r["chat_count"] += 1
            elif kind == "gift":
                r["gift_count"] += 1
                r["gift_diamond"] += diamond
            if len(self._events) >= 400:
                self.flush()

    def record_room_stat(self, room_id, online=None, viewers=None):
        with self._lock:
            r = self._rooms.setdefault(room_id, {
                "chat_count": 0, "gift_count": 0, "gift_diamond": 0, "event_count": 0,
                "peak_online": 0, "viewer_count": 0, "last_seen": 0,
            })
            if online:
                r["peak_online"] = max(r["peak_online"], int(online))
            if viewers:
                r["viewer_count"] = max(r["viewer_count"], int(viewers))

    def record_viewer(self, viewer):
        """只更新身份登记（榜单/主页查到的资料），不记事件。

        规则（用户要求）：等级为 0 的用户不解析、不入库。
        例外：真的送了礼物（diamond>0）说明有消费，仍然保留。
        """
        if viewer and viewer.get("viewer_key"):
            if (not int(viewer.get("pay_grade_level") or 0)
                    and not int(viewer.get("diamond") or 0)
                    and not viewer.get("uid") and not viewer.get("sec_uid")):
                return
        if viewer and viewer.get("viewer_key"):
            with self._lock:
                key = viewer["viewer_key"]
                wc = viewer.get("webcast_uid") or ""
                if wc and key.startswith("w:"):
                    self._absorb_duplicate(key, wc)
                # PK 名单只有 uid：如果同一 uid 在别处已经拿到 sec_uid，就补过来
                if viewer.get("uid") and not viewer.get("sec_uid"):
                    self.bridge_by_uid(viewer.get("uid"), key)
                if viewer.get("club_name") or viewer.get("club_level"):
                    try:
                        self._conn.execute(
                            "update viewers set club_name=?, club_level=? where viewer_key=?",
                            (str(viewer.get("club_name") or "")[:20],
                             int(viewer.get("club_level") or 0), key))
                        self._conn.commit()
                    except Exception:  # noqa: BLE001
                        pass
                if viewer.get("avatar"):
                    try:
                        self._conn.execute("update viewers set avatar=? where viewer_key=?",
                                           (str(viewer["avatar"])[:300], key))
                        self._conn.commit()
                    except Exception:  # noqa: BLE001
                        pass
                self._identity[key] = dict(self._identity.get(key) or {}, **viewer)
                self._viewers[key] = dict(self._viewers.get(key) or {}, **viewer)

    def _absorb_duplicate(self, canon_key, webcast_uid):
        """写入时顺手合并：同一 webcast_uid 的老行（u:/s:）直接并进 w: 行。

        这样即使历史数据是 u: 前缀，新事件一进来就自动归一，不会再分裂。
        """
        try:
            with self._lock:
                rows = self._conn.execute(
                    "select viewer_key, real_nickname, sec_uid, uid, identity_source, signature,"
                    " follower_count, pay_grade_level, honor_level, fan_club_level, first_seen,"
                    " nickname from viewers where webcast_uid = ? and viewer_key <> ?",
                    (webcast_uid, canon_key)).fetchall()
                if not rows:
                    return 0
                moved = 0
                for r in rows:
                    old = r["viewer_key"]
                    # 身份字段优先保留有值的
                    self._conn.execute("""
                        insert into viewers (viewer_key, uid, sec_uid, webcast_uid, nickname, masked,
                            real_nickname, identity_source, pay_grade_level, honor_level, fan_club_level,
                            follower_count, signature, first_seen, last_seen)
                        values (?,?,?,?,'',0,?,?,?,?,?,?,?,?,?)
                        on conflict(viewer_key) do update set
                            real_nickname = case when viewers.real_nickname='' then excluded.real_nickname else viewers.real_nickname end,
                            sec_uid       = case when viewers.sec_uid='' then excluded.sec_uid else viewers.sec_uid end,
                            uid           = case when viewers.uid='' or viewers.uid='111111' then excluded.uid else viewers.uid end,
                            identity_source = case when viewers.identity_source='' then excluded.identity_source else viewers.identity_source end,
                            pay_grade_level = max(viewers.pay_grade_level, excluded.pay_grade_level),
                            honor_level = max(viewers.honor_level, excluded.honor_level),
                            fan_club_level = max(viewers.fan_club_level, excluded.fan_club_level),
                            follower_count = max(viewers.follower_count, excluded.follower_count),
                            first_seen = min(nullif(viewers.first_seen,0), nullif(excluded.first_seen,0))
                    """, (canon_key, r["uid"] or "", r["sec_uid"] or "", webcast_uid,
                          r["real_nickname"] or "", r["identity_source"] or "",
                          int(r["pay_grade_level"] or 0), int(r["honor_level"] or 0),
                          int(r["fan_club_level"] or 0), int(r["follower_count"] or -1),
                          r["signature"] or "", int(r["first_seen"] or 0), int(r["first_seen"] or 0)))
                    # visits 迁移（冲突合并计数）
                    for v in self._conn.execute("select * from visits where viewer_key = ?", (old,)).fetchall():
                        clash = self._conn.execute(
                            "select 1 from visits where room_id=? and viewer_key=?",
                            (v["room_id"], canon_key)).fetchone()
                        if clash:
                            self._conn.execute("""
                                update visits set
                                    first_seen=min(first_seen,?), last_seen=max(last_seen,?),
                                    event_count=event_count+?, chat_count=chat_count+?,
                                    gift_count=gift_count+?, diamond=diamond+?, like_count=like_count+?
                                where room_id=? and viewer_key=?""",
                                (v["first_seen"], v["last_seen"], v["event_count"], v["chat_count"],
                                 v["gift_count"], v["diamond"], v["like_count"], v["room_id"], canon_key))
                            self._conn.execute("delete from visits where room_id=? and viewer_key=?",
                                               (v["room_id"], old))
                        else:
                            self._conn.execute("update visits set viewer_key=? where room_id=? and viewer_key=?",
                                               (canon_key, v["room_id"], old))
                    self._conn.execute("update events set viewer_key=? where viewer_key=?", (canon_key, old))
                    self._conn.execute("delete from viewers where viewer_key=?", (old,))
                    self._identity.pop(old, None)
                    self._viewers.pop(old, None)
                    moved += 1
                self._conn.commit()
                self._webcast_identity.pop(webcast_uid, None)
                return moved
        except Exception:  # noqa: BLE001
            return 0

    def bridge_by_uid(self, uid, viewer_key):
        """uid ↔ sec_uid 搭桥。

        PK 名单只给 uid（没有 sec_uid），而在线观众列表常常同时给 uid + sec_uid。
        同一 uid 在别的行里已经拿到 sec_uid 时，把它补到这一行，等于用 PK 的 uid
        反查出了身份 —— 匿名房间里这是能自动补人的关键一步。
        """
        uid = str(uid or "").strip()
        if not uid or uid in ("0", "111111") or not viewer_key:
            return {}
        try:
            with self._lock:
                r = self._conn.execute(
                    """select real_nickname, sec_uid, identity_source, signature, follower_count,
                              webcast_uid, pay_grade_level
                       from viewers
                       where uid = ? and sec_uid <> ''
                       order by last_seen desc limit 1""", (uid,)).fetchone()
                if not r:
                    return {}
                data = dict(r)
                self._conn.execute(
                    """update viewers set
                          sec_uid = case when sec_uid = '' then ? else sec_uid end,
                          real_nickname = case when real_nickname = '' then ? else real_nickname end,
                          identity_source = case when identity_source = '' or identity_source = 'pk'
                                                 then ? else identity_source end,
                          signature = case when signature = '' then ? else signature end,
                          follower_count = case when follower_count < 0 then ? else follower_count end
                       where viewer_key = ?""",
                    (data.get("sec_uid") or "", data.get("real_nickname") or "",
                     data.get("identity_source") or "rank", data.get("signature") or "",
                     int(data.get("follower_count") or -1), viewer_key))
                self._conn.commit()
                return data
        except Exception:  # noqa: BLE001
            return {}

    def save_rank_scores(self, room_id, pairs):
        """把页面快照的本场贡献值落库（visits.rank_score）。"""
        if not room_id or not pairs:
            return
        with self._lock:
            for key, score in pairs:
                try:
                    self._conn.execute(
                        "update visits set rank_score=? where viewer_key=? and room_id=?",
                        (int(score), key, room_id))
                except Exception:  # noqa: BLE001
                    continue
            self._conn.commit()

    def bridge_anon_batch(self, limit=2000):
        """主动搭桥：匿名观众（无 sec_uid）若其 webcast_uid 在别处已破解，就抄过来。

        纯本地 SQL 关联，不发请求 —— 相当于把历史上「同一个人的另一次现身」
        当作证据链。返回 (扫描数, 成功数)。
        """
        with self._lock:
            rows = self._conn.execute(
                """select viewer_key, webcast_uid from viewers
                   where ifnull(sec_uid,'') = '' and ifnull(webcast_uid,'') <> ''
                     and ifnull(real_nickname,'') = ''
                     and ifnull(pay_grade_level,0) > 0
                   limit ?""", (int(limit),)).fetchall()
        scanned = len(rows)
        fixed = 0
        for r in rows:
            try:
                data = self.identity_by_webcast(r["webcast_uid"])
                if not data or not (data.get("sec_uid") or data.get("real_nickname")):
                    continue
                with self._lock:
                    self._conn.execute(
                        """update viewers set
                             sec_uid = case when ifnull(sec_uid,'')='' then ? else sec_uid end,
                             uid = case when ifnull(uid,'') in ('','0','111111') then ? else uid end,
                             real_nickname = case when ifnull(real_nickname,'')='' then ? else real_nickname end,
                             identity_source = case when ifnull(identity_source,'')='' then 'bridge' else identity_source end
                           where viewer_key = ?""",
                        (data.get("sec_uid") or "", data.get("uid") or "",
                         data.get("real_nickname") or "", r["viewer_key"]))
                    self._conn.commit()
                fixed += 1
            except Exception:  # noqa: BLE001
                continue
        return scanned, fixed

    def identity_by_webcast(self, webcast_uid):
        """同一个 webcast_uid 在别的行里已经解析出真实身份时，把它捞回来。

        同一个人可能有两行：
            w:<webcast_uid>  匿名房间来的，只有脱敏名
            u:<uid>          普通房间来的，已解析出真实昵称 + sec_uid
        两行的 webcast_uid 相同，身份要互相补，否则界面永远显示匿名。
        """
        if not webcast_uid:
            return {}
        now = time.time()
        hit = self._webcast_identity.get(webcast_uid)
        if hit and now - hit[0] < 60:
            return hit[1]
        row = {}
        try:
            with self._lock:
                cur = self._conn.execute(
                    """
                    select real_nickname, sec_uid, uid, identity_source, signature,
                           follower_count, pay_grade_level, honor_level, fan_club_level
                    from viewers
                    where webcast_uid = ? and real_nickname <> ''
                    order by pay_grade_level desc, last_seen desc
                    limit 1
                    """, (webcast_uid,))
                r = cur.fetchone()
                row = dict(r) if r else {}
        except Exception:  # noqa: BLE001
            row = {}
        self._webcast_identity[webcast_uid] = (now, row)
        return row

    def propagate_identity(self, webcast_uid, real_nickname="", sec_uid="", uid="",
                           signature="", follower_count=-1, identity_source="profile"):
        """把刚解析出的身份同步到同一 webcast_uid 的所有行，并立刻落盘。

        界面读的是 `w:<webcast_uid>` 那行，解析结果却写在 `u:<uid>` 行 ——
        不横向同步的话，界面上永远是匿名。
        """
        if not webcast_uid:
            return 0
        n = 0
        try:
            with self._lock:
                cur = self._conn.execute(
                    """
                    update viewers set
                        real_nickname = case when real_nickname = '' then ? else real_nickname end,
                        sec_uid       = case when sec_uid = '' then ? else sec_uid end,
                        uid           = case when uid = '' or uid = '111111' then ? else uid end,
                        signature     = case when signature = '' then ? else signature end,
                        identity_source = case when identity_source = '' then ? else identity_source end,
                        follower_count  = case when follower_count < 0 then ? else follower_count end
                    where webcast_uid = ?
                    """,
                    (real_nickname or "", sec_uid or "", uid or "",
                     signature or "", identity_source or "profile",
                     int(follower_count if follower_count is not None else -1),
                     webcast_uid))
                n = cur.rowcount or 0
                self._conn.commit()
        except Exception:  # noqa: BLE001
            return 0
        self._webcast_identity.pop(webcast_uid, None)
        return n

    def _merge_identity(self, viewer):
        """事件里的 viewer 只有直播显示名，别把已解析的真实身份覆盖掉。"""
        cached = self._identity.get(viewer.get("viewer_key")) or {}
        merged = dict(viewer)
        if not merged.get("real_nickname") and merged.get("webcast_uid"):
            sib = self.identity_by_webcast(merged["webcast_uid"])
            if sib and sib.get("real_nickname"):
                cached = dict(sib, **cached) if cached else sib
        if not cached:
            return viewer
        for field in ("real_nickname", "identity_source", "identity_json", "signature",
                      "note", "uid", "sec_uid", "webcast_uid", "nickname"):
            if not merged.get(field):
                merged[field] = cached.get(field) or merged.get(field) or ""
        if merged.get("follower_count") in (None, -1):
            merged["follower_count"] = cached.get("follower_count", -1)
        merged["pay_grade_level"] = max(int(merged.get("pay_grade_level") or 0),
                                        int(cached.get("pay_grade_level") or 0))
        merged["honor_level"] = max(int(merged.get("honor_level") or 0),
                                    int(cached.get("honor_level") or 0))
        merged["fan_club_level"] = max(int(merged.get("fan_club_level") or 0),
                                       int(cached.get("fan_club_level") or 0))
        return merged

    def record_rank(self, room_id, row):
        """记一条榜单数据：这个人可能从没发过弹幕，但榜单上有他。

        名次/分数写进 visits（榜是"这场"的属性），身份字段写进 viewers。
        """
        key = (row or {}).get("viewer_key")
        if not room_id or not key:
            return
        ts = _now()
        viewer = {
            "viewer_key": key,
            "uid": row.get("uid") or "",
            "sec_uid": row.get("sec_uid") or "",
            "webcast_uid": row.get("webcast_uid") or "",
            "nickname": row.get("nickname") or "",
            "masked": bool(row.get("masked")),
            "real_nickname": "",
            "identity_source": "",
            "pay_grade_level": int(row.get("pay_grade_level") or 0),
            "honor_level": int(row.get("honor_level") or 0),
            "fan_club_level": int(row.get("fan_club_level") or 0),
            "follower_count": -1,
            "signature": "",
            "note": "",
            "first_seen": ts,
            "last_seen": ts,
        }
        with self._lock:
            viewer = self._merge_identity(viewer)
            self._identity[key] = dict(self._identity.get(key) or {}, **viewer)
            self._viewers[key] = dict(self._viewers.get(key) or {}, **viewer)
            try:
                self._conn.execute(
                    "INSERT INTO visits (room_id, viewer_key, first_seen, last_seen,"
                    " rank_no, rank_score) VALUES (?,?,?,?,?,?)"
                    " ON CONFLICT(room_id, viewer_key) DO UPDATE SET"
                    " last_seen=MAX(visits.last_seen, excluded.last_seen),"
                    " rank_no=CASE WHEN excluded.rank_no > 0 THEN excluded.rank_no"
                    "     ELSE visits.rank_no END,"
                    " rank_score=MAX(visits.rank_score, excluded.rank_score)",
                    (room_id, key, ts, ts, int(row.get("rank_no") or 0),
                     int(row.get("rank_score") or 0)),
                )
                self._conn.commit()
            except Exception as exc:  # noqa: BLE001
                print(f"[store] 榜单入库失败: {exc}")

    # ---------------- flush ----------------
    def flush(self):
        with self._lock:
            events, self._events = self._events, []
            visits, self._visits = self._visits, {}
            viewers, self._viewers = self._viewers, {}
            rooms, self._rooms = self._rooms, {}
        if not (events or visits or viewers or rooms):
            return
        ts = _now()
        with self._lock:
            try:
                if rooms:
                    self._conn.executemany(
                        "INSERT INTO rooms (room_id, last_seen, chat_count, gift_count,"
                        " gift_diamond, event_count, peak_online, viewer_count)"
                        " VALUES (?,?,?,?,?,?,?,?)"
                        " ON CONFLICT(room_id) DO UPDATE SET"
                        " last_seen=MAX(rooms.last_seen, excluded.last_seen),"
                        " chat_count=rooms.chat_count+excluded.chat_count,"
                        " gift_count=rooms.gift_count+excluded.gift_count,"
                        " gift_diamond=rooms.gift_diamond+excluded.gift_diamond,"
                        " event_count=rooms.event_count+excluded.event_count,"
                        " peak_online=MAX(rooms.peak_online, excluded.peak_online),"
                        " viewer_count=MAX(rooms.viewer_count, excluded.viewer_count)",
                        [(rid, d["last_seen"] or ts, d["chat_count"], d["gift_count"],
                          d["gift_diamond"], d["event_count"], d["peak_online"],
                          d["viewer_count"]) for rid, d in rooms.items()],
                    )
                if viewers:
                    self._conn.executemany(
                        "INSERT INTO viewers (viewer_key, uid, sec_uid, webcast_uid, nickname,"
                        " masked, real_nickname, identity_source, identity_json, pay_grade_level,"
                        " honor_level, fan_club_level, follower_count, signature, note,"
                        " first_seen, last_seen)"
                        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
                        " ON CONFLICT(viewer_key) DO UPDATE SET"
                        " uid=CASE WHEN excluded.uid NOT IN ('','0','111111')"
                        "     THEN excluded.uid ELSE viewers.uid END,"
                        " sec_uid=COALESCE(NULLIF(excluded.sec_uid,''), viewers.sec_uid),"
                        " webcast_uid=COALESCE(NULLIF(excluded.webcast_uid,''), viewers.webcast_uid),"
                        " nickname=COALESCE(NULLIF(excluded.nickname,''), viewers.nickname),"
                        " masked=excluded.masked,"
                        " real_nickname=COALESCE(NULLIF(excluded.real_nickname,''), viewers.real_nickname),"
                        " identity_source=COALESCE(NULLIF(excluded.identity_source,''), viewers.identity_source),"
                        " identity_json=COALESCE(NULLIF(excluded.identity_json,''), viewers.identity_json),"
                        " pay_grade_level=MAX(viewers.pay_grade_level, excluded.pay_grade_level),"
                        " honor_level=MAX(viewers.honor_level, excluded.honor_level),"
                        " fan_club_level=MAX(viewers.fan_club_level, excluded.fan_club_level),"
                        " follower_count=CASE WHEN excluded.follower_count >= 0"
                        "     THEN excluded.follower_count ELSE viewers.follower_count END,"
                        " signature=COALESCE(NULLIF(excluded.signature,''), viewers.signature),"
                        " note=COALESCE(NULLIF(excluded.note,''), viewers.note),"
                        " first_seen=CASE WHEN viewers.first_seen=0 THEN excluded.first_seen"
                        "     ELSE MIN(viewers.first_seen, excluded.first_seen) END,"
                        " last_seen=MAX(viewers.last_seen, excluded.last_seen)",
                        [self._viewer_row(v) for v in viewers.values()],
                    )
                if visits:
                    self._conn.executemany(
                        "INSERT INTO visits (room_id, viewer_key, first_seen, last_seen,"
                        " event_count, chat_count, gift_count, diamond, like_count, last_text)"
                        " VALUES (?,?,?,?,?,?,?,?,?,?)"
                        " ON CONFLICT(room_id, viewer_key) DO UPDATE SET"
                        " first_seen=CASE WHEN visits.first_seen=0 THEN excluded.first_seen"
                        "     ELSE MIN(visits.first_seen, excluded.first_seen) END,"
                        " last_seen=MAX(visits.last_seen, excluded.last_seen),"
                        " event_count=visits.event_count+excluded.event_count,"
                        " chat_count=visits.chat_count+excluded.chat_count,"
                        " gift_count=visits.gift_count+excluded.gift_count,"
                        " diamond=visits.diamond+excluded.diamond,"
                        " like_count=visits.like_count+excluded.like_count,"
                        " last_text=COALESCE(NULLIF(excluded.last_text,''), visits.last_text)",
                        [(rid, vk, d["first_seen"], d["last_seen"], d["event_count"],
                          d["chat_count"], d["gift_count"], d["diamond"], d["like_count"],
                          d["last_text"]) for (rid, vk), d in visits.items()],
                    )
                if events:
                    self._conn.executemany(
                        "INSERT INTO events (room_id, viewer_key, kind, content, gift_name,"
                        " diamond, ts) VALUES (?,?,?,?,?,?,?)",
                        events,
                    )
                    self._since_prune += len(events)
                self._conn.commit()
            except Exception as exc:  # noqa: BLE001
                print(f"[store] 写入失败: {type(exc).__name__}: {exc}")
                try:
                    self._conn.rollback()
                except Exception:
                    pass
        if self._since_prune >= MAX_EVENTS_PER_ROOM:
            self._since_prune = 0
            try:
                self.prune()
            except Exception as exc:  # noqa: BLE001
                print(f"[store] prune 失败: {exc}")

    @staticmethod
    def _viewer_row(v):
        return (
            v.get("viewer_key"), v.get("uid", ""), v.get("sec_uid", ""),
            v.get("webcast_uid", ""), v.get("nickname", ""),
            1 if v.get("masked") else 0, v.get("real_nickname", ""),
            v.get("identity_source", ""), v.get("identity_json", ""),
            int(v.get("pay_grade_level") or 0), int(v.get("honor_level") or 0),
            int(v.get("fan_club_level") or 0), int(v.get("follower_count") if v.get("follower_count") is not None else -1),
            v.get("signature", ""), v.get("note", ""),
            int(v.get("first_seen") or _now()), int(v.get("last_seen") or _now()),
        )

    def prune(self):
        """每个场次只保留最近 MAX_EVENTS_PER_ROOM 条事件。"""
        with self._lock:
            rows = self._conn.execute(
                "SELECT room_id, COUNT(*) AS n FROM events GROUP BY room_id").fetchall()
            for row in rows:
                if row["n"] <= MAX_EVENTS_PER_ROOM:
                    continue
                self._conn.execute(
                    "DELETE FROM events WHERE room_id=? AND id NOT IN"
                    " (SELECT id FROM events WHERE room_id=? ORDER BY id DESC LIMIT ?)",
                    (row["room_id"], row["room_id"], MAX_EVENTS_PER_ROOM))
            self._conn.commit()

    # ---------------- 查询 ----------------
    def room_viewers(self, room_id, limit=300):
        since = _now() - 30 * 86400
        with self._lock:
            rows = self._conn.execute(
                "SELECT v.viewer_key, v.uid, v.avatar, v.club_name, v.club_level, v.sec_uid, v.webcast_uid, v.nickname, v.masked,"
                " v.real_nickname, v.identity_source, v.pay_grade_level, v.honor_level,"
                " v.fan_club_level, v.follower_count, v.signature, v.note, v.first_seen,"
                " s.first_seen AS s_first, s.last_seen AS s_last, s.event_count, s.chat_count,"
                " s.gift_count, s.diamond, s.like_count, s.last_text,"
                " s.rank_no, s.rank_score,"
                " (SELECT COUNT(*) FROM visits x WHERE x.viewer_key=v.viewer_key"
                "   AND x.last_seen>=?) AS visits_30d,"
                " (SELECT COALESCE(SUM(x.diamond),0) FROM visits x WHERE x.viewer_key=v.viewer_key"
                "   AND x.last_seen>=?) AS diamond_30d"
                " FROM visits s JOIN viewers v ON v.viewer_key=s.viewer_key"
                " WHERE s.room_id=?"
                " ORDER BY (CASE WHEN s.rank_score > s.diamond THEN s.rank_score"
                "                ELSE s.diamond END) DESC,"
                "          s.rank_no ASC, s.event_count DESC LIMIT ?",
                (since, since, room_id, limit)).fetchall()
        return [dict(r) for r in rows]

    def room_viewer_count(self, room_id):
        """这场直播出现过多少人（不受列表 LIMIT 影响）。"""
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM visits WHERE room_id=?", (room_id,)).fetchone()
        return int(row["n"]) if row else 0

    def visit_detail(self, room_id, viewer_key):
        """某个人在某一场的具体数字（平台贡献 / 我们看到的礼物 / 发言）。"""
        if not room_id:
            return {}
        with self._lock:
            row = self._conn.execute(
                "SELECT first_seen, last_seen, event_count, chat_count, gift_count,"
                " diamond, like_count, rank_no, rank_score, last_text"
                " FROM visits WHERE room_id=? AND viewer_key=?",
                (room_id, viewer_key)).fetchone()
        return dict(row) if row else {}

    def viewer(self, viewer_key):
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM viewers WHERE viewer_key=?", (viewer_key,)).fetchone()
        return dict(row) if row else None

    def viewer_detail(self, viewer_key, chat_limit=5):
        since = _now() - 30 * 86400
        with self._lock:
            row = self._conn.execute(
                "SELECT v.*, (SELECT COUNT(*) FROM visits x WHERE x.viewer_key=v.viewer_key"
                "   AND x.last_seen>=?) AS visits_30d,"
                " (SELECT COALESCE(SUM(x.diamond),0) FROM visits x WHERE x.viewer_key=v.viewer_key"
                "   AND x.last_seen>=?) AS diamond_30d,"
                " (SELECT COALESCE(SUM(x.chat_count),0) FROM visits x WHERE x.viewer_key=v.viewer_key"
                "   AND x.last_seen>=?) AS chat_30d"
                " FROM viewers v WHERE v.viewer_key=?",
                (since, since, since, viewer_key)).fetchone()
            if not row:
                return None
            visits = self._conn.execute(
                "SELECT s.room_id, s.first_seen, s.last_seen, s.event_count, s.chat_count,"
                " s.gift_count, s.diamond, s.like_count, s.last_text, r.title"
                " FROM visits s LEFT JOIN rooms r ON r.room_id=s.room_id"
                " WHERE s.viewer_key=? ORDER BY s.last_seen DESC LIMIT 20",
                (viewer_key,)).fetchall()
            chats = self._conn.execute(
                "SELECT content, ts FROM events WHERE viewer_key=? AND kind='chat'"
                " ORDER BY id DESC LIMIT ?", (viewer_key, chat_limit)).fetchall()
            gifts = self._conn.execute(
                "SELECT gift_name, diamond, ts FROM events WHERE viewer_key=? AND kind='gift'"
                " ORDER BY id DESC LIMIT 20", (viewer_key,)).fetchall()
        out = dict(row)
        out["visits"] = [dict(r) for r in visits]
        out["recent_chats"] = [{"content": r["content"], "ts": r["ts"]} for r in chats]
        gift_stats = {}
        for g in gifts:
            name = g["gift_name"] or "礼物"
            item = gift_stats.setdefault(name, {"name": name, "count": 0, "diamond": 0})
            item["count"] += 1
            item["diamond"] += int(g["diamond"] or 0)
        out["gift_stats"] = sorted(gift_stats.values(), key=lambda x: -x["diamond"])[:8]
        return out

    def viewer_history(self, viewer_key, days=30):
        since = _now() - days * 86400
        with self._lock:
            rows = self._conn.execute(
                "SELECT s.room_id, r.title, s.first_seen, s.last_seen, s.chat_count,"
                " s.gift_count, s.diamond FROM visits s LEFT JOIN rooms r ON r.room_id=s.room_id"
                " WHERE s.viewer_key=? AND s.last_seen>=? ORDER BY s.last_seen DESC",
                (viewer_key, since)).fetchall()
        return [dict(r) for r in rows]

    def room_summary(self, room_id):
        with self._lock:
            row = self._conn.execute("SELECT * FROM rooms WHERE room_id=?", (room_id,)).fetchone()
        return dict(row) if row else None

    def import_conversations(self, rows):
        """导入会话列表（从浏览器页面导出的 JSON），按 cid 覆盖更新。"""
        n = 0
        with self._lock:
            for r in rows or []:
                if not isinstance(r, dict):
                    continue
                cid = str(r.get("cid") or r.get("conversation_id") or r.get("name") or "").strip()
                if not cid:
                    continue
                self._conn.execute(
                    "insert into im_conversations (cid, name, last_msg, ts, avatar, raw)"
                    " values (?,?,?,?,?,?) on conflict(cid) do update set"
                    " name=excluded.name, last_msg=excluded.last_msg, ts=excluded.ts,"
                    " avatar=excluded.avatar, raw=excluded.raw",
                    (cid, str(r.get("name") or "")[:80], str(r.get("last_msg") or "")[:300],
                     int(r.get("ts") or 0), str(r.get("avatar") or "")[:300],
                     json.dumps(r, ensure_ascii=False)[:2000]))
                n += 1
            self._conn.commit()
        return n

    def list_conversations(self, limit=200):
        with self._lock:
            rows = self._conn.execute(
                "select cid, name, last_msg, ts, avatar from im_conversations"
                " order by ts desc limit ?", (int(limit),)).fetchall()
        return [dict(r) for r in rows]

    def save_im_message(self, data):
        """私信落到库里：私信面板关掉/刷新后还能看到历史。"""
        if not isinstance(data, dict):
            return
        text = str(data.get("text") or "")
        if not text:
            ct = data.get("content")
            if isinstance(ct, dict):
                text = str(ct.get("text") or ct.get("raw") or "")[:500]
            elif ct is not None:
                text = str(ct)[:500]
        with self._lock:
            self._conn.execute(
                "insert into im_messages (conversation_id, sender_id, msg_type, text, ts)"
                " values (?,?,?,?,?)",
                (str(data.get("conversation_id") or ""), str(data.get("sender_id") or ""),
                 int(data.get("message_type") or 0), text[:1000], int(data.get("ts") or _now())))
            self._conn.commit()

    def im_history(self, limit=200):
        with self._lock:
            rows = self._conn.execute(
                "select conversation_id, sender_id, msg_type, text, ts from im_messages"
                " order by id desc limit ?", (int(limit),)).fetchall()
        return [dict(r) for r in reversed(rows)]

    def aggregate_viewers(self, limit=50):
        """跨房间汇总：按 viewer_key 合并多场数据（同一个人在不同房间自动合并）。

        返回按累计钻石倒序的头部用户；同一个人只看一行。
        """
        with self._lock:
            rows = self._conn.execute(
                """
                select v.viewer_key, v.nickname, v.real_nickname, v.sec_uid, v.uid,
                       v.masked, v.pay_grade_level, v.identity_source,
                       count(distinct s.room_id) as rooms,
                       sum(s.event_count) as events,
                       sum(s.chat_count) as chats,
                       sum(s.gift_count) as gifts,
                       sum(s.diamond) as diamond,
                       max(s.last_seen) as last_seen
                from visits s join viewers v on v.viewer_key = s.viewer_key
                group by s.viewer_key
                order by diamond desc, chats desc, last_seen desc
                limit ?
                """, (int(limit),)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["name"] = d.get("real_nickname") or d.get("nickname") or "匿名"
            out.append(d)
        return out

    def recent_rooms(self, limit=30):
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM rooms ORDER BY last_seen DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def set_identity(self, viewer_key, real_nickname="", source="manual", uid="", sec_uid="",
                     profile=None, note=None, pay_grade_level=None, honor_level=None,
                     fan_club_level=None):
        payload = {
            "viewer_key": viewer_key,
            "real_nickname": real_nickname or "",
            "identity_source": source or "manual",
            "uid": uid or "",
            "sec_uid": sec_uid or "",
            "identity_json": "",
            "follower_count": -1,
            "signature": "",
            "note": note if note is not None else "",
            "pay_grade_level": pay_grade_level or 0,
            "honor_level": honor_level or 0,
            "fan_club_level": fan_club_level or 0,
        }
        if profile:
            payload["identity_json"] = json.dumps(profile, ensure_ascii=False)[:4000]
            payload["follower_count"] = int(profile.get("follower_count") or -1)
            payload["signature"] = (profile.get("signature") or "")[:200]
            if not payload["real_nickname"]:
                payload["real_nickname"] = (profile.get("nickname") or "")[:60]
        payload["first_seen"] = payload["last_seen"] = _now()
        with self._lock:
            self._conn.execute(
                "UPDATE viewers SET real_nickname=COALESCE(NULLIF(?,''), real_nickname),"
                " identity_source=?, uid=CASE WHEN ? NOT IN ('','0','111111') THEN ? ELSE uid END,"
                " sec_uid=COALESCE(NULLIF(?,''), sec_uid),"
                " identity_json=COALESCE(NULLIF(?,''), identity_json),"
                " pay_grade_level=MAX(pay_grade_level, ?), honor_level=MAX(honor_level, ?),"
                " fan_club_level=MAX(fan_club_level, ?),"
                " follower_count=CASE WHEN ? >= 0 THEN ? ELSE follower_count END,"
                " signature=COALESCE(NULLIF(?,''), signature), note=COALESCE(NULLIF(?,''), note),"
                " last_seen=? WHERE viewer_key=?",
                (payload["real_nickname"], payload["identity_source"], payload["uid"],
                 payload["uid"], payload["sec_uid"], payload["identity_json"],
                 payload["pay_grade_level"], payload["honor_level"], payload["fan_club_level"],
                 payload["follower_count"], payload["follower_count"], payload["signature"],
                 payload["note"], _now(), viewer_key),
            )
            self._conn.commit()
        with self._lock:
            row = self.viewer(viewer_key)
            if row:
                self._identity[viewer_key] = dict(self._identity.get(viewer_key) or {}, **row)
        return self.viewer(viewer_key)

    # ---------------- 话术模板 ----------------
    def list_templates(self, scene=None):
        sql = "SELECT * FROM speech_templates WHERE enabled=1"
        args = []
        if scene:
            sql += " AND scene=?"
            args.append(scene)
        sql += " ORDER BY scene, id"
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        return [dict(r) for r in rows]

    def add_template(self, scene, template, tag=""):
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO speech_templates (scene, tag, template) VALUES (?,?,?)",
                (scene, tag, template))
            self._conn.commit()
        return cur.lastrowid

    def update_template(self, tid, template=None, enabled=None, tag=None):
        sets, args = [], []
        if template is not None:
            sets.append("template=?")
            args.append(template)
        if enabled is not None:
            sets.append("enabled=?")
            args.append(1 if enabled else 0)
        if tag is not None:
            sets.append("tag=?")
            args.append(tag)
        if not sets:
            return False
        args.append(tid)
        with self._lock:
            self._conn.execute(f"UPDATE speech_templates SET {','.join(sets)} WHERE id=?", args)
            self._conn.commit()
        return True

    # ---------------- 话术使用（单场报告用） ----------------
    def record_speech_use(self, room_id, viewer_key, scene="", text="", ts=None):
        """记一次「复制话术」。只有前端真实点击才会调用，不伪造使用记录。"""
        room_id = str(room_id or "").strip()
        if not room_id:
            return False
        with self._lock:
            self._conn.execute(
                "INSERT INTO speech_usage (room_id, viewer_key, scene, text, ts)"
                " VALUES (?,?,?,?,?)",
                (room_id, str(viewer_key or ""), str(scene or "")[:20],
                 str(text or "")[:500], int(ts or _now())))
            self._conn.commit()
        return True

    def speech_usage(self, room_id=None, limit=200):
        sql = "SELECT * FROM speech_usage"
        args = []
        if room_id:
            sql += " WHERE room_id=?"
            args.append(str(room_id))
        sql += " ORDER BY ts DESC, id DESC LIMIT ?"
        args.append(int(limit))
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        return [dict(r) for r in rows]

    def latest_room_for_viewer(self, viewer_key):
        """这个观众最近出现在哪个 room_id（前端没带 live_id 时兜底用）。"""
        if not viewer_key:
            return ""
        with self._lock:
            row = self._conn.execute(
                "SELECT room_id FROM visits WHERE viewer_key=? ORDER BY last_seen DESC LIMIT 1",
                (str(viewer_key),)).fetchone()
        return row["room_id"] if row else ""

    # ---------------- 导出 ----------------
    def export_csv(self, path):
        """导出身份表 + 每场行为，便于跨机器迁移。"""
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with self._lock:
            rows = self._conn.execute("SELECT * FROM viewers ORDER BY last_seen DESC").fetchall()
        with open(path, "w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.writer(fh)
            if rows:
                writer.writerow(rows[0].keys())
                for row in rows:
                    writer.writerow([row[k] for k in rows[0].keys()])
        return len(rows)

    def pk_identity_rows(self, limit=60):
        """PK 通道拿到的真实 UID 清单：谁还没搭桥、谁已经有真名。

        返回每条包含 uid / 直播间显示名 / 是否已有 sec_uid / 真实昵称 /
        最近出现时间 / 在哪些房间出现过。
        """
        out = []
        with self._lock:
            rows = self._conn.execute(
                """
                select v.uid, v.nickname, v.real_nickname, v.sec_uid, v.identity_source,
                       v.pay_grade_level, v.last_seen,
                       (select count(distinct s.room_id) from visits s where s.viewer_key = v.viewer_key) as rooms,
                       (select group_concat(distinct s.room_id) from visits s where s.viewer_key = v.viewer_key) as room_ids
                from viewers v
                where v.identity_source in ('pk','pk_rank') and v.uid not in ('','0','111111')
                order by (v.real_nickname <> '') desc, v.last_seen desc
                limit ?
                """, (int(limit),)).fetchall()
            for r in rows:
                d = dict(r)
                d["bridged"] = bool(d.get("sec_uid"))
                d["resolved"] = bool(d.get("real_nickname"))
                d.pop("sec_uid", None)
                out.append(d)
        return out

    def queue_counts(self):
        """队列口径：可解析 / 等搭桥（有 webcast_uid 没 sec_uid）/ 完全无凭据。"""
        with self._lock:
            def c(sql):
                return self._conn.execute(sql).fetchone()[0]
            base = ("from viewers where ifnull(real_nickname,'')=''"
                    " and ifnull(pay_grade_level,0)>0")
            return {
                "resolvable": c("select count(*) " + base + " and ifnull(sec_uid,'')<>''"),
                "bridge_wait": c("select count(*) " + base +
                                 " and ifnull(sec_uid,'')='' and ifnull(webcast_uid,'')<>''"),
                "no_proof": c("select count(*) " + base +
                              " and ifnull(sec_uid,'')='' and ifnull(webcast_uid,'')=''"),
            }

    def stats(self):
        with self._lock:
            rooms = self._conn.execute("SELECT COUNT(*) AS n FROM rooms").fetchone()["n"]
            viewers = self._conn.execute("SELECT COUNT(*) AS n FROM viewers").fetchone()["n"]
            visits = self._conn.execute("SELECT COUNT(*) AS n FROM visits").fetchone()["n"]
            events = self._conn.execute("SELECT COUNT(*) AS n FROM events").fetchone()["n"]
            identified = self._conn.execute(
                "SELECT COUNT(*) AS n FROM viewers WHERE identity_source != ''").fetchone()["n"]
            # PK 通道战果：拿到多少真实 uid / 其中搭桥到 sec_uid / 已解析出真名
            pk_uids = self._conn.execute(
                "SELECT COUNT(*) AS n FROM viewers "
                "WHERE identity_source IN ('pk','pk_rank') AND uid NOT IN ('','0','111111')").fetchone()["n"]
            pk_bridged = self._conn.execute(
                "SELECT COUNT(*) AS n FROM viewers "
                "WHERE identity_source IN ('pk','pk_rank','rank') AND uid NOT IN ('','0','111111') "
                "AND sec_uid != ''").fetchone()["n"]
            pk_resolved = self._conn.execute(
                "SELECT COUNT(*) AS n FROM viewers "
                "WHERE identity_source IN ('pk','pk_rank','rank') AND real_nickname != ''").fetchone()["n"]
            # 回填进度：有 sec_uid 但还没解析出真名的人数
            pending = self._conn.execute(
                "SELECT COUNT(*) AS n FROM viewers "
                "WHERE sec_uid != '' AND (real_nickname IS NULL OR real_nickname = '') "
                "AND IFNULL(pay_grade_level, 0) > 0").fetchone()["n"]
            anon_pending = self._conn.execute(
                "SELECT COUNT(*) AS n FROM viewers "
                "WHERE (real_nickname IS NULL OR real_nickname = '') "
                "AND IFNULL(pay_grade_level, 0) > 0 AND sec_uid = ''").fetchone()["n"]
        return {"rooms": rooms, "viewers": viewers, "visits": visits,
                "events": events, "identified": identified, "path": self.path,
                "pk_uids": pk_uids, "pk_bridged": pk_bridged, "pk_resolved": pk_resolved,
                "pending": pending, "anon_pending": anon_pending,
                "anon_bridged": self._conn.execute(
                    "SELECT COUNT(*) AS n FROM viewers WHERE identity_source = 'bridge'").fetchone()["n"]}


if __name__ == "__main__":
    s = Store()
    print(json.dumps(s.stats(), ensure_ascii=False, indent=1))
    s.close()
