import gzip
import sys
import threading
import time
from urllib.parse import urlencode

from websocket import WebSocketApp

import static.Live_pb2 as Live_pb2
from dy_live import wire
from dy_live.pk import PK_MESSAGES, PKMessageHandler, print_pk_event
from dy_apis.douyin_api import DouyinAPI
from builder.header import HeaderBuilder
from builder.params import Params
import utils.common_util as common_util
from utils.dy_util import generate_signature
from utils.user_util import (display_name, fan_club_level, honor_level,
                             is_masked_user, viewer_key)

# Windows 控制台是 GBK，弹幕含 emoji 会 UnicodeEncodeError，按 UTF-8 输出
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def _user_info(user):
    """把 protobuf User 转成字典，供 GUI / Pulse 结构化渲染。

    字段语义按实测校正（见 docs/live-identity-findings.md）：
        uid(1)          普通房间=真实 uid，神秘人房间=111111 占位
        sec_uid(46)     普通房间=MS4wLjABAAAA…（可查主页），神秘人房间=空
        webcast_uid(73) 直播域 id，神秘人房间里是唯一稳定的匿名身份证
    """
    badges = []
    for img in getattr(user, "badge_image_list", []) or []:
        c = getattr(img, "content", None)
        if c is None:
            continue
        name = (getattr(c, "name", "") or "").strip()
        alt = (getattr(c, "alternative_text", "") or "").strip()
        level = getattr(c, "level", 0) or 0
        if name or alt or level:
            badges.append({"name": name, "alt": alt, "level": level})
    uid = int(getattr(user, "id", 0) or 0)
    nickname = (getattr(user, "nickname", "") or "").strip()
    info = {
        "uid": uid,
        "uid_str": (getattr(user, "id_str", "") or "").strip(),
        "sec_uid": (getattr(user, "sec_uid", "") or "").strip(),
        "webcast_uid": (getattr(user, "webcast_uid", "") or "").strip(),
        "nickname": nickname,
        "desensitized_nickname": (getattr(user, "desensitized_nickname", "") or "").strip(),
        "display_id": (getattr(user, "display_id", "") or "").strip(),
        "level": getattr(user, "level", 0) or 0,
        "gender": getattr(user, "gender", 0) or 0,
        "city": (getattr(user, "city", "") or "").strip(),
        "is_follower": bool(getattr(user, "is_follower", False)),
        "is_following": bool(getattr(user, "is_following", False)),
        "follow_status": getattr(user, "follow_status", 0) or 0,
        "fan_ticket_count": getattr(user, "fan_ticket_count", 0) or 0,
        # 匿名/神秘人 + 付费画像
        "mystery_man": getattr(user, "mystery_man", 0) or 0,
        "is_anonymous": bool(getattr(user, "is_anonymous", False)),
        "pay_score": getattr(user, "pay_score", 0) or 0,
        "pay_scores": getattr(user, "pay_scores", 0) or 0,
        "total_recharge_diamond_count": getattr(user, "total_recharge_diamond_count", 0) or 0,
        "consume_diamond_level": getattr(user, "consume_diamond_level", 0) or 0,
        "watch_duration_month": getattr(user, "watch_duration_month", 0) or 0,
        "top_vip_no": getattr(user, "top_vip_no", 0) or 0,
        "user_role": getattr(user, "user_role", 0) or 0,
        "special_id": (getattr(user, "special_id", "") or "").strip(),
        "verified": bool(getattr(user, "verified", False)),
        "badges": badges,
    }
    # 派生字段：一眼能看出"这人能不能认出来"
    info["masked"] = is_masked_user(info)
    info["honor_level"] = honor_level(info)
    info["fan_club_level"] = fan_club_level(info)
    info["viewer_key"] = viewer_key(info)
    info["display_name"] = display_name(info)
    return info


