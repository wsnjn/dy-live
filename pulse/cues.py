# -*- coding: utf-8 -*-
"""事件驱动提词（规则版，P2）。

只根据真实到达的直播事件给一条可以直接复制去念的话 + 「为什么现在说这句」：
    进场(member) / 送礼(gift) / 关注(follow) / 弹幕(chat → intent 分类) / PK(start/finish)

说明：
    * 这里只产出「建议」，不会自动发送，也不改任何直播间状态。
    * 连麦 / 展馆 / 首车还没有可靠的 WS 数据来源，不乱推（宁可空着）。
    * 所有文案第一人称、一段话、可直接复制。
"""
from pulse import intent

KIND_LABEL = {"member": "进场", "gift": "送礼", "follow": "关注",
              "chat": "弹幕", "pk": "PK"}

# 每条提词的最小间隔（秒）：直播间进场/点赞类事件量很大，节流后再推给前端
THROTTLE = {"member": 8.0, "gift": 1.5, "follow": 2.0, "chat": 1.0, "pk": 1.0}


def _name(viewer):
    v = viewer or {}
    raw = (v.get("real_nickname") or v.get("nickname") or "").strip()
    raw = raw.replace("*", "").strip()
    return (raw or "这位朋友")[:16]


def _short(text, n=26):
    text = (text or "").strip().replace("\n", " ")
    return text if len(text) <= n else text[:n] + "…"


def _cue(kind, text, why, viewer=None, **extra):
    out = {"kind": kind, "label": KIND_LABEL.get(kind, kind), "text": text.strip(),
           "why": why, "name": _name(viewer),
           "viewer_key": (viewer or {}).get("viewer_key") or "",
           "throttle": THROTTLE.get(kind, 1.0)}
    out.update(extra)
    return out


def from_event(ev, viewer=None):
    """直播事件 → 一条提词 dict；没有合适的话就返回 None（不硬凑）。"""
    ev = ev or {}
    etype = ev.get("type") or ""
    name = _name(viewer)

    if etype == "gift":
        gift = (ev.get("gift_name") or "礼物").strip()[:20]
        cnt = int(ev.get("gift_count") or 1)
        diamond = int(ev.get("diamond_count") or 0) * max(1, cnt)
        if diamond >= 1000:
            text = (f"{name}，谢谢你的{gift}！这也太破费了，你的心意我收下啦，"
                    f"今天想听什么、想聊什么，我优先安排。")
        elif cnt > 1:
            text = f"谢谢 {name} 的{gift} ×{cnt}！我看到了，你的心意我记下啦，今天想聊点什么尽管说。"
        else:
            text = f"谢谢 {name} 的{gift}！我看到了，你的心意我收下啦，今天想听什么尽管说。"
        why = f"送礼事件：{gift} × {cnt}" + (f" · {diamond} 钻" if diamond else "")
        return _cue("gift", text, why, viewer, gift=gift,
                    diamond=diamond, count=cnt)

    if etype == "follow":
        return _cue("follow",
                    f"谢谢 {name} 点关注！下次开播你就能收到提醒，记得常来坐坐。",
                    "关注事件：有人点了关注", viewer)

    if etype == "member":
        return _cue("member",
                    f"欢迎 {name} 进直播间！刚来先随便坐，想听我聊什么打在公屏上。",
                    "进场事件：有人进入直播间", viewer)

    if etype == "chat":
        content = (ev.get("content") or "").strip()
        if not content:
            return None
        cls = intent.classify(content)
        primary = cls.get("primary")
        if not primary:
            return None
        quote = _short(content)
        if primary == "问价":
            text = (f"{name} 问到价格了。喜欢再支持，别冲动消费；小礼物我就很开心，"
                    f"陪我聊会儿更重要。")
        elif primary == "求关注":
            text = (f"{name} 说关注的事，我看到啦！没点关注的朋友顺手点一下，"
                    f"下次开播你就能收到提醒。")
        elif primary == "夸赞":
            text = f"谢谢 {name} 夸我，被你这么一说我今天状态更好啦。"
        elif primary == "调侃":
            text = f"{name} 又来逗我了，行，我接住啦，你还想看什么尽管说。"
        elif primary == "接梗":
            text = f"{name} 这个梗我接住了，弹幕跟上，今天我们接着乐。"
        else:  # 提问
            text = (f"看到 {name} 问「{quote}」，我先认真回你一句；"
                    f"还有想问的一起打在公屏上。")
        why = f"弹幕意图：{primary} · 「{quote}」"
        return _cue("chat", text, why, viewer, intent=primary,
                    intents=cls.get("intents") or [], source=content[:120])

    return None


def from_pk(ev):
    """PK 事件 → 提词；只处理开始/结束，中间比分快照不刷屏。"""
    ev = ev or {}
    etype = ev.get("type") or ""
    if etype == "start":
        duration = int(ev.get("duration") or 0)
        tail = f"{duration // 60} 分钟" if duration >= 60 else (f"{duration} 秒" if duration else "")
        text = ("PK 开始啦！现在每一票都算数，愿意帮我的家人点一下助力，"
                "我们稳稳打，谢谢大家。")
        return _cue("pk", text, "PK 开始" + (f" · 时长 {tail}" if tail else ""), None,
                    pk_type="start")
    if etype == "finish":
        return _cue("pk",
                    "PK 结束了，不管输赢都谢谢大家陪我打完这一场，辛苦啦，先歇一会儿。",
                    "PK 结束", None, pk_type="finish")
    return None
