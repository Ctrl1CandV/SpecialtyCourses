"""讲义源 Markdown → 16:9 讲解 PDF（试卷讲解视频的画面素材）。

用法: python build_exam_pdf.py <讲义.md> [输出.pdf]
页面 960×540pt，与 PPT 同尺寸，export_pdf.py 再按页导出画面并定位批注。
格式见《课程/AI录课/给Gemini的试卷讲解说明.md》第 4 节：
  # 文档标题                      （第一行）
  ## P{n} 页标题                  每页一节，页号连续，与讲稿 P 号一一对应
  @题号: 一.1   @分值: 4分   @知识点: 图的DFS   @类型: 封面   @字号: 0.9
  ::: 原题 / ::: 答案 / ::: 要点 / ::: 提示 / ::: 左 [55%] / ::: 右   … 以单独一行 ::: 结束
  要点里的“- 思路：…”会把“思路”渲染成标签（知识点/思路/步骤/技巧/保分/易错/规范/结论）
  ```cpp 代码```   ```tree 宽=300 / ```heap / ```graph   ![说明](路径){宽=40%}
  行内：`代码` **加粗** ==高亮==
"""
import html, json, math, os, re, shutil, subprocess, sys, tempfile
from pathlib import Path
from pygments import highlight
from pygments.lexers import CppLexer
from pygments.formatters import HtmlFormatter

ROOT = Path(__file__).resolve().parents[2]
BG = ROOT / "课程" / "素材" / "底图.jpg"
PAGE_W, PAGE_H = 1280, 720            # CSS px；打印为 960×540pt
FOOT_PT = 507                          # 底图页脚条上沿（pt），正文不能越过
LABELS = ["知识点", "思路", "步骤", "技巧", "保分", "易错", "规范", "结论", "模板"]

# ------------------------------------------------------------------ 行内
def inline(s):
    # 行内代码先换成占位符，加粗/高亮可以跨过它（**`code`** 也能加粗）
    codes = []
    def keep(m):
        codes.append(m.group(1)); return f"\x00{len(codes) - 1}\x00"
    s = html.escape(re.sub(r"`([^`]+)`", keep, s))
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"==(.+?)==", r"<mark>\1</mark>", s)
    return re.sub(r"\x00(\d+)\x00", lambda m: f"<code>{html.escape(codes[int(m.group(1))])}</code>", s)

# ------------------------------------------------------------------ 代码
_fmt_code = HtmlFormatter(nowrap=True, style="default")
BLANK = re.compile(r"(_{2,}\s*[（(]?\s*(?:\d{1,2}|[①-⑩])\s*[)）]?\s*_{2,}|[①-⑩])")

def code_block(src):
    # 填空位置（_____(1)_____、①）会被 Pygments 拆成几段，先换成占位标识符，高亮后再换回带样式的原文
    hits = []
    def keep(m):
        hits.append(m.group(0)); return f"QZBLANK{len(hits) - 1}QZ"
    h = highlight(BLANK.sub(keep, src.rstrip("\n")), CppLexer(), _fmt_code)
    h = re.sub(r'(?:<span class="[^"]*">)?QZBLANK(\d+)QZ(?:</span>)?',
               lambda m: f'<span class="blank">{html.escape(hits[int(m.group(1))])}</span>', h)
    return f'<pre class="code">{h}</pre>'

# ------------------------------------------------------------------ 图
INK = "#263544"

def parse_opts(info):
    opts = {}
    for kv in info.split()[1:]:
        if "=" in kv:
            k, v = kv.split("=", 1); opts[k] = v
        else:
            opts[kv] = True
    return opts

def parse_tree_str(s):
    """A(B(D,E),C(,F))；*X 高亮，!X 红框。返回 (root, children, flags)。"""
    s = re.sub(r"\s+", "", s); i = 0; children = {}; flags = {}; seen = {}
    def label():
        nonlocal i
        j = i
        while i < len(s) and s[i] not in "(),": i += 1
        return s[j:i]
    def node():
        nonlocal i
        lab = label()
        if not lab: return None
        flag = ""
        while lab and lab[0] in "*!": flag += lab[0]; lab = lab[1:]
        seen[lab] = seen.get(lab, 0) + 1
        key = lab if seen[lab] == 1 else f"{lab}#{seen[lab]}"     # 同名结点（如 Huffman 权值）各自独立
        flags[key] = flag
        if i < len(s) and s[i] == "(":
            i += 1; kids = [node()]
            while s[i] == ",": i += 1; kids.append(node())
            assert s[i] == ")", f"树结构括号不匹配：{s}"; i += 1
            children[key] = kids
        return key
    root = node()
    return root, children, flags

def tree_layout(root, children, dx, dy):
    pos = {}
    binary = all(len(v) <= 2 for v in children.values())
    def depth(v):
        kids = [c for c in children.get(v, []) if c is not None]
        return 1 + max((depth(c) for c in kids), default=0)
    D = depth(root)
    if binary and 2 ** (D - 1) * dx <= 760:     # 课本画法：每层把区间对半分
        def half(v, lo, hi, d):
            if v is None: return
            pos[v] = ((lo + hi) / 2, d * dy)
            kids = (children.get(v, []) + [None, None])[:2]
            half(kids[0], lo, (lo + hi) / 2, d + 1); half(kids[1], (lo + hi) / 2, hi, d + 1)
        half(root, 0, 2 ** (D - 1) * dx, 0)
    elif binary:                       # 太深时改用中序序号作横坐标：紧凑，左右孩子不会混
        order = []
        def ino(v, d):
            if v is None: return
            kids = (children.get(v, []) + [None, None])[:2]
            ino(kids[0], d + 1); order.append((v, d)); ino(kids[1], d + 1)
        ino(root, 0)
        for k, (v, d) in enumerate(order): pos[v] = (k * dx, d * dy)
    else:                              # 一般树：叶子依次排开，父结点居中
        nxt = [0]
        def walk(v, d):
            kids = [c for c in children.get(v, []) if c is not None]
            if not kids:
                pos[v] = (nxt[0] * dx, d * dy); nxt[0] += 1; return
            for c in kids: walk(c, d + 1)
            pos[v] = ((pos[kids[0]][0] + pos[kids[-1]][0]) / 2, d * dy)
        walk(root, 0)
    return pos

