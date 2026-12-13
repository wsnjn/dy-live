# -*- coding: utf-8 -*-
"""逐节点抓飞书文档全文：点左侧目录节点 → 读正文 → 存 markdown。

跑法：
    python tests/feishu_sop.py --limit 20
前提：调试 Chrome 已登录飞书，并停在那篇 wiki 文档上。
"""
import argparse
import json
import re
import time
import urllib.request
from pathlib import Path

import websocket

CDP = "http://127.0.0.1:9222"
OUT = Path(__file__).resolve().parent.parent / "datas" / "sop"


def page_ws():
    with urllib.request.urlopen(CDP + "/json/list", timeout=6) as r:
        tabs = [t for t in json.loads(r.read().decode())
                if t.get("type") == "page" and "feishu.cn" in (t.get("url") or "")]
    if not tabs:
        raise RuntimeError("没找到飞书标签页")
    return tabs[0]["webSocketDebuggerUrl"]


class S:
    def __init__(self):
        self.ws = websocket.create_connection(page_ws(), timeout=40, suppress_origin=True)
        self.mid = 0
        self._call("Runtime.enable")

    def _call(self, m, p=None):
        self.mid += 1
        self.ws.send(json.dumps({"id": self.mid, "method": m, "params": p or {}}))
        while True:
            x = json.loads(self.ws.recv())
            if x.get("id") == self.mid:
                return x

    def run(self, js, await_promise=True, timeout=40000):
        r = self._call("Runtime.evaluate", {"expression": js, "awaitPromise": await_promise,
                                            "returnByValue": True, "timeout": timeout})
        return ((r.get("result") or {}).get("result") or {}).get("value")

    def close(self):
        try:
            self.ws.close()
        except Exception:  # noqa: BLE001
            pass


# 列出左侧目录节点
LIST_NODES = r"""
(() => {
  const pick = new Set();
  const sels = ['[class*="catalog"] [class*="item"]', '[class*="sidebar"] [class*="item"]',
                '[class*="tree"] [class*="node"]', '[data-testid*="catalog"] *'];
  for (const s of sels) {
    document.querySelectorAll(s).forEach(e => {
      const t = (e.innerText || '').trim();
      if (t && t.length < 40 && !t.includes('\n')) pick.add(e);
    });
  }
  const arr = [...pick].slice(0, 200);
  return JSON.stringify(arr.map(e => (e.innerText || '').trim()).slice(0, 80));
})()
"""

CLICK_NODE = r"""
(async (label) => {
  const all = [...document.querySelectorAll('*')];
  const hit = all.find(e => {
    const t = (e.innerText || '').trim();
    return t === label && e.children.length <= 3;
  });
  if (!hit) return 'NOT_FOUND';
  const t = hit.closest('[class*="item"],[class*="node"],div') || hit;
  t.scrollIntoView({block: 'center'});
  for (const ev of ['pointerdown','mousedown','pointerup','mouseup','click'])
    t.dispatchEvent(new MouseEvent(ev, {bubbles:true, cancelable:true, view:window, button:0}));
  await new Promise(r => setTimeout(r, 2200));
  return 'OK';
})(%s)
"""

READ_BODY = r"""
(() => {
  const cands = ['[class*="editor"]','[class*="doc-content"]','[class*="render"]','main','article'];
  let best = '';
  for (const s of cands) {
    document.querySelectorAll(s).forEach(e => {
      const t = (e.innerText || '').trim();
      if (t.length > best.length) best = t;
    });
  }
  return best || (document.body.innerText || '');
})()
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=20)
    a = ap.parse_args()
    s = S()
    WIKI = "https://zhibogonghui.feishu.cn/wiki/LFWxwlbKniB2CdkJWdzcqF0hnbh"
    s.run("location.href=%s" % __import__("json").dumps(WIKI), await_promise=False)
    time.sleep(10)
    labels = json.loads(s.run(LIST_NODES) or "[]")
    seen = set(); uniq = []
    for x in labels:
        if x and x not in seen:
            seen.add(x); uniq.append(x)
    labels = uniq
    print(f"目录节点 {len(labels)} 个，预览：{labels[:12]}")
    OUT.mkdir(parents=True, exist_ok=True)
    saved = 0
    for i, label in enumerate(labels[: a.limit], 1):
        if not label or len(label) < 2:
            continue
        r = s.run(CLICK_NODE % json.dumps(label))
        if r != "OK":
            continue
        body = s.run(READ_BODY) or ""
        section = body
        m = re.search(re.escape(label), body)
        if m:
            section = body[m.start():][:6000]
        if len(section) < 80:
            continue
        name = re.sub(r"[\\/:*?\"<>|\s]", "_", label)[:40] or f"node{i}"
        (OUT / f"{i:02d}_{name}.md").write_text(f"# {label}\n\n{section}\n", encoding="utf-8")
        saved += 1
        print(f"  [{i}] {label[:24]} → {len(section)} 字")
    s.close()
    print(f"完成：保存 {saved} 节 → {OUT}")


if __name__ == "__main__":
    main()
