# -*- coding: utf-8 -*-
"""单场直播复盘报告：分析 → Markdown → 自动归档。

数据只来自本地库里的真实数据（rooms / viewers / visits / events / speech_usage），
没有的项就写「—」或「本场没有…」，不造数。

入口：
    from pulse import report
    data = report.analyze(room_id, db=store.path)      # dict
    text = report.render(data)                         # Markdown 文本
    meta = report.archive(room_id, db=store.path)      # 写 datas/reports/<room_id>.md + .json

自动归档：pulse.server 在「停止监听 / 下播 / 断线结束」时调用 archive()，
「房间记录」页每条房间都有「查看报告 / 生成报告」。

命令行：
    python -m pulse.report --room <room_id>          # 打印 Markdown
    python -m pulse.report --room <room_id> --save   # 生成并归档
    python -m pulse.report --list                    # 已归档报告
"""
import argparse
import json
import re
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "datas" / "pulse.db"
OUT_DIR = ROOT / "datas" / "reports"
TOP_N = 10
HOT_N = 15

# 弹幕热词停用词：复用话术推荐那套，再补一些直播间口水词。
_EXTRA_STOPWORDS = {"哈哈", "哈哈哈", "哈哈哈哈", "笑死", "好的", "好吧", "来了", "来啦",
                    "你好", "大家", "今天", "什么", "怎么", "这个", "那个", "可以",
                    "就是", "不是", "我们", "你们", "他们", "真的", "没有", "知道",
                    "一个", "现在", "明天", "谢谢", "感谢", "关注", "直播", "666", "主播",
                    "主播好", "晚上好", "早上好", "下午好"}
try:
    from pulse.speech import STOPWORDS as _SPEECH_STOPWORDS
    STOPWORDS = set(_SPEECH_STOPWORDS) | _EXTRA_STOPWORDS
except Exception:  # noqa: BLE001 - 单测/离线时 speech 不可用也不影响报告
    STOPWORDS = set(_EXTRA_STOPWORDS)

_SCENE_LABEL = {"welcome": "欢迎", "qi": "Q人", "maintain": "维护"}


def _con(db=None):
    con = sqlite3.connect(str(db or DB), timeout=5)
    con.row_factory = sqlite3.Row
    return con


def _fmt_ts(ts):
    if not ts:
        return "—"
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(int(ts)))


def _fmt_duration(sec):
    sec = max(0, int(sec or 0))
    if sec >= 3600:
        return f"{sec // 3600} 小时 {sec % 3600 // 60} 分钟"
    if sec >= 60:
        return f"{sec // 60} 分钟"
    return f"{sec} 秒"


def collect(room_id, db=None):
    """读一场直播的原始行：room / visits+viewers / 聊天内容 / 礼物 / 话术使用 / 历史来场。"""
    room_id = str(room_id or "").strip()
    con = _con(db)
    try:
        try:
            room = con.execute("select * from rooms where room_id=?", (room_id,)).fetchone()
        except sqlite3.OperationalError:
            return {}, [], {}, {}       # 还没建库 / 没跑过服务：没有数据，不报错
        if not room:
            return {}, [], {}, {}
        room = dict(room)
        rows = [dict(r) for r in con.execute(
            """select v.viewer_key, v.nickname, v.real_nickname, v.masked,
                      v.pay_grade_level, v.honor_level, v.fan_club_level,
                      v.identity_source, v.uid, v.sec_uid, v.webcast_uid,
                      s.event_count, s.chat_count, s.gift_count, s.diamond,
                      s.like_count, s.last_text, s.first_seen, s.last_seen,
                      s.rank_no, s.rank_score
                 from visits s join viewers v on v.viewer_key = s.viewer_key
                where s.room_id = ?
                order by s.diamond desc, s.chat_count desc, s.last_seen desc""",
            (room_id,)).fetchall()]
        chats = [r["content"] for r in con.execute(
            "select content from events where room_id=? and kind='chat' and content<>''"
            " order by id", (room_id,)).fetchall()]
        try:
            gifts = [dict(r) for r in con.execute(
                "select coalesce(nullif(gift_name,''),'礼物') as name, count(*) as count,"
                " coalesce(sum(diamond),0) as diamond from events"
                " where room_id=? and kind='gift' group by name"
                " order by diamond desc, count desc", (room_id,)).fetchall()]
        except sqlite3.Error:
            gifts = []
        try:
            speech = [dict(r) for r in con.execute(
                "select viewer_key, scene, text, ts from speech_usage"
                " where room_id=? order by ts desc, id desc limit 500",
                (room_id,)).fetchall()]
        except sqlite3.OperationalError:
            speech = []
        # 之前有没有来过别的场（判断新/老）
        prior = {r["viewer_key"]: int(r["n"]) for r in con.execute(
            "select viewer_key, count(*) as n from visits where room_id<>? group by viewer_key",
            (room_id,)).fetchall()}
    finally:
        con.close()
    return room, rows, {"chats": chats, "gifts": gifts, "speech": speech}, prior