def svg_figure(kind, body, opts):
    r = float(opts.get("半径", 17)); fs = float(opts.get("字号", 17))
    flags, edges, directed, sub = {}, [], False, {}
    if kind in ("tree", "heap"):
        body = body.strip()
        if kind == "heap":
            vals = body.replace("，", " ").replace(",", " ").split()
            keys = [f"{v}#{i}" for i, v in enumerate(vals)]
            children = {keys[i]: [keys[c] if c < len(vals) else None for c in (2 * i + 1, 2 * i + 2)]
                        for i in range(len(vals)) if 2 * i + 1 < len(vals)}
            root = keys[0]
            if "下标" in opts:
                base = int(opts.get("起始", 1))
                sub = {k: str(i + base) for i, k in enumerate(keys)}
        elif body.startswith("{"):
            spec = json.loads(body); root = spec["root"]
            children = {k: list(v) for k, v in spec["children"].items()}
        else:
            root, children, flags = parse_tree_str(body)
        dx = float(opts.get("横距", 46)); dy = float(opts.get("层距", 62))
        pos = tree_layout(root, children, dx, dy)
        for v, kids in children.items():
            for idx, c in enumerate(kids):
                if c is not None:
                    lab = ""
                    if "边01" in opts: lab = "0" if idx == 0 else "1"
                    edges.append((v, c, lab))
        names = {v: v.split("#")[0] for v in pos}
    else:   # graph
        lines = [l.strip() for l in body.strip().splitlines() if l.strip()]
        pos, names = {}, {}
        unit = float(opts.get("格", 70))
        for l in lines:
            if l in ("directed", "有向"): directed = True; continue
            m = re.match(r"^(\S+)\s+(-?[\d.]+)\s*[, ]\s*(-?[\d.]+)$", l)
            if m and not re.search(r"->|--|-", m.group(1)):
                pos[m.group(1)] = (float(m.group(2)) * unit, float(m.group(3)) * unit); continue
            m = re.match(r"^(\S+?)\s*(->|--|—|-|\s)\s*(\S+?)(?:\s+(\S+))?$", l)
            if not m: raise ValueError(f"看不懂的图描述：{l}")
            a, arrow, b, w = m.groups()
            if arrow == "->": directed = True
            edges.append((a, b, w or ""))
            for v in (a, b): pos.setdefault(v, None)
        missing = [v for v, p in pos.items() if p is None]
        if missing:
            n = len(pos); R = unit * max(1.4, n / 3.2)
            for i, v in enumerate(pos):
                if pos[v] is None:
                    ang = -math.pi / 2 + 2 * math.pi * i / n
                    pos[v] = (R + R * math.cos(ang), R + R * math.sin(ang))
        names = {v: v for v in pos}
    # 画布
    xs = [p[0] for p in pos.values()]; ys = [p[1] for p in pos.values()]
    pad = r + 14
    x0, y0 = min(xs) - pad, min(ys) - pad
    W, H = max(xs) - min(xs) + 2 * pad, max(ys) - min(ys) + 2 * pad + (16 if sub else 0)
    out = [f'<svg class="fig" xmlns="http://www.w3.org/2000/svg" viewBox="{x0:.1f} {y0:.1f} {W:.1f} {H:.1f}" '
           f'width="{opts.get("宽", f"{W:.0f}")}" style="max-width:100%">',
           f'<defs><marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
           f'<path d="M0,0 L10,5 L0,10 z" fill="{INK}"/></marker></defs>']
    pairs = {(a, b) for a, b, _ in edges}
    for a, b, w in edges:
        (xa, ya), (xb, yb) = pos[a], pos[b]
        L = math.hypot(xb - xa, yb - ya) or 1; ux, uy = (xb - xa) / L, (yb - ya) / L
        off = 6 if (directed and (b, a) in pairs) else 0       # 双向弧错开
        nx, ny = -uy * off, ux * off
        sx, sy = xa + ux * r + nx, ya + uy * r + ny
        ex, ey = xb - ux * (r + (1.5 if directed else 0)) + nx, yb - uy * (r + (1.5 if directed else 0)) + ny
        mk = ' marker-end="url(#ah)"' if directed else ""
        out.append(f'<line x1="{sx:.1f}" y1="{sy:.1f}" x2="{ex:.1f}" y2="{ey:.1f}" stroke="{INK}" stroke-width="1.6"{mk}/>')
        if w:
            mx, my = (sx + ex) / 2 - uy * 11 + nx * 0.5, (sy + ey) / 2 + ux * 11 + ny * 0.5
            out.append(f'<rect x="{mx - len(w) * 5 - 3:.1f}" y="{my - 10:.1f}" width="{len(w) * 10 + 6:.1f}" height="19" fill="#fff" opacity="0.92"/>'
                       f'<text x="{mx:.1f}" y="{my + 5:.1f}" font-size="{fs - 2}" text-anchor="middle" fill="#B03A2E">{html.escape(w)}</text>')
    for v, (x, y) in pos.items():
        f = flags.get(v, "")
        fill = "#FFE7A0" if "*" in f else "#fff"
        stroke = "#C62828" if "!" in f else INK
        lab = names[v]
        out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="{fill}" stroke="{stroke}" stroke-width="{2.4 if "!" in f else 1.6}"/>'
                   f'<text x="{x:.1f}" y="{y + fs * 0.36:.1f}" font-size="{fs if len(lab) < 3 else fs - 3}" text-anchor="middle" fill="{INK}">{html.escape(lab)}</text>')
        if v in sub:
            out.append(f'<text x="{x:.1f}" y="{y + r + 15:.1f}" font-size="12" text-anchor="middle" fill="#7A8794">{sub[v]}</text>')
    out.append("</svg>")
    return "".join(out)

