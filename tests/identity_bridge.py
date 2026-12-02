# -*- coding: utf-8 -*-
"""身份搭桥探针：把「事件里的匿名 webcast_uid」和「榜单里的 webcast_uid + sec_uid」对齐。

这是 V2 路线的核心验证：
  * 事件层（弹幕/进场/礼物）在匿名房间只有 webcast_uid
  * 榜单接口（主播侧）同一批用户带 sec_uid
  * 两边用 webcast_uid 对齐 → 就能把匿名身份还原

用法：
    .venv\\Scripts\\python.exe tests\\identity_bridge.py --web-rid 313001775400 --seconds 40
"""
import argparse
import json
import os
import sys
import threading
import time

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

from dy_apis.douyin_api import DouyinAPI  # noqa: E402
from dy_live.server import DouyinLive  # noqa: E402
from utils.common_util import init  # noqa: E402

EVENTS = []


def _collect(event):
    u = event.get("user") or {}
    EVENTS.append({
        "type": event.get("type"),
        "nickname": u.get("nickname"),
        "webcast_uid": u.get("webcast_uid") or u.get("sec_uid"),
        "sec_uid": u.get("sec_uid_raw") or "",
        "uid": u.get("uid"),
        "masked": "*" in str(u.get("nickname") or ""),
        "gift": event.get("gift_name"),
        "content": str(event.get("content") or "")[:40],
    })


def collect_rank(auth, room_id, anchor_uid, anchor_sec, web_rid):
    data = DouyinAPI.get_live_contribution_rank(auth, room_id, anchor_uid, anchor_sec, web_rid)
    rows = []

    def walk(obj):
        if isinstance(obj, dict):
            if obj.get("sec_uid") and ("nickname" in obj or "display_id" in obj):
                rows.append({
                    "nickname": obj.get("nickname"),
                    "webcast_uid": obj.get("webcast_uid") or "",
                    "sec_uid": obj.get("sec_uid") or "",
                    "pay_level": (obj.get("pay_grade") or {}).get("level"),
                    "fans_club": (obj.get("fans_club") or {}).get("data", {}).get("level") if isinstance(obj.get("fans_club"), dict) else None,
                })
            for v in obj.values():
                walk(v)
        elif isinstance(obj, list):
            for v in obj:
                walk(v)

    walk(data)
    return data, rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--web-rid", required=True)
    ap.add_argument("--seconds", type=int, default=40)
    args = ap.parse_args()

    auth, _ = init()
    info = DouyinAPI.get_live_info(auth, args.web_rid)
    if not info or not info.get("room_id"):
        print("房间解析失败")
        return
    room_id = str(info["room_id"])
    print(f"room_id={room_id} web_rid={args.web_rid}", flush=True)

    live = DouyinLive(args.web_rid, auth, on_pk_event=lambda e: None, on_live_event=_collect)
    live.on_close = lambda ws, code, msg: None  # 不自动重连
    threading.Thread(target=live.start_ws, daemon=True).start()
    print(f"采集 {args.seconds}s …", flush=True)
    time.sleep(args.seconds)

    # 榜单（主播侧）
    print("拉贡献榜 …", flush=True)
    data, rank_rows = collect_rank(auth, room_id, str(info["user_id"]), "", args.web_rid)
    rank_map = {r["webcast_uid"]: r for r in rank_rows if r.get("webcast_uid")}

    ev_users = {}
    for e in EVENTS:
        w = e.get("webcast_uid")
        if w:
            ev_users.setdefault(w, e)

    hit = [w for w in ev_users if w in rank_map]
    print("\n===== 结果 =====")
    print(f"  事件总数: {len(EVENTS)} | 事件内不同 webcast_uid: {len(ev_users)}")
    print(f"  榜单用户: {len(rank_rows)} | 其中带 webcast_uid: {len(rank_map)}")
    print(f"  **交集（能还原身份的）: {len(hit)}**")

    resolved = []
    for w in hit[:5]:
        r = rank_map[w]
        try:
            prof = (DouyinAPI.get_user_info(auth, "https://www.douyin.com/user/" + r["sec_uid"]) or {}).get("user") or {}
        except Exception as exc:  # noqa: BLE001
            prof = {"nickname": f"<查询失败 {str(exc)[:40]}>"}
        resolved.append({
            "webcast_uid": w,
            "masked_nickname": ev_users[w].get("nickname"),
            "real_nickname": prof.get("nickname"),
            "follower_count": prof.get("follower_count"),
            "aweme_count": prof.get("aweme_count"),
            "pay_level": r.get("pay_level"),
        })
        print("    %s… 脱敏名=%s → 真实=%s | 消费等级=%s | 粉丝=%s"
              % (w[:14], ev_users[w].get("nickname"), prof.get("nickname"), r.get("pay_level"), prof.get("follower_count")),
              flush=True)
        time.sleep(1.0)

    outdir = os.path.join(_ROOT, "datas", "captures", time.strftime("%Y%m%d-%H%M%S-bridge"))
    os.makedirs(outdir, exist_ok=True)
    payload = {
        "web_rid": args.web_rid, "room_id": room_id, "seconds": args.seconds,
        "events": len(EVENTS), "event_users": len(ev_users),
        "rank_users": len(rank_rows), "rank_with_webcast_uid": len(rank_map),
        "matched": len(hit), "resolved": resolved,
        "event_samples": EVENTS[:40], "rank_rows": rank_rows[:50],
    }
    with open(os.path.join(outdir, "bridge.json"), "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=1)
    print("  明细已存:", outdir)


if __name__ == "__main__":
    main()
