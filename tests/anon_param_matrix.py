# -*- coding: utf-8 -*-
"""匿名墙参数矩阵：同一房同一时刻，换参数/头看谁能吐出真实 uid / sec_uid。"""
import itertools
import json
import re
import sys

sys.path.insert(0, "D:/DouYin_Spider")
from utils import http_client as requests          # noqa: E402
from utils.common_util import init                 # noqa: E402
from dy_apis.douyin_api import DouyinAPI           # noqa: E402

ROOM_ID = "7716101349502749474"
WEB_RID = "563689302709"
ANCHOR_ID = "7630474308079879205"
SEC_ANCHOR = "MS4wLjABAAAA0MR_hjpbcsM9z4ra82iXHWEx-y6hkziGVBDoXTom-X3Fly4yAV4_V0mqv2UuiLpX"


def stat(txt):
    real = set(re.findall(r'"uid"\s*:\s*"?(\d{6,})', txt)) - {"111111", "0"}
    sec = set(re.findall(r'"sec_uid"\s*:\s*"([^"]{8,})"', txt))
    return len(real), len(sec), len(txt)


def main():
    auth, _ = init()
    base = ("https://webcast5-ws-web-lf.douyin.com/webcast/ranklist/audience/")
    variants = {
        "sec_anchor_filled": {"room_id": ROOM_ID, "anchor_id": ANCHOR_ID,
                              "sec_anchor_id": SEC_ANCHOR, "rank_type": "30"},
        "rank_type_10": {"room_id": ROOM_ID, "anchor_id": ANCHOR_ID,
                         "sec_anchor_id": SEC_ANCHOR, "rank_type": "10"},
        "rank_type_1000": {"room_id": ROOM_ID, "anchor_id": ANCHOR_ID,
                           "sec_anchor_id": SEC_ANCHOR, "rank_type": "1000"},
        "web_rid_only": {"web_rid": WEB_RID, "rank_type": "30"},
        "no_rank_type": {"room_id": ROOM_ID, "anchor_id": ANCHOR_ID},
    }
    for name, p in variants.items():
        try:
            r = requests.get(base, params=p, cookies=auth.cookie, verify=False,
                             timeout=12,
                             headers={"referer": f"https://live.douyin.com/{WEB_RID}"})
            u, s, n = stat(r.text or "")
            print(f"  {name:20s} HTTP {r.status_code} len={n:6d} 真实uid={u} sec_uid={s}")
        except Exception as exc:  # noqa: BLE001
            print(f"  {name:20s} 失败 {type(exc).__name__}: {str(exc)[:60]}")

    # 兜底：项目自己的实现（带完整签名）
    try:
        d = DouyinAPI.get_live_contribution_rank(auth, ROOM_ID, ANCHOR_ID, SEC_ANCHOR,
                                                 web_rid=WEB_RID)
        txt = json.dumps(d, ensure_ascii=False)
        u, s, n = stat(txt)
        print(f"  {'DouyinAPI(签名)':20s} len={n:6d} 真实uid={u} sec_uid={s}")
    except Exception as exc:  # noqa: BLE001
        print(f"  DouyinAPI 失败 {type(exc).__name__}: {str(exc)[:60]}")


if __name__ == "__main__":
    main()