# ------------------------------------------------------------------ 块
def render_blocks(lines, base):
    out, i = [], 0
    def para(buf):
        if buf: out.append("<p>" + "<br>".join(inline(x) for x in buf) + "</p>")
    buf = []
    while i < len(lines):
        l = lines[i]; s = l.strip()
        if s.startswith(":::") and s != ":::":
            para(buf); buf = []
            name_opts = s[3:].strip().split()
            name, opt = name_opts[0], (name_opts[1] if len(name_opts) > 1 else "")
            depth, j = 1, i + 1
            while j < len(lines):
                t = lines[j].strip()
                if t.startswith(":::") and t != ":::": depth += 1
                elif t == ":::":
                    depth -= 1
                    if depth == 0: break
                j += 1
            inner = render_blocks(lines[i + 1:j], base)
            out.append(container(name, opt, inner)); i = j + 1; continue
        if s.startswith("```"):
            para(buf); buf = []
            info = s[3:].strip(); kind = (info.split() or [""])[0]
            j = i + 1
            while j < len(lines) and not lines[j].strip().startswith("```"): j += 1
            body = "\n".join(lines[i + 1:j])
            if kind in ("tree", "heap", "graph"):
                out.append(f'<div class="figwrap">{svg_figure(kind, body, parse_opts(info))}</div>')
            else:
                out.append(code_block(body))
            i = j + 1; continue
        if s.startswith("|"):
            para(buf); buf = []
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")]); i += 1
            rows = [r for r in rows if not all(re.fullmatch(r":?-{2,}:?", c) for c in r)]
            h = "".join(f"<th>{inline(c)}</th>" for c in rows[0])
            b = "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>" for r in rows[1:])
            out.append(f'<table><thead><tr>{h}</tr></thead><tbody>{b}</tbody></table>'); continue
        m = re.match(r"^\s*([-*]|\d+[.)、])\s+(.*)", l)
        if m:
            para(buf); buf = []
            ordered = m.group(1)[0].isdigit(); items = []
            while i < len(lines):
                mm = re.match(r"^\s*([-*]|\d+[.)、])\s+(.*)", lines[i])
                if mm: items.append(mm.group(2)); i += 1
                elif lines[i].startswith("  ") and lines[i].strip() and items:
                    items[-1] += " " + lines[i].strip(); i += 1
                else: break
            lis = []
            for it in items:
                lm = re.match(r"^(" + "|".join(LABELS) + r")[：:]\s*(.*)", it)
                if lm:
                    lis.append(f'<li class="lab"><span class="tag t-{LABELS.index(lm.group(1))}">{lm.group(1)}</span>'
                               f'<span class="lt">{inline(lm.group(2))}</span></li>')
                else:
                    lis.append(f"<li>{inline(it)}</li>")
            tag = "ol" if ordered else "ul"
            out.append(f"<{tag}>{''.join(lis)}</{tag}>"); continue
        m = re.match(r"^!\[([^\]]*)\]\(([^)]+)\)(?:\{宽=([\d.]+%?)\})?\s*$", s)
        if m:
            para(buf); buf = []
            p = Path(m.group(2))
            for cand in (ROOT / p, base / p, p):
                if cand.exists(): p = cand; break
            else:
                raise FileNotFoundError(f"找不到图片：{m.group(2)}")
            w = m.group(3) or "100%"
            if not w.endswith("%"): w += "px"
            cap = f'<div class="cap">{inline(m.group(1))}</div>' if m.group(1) else ""
            out.append(f'<div class="img"><img src="{p.resolve().as_uri()}" style="width:{w}">{cap}</div>')
            i += 1; continue
        m = re.match(r"^(#{3,4})\s+(.*)", s)
        if m:
            para(buf); buf = []
            out.append(f'<h3>{inline(m.group(2))}</h3>'); i += 1; continue
        if not s:
            para(buf); buf = []
        else:
            buf.append(s)
        i += 1
    para(buf)
    return "".join(out)

def container(name, opt, inner):
    if name in ("左", "右"):
        w = f' style="flex:0 0 {opt}"' if opt else ""
        return f'<div class="col"{w}>{inner}</div>'
    cls = {"原题": "q", "题面": "q", "答案": "a", "要点": "k", "提示": "tip", "注意": "tip", "框": "box"}.get(name, "box")
    label = {"q": "原题", "a": "答案"}.get(cls)
    lab = f'<div class="plabel">{label}</div>' if label else ""
    return f'<div class="panel {cls}">{lab}{inner}</div>'

