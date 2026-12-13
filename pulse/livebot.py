# -*- coding: utf-8 -*-
"""直播间弹幕自动化：用 CDP 驱动已登录的浏览器，在直播间输入框里发一条弹幕。

为什么走浏览器而不是接口：
    发弹幕要带 a_bogus / ticket 一类签名，逆向成本高且随版本变；
    而「页面上能手动做的事」用 CDP 在同一个登录态里做，最稳。

依赖：
    本机有带 --remote-debugging-port=9222 的 Edge/Chrome（本模块可自动拉起专用实例）。

用法：
    python -m pulse.livebot --state                 # 只看当前页面状态（不发）
    python -m pulse.livebot --send "关注我有小惊喜" --confirm
    python -m pulse.livebot --room 1512066860 --send "..." --confirm
"""
import argparse
import json
import os
import random
import re
import subprocess
import sys
import time
import urllib.request
from urllib.parse import quote

import websocket

CDP = "http://127.0.0.1:9222"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
DEFAULT_PROFILE = os.path.join(os.path.expanduser("~"), ".dsh", "douyin-browser", "cli-profile")

EDITOR_JS = "document.querySelector('[data-e2e=\"live-chatting\"] div[contenteditable=\"true\"]')"

CHAT_JS = r"""
(() => {
  const clean = v => (v ?? '').replace(/\s+/g, ' ').trim();
  const items = [...document.querySelectorAll('.webcast-chatroom___item')]
    .map(n => clean(n.textContent)).filter(Boolean);
  return JSON.stringify(items.slice(-60));
})()
"""

STATE_JS = r"""
(() => {
  const clean = v => (v ?? '').replace(/\s+/g, ' ').trim();
  const visible = el => {
    if (!el) return false;
    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.display !== 'none' && s.visibility !== 'hidden';
  };
  const editor = document.querySelector('[data-e2e="live-chatting"] div[contenteditable="true"]');
  const m = location.pathname.match(/^\/(\d+)/);
  const text = clean(document.body ? document.body.innerText : '');
  const chat = [...document.querySelectorAll('.webcast-chatroom___item')]
    .map(n => clean(n.textContent)).filter(Boolean).slice(-40)
    .map(line => {
      const i = line.indexOf('：');
      return i > 0 ? { user: line.slice(0, i).trim(), text: line.slice(i + 1).trim() } : { user: null, text: line };
    });
  return JSON.stringify({
    url: location.href,
    roomId: m ? m[1] : '',
    title: clean(document.title),
    inputReady: Boolean(editor && visible(editor)),
    placeholder: editor ? (editor.getAttribute('data-placeholder') || '') : '',
    ended: /直播已结束|主播已下播|主播暂时离开|直播已关闭/.test(text),
    loginRequired: /扫码登录|登录后即可|手机扫码登录/.test(text),
    // 掉登录：页面上出现「登录」按钮且没有弹幕输入框（实测 2026-12 会话过期就是这样）
    needLogin: (() => {
      if (editor) return false;
      const btn = [...document.querySelectorAll('button,div,span')]
        .some(n => (n.innerText || '').trim() === '登录' && n.getBoundingClientRect().width > 4);
      return btn || /扫码登录/.test(text);
    })(),
    verificationRequired: /请完成下方验证|请完成验证|安全验证|拖动滑块/.test(text),
    chat: chat.slice(-40),
    bodySample: text.slice(0, 200),
  });
})()
"""


DISCOVER_JS = r"""
(() => {
  const clean = v => (v ?? '').replace(/\s+/g, ' ').trim();
  const out = [], seen = new Set();
  document.querySelectorAll('a[href*="live.douyin.com/"]').forEach(a => {
    const m = /live\.douyin\.com\/(\d{5,20})/.exec(a.href || '');
    if (!m || seen.has(m[1])) return;
    let card = a;
    for (let i = 0; i < 4 && card.parentElement; i++) {
      card = card.parentElement;
      if (card.querySelector('[data-e2e="livecard-title"],[data-e2e="livecard-metatext"]')) break;
    }
    const title = clean(card.querySelector('[data-e2e="livecard-title"]')?.textContent) || clean(a.textContent).slice(0, 40);
    const cardText = clean(card.innerText).slice(0, 200);
    const author = (/@\s*([^\s@]{1,30})/.exec(cardText) || [])[1] || '';
    seen.add(m[1]);
    out.push({ roomId: m[1], url: 'https://live.douyin.com/' + m[1],
               title: title.slice(0, 40), author: author.slice(0, 30) });
  });
  return JSON.stringify(out.slice(0, 60));
})()
"""


