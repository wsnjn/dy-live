# -*- coding: utf-8 -*-
"""端到端验证：启动 Pulse、连 WS、开一个直播间、等榜单轮询 + 身份解析，把真实结果打出来。

用法（Pulse 已启动或脚本自己起）：
    .venv\\Scripts\\python.exe tests\\e2e_check.py --web-rid 313001775400 --seconds 120
"""
import argparse
import asyncio
import json
import sys
import time

sys.path.insert(0, ".")

import websockets  # noqa: E402

WS = "ws://127.0.0.1:8766"


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--web-rid", required=True)
    ap.add_argument("--seconds", type=int, default=120)
    args = ap.parse_args()

    async with websockets.connect(WS, max_size=None) as ws:
        hello = json.loads(await ws.recv())
        print("hello: auth=%s stats=%s" % (hello.get("auth"), hello.get("stats")), flush=True)
        await ws.send(json.dumps({"type": "start", "live_id": args.web_rid}))
        print("已发送 start", args.web_rid, flush=True)

        deadline = time.time() + args.seconds
        viewers_payload = None
        identity_found = []
        while time.time() < deadline:
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=max(1.0, deadline - time.time()))
            except asyncio.TimeoutError:
                break
            msg = json.loads(raw)
            t = msg.get("type")
            if t == "viewers":
                viewers_payload = msg
                rows = msg.get("viewers") or []
                known = [r for r in rows if r.get("real_nickname")]
                print("  [%3ds] viewers=%d 已知身份=%d" % (int(time.time() - (deadline - args.seconds)), len(rows), len(known)), flush=True)
            elif t == "identity_found":
                identity_found.append(msg)
                print("  identity_found: %s… → %s | 粉丝=%s" % (
                    msg.get("short_id"), msg.get("real_nickname"), msg.get("follower_count")), flush=True)
            elif t == "event":
                ev = msg.get("event") or {}
                u = ev.get("user") or {}
                name = u.get("real_nickname") or u.get("nickname")
                if ev.get("type") in ("gift", "chat") and name:
                    print("  event %-6s %-14s identity=%s" % (ev.get("type"), str(name)[:14], u.get("identity_status") or "-"), flush=True)

        print("\n===== 最终用户榜 =====", flush=True)
        await ws.send(json.dumps({"type": "viewers"}))
        try:
            while True:
                raw = await asyncio.wait_for(ws.recv(), timeout=6)
                msg = json.loads(raw)
                if msg.get("type") == "viewers":
                    viewers_payload = msg
                    break
        except asyncio.TimeoutError:
            pass
        rows = (viewers_payload or {}).get("viewers") or []
        print("共 %d 人" % len(rows), flush=True)
        for r in rows[:20]:
            print("  %-14s 真实=%-14s 状态=%-6s 来源=%-9s 等级=%-3s 事件=%s 弹幕=%s 礼物=%s" % (
                str(r.get("nickname"))[:14], str(r.get("real_nickname") or "-")[:14],
                r.get("identity_status") or "-", r.get("identity_source") or "-",
                r.get("pay_level") or 0, r.get("event_count"), r.get("chat_count"), r.get("gift_count")),
                flush=True)

        await ws.send(json.dumps({"type": "stats"}))
        try:
            raw = await asyncio.wait_for(ws.recv(), timeout=6)
            msg = json.loads(raw)
            print("\nstats:", json.dumps(msg.get("stats"), ensure_ascii=False)[:400], flush=True)
        except asyncio.TimeoutError:
            pass


if __name__ == "__main__":
    asyncio.run(main())
