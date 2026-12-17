# -*- coding: utf-8 -*-
"""弹幕意图分类（规则版，P2）。

给「事件驱动提词」用：把一条真实弹幕归到
    问价 / 求关注 / 夸赞 / 调侃 / 接梗 / 提问
命不中返回空（不硬凑）。纯本地正则，不调模型、不依赖网络，可单测。

用法：
    from pulse import intent
    intent.classify("主播这个多少钱？")
    -> {"primary": "问价", "intents": ["问价", "提问"], "scores": {...}}
"""
import re

INTENTS = ("问价", "求关注", "夸赞", "调侃", "接梗", "提问")

_RULES = {
    "问价": (r"多少钱", r"价格", r"价钱", r"怎么卖", r"多少米", r"几米", r"怎么送",
             r"怎么买", r"充值", r"什么价", r"贵不贵", r"收费", r"贵吗", r"多少钻",
             r"多少币", r"刷什么"),
    "求关注": (r"点个?关注", r"求关注", r"互关", r"回关", r"关注我", r"关注一下",
               r"加个?关注", r"已关注", r"点关注", r"给个关注", r"求你关注"),
    "夸赞": (r"好看", r"好美", r"真美", r"太美", r"漂亮", r"可爱", r"好听", r"好甜",
             r"声音.{0,3}好听", r"唱歌.{0,3}好听", r"绝了", r"爱了", r"女神", r"仙女",
             r"好厉害", r"太厉害", r"牛啊", r"真棒", r"好棒", r"好有气质", r"真好看"),
    "调侃": (r"就这", r"你行不行", r"你敢", r"来呀", r"斗图", r"斗舞", r"菜就多练",
             r"别怂", r"又来了", r"你怎么这么", r"自恋", r"臭美", r"戏精", r"好家伙",
             r"嘴硬", r"杠精", r"小样", r"不服"),
    "接梗": (r"哈哈哈", r"哈哈哈哈", r"笑死", r"绷不住", r"666", r"牛批", r"绝活",
             r"逆天", r"抽象", r"离谱", r"啊这", r"我不理解", r"乐了", r"绷",
             r"上头", r"太上头", r"有被笑到", r"偷了", r"借走了"),
    "提问": (r"[?？]", r"吗$", r"呢$", r"什么", r"怎么", r"为什么", r"为啥", r"哪",
             r"几点", r"是不是", r"能不能", r"有没有", r"咋", r"多少", r"何时", r"干嘛"),
}

_COMPILED = {name: [re.compile(p) for p in pats] for name, pats in _RULES.items()}


def classify(text):
    """返回 {"primary": str|None, "intents": [...], "scores": {...}}。

    问价 / 求关注 是强意图：只要命中，就优先于泛「提问」。
    其余按命中最多的那一类；同分按 INTENTS 顺序（问价 > 求关注 > 夸赞 >
    调侃 > 接梗 > 提问）。全部没命中 → primary=None，intents=[]。
    """
    text = (text or "").strip()
    if not text:
        return {"primary": None, "intents": [], "scores": {}}
    scores = {}
    for name in INTENTS:
        # 命中的不同句式数量（同一句式重复出现不重复计分）
        hits = sum(1 for rx in _COMPILED[name] if rx.search(text))
        if hits:
            scores[name] = hits
    if not scores:
        return {"primary": None, "intents": [], "scores": {}}
    ordered = sorted(scores, key=lambda n: (-scores[n], INTENTS.index(n)))
    if "问价" in scores:
        primary = "问价"
    elif "求关注" in scores:
        primary = "求关注"
    else:
        primary = ordered[0]
    return {"primary": primary, "intents": ordered, "scores": scores}


if __name__ == "__main__":
    import sys
    for line in (sys.argv[1:] or ["主播这个多少钱？", "哈哈哈笑死我了", "今天天气不错"]):
        print(line, "→", classify(line))
