# -*- coding: utf-8 -*-
"""抓 WebSocket 原始帧，扫描是否存在未脱敏的 sec_uid（MS4wLjABAAAA…）。

用途：验证"匿名房间的 WS 消息里是否仍然带着真实身份"。
如果命中，说明身份藏在房间级消息（RoomRank / RoomUserSeq）里，
只是当前 proto 没解码；补 proto 就能破匿名。

用法：
    python tests/raw_frame_scan.py --web-rid 582692158760 --seconds 20
"""
import argparse
import os
import re
import sys
import threading
import time

sys.path.insert(0, ".")

from dy_live.server import DouyinLive  # noqa: E402
from utils.common_util import init  # noqa: E402

SEC_PAT = re.compile(rb"MS4wLjABAAAA[A-Za-z0-9_\-]{15,}")
WC_PAT = re.compile(rb"MS4wLj[A-Z][A-Za-z0-9_\-]{15,}")

FRAMES = []


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--web-rid", required=True)
    ap.add_argument("--seconds", type=int, default=20)
    args = ap.parse_args()

    auth, _ = init()
    live = DouyinLive(args.web_rid, auth, on_pk_event=lambda e: None, on_live_event=lambda e: None)
    live.on_close = lambda ws, code, msg: print("[close]", code, msg, flush=True)

    orig = live.on_message

    def wrapped(ws, message, *a, **kw):
        try:
            raw = message if isinstance(message, (bytes, bytearray)) else b""
            if raw:
                FRAMES.append((len(raw), raw))
        except Exception:  # noqa: BLE001
            pass
        return orig(ws, message, *a, **kw)

    live.on_message = wrapped

    th = threading.Thread(target=live.start_ws, daemon=True)
    th.start()
    print(f"抓原始帧 {args.seconds}s …", flush=True)
    time.sleep(args.seconds)

    total = sum(n for n, _ in FRAMES)
    print(f"帧数 {len(FRAMES)} | 原始字节 {total}", flush=True)

    # 帧是 gzip 压缩的（start_ws 里 compress=gzip），必须先解压再扫字符串
    import gzip

    plain_frames = []
    for _, raw in FRAMES:
        data = raw
        if raw[:2] == b"\x1f\x8b":
            try:
                data = gzip.decompress(raw)
            except Exception:  # noqa: BLE001
                data = b""
        plain_frames.append((len(data), data))
    plain_total = sum(n for n, _ in plain_frames)
    print(f"解压后字节 {plain_total}", flush=True)

    sec_hits, wc_hits = set(), set()
    for _, raw in plain_frames:
        sec_hits.update(SEC_PAT.findall(raw))
        wc_hits.update(WC_PAT.findall(raw))
    print(f"MS4wLjABAAAA…（真实 sec_uid 形态）命中: {len(sec_hits)}")
    for h in list(sec_hits)[:5]:
        print("   ", h[:60].decode("utf-8", "ignore"))
    print(f"MS4wLj…（任意长令牌）命中: {len(wc_hits)}")
    for h in list(wc_hits)[:5]:
        print("   ", h[:60].decode("utf-8", "ignore"))

    out = "datas/captures/raw_frames.bin"
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "wb") as fh:
        for _, raw in plain_frames:
            fh.write(len(raw).to_bytes(4, "big"))
            fh.write(raw)
    print("解压帧已存", out, os.path.getsize(out), "字节", flush=True)
    os._exit(0)


if __name__ == "__main__":
    main()
