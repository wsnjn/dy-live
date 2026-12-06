# -*- coding: utf-8 -*-
"""开播自动发现（独立模块 ③）。

主播名单 → 定时巡检是否在播 → 在播就回报直播间。

单独跑：
    python -m pulse.anchors add https://www.douyin.com/user/<sec_uid>
    python -m pulse.anchors list
    python -m pulse.anchors patrol        # 巡检一轮
名单文件：datas/anchors.json
"""
import argparse
import json
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
FILE = BASE / "datas" / "anchors.json"


def _load():
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"anchors": []}


def _save(data):
    FILE.parent.mkdir(parents=True, exist_ok=True)
    FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _auth():
    sys.path.insert(0, str(BASE))
    from utils.common_util import init
    auth, _ = init()
    return auth


def resolve(url):
    """支持两种链接：主播主页 / 直播间链接。"""
    from dy_apis.douyin_api import DouyinAPI
    url = str(url or "").strip()
    # 直播间链接：live.douyin.com/<web_rid>
    if "live.douyin.com" in url:
        import re
        m = re.search(r"live\.douyin\.com/(\d+)", url)
        if not m:
            return None
        web_rid = m.group(1)
        info = DouyinAPI.get_live_info(_auth(), web_rid) or {}
        return {
            "name": info.get("anchor_name") or info.get("room_title") or "",
            "uid": str(info.get("anchor_id") or info.get("user_id") or ""),
            "sec_uid": info.get("sec_uid") or "",
            "room_id": str(info.get("room_id") or ""),
            "web_rid": web_rid,
            "live_status": 1,
            "url": url,
            "checked_at": int(time.time()),
        }
    info = DouyinAPI.get_user_info(_auth(), url) or {}
    u = info.get("user") or {}
    if not u:
        return None
    return {
        "name": u.get("nickname") or "",
        "uid": str(u.get("uid") or ""),
        "sec_uid": u.get("sec_uid") or "",
        "room_id": str(u.get("room_id") or ""),
        "live_status": int(u.get("live_status") or 0),
        "url": url,
        "tags": [],
        "checked_at": int(time.time()),
    }


def add(url):
    data = _load()
    item = resolve(url)
    if not item:
        return None
    keys = [a.get("uid") for a in data["anchors"]]
    if item["uid"] in keys:
        data["anchors"] = [item if a.get("uid") == item["uid"] else a for a in data["anchors"]]
    else:
        data["anchors"].append(item)
    _save(data)
    return item


TAG_CHOICES = ["自有主播", "重点关心", "测试线索", "外部同行"]


def set_tags(target, tags):
    """给主播打标签：target 可以是 uid / 名字片段 / 完整 url。"""
    data = _load()
    tags = [t for t in tags if t]
    hit = 0
    for a in data.get("anchors") or []:
        url = str(a.get("url") or "")
        name = str(a.get("name") or "")
        uid = str(a.get("uid") or "")
        rid = str(a.get("web_rid") or "")
        if target and (target == uid or target == name or target == url
                       or target in url or target in name or (rid and target == rid)):
            a["tags"] = tags
            hit += 1
    if hit:
        _save(data)
    return hit


def list_anchors():
    return _load().get("anchors") or []


def patrol():
    """巡检一轮：返回 [(主播, 是否在播, room_id)]。"""
    data = _load()
    out = []
    for a in data.get("anchors") or []:
        try:
            now = resolve(a.get("url") or "")
        except Exception as exc:  # noqa: BLE001
            out.append((a.get("name"), False, f"巡检失败: {exc}"))
            continue
        if not now:
            out.append((a.get("name"), False, "解析失败"))
            continue
        a.update(now)
        out.append((a.get("name") or now["name"], bool(now["live_status"]), now["room_id"]))
    _save(data)
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p1 = sub.add_parser("add"); p1.add_argument("url")
    sub.add_parser("list")
    p2 = sub.add_parser("tag")
    p2.add_argument("target")
    p2.add_argument("tags", nargs="*")
    sub.add_parser("patrol")
    a = ap.parse_args()
    if a.cmd == "add":
        it = add(a.url)
        print("已加入名单：", it)
    elif a.cmd == "tag":
        n = set_tags(a.target, a.tags)
        print(f"已更新 {n} 个主播的标签 → {a.tags}")
    elif a.cmd == "list":
        d = _load()
        print(f"主播名单 {len(d['anchors'])} 个：")
        for x in d["anchors"]:
            state = "直播中" if x.get("live_status") else "未开播"
            tags = " ".join(x.get("tags") or []) or "-"
            print(f"  {x.get('name')} / uid {x.get('uid')} / {state} / room {x.get('room_id') or '-'} / 标签 {tags}")
    else:
        rows = patrol()
        for name, live, room in rows:
            print(f"  {name}: {'🔴 在播' if live else '⚪ 未开播'}  {room or ''}")