def hot_words(chats, top=HOT_N):
    """弹幕高频词（中文词按整段/二字切，英文数字按整词），只返回出现 >= 2 次的。"""
    counts = {}
    for text in chats or []:
        for part in re.split(r"[^\u4e00-\u9fa5a-zA-Z0-9]+", str(text or "")):
            part = part.strip()
            if not part:
                continue
            if re.match(r"^[\u4e00-\u9fa5]+$", part):
                if len(part) <= 4:
                    words = [part]
                else:
                    words = [part[i:i + 2] for i in range(len(part) - 1)]
            elif len(part) >= 2:
                words = [part.lower()]
            else:
                continue
            for word in words:
                if len(word) < 2 or word in STOPWORDS or word.isdigit():
                    continue
                counts[word] = counts.get(word, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], -len(kv[0]), kv[0]))
    return [{"word": w, "count": n} for w, n in ranked[:top] if n >= 2]


def analyze(room_id, db=None, now=None):
    """把一场直播的原始数据整理成报告结构（纯函数，读库不改库）。"""
    room_id = str(room_id or "").strip()
    room, rows, extra, prior = collect(room_id, db)
    if not room:
        return {}

    def name(r):
        return (r.get("real_nickname") or r.get("nickname") or "匿名").strip()

    diamond = sum(int(r.get("diamond") or 0) for r in rows)
    chats = sum(int(r.get("chat_count") or 0) for r in rows)
    gifts = sum(int(r.get("gift_count") or 0) for r in rows)
    likes = sum(int(r.get("like_count") or 0) for r in rows)
    identified = sum(1 for r in rows if r.get("real_nickname"))
    masked = sum(1 for r in rows if r.get("masked") or not (r.get("real_nickname") or r.get("sec_uid")))
    new = sum(1 for r in rows if not prior.get(r.get("viewer_key")))
    returning = len(rows) - new

    spender_rows = sorted([r for r in rows if int(r.get("diamond") or 0) > 0],
                          key=lambda x: -int(x.get("diamond") or 0))[:TOP_N]
    top_spenders = [{
        "name": name(r), "diamond": int(r.get("diamond") or 0),
        "chats": int(r.get("chat_count") or 0), "gifts": int(r.get("gift_count") or 0),
        "pay_grade_level": int(r.get("pay_grade_level") or 0),
        "fan_club_level": int(r.get("fan_club_level") or 0),
        "platform_contrib": int(r.get("rank_score") or 0) if int(r.get("rank_score") or 0) > 1 else 0,
        "rank_no": int(r.get("rank_no") or 0),
        "is_new": not prior.get(r.get("viewer_key")),
    } for r in spender_rows]

    chatty_rows = sorted([r for r in rows if int(r.get("chat_count") or 0) > 0],
                         key=lambda x: -int(x.get("chat_count") or 0))[:TOP_N]
    top_chatty = [{
        "name": name(r), "chats": int(r.get("chat_count") or 0),
        "last": (r.get("last_text") or "")[:40],
        "is_new": not prior.get(r.get("viewer_key")),
    } for r in chatty_rows]

    platform_rows = sorted([r for r in rows if int(r.get("rank_score") or 0) > 1],
                           key=lambda x: -int(x.get("rank_score") or 0))[:TOP_N]
    platform_top = [{"name": name(r), "score": int(r.get("rank_score") or 0),
                     "rank_no": int(r.get("rank_no") or 0)} for r in platform_rows]

    names = {r.get("viewer_key"): name(r) for r in rows}
    by_scene = {"welcome": 0, "qi": 0, "maintain": 0}
    for s in extra.get("speech") or []:
        scene = s.get("scene") or ""
        by_scene[scene] = by_scene.get(scene, 0) + 1
    speech_usage = {
        "total": len(extra.get("speech") or []),
        "by_scene": by_scene,
        "recent": [{"name": names.get(s.get("viewer_key"), "—"),
                    "scene": s.get("scene") or "",
                    "text": s.get("text") or "", "ts": int(s.get("ts") or 0)}
                   for s in (extra.get("speech") or [])[:10]],
    }

    layers = [
        {"label": "送过礼", "count": sum(1 for r in rows if int(r.get("diamond") or 0) > 0)},
        {"label": "发过弹幕", "count": sum(1 for r in rows if int(r.get("chat_count") or 0) > 0)},
        {"label": "只潜水（没发弹幕）", "count": sum(1 for r in rows if int(r.get("chat_count") or 0) == 0)},
        {"label": "已识别真名", "count": identified},
        {"label": "匿名 / 未实名", "count": max(0, len(rows) - identified)},
    ]

    tips = []
    if diamond == 0:
        tips.append("本场没有礼物记录：可以引导粉丝点亮灯牌 / 送小礼物暖场。")
    if masked > identified:
        tips.append(f"匿名/未实名 {masked} 人：多用点名互动，让匿名的人也愿意开口；后台确认的记得回填标注。")
    if top_spenders:
        tips.append(f"本场送礼 Top1 是 {top_spenders[0]['name']}（{top_spenders[0]['diamond']:,} 钻），下播后可以私信回访。")
    if chats < len(rows):
        tips.append("弹幕数低于观众数：多数人在潜水，下轮主动抛话题或点名。")
    if new > returning and len(rows) > 0:
        tips.append("新面孔多于老客：多做入门引导（点关注 / 加灯牌 / 怎么玩），先把人留住。")
    if new == 0 and len(rows) > 0:
        tips.append("本场全是熟面孔：可以聊上次的话题、给老客留专属位置。")
    hots = hot_words(extra.get("chats"))
    if hots:
        tips.append("弹幕里反复出现「" + "」「".join(x["word"] for x in hots[:3]) + "」，下次可以顺着接。")
    if speech_usage["total"] == 0:
        tips.append("本场还没有点过「复制」话术：观众进场 / 送礼时打开身份卡，用现成话术照着念。")
    if not tips:
        tips.append("数据正常，保持当前节奏。")

    first_seen = int(room.get("first_seen") or 0)
    last_seen = int(room.get("last_seen") or 0)
    overview = {
        "title": room.get("title") or room.get("anchor_name") or "",
        "anchor": room.get("anchor_name") or "",
        "anchor_uid": room.get("anchor_uid") or "",
        "web_rid": room.get("web_rid") or "",
        "room_id": room_id,
        "people": len(rows),
        "diamond": diamond,
        "gifts": gifts,
        "chats": chats,
        "likes": likes,
        "peak_online": int(room.get("peak_online") or 0),
        "first_seen": first_seen,
        "last_seen": last_seen,
        "duration": max(0, last_seen - first_seen),
    }

    return {
        "room_id": room_id,
        "room": room,
        "generated_at": int(now or time.time()),
        "overview": overview,
        "new_returning": {"new": new, "returning": returning},
        "layers": layers,
        "top_spenders": top_spenders,
        "platform_top": platform_top,
        "top_chatty": top_chatty,
        "hot_words": hots,
        "gifts": extra.get("gifts") or [],
        "speech_usage": speech_usage,
        "tips": tips,
    }


