# -*- coding: utf-8 -*-
"""从已登录的直播页 DOM 读真实数据（本场点赞 / 在线观众 / 1000贡献用户）。

页面上的这些数字都是明文渲染的，直接读 innerText 就是平台真实值，
不依赖任何需要签名的接口。

用法：
    python -m pulse.page_snapshot          # 读一次并打印
    python -m pulse.page_snapshot --save   # 同时写入 datas/live_snapshot.json
"""
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

import websocket

CDP = "http://127.0.0.1:9222"
OUT = Path(__file__).resolve().parent.parent / "datas" / "live_snapshot.json"


def _page_ws(url_part="live.douyin"):
    with urllib.request.urlopen(CDP + "/json/list", timeout=6) as r:
        targets = json.loads(r.read().decode())
    pages = [t for t in targets if t.get("type") == "page" and url_part in (t.get("url") or "")]
    if not pages:
        raise RuntimeError("找不到直播页标签")
    return pages[0]["webSocketDebuggerUrl"]


def _eval(js, await_promise=False):
    ws = websocket.create_connection(_page_ws(), timeout=30, suppress_origin=True)
    try:
        ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate",
                            "params": {"expression": js, "returnByValue": True,
                                       "awaitPromise": await_promise}}))
        while True:
            msg = json.loads(ws.recv())
            if msg.get("id") == 1:
                return ((msg.get("result") or {}).get("result") or {}).get("value")
    finally:
        ws.close()


def _num(text):
    """把 1.6万 / 1085 / 3,000 这类写法转成整数。"""
    m = re.match(r"([\d,]+\.?\d*)\s*(万|千)?", str(text or "").strip())
    if not m:
        return 0
    val = float(m.group(1).replace(",", ""))
    unit = m.group(2)
    if unit == "万":
        val *= 10000
    elif unit == "千":
        val *= 1000
    return int(val)


def _contrib_rows(seg):
    """解析「1000贡献用户」：序号 / 昵称 / [粉丝团] / 贡献值。"""
    lines = [l.strip() for l in seg.split("\n") if l.strip()]
    val_re = re.compile(r"^[\d,]+(\.\d+)?\s*(万|千)?$")
    rows = []
    for i, line in enumerate(lines):
        if not re.fullmatch(r"\d{1,3}", line):
            continue
        if i + 2 >= len(lines):
            break
        name = lines[i + 1]
        if not name or name in ("-", "—") or "：" in name or len(name) > 14:
            continue
        # 有粉丝团时是 名字/团名/数值；没有时是 名字/数值
        if val_re.match(lines[i + 2]):
            club, val = "", lines[i + 2]
        elif i + 3 < len(lines) and val_re.match(lines[i + 3]):
            club, val = lines[i + 2], lines[i + 3]
        else:
            continue
        rows.append({"rank": int(line), "name": name, "club": club,
                     "diamond": _num(val)})
    return rows


def snapshot():
    text = _eval("document.body.innerText || ''") or ""
    flat = text.replace("\n", " | ")
    like = re.search(r"([\d,]+)\s*本场点赞", flat)
    online = (re.search(r"([\d,]+)\s*\|?\s*在线观众", flat)
              or re.search(r"在线观众\s*[·\s]*([\d,]+)", flat))
    total = re.search(r"在线观众\s*\|?\s*[·\s]*\|?\s*([\d,]+)", flat)
    seg_start = text.find("1000贡献用户")
    head_cnt = re.search(r"1000贡献用户\((\d+)\)", text)
    contrib = _contrib_rows(text[seg_start:seg_start + 900]) if seg_start >= 0 else []
    return {
        "ts": int(time.time()),
        "like_total": _num(like.group(1)) if like else 0,
        "online": _num(online.group(1)) if online else 0,
        "online_total": _num(total.group(1)) if total else 0,
        "contribution": contrib,
        "contrib_count": int(head_cnt.group(1)) if head_cnt else len(contrib),
    }


def save(data=None):
    data = data or snapshot()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return data


def load(max_age=180):
    """读快照；超过 max_age 秒视为过期返回 None。"""
    try:
        data = json.loads(OUT.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    if int(time.time()) - int(data.get("ts") or 0) > max_age:
        return None
    return data


if __name__ == "__main__":
    d = snapshot()
    print("本场点赞:", d["like_total"], "| 在线观众:", d["online"], "| 全部:", d["online_total"])
    for r in d["contribution"]:
        print(f"  #{r['rank']} {r['name']} {r['club']} {r['diamond']} 钻")
    if "--save" in sys.argv:
        save(d)
        print("已写入", OUT)
