# -*- coding: utf-8 -*-
"""匿名墙探测：换 App 侧域名/参数，看能不能拿到真实 uid / sec_uid。

思路：网页端（www.douyin.com / webcast-web）对匿名用户返回 uid=111111 + 空 sec_uid，
但 App 侧接口（webcast.amemv.com / aweme.snssdk.com）历史上口径不同，值得一试。
"""
import json
import re
import sys

sys.path.insert(0, "D:/DouYin_Spider")
from utils import http_client as requests          # noqa: E402
from utils.common_util import init                 # noqa: E402

ROOM_ID = "7716101349502749474"
WEB_RID = "563689302709"
ANCHOR_ID = "7630474308079879205"

APP_UA = ("com.ss.android.ugc.aweme/340200 (Linux; U; Android 13; zh_CN; "
          "Pixel 6; Build/TQ3A.230805.001; Cronet/TTNetVersion)")
MOBILE_H = {
    "user-agent": APP_UA,
    "accept": "application/json",
    "x-tt-store-region": "cn",
    "x-tt-store-region-src": "did",
}

CASES = [
    ("amemv-audience", "https://webcast.amemv.com/webcast/ranklist/audience/",
     {"room_id": ROOM_ID, "anchor_id": ANCHOR_ID, "aid": "1128",
      "app_name": "aweme", "device_platform": "android", "version_code": "340200",
      "rank_type": "30"}),
    ("amemv-paygrade", "https://webcast.amemv.com/webcast/ranklist/paygrade_seats/",
     {"room_id": ROOM_ID, "aid": "1128", "app_name": "aweme",
      "device_platform": "android", "seats_type": "2"}),
    ("amemv-enter", "https://webcast.amemv.com/webcast/room/enter/",
     {"room_id": ROOM_ID, "aid": "1128", "app_name": "aweme",
      "device_platform": "android"}),
    ("snssdk-audience", "https://aweme.snssdk.com/webcast/ranklist/audience/",
     {"room_id": ROOM_ID, "anchor_id": ANCHOR_ID, "aid": "1128",
      "device_platform": "android"}),
    ("hl-audience", "https://webcast-hl.amemv.com/webcast/ranklist/audience/",
     {"room_id": ROOM_ID, "anchor_id": ANCHOR_ID, "aid": "1128",
      "device_platform": "android"}),
]


def main():
    auth, _ = init()
    for name, url, params in CASES:
        try:
            r = requests.get(url, params=params, headers=MOBILE_H,
                             cookies=auth.cookie, verify=False, timeout=12)
            txt = r.text or ""
            uid_real = len(set(re.findall(r'"uid"\s*:\s*"?(\d{8,})', txt)) -
                           {"111111", "0"})
            sec = len(set(re.findall(r'"sec_uid"\s*:\s*"([^"]{8,})"', txt)))
            print(f"  {name:16s} HTTP {r.status_code} len={len(txt):6d} "
                  f"真实uid={uid_real} sec_uid={sec} | {txt[:90].replace(chr(10), ' ')}")
        except Exception as exc:  # noqa: BLE001
            print(f"  {name:16s} 失败 {type(exc).__name__}: {str(exc)[:70]}")


if __name__ == "__main__":
    main()
