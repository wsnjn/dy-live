# -*- coding: utf-8 -*-
"""观众分层标签。

六类标签按"运营上要区分的人"来定，阈值可配（datas/rules.json）：

    大R   消费等级 / 荣誉等级 / 近30天送礼钻石 任一越线
    常客   近 30 天来过 >= 3 场
    新客   近 30 天只来过 1 场（含第一次）
    话痨   本场弹幕 >= 10 条
    潜水   有进场/点赞但没有弹幕
    黑粉   弹幕命中负向词（人工复核用，不自动处理）
"""
import json
import os

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(_ROOT, "datas", "rules.json")

DEFAULTS = {
    "big_r": {"pay_grade_level": 20, "honor_level": 20, "diamond_30d": 5000},
    "regular": {"visits_30d": 3},
    "new": {"visits_30d": 1},
    "talkative": {"chat_count": 10},
    "hater_keywords": ["取关", "退钱", "骗子", "垃圾", "举报", "恶心", "下头", "封杀", "滚"],
}

TAG_META = {
    "big_r": {"label": "大R", "cls": "tag-bigr", "weight": 100},
    "regular": {"label": "常客", "cls": "tag-regular", "weight": 60},
    "new": {"label": "新客", "cls": "tag-new", "weight": 30},
    "talkative": {"label": "话痨", "cls": "tag-talkative", "weight": 40},
    "lurker": {"label": "潜水", "cls": "tag-lurker", "weight": 10},
    "hater": {"label": "黑粉", "cls": "tag-hater", "weight": 90},
    "masked": {"label": "匿名", "cls": "tag-masked", "weight": 5},
    "identified": {"label": "已识别", "cls": "tag-identified", "weight": 50},
}


def load_config(path=None):
    path = path or CONFIG_PATH
    cfg = json.loads(json.dumps(DEFAULTS))       # 深拷贝
    try:
        with open(path, "r", encoding="utf-8") as fh:
            user = json.load(fh) or {}
        for key, val in user.items():
            if isinstance(val, dict) and isinstance(cfg.get(key), dict):
                cfg[key].update(val)
            else:
                cfg[key] = val
    except FileNotFoundError:
        pass
    except Exception as exc:  # noqa: BLE001
        print(f"[rules] 读取 {path} 失败，用默认阈值: {exc}")
    return cfg


def save_config(cfg, path=None):
    path = path or CONFIG_PATH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, ensure_ascii=False, indent=2)


def is_hater(text, cfg):
    lowered = (text or "")
    return any(word and word in lowered for word in cfg.get("hater_keywords") or [])


def tag_row(row, cfg=None, hater=False):
    """给一行观众数据打标签，返回 [{key,label,cls}]。"""
    cfg = cfg or DEFAULTS
    tags = []
    bigr = cfg.get("big_r") or {}
    if (int(row.get("pay_grade_level") or 0) >= int(bigr.get("pay_grade_level") or 0)
            or int(row.get("honor_level") or 0) >= int(bigr.get("honor_level") or 0)
            or int(row.get("diamond_30d") or 0) >= int(bigr.get("diamond_30d") or 0)):
        tags.append("big_r")
    visits = int(row.get("visits_30d") or 0)
    if visits >= int((cfg.get("regular") or {}).get("visits_30d") or 3):
        tags.append("regular")
    elif visits <= int((cfg.get("new") or {}).get("visits_30d") or 1):
        tags.append("new")
    if int(row.get("chat_count") or 0) >= int((cfg.get("talkative") or {}).get("chat_count") or 10):
        tags.append("talkative")
    elif int(row.get("chat_count") or 0) == 0 and int(row.get("event_count") or 0) > 0:
        tags.append("lurker")
    if hater:
        tags.append("hater")
    if row.get("identity_source") and row.get("real_nickname"):
        tags.append("identified")
    elif row.get("masked"):
        tags.append("masked")
    return [{"key": key, **TAG_META[key]} for key in tags if key in TAG_META]


def main_tag(tags):
    """最重要的一枚标签（用于排序/话术匹配）。"""
    if not tags:
        return None
    return max(tags, key=lambda t: t["weight"])


def decorate(rows, cfg=None):
    """给 room_viewers 的每一行补 tags / main_tag / 身份状态。"""
    cfg = cfg or load_config()
    out = []
    for row in rows:
        hater = is_hater(row.get("last_text"), cfg)
        tags = tag_row(row, cfg, hater)
        item = dict(row)
        item["tags"] = tags
        item["main_tag"] = main_tag(tags)
        if row.get("identity_source") and row.get("real_nickname"):
            item["identity_status"] = "known"
        elif row.get("masked"):
            item["identity_status"] = "masked"
        elif row.get("sec_uid"):
            item["identity_status"] = "pending"
        else:
            item["identity_status"] = "unknown"
        out.append(item)
    return out
