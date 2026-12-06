# -*- coding: utf-8 -*-
"""用户画像卡（独立模块 ④）。

输入 viewer_key / 昵称 / uid，输出这个人的完整档案。

单独跑：
    python -m pulse.profile --name 豪
    python -m pulse.profile --key w:MS4w...
    python -m pulse.profile --uid 7672463079679116346
    python -m pulse.profile --name 豪 --json
"""
import argparse
import json
import sqlite3
import time
from pathlib import Path

DB = Path(__file__).resolve().parent.parent / "datas" / "pulse.db"


def _con():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    return con


def _find(con, key=None, name=None, uid=None):
    if key:
        row = con.execute("select * from viewers where viewer_key=?", (key,)).fetchone()
        return row
    if uid:
        row = con.execute(
            "select * from viewers where uid=? order by last_seen desc limit 1", (str(uid),)).fetchone()
        if row:
            return row
    if name:
        row = con.execute(
            "select * from viewers where nickname=? or real_nickname=? "
            "order by last_seen desc limit 1", (name, name)).fetchone()
        if row:
            return row
        row = con.execute(
            "select * from viewers where nickname like ? or real_nickname like ? "
            "order by last_seen desc limit 3", (f"%{name}%", f"%{name}%")).fetchone()
        return row
    return None


def build(key=None, name=None, uid=None):
    con = _con()
    v = _find(con, key, name, uid)
    if not v:
        con.close()
        return None
    v = dict(v)
    visits = [dict(r) for r in con.execute(
        """select s.room_id, s.event_count, s.chat_count, s.gift_count, s.diamond,
                  s.like_count, s.last_text, s.first_seen, s.last_seen, s.rank_score,
                  r.title, r.anchor_name, r.last_seen as room_last
             from visits s left join rooms r on r.room_id = s.room_id
            where s.viewer_key = ?
            order by s.last_seen desc""", (v["viewer_key"],)).fetchall()]
    texts = [dict(r) for r in con.execute(
        """select content, ts, kind from events
            where viewer_key = ? and ifnull(content,'') <> ''
            order by ts desc limit 20""", (v["viewer_key"],)).fetchall()]
    con.close()

    diamond = sum(int(x.get("diamond") or 0) for x in visits)
    # 页面快照抓到的是「本场贡献」，单独存 rank_score；两者取大，避免显示 0
    rank_score = max([int(x.get("rank_score") or 0) for x in visits] or [0])
    if rank_score > diamond:
        diamond = rank_score
    chats = sum(int(x.get("chat_count") or 0) for x in visits)
    gifts = sum(int(x.get("gift_count") or 0) for x in visits)
    events = sum(int(x.get("event_count") or 0) for x in visits)
    rooms = [{"room_id": x["room_id"], "title": x.get("title") or "",
              "anchor": x.get("anchor_name") or "",
              "diamond": max(int(x.get("diamond") or 0), int(x.get("rank_score") or 0)),
              "chats": int(x.get("chat_count") or 0),
              "last_seen": x.get("last_seen") or 0} for x in visits]

    if diamond >= 10000:
        tier = "超级大哥"
    elif diamond >= 1000:
        tier = "大哥"
    elif diamond > 0:
        tier = "小额付费"
    elif chats >= 20:
        tier = "高活跃免费粉"
    elif chats > 0:
        tier = "互动粉"
    else:
        tier = "潜水/路过"

    return {
        "viewer_key": v["viewer_key"],
        "name": v.get("real_nickname") or v.get("nickname") or "匿名",
        "nickname": v.get("nickname") or "",
        "real_nickname": v.get("real_nickname") or "",
        "uid": v.get("uid") or "",
        "sec_uid": v.get("sec_uid") or "",
        "profile_url": ("https://www.douyin.com/user/" + v["sec_uid"]) if v.get("sec_uid") else "",
        "identity_source": v.get("identity_source") or "",
        "masked": bool(v.get("masked")),
        "pay_grade_level": int(v.get("pay_grade_level") or 0),
        "club": f"{v.get('club_name') or ''}{v.get('club_level') or ''}".strip(),
        "signature": v.get("signature") or "",
        "followers": int(v.get("follower_count") or -1),
        "first_seen": v.get("first_seen") or 0,
        "last_seen": v.get("last_seen") or 0,
        "seen_days": int(v.get("seen_days") or 0),
        "totals": {"diamond": diamond, "yinlang": round(diamond / 10, 1),
                   "chats": chats, "gifts": gifts, "events": events,
                   "rooms": len(rooms)},
        "tier": tier,
        "rooms": rooms[:10],
        "topics": [{"ts": t["ts"], "kind": t["kind"], "text": (t["content"] or "")[:40]}
                   for t in texts[:8]],
    }


def render(p):
    lines = [f"# 用户画像 · {p['name']}"]
    lines.append("")
    lines.append(f"- 身份：{p['identity_source'] or ('匿名' if p['masked'] else '未识别')}"
                 f"｜UID {p['uid'] or '—'}｜消费等级 {p['pay_grade_level']}")
    if p["club"]:
        lines.append(f"- 粉丝团：{p['club']}")
    if p["followers"] >= 0:
        lines.append(f"- 粉丝数：{p['followers']}")
    if p["signature"]:
        lines.append(f"- 签名：{p['signature'][:60]}")
    if p["profile_url"]:
        lines.append(f"- 主页：{p['profile_url']}")
    t = p["totals"]
    lines.append("")
    lines.append(f"## 累计（{t['rooms']} 个房间）")
    lines.append(f"- 送礼：{t['diamond']:,} 钻（约 {t['yinlang']:,.1f} 音浪）｜{t['gifts']} 件")
    lines.append(f"- 弹幕：{t['chats']} 条｜事件：{t['events']} 次")
    lines.append(f"- 分层：**{p['tier']}**")
    lines.append("")
    if p["rooms"]:
        lines.append("## 出现过的房间")
        for r in p["rooms"]:
            lines.append(f"- {r['title'] or r['room_id']}"
                         f"（{r['anchor'] or '—'}）— {r['diamond']:,} 钻 / {r['chats']} 弹幕")
    if p["topics"]:
        lines.append("")
        lines.append("## 最近发言")
        for x in p["topics"]:
            lines.append(f"- [{time.strftime('%m-%d %H:%M', time.localtime(x['ts']))}] {x['text']}")
    return "\n".join(lines)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--key")
    ap.add_argument("--name")
    ap.add_argument("--uid")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    p = build(a.key, a.name, a.uid)
    if not p:
        print("没找到这个人")
    elif a.json:
        print(json.dumps(p, ensure_ascii=False, indent=2))
    else:
        print(render(p))
