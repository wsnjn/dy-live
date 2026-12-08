# -*- coding: utf-8 -*-
"""主机可用性探测：这台机器能不能直连抖音（部署前先跑一遍）。

为什么需要：Pulse 的直播监听靠 WebSocket 长连接 + REST 接口，抖音对**境外 IP**
和陌生会话的容忍度很低。把服务搬到云上之前，先确认这台机器的网络能不能到。

用法（在目标服务器上跑）：
    python tests/host_probe.py                     # 只测网络连通性
    python tests/host_probe.py --room 812195156626 # 带 .env 时再解析一个直播间
    python tests/host_probe.py --json out.json     # 结果另存 JSON

退出码：0 = 核心链路可用；1 = 连不上抖音；2 = 能连但直播间解析失败（多半是风控/Cookie）。
"""
import argparse
import json
import os
import socket
import ssl
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOSTS = [
    ("www.douyin.com", 443),
    ("live.douyin.com", 443),
    ("webcast100-ws-web-hl.douyin.com", 443),
]
HTTP_URLS = ["https://www.douyin.com/", "https://live.douyin.com/"]


def dns(host):
    t0 = time.time()
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
        ips = sorted({info[4][0] for info in infos})
        return {"ok": True, "ms": int((time.time() - t0) * 1000), "ips": ips[:4]}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "ms": int((time.time() - t0) * 1000), "error": f"{type(exc).__name__}: {exc}"}


def tls_probe(host, port=443):
    t0 = time.time()
    try:
        ctx = ssl.create_default_context()
        with socket.create_connection((host, port), timeout=8) as raw:
            with ctx.wrap_socket(raw, server_hostname=host) as tls:
                cert = tls.getpeercert() or {}
                return {"ok": True, "ms": int((time.time() - t0) * 1000),
                        "tls": tls.version(), "not_after": cert.get("notAfter", "")}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "ms": int((time.time() - t0) * 1000), "error": f"{type(exc).__name__}: {exc}"}


def http_probe(url):
    t0 = time.time()
    req = urllib.request.Request(url, headers={
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36",
        "accept-language": "zh-CN,zh;q=0.9",
    })
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            body = resp.read(4000).decode("utf-8", "ignore")
            return {"ok": 200 <= resp.status < 400, "ms": int((time.time() - t0) * 1000),
                    "status": resp.status, "bytes": len(body),
                    "has_room_json": "roomId" in body or "roomInfo" in body}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "ms": int((time.time() - t0) * 1000), "error": f"{type(exc).__name__}: {exc}"}


def live_room_probe(web_rid):
    """带 .env 时解析一个直播间，验证「认证 + 房间信息」链路。"""
    sys.path.insert(0, ROOT)
    try:
        from dy_apis.douyin_api import DouyinAPI
        from utils.common_util import init
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"依赖未安装: {type(exc).__name__}: {exc}"}
    try:
        auth, _ = init()
        if auth is None:
            return {"ok": False, "error": "没有登录态（.env 未配置 DY_COOKIES）"}
        t0 = time.time()
        info = DouyinAPI.get_live_info(auth, web_rid) or {}
        return {"ok": bool(info.get("room_id")), "ms": int((time.time() - t0) * 1000),
                "room_id": info.get("room_id"), "title": (info.get("room_title") or "")[:24],
                "anchor_name": info.get("anchor_name") or "",
                "error": None if info.get("room_id") else "没解析出 room_id（可能未开播/风控）"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:160]}"}


def main():
    ap = argparse.ArgumentParser(description="抖音连通性探测")
    ap.add_argument("--room", help="可选：直播间 web_rid，验证认证链路")
    ap.add_argument("--json", help="结果保存到指定 JSON 文件")
    args = ap.parse_args()

    report = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "hostname": socket.gethostname(),
              "dns": {}, "tls": {}, "http": {}, "live": None}

    print("=" * 58)
    print(f"  主机探测  {report['ts']}  {report['hostname']}")
    print("=" * 58)

    for host, port in HOSTS:
        d = dns(host)
        report["dns"][host] = d
        print(f"[DNS] {host:<40} {'OK' if d['ok'] else 'FAIL'} {d['ms']}ms"
              + (f"  {d.get('error','')}" if not d["ok"] else f"  {','.join(d['ips'])}"))

    for host, port in HOSTS:
        t = tls_probe(host, port)
        report["tls"][host] = t
        print(f"[TLS] {host:<40} {'OK' if t['ok'] else 'FAIL'} {t['ms']}ms"
              + (f"  {t.get('tls','')}" if t["ok"] else f"  {t.get('error','')}"))

    for url in HTTP_URLS:
        h = http_probe(url)
        report["http"][url] = h
        print(f"[HTTP] {url:<40} {'OK' if h['ok'] else 'FAIL'} {h['ms']}ms"
              + (f"  status={h.get('status')} roomJson={h.get('has_room_json')}" if h["ok"] else f"  {h.get('error','')}"))

    if args.room:
        live = live_room_probe(args.room)
        report["live"] = live
        print(f"[LIVE] web_rid={args.room:<30} {'OK' if live['ok'] else 'FAIL'} "
              f"{live.get('ms','')}ms  {live.get('title') or live.get('error') or ''}")

    ok_net = all(v["ok"] for v in report["dns"].values()) and \
             all(v["ok"] for v in report["tls"].values()) and \
             all(v["ok"] for v in report["http"].values())
    ok_live = report["live"]["ok"] if report["live"] else True

    print("-" * 58)
    print("结论:", "网络可用" if ok_net else "连不上抖音（换机房/换线路）",
          "| 认证链路" + ("可用" if ok_live else "不可用（风控或 Cookie 失效）") if args.room else "")
    print("-" * 58)

    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)
        print("结果已写入:", args.json)

    if not ok_net:
        return 1
    if args.room and not ok_live:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
