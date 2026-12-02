# -*- coding: utf-8 -*-
"""极简 protobuf 手解析器：只解直播间里"平台自己给的贡献值"那几个消息。

为什么不用现成 proto：Live.proto 是裁剪版，RoomRankMessage / RoomUserSeqMessage
没有定义。实测（docs/live-identity-findings.md）：

    WebcastRoomRankMessage
      1 = Common
      2 = repeated { 1 = User, ... }                     ← 只有人
      3 = repeated { 1 = User, 2 = score, 3 = rank, 5 = 粉丝团等级 }   ← 平台贡献值

    实测分数：JackShen 1204 / 羊刀刀 1200 / 慕斯冬18 701 ...
    这正是"直播间在线观众列表里原本就显示的贡献值"，
    比我们自己把礼物事件加起来准（不会漏掉开始监听前送的）。

REST 的 /webcast/ranklist/audience/ 里 score 恒为 1（那是排名占位，不是贡献值），
所以这里只从 WS 消息里取。
"""
import struct

WIRE_VARINT = 0
WIRE_64BIT = 1
WIRE_LEN = 2
WIRE_32BIT = 5


def _read_varint(data, i):
    val, shift = 0, 0
    n = len(data)
    while i < n:
        b = data[i]
        i += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            break
        shift += 7
    return val, i


def iter_fields(data):
    """逐个吐出 (字段号, wire_type, 值)；长度型字段的值是 bytes，数字型是 int。"""
    i, n = 0, len(data or b"")
    while i < n:
        key, i = _read_varint(data, i)
        field, wire = key >> 3, key & 0x7
        if wire == WIRE_VARINT:
            value, i = _read_varint(data, i)
            yield field, wire, value
        elif wire == WIRE_LEN:
            length, i = _read_varint(data, i)
            end = min(i + length, n)
            yield field, wire, data[i:end]
            i = end
        elif wire == WIRE_64BIT:
            yield field, wire, data[i:i + 8]
            i += 8
        elif wire == WIRE_32BIT:
            yield field, wire, data[i:i + 4]
            i += 4
        else:                     # 未知 wire type，停止解析
            return


def group_fields(data):
    """{字段号: [值, ...]}"""
    out = {}
    for field, wire, value in iter_fields(data):
        out.setdefault(field, []).append((wire, value))
    return out


def _first_bytes(fields, number):
    for wire, value in fields.get(number) or []:
        if wire == WIRE_LEN:
            return value
    return b""


def _text(raw):
    try:
        return raw.decode("utf-8", "replace").strip()
    except Exception:
        return ""


def _first_text(fields, number):
    return _text(_first_bytes(fields, number))


def _first_int(fields, number, default=0):
    for wire, value in fields.get(number) or []:
        if wire == WIRE_VARINT:
            return value
    return default


def _image_urls(raw):
    """Image { 1 = repeated string url_list, 2 = string uri }"""
    fields = group_fields(raw or b"")
    urls = []
    for wire, value in fields.get(1) or []:
        if wire == WIRE_LEN:
            url = _text(value)
            if url:
                urls.append(url)
    return urls


def _badge_levels(fields):
    """User.badge_image_list(21) → [{name, alt, level}]"""
    badges = []
    for wire, value in fields.get(21) or []:
        if wire != WIRE_LEN:
            continue
        image = group_fields(value)
        content = group_fields(_first_bytes(image, 8))
        badges.append({
            "name": _first_text(content, 1),
            "alt": _first_text(content, 4),
            "level": _first_int(content, 3),
        })
    return badges


def decode_user(raw):
    """User 里我们关心的字段。"""
    fields = group_fields(raw or b"")
    badges = _badge_levels(fields)
    honor = 0
    for badge in badges:
        text = (badge.get("alt") or "") + (badge.get("name") or "")
        if "荣誉" in text:
            honor = max(honor, int(badge.get("level") or 0))
    avatar = ""
    urls = _image_urls(_first_bytes(fields, 9))     # avatar_thumb
    if urls:
        avatar = urls[0]
    return {
        "uid": _first_int(fields, 1),
        "nickname": _first_text(fields, 3),
        "sec_uid": _first_text(fields, 46),
        "webcast_uid": _first_text(fields, 73),
        "id_str": _first_text(fields, 1028),
        "mystery_man": _first_int(fields, 66),
        "is_anonymous": bool(_first_int(fields, 71)),
        "honor_level": honor,
        "avatar": avatar,
    }


def decode_room_rank(payload):
    """WebcastRoomRankMessage 字段 3 → 平台贡献榜。

    返回 [{uid, nickname, sec_uid, webcast_uid, score, rank, fan_club, honor_level, avatar}]
    """
    top = group_fields(payload or b"")
    out = []
    for wire, entry_raw in top.get(3) or []:
        if wire != WIRE_LEN:
            continue
        entry = group_fields(entry_raw)
        user = decode_user(_first_bytes(entry, 1))
        if not (user["uid"] or user["webcast_uid"]):
            continue
        out.append({
            **user,
            "score": _first_int(entry, 2),
            "rank": _first_int(entry, 3),
            "fan_club": _first_int(entry, 5),
        })
    return out


def decode_room_user_seq(payload):
    """WebcastRoomUserSeqMessage → 在线人数 / 累计观看 / 贡献榜（没有分数）。

    实测：字段 3 = 当前在线，7 = 累计观看，2 = repeated {2: User, 3: rank}
    """
    top = group_fields(payload or b"")
    ranks = []
    for wire, entry_raw in top.get(2) or []:
        if wire != WIRE_LEN:
            continue
        entry = group_fields(entry_raw)
        user = decode_user(_first_bytes(entry, 2))
        if not (user["uid"] or user["webcast_uid"]):
            continue
        ranks.append({**user, "rank": _first_int(entry, 3)})
    return {
        "online": _first_int(top, 3),
        "total_viewer": _first_int(top, 7),
        "ranks": ranks,
    }


def decode_gift_value(payload, field_number=12):
    """GiftStruct.diamond_count（字段 12）—— 备用：只有 gift struct 字节时用。"""
    return _first_int(group_fields(payload or b""), field_number)
