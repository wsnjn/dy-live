# -*- coding: utf-8 -*-
"""从小红书搜索结果下载直播画面参考图，并生成画廊页。"""
import json
import time
import urllib.request
from pathlib import Path

import websocket

OUT = Path(r"D:\DouYin_Spider\datas\sop\画面参考")
OUT.mkdir(parents=True, exist_ok=True)

# 复用已打开的小红书搜索标签
tabs = [t for t in json.loads(urllib.request.urlopen("http://127.0.0.1:9222/json/list", timeout=6).read().decode())
        if "xiaohongshu.com/search" in (t.get("url") or "")]
if not tabs:
    raise SystemExit("没有小红书搜索页")
ws = websocket.create_connection(tabs[-1]["webSocketDebuggerUrl"], timeout=60, suppress_origin=True)
mid = [0]


def call(m, p=None):
    mid[0] += 1
    ws.send(json.dumps({"id": mid[0], "method": m, "params": p or {}}))
    while True:
        x = json.loads(ws.recv())
        if x.get("id") == mid[0]:
            return x


call("Runtime.enable")
js = """
(async () => {
  const sc=document.scrollingElement||document.body;
  for(let i=0;i<8;i++){ sc.scrollTop+=900; await new Promise(r=>setTimeout(r,450)); }
  const out=[...document.querySelectorAll('img')].map(i=>i.currentSrc||i.src).filter(Boolean);
  return JSON.stringify(out);
})()
"""
r = call("Runtime.evaluate", {"expression": js, "awaitPromise": True,
                              "returnByValue": True, "timeout": 40000})
srcs = json.loads(((r.get("result") or {}).get("result") or {}).get("value", "[]"))
ws.close()
print("页面上图片数:", len(srcs))

seen, saved = set(), []
for u in srcs:
    if not u.startswith("http"):
        continue
    key = u.split("?")[0]
    if key in seen:
        continue
    seen.add(key)
    try:
        req = urllib.request.Request(u, headers={
            "user-agent": "Mozilla/5.0", "referer": "https://www.xiaohongshu.com/"})
        data = urllib.request.urlopen(req, timeout=15).read()
        if len(data) < 8000:
            continue
        idx = len(saved) + 1
        fp = OUT / f"画面_{idx:02d}.jpg"
        fp.write_bytes(data)
        saved.append(fp)
        if len(saved) >= 12:
            break
    except Exception:
        continue

print("已下载:", len(saved))
for f in saved:
    print("  ", f.name, f.stat().st_size // 1024, "KB")