# 抖音 webcast GiftStruct.diamond_count（礼物价值/钻石数）字段号。
# 本项目裁剪后的 Live.proto 未包含该字段，protobuf 解析时会把它保留在消息的
# unknown fields 中；下面把 GiftStruct 序列化回字节流，再手解析读出。
#
# 实测（2026-12-02，跨 3 个直播间采样 629 条礼物，用 blackboxprotobuf 盲解 GiftStruct）：
#   小心心=1 / 你最好看=2 / 为你闪耀=9 / 星光闪耀=9 / 入团卡=1 / 人气票=1
# 这些值和抖音礼物价格一致，对应字段号 12；旧代码写的字段 6 在所有样本里都不存在，
# 所以本场音浪一直统计成 0。
_GIFT_DIAMOND_COUNT_FIELD = 12


def _read_varint_field(data, field_number):
    """从 protobuf 字节流里读指定字段号的首个 varint 值（纯 Python 手解析，兼容各种后端）。"""
    i, n = 0, len(data)
    while i < n:
        key = 0
        shift = 0
        while i < n:
            b = data[i]
            i += 1
            key |= (b & 0x7f) << shift
            if not (b & 0x80):
                break
            shift += 7
        fn, wt = key >> 3, key & 0x7
        if wt == 0:  # varint
            val, shift = 0, 0
            while i < n:
                b = data[i]
                i += 1
                val |= (b & 0x7f) << shift
                if not (b & 0x80):
                    break
                shift += 7
            if fn == field_number:
                return val
        elif wt == 2:  # length-delimited
            ln, shift = 0, 0
            while i < n:
                b = data[i]
                i += 1
                ln |= (b & 0x7f) << shift
                if not (b & 0x80):
                    break
                shift += 7
            i += ln
        elif wt == 5:  # 32-bit fixed
            i += 4
        elif wt == 1:  # 64-bit fixed
            i += 8
        else:  # 未知 wire type，终止解析
            break
    return 0


def _gift_diamond_count(gift_struct):
    """取礼物价值（GiftStruct.diamond_count，字段号 6）。"""
    if gift_struct is None:
        return 0
    try:
        return _read_varint_field(gift_struct.SerializeToString(), _GIFT_DIAMOND_COUNT_FIELD)
    except Exception:
        return 0


class RoomUnavailable(RuntimeError):
    """直播间拿不到（未开播 / 链接不对 / Cookie 失效），重连没有意义。"""


