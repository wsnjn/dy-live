# -*- coding: utf-8 -*-
"""批量抓小红书直播画面参考（多关键词、分类下载、生成画廊）。"""
import json
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path

import websocket

CDP = "http://127.0.0.1:9222"
ROOT = Path(r"D:\DouYin_Spider\datas\sop\画面参考")
MANIFEST = ROOT / "manifest.json"

KWS = [
    ("怼脸播", "怼脸直播 画面"),
    ("半身播", "半身直播 画面"),
    ("躺播", "躺播 直播间"),
    ("飘窗直播", "飘窗直播 布置"),
    ("宿舍直播", "宿舍直播 画面"),
    ("居家直播", "居家直播 房间布置"),
    ("灯光布置", "直播间 灯光 布置"),
    ("背景布置", "直播间 背景 布置"),
    ("补光灯", "直播 补光灯 摆位"),
    ("构图", "直播 构图 比例"),
]

PER_KW = 14
UA = {"user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "referer": "https://www.xiaohongshu.com/"}


def new_tab(url):
    req = urllib.request.Request("http://127.0.0.1:9222/json/new?" + url, method="PUT")
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode())


def grab(tab, scrolls=10):
    ws = websocket.create_connection(tab["webSocketDebuggerUrl"], timeout=60, suppress_origin=True)
    mid = [0]

    def call(m, p=None):
        mid[0] += 1
        ws.send(json.dumps({"id": mid[0], "method": m, "params": p or {}}))
        while True:
            x = json.loads(ws.recv())
            if x.get("id") == mid[0]:
                return x

    call("Runtime.enable")
    js = f"""
    (async () => {{
      const sc=document.scrollingElement||document.body;
      for(let i=0;i<{scrolls};i++){{ sc.scrollTop+=900; await new Promise(r=>setTimeout(r,420)); }}
      const out=[...document.querySelectorAll('img')].map(i=>i.currentSrc||i.src).filter(Boolean);
      return JSON.stringify(out);
    }})()
    """
    r = call("Runtime.evaluate", {"expression": js, "awaitPromise": True,
                                  "returnByValue": True, "timeout": 45000})
    srcs = json.loads(((r.get("result") or {}).get("result") or {}).get("value", "[]"))
    try:
        call("Page.close")
    except Exception:
        pass
    ws.close()
    return srcs


def main():
    ROOT.mkdir(parents=True, exist_ok=True)
    manifest = {}
    seen = set()
    for cat, kw in KWS:
        url = "https://www.xiaohongshu.com/search_result?keyword=" + urllib.parse.quote(kw)
        try:
            tab = new_tab(url)
        except Exception as exc:
            print(f"  [{cat}] 开标签失败 {exc}")
            continue
        time.sleep(6)
        try:
            srcs = grab(tab)
        except Exception as exc:
            print(f"  [{cat}] 抓取失败 {exc}")
            continue
        got = []
        for u in srcs:
            if not u.startswith("http"):
                continue
            key = u.split("?")[0]
            if key in seen:
                continue
            seen.add(key)
            try:
                data = urllib.request.urlopen(
                    urllib.request.Request(u, headers=UA), timeout=15).read()
            except Exception:
                continue
            if len(data) < 8000:
                continue
            ext = ".png" if data[:4] == b"\x89PNG" else (".webp" if data[8:12] == b"WEBP" else ".jpg")
            fp = ROOT / f"{cat}_{len(got)+1:02d}{ext}"
            fp.write_bytes(data)
            got.append(fp.name)
            if len(got) >= PER_KW:
                break
        manifest[cat] = got
        print(f"  {cat}: {len(got)} 张")
    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    print("合计:", sum(len(v) for v in manifest.values()), "张")


if __name__ == "__main__":
    main()
