"""抓 30 秒直播间用户，保存完整 sec_uid，然后立刻反查真实身份。

这是「神秘人 → 真实用户」的关键验证。
"""
import asyncio
import json
import sys

sys.path.insert(0, ".")

from dy_apis.douyin_api import DouyinAPI
from dy_live.server import DouyinLive
from utils.common_util import init

LIVE_ID = sys.argv[1] if len(sys.argv) > 1 else "115489312840"
SECONDS = int(sys.argv[2]) if len(sys.argv) > 2 else 30

USERS = {}


def on_live_event(event):
    u = event.get("user") or {}
    sec = u.get("sec_uid") or ""
    if not sec:
        return
    rec = USERS.setdefault(sec, {"user": u, "events": [], "gift_total": 0})
    kind = event.get("type")
    rec["events"].append({"type": kind, "content": event.get("content"), "gift": event.get("gift_name"), "n": event.get("repeat_count")})
    if kind == "gift":
        rec["gift_total"] += int(event.get("repeat_count") or 1)


def on_pk_event(event):
    pass


async def main() -> None:
    auth, _ = init()
    print(f"监听 {LIVE_ID} 共 {SECONDS}s …", flush=True)
    live = DouyinLive(LIVE_ID, auth, on_pk_event=on_pk_event, on_live_event=on_live_event)
    task = asyncio.create_task(live.start_ws())
    await asyncio.sleep(SECONDS)
    task.cancel()
    try:
        await task
    except Exception:
        pass

    print(f"抓到用户 {len(USERS)} 个", flush=True)
    sample = {sec: rec for sec, rec in list(USERS.items())[:8]}
    with open("_live_users.json", "w", encoding="utf-8") as fh:
        json.dump(sample, fh, ensure_ascii=False, indent=1)

    print("\n=== 反查真实身份 ===", flush=True)
    for i, (sec, rec) in enumerate(list(USERS.items())[:6]):
        u = rec["user"]
        url = "https://www.douyin.com/user/" + sec
        try:
            res = DouyinAPI.get_user_info(auth, url)
            info = (res or {}).get("user") or {}
            print("%d) 直播显示=%r（脱敏=%r, 神秘=%s）" % (i + 1, u.get("nickname"), u.get("desensitized_nickname"), u.get("mystery_man")), flush=True)
            print("   反查真实=%r | uid=%s | 粉丝=%s | 作品=%s | 签名=%r" % (
                info.get("nickname"), info.get("uid"), info.get("follower_count"),
                info.get("aweme_count"), str(info.get("signature"))[:40]), flush=True)
        except Exception as exc:  # noqa: BLE001
            print("%d) 反查失败 sec=%s… : %s" % (i + 1, sec[:20], str(exc)[:80]), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
