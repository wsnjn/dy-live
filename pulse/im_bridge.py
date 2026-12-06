# -*- coding: utf-8 -*-
"""CDP 驱动抖音私信窗口：会话列表 / 打开会话 / 读消息 / 发消息。

思路：不逆向签名，直接在你的登录态页面里操作 DOM —— 能看到什么就能读到什么，
能输入发送就能发出去。

依赖：本机 Chrome 带 --remote-debugging-port=9222（见 tests/cdp_im_export.py 的启动方式）
"""
import json
import time
import urllib.request

import websocket

CDP = "http://127.0.0.1:9222"
_CONV_SEL = '[data-e2e="conversation-item"]'


class ImBridge:
    def __init__(self, timeout=30):
        self.timeout = timeout

    # ---------- 基础 ----------
    def _ws(self):
        with urllib.request.urlopen(CDP + "/json/list", timeout=5) as r:
            targets = json.loads(r.read().decode())
        pages = [t for t in targets if t.get("type") == "page" and "douyin" in (t.get("url") or "")]
        if not pages:
            pages = [t for t in targets if t.get("type") == "page"]
        if not pages:
            raise RuntimeError("没有可用的浏览器页面（请先启动带调试端口的 Chrome）")
        ws = websocket.create_connection(pages[0]["webSocketDebuggerUrl"],
                                         timeout=self.timeout, suppress_origin=True)
        self._mid = 0
        self._conn = ws
        self._call("Runtime.enable")
        return ws

    def _call(self, method, params=None):
        self._mid += 1
        self._conn.send(json.dumps({"id": self._mid, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(self._conn.recv())
            if msg.get("id") == self._mid:
                return msg

    def _eval(self, expr, await_promise=False, timeout_ms=30000):
        res = self._call("Runtime.evaluate", {
            "expression": expr, "awaitPromise": await_promise,
            "returnByValue": True, "timeout": timeout_ms})
        return ((res.get("result") or {}).get("result") or {}).get("value")

    def close(self):
        try:
            self._conn.close()
        except Exception:  # noqa: BLE001
            pass

    # ---------- 会话列表 ----------
    def list_conversations(self, scroll_times=15):
        self._ws()
        try:
            js = """
            (async () => {
              const seen = new Map();
              const collect = () => {
                document.querySelectorAll('%s').forEach(el => {
                  const nameEl = el.querySelector('.conversationConversationItemtitle');
                  const name = nameEl ? nameEl.textContent.trim() : '';
                  const msgEl = el.querySelector('.ConversationItemHinttextBox');
                  const timeEl = el.querySelector('[class*="timeStr"]');
                  const img = el.querySelector('img');
                  const key = (img && img.src) || name;
                  if (name && !seen.has(key)) seen.set(key, {
                    name, last_msg: msgEl ? msgEl.textContent.trim() : '',
                    time: timeEl ? timeEl.textContent.trim() : '',
                    avatar: img ? img.src : ''
                  });
                });
              };
              const scroller = document.querySelector('[class*="ConversationListwrapper"]')
                            || document.querySelector('[class*="boxList"]');
              for (let i = 0; i < %d; i++) {
                collect();
                if (scroller) scroller.scrollTop = scroller.scrollHeight;
                await new Promise(r => setTimeout(r, 300));
              }
              collect();
              if (scroller) scroller.scrollTop = 0;
              return JSON.stringify([...seen.values()]);
            })()
            """ % (_CONV_SEL, int(scroll_times))
            val = self._eval(js, await_promise=True, timeout_ms=60000)
            return json.loads(val) if val else []
        finally:
            self.close()

    # ---------- 打开某个会话 ----------
    def open_conversation(self, name):
        self._ws()
        try:
            js = """
            (async () => {
              const want = %s;
              const find = () => [...document.querySelectorAll('%s')].find(el => {
                const n = el.querySelector('.conversationConversationItemtitle');
                return n && n.textContent.trim() === want;
              });
              const sc = document.querySelector('[class*="ConversationListwrapper"]')
                      || document.querySelector('[class*="boxList"]');
              let hit = find();
              for (let i = 0; i < 20 && !hit; i++) {
                if (sc) sc.scrollTop += 600;
                await new Promise(r => setTimeout(r, 250));
                hit = find();
              }
              if (!hit) return 'NOT_FOUND';
              const tgt = hit.querySelector('[class*="rowArea2"]') || hit;
              for (const ev of ['pointerdown','mousedown','pointerup','mouseup','click']) {
                tgt.dispatchEvent(new MouseEvent(ev, {bubbles:true, cancelable:true, view:window, button:0}));
              }
              return 'OK';
            })()
            """ % (json.dumps(name), _CONV_SEL)
            out = self._eval(js, await_promise=True, timeout_ms=30000)
            time.sleep(1.2)
            return out or "NOT_FOUND"
        finally:
            self.close()

    # ---------- 读当前会话的消息 ----------
    def read_messages(self, limit=60):
        self._ws()
        try:
            js = """
            (() => {
              const out = [];
              const nodes = document.querySelectorAll('[data-e2e="msg-item-content"]');
              nodes.forEach(n => {
                const t = (n.innerText || '').trim();
                if (!t) return;
                const bubble = n.closest('[class*="MessageBoxcontentBox"]');
                const fromMe = bubble ? /isFromMe/.test(bubble.className) : false;
                out.push({text: t.slice(0, 500), from_me: fromMe});
              });
              const titleEl = document.querySelector('[class*="RightPanelHeadertitle"]');
              return JSON.stringify({
                title: titleEl ? titleEl.textContent.trim() : '',
                total: out.length,
                rows: out.slice(-%d)
              });
            })()
            """ % int(limit)
            val = self._eval(js)
            return json.loads(val) if val else {"title": "", "total": 0, "rows": []}
        finally:
            self.close()

    # ---------- 发消息 ----------
    def send_message(self, text, confirm=False):
        """在当前打开的会话里发一条文字。confirm=False 时不真发（只做预检）。"""
        if not confirm:
            return {"ok": False, "reason": "缺少 confirm"}
        self._ws()
        try:
            js = """
            (() => {
              const box = document.querySelector('[contenteditable="true"]');
              if (!box) return 'NO_INPUT';
              box.focus();
              document.execCommand('insertText', false, %s);
              return 'TYPED';
            })()
            """ % json.dumps(text)
            typed = self._eval(js)
            if typed != "TYPED":
                return {"ok": False, "reason": typed}
            time.sleep(0.4)
            clicked = self._eval("""
            (() => {
              const b = document.querySelector('.e2e-send-msg-btn');
              if (!b) return 'NO_BTN';
              b.dispatchEvent(new MouseEvent('click', {bubbles: true}));
              return 'CLICKED';
            })()
            """)
            time.sleep(0.8)
            return {"ok": clicked == "CLICKED", "detail": clicked}
        finally:
            self.close()


if __name__ == "__main__":
    import sys

    cmd = sys.argv[1] if len(sys.argv) > 1 else "list"
    br = ImBridge()
    if cmd == "list":
        rows = br.list_conversations()
        print(f"会话数: {len(rows)}")
        for r in rows[:10]:
            print("  ", r["name"], "|", (r["last_msg"] or "")[:24], "|", r["time"])
    elif cmd == "open":
        print("打开:", br.open_conversation(sys.argv[2]))
    elif cmd == "read":
        print(json.dumps(br.read_messages(), ensure_ascii=False, indent=1)[:1500])
    elif cmd == "send":
        # 需要显式 --confirm 才真发
        print(br.send_message(sys.argv[3], confirm="--confirm" in sys.argv))