# ------------------------------------------------------------------ 页
def parse_pages(md):
    md = md.replace("\r\n", "\n")
    md = re.sub(r"<!--.*?-->\n?", "", md, flags=re.S)          # 注释（主讲解析、备课提示）不上画面
    md = re.split(r"\n## 附录", md)[0]
    title = re.match(r"#\s+(.*)", md).group(1).strip()
    parts = re.split(r"\n(?=## P\d+)", md)[1:]
    pages = []
    for pg in parts:
        head, _, body = pg.partition("\n")
        m = re.match(r"## P(\d+)\s*(.*)", head)
        meta, rest = {}, []
        for l in body.split("\n"):
            mm = re.match(r"^@(\S+?)[:：]\s*(.*)$", l.strip())
            if mm and not rest: meta[mm.group(1)] = mm.group(2).strip(); continue
            if not l.strip() and not rest: continue
            rest.append(l)
        pages.append({"no": int(m.group(1)), "title": re.sub(r"（[^）]*）", "", m.group(2)).strip(), "meta": meta, "lines": rest})
    return title, pages

def render_page(pg, total, doc_title, base):
    meta = pg["meta"]; kind = meta.get("类型", "正文")
    inner = render_blocks(pg["lines"], base)
    inner = group_cols(inner)              # 相邻的左右栏放进同一行
    scale = float(meta.get("字号", 1))
    if kind == "封面":
        return (f'<section class="page cover"><div class="content" style="--s:{scale}">'
                f'<div class="kicker">{inline(meta.get("小标题", ""))}</div><h1>{inline(pg["title"])}</h1>'
                f'<div class="sub">{inline(meta.get("副标题", ""))}</div>{inner}</div></section>')
    chips = ""
    if meta.get("题号"): chips += f'<span class="qno">{inline(meta["题号"])}</span>'
    tags = ""
    for k in ("知识点", "分值"):
        if meta.get(k): tags += f'<span class="mt">{inline(meta[k])}</span>'
    return (f'<section class="page"><div class="content" style="--s:{scale}">'
            f'<div class="ph">{chips}<h2>{inline(pg["title"])}</h2><div class="mts">{tags}</div>'
            f'<span class="pn">{pg["no"]} / {total}</span></div>'
            f'<div class="body">{inner}</div></div></section>')

def group_cols(h):
    out, i = [], 0
    pat = re.compile(r'<div class="col"')
    while True:
        m = pat.search(h, i)
        if not m: out.append(h[i:]); break
        out.append(h[i:m.start()])
        # 找出连续的 col 组
        j, group = m.start(), []
        while h.startswith('<div class="col"', j):
            k = match_div(h, j); group.append(h[j:k]); j = k
        out.append('<div class="cols">' + "".join(group) + '</div>'); i = j
    return "".join(out)

def match_div(h, j):
    depth, k = 0, j
    for t in re.finditer(r"<div\b|</div>", h[j:]):
        depth += 1 if t.group(0) == "<div" else -1
        if depth == 0: return j + t.end()
    raise ValueError("div 不配对")

CSS = """
@page { size: %(W)dpx %(H)dpx; margin: 0 }
* { box-sizing: border-box; -webkit-print-color-adjust: exact; print-color-adjust: exact }
html, body { margin: 0; padding: 0 }
body { font-family: "Microsoft YaHei", "PingFang SC", sans-serif; color: #1F2D3A }
.page { width: %(W)dpx; height: %(H)dpx; position: relative; page-break-after: always; break-after: page;
        background: url("%(BG)s") center / 100%% 100%% no-repeat; overflow: hidden }
.content { position: absolute; left: 54px; right: 54px; top: 84px; bottom: 50px; font-size: calc(21px * var(--s)); line-height: 1.5 }
.ph { display: flex; align-items: center; gap: 12px; padding-bottom: 8px; border-bottom: 2px solid #D6E6D3; margin-bottom: 12px }
.ph h2 { font-size: 1.32em; margin: 0; color: #17402A; font-weight: 700; letter-spacing: .5px }
.qno { background: #2E7D3E; color: #fff; font-weight: 700; padding: 2px 12px; border-radius: 6px; font-size: 1.05em }
.mts { display: flex; gap: 8px; margin-left: 6px }
.mt { border: 1.5px solid #9DBFA2; color: #2E5E39; border-radius: 14px; padding: 0 10px; font-size: .78em }
.pn { margin-left: auto; color: #9AA7B2; font-size: .7em }
.body > * + * { margin-top: 10px }
.cols { display: flex; gap: 18px; align-items: flex-start }
.col { flex: 1 1 0; min-width: 0 }
.col > * + * { margin-top: 10px }
p { margin: 0 }
h3 { font-size: 1.02em; margin: 0; color: #1D5C34 }
.panel { border-radius: 8px; padding: 8px 14px 10px; position: relative }
.panel > * + * { margin-top: 6px }
.panel.q { background: #F3F6F9; border-left: 5px solid #8EA6BD }
.panel.a { background: #EEF7EE; border-left: 5px solid #3E9B50 }
.panel.k { background: #FFFFFF; border: 1.5px solid #E1E8E0 }
.panel.tip { background: #FFF7E8; border-left: 5px solid #E0A33A }
.panel.box { border: 1.5px solid #D9E0E6 }
.plabel { font-size: .72em; font-weight: 700; color: #5F7488; letter-spacing: 2px; margin-bottom: 2px }
.panel.a .plabel { color: #2E7D3E }
ul, ol { margin: 0; padding-left: 1.3em }
li + li { margin-top: 4px }
li.lab { list-style: none; margin-left: -1.3em; display: flex; gap: 10px; align-items: baseline }
.tag { flex: 0 0 auto; font-size: .78em; font-weight: 700; color: #fff; border-radius: 5px; padding: 1px 8px; position: relative; top: -1px }
.lt { flex: 1 1 auto }
.t-0 { background: #2F6DB5 } .t-1 { background: #2E8B57 } .t-2 { background: #158A8A } .t-3 { background: #7C4DBA }
.t-4 { background: #D2691E } .t-5 { background: #C62828 } .t-6 { background: #4E6A85 } .t-7 { background: #1F5E3B } .t-8 { background: #8A6D1E }
code { font-family: Consolas, "Microsoft YaHei", monospace; font-size: .9em; white-space: nowrap; background: #EEF1F4; border-radius: 4px; padding: 0 4px; color: #23476B }
pre.code { font-family: Consolas, "Microsoft YaHei", monospace; font-size: .76em; line-height: 1.38; background: #FBFCFD;
           border: 1px solid #E1E6EB; border-radius: 6px; padding: 7px 12px; margin: 0; white-space: pre; overflow: hidden }
.blank { color: #C62828; background: #FDECEC; border-radius: 3px; font-weight: 700 }
mark { background: #FFF0A8; padding: 0 2px }
table { border-collapse: collapse; font-size: .86em; width: auto }
th, td { border: 1px solid #CCD6DF; padding: 3px 10px; text-align: left; vertical-align: middle }
th { background: #E4EEF5; font-weight: 700 }
tbody tr:nth-child(even) td { background: #F7FAFC }
.figwrap, .img { text-align: center }
.fig text { font-family: "Microsoft YaHei", sans-serif }
.img img { display: inline-block }
.cap { font-size: .72em; color: #6B7B8A }
.cover .content { display: flex; flex-direction: column; justify-content: center; padding: 0 40px 30px }
.cover .kicker { color: #2E7D3E; font-weight: 700; font-size: 1em; letter-spacing: 2px }
.cover h1 { font-size: 2.3em; margin: 6px 0 4px; color: #17402A }
.cover .sub { color: #4F6273; font-size: 1.05em; margin-bottom: 22px }
%(PYG)s
"""

