# -*- coding: utf-8 -*-
"""临时：现在还有没有人机验证？依次试 主页 / 搜索 / 直播信息。"""
import sys

sys.path.insert(0, ".")
from dy_apis.douyin_api import DouyinAPI  # noqa: E402
from utils.common_util import init  # noqa: E402

auth, _ = init()

print("1) get_my_uid:", end=" ")
try:
    print("ok ->", DouyinAPI.get_my_uid(auth))
except Exception as exc:  # noqa: BLE001
    print("失败:", type(exc).__name__, str(exc)[:120])

print("2) get_user_info（主播主页）:", end=" ")
try:
    info = DouyinAPI.get_live_info(auth, "582692158760") or {}
    sec = info.get("sec_uid") or ""
    user = (DouyinAPI.get_user_info(auth, "https://www.douyin.com/user/" + sec) or {}).get("user") or {}
    print("ok ->", user.get("nickname"), "| 粉丝:", user.get("follower_count"))
except Exception as exc:  # noqa: BLE001
    print("失败:", type(exc).__name__, str(exc)[:160])

print("3) search_live:", end=" ")
try:
    res = DouyinAPI.search_live(auth, "聊天", "0", "15")
    print("status_code =", res.get("status_code"), "| data:", len(res.get("data") or []))
except Exception as exc:  # noqa: BLE001
    print("失败:", type(exc).__name__, str(exc)[:120])
