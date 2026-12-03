# -*- coding: utf-8 -*-
"""匿名房间「sec_uid 泄露」实验：同一接口换不同参数，看脱敏是否被绕开。

假设（源自 19:05 的异常）：同一个 /webcast/ranklist/audience/ 接口，
在匿名房间里有时返回 16/16 带 sec_uid，有时 0/13。怀疑与请求参数有关：
    a) anchor_uid / anchor_sec 为空（匿名态下的"游客视角"）
    b) 传真实主播 uid / sec_uid（"主播侧视角"）
    c) rank_type 不同取值

用法：
    python tests/anon_leak_probe.py --search 聊天
    python tests/anon_leak_probe.py --web-rid 388892321297
"""
import argparse
import json
import sys

sys.path.insert(0, ".")

from dy_apis.douyin_api import DouyinAPI  # noqa: E402
from pulse import identity  # noqa: E402
from utils.common_util import init  # noqa: E402


def stats(rows):
    with_sec = [r for r in rows if r.get("sec_uid")]
    masked = [r for r in rows if r.get("masked")]
    return len(rows), len(with_sec), len(masked)


def try_variants(auth, room_id, web_rid, anchor_uid="", anchor_sec="", rank_type="30"):
    out = []
    variants = [
        ("空 anchor", "", "", rank_type),
        ("真实 anchor", anchor_uid, anchor_sec, rank_type),
        ("空 anchor rt=1", "", "", "1"),
        ("真实 anchor rt=1", anchor_uid, anchor_sec, "1"),
    ]
    for label, au, asec, rt in variants:
        try:
            payload = DouyinAPI.get_live_contribution_rank(
                auth, room_id, au, asec, web_rid=web_rid, rank_type=rt)
            rows = identity.parse_audience_list(payload)
            n, sec, masked = stats(rows)
            print(f"    {label:18s} → {n:3d} 人 | 带 sec_uid {sec:3d} | 脱敏 {masked:3d}")
            out.append({"variant": label, "rows": n, "with_sec": sec, "masked": masked})
        except Exception as exc:  # noqa: BLE001
            print(f"    {label:18s} → 失败 {type(exc).__name__}: {str(exc)[:70]}")
            out.append({"variant": label, "error": str(exc)[:90]})
    return out


def find_room(auth, keyword, min_users=8):
    res = DouyinAPI.search_live(auth, keyword, "0", "20")
    cands = []
    for item in (res or {}).get("data") or []:
        live = item.get("lives") or {}
        try:
            meta = json.loads(live.get("rawdata") or "{}")
        except Exception:
            continue
        if meta.get("status") == 2 and meta.get("id_str"):
            cands.append((meta["id_str"], meta.get("user_count") or 0,
                          (live.get("author") or {}).get("nickname") or ""))
    cands.sort(key=lambda x: -x[1])
    return cands


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--search", default="")
    ap.add_argument("--web-rid", default="")
    ap.add_argument("--limit", type=int, default=5)
    args = ap.parse_args()

    auth, _ = init()

    if args.web_rid:
        info = DouyinAPI.get_live_info(auth, args.web_rid)
        if not info:
            print("房间解析失败")
            return
        print(f"房间 {args.web_rid} room_id={info['room_id']}")
        try_variants(auth, str(info["room_id"]), args.web_rid)
        return

    rooms = find_room(auth, args.search or "聊天")
    print(f"在播房间 {len(rooms)} 个，检查前 {min(args.limit, len(rooms))} 个的脱敏情况：")
    for room_id, users, anchor in rooms[: args.limit]:
        print(f"\n  房间 {room_id} 在线≈{users} 主播={anchor[:14]}")
        try:
            payload = DouyinAPI.get_live_contribution_rank(auth, room_id, "", "", web_rid="")
            rows = identity.parse_audience_list(payload)
            n, sec, masked = stats(rows)
            print(f"    在线观众 {n} 人 | 带 sec_uid {sec} | 脱敏 {masked}")
            if n and sec == 0:
                print("    ↑ 这是匿名房间，测参数变体：")
                try_variants(auth, room_id, "")
        except Exception as exc:  # noqa: BLE001
            print("    失败:", type(exc).__name__, str(exc)[:80])


if __name__ == "__main__":
    main()
