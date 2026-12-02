# -*- coding: utf-8 -*-
"""话术推荐：选中一个人，给 3 条能直接照念的话。

结构：
    场景      welcome 欢迎 / qi Q人 / maintain 维护
    变量      {name} 称呼、{topic} 他最近聊的话题、{gift} 最近礼物、{visits} 近30天来场次数
    选模板    先挑 tag 命中的模板，再补通用模板，去重后取 3 条
    兜底      模板不够 3 条时用内置句式拼（保证永远有 3 条能念）
"""
import re
import time

# 话题提取的停用词（弹幕里高频但没信息量的词）
STOPWORDS = {
    "哈哈", "哈哈哈", "主播", "可以", "什么", "怎么", "这个", "那个", "就是", "不是",
    "我们", "你们", "他们", "真的", "没有", "知道", "一个", "现在", "今天", "明天",
    "谢谢", "感谢", "关注", "直播", "来了", "来了", "好的", "哈哈", "笑死", "666",
}

FALLBACKS = {
    "welcome": [
        "{name} 来啦，欢迎欢迎，今天想看点什么？",
        "{name} 晚上好，刚上线还是蹲了一会儿了？",
        "{name} 欢迎回来，老规矩的位置给你留着呢~",
    ],
    "qi": [
        "{name}，最近怎么样呀？好几天没听你说话了。",
        "{name}，你在{scene}这块最有想法，帮我看看今天这个怎么样？",
        "{name}，冒个泡嘛，看到你在呢~",
    ],
    "maintain": [
        "{name} 谢谢你一直陪着，今天的直播有你才这么热闹。",
        "{name} 辛苦了，早点休息，明天这个点我还在。",
        "{name} 你的心意我记着，别太破费，人来就好。",
    ],
}

_TAG_ORDER = ("big_r", "regular", "talkative", "new", "lurker")


def extract_topics(texts, top=3):
    """从最近发言里抽话题词（中文 2-4 字 + 英文/数字词）。"""
    counts = {}
    for text in texts or []:
        for part in re.split(r"[^\u4e00-\u9fa5a-zA-Z0-9]+", text or ""):
            if not part:
                continue
            if re.match(r"^[\u4e00-\u9fa5]+$", part):
                words = [part] if len(part) <= 4 else [part[i:i + 2] for i in range(len(part) - 1)]
            elif len(part) >= 2:
                words = [part.lower()]
            else:
                continue
            for word in words:
                if word in STOPWORDS or len(word) < 2:
                    continue
                counts[word] = counts.get(word, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], -len(kv[0])))
    return [word for word, _ in ranked[:top]]


def _fill(template, name, topic, gift, visits, scene):
    return (template
            .replace("{name}", name)
            .replace("{topic}", topic)
            .replace("{gift}", gift)
            .replace("{visits}", str(visits or 1))
            .replace("{scene}", scene)
            .strip())


def recommend(detail, templates, room_title="直播", now=None):
    """返回 {"welcome":[...], "qi":[...], "maintain":[...]}，每项 3 条。

    detail 为 store.viewer_detail 的输出；templates 为 store.list_templates 的输出。
    """
    detail = detail or {}
    tag_keys = [t.get("key") for t in detail.get("tags") or []]
    name = (detail.get("real_nickname") or detail.get("nickname") or "这位朋友").strip()
    name = name.replace("***", "").strip() or "这位朋友"
    visits = int(detail.get("visits_30d") or 1)
    chats = [c.get("content") or "" for c in (detail.get("recent_chats") or [])]
    topics = extract_topics(chats)
    topic = topics[0] if topics else (chats[0][:12] if chats else "你上次说的事")
    gifts = detail.get("gift_stats") or []
    gift = gifts[0]["name"] if gifts else "小礼物"
    scene = (room_title or "直播")[:8]

    by_scene = {"welcome": [], "qi": [], "maintain": []}
    for tpl in templates or []:
        scene_key = tpl.get("scene")
        if scene_key not in by_scene:
            continue
        by_scene[scene_key].append(tpl)

    # 标签既可能是英文 key（big_r），也可能是中文 label（大R），两种都认
    from pulse.rules import TAG_META
    matched_names = set(tag_keys)
    matched_names |= {TAG_META[k]["label"] for k in tag_keys if k in TAG_META}

    out = {}
    for scene_key, items in by_scene.items():
        # 命中标签的模板优先（按标签重要度），其次通用；同 tag 内按 id 顺序
        scored = []
        for idx, tpl in enumerate(items):
            tag = (tpl.get("tag") or "").strip()
            if not tag:
                rank = 90
            elif tag in matched_names:
                key = next((k for k in tag_keys if k == tag or TAG_META.get(k, {}).get("label") == tag), None)
                rank = _TAG_ORDER.index(key) + 1 if key in _TAG_ORDER else 11
            else:
                continue
            scored.append((rank, idx, tpl.get("template") or ""))
        scored.sort(key=lambda x: (x[0], x[1]))
        lines, seen = [], set()
        for _rank, _idx, template in scored:
            sentence = _fill(template, name, topic, gift, visits, scene)
            if sentence and sentence not in seen:
                seen.add(sentence)
                lines.append(sentence)
            if len(lines) >= 3:
                break
        for template in FALLBACKS.get(scene_key, []):
            if len(lines) >= 3:
                break
            sentence = _fill(template, name, topic, gift, visits, scene)
            if sentence not in seen:
                seen.add(sentence)
                lines.append(sentence)
        out[scene_key] = lines[:3]
    out["meta"] = {
        "name": name, "topic": topic, "topics": topics, "gift": gift,
        "visits_30d": visits, "tags": tag_keys,
        "generated_at": int(now or time.time()),
    }
    return out


SMART_REPLIES = {
    "welcome": ["欢迎{name}，先坐~", "{name}来了！", "欢迎{name}回家"],
    "qi": ["{name}今天忙啥呢", "{name}在吗，聊聊{topic}"],
    "maintain": ["{name}谢谢支持~", "{name}早点休息"],
}


def quick_lines(scene, name="你"):
    """三条短句，用于弹幕区一键复制（不占模板库）。"""
    name = (name or "你").replace("***", "") or "你"
    return [t.format(name=name, topic="这个") for t in SMART_REPLIES.get(scene, [])][:3]
