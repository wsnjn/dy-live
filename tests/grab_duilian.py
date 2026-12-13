# -*- coding: utf-8 -*-
"""按指定小红书搜索页抓 100 张怼脸播参考，带编号索引页方便挑选。"""
import json
import re
import time
import urllib.request
from pathlib import Path

import websocket

CDP = "http://127.0.0.1:9222"
import sys
URL = sys.argv[1] if len(sys.argv) > 1 else ""
PREFIX = sys.argv[2] if len(sys.argv) > 2 else "怼脸"
ROOTNAME = sys.argv[3] if len(sys.argv) > 3 else "怼脸播精选"
OUT = Path(r"D:\DouYin_Spider\datas\sop") / ROOTNAME
TARGET = 100
UA = {"user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
      "referer": "https://www.xiaohongshu.com/"}


def new_tab(url):
    req = urllib.request.Request("http://127.0.0.1:9222/json/new?" + url, method="PUT")
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode())


def collect(tab, rounds=14, step=900, wait=0.5):
    ws = websocket.create_connection(tab["webSocketDebuggerUrl"], timeout=90, suppress_origin=True)
    mid = [0]

    def call(m, p=None):
        mid[0] += 1
        ws.send(json.dumps({"id": mid[0], "method": m, "params": p or {}}))
        while True:
            x = json.loads(ws.recv())
            if x.get("id") == mid[0]:
                return x

    call("Runtime.enable")
    srcs, seen = [], set()
    for r in range(rounds):
        js = """
        (async () => {
          const sc=document.scrollingElement||document.body;
          sc.scrollTop += %d;
          await new Promise(r=>setTimeout(r,%d));
          return JSON.stringify([...document.querySelectorAll('img')].map(i=>i.currentSrc||i.src).filter(Boolean));
        })()
        """ % (step, int(wait * 1000))
        res = call("Runtime.evaluate", {"expression": js, "awaitPromise": True,
                                        "returnByValue": True, "timeout": 30000})
        for u in json.loads(((res.get("result") or {}).get("result") or {}).get("value", "[]")):
            k = u.split("?")[0]
            if k not in seen:
                seen.add(k)
                srcs.append(u)
        if len(srcs) >= TARGET * 2:
            break
    ws.close()
    return srcs


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*"):
        old.unlink()
    tab = new_tab(URL)
    time.sleep(7)
    srcs = collect(tab)
    print("抓到候选链接:", len(srcs))
    saved = []
    for u in srcs:
        if len(saved) >= TARGET:
            break
        try:
            data = urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=15).read()
        except Exception:
            continue
        if len(data) < 8000:
            continue
        ext = ".png" if data[:4] == b"\x89PNG" else (".webp" if data[8:12] == b"WEBP" else ".jpg")
        idx = len(saved) + 1
        fp = OUT / f"{PREFIX}_{idx:03d}{ext}"
        fp.write_bytes(data)
        saved.append(fp.name)
    print("已保存:", len(saved))

    cards = "".join(
        f'<figure><span class="no">{i+1}</span><img src="{ROOTNAME}/{n}" loading="lazy"></figure>'
        for i, n in enumerate(saved))
    html = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>怼脸播精选（{len(saved)} 张）</title>
<style>
body{{margin:0;background:#0f1115;color:#e5e7eb;font:13px/1.5 "微软雅黑"}}
header{{position:sticky;top:0;background:#12151b;padding:10px 18px;border-bottom:1px solid #232a35}}
h1{{font-size:15px;margin:0 0 4px}}p{{margin:0;color:#9ca3af;font-size:12px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px;padding:14px 18px 60px}}
figure{{margin:0;position:relative;background:#161a21;border:1px solid #232a35;border-radius:10px;overflow:hidden}}
img{{width:100%;display:block}}
.no{{position:absolute;top:6px;left:6px;background:#1d4ed8;color:#fff;font-size:12px;
padding:1px 7px;border-radius:999px}}
</style></head><body>
<header><h1>怼脸播精选 · {len(saved)} 张</h1>
<p>看编号告诉我保留哪几张（如「保留 3 7 12 18」），我把其余的移出脑图。</p></header>
<div class="grid">{cards}</div></body></html>"""
    (OUT.parent / (ROOTNAME + ".html")).write_text(html, encoding="utf-8")
    print("索引页: datas/sop/怼脸播精选.html")


if __name__ == "__main__":
    main()
