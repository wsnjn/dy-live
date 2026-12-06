# -*- coding: utf-8 -*-
"""后台（union.bytedance.com live_flow）观众/聊天抓取：把实名和音浪读出来。

后台聊天区显示的是真实昵称（平台给公会的视图），比直播间前端脱敏友好。
本模块用 CDP 直接把这块文本解析成结构化数据。

跑：
    python -m pulse.backend_chat
    python -m pulse.backend_chat --json
"""
import argparse
import time
from pathlib import Path
import json
import re
import urllib.request

import websocket

CDP = "http://127.0.0.1:9222"
TAB_HINT = "union.bytedance.com"

# 观众行：序号 / 昵称 / [粉丝团] / 00:00:00 / 数值
ROW_RE = re.compile(
    r"(?P<rank>\d{1,3})\s*/\s*(?P<name>[^/]{1,20}?)\s*/\s*"
    r"(?:(?P<club>[^/]{1,12})\s*/\s*)?"
    r"(?P<time>\d{2}:\d{2}:\d{2})\s*/\s*(?P<val>[\d,]+)")


def _eval(js, await_promise=False, timeout=30000):
    with urllib.request.urlopen(CDP + "/json/list", timeout=6) as r:
        tabs = [t for t in json.loads(r.read().decode())
                if TAB_HINT in (t.get("url") or "")]
    if not tabs:
        raise RuntimeError("没找到运营后台标签页（先在调试浏览器里打开它）")
    ws = websocket.create_connection(tabs[0]["webSocketDebuggerUrl"],
                                     timeout=40, suppress_origin=True)
    try:
        ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate",
                            "params": {"expression": js, "returnByValue": True,
                                       "awaitPromise": await_promise,
                                       "timeout": timeout}}))
        while True:
            m = json.loads(ws.recv())
            if m.get("id") == 1:
                return ((m.get("result") or {}).get("result") or {}).get("value")
    finally:
        ws.close()


def click_tab(name, wait_ms=2500):
    js = """
    (async () => {
      const want = %s;
      const all = [...document.querySelectorAll('*')].filter(e => e.children.length === 0
          && (e.textContent || '').trim() === want);
      if (!all.length) return 'NO_TAB';
      const el = all[0].closest('div,span,button,li') || all[0];
      for (const ev of ['pointerdown','mousedown','pointerup','mouseup','click'])
        el.dispatchEvent(new MouseEvent(ev, {bubbles:true, cancelable:true, view:window, button:0}));
      await new Promise(r => setTimeout(r, %d));
      return 'OK';
    })()
    """ % (json.dumps(name), int(wait_ms))
    return _eval(js, await_promise=True)


def room_meta():
    txt = _eval("document.body.innerText || ''") or ""
    flat = txt.replace("\n", " | ")
    m_name = re.search(r"([^|]{2,20})\s*\|\s*已开播\s*(\d{2}:\d{2}:\d{2})", flat)
    m_yin = re.search(r"(\d+)\s*\|\s*获得音浪", flat)
    m_gift = re.search(r"(\d+)\s*\|\s*送礼人数", flat)
    return {
        "anchor": (m_name.group(1).strip() if m_name else ""),
        "live_for": (m_name.group(2) if m_name else ""),
        "yinlang": int(m_yin.group(1)) if m_yin else 0,
        "gifters": int(m_gift.group(1)) if m_gift else 0,
    }


def audience():
    """解析「在线观众」区：昵称 / 消费等级 / 粉丝团 / 观看时长 / 音浪（DOM 提取）。"""
    click_tab("在线观众", 2500)
    js = r"""
    (() => {
      const items = [...document.querySelectorAll('[class*="audienceItem"]')];
      const out = items.map(el => {
        const q = (sel) => el.querySelector(sel);
        const t = (n) => n ? (n.textContent || '').trim() : '';
        const name = t(q('[class*="nickName"]'));
        if (!name) return null;
        const lvlImg = q('[class*="level-"]') || q('img[src*="user_grade_level"]');
        const m = lvlImg ? (lvlImg.getAttribute('src') || '').match(/level_v1_(\d+)/) : null;
        const club = t(q('[class*="ninePoint"]'));
        const avatar = q('img[src*="aweme-avatar"]');
        const nums = [...el.querySelectorAll('[class*="standard-components-format"]')].map(n => t(n));
        const times = [...el.querySelectorAll('span')].map(n => t(n)).filter(s => /^\d{2}:\d{2}:\d{2}$/.test(s));
        return {
          rank: parseInt(t(q('[class*="rank"]')) || '0', 10) || 0,
          name: name,
          level: m ? parseInt(m[1], 10) : 0,
          club: club,
          avatar: avatar ? avatar.getAttribute('src') : '',
          watched: times[0] || '',
          value: nums.length ? (parseInt(nums[nums.length - 1].replace(/,/g, ''), 10) || 0) : 0
        };
      }).filter(Boolean);
      return JSON.stringify(out);
    })()
    """
    raw = _eval(js) or "[]"
    try:
        return json.loads(raw)
    except Exception:  # noqa: BLE001
        return []


