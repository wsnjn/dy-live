# -*- coding: utf-8 -*-
"""直播间取证探针：抓 N 秒事件，统计身份字段覆盖率，并 dump 未解码消息。

这是"这个房间能不能认出人"的第一手工具。三个用法：

    # 自动在"游戏"直播里找一个人数最多的房间，抓 30 秒
    .venv\\Scripts\\python.exe tests\\live_capture.py --search 游戏 --seconds 30

    # 指定直播间 URL 里的那串数字（web_rid）
    .venv\\Scripts\\python.exe tests\\live_capture.py --live-id 75409558696 --seconds 30

    # 指定内部 room_id（19 位数字，搜索结果里的 id_str）
    .venv\\Scripts\\python.exe tests\\live_capture.py --room-id 7714628600323541760 --dump-unknown

输出：
    * 控制台：方法计数、uid / sec_uid / 脱敏 覆盖率、样例
    * datas/captures/<时间>/report.json：完整统计
    * --dump-unknown：每个未解码方法的前 3 条 payload（hex + blackboxprotobuf 盲解 JSON）

判断标准（实测见 docs/live-identity-findings.md）：
    uid 真实 + sec_uid 非空  →  这个房间能认出人（sec_uid 可查主页）
    uid=111111 + sec_uid 空  →  神秘人房间，只能靠 webcast_uid 当匿名身份证
"""
import argparse
import json
import os
import sys
import threading
import time
from collections import Counter, defaultdict

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

import static.Live_pb2 as Live_pb2  # noqa: E402,F401  （keep proto import for pyinstaller 收集）
from dy_apis.douyin_api import DouyinAPI  # noqa: E402
from dy_live.server import DouyinLive  # noqa: E402
from utils.common_util import init  # noqa: E402


def pick_room(auth, keyword, min_users=1):
    """搜索直播，挑一个正在播、人数最多的房间。"""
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
            "keyword": keyword,
        })
    rooms.sort(key=lambda r: -r["user_count"])
    return rooms[0] if rooms else None


def count_user(ev, stats, samples):
    """用 dy_live 归一化后的 user 字段统计覆盖率（和 App 用的是同一份数据）。"""
    kind = (ev or {}).get("type") or ""
    if kind not in ("chat", "gift", "member", "like", "follow"):
        return
    user = ev.get("user") or {}
    if not user:
        return
    method = {"chat": "chat", "gift": "gift", "member": "member",
              "like": "like", "follow": "follow"}[kind]
    st = stats[method]
    st["events"] += 1
    uid = str(user.get("uid") or "")
    sec = (user.get("sec_uid") or "").strip()
    nick = (user.get("nickname") or "").strip()
    wu = (user.get("webcast_uid") or "").strip()
    if uid and uid != "0":
        st["uid"] += 1
    if sec:
        st["sec_uid"] += 1
    if wu:
        st["webcast_uid"] += 1
    if user.get("masked"):
        st["masked"] += 1
        if uid == "111111":
            st["anon_uid"] += 1
        if len(samples) < 3:
            samples.append({
                "type": kind, "nickname": nick, "uid": uid, "sec_uid": sec,
                "webcast_uid": wu, "is_anonymous": bool(user.get("is_anonymous")),
                "honor_level": user.get("honor_level"),
            })
    if uid and uid not in ("0", "111111"):
        st["uids"].add(uid)


def blind_decode(payload, limit=3):
    """用 blackboxprotobuf 盲解未定义消息。"""
    try:
        import blackboxprotobuf
        val, _typedef = blackboxprotobuf.decode_message(payload)
        return json.loads(json.dumps(val, ensure_ascii=False,
                                     default=lambda b: b.decode("utf-8", "replace")))
    except Exception as exc:  # noqa: BLE001
        return {"_decode_error": f"{type(exc).__name__}: {exc}"}


