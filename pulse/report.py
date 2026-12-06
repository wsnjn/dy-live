# -*- coding: utf-8 -*-
"""单场报告（独立模块 ②）。

输入 room_id，输出这一场直播的复盘报告：概览 + 用户分层 + 大哥榜 + 建议。

单独跑：
    python -m pulse.report --room 7716101349502749474
    python -m pulse.report --room <room_id> --save
"""
import argparse
import sqlite3
import time
from pathlib import Path

DB = Path(__file__).resolve().parent.parent / "datas" / "pulse.db"
OUT_DIR = Path(__file__).resolve().parent.parent / "datas" / "reports"


def _con():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    return con


def _fmt_ts(ts):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(int(ts or 0)))


def collect(room_id):
    con = _con()
    room = con.execute("select * from rooms where room_id=?", (room_id,)).fetchone()
    rows = con.execute(
        """select v.nickname, v.real_nickname, v.masked, v.pay_grade_level,
                  v.club_name, v.club_level, v.identity_source,
                  s.event_count, s.chat_count, s.gift_count, s.diamond,
                  s.like_count, s.last_text, s.last_seen, s.rank_score
             from visits s join viewers v on v.viewer_key = s.viewer_key
            where s.room_id = ?
            order by s.diamond desc, s.chat_count desc""", (room_id,)).fetchall()
    con.close()
    return (dict(room) if room else {}), [dict(r) for r in rows]


def analyze(room_id):
    room, rows = collect(room_id)
    diamond = sum(int(r.get("diamond") or 0) for r in rows)
    chats = sum(int(r.get("chat_count") or 0) for r in rows)
    gifts = sum(int(r.get("gift_count") or 0) for r in rows)
    likes = sum(int(r.get("like_count") or 0) for r in rows)

    big = [r for r in rows if int(r.get("diamond") or 0) > 0]
    active = [r for r in rows if int(r.get("chat_count") or 0) >= 5]
    anon = [r for r in rows if r.get("masked")]
    identified = [r for r in rows if r.get("real_nickname")]

    def name(r):
        return (r.get("real_nickname") or r.get("nickname") or "匿名")

    return {
        "room": room,
        "overview": {
            "title": room.get("title") or room.get("anchor_name") or "",
            "anchor": room.get("anchor_name") or "",
            "people": len(rows),
            "diamond": diamond,
            "yinlang": round(diamond / 10, 1),   # 1 音浪 ≈ 10 钻（平台口径按需调整）
            "chats": chats,
            "gifts": gifts,
            "likes": likes,
            "first_seen": room.get("first_seen") or 0,
            "last_seen": room.get("last_seen") or 0,
        },
        "layers": {
            "大哥（送过礼）": len(big),
            "活跃互动（≥5 条）": len(active),
            "匿名用户": len(anon),
            "已识别真名": len(identified),
        },
        "top_spenders": [{"name": name(r), "diamond": int(r.get("diamond") or 0),
                          "chats": int(r.get("chat_count") or 0),
                          "club": f"{r.get('club_name') or ''}{r.get('club_level') or ''}"}
                         for r in big[:5]],
        "top_chatty": [{"name": name(r), "chats": int(r.get("chat_count") or 0),
                        "last": (r.get("last_text") or "")[:20]}
                       for r in sorted(rows, key=lambda x: -int(x.get("chat_count") or 0))[:5]
                       if int(r.get("chat_count") or 0) > 0],
    }


def render(data):
    o, lay = data["overview"], data["layers"]
    lines = []
    lines.append(f"# 单场直播报告 · {o['title'] or o['anchor'] or '未命名'}")
    lines.append("")
    lines.append(f"- 主播：{o['anchor'] or '—'}")
    lines.append(f"- 数据窗口：{_fmt_ts(o['first_seen'])} → {_fmt_ts(o['last_seen'])}")
    lines.append(f"- 观众：{o['people']} 人｜弹幕 {o['chats']} 条｜礼物 {o['gifts']} 件｜"
                 f"钻 {o['diamond']:,}（约 {o['yinlang']:,.1f} 音浪）｜点赞 {o['likes']}")
    lines.append("")
    lines.append("## 用户分层")
    for k, v in lay.items():
        lines.append(f"- {k}：{v} 人")
    lines.append("")
    lines.append("## 大哥榜（按送礼）")
    if data["top_spenders"]:
        for i, x in enumerate(data["top_spenders"], 1):
            club = f"（{x['club']}）" if x["club"].strip() else ""
            lines.append(f"{i}. {x['name']}{club} — {x['diamond']:,} 钻 · 弹幕 {x['chats']} 条")
    else:
        lines.append("_本场没有送礼记录_")
    lines.append("")
    lines.append("## 最活跃观众")
    if data["top_chatty"]:
        for i, x in enumerate(data["top_chatty"], 1):
            lines.append(f"{i}. {x['name']} — {x['chats']} 条{(', 最近：' + x['last']) if x['last'] else ''}")
    else:
        lines.append("_本场没有弹幕_")
    lines.append("")
    lines.append("## 建议（自动生成）")
    tips = []
    if o["diamond"] == 0:
        tips.append("本场没有礼物收入：可以引导粉丝点亮灯牌 / 送小礼物暖场")
    if lay["匿名用户"] > lay["已识别真名"]:
        tips.append(f"匿名比例高（{lay['匿名用户']} 人）：多用点名互动，让匿名者也愿意说话")
    if data["top_spenders"]:
        tips.append(f"本场 Top1 是 {data['top_spenders'][0]['name']}，下播后可以私信回访")
    if o["chats"] < o["people"]:
        tips.append("弹幕量低于人数：说明多数人在潜水，需要主动抛话题")
    if not tips:
        tips.append("数据正常，保持当前节奏")
    for t in tips:
        lines.append(f"- {t}")
    return "\n".join(lines)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--room", required=True)
    ap.add_argument("--save", action="store_true")
    a = ap.parse_args()
    data = analyze(a.room)
    text = render(data)
    print(text)
    if a.save:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        path = OUT_DIR / f"{a.room}_{time.strftime('%Y%m%d_%H%M')}.md"
        path.write_text(text, encoding="utf-8")
        print(f"\n已保存：{path}")
