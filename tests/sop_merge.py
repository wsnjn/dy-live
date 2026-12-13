# -*- coding: utf-8 -*-
"""把 datas/sop 下所有材料合并成一套可检索知识库。

产出：
    datas/sop/00_全部SOP合集.md     人读版（带目录）
    pulse/kb/sop_index.json         机读版（分节 + 标签，供提词/检索）
"""
import json
import re
from pathlib import Path

SOP = Path(r"D:\DouYin_Spider\datas\sop")
KB = Path(r"D:\DouYin_Spider\pulse\kb")
CLEAN = re.compile(r"[\u200b\u2060-\u206f\ufeff]")
UI_NOISE = {"分享", "编辑", "问问豆包", "云盘", "添加图标", "添加封面", "微神"}

TAGS = {
    "招募": ["招募", "招人", "工会", "公会", "渠道", "人脉", "校园"],
    "转化": ["转化", "私信", "寄拍", "话术", "开场", "跟进"],
    "签约": ["签约", "退会", "合约", "保障"],
    "开播": ["开播", "灯光", "画面", "设备", "调试"],
    "内容": ["小红书", "图文", "笔记", "短视频"],
    "复盘": ["复盘", "总结", "数据", "指标"],
    "直播运营": ["运营", "直播间", "弹幕", "粉丝团", "大哥"],
}


def tag_of(title, body):
    text = title + " " + body[:600]
    out = [k for k, kws in TAGS.items() if any(w in text for w in kws)]
    return out or ["未分类"]


def sections(text):
    """按一级/二级标题切节。"""
    lines = [CLEAN.sub("", l).rstrip() for l in text.split("\n")]
    out, cur = [], {"title": "开头", "body": []}
    for line in lines:
        s = line.strip()
        if not s or s in UI_NOISE:
            continue
        is_head = bool(re.match(r"^(一|二|三|四|五|六|七|八|九|十)[、.]", s)) or \
            bool(re.match(r"^\d+(\.\d+)*\s*[、.]?\s*\S{2,}", s))
        if is_head and len(s) <= 40 and len(cur["body"]) > 2:
            out.append(cur)
            cur = {"title": s, "body": []}
        else:
            cur["body"].append(s)
    if cur["body"]:
        out.append(cur)
    return out


def main():
    files = sorted(p for p in SOP.glob("*.md") if not p.name.startswith("00_"))
    docs, merged = [], ["# 主播运营 SOP 合集", ""]
    total_sec = 0
    for f in files:
        raw = f.read_text(encoding="utf-8")
        name = f.stem
        secs = sections(raw)
        body_all = CLEAN.sub("", raw)
        docs.append({"source": f.name, "title": name, "chars": len(body_all),
                     "tags": tag_of(name, body_all),
                     "sections": [{"title": s["title"], "text": "\n".join(s["body"])[:4000]}
                                  for s in secs]})
        total_sec += len(secs)
        merged.append(f"## {name}")
        merged.append("")
        merged.append(body_all.strip()[:12000])
        merged.append("")

    (SOP / "00_全部SOP合集.md").write_text("\n".join(merged), encoding="utf-8")
    KB.mkdir(parents=True, exist_ok=True)
    index = {"docs": docs,
             "stats": {"files": len(files), "sections": total_sec,
                       "chars": sum(d["chars"] for d in docs)}}
    (KB / "sop_index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1),
                                       encoding="utf-8")
    print(f"  合并 {len(files)} 份 / {total_sec} 节 / {index['stats']['chars']:,} 字")
    print("  产出: datas/sop/00_全部SOP合集.md + pulse/kb/sop_index.json")
    for d in docs:
        print(f"    {d['title'][:34]:36s} {d['chars']:6d} 字  标签={','.join(d['tags'])}")


if __name__ == "__main__":
    main()
