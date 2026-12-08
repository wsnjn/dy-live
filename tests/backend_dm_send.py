# -*- coding: utf-8 -*-
"""在招募后台批量发私信（每个线索先点私信TA，再回车发送）。

用法：
    python tests/backend_dm_send.py --start 0 --limit 3 --text "你好…"
    python tests/backend_dm_send.py --start 0 --limit 3 --dry     # 只看不点
"""
import argparse
import json
import time
import urllib.request
from pathlib import Path

import websocket

CDP = "http://127.0.0.1:9222"
HINT = "expert-database"
DEFAULT_TEXT = "你好，我是运营陆陆，看你在做内容，想聊聊合作机会。"


def _ws():
    with urllib.request.urlopen(CDP + "/json/list", timeout=6) as r:
        tabs = [t for t in json.loads(r.read().decode()) if HINT in (t.get("url") or "")]
    if not tabs:
        raise RuntimeError("没找到招募后台标签页")
    return websocket.create_connection(tabs[0]["webSocketDebuggerUrl"],
                                       timeout=60, suppress_origin=True)


class Session:
    def __init__(self):
        self.ws = _ws()
        self.mid = 0
        self._call("Runtime.enable")

    def _call(self, method, params=None):
        self.mid += 1
        self.ws.send(json.dumps({"id": self.mid, "method": method, "params": params or {}}))
        while True:
            m = json.loads(self.ws.recv())
            if m.get("id") == self.mid:
                return m

    def run(self, js, wait_ms=0, timeout=30000):
        expr = js if not wait_ms else js
        r = self._call("Runtime.evaluate", {"expression": expr, "awaitPromise": True,
                                            "returnByValue": True, "timeout": timeout})
        return ((r.get("result") or {}).get("result") or {}).get("value")

    def close(self):
        try:
            self.ws.close()
        except Exception:  # noqa: BLE001
            pass


CLICK_BTN = r"""
(async (name) => {
  const btns = [...document.querySelectorAll('button,span,div')]
    .filter(e => (e.textContent || '').trim() === '私信TA');
  const cards = btns.map(b => {
    let el = b;
    for (let i = 0; i < 6 && el.parentElement; i++) {
      el = el.parentElement;
      const txt = (el.innerText || '').trim();
      if (txt.length > 8) break;
    }
    const lines = (el.innerText || '').split('\n').map(s => s.trim()).filter(Boolean)
      .filter(s => !['已沟通','私信TA','收藏','不感兴趣','查看主页'].includes(s) && s.length <= 20);
    return {btn: b, name: lines[0] || ''};
  });
  const hit = cards.find(c => c.name === name);
  if (!hit) return 'NOT_FOUND';
  const t = hit.btn.closest('button') || hit.btn;
  for (const ev of ['pointerdown','mousedown','pointerup','mouseup','click'])
    t.dispatchEvent(new MouseEvent(ev, {bubbles:true, cancelable:true, view:window, button:0}));
  await new Promise(r => setTimeout(r, 2600));
  const tail = document.body.innerText || '';
  const m = tail.slice(-500).match(/用户信息\n([^\n]{1,20})/);
  return m ? m[1] : 'OK';
})(%s)
"""

LIST_CARDS = r"""
(() => {
  const btns = [...document.querySelectorAll('button,span,div')]
    .filter(e => (e.textContent || '').trim() === '私信TA');
  return JSON.stringify(btns.map(b => {
    let el = b;
    for (let i = 0; i < 6 && el.parentElement; i++) {
      el = el.parentElement;
      if ((el.innerText || '').trim().length > 8) break;
    }
    const lines = (el.innerText || '').split('\n').map(s => s.trim()).filter(Boolean)
      .filter(s => !['已沟通','私信TA','收藏','不感兴趣','查看主页'].includes(s) && s.length <= 20);
    return lines[0] || '';
  }));
})()
"""

CLICK_BTN_INDEX = r"""
(async (idx) => {
  const btns = [...document.querySelectorAll('button,span,div')]
    .filter(e => (e.textContent || '').trim() === '私信TA');
  if (idx >= btns.length) return 'NO_MORE';
  const t = btns[idx].closest('button') || btns[idx];
  for (const ev of ['pointerdown','mousedown','pointerup','mouseup','click'])
    t.dispatchEvent(new MouseEvent(ev, {bubbles:true, cancelable:true, view:window, button:0}));
  await new Promise(r => setTimeout(r, 2600));
  const tail = document.body.innerText || '';
  const m = tail.slice(-500).match(/用户信息\n([^\n]{1,20})/);
  return m ? m[1] : 'OK';
})(%d)
"""