# ------------------------------------------------------------------ 试卷版（A4 竖版，连续排版，视频里上下滚动着讲）
# 主讲 2026-11-28：讲解 PDF 要像试卷一样，原题照卷面排，答案和要点写在题下，讲题时上下移动。
# 讲义源与 16:9 版相同；每个 ## P{n} 是一节（讲稿 P 号对应节号），节首放一个不可见的标记供 export_pdf.py 定位。
SEC_TITLE = {"一": "一、程序阅读题", "二": "二、填空题", "三": "三、综合应用题", "四": "四、算法设计与分析题", "总结": "总结"}

def top_segments(lines):
    """把一节的行切成顶层段：('box', 名字, 参数, 内层行) 或 ('loose', 行)。"""
    segs, i, loose = [], 0, []
    while i < len(lines):
        s = lines[i].strip()
        if s.startswith("```"):                       # 代码块里不认 :::
            j = i + 1
            while j < len(lines) and not lines[j].strip().startswith("```"): j += 1
            loose += lines[i:j + 1]; i = j + 1; continue
        if s.startswith(":::") and s != ":::":
            if loose: segs.append(("loose", loose)); loose = []
            name_opts = s[3:].strip().split()
            depth, j = 1, i + 1
            while j < len(lines):
                t = lines[j].strip()
                if t.startswith("```"):
                    j += 1
                    while j < len(lines) and not lines[j].strip().startswith("```"): j += 1
                elif t.startswith(":::") and t != ":::": depth += 1
                elif t == ":::":
                    depth -= 1
                    if depth == 0: break
                j += 1
            segs.append(("box", name_opts[0], name_opts[1] if len(name_opts) > 1 else "", lines[i + 1:j])); i = j + 1; continue
        loose.append(lines[i]); i += 1
    if loose: segs.append(("loose", loose))
    return segs

PAPER_LABEL = {"q": "", "a": "【参考答案】", "k": "【讲解要点】", "tip": "【提示】", "box": ""}

def paper_blocks(lines, base):
    """返回 [(类别, html)]，类别 q/a/k/tip/other；左右栏拆开按原顺序排。"""
    out, had_cols = [], False
    for seg in top_segments(lines):
        if seg[0] == "loose":
            h = render_blocks(seg[1], base)
            if h.strip(): out.append(("other", h))
            continue
        _, name, opt, inner = seg
        if name in ("左", "右"):
            had_cols = True; out += paper_blocks(inner, base)[0]; continue
        cls = {"原题": "q", "题面": "q", "答案": "a", "要点": "k", "提示": "tip", "注意": "tip"}.get(name, "box")
        lab = PAPER_LABEL[cls]
        body = render_blocks(inner, base)
        out.append((cls, f'<div class="pp {cls}">' + (f'<div class="plab">{lab}</div>' if lab else "") + body + "</div>"))
    return out, had_cols

