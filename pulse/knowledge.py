# -*- coding: utf-8 -*-
"""本地知识库 + 主播人格设定（先实现功能，话术后期再精修）。

结构：
    pulse/kb/knowledge.json      所有主播共用的话术知识库（场景 → 话术池）
    pulse/kb/personas/<id>.json  每个主播的性格与聊天方式

调用：
    from pulse.knowledge import load_kb, load_persona, render
    render("returner_big", persona, name="小小", diamond=2000)
"""
import json
from pathlib import Path

BASE = Path(__file__).resolve().parent / "kb"
KB_FILE = BASE / "knowledge.json"
PERSONA_DIR = BASE / "personas"

# 默认知识库：不追求措辞华丽，只保证「每种场景都有话可说」
DEFAULT_KB = {
    "version": 1,
    "styles": {
        "温柔": {"suffix": "～", "soft": True},
        "活泼": {"suffix": "！", "soft": False},
        "御姐": {"suffix": "。", "soft": False},
        "搞笑": {"suffix": "哈哈", "soft": False},
    },
    "scenes": {
        "returner_big": [
            "「{name} 来啦，好久不见，上次你送的礼物我一直记着呢」",
            "「{name} 终于回来了，这段时间老想着你会不会来」",
        ],
        "returner": [
            "「{name} 来啦，好几天没见你了，最近忙什么呢」",
            "「{name} 回来啦，我还以为你把我忘了」",
        ],
        "big": [
            "「欢迎 {name}，又来看我啦，今天想聊点什么」",
            "「{name} 来了，有你在我就踏实」",
        ],
        "chatty": [
            "「{name} 又来陪我聊天啦」",
            "「{name} 你今天话挺多呀，我喜欢」",
        ],
        "club": [
            "「{name} 灯牌都 {club_level} 级了，谢谢你一直陪着我」",
        ],
        "silent": [
            "「{name} 来了呀，别潜水，说句话让我看见你」",
        ],
        "new": [
            "「欢迎 {name}，第一次来吧，随便坐，我唱歌聊天都行」",
            "「{name} 你好呀，新朋友先认识一下」",
        ],
        "same_city": [
            "「{name} 我们好像同城，太有缘了」",
        ],
    },
    "topics": {
        "default": ["今天过得怎么样", "吃饭了没", "最近在追什么剧", "有没有推荐的好歌"],
        "morning": ["今天起得早不早", "早餐吃了什么"],
        "night": ["还不睡吗", "今天累不累", "睡前想听点什么"],
    },
}


def _ensure():
    BASE.mkdir(parents=True, exist_ok=True)
    PERSONA_DIR.mkdir(parents=True, exist_ok=True)
    if not KB_FILE.exists():
        KB_FILE.write_text(json.dumps(DEFAULT_KB, ensure_ascii=False, indent=2),
                           encoding="utf-8")


def load_kb():
    _ensure()
    try:
        return json.loads(KB_FILE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return DEFAULT_KB


def persona_path(anchor_id):
    return PERSONA_DIR / f"{str(anchor_id or 'default')}.json"


def load_persona(anchor_id=None):
    """读主播人格；没有就用默认（温柔 + 通用话题）。"""
    _ensure()
    path = persona_path(anchor_id)
    if not path.exists():
        data = {"anchor": str(anchor_id or "default"), "style": "温柔",
                "call_user": "宝子", "taboo": [], "extra": ""}
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return data
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"anchor": str(anchor_id or "default"), "style": "温柔",
                "call_user": "宝子", "taboo": [], "extra": ""}


def save_persona(anchor_id, data):
    _ensure()
    persona_path(anchor_id).write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


def render(kind, persona=None, kb=None, index=0, **vars_):
    """按场景取一句话术，套上主播风格。

    kind   : 场景键（returner_big / new / club ...）
    persona: load_persona() 的结果；缺省用默认
    index  : 同场景第几句（轮流用，避免每次一样）
    """
    kb = kb or load_kb()
    persona = persona or {}
    pool = (kb.get("scenes") or {}).get(kind) or []
    if not pool:
        return ""
    tpl = pool[int(index) % len(pool)]
    text = tpl.format(**{k: v for k, v in vars_.items()})
    style = (kb.get("styles") or {}).get(persona.get("style") or "", {})
    suffix = style.get("suffix") or ""
    if suffix and not text.rstrip("」").endswith(suffix):
        text = text.replace("」", suffix + "」")
    extra = str(persona.get("extra") or "").strip()
    if extra:
        text += "  " + extra
    return text


def topics(persona=None, kb=None, when="default"):
    kb = kb or load_kb()
    pool = (kb.get("topics") or {}).get(when) or (kb.get("topics") or {}).get("default") or []
    return list(pool)
