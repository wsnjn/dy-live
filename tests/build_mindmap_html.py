# -*- coding: utf-8 -*-
"""把脑图 HTML 升级为「脑图 + 三套完整脚本」双视图。"""
import html
import re
from pathlib import Path

SOP = Path(r"D:\DouYin_Spider\datas\sop")
SRC = SOP / "主播运营脑图.html"
OUT = SOP / "主播运营脑图.html"

md_files = [
    ("A 女大学生", SOP / "36格_女大学生版.md"),
    ("B 护士/前台", SOP / "36格_护士前台版.md"),
    ("C 勇闯互联网", SOP / "36格_勇闯互联网版.md"),
]


def md_to_html(md: str) -> str:
    out = []
    for raw in md.split("\n"):
        line = raw.rstrip()
        if not line.strip():
            out.append("<div class='gap'></div>")
            continue
        esc = html.escape(line)
        esc = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", esc)
        if line.startswith("## "):
            out.append(f"<h3>{html.escape(line[3:])}</h3>")
        elif line.startswith("# "):
            out.append(f"<h2>{html.escape(line[2:])}</h2>")
        elif line.startswith("> "):
            out.append(f"<div class='note'>{html.escape(line[2:])}</div>")
        elif line.startswith("【念】") or line.startswith("【做】") or \
                line.startswith("【备】") or line.startswith("【切】"):
            tag = line[1:3]
            cls = {"念": "say", "做": "act", "备": "bak", "切": "cut"}.get(tag, "say")
            out.append(f"<p class='{cls}'>{esc}</p>")
        elif line.startswith("- ") or line.startswith("|"):
            out.append(f"<p class='bullet'>{esc}</p>")
        else:
            out.append(f"<p>{esc}</p>")
    return "\n".join(out)


base = SRC.read_text(encoding="utf-8")

# 1) 顶部加视图切换
base = base.replace(
    '<input id="q" placeholder="搜索：PK、展馆、大学生…">',
    '''<input id="q" placeholder="搜索：PK、展馆、大学生…">
  <span style="width:10px"></span>
  <button id="vMap" class="on">脑图</button>
  <button id="vA">A 女大学生</button>
  <button id="vB">B 护士/前台</button>
  <button id="vC">C 勇闯互联网</button>''')

# 2) 样式补充
base = base.replace("</style>", '''
  button.on{background:#eef2ff;border-color:#a5b4fc;color:#3730a3;font-weight:600}
  #script{display:none;padding:18px 26px 80px;max-width:900px;margin:0 auto}
  #script h2{font-size:19px;margin:18px 0 10px;color:#1e293b;border-left:4px solid #6366f1;padding-left:10px}
  #script h3{font-size:15.5px;margin:22px 0 8px;color:#4338ca;background:#eef2ff;
    padding:6px 10px;border-radius:6px}
  #script p{margin:5px 0;line-height:1.75;font-size:14px}
  #script .say{background:#f5f3ff;border-left:3px solid #8b5cf6;padding:5px 10px;border-radius:0 6px 6px 0}
  #script .act{color:#0e7490;font-style:italic}
  #script .bak{color:#b45309;background:#fffbeb;padding:4px 10px;border-radius:6px}
  #script .cut{color:#059669}
  #script .note{color:#6b7280;font-size:12.5px;margin:2px 0}
  #script .gap{height:4px}
  #script .bullet{color:#334155}
</style>''')

# 3) 脚本容器
base = base.replace('<div id="wrap"><svg id="svg"></svg></div>',
                    '<div id="wrap"><svg id="svg"></svg></div>\n<div id="script"></div>')

# 4) 脚本数据 + 切换逻辑
data_js = []
for label, path in md_files:
    text = path.read_text(encoding="utf-8") if path.exists() else "(缺失)"
    data_js.append(f"const MD_{label[0]} = {repr(md_to_html(text))};")

switch_js = "\n".join(data_js) + '''
const wrapEl = document.getElementById("wrap"), scriptEl = document.getElementById("script");
function showScript(tag, md){
  wrapEl.style.display = "none";
  scriptEl.style.display = "block";
  scriptEl.innerHTML = md;
  scriptEl.scrollTop = 0;
  ["vMap","vA","vB","vC"].forEach(id=>document.getElementById(id).classList.remove("on"));
  document.getElementById(tag).classList.add("on");
  window.scrollTo(0,0);
}
document.getElementById("vMap").onclick = ()=>{
  scriptEl.style.display="none"; wrapEl.style.display="block";
  ["vA","vB","vC"].forEach(id=>document.getElementById(id).classList.remove("on"));
  document.getElementById("vMap").classList.add("on");
};
document.getElementById("vA").onclick = ()=>showScript("vA", MD_A);
document.getElementById("vB").onclick = ()=>showScript("vB", MD_B);
document.getElementById("vC").onclick = ()=>showScript("vC", MD_C);
'''

base = base.replace("render(\"\");\n</script>", "render(\"\");\n" + switch_js + "\n</script>")

OUT.write_text(base, encoding="utf-8")
print("已更新:", OUT, len(base), "字符")
print("三个脚本已内嵌：", [p.name for _, p in md_files if p.exists()])
