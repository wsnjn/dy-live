# -*- coding: utf-8 -*-
"""生成分画面类画廊（确保相对路径可显示），并更新脑图节点。"""
import json
from pathlib import Path

SOP = Path(r"D:\DouYin_Spider\datas\sop")
ROOT = SOP / "画面参考"
MAN = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))

# 旧图（画面_01..12）也并进「怼脸播」
legacy = sorted([f.name for f in ROOT.iterdir() if f.name.startswith("画面_")])
if legacy:
    MAN.setdefault("怼脸播", [])
    MAN["怼脸播"] = legacy + [x for x in MAN["怼脸播"] if x not in legacy]

DOC = {
    "怼脸播": "镜头贴近脸，人物占屏 65~75%；靠眼神和表情留人，适合五官好的。注意别顶光。",
    "半身播": "桌面 + 上半身，最通用；能放道具，互动感强。",
    "躺播": "仰角/侧躺，靠氛围和声音；注意枕头床品干净，别太暗。",
    "飘窗直播": "自然光为主，背景软；白天播最加分。",
    "宿舍直播": "空间小，靠灯光和背景布补；注意室友隐私。",
    "居家直播": "房间布置做背景，显生活感。",
    "灯光布置": "主光 45° 侧上 + 反侧柔补 + 背后氛围灯，三层光。",
    "背景布置": "背景要干净有层次，别正对门或乱堆物。",
    "补光灯": "环形灯放正前偏上 30cm，别直打脸。",
    "构图": "9:16，人占 60~70%，头顶留白 1/6，别切下巴。",
}

cards, nav = [], []
for cat, files in MAN.items():
    if not files:
        continue
    nav.append(f'<a href="#{cat}">{cat}（{len(files)}）</a>')
    items = "".join(
        f'<figure><img src="画面参考/{f}" loading="lazy" alt="{cat}">'
        f'<figcaption>{f}</figcaption></figure>' for f in files)
    cards.append(f'<section id="{cat}"><h2>{cat} <small>{len(files)} 张</small></h2>'
                 f'<p class="doc">{DOC.get(cat, "")}</p><div class="grid">{items}</div></section>')

html = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>直播画面参考 · 分类图库</title>
<style>
body{{margin:0;background:#0f1115;color:#e5e7eb;font:14px/1.6 "微软雅黑",system-ui}}
header{{position:sticky;top:0;background:#12151b;border-bottom:1px solid #232a35;padding:12px 20px;z-index:9}}
h1{{font-size:16px;margin:0 0 6px}}
nav a{{color:#93c5fd;margin-right:12px;font-size:12.5px;text-decoration:none}}
nav a:hover{{color:#bfdbfe}}
p.tip{{margin:6px 0 0;color:#9ca3af;font-size:12px}}
section{{padding:14px 20px 26px;border-bottom:1px solid #1b2028}}
h2{{font-size:15px;margin:6px 0 2px;color:#c7d2fe}}
h2 small{{color:#6b7280;font-weight:400;font-size:12px}}
.doc{{color:#9ca3af;font-size:12.5px;margin:0 0 10px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:10px}}
figure{{margin:0;background:#161a21;border:1px solid #232a35;border-radius:10px;overflow:hidden}}
figure img{{width:100%;display:block;background:#0b0e12}}
figcaption{{padding:5px 8px;font-size:11.5px;color:#8b96a8}}
</style></head><body>
<header><h1>直播画面参考 · {sum(len(v) for v in MAN.values())} 张 / {len(MAN)} 类</h1>
<nav>{''.join(nav)}</nav>
<p class="tip">来源：小红书直播相关笔记（内部参考，勿外传）。点击分类跳转，图片按文件名排序。</p>
</header>
{''.join(cards)}
</body></html>"""
(SOP / "画面参考.html").write_text(html, encoding="utf-8")
print("画廊已生成:", (SOP / "画面参考.html").stat().st_size // 1024, "KB")

# 脑图节点：画面类型分 10 类
p = Path(r"D:\DouYin_Spider\tests\rebuild_tree2.py")
t = p.read_text(encoding="utf-8")
old_start = t.find('{"t": "画面类型（看 画面参考.html）"')
old_end = t.find('{"t": "灯光"', old_start)
cats = [{"t": f"{c}（{len(f)} 张）", "c": [{"t": DOC.get(c, "")}]} for c, f in MAN.items() if f]
new_block = '{"t": "画面类型（看 画面参考.html）", "c": ' + json.dumps(cats, ensure_ascii=False) + '},\n            '
if old_start > 0 and "怼脸播（" not in t:
    t = t[:old_start] + new_block + t[old_end:]
    p.write_text(t, encoding="utf-8")
    print("脑图节点已换成 10 类")
else:
    print("脑图节点已有分类")
