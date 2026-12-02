# -*- coding: utf-8 -*-
"""直播间用户字段的公共处理（dy_live 与 pulse 共用）。

抖音有两套用户标识，实测（docs/live-identity-findings.md）：

    普通房间：uid 真实、sec_uid 真实（MS4wLjABAAAA…）、昵称未脱敏
    神秘人房间：uid=111111（占位）、sec_uid 空、昵称「小***」、只剩 webcast_uid(73) 71 字符 token

所以"能不能认出这个人"取决于房间里这几个字段的实际取值，不能只看 nickname。
"""

ANON_UID = "111111"


def _s(val):
    return (val if isinstance(val, str) else str(val or "")).strip()


def is_masked_user(user):
    """这个 User 是不是被神秘人模式抹掉身份了。"""
    if not user:
        return False
    if user.get("is_anonymous"):
        return True
    if _s(user.get("uid")) == ANON_UID:
        return True
    nick = _s(user.get("nickname"))
    if "***" in nick or "＊＊＊" in nick:
        return True
    return not _s(user.get("sec_uid")) and not _s(user.get("uid"))


def honor_level(user):
    """荣誉等级：badge_image_list 里「荣誉等级 N 级勋章」的 N。"""
    best = 0
    for badge in (user.get("badges") or []):
        text = _s(badge.get("alt")) + _s(badge.get("name"))
        if "荣誉" in text or "honor" in text.lower():
            best = max(best, int(badge.get("level") or 0))
    return best


def fan_club_level(user):
    """粉丝团 / 灯牌等级。"""
    best = 0
    for badge in (user.get("badges") or []):
        text = _s(badge.get("alt")) + _s(badge.get("name"))
        if any(k in text for k in ("粉丝团", "灯牌", "粉丝牌", "fans")):
            best = max(best, int(badge.get("level") or 0))
    return best


def display_name(user):
    """直播间里能显示的称呼：脱敏名优先（脱敏名就是官方给的展示名）。"""
    if not user:
        return "匿名"
    if is_masked_user(user):
        return _s(user.get("desensitized_nickname")) or _s(user.get("nickname")) or "神秘人"
    return _s(user.get("nickname")) or "神秘人"


def viewer_key(user):
    """跨场次稳定主键。

    优先真实 uid；脱敏房间退到 webcast_uid；再退 sec_uid；最后昵称。
    """
    # 优先 webcast_uid：匿名房间和普通房间都会下发同一个 webcast_uid，
    # 用它当主键才不会「同一个人拆成 u:/w: 两行」（2026-12-02 实测踩过）。
    webcast_uid = _s(user.get("webcast_uid"))
    if webcast_uid:
        return "w:" + webcast_uid
    uid = _s(user.get("uid"))
    if uid and uid not in ("0", ANON_UID):
        return "u:" + uid
    sec = _s(user.get("sec_uid"))
    if sec:
        return "s:" + sec
    return "n:" + (_s(user.get("nickname")) or "匿名")


def short_key(key, length=8):
    """给前端显示的短 id（去掉前缀，取尾部 N 位）。

    uid 前缀高度重复（700000000000000001 / 700000000000000002），
    取尾部才能一眼区分。
    """
    key = _s(key)
    if ":" in key:
        key = key.split(":", 1)[1]
    return key[-length:] if len(key) > length else key