def paper_section(pg, base, state):
    meta = pg["meta"]; no = pg["no"]
    mk = f'<span class="mk">§P{no}§</span>'
    blocks, had_cols = paper_blocks(pg["lines"], base)
    if had_cols:            # 原来左右分栏的页：原题在前，答案和图其次，要点最后（卷面顺序）
        order = {"q": 0, "other": 1, "a": 1, "box": 1, "tip": 2, "k": 2}
        blocks = sorted(blocks, key=lambda b: order[b[0]])
    merged = []                 # 相邻的几块【讲解要点】合成一块，只印一个标题
    for cls, h in blocks:
        if cls == "k" and merged and merged[-1][0] == "k":
            inner = h[len('<div class="pp k"><div class="plab">【讲解要点】</div>'):-len("</div>")]
            merged[-1] = ("k", merged[-1][1][:-len("</div>")] + inner + "</div>")
        else:
            merged.append((cls, h))
    blocks = merged
    body = "".join(h for _, h in blocks)
    if meta.get("类型") == "封面":
        return (f'<div class="sect cover">{mk}<div class="kicker">{inline(meta.get("小标题", ""))}</div>'
                f'<h1>{inline(pg["title"])}</h1><div class="sub">{inline(meta.get("副标题", ""))}</div>'
                f'<div class="intro">{body}</div></div>')
    qno = meta.get("题号", "").strip()
    major = "总结" if qno.startswith("总结") else qno[:1]
    head = ""
    if major and major != state.get("major"):
        head += f'<h2 class="secth">{SEC_TITLE.get(major, major)}</h2>'
        state["major"] = major
    qbase = re.sub(r"\s*[(（].*$", "", qno)
    kp = f'<span class="kp">{inline(meta["知识点"])}</span>' if meta.get("知识点") else ""
    if major == "总结":
        head += f'<div class="qh">{inline(pg["title"])}</div>'
    elif qbase and qbase != state.get("q"):
        num = qbase.split(".", 1)[1] if "." in qbase else qbase
        head += f'<div class="qh"><span class="qn">{inline(num)}.</span>{inline(pg["title"])}{kp}</div>'
    else:
        head += f'<div class="qsub">{inline(pg["title"])}</div>'
    state["q"] = qbase
    return f'<div class="sect">{mk}{head}{body}</div>'

PAPER_CSS = """
@page { size: A4; margin: 16mm 17mm 16mm 17mm;
        @bottom-center { content: "第 " counter(page) " 页  共 " counter(pages) " 页"; font: 9pt "SimSun", serif; color: #555 } }
* { box-sizing: border-box; -webkit-print-color-adjust: exact; print-color-adjust: exact }
html, body { margin: 0; padding: 0 }
body { font-family: "SimSun", "Songti SC", serif; color: #111; font-size: 14.5px; line-height: 1.62 }
.mk { font-size: 2px; color: #fff; line-height: 0; display: block; height: 0; overflow: visible }
.cover { text-align: center; padding: 6px 0 4px; border-bottom: 2px solid #222; margin-bottom: 14px }
.cover .kicker { font-family: "KaiTi", serif; font-size: 15px; color: #333; letter-spacing: 2px }
.cover h1 { font-family: "SimHei", "Microsoft YaHei", sans-serif; font-size: 25px; margin: 4px 0 2px; letter-spacing: 1px }
.cover .sub { font-size: 14px; color: #333; margin-bottom: 8px }
.cover .intro { text-align: left; border: 1px solid #888; padding: 6px 14px; margin: 6px 0 12px; font-size: 14px }
.secth { font-family: "SimHei", "Microsoft YaHei", sans-serif; font-size: 18px; margin: 18px 0 8px; break-after: avoid }
.sect { margin-bottom: 14px }
.qh { font-family: "SimHei", "Microsoft YaHei", sans-serif; font-size: 16px; margin: 14px 0 6px; break-after: avoid; display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap }
.qn { font-weight: 700 }
.kp { font-family: "KaiTi", serif; font-size: 13.5px; color: #555; border: 1px solid #aaa; border-radius: 3px; padding: 0 6px }
.qsub { font-family: "SimHei", "Microsoft YaHei", sans-serif; font-size: 14.5px; color: #333; margin: 12px 0 6px; padding-left: 8px; border-left: 3px solid #999; break-after: avoid }
.sect > * + * { margin-top: 8px }
p { margin: 0 }
.pp > * + * { margin-top: 6px }
.pp.a, .pp.k, .pp.tip { break-inside: avoid }        /* 放得下就整块挪到下一页，不在页底留空框；比一页长的照常分页 */
.pp.q { }
.pp.a { border: 1.2px solid #2a4f8f; border-radius: 4px; padding: 6px 12px 8px; background: #f6f9fe; color: #17336b; font-family: "KaiTi", "SimSun", serif; font-size: 15.5px }
.pp.k { border-top: 1px dashed #999; padding: 6px 2px 2px; font-size: 14px }
.pp.tip { border-left: 3px solid #b8860b; padding: 2px 10px; font-size: 14px }
.pp.box { border: 1px solid #aaa; padding: 6px 10px }
.plab { font-family: "SimHei", "Microsoft YaHei", sans-serif; font-size: 13.5px; font-weight: 700; color: #333 }
.pp.a .plab { color: #2a4f8f }
h3 { font-family: "SimHei", "Microsoft YaHei", sans-serif; font-size: 14px; margin: 6px 0 2px; color: #222; break-after: avoid }
ul, ol { margin: 0; padding-left: 1.4em }
li + li { margin-top: 3px }
li { break-inside: avoid }
li.lab { list-style: none; margin-left: -1.4em; display: flex; gap: 8px; align-items: baseline }
.tag { flex: 0 0 auto; font-family: "SimHei", "Microsoft YaHei", sans-serif; font-size: 12px; font-weight: 700; border: 1.2px solid currentColor; border-radius: 3px; padding: 0 5px; position: relative; top: -1px; background: #fff }
.lt { flex: 1 1 auto }
.t-0 { color: #2F5D9B } .t-1 { color: #2E7046 } .t-2 { color: #17706F } .t-3 { color: #6A3FA0 }
.t-4 { color: #B8570F } .t-5 { color: #B02020 } .t-6 { color: #4E6A85 } .t-7 { color: #1F5E3B } .t-8 { color: #7A5F12 }
code { font-family: Consolas, "SimSun", monospace; font-size: .92em; white-space: nowrap; padding: 0 2px }
.pp.a code { color: #17336b }
pre.code { font-family: Consolas, "SimSun", monospace; line-height: 1.42; margin: 0; padding: 4px 0 4px 12px; border-left: 2px solid #bbb; white-space: pre; overflow: hidden; color: #111 }
.pp.a pre.code { border-left-color: #8aa3cc }
.blank { font-weight: 700; color: #111 }
mark { background: #fff2a8; padding: 0 2px }
table { border-collapse: collapse; font-size: 13.5px; break-inside: avoid; font-family: "SimSun", serif }
th, td { border: 1px solid #555; padding: 2px 9px; text-align: center; vertical-align: middle }
th { font-weight: 700; background: #f0f0f0 }
.pp.a th { background: #e6edf8 }
.figwrap, .img { text-align: center; break-inside: avoid }
.fig text { font-family: "SimSun", serif }
.img img { display: inline-block }
.cap { font-size: 12px; color: #555 }
%(PYG)s
"""

