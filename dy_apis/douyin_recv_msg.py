import hashlib
import json
import time

import websocket
from websocket import WebSocketApp

from dy_apis.douyin_api import DouyinAPI
from builder.auth import DouyinAuth
from builder.header import HeaderBuilder
from builder.params import Params
from static import Live_pb2, Response_pb2


class DouyinRecvMsg:
    appKey = "e1bd35ec9db7b8d846de66ed140b1ad9"
    fpId = '9'

    # 重连退避：1 秒起，指数增长，上限 30 秒
    RECONNECT_BACKOFF_START = 1.0
    RECONNECT_BACKOFF_MAX = 30.0

    # 抖音 IM message_type 的常见取值
    MSG_TYPE_NAMES = {
        7: "text",        # 文本
        5: "emoji",       # 表情包
        17: "voice",      # 语音
        27: "image",      # 图片
        8: "video",       # 分享视频
        50001: "read",    # 已读回执
    }

    def __init__(self, auth: DouyinAuth, auto_reconnect=True,
                 on_message=None, on_status=None):
        self.auto_reconnect = auto_reconnect
        self.auth = auth
        self.ws = None
        self.on_message_callback = on_message   # 结构化消息回调
        self.on_status_callback = on_status     # 连接状态回调
        self._should_reconnect = False   # on_error 打标记，真正重连在 start() 的循环里
        self._stopped = False            # stop() 置位，用来跳出重连循环
        self._opened = False             # 本轮连接是否成功建立过（用来重置退避）
        deviceId = DouyinAPI.get_device_id(auth=self.auth)
        accessKey = f'{self.fpId + self.appKey + deviceId}f8a69f1719916z'
        accessKey = hashlib.md5(accessKey.encode(encoding='UTF-8')).hexdigest()
        params = Params()
        (params
         .add_param("aid", "6383")
         .add_param("device_platform", "douyin_pc")
         .add_param("fpid", self.fpId)
         .add_param("device_id", deviceId)
         .add_param("token", self.auth.cookie["sessionid"])
         .add_param("access_key", accessKey)
         )
        self.url = f"wss://frontier-im.douyin.com/ws/v2?{params.toString()}"

    def _emit_status(self, state, message=""):
        if self.on_status_callback is not None:
            try:
                self.on_status_callback({
                    "state": state, "message": message, "ts": time.time(),
                })
            except Exception:
                pass

    def _sender_id(self, sender):
        # MessageBody.sender 在 proto 里声明为 int64，直接返回数字 ID；
        # 兼容部分后端把它解析成对象的情况。
        if sender is None:
            return ""
        if isinstance(sender, (int, float)):
            return str(int(sender))
        uid = getattr(sender, "id", "") or getattr(sender, "uid", "")
        if uid:
            return str(uid)
        return str(sender)

    def _normalize_message(self, response):
        message = response.body.new_message_notify.message
        content_raw = getattr(message, "content", "") or ""
        try:
            content = json.loads(content_raw) if content_raw else {}
        except Exception:
            content = {"raw": content_raw}
        if not isinstance(content, dict):
            content = {"raw": content_raw}
        msg_type = int(getattr(message, "message_type", 0) or 0)
        data = {
            "type": "im",
            "conversation_id": getattr(message, "conversation_id", "") or "",
            "conversation_short_id": getattr(message, "conversation_short_id", 0) or 0,
            "server_message_id": getattr(message, "server_message_id", 0) or 0,
            "index": getattr(message, "index_in_conversation", 0) or 0,
            "message_type": msg_type,
            "message_type_name": self.MSG_TYPE_NAMES.get(msg_type, f"type_{msg_type}"),
            "sender_id": self._sender_id(getattr(message, "sender", "") or ""),
            "content": content,
            "text": "",
            "media_url": "",
            "item_id": "",
            "read_index": 0,
            "ts": time.time(),
        }
        if msg_type == 7:
            data["text"] = content.get("text", "") or ""
        elif msg_type == 5:
            data["media_url"] = (content.get("url", {}) or {}).get("url_list", [""])[0] or ""
        elif msg_type in (17, 27):
            res = content.get("resource_url", {}) or {}
            data["media_url"] = (res.get("url_list") or res.get("origin_url_list") or [""])[0] or ""
        elif msg_type == 8:
            data["item_id"] = content.get("itemId", "") or ""
        elif msg_type == 50001:
            data["read_index"] = content.get("read_index", 0) or 0
        return data

    def on_open(self, ws):
        self._opened = True
        print("WebSocket connection open.")
        self._emit_status("connected", "私信 WebSocket 已连接")

    def on_message(self, ws, message):
        frame = Live_pb2.PushFrame()
        frame.ParseFromString(message)
        if frame.payloadType == 'pb':
            response = Response_pb2.Response()
            response.ParseFromString(frame.payload)
            try:
                data = self._normalize_message(response)
            except Exception as exc:
                print(f'[私信解析失败] {exc}')
                return
            if self.on_message_callback is not None:
                try:
                    self.on_message_callback(data)
                except Exception as exc:
                    print(f'[私信回调失败] {exc}')
            else:
                self._print_message(data)
        elif frame.payloadType == 'text/json':
            try:
                payload = json.loads(frame.payload)
            except Exception:
                payload = frame.payload
            if self.on_message_callback is not None:
                try:
                    self.on_message_callback({
                        "type": "im", "message_type_name": "json",
                        "content": payload, "ts": time.time(),
                    })
                except Exception:
                    pass
            else:
                print(payload)

    def _print_message(self, data):
        sender = data["sender_id"]
        idx = data["index"]
        cid = data["conversation_id"]
        t = data["message_type"]
        if t == 7:
            print(f'【消息编号:{idx}】【聊天室ID:{cid}】【来自:{sender}】文本消息:{data["text"]}')
        elif t == 5:
            print(f'【消息编号:{idx}】【聊天室ID:{cid}】【来自:{sender}】用户表情包消息:{data["media_url"]}')
        elif t == 17:
            print(f'【消息编号:{idx}】【聊天室ID:{cid}】【来自:{sender}】语音信息:{data["media_url"]}')
        elif t == 27:
            print(f'【消息编号:{idx}】【聊天室ID:{cid}】【来自:{sender}】图片信息:{data["media_url"]}')
        elif t == 8:
            print(f'【消息编号:{idx}】【聊天室ID:{cid}】【来自:{sender}】分享视频信息:视频ID{data["item_id"]}')
        elif t == 50001:
            print(f'对方已读，消息标号:{data["read_index"]}')

    def on_error(self, ws, error):
        print("\033[31m### error ###")
        print(error)
        print("### ===error=== ###\033[m")
        self._emit_status("error", str(error))
        # 原写法是 `A or B and self.auto_reconnect`，按优先级等于 `A or (B and ...)`，
        # 于是 ConnectionRefusedError 会绕过 auto_reconnect 开关无条件重连。
        # 另外用 type()== 判断会漏掉子类，改 isinstance。
        if not self.auto_reconnect:
            return
        if isinstance(error, (ConnectionRefusedError,
                              websocket.WebSocketConnectionClosedException)):
            # 这里只打标记。以前是直接调 self.start()，而 start() 内部是阻塞的
            # run_forever —— 每次重连都往调用栈上再压一层，不是循环，
            # 断线次数多了栈会一直涨直到 RecursionError。真正的重连交给 start()。
            self._should_reconnect = True

    def on_close(self, ws, close_status_code, close_msg):
        print("\033[31m### closed ###")
        print(f"status_code: {close_status_code}, msg: {close_msg}")
        self._emit_status("closed", f"私信 WebSocket 已断开（{close_status_code}）")
        print("### ===closed=== ###\033[m")

    def stop(self):
        """外部主动停止：关掉当前连接并让 start() 的重连循环退出。"""
        self._stopped = True
        self.auto_reconnect = False
        if self.ws is not None:
            try:
                self.ws.close()
            except Exception:
                pass

    def _new_ws(self):
        return WebSocketApp(
            url=self.url,
            header={
                'Pragma': 'no-cache',
                'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8,en-GB;q=0.7,en-US;q=0.6',
                'User-Agent': HeaderBuilder.ua,
                'Cache-Control': 'no-cache',
                'Sec-WebSocket-Protocol': 'binary, base64, pbbp2',
                'Sec-WebSocket-Extensions': 'permessage-deflate; client_max_window_bits'
            },
            cookie=self.auth.cookie_str,
            on_message=self.on_message,
            on_error=self.on_error,
            on_close=self.on_close,
            on_open=self.on_open
        )

    def start(self):
        """阻塞运行；断线按退避重连。重连是**循环**，不是递归压栈。"""
        backoff = self.RECONNECT_BACKOFF_START
        while not self._stopped:
            self._should_reconnect = False
            self._opened = False
            self.ws = self._new_ws()
            try:
                self.ws.run_forever(origin='https://www.douyin.com')
            except KeyboardInterrupt:
                self.ws.close()
                break
            except Exception as e:
                print(f"\033[31m### run_forever 异常: {type(e).__name__}: {e} ###\033[m")
                try:
                    self.ws.close()
                except Exception:
                    pass
            if self._stopped or not (self.auto_reconnect and self._should_reconnect):
                break
            if self._opened:
                # 这轮连上过，说明不是持续性故障，退避重置
                backoff = self.RECONNECT_BACKOFF_START
            print(f"\033[33m### {backoff:.0f} 秒后重连 ###\033[m")
            try:
                time.sleep(backoff)
            except KeyboardInterrupt:
                break
            backoff = min(backoff * 2, self.RECONNECT_BACKOFF_MAX)


if __name__ == '__main__':
    # websocket.enableTrace(True)
    web_protect_str = r''
    keys_str = r''
    cookies_str = r''
    auth_ = DouyinAuth()
    auth_.perepare_auth(cookies_str, web_protect_str, keys_str)
    douyinMsg = DouyinRecvMsg(auth_)
    douyinMsg.start()