def _cell(v):
    return str(v if v is not None else "").replace("|", "\\|").replace("\r", " ").replace("\n", " ").strip()


def _scene_label(scene):
    return _SCENE_LABEL.get(scene, scene or "—")


def render(data):
    """把 analyze() 的结果渲染成 Markdown（第一人称视角的运营复盘，直接可读）。"""
    if not data:
        return "_没有这场直播的数据_"
    o = data["overview"]
    lines = []
    title = o.get("title") or o.get("anchor") or "未命名直播"
    lines.append(f"# 单场直播报告 · {title}")
    lines.append("")
    lines.append(f"- 主播：{o.get('anchor') or '—'}")
    lines.append(f"- 数据窗口：{_fmt_ts(o.get('first_seen'))} → {_fmt_ts(o.get('last_seen'))}"
                 f"（{_fmt_duration(o.get('duration'))}）")
    rid = o.get("room_id") or ""
    rid_tail = f"（web_rid {o.get('web_rid')}）" if o.get("web_rid") else ""
    lines.append(f"- 房间：{rid}{rid_tail}")
    lines.append(f"- 报告生成：{_fmt_ts(data.get('generated_at'))}")
    lines.append("")
    lines.append("## 一、概览")
    lines.append("")
    lines.append("| 指标 | 数值 |")
    lines.append("| --- | --- |")
    lines.append(f"| 观众（本场来过） | {o.get('people', 0)} 人 |")
    lines.append(f"| 弹幕 | {o.get('chats', 0):,} 条 |")
    lines.append(f"| 礼物 | {o.get('gifts', 0):,} 件 · {o.get('diamond', 0):,} 钻 |")
    lines.append(f"| 点赞 | {o.get('likes', 0):,} |")
    lines.append(f"| 峰值在线（平台 RoomUserSeq） | {o.get('peak_online', 0):,} |")
    lines.append("")
    nr = data.get("new_returning") or {}
    lines.append("## 二、新老观众")
    lines.append("")
    lines.append(f"- 新面孔（此前没有来过别的场）：{nr.get('new', 0)} 人")
    lines.append(f"- 老客（此前有来场记录）：{nr.get('returning', 0)} 人")
    lines.append("")
    lines.append("## 三、用户分层")
    lines.append("")
    for x in data.get("layers") or []:
        lines.append(f"- {x.get('label')}：{x.get('count', 0)} 人")
    lines.append("")
    lines.append("## 四、贡献 Top")
    lines.append("")
    sp = data.get("top_spenders") or []
    if sp:
        lines.append("| # | 观众 | 钻 | 平台贡献 | 弹幕 | 礼物件 | 消费等级 |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- |")
        for i, x in enumerate(sp, 1):
            plat = f"{x.get('platform_contrib', 0):,}" if x.get("platform_contrib") else "—"
            lv = f"Lv{x.get('pay_grade_level')}" if x.get("pay_grade_level") else "—"
            lines.append(f"| {i} | {_cell(x.get('name'))} | {x.get('diamond', 0):,} | {plat}"
                         f" | {x.get('chats', 0)} | {x.get('gifts', 0)} | {lv} |")
    else:
        lines.append("_本场没有送礼记录_")
    lines.append("")
    pt = data.get("platform_top") or []
    if pt:
        lines.append("**平台贡献榜（WS RoomRank，含监听开始之前的礼物）**：")
        for i, x in enumerate(pt, 1):
            lines.append(f"{i}. {x.get('name')} — {x.get('score', 0):,}（第 {x.get('rank_no', 0)} 名）")
        lines.append("")
    lines.append("## 五、活跃观众 Top")
    lines.append("")
    tc = data.get("top_chatty") or []
    if tc:
        lines.append("| # | 观众 | 弹幕 | 最近一句 |")
        lines.append("| --- | --- | --- | --- |")
        for i, x in enumerate(tc, 1):
            lines.append(f"| {i} | {_cell(x.get('name'))} | {x.get('chats', 0)} | {_cell(x.get('last') or '—')} |")
    else:
        lines.append("_本场没有弹幕_")
    lines.append("")
    lines.append("## 六、弹幕热词")
    lines.append("")
    hw = data.get("hot_words") or []
    lines.append(" · ".join(f"{x['word']} ×{x['count']}" for x in hw) if hw else "_弹幕太少，暂无高频词_")
    lines.append("")
    lines.append("## 七、礼物构成")
    lines.append("")
    gf = data.get("gifts") or []
    if gf:
        lines.append("| 礼物 | 件数 | 钻 |")
        lines.append("| --- | --- | --- |")
        for g in gf:
            lines.append(f"| {_cell(g.get('name'))} | {g.get('count', 0)} | {g.get('diamond', 0):,} |")
    else:
        lines.append("_本场没有礼物记录_")
    lines.append("")
    su = data.get("speech_usage") or {}
    lines.append("## 八、话术使用")
    lines.append("")
    lines.append(f"本场在身份卡里点「复制」共 {su.get('total', 0)} 次。")
    bs = su.get("by_scene") or {}
    lines.append("；".join(f"{_scene_label(k)} {v} 次" for k, v in bs.items() if v) or "_暂无记录_")
    if su.get("recent"):
        lines.append("")
        for x in su["recent"][:5]:
            lines.append(f"- {_fmt_ts(x.get('ts'))} · {_scene_label(x.get('scene'))} · "
                         f"{x.get('name')}：「{_cell(x.get('text'))[:60]}」")
    lines.append("")
    lines.append("## 九、下播建议（自动生成）")
    lines.append("")
    for t in data.get("tips") or []:
        lines.append(f"- {t}")
    return "\n".join(lines)