def sync_to_store(room_id):
    """把后台实名观众写进 Pulse 库（真实昵称 + 等级 + 粉丝团 + 音浪）。"""
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from pulse.store import Store
    rows = audience()
    st = Store()
    n = 0
    for r in rows:
        try:
            key = "b:" + str(r.get("name") or "")
            st.record_viewer({
                "viewer_key": key,
                "nickname": r.get("name") or "",
                "real_nickname": r.get("name") or "",
                "identity_source": "backend",
                "pay_grade_level": int(r.get("level") or 0),
                "club_name": r.get("club") or "",
                "club_level": 0,
                "avatar": r.get("avatar") or "",
                "uid": "", "sec_uid": "",
            })
            st.record_event(room_id, {"viewer_key": key,
                                      "pay_grade_level": int(r.get("level") or 0),
                                      "nickname": r.get("name") or ""},
                            {"type": "backend", "diamond": int(r.get("value") or 0),
                             "ts": int(time.time())})
            n += 1
        except Exception as exc:  # noqa: BLE001
            print("  同步失败", r.get("name"), exc)
    st.close()
    return n


def hydrate(limit=10):
    """把后台实名观众补成完整档案：按昵称搜索主页 → 写 uid/sec_uid。"""
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from pulse.store import Store
    from utils.common_util import init
    from dy_apis.douyin_api import DouyinAPI

    auth, _ = init()
    st = Store()
    con = st._conn
    rows = con.execute(
        "select viewer_key, nickname from viewers "
        "where identity_source='backend' and ifnull(sec_uid,'')='' limit ?",
        (int(limit),)).fetchall()
    done = 0
    for key, nick in rows:
        try:
            hits = DouyinAPI.search_some_user(auth, nick, 5) or []
        except Exception as exc:  # noqa: BLE001
            print("  搜索失败", nick, str(exc)[:60])
            continue
        if not hits:
            print("  没搜到", nick)
            continue
        u = hits[0] if isinstance(hits[0], dict) else {}
        user = u.get("user") or u
        sec = user.get("sec_uid") or ""
        uid = str(user.get("uid") or "")
        real = user.get("nickname") or nick
        if not sec:
            print("  命中但无 sec_uid:", nick)
            continue
        con.execute("update viewers set sec_uid=?, uid=?, real_nickname=?, "
                    "follower_count=? where viewer_key=?",
                    (sec, uid, real, int(user.get("follower_count") or -1), key))
        con.commit()
        done += 1
        print(f"  补齐 {nick} → {real}（uid {uid[:8]}…）")
    st.close()
    return done


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--chat", action="store_true", help="只读聊天区")
    ap.add_argument("--sync", action="store_true", help="写入 Pulse 库")
    ap.add_argument("--hydrate", action="store_true", help="按昵称补主页")
    ap.add_argument("--room", default="", help="内部 room_id")
    a = ap.parse_args()
    meta = room_meta()
    rows = audience()
    data = {"meta": meta, "audience": rows}
    if a.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        if a.sync and a.room:
            print("已同步到库:", sync_to_store(a.room), "人")
    else:
        print(f"主播：{meta['anchor']}（已播 {meta['live_for']}）"
              f"｜音浪 {meta['yinlang']}｜送礼人数 {meta['gifters']}")
        print(f"在线观众（后台实名视图）{len(rows)} 人：")
        for r in rows:
            print(f"  #{r['rank']} {r['name']} {('[' + r['club'] + ']') if r['club'] else ''} "
                  f"{r['watched']} 音浪 {r['value']}")