CLICK_NEXT = r"""
(async () => {
  const skipIdx = __IDX__;
  const btns = [...document.querySelectorAll('button,span,div')]
    .filter(e => (e.textContent || '').trim() === '私信TA');
  const cards = btns.map(b => {
    let el = b;
    for (let i = 0; i < 6 && el.parentElement; i++) {
      el = el.parentElement;
      if ((el.innerText || '').trim().length > 10) break;
    }
    return {btn: b, text: (el.innerText || '')};
  });
  const fresh = cards.filter(c => !/已沟通/.test(c.text));
  const left = fresh.filter(c => !tried.some(n => n && c.text.includes(n)));
  if (!left.length) return 'NO_MORE';
  const hit = left[0];
  const t = hit.btn.closest('button') || hit.btn;
  t.scrollIntoView({block: 'center'});
  await new Promise(r => setTimeout(r, 400));
  for (const ev of ['pointerdown','mousedown','pointerup','mouseup','click'])
    t.dispatchEvent(new MouseEvent(ev, {bubbles:true, cancelable:true, view:window, button:0}));
  await new Promise(r => setTimeout(r, 3000));
  const tail = document.body.innerText || '';
  const m = tail.slice(-500).match(/用户信息\n([^\n]{1,20})/);
  return (m ? m[1] : 'OK') + '|' + /已沟通/.test(tail.slice(-2000)) ;
})()
"""

SEND = r"""
(async (text) => {
  const box = document.querySelector('[contenteditable="true"]') || document.querySelector('textarea');
  if (!box) return 'NO_INPUT';
  box.focus();
  if (box.tagName === 'TEXTAREA') {
    const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value').set;
    setter.call(box, '');
    box.dispatchEvent(new Event('input', {bubbles:true}));
    setter.call(box, text);
    box.dispatchEvent(new Event('input', {bubbles:true}));
  } else {
    document.execCommand('selectAll', false, null);
    document.execCommand('delete', false, null);
    document.execCommand('insertText', false, text);
  }
  await new Promise(r => setTimeout(r, 600));
  for (const type of ['keydown','keypress','keyup']) {
    box.dispatchEvent(new KeyboardEvent(type, {key:'Enter', code:'Enter', keyCode:13,
        which:13, bubbles:true, cancelable:true}));
  }
  await new Promise(r => setTimeout(r, 1800));
  const tail = (document.body.innerText || '').slice(-500);
  return /刚刚/.test(tail) ? 'SENT' : 'UNCERTAIN';
})(%s)
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", type=int, default=0)
    ap.add_argument("--limit", type=int, default=3)
    ap.add_argument("--text", default=DEFAULT_TEXT)
    ap.add_argument("--gap", type=float, default=15.0)
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()

    sent_file = Path(__file__).resolve().parent.parent / "datas" / "dm_sent.json"
    try:
        sent = set(json.loads(sent_file.read_text(encoding="utf-8")))
    except Exception:  # noqa: BLE001
        sent = set()

    s = Session()
    ok = 0
    skipped = 0
    # 每次挑「还没沟通」的第一张卡；发完它会变已沟通，自然推进
    tried = 0
    tried_names = set()
    while ok < a.limit and tried < a.limit * 3:
        tried += 1
        who = s.run(CLICK_NEXT.replace('__TRIED__', json.dumps(sorted(tried_names))))
        if who and who not in (None, "NO_MORE"):
            tried_names.add(str(who).split("|")[0].strip())
        if who in (None, "NO_MORE"):
            print("  没有未沟通的线索了")
            break
        thread = s.run("(document.body.innerText||'').slice(-1500)") or ""
        if a.text[:12] in thread:
            print(f"  {who} 会话里已有这句话，跳过")
            time.sleep(2)
            continue
        if a.dry:
            print(f"  会发给：{who}")
            continue
        res = s.run(SEND % json.dumps(a.text))
        if res != "SENT":
            print(f"  {who} 发送失败({res})，跳过换下一个")
            time.sleep(4)
            continue
        print(f"  [{ok+1}/{a.limit}] {who} → 已发送")
        ok += 1
        time.sleep(a.gap)
    s.close()
    print(f"完成：成功 {ok} 条，跳过 {skipped} 条（已发过）")


if __name__ == "__main__":
    main()
