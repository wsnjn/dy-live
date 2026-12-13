# -*- coding: utf-8 -*-
"""抓小红书里「苏江 运营」相关笔记正文，存成 markdown。

前提：调试 Chrome 已登录小红书（--remote-debugging-port=9222）。
"""
import json
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path

import websocket

CDP = "http://127.0.0.1:9222"
OUT = Path(__file__).resolve().parent.parent / "datas" / "sujiang_sop"
KEYWORD = "苏江 运营"


def page_ws():
    with urllib.request.urlopen(CDP + "/json/list", timeout=6) as r:
        tabs = [t for t in json.loads(r.read().decode())
                if t.get("type") == "page" and "xiaohongshu" in (t.get("url") or "")]
    if not tabs:
        raise RuntimeError("没找到小红书标签页")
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

    def run(self, js, await_promise=True, timeout=30000):
        r = self._call("Runtime.evaluate", {"expression": js, "awaitPromise": await_promise,
                                            "returnByValue": True, "timeout": timeout})
        return ((r.get("result") or {}).get("result") or {}).get("value")

    def close(self):
        try:
            self.ws.close()
        except Exception:  # noqa: BLE001
            pass


SEARCH_JS = """
(async (kw) => {
  location.href = 'https://www.xiaohongshu.com/search_result?keyword=' + encodeURIComponent(kw);
  await new Promise(r => setTimeout(r, 6000));
  return location.href;
})(%s)
"""

LIST_JS = r"""
(() => {
  const links = [...document.querySelectorAll('a[href*="/explore/"]')]
    .map(a => ({href: a.href || a.getAttribute('href'), text: (a.innerText || '').trim().slice(0, 80)}))
    .filter(x => x.href);
  const seen = new Set(); const out = [];
  for (const l of links) {
    const id = (l.href.match(/\/explore\/([0-9a-f]+)/) || [])[1];
    if (!id || seen.has(id)) continue;
    seen.add(id); out.push({id: id, href: l.href, text: l.text});
  }
  return JSON.stringify(out.slice(0, 30));
})()
"""

NOTE_JS = r"""
(async () => {
  await new Promise(r => setTimeout(r, 3500));
  const t = (document.querySelector('#detail-title') || {}).innerText ||
            (document.querySelector('h1') || {}).innerText || document.title || '';
  let d = (document.querySelector('#detail-desc') || {}).innerText || '';
  if (!d) {
    const arts = [...document.querySelectorAll('article,[class*="desc"],[class*="noteText"]')];
    d = arts.map(a => (a.innerText || '').trim()).filter(s => s.length > 40).join('\n\n');
  }
  const body = (document.body.innerText || '');
  return JSON.stringify({title: t.trim(), desc: d.trim(), len: body.length,
                         head: body.slice(0, 200)});
})()
"""


def main():
    s = S()
    url = s.run(SEARCH_JS % json.dumps(KEYWORD))
    print("搜索页:", url)
    time.sleep(4)
    raw = s.run(LIST_JS) or "[]"
    notes = json.loads(raw)
    print(f"找到 {len(notes)} 篇候选笔记")
    OUT.mkdir(parents=True, exist_ok=True)
    saved = 0
    for i, n in enumerate(notes[:12], 1):
        try:
            s.run("location.href=%s" % json.dumps(n.get("href") or ("https://www.xiaohongshu.com/explore/" + n["id"])))
            time.sleep(5)
            data = json.loads(s.run(NOTE_JS) or "{}")
        except Exception as exc:  # noqa: BLE001
            print(f"  [{i}] 失败 {str(exc)[:60]}")
            continue
        title = (data.get("title") or n.get("text") or "").strip()
        desc = (data.get("desc") or "").strip()
        if not desc and not title:
            print(f"  [{i}] {n['id']} 无正文（可能需登录/付费）")
            continue
        name = re.sub(r"[\\/:*?\"<>|]", "_", f"{i:02d}_{title[:30] or n['id']}.md")
        (OUT / name).write_text(f"# {title}\n\n来源：https://www.xiaohongshu.com/explore/{n['id']}\n\n{desc}\n",
                                encoding="utf-8")
        saved += 1
        print(f"  [{i}] 保存 {name}（{len(desc)} 字）")
    s.close()
    print(f"完成：保存 {saved} 篇 → {OUT}")


if __name__ == "__main__":
    main()