class DouyinLive:
    """抖音直播 WebSocket 客户端。

    参数说明：
        live_id       直播间 URL 里的那串数字（web_rid）
        room_id       内部 room_id：实测 WS 只需要 room_id，给它可以跳过网页解析
        on_live_event 结构化事件回调（chat/gift/member/like/follow/room）
        on_raw_event  未解码消息回调 (method, payload)：补齐 proto 前的取证入口
        on_status     连接状态回调 (state, message)：connecting/listening/reconnecting/error/stopped
        on_room       直播间信息回调 (dict)：给上层落库用

    重连策略（P0 止血）：
        * on_close 不再递归 start_ws（旧实现会叠栈 + 无限刷）
        * 指数退避 1/2/4/8/16 秒，最多 max_retries 次
        * 收到过数据就重置计数；"未开播/被限流"这类错误不重试
    """

    def __init__(self, live_id=None, auth_=None, on_pk_event=None, on_live_event=None,
                 room_id=None, on_raw_event=None, on_status=None, on_room=None,
                 max_retries=5, backoff=(1, 2, 4, 8, 16)):
        self.auth_ = auth_
        self.live_id = live_id
        self.room_id = str(room_id) if room_id else None
        self.ws = None
        self.max_retries = max_retries
        self.backoff = tuple(backoff) or (1, 2, 4, 8, 16)
        self.on_pk_event = on_pk_event
        self.on_live_event = on_live_event
        self.on_raw_event = on_raw_event
        self.on_status = on_status
        self.on_room = on_room
        self.pk_handler = PKMessageHandler()
        self.room_info = {}
        self.frames = 0
        self.events = 0
        self._attempts = 0
        self._verified = False
        self._stopping = threading.Event()
        self._last_close = ""

    # ---------------- 状态 ----------------
    def _notify(self, state, message=""):
        if self.on_status is not None:
            try:
                self.on_status(state, message)
            except Exception:
                pass

    def stop(self):
        """外部停止：不再重连，并关掉当前 socket。"""
        self._stopping.set()
        ws = self.ws
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass

    # ---------------- 协议 ----------------
    def ping(self, ws):
        while not self._stopping.wait(5):
            if ws is not self.ws:
                break
            frame = Live_pb2.PushFrame()
            frame.payloadType = "hb"
            try:
                ws.send(frame.SerializeToString(), opcode=0x02)
            except Exception:
                break

    def on_open(self, ws):
        print("\033[32m### opened ###\033[m")
        # A reconnect may have missed an entire battle or a channel change.
        self.pk_handler = PKMessageHandler()
        if hasattr(self.auth_, "live_websocket_connected"):
            self.auth_.live_websocket_connected = True
        self._notify("listening", f"已连接直播间 {self.live_id or self.room_id}")
        threading.Thread(target=self.ping, args=(ws,), daemon=True).start()

    def on_message(self, ws, message):
        try:
            frame = Live_pb2.PushFrame()
            frame.ParseFromString(message)
            if frame.payloadType in ('hb', 'ack') or not frame.payload:
                return
            origin_bytes = frame.payload
            if origin_bytes.startswith(b'\x1f\x8b'):
                origin_bytes = gzip.decompress(origin_bytes)
            response = Live_pb2.LiveResponse()
            response.ParseFromString(origin_bytes)
            if hasattr(self.auth_, "live_websocket_verified"):
                # A successful protobuf parse proves the websocket payload
                # path, whereas on_open alone only proves the handshake.
                self.auth_.live_websocket_verified = True
            self.frames += 1
            self._verified = True
            self._attempts = 0
            if response.needAck:
                s = Live_pb2.PushFrame()
                s.payloadType = "ack"
                s.payload = response.internalExt.encode('utf-8')
                s.logId = frame.logId
                ws.send(s.SerializeToString(), opcode=0x02)
            for item in response.messagesList:
                if self._dispatch(item):
                    continue
                # 未解码消息（RoomUserSeq / RoomRank / 房间公告…）交给取证回调，
                # 补齐 proto 之前先确认"有没有到、里面有什么"。
                if self.on_raw_event is not None:
                    try:
                        self.on_raw_event(item.method, item.payload)
                    except Exception as exc:  # noqa: BLE001
                        print(f'[raw 回调失败] {item.method}: {exc}')
        except Exception as e:
            print('error')
            print(str(e))

    # ---------------- 消息分发 ----------------
    def _dispatch(self, item):
        """返回 True 表示这条消息已被处理。"""
        method = item.method
        if method.removeprefix('Webcast') in PK_MESSAGES:
            try:
                event = self.pk_handler.handle(method, item.payload, item.msgId)
                if event is not None:
                    print_pk_event(event)
                    if self.on_pk_event is not None:
                        self.on_pk_event(event)
            except Exception as exc:
                # One malformed PK payload/callback must not swallow the
                # other PK/chat/gift items in this response.
                print(f'[PK 消息处理失败] method={method} msg_id={item.msgId}: {exc}')
            return True
        if method == 'WebcastGiftMessage':
            message = Live_pb2.GiftMessage()
            message.ParseFromString(item.payload)
            diamond = _gift_diamond_count(message.gift)
            if self.on_live_event is not None:
                self.on_live_event({
                    "type": "gift",
                    "ts": time.time(),
                    "user": _user_info(message.user),
                    "to_user": _user_info(message.toUser),
                    "gift_name": getattr(message.gift, "name", "") or "",
                    "gift_count": getattr(message, "comboCount", 0) or 0,
                    "gift_id": (getattr(message, "giftId", "") or "").strip(),
                    "gift_struct_id": getattr(message.gift, "id", 0) or 0,
                    "diamond_count": diamond,
                })
            else:
                print(f'\033[1;37;40m[礼物]SEC_UID = {message.user.sec_uid} - {message.user.nickname}\033[m 送给 \033[1;37;40m{message.toUser.sec_uid} - {message.toUser.nickname}\033[m \033[4;30;44m{message.gift.name}\033[m x {message.comboCount}')
            return True
        if method == "WebcastChatMessage":
            message = Live_pb2.ChatMessage()
            message.ParseFromString(item.payload)
            if self.on_live_event is not None:
                self.on_live_event({
                    "type": "chat",
                    "ts": time.time(),
                    "user": _user_info(message.user),
                    "content": getattr(message, "content", "") or "",
                })
            else:
                print(f'\033[1;37;40m[消息]SEC_UID = {message.user.sec_uid} - {message.user.nickname}\033[m : \033[4;30;44m{message.content}\033[m')
            return True
        if method == "WebcastMemberMessage":
            message = Live_pb2.MemberMessage()
            message.ParseFromString(item.payload)
            if self.on_live_event is not None:
                self.on_live_event({
                    "type": "member",
                    "ts": time.time(),
                    "user": _user_info(message.user),
                    "member_count": getattr(message, "memberCount", 0) or 0,
                })
            else:
                print(f'\033[1;37;40m[进入]SEC_UID = {message.user.sec_uid} - {message.user.nickname}\033[m 进入直播间')
            return True
        if method == "WebcastLikeMessage":
            message = Live_pb2.LikeMessage()
            message.ParseFromString(item.payload)
            if self.on_live_event is not None:
                self.on_live_event({
                    "type": "like",
                    "ts": time.time(),
                    "user": _user_info(message.user),
                    "count": getattr(message, "count", 0) or 0,
                    "total": getattr(message, "total", 0) or 0,
                })
            else:
                print(f'\033[1;37;40m[点赞]SEC_UID = {message.user.sec_uid} - {message.user.nickname}\033[m 点赞了 {message.count} 次')
                print(f'\033[1;37;40m[点赞]点赞总数 = {message.total}\033[m')
            return True
        if method == "WebcastSocialMessage":
            message = Live_pb2.SocialMessage()
            message.ParseFromString(item.payload)
            if message.action == 1:
                if self.on_live_event is not None:
                    self.on_live_event({
                        "type": "follow",
                        "ts": time.time(),
                        "user": _user_info(message.user),
                    })
                else:
                    print(f'\033[1;37;40m[关注]SEC_UID = {message.user.sec_uid} - {message.user.nickname}\033[m 关注主播')
            return True
        if method == "WebcastRoomRankMessage":
            # 平台自己的贡献榜：带真实贡献值（音浪），不受"我们什么时候开始监听"影响
            ranks = wire.decode_room_rank(item.payload)
            if self.on_live_event is not None and ranks:
                self.on_live_event({"type": "room_rank", "ts": time.time(), "ranks": ranks})
            return True
        if method == "WebcastRoomUserSeqMessage":
            # 在线观众数：实测字段 3 是总在线人数（与搜索接口 user_count 对得上），
            # 字段 7 是累计观看。它比 RoomStatsMessage 的展示串（"1.2万"）准得多。
            seq = wire.decode_room_user_seq(item.payload)
            if self.on_live_event is not None:
                self.on_live_event({
                    "type": "room",
                    "ts": time.time(),
                    "online": seq["online"],
                    "total_viewer": seq["total_viewer"],
                })
            else:
                print(f'\033[1;37;40m[在线] {seq["online"]} 人（累计 {seq["total_viewer"]}）\033[m')
            return True
        if method == "WebcastRoomStatsMessage":
            message = Live_pb2.RoomStatsMessage()
            message.ParseFromString(item.payload)
            if self.on_live_event is not None:
                self.on_live_event({
                    "type": "room",
                    "ts": time.time(),
                    "display": getattr(message, "displayLong", "") or "",
                })
            else:
                print(f'\033[1;37;40m[房间信息] {message.displayLong}')
            return True
        return False

    def on_error(self, ws, error):
        print("\033[31m### error ###")
        print(error)
        print("### ===error=== ###\033[m")
        self._last_close = f"error: {error}"

    def on_close(self, ws, close_status_code, close_msg):
        # 重连交给 start_ws 的循环处理，这里只记录原因：
        # 旧实现在 on_close 里直接递归 start_ws，被限流时会无限重连且叠栈。
        self._last_close = f"closed({close_status_code}, {close_msg})"
        print("\033[31m### closed ###")
        print(f"status_code: {close_status_code}, msg: {close_msg}")
        print("### ===closed=== ###\033[m")

    # ---------------- 连接 ----------------
    def _resolve_room(self):
        """拿到 room_id / user_unique_id / ttwid。"""
        if self.room_id:
            if self.auth_ is None:
                raise RoomUnavailable("缺少登录态：无法读取自己的 uid")
            try:
                my_uid = DouyinAPI.get_my_uid(self.auth_)
            except Exception as exc:  # noqa: BLE001
                raise RoomUnavailable(f"读取自己的 uid 失败（Cookie 可能失效）：{exc}")
            return {
                "room_id": self.room_id,
                "user_id": str(my_uid),
                "ttwid": (getattr(self.auth_, "cookie", {}) or {}).get("ttwid", ""),
                "anchor_id": "", "sec_uid": "", "room_title": "", "room_status": "2",
                "live_id": self.live_id or self.room_id,
            }
        if not self.live_id:
            raise RoomUnavailable("必须提供 live_id 或 room_id")
        room_info = DouyinAPI.get_live_info(self.auth_, self.live_id)
        if not room_info or not room_info.get('room_id'):
            raise RoomUnavailable(
                f'无法解析直播间 {self.live_id}：可能未开播、链接不对，或 Cookie 已失效。'
                '（live_id 用 live.douyin.com/<这串数字>，不是内部 room_id）'
            )
        status = str(room_info.get("room_status") or "2")
        if status not in ("2", ""):
            raise RoomUnavailable(
                f'直播间 {self.live_id} 当前不在直播状态（room_status={status}），稍后再试')
        room_info["live_id"] = self.live_id
        return room_info

    def _connect_once(self):
        room_info = self._resolve_room()
        self.room_info = room_info
        if self.on_room is not None:
            try:
                self.on_room(room_info)
            except Exception:
                pass
        room_id = str(room_info['room_id'])
        user_id = str(room_info['user_id'])
        params = Params()

        detail_bytes = b""
        try:
            detail_bytes = DouyinAPI.get_webcast_detail(
                self.auth_, user_id, room_id, f"https://live.douyin.com/{self.live_id or room_id}")
        except Exception as exc:  # noqa: BLE001
            print(f'[warn] webcast detail 拉取失败：{exc}')
        frame = Live_pb2.LiveResponse()
        if detail_bytes:
            frame.ParseFromString(detail_bytes)
        else:
            # 实测 detail 可能返回 0 字节，但空 cursor 依然能连上 WS；
            # 这里降级继续，只提示一句，不当致命错误。
            print('[warn] webcast detail 返回 0 字节（可能被限流/未开播），用空 cursor 继续连接')
        (params
         .add_param('app_name', 'douyin_web')
         .add_param('version_code', '180800')
         .add_param('webcast_sdk_version', '1.0.15')
         .add_param('update_version_code', '1.0.15')
         .add_param('compress', 'gzip')
         .add_param('device_platform', 'web')
         .add_param('cookie_enabled', 'true')
         .add_param('screen_width', '1707')
         .add_param('screen_height', '960')
         .add_param('browser_language', 'zh-CN')
         .add_param('browser_platform', 'Win32')
         .add_param('browser_name', 'Mozilla')
         .add_param('browser_version',
                    HeaderBuilder.ua.split('Mozilla/')[-1])
         .add_param('browser_online', 'true')
         .add_param('tz_name', 'Etc/GMT-8')
         .add_param('cursor', str(frame.cursor))
         .add_param('internal_ext', frame.internalExt)
         .add_param('host', 'https://live.douyin.com')
         .add_param('aid', '6383')
         .add_param('live_id', '1')
         .add_param('did_rule', '3')
         .add_param('endpoint', 'live_pc')
         .add_param('support_wrds', '1')
         .add_param('user_unique_id', user_id)
         .add_param('im_path', '/webcast/im/fetch/')
         .add_param('identity', 'audience')
         .add_param('need_persist_msg_count', '15')
         .add_param('insert_task_id', '')
         .add_param('live_reason', '')
         .add_param('room_id', room_id)
         .add_param('heartbeatDuration', '0')
         .add_param('signature', generate_signature(room_id, user_id))
         )
        wss_url = f"wss://webcast100-ws-web-hl.douyin.com/webcast/im/push/v2/?{urlencode(params.get())}"
        self.ws = WebSocketApp(
            url=wss_url,
            header={
                'Pragma': 'no-cache',
                'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8,en-GB;q=0.7,en-US;q=0.6',
                'User-Agent': HeaderBuilder.ua,
                'Upgrade': 'websocket',
                'Cache-Control': 'no-cache',
                'Connection': 'Upgrade',
            },
            cookie=self.auth_.cookie_str,
            on_message=self.on_message,
            on_error=self.on_error,
            on_close=self.on_close,
            on_open=self.on_open
        )
        try:
            self.ws.run_forever(origin='https://live.douyin.com')
        except Exception as e:
            print(str(e))
            try:
                self.ws.close()
            except Exception:
                pass
        if self.on_room is not None and room_info:
            try:
                self.on_room(room_info)       # 断开时再报一次，供上层收尾
            except Exception:
                pass

    def start_ws(self):
        """连接并维持（带指数退避重连）。"""
        self._stopping.clear()
        self._attempts = 0
        while not self._stopping.is_set():
            fatal = None
            try:
                self._connect_once()
            except RoomUnavailable as exc:
                fatal = str(exc)
                self._notify("error", fatal)
            except Exception as exc:  # noqa: BLE001
                self._notify("error", f"直播间连接失败：{type(exc).__name__}: {exc}")
            if fatal:
                return
            if self._stopping.is_set():
                break
            if self._verified:
                self._attempts = 0
            if self._attempts >= self.max_retries:
                self._notify(
                    "error",
                    f"连接连续断开 {self._attempts} 次，已停止重连（{self._last_close or '未知原因'}）。"
                    "请确认直播间是否还在播、Cookie 是否失效。")
                return
            delay = self.backoff[min(self._attempts, len(self.backoff) - 1)]
            self._notify(
                "reconnecting",
                f"连接断开（{self._last_close or '未知原因'}），{delay} 秒后第 "
                f"{self._attempts + 1}/{self.max_retries} 次重连")
            self._attempts += 1
            if self._stopping.wait(delay):
                break
        self._notify("stopped", "监听已停止")


if __name__ == '__main__':
    common_util.load_env()
    live_id = "75409558696"
    # Live REST/WebSocket uses the same Auth session as the main-site APIs;
    # an explicit DY_LIVE_COOKIES remains an opt-in legacy override handled by
    # load_env().
    live = DouyinLive(live_id, common_util.get_live_auth())
    live.start_ws()
