# -*- coding: utf-8 -*-
"""把 SOP / 脑图 / 画面参考 收进 docs/sop，并更新接手文档。"""
import json
import shutil
from pathlib import Path

ROOT = Path(r"D:\DouYin_Spider")
SRC = ROOT / "datas" / "sop"
DST = ROOT / "docs" / "sop"
DST.mkdir(parents=True, exist_ok=True)
(DST / "画面参考").mkdir(exist_ok=True)

# 1) markdown 文档
md_keep = [p for p in SRC.glob("*.md")]
for p in md_keep:
    name = p.name
    if len(name) > 60:  # 乱码文件名的跳过
        continue
    shutil.copy2(p, DST / name)
print("md:", len(list(DST.glob('*.md'))))

# 2) 脑图 html（大纲模式）
if (SRC / "主播运营脑图_分层版.html").exists():
    shutil.copy2(SRC / "主播运营脑图_分层版.html", DST / "主播运营脑图_分层版.html")
    print("脑图 html ok")

# 3) 画廊 + 精选图片
if (SRC / "画面参考.html").exists():
    shutil.copy2(SRC / "画面参考.html", DST / "画面参考.html")
man = json.loads((SRC / "画面参考" / "manifest.json").read_text(encoding="utf-8"))
n = 0
for cat, files in man.items():
    for f in files:
        src = SRC / "画面参考" / f
        if src.exists():
            shutil.copy2(src, DST / "画面参考" / f)
            n += 1
print("图片:", n)

# 4) 接手文档加一节
doc = ROOT / "docs" / "接手文档.md"
t = doc.read_text(encoding="utf-8")
marker = "## 运营 SOP / 脑图 / 画面参考"
if marker not in t:
    t += f"""

---

{marker}（新增，换机必看）

- `docs/sop/主播运营脑图_分层版.html`：**主播运营脑图**（大纲模式，约 2000 节点）
  - 结构：直播前 / 人设三版（A 女大学生 · B 护士前台 · C 勇闯互联网，各 36 格逐 5 分钟话术）/ PK 节奏（含输赢分支、diss 与反 diss、惩罚库）/ 礼物·灯牌钩子（亿资产、一分甜、8/12/15 级）/ 直播后 / 话题库 / 冷场急救
  - 顶部按钮可切到三套完整台词，图片节点内嵌在「直播前 → 形象与画面 → 画面类型」
  - 打开方式：双击 html（file:// 直接打开，无需服务）
- `docs/sop/36格_女大学生版.md` / `36格_护士前台版.md` / `36格_勇闯互联网版.md`：逐 5 分钟完整台词
- `docs/sop/三小时逐5分钟自导自演直播脚本.md`（有才艺版）、`三小时逐5分钟_无才艺坐着聊天版.md`（花瓶版）
- `docs/sop/画面参考.html` + `docs/sop/画面参考/`：直播画面实拍参考（怼脸/半身/躺播/飘窗/宿舍/居家/灯光/背景/补光/构图，共 {sum(len(v) for v in man.values())} 张，已按用户挑选收敛）
- `docs/sop/*.md` 其它：苏江/沉心 SOP 原文、寄拍话术库、招募话术库等（来自飞书 + 微信 docx）

**注意**：`datas/sop/` 是原始工作目录（不进 git）；进入仓库的是 `docs/sop/`。
"""
    doc.write_text(t, encoding="utf-8")
    print("接手文档已补充")

# 5) 接手提示词加一句
prompt = ROOT / "docs" / "接手提示词.md"
pt = prompt.read_text(encoding="utf-8")
if "docs/sop/" not in pt:
    pt += """

> 补充（换机后）：运营 SOP / 脑图 / 画面参考 都在 `docs/sop/`。
> 先打开 `docs/sop/主播运营脑图_分层版.html`（大纲模式）看我们整理的直播运营体系；
> 三套逐 5 分钟台词在 `docs/sop/36格_*.md`；画面实拍参考在 `docs/sop/画面参考.html`。
"""
    prompt.write_text(pt, encoding="utf-8")
    print("接手提示词已补充")
