# -*- coding: utf-8 -*-
"""批量抓飞书 docx 正文：逐个打开 → 滚动加载 → 存 markdown。"""
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

import websocket

CDP = "http://127.0.0.1:9222"
OUT = Path(r"D:\DouYin_Spider\datas\sop")
CLEAN = re.compile(r"[\u200b\u2060-\u206f\ufeff]")


def _eval(ws, expr, await_promise=False, timeout=40000):
    ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate",
                        "params": {"expression": expr, "returnByValue": True,
                                   "awaitPromise": await_promise, "timeout": timeout}}))
    while True:
        m = json.loads(ws.recv())
        if m.get("id") == 1:
            return ((m.get("result") or {}).get("result") or {}).get("value")


SCROLL = r"""
(async () => {
  const sc = document.scrollingElement || document.body;
  for (let i = 0; i < 18; i++) { sc.scrollTop += 1200; await new Promise(r=>setTimeout(r,320)); }
  sc.scrollTop = 0; await new Promise(r=>setTimeout(r,700));
  return (document.body.innerText || '').length;
})()
"""


def grab(url):
    with urllib.request.urlopen(CDP + "/json/list", timeout=6) as r:
        tabs = [t for t in json.loads(r.read().decode()) if t.get("type") == "page"]
    ws = websocket.create_connection(tabs[0]["webSocketDebuggerUrl"], timeout=60,
                                     suppress_origin=True)
    try:
        _eval(ws, "location.href=%s" % json.dumps(url))
        time.sleep(9)
        _eval(ws, SCROLL, await_promise=True)
        title = _eval(ws, "document.title") or ""
        text = CLEAN.sub("", _eval(ws, "document.body.innerText || ''") or "")
        return title, text
    finally:
        ws.close()


def main():
    urls = sys.argv[1:]
    OUT.mkdir(parents=True, exist_ok=True)
    for i, url in enumerate(urls, 1):
        try:
            title, text = grab(url)
        except Exception as exc:  # noqa: BLE001
            print(f"  [{i}] 失败 {str(exc)[:70]}")
            continue
        name = CLEAN.sub("", title.split(" - ")[0]).strip()
        name = re.sub(r'[\\/:*?"<>|\s]', "_", name)[:42] or f"feishu_{i}"
        (OUT / f"{name}.md").write_text(text, encoding="utf-8")
        links = sorted(set(re.findall(r"https?://[^\s，。)）\"]+", text)))
        print(f"  [{i}] {name} | {len(text)} 字 | 外链 {len(links)}")
        head = [l.strip() for l in text.split("\n") if l.strip()][:6]
        print("       " + " / ".join(h[:24] for h in head[:4]))


if __name__ == "__main__":
    main()