PAPER_LAYOUT_JS = """<script>
window.addEventListener('load', () => {
  const out = []; const W = document.body.getBoundingClientRect().right;
  document.querySelectorAll('.sect').forEach((s, i) => {
    let right = 0, cut = [];
    s.querySelectorAll('*').forEach(el => {
      const r = el.getBoundingClientRect(); if (r.width === 0 && r.height === 0) return;
      right = Math.max(right, r.right - W);
      if (el.tagName === 'PRE' && el.scrollWidth > el.clientWidth + 1) cut.push(el.textContent.split('\\n').find(l => l.length > 0).slice(0, 30));
    });
    const mk = s.querySelector('.mk'); out.push({page: mk ? +mk.textContent.replace(/\\D/g, '') : i + 1, low: 0, right: Math.round(right), cut});
  });
  const p = document.createElement('pre'); p.id = 'layout-report'; p.textContent = JSON.stringify(out);
  document.body.appendChild(p);
});
</script>"""

def build_paper(md_path, pdf_path):
    md_path = Path(md_path).resolve(); pdf_path = Path(pdf_path).resolve()
    title, pages = parse_pages(md_path.read_text(encoding="utf-8-sig"))
    nos = [p["no"] for p in pages]
    if nos != list(range(1, len(nos) + 1)):
        raise ValueError(f"页号不连续：{nos}")
    global _fmt_code
    keep = _fmt_code; _fmt_code = HtmlFormatter(nowrap=True, style="bw")
    try:
        state = {}; body = "".join(paper_section(p, md_path.parent, state) for p in pages)
    finally:
        _fmt_code = keep
    body = re.sub(r'<pre class="code">(.*?)</pre>', lambda m: _resize_pre(m.group(0), m.group(1)), body, flags=re.S)
    css = PAPER_CSS % {"PYG": HtmlFormatter(style="bw").get_style_defs(".code")}
    doc = f'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>{html.escape(title)}</title><style>{css}</style></head><body>{body}</body></html>'
    html_path = pdf_path.with_suffix(".html"); html_path.write_text(doc, encoding="utf-8")
    probe = html_path.with_name(html_path.stem + ".layout.html")
    probe.write_text(doc.replace("</body>", PAPER_LAYOUT_JS + "</body>"), encoding="utf-8")
    prof = tempfile.mkdtemp(prefix="exam_pdf_")
    try:
        base = [find_chrome(), "--headless", "--disable-gpu", "--no-first-run", f"--user-data-dir={prof}"]
        subprocess.run(base + ["--no-pdf-header-footer", f"--print-to-pdf={pdf_path}", html_path.as_uri()],
                       check=True, capture_output=True, timeout=120)
        dom = subprocess.run(base + ["--window-size=794,1123", "--dump-dom", probe.as_uri()], capture_output=True, timeout=120).stdout.decode("utf-8", "replace")
    finally:
        shutil.rmtree(prof, ignore_errors=True)
        probe.unlink(missing_ok=True)
    warns = layout_warns(dom)
    import fitz
    doc = fitz.open(pdf_path)
    found = {int(m) for pg in doc for m in re.findall(r"§P(\d+)§", pg.get_text())}
    miss = [n for n in nos if n not in found]
    if miss: warns.append(f"PDF 里找不到这些节的定位标记：{miss}")
    print(f"A4 {doc.page_count} 页，{len(pages)} 节")
    return warns

def _resize_pre(whole, inner):
    text = html.unescape(re.sub(r"<[^>]+>", "", inner))
    lines = text.split("\n")
    width = max((sum(2 if ord(c) > 0x2E7F else 1 for c in l.expandtabs(4)) for l in lines), default=1)
    fs = min(12.5, 636 / (0.55 * max(width, 1)))
    return whole.replace('<pre class="code">', f'<pre class="code" style="font-size:{fs:.2f}px">', 1)

