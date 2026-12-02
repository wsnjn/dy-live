# -*- coding: utf-8 -*-
"""榜单探针：看贡献榜 / 千票榜能不能给出大R 的消费等级，以及脱敏房间里还剩什么。

用法：
    .venv\\Scripts\\python.exe tests\\rank_probe.py --search 游戏
    .venv\\Scripts\\python.exe tests\\rank_probe.py --room-id 7714367995002243867 \\
        --anchor-uid 64461996577 --anchor-sec MS4wLjABAAAA...

输出：
    * 控制台：榜单条数、脱敏比例、消费等级分布、字段可用性
    * datas/captures/<时间>/rank_contribution.json / rank_thousand_ticket.json

结论口径（实测见 docs/live-identity-findings.md）：
    * 普通房间：榜单 user 带 uid + sec_uid，可直接查主页
    * 神秘人房间：uid 全是 111111，但 pay_grade.level 是真的 → 大R 仍能识别
"""
import argparse
import json
import os
import sys
import time
from collections import Counter

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

from dy_apis.douyin_api import DouyinAPI  # noqa: E402
from pulse import identity  # noqa: E402
from utils.common_util import init  # noqa: E402


def pick_room(auth, keyword, min_users=50):
    res = DouyinAPI.search_live(auth, keyword, "0", "15")
    rooms = []
    for item in res.get("data") or []:
        live = item.get("lives") or {}
        try:
            raw = json.loads(live.get("rawdata") or "{}")
        except Exception:
            continue
        if raw.get("status") != 2 or not raw.get("id_str"):
            continue
        if (raw.get("user_count") or 0) < min_users:
            continue
        author = live.get("author") or {}
        rooms.append({
            "room_id": raw["id_str"],
            "title": raw.get("title") or "",
            "user_count": raw.get("user_count") or 0,
            "anchor_uid": str(author.get("uid") or ""),
            "anchor_sec": author.get("sec_uid") or "",
        })
    rooms.sort(key=lambda r: -r["user_count"])
    return rooms[0] if rooms else None


def summarize(name, rows, outdir, raw):
    print(f"\n=== {name} ===")
    print(f"  条数: {len(rows)}")
    if not rows:
        print("  空榜（可能没礼物流水 / 不是主播视角）")
        return {"name": name, "count": 0}
    masked = sum(1 for r in rows if r["masked"])
    with_sec = sum(1 for r in rows if r["sec_uid"])
    with_webcast = sum(1 for r in rows if r["webcast_uid"])
    pay_levels = Counter(r["pay_grade_level"] for r in rows if r["pay_grade_level"])
    print(f"  脱敏: {masked}/{len(rows)} | 带 sec_uid: {with_sec} | 带 webcast_uid: {with_webcast}")
    print(f"  消费等级分布: {dict(sorted(pay_levels.items(), reverse=True)[:10])}")
    top = sorted(rows, key=lambda r: (r["rank_no"] or 999))[:5]
    for r in top:
        print(f"    #{r['rank_no']:>2} {r['nickname'][:12]!r:16} 分={r['rank_score']:>7} "
              f"消费等级={r['pay_grade_level']:>2} sec={'有' if r['sec_uid'] else '无'}")
    path = os.path.join(outdir, f"rank_{name}.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(raw, fh, ensure_ascii=False, indent=1)
    print(f"  原始响应: {path}")
    return {"name": name, "count": len(rows), "masked": masked,
            "with_sec_uid": with_sec, "with_webcast_uid": with_webcast,
            "pay_grade_levels": dict(pay_levels)}


def main():
    parser = argparse.ArgumentParser(description="直播间榜单探针")
    parser.add_argument("--search", help="按关键词自动找一个正在播的房间")
    parser.add_argument("--room-id", help="内部 room_id")
    parser.add_argument("--anchor-uid", default="", help="主播 uid")
    parser.add_argument("--anchor-sec", default="", help="主播 sec_uid")
    parser.add_argument("--web-rid", default="", help="直播间 URL 里的数字（可选，用于 Referer）")
    parser.add_argument("--outdir", default=os.path.join(_ROOT, "datas", "captures"))
    args = parser.parse_args()

    auth, _ = init()
    room = None
    if args.search:
        room = pick_room(auth, args.search, 20) or pick_room(auth, args.search, 1)
        if not room:
            print("没找到正在播的房间")
            sys.exit(1)
        print(f"选中房间: {room['room_id']} | 在线 {room['user_count']} | {room['title'][:24]}")
    room_id = args.room_id or (room or {}).get("room_id")
    anchor_uid = args.anchor_uid or (room or {}).get("anchor_uid", "")
    anchor_sec = args.anchor_sec or (room or {}).get("anchor_sec", "")
    if not room_id:
        parser.error("需要 --room-id 或 --search")

    stamp = time.strftime("%Y%m%d-%H%M%S")
    outdir = os.path.join(args.outdir, f"{stamp}-rank-{room_id[-6:]}")
    os.makedirs(outdir, exist_ok=True)

    result = {"room_id": room_id, "anchor_uid": anchor_uid, "boards": {}}

    raw = DouyinAPI.get_live_contribution_rank(
        auth, room_id, anchor_uid, anchor_sec, web_rid=args.web_rid)
    rows = identity.parse_contribution_rank(raw)
    result["boards"]["contribution"] = summarize("contribution", rows, outdir, raw)

    raw2 = DouyinAPI.get_live_thousand_ticket_rank(auth, room_id, web_rid=args.web_rid)
    rows2 = identity.parse_thousand_ticket(raw2)
    result["boards"]["thousand_ticket"] = summarize("thousand_ticket", rows2, outdir, raw2)

    if rows and not rows[0]["uid"]:
        result["verdict"] = "脱敏房间：榜单 uid 是占位符，但消费等级真实可用，大R 仍可识别"
    elif rows:
        result["verdict"] = "普通房间：榜单带真实 uid / sec_uid，可查主页"
    else:
        result["verdict"] = "榜单为空，换一个有礼物流水 / 主播视角的房间再测"
    print("\n结论：", result["verdict"])

    path = os.path.join(outdir, "summary.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)
    print("汇总已保存：", path)


if __name__ == "__main__":
    main()