# 默认排除：团播、连麦局、PK、游戏/户外/带货。用户只要「个播 · 颜值 · 聊天」。
DEFAULT_EXCLUDE = "团播,多人,连麦,组局,PK,游戏,王者,和平精英,蛋仔,斗地主,户外,带货,开黑,组队"


CATEGORY_JS = r"""
(name) => {
  const clean = v => (v ?? '').replace(/\s+/g, ' ').trim();
  const nodes = [...document.querySelectorAll('div,span')]
    .filter(n => !n.childElementCount && clean(n.innerText) === name);
  for (const node of nodes) {
    let el = node;
    for (let i = 0; i < 4 && el; i++) {
      ['pointerdown','mousedown','pointerup','mouseup','click'].forEach(t =>
        el.dispatchEvent(new MouseEvent(t, {bubbles:true, cancelable:true, view:window, button:0})));
      el = el.parentElement;
    }
    return 'OK';
  }
  return 'NOT_FOUND';
}
"""

SENT_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "datas", "livebot_sent.json")


def _today():
    return time.strftime("%Y-%m-%d")


def load_sent():
    try:
        with open(SENT_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if data.get("date") == _today():
            return set(data.get("ids") or [])
    except Exception:  # noqa: BLE001
        pass
    return set()


def mark_sent(room_id):
    ids = load_sent()
    ids.add(str(room_id))
    try:
        os.makedirs(os.path.dirname(SENT_FILE), exist_ok=True)
        with open(SENT_FILE, "w", encoding="utf-8") as fh:
            json.dump({"date": _today(), "ids": list(ids)[-5000:]}, fh, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        pass


# 「不进的直播间」持久化：设一次，之后每轮都生效（网页输入框会被它预填）
SKIP_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "datas", "livebot_skip.json")

# 默认黑名单：这几个直播间永远不进（用户 2026-12-14 指定）
DEFAULT_SKIP = ["29363781994", "66543279934", "roubao250708"]


def load_skip():
    try:
        with open(SKIP_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        items = data.get("skip") or []
        items = [str(x).strip() for x in items if str(x).strip()]
        if items:
            return items
    except Exception:  # noqa: BLE001
        pass
    return list(DEFAULT_SKIP)


def save_skip(items):
    items = [str(x).strip() for x in (items or []) if str(x).strip()]
    try:
        os.makedirs(os.path.dirname(SKIP_FILE), exist_ok=True)
        with open(SKIP_FILE, "w", encoding="utf-8") as fh:
            json.dump({"skip": items[-200:]}, fh, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        pass
    return items


class LiveBotError(RuntimeError):
    pass


class CdpPage:
    """极简 CDP 客户端：连一个页面 target，Runtime.evaluate / Input.*。"""

    def __init__(self, port=9222, timeout=20):
        self.port = port
        self.timeout = timeout
        self._mid = 0
        self._conn = None

    # ---------- 连接 ----------
    def _list(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json/list", timeout=5) as r:
            return json.loads(r.read().decode())

    def connect(self, prefer="live.douyin.com"):
        targets = [t for t in self._list() if t.get("type") == "page"]
        if not targets:
            raise LiveBotError("没有可用的浏览器页面，请先启动带调试端口的浏览器")
        page = next((t for t in targets if prefer in (t.get("url") or "")), targets[0])
        self._conn = websocket.create_connection(page["webSocketDebuggerUrl"],
                                                 timeout=self.timeout, suppress_origin=True)
        self._mid = 0
        self.call("Page.enable")
        self.call("Runtime.enable")
        return page

    def call(self, method, params=None):
        self._mid += 1
        self._conn.send(json.dumps({"id": self._mid, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(self._conn.recv())
            if msg.get("id") == self._mid:
                if "error" in msg:
                    raise LiveBotError(f"CDP {method} 失败: {msg['error']}")
                return msg

    def eval(self, expr, await_promise=False, timeout_ms=20000):
        res = self.call("Runtime.evaluate", {
            "expression": expr, "awaitPromise": await_promise,
            "returnByValue": True, "timeout": timeout_ms,
        })
        return ((res.get("result") or {}).get("result") or {}).get("value")

    def goto(self, url, wait_ready=25):
        self.call("Page.navigate", {"url": url})
        deadline = time.time() + wait_ready
        while time.time() < deadline:
            time.sleep(0.6)
            try:
                st = self.state()
            except LiveBotError:
                continue
            # 直播间要等弹幕列表也出来才算真的就绪（否则输入框在、弹幕区没初始化）
            if st.get("roomId") and st.get("inputReady") and "直播间" in (st.get("title") or ""):
                chats = self.chat_items()
                if chats:
                    return st
                if time.time() > deadline - 6:
                    return st
        return self.state()

    def chat_items(self):
        try:
            val = self.eval(CHAT_JS)
            return json.loads(val) if val else []
        except Exception:  # noqa: BLE001
            return []

    def close(self):
        try:
            self._conn.close()
        except Exception:  # noqa: BLE001
            pass

    def discover(self):
        """打开直播发现页，读出可进入的房间列表（列表是懒加载的，多等几秒）。"""
        self.goto("https://live.douyin.com/", wait_ready=8)
        for _ in range(12):
            time.sleep(1.2)
            val = self.eval(DISCOVER_JS)
            rooms = json.loads(val) if val else []
            if rooms:
                return rooms
            # 往下滚一点，触发懒加载
            self.eval("window.scrollTo(0, (window.scrollY||0) + 800)")
        return []

    def collect_rooms(self, rounds=3, mode="recommend"):
        """只收「推荐流」（以及可选的「聊天」分类），不跨到舞蹈/游戏等频道。

        mode:
            recommend —— 只用首页推荐流（账号大数据已经推的是颜值聊天个播）
            chat      —— 推荐流 + 聊天分类
            both      —— 同上（别名）
        实测：单页 20 个房间，滚动不再增加；多轮刷新能换出一批新的。
        """
        seen = {}
        for _ in range(max(1, rounds)):
            for room in self.discover():
                seen.setdefault(room["roomId"], room)
            if mode in ("chat", "both"):
                self.eval("(() => { const f = " + CATEGORY_JS + "; return f('聊天'); })()")
                time.sleep(2.0)
                self.eval("window.scrollTo(0, (window.scrollY||0) + 1000)")
                time.sleep(0.8)
                val = self.eval(DISCOVER_JS)
                for room in (json.loads(val) if val else []):
                    seen.setdefault(room["roomId"], room)
        return list(seen.values())

    # ---------- 指定直播间解析 ----------
    def resolve_target(self, token):
        """把「web_rid / 直播间链接 / 抖音号 / 昵称」解析成直播间。

        返回 {"roomId", "url", "title", "how"} 或 {"error": "..."}。
        """
        token = (token or "").strip()
        if not token:
            return {"error": "空"}
        # 1) 纯数字：直接当 web_rid
        if re.fullmatch(r"\d{6,20}", token):
            return {"roomId": token, "url": f"https://live.douyin.com/{token}",
                    "title": "", "how": "web_rid"}
        # 2) 直播间链接
        m = re.search(r"live\.douyin\.com/(\d{5,20})", token)
        if m:
            return {"roomId": m.group(1), "url": f"https://live.douyin.com/{m.group(1)}",
                    "title": "", "how": "链接"}
        # 3) 抖音号 / 昵称：先搜用户，再进主页找「直播中」入口
        kw = token.lstrip("@")
        try:
            self.call("Page.navigate", {"url": "https://www.douyin.com/search/" + quote(kw)})
        except Exception as exc:  # noqa: BLE001
            return {"error": f"搜索页打不开: {exc}"}
        time.sleep(3.0)
        users = json.loads(self.eval(r"""(() => {
          const out = [];
          document.querySelectorAll('a[href*="/user/"]').forEach(a => {
            const href = a.getAttribute('href') || '';
            const t = (a.textContent || '').replace(/\s+/g, ' ').trim();
            if (!out.some(x => x.href === href)) out.push({href, text: t.slice(0, 30)});
          });
          return JSON.stringify(out.slice(0, 6));
        })()""") or "[]")
        for user in users[:3]:
            href = user.get("href") or ""
            if "/user/" not in href:
                continue
            self.call("Page.navigate", {"url": "https://www.douyin.com" + href})
            time.sleep(3.0)
            live = json.loads(self.eval(r"""(() => {
              const m = (location.href.match(/live\.douyin\.com\/(\d{5,20})/) || [])[1];
              const links = [...document.querySelectorAll('a[href*="live.douyin.com/"]')]
                .map(a => (a.href.match(/live\.douyin\.com\/(\d{5,20})/) || [])[1]).filter(Boolean);
              const body = document.body ? document.body.innerText : '';
              return JSON.stringify({room: m || links[0] || '', live: /直播中|正在直播/.test(body)});
            })()""") or "{}")
            if live.get("room"):
                return {"roomId": live["room"], "url": f"https://live.douyin.com/{live['room']}",
                        "title": (user.get("text") or "")[:20], "how": "抖音号→主页"}
        return {"error": "没找到在播的直播间（可能没开播/需登录）"}

    # ---------- 业务 ----------
    def state(self):
        val = self.eval(STATE_JS)
        return json.loads(val) if val else {}

    def _editor_rect(self):
        js = r"""
        (() => {
          const el = document.querySelector('[data-e2e="live-chatting"] div[contenteditable="true"]');
          if (!el) return '';
          const r = el.getBoundingClientRect();
          return JSON.stringify({x: r.left + r.width / 2, y: r.top + r.height / 2, w: r.width, h: r.height});
        })()
        """
        val = self.eval(js)
        return json.loads(val) if val else None

    def send_comment(self, text, wait_echo=8):
        """在当前直播间发一条弹幕，返回 {ok, sent, detail}。"""
        text = (text or "").strip()
        if not text:
            return {"ok": False, "reason": "弹幕内容为空"}
        if len(text) > 100:
            return {"ok": False, "reason": "弹幕最多 100 字"}

        st = self.state()
        if not st.get("roomId"):
            return {"ok": False, "reason": "当前页面不是直播间"}
        if st.get("ended"):
            return {"ok": False, "reason": "直播间已结束"}
        if st.get("loginRequired") or st.get("verificationRequired"):
            return {"ok": False, "reason": "页面要求登录或人机验证，需人工处理"}
        if not st.get("inputReady"):
            return {"ok": False, "reason": "没找到弹幕输入框（可能未登录或被限制发言）"}

        rect = self._editor_rect()
        if not rect:
            return {"ok": False, "reason": "输入框不可见"}
        # 1) 真实点击输入框
        for kind in ("mousePressed", "mouseReleased"):
            self.call("Input.dispatchMouseEvent", {
                "type": kind, "x": rect["x"], "y": rect["y"],
                "button": "left", "clickCount": 1,
            })
        time.sleep(0.25)
        # 2) 清空草稿 + 输入文字
        self.eval(f"({EDITOR_JS} || {{}}).focus && ({EDITOR_JS}).focus()")
        self.call("Input.insertText", {"text": text})
        time.sleep(0.3)
        draft = self.eval(f"(({EDITOR_JS} || {{}}).innerText || '').replace(/\\u200b/g,'').trim()")
        if not draft:
            return {"ok": False, "reason": "输入框没有接收文字（可能被限制发言）"}

        # 3) 回车发送（CDP 真键事件；Slate 编辑器偶尔不吃，再补一次 JS 事件）
        for kind in ("rawKeyDown", "char", "keyUp"):
            params = {"type": kind, "key": "Enter", "code": "Enter",
                      "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13}
            if kind == "char":
                params["text"] = "\r"
            self.call("Input.dispatchKeyEvent", params)
        time.sleep(0.8)
        draft_mid = self.eval(f"(({EDITOR_JS} || {{}}).innerText || '').replace(/\\u200b/g,'').trim()")
        if draft_mid:
            # Slate 编辑器没吃 CDP 的 Enter：补发一组 DOM KeyboardEvent
            self.eval(
                "(() => { const el = " + EDITOR_JS + "; if (!el) return 'NO';"
                " el.focus();"
                " ['keydown','keypress','keyup'].forEach(t => el.dispatchEvent("
                "   new KeyboardEvent(t, {key:'Enter', code:'Enter', keyCode:13, which:13,"
                "   bubbles:true, cancelable:true})));"
                " return 'OK'; })()")
        # 4) 等回显：以弹幕列表里是否出现这条文本为准
        chat_before = sum(1 for line in self.chat_items() if text in line)
        deadline = time.time() + wait_echo
        while time.time() < deadline:
            time.sleep(0.5)
            draft_after = self.eval(f"(({EDITOR_JS} || {{}}).innerText || '').replace(/\\u200b/g,'').trim()")
            hits = sum(1 for line in self.chat_items() if text in line)
            if draft_after == "":
                if hits > chat_before:
                    return {"ok": True, "sent": True, "confirmed": True,
                            "echo": {"text": text}, "detail": "弹幕区读到了这条弹幕"}
                return {"ok": True, "sent": True, "confirmed": False, "echo": None,
                        "detail": "输入框已清空（通常代表已发出）"}
        draft_after = self.eval(f"(({EDITOR_JS} || {{}}).innerText || '').replace(/\\u200b/g,'').trim()")
        if draft_after == "":
            return {"ok": True, "sent": True, "confirmed": False, "detail": "输入框已清空"}
        return {"ok": False, "sent": False, "reason": "回车后输入框没清空，可能没发出去",
                "draft": draft_after[:40]}


def ensure_browser(port=9222, profile=None, prefer_edge=True):
    """没有调试端口就拉一个专用实例（独立 user-data-dir，不碰你正在用的浏览器）。"""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=2):
            return True
    except Exception:  # noqa: BLE001
        pass
    exe = EDGE if prefer_edge and os.path.isfile(EDGE) else CHROME
    profile = profile or DEFAULT_PROFILE
    args = [exe, f"--remote-debugging-port={port}", f"--user-data-dir={profile}",
            "--no-first-run", "--no-default-browser-check",
            "https://live.douyin.com/"]
    subprocess.Popen(args, close_fds=True)
    for _ in range(40):
        time.sleep(0.5)
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=2):
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


def _filter_rooms(rooms, exclude=DEFAULT_EXCLUDE):
    """只留「个播 · 颜值 · 聊天」：按标题/主播名排除团播、连麦、PK、游戏等。"""
    keys = [k.strip() for k in (exclude or "").split(",") if k.strip()]
    if not keys:
        return rooms, []
    kept, dropped = [], []
    for room in rooms:
        text = f"{room.get('title') or ''} {room.get('author') or ''}"
        hit = next((k for k in keys if k in text), None)
        if hit:
            dropped.append({**room, "why": hit})
        else:
            kept.append(room)
    return kept, dropped


def walk(text, max_rooms=20, interval=(12, 30), stop_event=None, on_log=None, port=9222,
         exclude=DEFAULT_EXCLUDE, mode="recommend", targets=None, skip=None, dry_run=False):
    """巡场：从「推荐流」取房间，逐个进房发一句弹幕。

    stop_event: threading.Event，置位即停
    on_log: callable(dict) 用于把进度推给前端
    exclude: 逗号分隔的排除词（团播/连麦/游戏…），按标题+主播名过滤
    targets: 指定直播间列表（web_rid / 链接 / 抖音号 / 昵称），优先巡这些
    skip: **不进的直播间**（web_rid / 链接 / 抖音号 / 昵称），优先级最高，命中就跳过
    dry_run: 只解析和判断，不真的发弹幕（用于预览会进哪些房间）
    返回每条房间的结果列表。
    """
    def log(payload):
        if on_log:
            try:
                on_log(payload)
            except Exception:  # noqa: BLE001
                pass

    if not ensure_browser(port):
        return [{"ok": False, "reason": "浏览器调试端口没起来"}]
    page = CdpPage(port=port)
    page.connect()
    results = []
    visited = set()
    done_today = load_sent()
    empty_rounds = 0

    # 2) 「不进的直播间」：先解析成 room_id，同时保留原文用于匹配标题/主播名
    skip_tokens = [t.strip() for t in (skip or []) if t and t.strip()]
    if not skip_tokens:
        skip_tokens = load_skip()          # 没传就用持久化的黑名单
    else:
        save_skip(skip_tokens)
    skip_ids = set()
    skip_names = set()
    for token in skip_tokens:
        if re.fullmatch(r"\d{6,20}", token):
            skip_ids.add(token)
            continue
        m = re.search(r"live\.douyin\.com/(\d{5,20})", token)
        if m:
            skip_ids.add(m.group(1))
            continue
        try:
            r = page.resolve_target(token)
            if r.get("roomId"):
                skip_ids.add(r["roomId"])
                if r.get("title"):
                    skip_names.add(str(r["title"]))
        except Exception:  # noqa: BLE001
            pass

    def is_skipped(room):
        rid = str(room.get("roomId") or "")
        if rid and rid in skip_ids:
            return "黑名单（room_id）"
        text = f"{room.get('title') or ''} {room.get('author') or ''}"
        for name in skip_names:
            if name and name in text:
                return f"黑名单（{name}）"
        for token in skip_tokens:
            if token and token in text:
                return f"黑名单（{token}）"
        return ""

    def visit(room):
        """进一个房间并发一条；返回记录，并在需要人工处理时置位 stop_event。"""
        visited.add(room["roomId"])
        st = page.goto(room["url"], wait_ready=20)
        rec = {"room": room["roomId"], "title": (room.get("title") or "")[:24],
               "ts": int(time.time())}
        if not st.get("roomId"):
            rec.update({"ok": False, "reason": "页面没进到直播间"})
        elif st.get("ended"):
            rec.update({"ok": False, "reason": "直播间已结束"})
        elif st.get("needLogin"):
            rec.update({"ok": False, "reason": "浏览器登录已失效：请在专用浏览器里扫码登录后重试"})
            if stop_event is not None:
                stop_event.set()
        elif st.get("loginRequired") or st.get("verificationRequired"):
            rec.update({"ok": False, "reason": "需要人工登录/验证，已停止"})
            if stop_event is not None:
                stop_event.set()
        elif not st.get("inputReady"):
            rec.update({"ok": False, "reason": "没有弹幕输入框"})
        elif dry_run:
            rec.update({"ok": False, "dry_run": True, "reason": "预览模式：不发送"})
        else:
            time.sleep(random.uniform(0.8, 1.6))
            out = page.send_comment(text)
            rec.update(out)
            if out.get("ok"):
                mark_sent(room["roomId"])
        return rec

    try:
        # 1) 先巡「指定直播间」（web_rid / 链接 / 抖音号 / 昵称）
        for token in (targets or []):
            if stop_event is not None and stop_event.is_set():
                break
            if len(results) >= max_rooms:
                break
            resolved = page.resolve_target(token)
            if not resolved.get("roomId"):
                log({"stage": "target", "token": token, "ok": False,
                     "reason": resolved.get("error") or "解析失败"})
                continue
            why = is_skipped(resolved)
            if why:
                log({"stage": "target", "token": token, "ok": False,
                     "reason": why, "room": resolved["roomId"]})
                continue
            if str(resolved["roomId"]) in done_today:
                log({"stage": "target", "token": token, "ok": False,
                     "reason": "今日已发过，跳过", "room": resolved["roomId"]})
                continue
            log({"stage": "target", "token": token, "ok": True,
                 "room": resolved["roomId"], "how": resolved.get("how")})
            rec = visit(resolved)
            results.append(rec)
            log(rec)
            time.sleep(random.uniform(*interval))

        # 2) 再走「推荐流」
        while len(results) < max_rooms and empty_rounds < 3:
            if stop_event is not None and stop_event.is_set():
                break
            pool = page.collect_rooms(rounds=3, mode=mode)
            pool, dropped = _filter_rooms(pool, exclude)
            before_blacklist = len(pool)
            pool = [r for r in pool if not is_skipped(r)]
            blacklisted = before_blacklist - len(pool)
            fresh = [r for r in pool if r.get("roomId") and r["roomId"] not in visited]
            skipped_today = [r for r in fresh if str(r["roomId"]) in done_today]
            fresh = [r for r in fresh if str(r["roomId"]) not in done_today]
            log({"stage": "discover", "rooms": len(pool), "fresh": len(fresh),
                 "filtered": len(dropped), "blacklisted": blacklisted,
                 "skipped_today": len(skipped_today),
                 "sent": len(results), "target": max_rooms})
            if not fresh:
                empty_rounds += 1
                continue
            empty_rounds = 0
            for room in fresh:
                if stop_event is not None and stop_event.is_set():
                    break
                if len(results) >= max_rooms:
                    break
                rec = visit(room)
                results.append(rec)
                log(rec)
                if stop_event is not None and stop_event.is_set():
                    break
                time.sleep(random.uniform(*interval))
        log({"stage": "done", "sent": sum(1 for r in results if r.get("ok")),
             "tried": len(results),
             "skipped": sum(1 for r in results if not r.get("ok"))})
    finally:
        page.close()
    return results


def send_once(text, room=None, port=9222, confirm=False):
    """在指定/当前直播间发一条（命令行 & 单次测试用）。"""
    if not confirm:
        return {"ok": False, "reason": "缺少 confirm（防止误发）"}
    if not ensure_browser(port):
        return {"ok": False, "reason": "浏览器调试端口没起来"}
    page = CdpPage(port=port)
    try:
        page.connect()
        if room:
            st = page.goto(f"https://live.douyin.com/{room}")
        else:
            st = page.state()
        return page.send_comment(text)
    finally:
        page.close()


def main():
    ap = argparse.ArgumentParser(description="直播间弹幕发送（CDP）")
    ap.add_argument("--state", action="store_true", help="只读页面状态")
    ap.add_argument("--discover", action="store_true", help="读直播发现页的房间列表")
    ap.add_argument("--send", metavar="TEXT", help="要发送的弹幕")
    ap.add_argument("--room", help="直播间 web_rid（不填就用当前页面）")
    ap.add_argument("--confirm", action="store_true", help="真正发送（否则只预检）")
    ap.add_argument("--port", type=int, default=9222)
    args = ap.parse_args()

    if not ensure_browser(args.port):
        sys.exit("浏览器调试端口没起来")
    page = CdpPage(port=args.port)
    try:
        info = page.connect()
        print("target:", info.get("url"))
        if args.room:
            page.goto(f"https://live.douyin.com/{args.room}")
        if args.discover:
            rooms = page.discover()
            print(json.dumps(rooms[:15], ensure_ascii=False, indent=1))
            return
        if args.send:
            out = page.send_comment(args.send) if args.confirm else {"ok": False, "reason": "未加 --confirm，只预检"}
            print(json.dumps(out, ensure_ascii=False))
        if args.state or not args.send:
            st = page.state()
            st.pop("bodySample", None)
            st["chat"] = st.get("chat", [])[-5:]
            print(json.dumps(st, ensure_ascii=False, indent=1))
    finally:
        page.close()


if __name__ == "__main__":
    main()