def find_chrome():
    # 本机 Edge 打印 3 秒左右；playwright 自带的 Chromium 在 --print-to-pdf 下会卡住，放最后
    cands = [Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
             Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")]
    pw = Path(os.environ.get("LOCALAPPDATA", "")) / "ms-playwright"
    cands += sorted(pw.glob("chromium-*/chrome-win*/chrome.exe"), reverse=True)
    for c in cands:
        if c.exists(): return str(c)
    raise FileNotFoundError("找不到 Chromium/Edge")

def build(md_path, pdf_path):
    md_path = Path(md_path).resolve(); pdf_path = Path(pdf_path).resolve()
    title, pages = parse_pages(md_path.read_text(encoding="utf-8-sig"))
    nos = [p["no"] for p in pages]
    if nos != list(range(1, len(nos) + 1)):
        raise ValueError(f"页号不连续：{nos}")
    pyg = _fmt_code.get_style_defs(".code")
    css = CSS % {"W": PAGE_W, "H": PAGE_H, "BG": BG.resolve().as_uri(), "PYG": pyg}
    body = "".join(render_page(p, len(pages), title, md_path.parent) for p in pages)
    doc = f'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>{html.escape(title)}</title><style>{css}</style></head><body>{body}</body></html>'
    html_path = pdf_path.with_suffix(".html")
    html_path.write_text(doc, encoding="utf-8")
    probe = html_path.with_name(html_path.stem + ".layout.html")
    probe.write_text(doc.replace("</body>", LAYOUT_JS + "</body>"), encoding="utf-8")
    prof = tempfile.mkdtemp(prefix="exam_pdf_")
    try:
        base = [find_chrome(), "--headless", "--disable-gpu", "--no-first-run", f"--user-data-dir={prof}"]
        subprocess.run(base + ["--no-pdf-header-footer", f"--print-to-pdf={pdf_path}", html_path.as_uri()],
                       check=True, capture_output=True, timeout=120)
        dom = subprocess.run(base + ["--dump-dom", probe.as_uri()], capture_output=True, timeout=120).stdout.decode("utf-8", "replace")
    finally:
        shutil.rmtree(prof, ignore_errors=True)
        probe.unlink(missing_ok=True)
    return layout_warns(dom) + check(pdf_path, pages)

# 在浏览器里量每页：有没有元素越过版心下沿/右沿，代码块有没有被横向截断（PDF 里被裁掉的内容查不到，只能在这里量）
LAYOUT_JS = """<script>
window.addEventListener('load', () => {
  const out = [];
  document.querySelectorAll('section.page').forEach((pg, i) => {
    const c = pg.querySelector('.content').getBoundingClientRect();
    let low = 0, right = 0, cut = [];
    pg.querySelectorAll('.content *').forEach(el => {
      const r = el.getBoundingClientRect();
      if (r.width === 0 && r.height === 0) return;
      low = Math.max(low, r.bottom - c.bottom); right = Math.max(right, r.right - c.right);
      if (el.tagName === 'PRE' && el.scrollWidth > el.clientWidth + 1) cut.push(el.textContent.split('\\n').find(l => l.length > 0).slice(0, 30));
    });
    out.push({page: i + 1, low: Math.round(low), right: Math.round(right), cut});
  });
  const p = document.createElement('pre'); p.id = 'layout-report'; p.textContent = JSON.stringify(out);
  document.body.appendChild(p);
});
</script>"""

def layout_warns(dom):
    m = re.search(r'<pre id="layout-report">(.*?)</pre>', dom, flags=re.S)
    if not m: return ["版面测量没有结果（浏览器 --dump-dom 失败），只做了 PDF 文字检查"]
    warns = []
    for r in json.loads(html.unescape(m.group(1))):
        if r["low"] > 2: warns.append(f"P{r['page']} 内容超出版心下沿 {r['low']}px（被裁掉看不见），请拆页、减字或加 @字号: 0.9")
        if r["right"] > 2: warns.append(f"P{r['page']} 内容超出版心右沿 {r['right']}px，长行内代码请拆开或换行")
        for t in r["cut"]: warns.append(f"P{r['page']} 代码块太宽被截断：{t}…，请缩字号或分栏")
    return warns

def check(pdf_path, pages):
    import fitz
    doc = fitz.open(pdf_path); warns = []
    if doc.page_count != len(pages):
        warns.append(f"PDF {doc.page_count} 页，讲义源 {len(pages)} 页（多出的页通常是某页内容溢出）")
    for i, pg in enumerate(doc):
        if abs(pg.rect.width - 960) > 1 or abs(pg.rect.height - 540) > 1:
            warns.append(f"第{i + 1}页尺寸 {pg.rect.width:.0f}×{pg.rect.height:.0f}，应为 960×540"); break
        low = 0.0
        for b in pg.get_text("dict")["blocks"]:
            for ln in b.get("lines", []):
                for sp in ln["spans"]:
                    if sp["text"].strip(): low = max(low, sp["bbox"][3])
        for d in pg.get_drawings():
            if d["rect"].height < 500: low = max(low, d["rect"].y1)
        if low > FOOT_PT:
            warns.append(f"P{i + 1} 内容超出版心（底边 {low:.0f}pt > {FOOT_PT}pt），请拆页、减字或加 @字号: 0.9")
    return warns

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    src = args[0]
    out = args[1] if len(args) > 1 else str(Path(src).with_suffix(".pdf"))
    ws = build(src, out) if "--slides" in sys.argv else build_paper(src, out)
    print("输出:", out)
    for w in ws: print("警告:", w)
    if not ws: print("版面检查通过")
