# -*- coding: utf-8 -*-
"""通过 CDP 驱动 Chrome，在抖音私信页执行提取脚本，拿到会话列表 JSON。

用法：python tests/cdp_im_export.py [url]
输出：datas/im_conversations.json
"""
import json
import sys
import time
import urllib.request

import websocket  # websocket-client

CDP = "http://127.0.0.1:9222"
URL = sys.argv[1] if len(sys.argv) > 1 else "https://www.douyin.com/chat"

EXTRACT = r"""
(async () => {
  const seen = new Map();
  const collect = () => {
    document.querySelectorAll('[data-e2e="conversation-item"]').forEach(el => {
      const nameEl = el.querySelector('.conversationConversationItemtitle');
      const name = nameEl ? nameEl.textContent.trim() : '';
      const msgEl = el.querySelector('.ConversationItemHinttextBox');
      const timeEl = el.querySelector('[class*="timeStr"]');
      const img = el.querySelector('img');
      const key = (img && img.src) || name;
      if (name && !seen.has(key)) seen.set(key, {
        name: name,
        last_msg: msgEl ? msgEl.textContent.trim() : '',
        time: timeEl ? timeEl.textContent.trim() : '',
        avatar: img ? img.src : ''
      });
    });
  };
  const scroller = document.querySelector('[class*="ConversationListwrapper"]')
                || document.querySelector('[class*="boxList"]');
  for (let i = 0; i < 15; i++) {
    collect();
    if (scroller) scroller.scrollTop = scroller.scrollHeight;
    await new Promise(r => setTimeout(r, 350));
  }
  collect();
  return JSON.stringify({count: seen.size, rows: [...seen.values()],
    title: document.title, url: location.href,
    convNodes: document.querySelectorAll('[data-e2e="conversation-item"]').length});
})()
"""


def ws_targets():
    with urllib.request.urlopen(CDP + "/json/list", timeout=5) as r:
        return json.loads(r.read().decode())


def main() -> None:
    targets = [t for t in ws_targets() if t.get("type") == "page"]
    if not targets:
        print("没有可用的 page target")
        return
    page = targets[0]
    ws = websocket.create_connection(page["webSocketDebuggerUrl"], timeout=30,
                                     suppress_origin=True)
    mid = 0

    def call(method, params=None):
        nonlocal mid
        mid += 1
        ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(ws.recv())
            if msg.get("id") == mid:
                return msg

    call("Page.enable")
    call("Runtime.enable")
    call("Page.navigate", {"url": URL})
    print("已打开", URL, "等待加载 …", flush=True)
    time.sleep(12)

    res = call("Runtime.evaluate", {"expression": EXTRACT, "awaitPromise": True,
                                    "returnByValue": True, "timeout": 30000})
    try:
        value = res["result"]["result"]["value"]
    except Exception:
        print("执行失败:", json.dumps(res, ensure_ascii=False)[:400])
        return
    data = json.loads(value)
    print(f"页面标题: {data.get('title')} | 会话节点: {data.get('convNodes')} | 提取: {data.get('count')}")
    for r in (data.get("rows") or [])[:15]:
        print("   ", r.get("name"), "|", (r.get("last_msg") or "")[:20], "|", r.get("time"))
    with open("datas/im_conversations.json", "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    print("已保存 datas/im_conversations.json")
    ws.close()


if __name__ == "__main__":
    main()