def archive(room_id, db=None, out_dir=None, reason="", now=None):
    """分析并写归档文件：<out_dir>/<room_id>.md + <room_id>.json。返回元数据。"""
    room_id = str(room_id or "").strip()
    if not room_id:
        return None
    data = analyze(room_id, db=db, now=now)
    if not data:
        return None
    out = Path(out_dir) if out_dir else OUT_DIR
    out.mkdir(parents=True, exist_ok=True)
    md_path = out / f"{room_id}.md"
    md_path.write_text(render(data), encoding="utf-8")
    o = data["overview"]
    meta = {
        "version": 1,
        "room_id": room_id,
        "title": o.get("title") or "",
        "anchor": o.get("anchor") or "",
        "generated_at": data["generated_at"],
        "reason": reason or "",
        "people": o.get("people", 0),
        "diamond": o.get("diamond", 0),
        "chats": o.get("chats", 0),
        "gifts": o.get("gifts", 0),
        "peak_online": o.get("peak_online", 0),
        "md": md_path.name,
    }
    (out / f"{room_id}.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta


def report_meta(room_id, out_dir=None):
    out = Path(out_dir) if out_dir else OUT_DIR
    path = out / f"{str(room_id or '').strip()}.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def list_reports(out_dir=None):
    out = Path(out_dir) if out_dir else OUT_DIR
    if not out.is_dir():
        return []
    metas = []
    for p in out.glob("*.json"):
        try:
            m = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(m, dict) and m.get("room_id"):
                metas.append(m)
        except Exception:  # noqa: BLE001
            continue
    metas.sort(key=lambda m: -int(m.get("generated_at") or 0))
    return metas


def read_report(room_id, out_dir=None):
    """读归档好的报告：{"meta": {...}, "text": "Markdown"}；没有就 None。"""
    out = Path(out_dir) if out_dir else OUT_DIR
    meta = report_meta(room_id, out_dir=out)
    if not meta:
        return None
    md_path = out / (meta.get("md") or f"{room_id}.md")
    try:
        text = md_path.read_text(encoding="utf-8")
    except Exception:  # noqa: BLE001
        return None
    return {"meta": meta, "text": text}


def main():
    ap = argparse.ArgumentParser(description="Pulse 单场直播复盘报告")
    ap.add_argument("--room", help="内部 room_id（一场直播一个）")
    ap.add_argument("--save", action="store_true", help="写入 datas/reports/")
    ap.add_argument("--list", action="store_true", help="列出已归档报告")
    ap.add_argument("--out", help="归档目录（默认 datas/reports）")
    a = ap.parse_args()
    if a.list:
        rows = list_reports(a.out)
        if not rows:
            print("还没有归档报告")
        for m in rows:
            print(f"{_fmt_ts(m.get('generated_at'))}  {m.get('room_id')}  {m.get('title') or ''}"
                  f"  ({m.get('people', 0)} 人 / {m.get('diamond', 0)} 钻)")
        return
    if not a.room:
        ap.error("--room 必填（或使用 --list）")
    data = analyze(a.room)
    if not data:
        print("库里没有这个房间：", a.room)
        return
    print(render(data))
    if a.save:
        meta = archive(a.room, out_dir=a.out)
        print(f"\n已归档：{meta['md']}")


if __name__ == "__main__":
    main()
