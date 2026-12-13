# -*- coding: utf-8 -*-
"""重建脑图：把「直播中 36 格 + 每格具体话术」挂到人设三版下面。"""
import json
import re
from pathlib import Path

SOP = Path(r"D:\DouYin_Spider\datas\sop")
SRC = SOP / "主播运营脑图_分层版.html"
MD = {
    "A 女大学生": SOP / "36格_女大学生版.md",
    "B 护士/前台": SOP / "36格_护士前台版.md",
    "C 勇闯互联网": SOP / "36格_勇闯互联网版.md",
}


def parse_cells(path: Path):
    """按 '## ' 切格，返回 [{time,title,lines:[(tag,text)]}]"""
    text = path.read_text(encoding="utf-8")
    cells, cur = [], None
    for raw in text.split("\n"):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("## "):
            head = line[3:].strip()
            m = re.match(r"(\d+:\d+)\s*[–-]\s*(\d+:\d+)\s*(.*)", head)
            if m:
                cur = {"t": f"{m.group(1)}–{m.group(2)}｜{m.group(3).strip()}", "c": []}
                cells.append(cur)
            elif cur is not None:
                cur = {"t": head, "c": []}
                cells.append(cur)
            continue
        if cur is None:
            continue
        mm = re.match(r"【(念|做|备|切)】\s*(.+)", line)
        if mm:
            tag, body = mm.group(1), mm.group(2).strip()
            body = re.sub(r"\*\*(.+?)\*\*", r"\1", body)
            if len(body) > 46:
                body = body[:46] + "…"
            cur["c"].append({"t": {"念": "念：", "做": "做：", "备": "备：", "切": "切："}[tag] + body})
    return cells


personas = []
for name, path in MD.items():
    cells = parse_cells(path) if path.exists() else []
    personas.append({"t": f"{name}（{len(cells)} 格）", "c": cells})

DATA = {"t": "三小时个播 · 无才艺通用", "c": [
    {"t": "直播前（开播 -30 分钟）", "c": [
        {"t": "形象与画面", "c": [{"t": "妆容：干净不反光"}, {"t": "主光 45° 侧上 + 柔补光"},
                              {"t": "构图 9:16，人占屏 60%"}, {"t": "道具：口红/水杯/镜子/玩偶"}]},
        {"t": "人设定稿", "c": [{"t": "身份：学生 / 护士前台 / 勇闯互联网"}, {"t": "性格：话多·笑点低·会自嘲"},
                            {"t": "三观：不暧昧·不开黄腔·不卖惨"}, {"t": "一句口头禅（重复用）"}]},
        {"t": "标题与封面", "c": [{"t": "悬念：憋了三个月的事"}, {"t": "互动：来个人陪我说说话"},
                              {"t": "封面：脸清晰 + 表情 + ≤6 字"}]},
    ]},
    {"t": "人设三版（点开看每 5 分钟话术）", "c": personas},
    {"t": "直播后（下播 0–30 分钟）", "c": [
        {"t": "10 分钟内", "c": [{"t": "给本场贡献 Top3 发私信"}, {"t": "保存本场数据"}]},
        {"t": "当日复盘", "c": [{"t": "记 5 个数：曝光/进房率/停留/互动率/音浪"}, {"t": "哪句话后弹幕变多"}]},
        {"t": "次日准备", "c": [{"t": "换 3 个新话题"}, {"t": "换封面标题"}, {"t": "选 2 条新惩罚"}]},
    ]},
    {"t": "PK 专题（10 把 · 每 15 分钟）", "c": [
        {"t": "节奏", "c": [{"t": "0:30 第一把（开播满 30 分钟）"},
                          {"t": "0:45 / 1:00 / 1:15 / 1:30 / 1:45"}, {"t": "2:00 / 2:15 / 2:30 / 2:45"},
                          {"t": "2:45 收官场：情绪最高"}]},
        {"t": "每把三段", "c": [
            {"t": "开打前 30 秒", "c": [{"t": "我不求刷多少，就想让对面看看我有人"}]},
            {"t": "PK 中", "c": [{"t": "报分 + 一句话情绪（不卖惨）"}]},
            {"t": "结算后", "c": [{"t": "赢谢人 / 输认罚，惩罚立刻做"}]},
        ]},
        {"t": "惩罚库（抽签·不放回·坐着能做）", "c": [
            {"t": "轻", "c": [{"t": "说 5 句夸自己的话"}, {"t": "一分钟不许说“我”"}]},
            {"t": "中", "c": [{"t": "播音腔念一条弹幕"}, {"t": "念绕口令错了重来"}]},
            {"t": "重", "c": [{"t": "说出最尴尬的一件事 30 秒"}, {"t": "唱一句故意破音"}]},
        ]},
    ]},
    {"t": "话题库（与直播分开）", "c": [
        {"t": "人设类", "c": [{"t": "为什么来做直播"}, {"t": "以前工作的奇葩事"}]},
        {"t": "情感类", "c": [{"t": "谈过几段·怎么分"}, {"t": "现在想要什么关系"}]},
        {"t": "生活类", "c": [{"t": "第一只宠物"}, {"t": "旅游最爱的照片"}]},
        {"t": "观念类", "c": [{"t": "钱 vs 自由"}, {"t": "女生要独立怎么理解"}]},
        {"t": "互动类", "c": [{"t": "三秒二选一"}, {"t": "脑筋急转弯"}, {"t": "猜歌"}]},
    ]},
    {"t": "礼物与展馆（高情商开口）", "c": [
        {"t": "四条原则", "c": [{"t": "不自降身价"}, {"t": "给理由"}, {"t": "给身份"}, {"t": "被拒就转"}]},
        {"t": "展馆话术", "c": [{"t": "差几盏：谁补一盏我记名字"}, {"t": "谁点亮我明天第一个叫他"}]},
        {"t": "致谢", "c": [{"t": "谢谢你，我记住你了"}, {"t": "这我记本子上了"}]},
    ]},
    {"t": "冷场急救（按顺序）", "c": [{"t": t} for t in
        ["自问自答 30 秒", "念最近进房", "抛二选一", "讲今天一件小事", "自造弹幕并回应",
         "拿道具做动作", "我有点紧张陪我聊会儿"]]},
]}

base = SRC.read_text(encoding="utf-8")
start = base.find("const DATA = {")
end = base.find("/* ================= 布局 ================= */")
if start < 0 or end < 0:
    raise SystemExit("找不到 DATA 或布局标记")
new_block = "const DATA = " + json.dumps(DATA, ensure_ascii=False) + ";\n\n"
base = base[:start] + new_block + base[end:]
SRC.write_text(base, encoding="utf-8")

def cnt(n):
    return 1 + sum(cnt(c) for c in n.get("c", []))
print("节点总数:", cnt(DATA), "| 人设格数:",
      [(p["t"], len(p["c"])) for p in personas])
print("文件大小:", len(base), "字符")
