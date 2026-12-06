# -*- coding: utf-8 -*-
"""提词引擎（独立模块，先不接 UI）。

输入：房间里的人（真实库数据）
输出：给主播的提词建议，每条都带「为什么这么说」

单独跑：
    python -m pulse.prompt_engine --room 7716101349502749474
    python -m pulse.prompt_engine --room <room_id> --limit 8
"""
import argparse

from pulse import knowledge
import sqlite3
import time
from pathlib import Path

DB = Path(__file__).resolve().parent.parent / "datas" / "pulse.db"

# ---------- 话术模板 ----------
TPL = {
    "returner_big": "「{name} 来啦！好久不见，上次你送的礼物我一直记着呢～」",
    "returner": "「{name} 来啦，好几天没见你了，最近忙什么呢？」",
    "big": "「欢迎 {name}！又来看我啦，今天想听我聊点什么？」",
    "new": "「欢迎 {name}！第一次来吧，随便坐，我唱歌/聊天都行～」",
    "chatty": "「{name} 又来陪我聊天啦，刚才你说的那句我还在想呢」",
    "silent": "「{name} 悄悄来了呀，别潜水嘛，说句话让我看见你～」",
    "club": "「{name} 灯牌都 {level} 级了，谢谢你一直陪着我～」",
    "same_city": "「{name} 我们好像同城耶，太有缘了～」",
}

CITY_HINT = ("杭州", "上海", "北京", "广州", "深圳", "成都", "重庆", "武汉", "西安",
             "苏州", "南京", "郑州", "长沙", "合肥", "福州", "厦门", "青岛", "天津")


def _rows(room_id, limit=200):
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    rows = con.execute(
        """
        select v.viewer_key, v.nickname, v.real_nickname, v.pay_grade_level,
               v.club_name, v.club_level, v.signature, v.masked,
               s.event_count, s.chat_count, s.gift_count, s.diamond,
               s.like_count, s.last_text, s.last_seen
          from visits s join viewers v on v.viewer_key = s.viewer_key
         where s.room_id = ?
         order by s.diamond desc, s.chat_count desc, s.last_seen desc
         limit ?
        """, (room_id, limit)).fetchall()
    con.close()
    return [dict(r) for r in rows]


def _visit_days(con_key):
    con = sqlite3.connect(DB)
    try:
        n = con.execute("select count(distinct room_id) from visits where viewer_key=?",
                        (con_key,)).fetchone()[0]
    finally:
        con.close()
    return n


def suggest(room_id, limit=8, now=None, anchor_id=None):
    """生成提词建议：按价值排序，每条带原因。"""
    now = now or time.time()
    persona = knowledge.load_persona(anchor_id)
    kb = knowledge.load_kb()
    idx_seen = {}
    out = []
    for r in _rows(room_id):
        name = (r.get("real_nickname") or r.get("nickname") or "").strip() or "这位朋友"
        diamond = int(r.get("diamond") or 0)
        chats = int(r.get("chat_count") or 0)
        level = int(r.get("pay_grade_level") or 0)
        club = int(r.get("club_level") or 0)
        gap = now - int(r.get("last_seen") or now)
        kind, why, score = None, "", 0

        if diamond >= 1000 and gap > 3600:
            kind, why, score = "returner_big", f"送过 {diamond} 钻，隔了 {gap // 3600} 小时没来", 100
        elif diamond >= 1000:
            kind, why, score = "big", f"本场已送 {diamond} 钻", 90
        elif chats >= 5 and gap > 1800:
            kind, why, score = "chatty", f"互动过 {chats} 次，{gap // 60} 分钟没说话", 70
        elif club >= 5:
            kind, why, score = "club", f"灯牌 {club} 级（{r.get('club_name') or '粉丝团'}）", 60
        elif r.get("masked"):
            kind, why, score = "silent", "匿名来的，可以先点个名", 40
        else:
            kind, why, score = "new", "本场首次出现", 30

        text = knowledge.render(kind, persona, kb, idx_seen.get(kind, 0),
                                name=name, club_level=club, diamond=diamond)
        idx_seen[kind] = idx_seen.get(kind, 0) + 1
        sig = str(r.get("signature") or "")
        for city in CITY_HINT:
            if city in sig:
                text += " " + TPL["same_city"].format(name=name)
                why += f"；签名提到{city}"
                score += 5
                break
        out.append({"name": name, "text": text, "why": why, "score": score,
                    "diamond": diamond, "chats": chats, "kind": kind})
    out.sort(key=lambda x: -x["score"])
    # 同类最多 2 条，避免一屏全是同一句话
    picked, seen = [], {}
    for x in out:
        k = x.get("kind")
        if seen.get(k, 0) >= 2:
            continue
        seen[k] = seen.get(k, 0) + 1
        picked.append(x)
        if len(picked) >= limit:
            break
    return picked


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--room", required=True, help="直播间内部 room_id")
    ap.add_argument("--limit", type=int, default=6)
    ap.add_argument("--anchor", default=None, help="主播 id（对应 kb/personas/<id>.json）")
    a = ap.parse_args()
    res = suggest(a.room, a.limit, anchor_id=a.anchor)
    print(f"提词建议（{len(res)} 条）：")
    for i, x in enumerate(res, 1):
        print(f"  {i}. {x['text']}")
        print(f"     ↳ 原因：{x['why']}")