def main():
    parser = argparse.ArgumentParser(description="直播间事件取证")
    parser.add_argument("--search", help="按关键词自动找一个正在播的房间")
    parser.add_argument("--live-id", help="live.douyin.com/<这串数字>")
    parser.add_argument("--room-id", help="内部 room_id（19 位数字）")
    parser.add_argument("--seconds", type=int, default=30, help="抓多久，默认 30 秒")
    parser.add_argument("--dump-unknown", action="store_true",
                        help="盲解未定义消息（RoomUserSeq / RoomRank / 房间公告…）")
    parser.add_argument("--outdir", default=os.path.join(_ROOT, "datas", "captures"))
    parser.add_argument("--min-users", type=int, default=50, help="自动找房间时的在线人数下限")
    args = parser.parse_args()

    if not (args.search or args.live_id or args.room_id):
        parser.error("至少给一个：--search / --live-id / --room-id")

    auth, _ = init()
    print("登录态：", "ok" if auth else "缺失")
    room = None
    if args.search:
        room = pick_room(auth, args.search, args.min_users) or pick_room(auth, args.search, 1)
        if not room:
            print(f"[{args.search}] 没找到正在播的房间")
            sys.exit(1)
        print(f"选中房间：{room['room_id']} | 在线 {room['user_count']} | {room['title'][:24]}")
    live_id = args.live_id or (room["room_id"] if room else None)
    room_id = args.room_id or (room["room_id"] if room else None)

    stamp = time.strftime("%Y%m%d-%H%M%S")
    outdir = os.path.join(args.outdir, f"{stamp}-{(live_id or room_id)[-6:]}")
    os.makedirs(outdir, exist_ok=True)

    methods = Counter()
    stats = defaultdict(lambda: {"events": 0, "uid": 0, "sec_uid": 0, "webcast_uid": 0,
                                 "masked": 0, "anon_uid": 0, "uids": set()})
    samples = []
    unknown = defaultdict(list)
    lock = threading.Lock()

    def on_raw_event(method, payload):
        with lock:
            methods[method] += 1
        if args.dump_unknown and len(unknown[method]) < 3:
            with lock:
                unknown[method].append({
                    "hex": payload.hex(),
                    "decoded": blind_decode(payload),
                })

    def on_live_event(ev):
        with lock:
            count_user(ev, stats, samples)

    live = DouyinLive(live_id=None if room_id else live_id, auth_=auth,
                      room_id=room_id, on_raw_event=on_raw_event,
                      on_live_event=on_live_event,
                      on_status=lambda st, msg: print(f"  [{st}] {msg}") if st != "listening" else None)
    thread = threading.Thread(target=live.start_ws, daemon=True)
    thread.start()
    print(f"抓 {args.seconds} 秒 …")
    try:
        time.sleep(args.seconds)
    except KeyboardInterrupt:
        pass
    live.stop()
    time.sleep(0.5)

    print("\n=== 方法计数 ===")
    for name, count in methods.most_common():
        print(f"  {name}: {count}")

    print("\n=== 身份字段覆盖率（人相关消息）===")
    report = {"room": room, "live_id": live_id, "room_id": room_id,
              "method_counts": dict(methods), "stats": {}, "masked_samples": samples,
              "unknown": {k: [{"hex": v["hex"], "decoded": v["decoded"]} for v in vals]
                          for k, vals in unknown.items()}}
    for method, st in stats.items():
        row = dict(st)
        row["unique_uids"] = len(row.pop("uids"))
        report["stats"][method] = row
        print(f"  {method}: n={row['events']} uid={row['uid']} sec_uid={row['sec_uid']} "
              f"webcast_uid={row['webcast_uid']} 脱敏={row['masked']} 匿名占位uid={row['anon_uid']} "
              f"唯一uid={row['unique_uids']}")

    verdict = "未知"
    total_masked = sum(s["masked"] for s in stats.values())
    total_events = sum(s["events"] for s in stats.values())
    if total_events:
        verdict = ("这个房间能认出人（uid + sec_uid 齐全，可查主页）"
                   if total_masked == 0 else
                   f"这个房间有脱敏用户（{total_masked}/{total_events} 条），脱敏用户只能靠 webcast_uid")
    report["verdict"] = verdict
    print("\n=== 结论 ===")
    print(" ", verdict)

    if unknown:
        print("\n=== 未解码消息（前 3 条已盲解）===")
        for method, vals in unknown.items():
            print(f"  {method}: {len(vals)} 条")
            decoded = vals[0]["decoded"]
            if isinstance(decoded, dict):
                print("    顶层字段:", list(decoded.keys())[:12])

    report_path = os.path.join(outdir, "report.json")
    with open(report_path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=1)
    print(f"\n报告已保存：{report_path}")


if __name__ == "__main__":
    main()
