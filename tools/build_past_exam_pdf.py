"""历年真题详细解析 Markdown → A4 优化排版 PDF 构建工具。

用法:
    python tools/build_past_exam_pdf.py <解析.md> [输出.pdf]

设计原则:
- 独立于 tools/ai_lecture/build_exam_pdf.py，不干扰录课链路。
- 沿用试卷讲解版视觉规范：【参考答案】蓝框 + 【原题/旧解析勘误】警示框（可选）
  + 【详细解析】区 + 虚线下【讲解要点】彩色标签条（知识点/思路/技巧/易错点/保分）。
- 支持任意大题标题（兼容 2012–2022 旧题型与 2023–2026 新题型）。
- 支持代码块（C/C++ 语法高亮与填空高亮）、表格、tree/heap/graph DSL、内联 svg、本地图片，
  以及行内 `代码`、**加粗**、==高亮==、<sub>下标</sub>、<sup>上标</sup>。
"""
import html
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from io import TextIOWrapper
from pathlib import Path

from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import CppLexer

ROOT = Path(__file__).resolve().parents[1]
INK = "#263544"

# 标签顺序与配色（与试卷讲解版视觉一致，并将“易错点”显式纳入）
LABELS = ["知识点", "思路", "技巧", "易错点", "保分", "步骤", "易错", "规范", "结论", "模板"]
LABEL_COLORS = {
    "知识点": "#2F5D9B",
    "思路": "#2E7046",
    "技巧": "#6A3FA0",
    "易错点": "#B02020",
    "保分": "#B8570F",
    "步骤": "#17706F",
    "易错": "#B02020",
    "规范": "#4E6A85",
    "结论": "#1F5E3B",
    "模板": "#7A5F12",
}

_fmt_code = HtmlFormatter(nowrap=True, style="bw")
BLANK = re.compile(r"(_{2,}\s*[（(]?\s*(?:\d{1,2}|[①-⑩])\s*[)）]?\s*_{2,}|[①-⑩])")


# ------------------------------------------------------------------ 行内渲染
def inline(s: str) -> str:
    codes = []

    def keep_code(m):
        codes.append(m.group(1))
        return f"\x00C{len(codes) - 1}\x00"

    s = re.sub(r"`([^`]+)`", keep_code, s)

    # 保留显式 <sub> / <sup> / <br> 标签，其余全部 HTML 转义
    tags = []

    def keep_tag(m):
        tags.append(m.group(0))
        return f"\x00T{len(tags) - 1}\x00"

    s = re.sub(r"</?(?:sub|sup)>|<br\s*/?>", keep_tag, s)
    s = html.escape(s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"==(.+?)==", r"<mark>\1</mark>", s)
    s = re.sub(r"\x00T(\d+)\x00", lambda m: tags[int(m.group(1))], s)
    s = re.sub(r"\x00C(\d+)\x00", lambda m: f"<code>{html.escape(codes[int(m.group(1))])}</code>", s)
    return s


# ------------------------------------------------------------------ 代码块
def code_block(src: str) -> str:
    hits = []

    def keep(m):
        hits.append(m.group(0))
        return f"QZBLANK{len(hits) - 1}QZ"

    h = highlight(BLANK.sub(keep, src.rstrip("\n")), CppLexer(), _fmt_code)
    h = re.sub(
        r'(?:<span class="[^"]*">)?QZBLANK(\d+)QZ(?:</span>)?',
        lambda m: f'<span class="blank">{html.escape(hits[int(m.group(1))])}</span>',
        h,
    )
    return f'<pre class="code">{h}</pre>'


def _resize_pre(whole: str, inner: str) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", "", inner))
    lines = text.split("\n")
    width = max(
        (sum(2 if ord(c) > 0x2E7F else 1 for c in l.expandtabs(4)) for l in lines),
        default=1,
    )
    fs = min(12.2, 628 / (0.56 * max(width, 1)))
    fs = max(fs, 8.8)
    return whole.replace('<pre class="code">', f'<pre class="code" style="font-size:{fs:.2f}px">', 1)


# ------------------------------------------------------------------ 矢量图 DSL
def parse_opts(info: str) -> dict:
    opts = {}
    m_cap = re.search(r"\s+标题=(.+)$", info)
    if m_cap:
        opts["标题"] = m_cap.group(1).strip()
        info = info[: m_cap.start()]
    for kv in info.split()[1:]:
        if "=" in kv:
            k, v = kv.split("=", 1)
            opts[k] = v
        else:
            opts[kv] = True
    return opts


def parse_tree_str(s: str):
    s = re.sub(r"\s+", "", s)
    i = 0
    children, flags, seen = {}, {}, {}

    def label():
        nonlocal i
        j = i
        while i < len(s) and s[i] not in "(),":
            i += 1
        return s[j:i]

    def node():
        nonlocal i
        lab = label()
        if not lab:
            return None
        flag = ""
        while len(lab) > 1 and lab[0] in "*!":  # 单独的 * 是乘号标签，不当作高亮前缀
            flag += lab[0]
            lab = lab[1:]
        seen[lab] = seen.get(lab, 0) + 1
        key = lab if seen[lab] == 1 else f"{lab}#{seen[lab]}"
        flags[key] = flag
        if i < len(s) and s[i] == "(":
            i += 1
            kids = [node()]
            while s[i] == ",":
                i += 1
                kids.append(node())
            assert s[i] == ")", f"树结构括号不匹配：{s}"
            i += 1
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
    if binary and 2 ** (D - 1) * dx <= 640:
        def half(v, lo, hi, d):
            if v is None:
                return
            pos[v] = ((lo + hi) / 2, d * dy)
            kids = (children.get(v, []) + [None, None])[:2]
            half(kids[0], lo, (lo + hi) / 2, d + 1)
            half(kids[1], (lo + hi) / 2, hi, d + 1)

        half(root, 0, 2 ** (D - 1) * dx, 0)
    elif binary:
        order = []

        def ino(v, d):
            if v is None:
                return
            kids = (children.get(v, []) + [None, None])[:2]
            ino(kids[0], d + 1)
            order.append((v, d))
            ino(kids[1], d + 1)

        ino(root, 0)
        for k, (v, d) in enumerate(order):
            pos[v] = (k * dx, d * dy)
    else:
        nxt = [0]

        def walk(v, d):
            kids = [c for c in children.get(v, []) if c is not None]
            if not kids:
                pos[v] = (nxt[0] * dx, d * dy)
                nxt[0] += 1
                return
            for c in kids:
                walk(c, d + 1)
            pos[v] = ((pos[kids[0]][0] + pos[kids[-1]][0]) / 2, d * dy)

        walk(root, 0)
    return pos


def svg_figure(kind: str, body: str, opts: dict) -> str:
    r = float(opts.get("半径", 16))
    fs = float(opts.get("字号", 14))
    flags, edges, directed, sub = {}, [], False, {}
    if kind in ("tree", "heap"):
        body = body.strip()
        if kind == "heap":
            vals = body.replace("，", " ").replace(",", " ").split()
            keys = [f"{v}#{i}" for i, v in enumerate(vals)]
            children = {
                keys[i]: [keys[c] if c < len(vals) else None for c in (2 * i + 1, 2 * i + 2)]
                for i in range(len(vals))
                if 2 * i + 1 < len(vals)
            }
            root = keys[0]
            if "下标" in opts:
                base = int(opts.get("起始", 1))
                sub = {k: str(i + base) for i, k in enumerate(keys)}
        elif body.startswith("{"):
            spec = json.loads(body)
            root = spec["root"]
            children = {k: list(v) for k, v in spec["children"].items()}
        else:
            root, children, flags = parse_tree_str(body)
        dx = float(opts.get("横距", 42))
        dy = float(opts.get("层距", 52))
        pos = tree_layout(root, children, dx, dy)
        # 同一层相邻结点至少留 2r+8 的圆心距，避免叶子贴在一起（只横向拉开）
        rows = {}
        for _v, (_x, _y) in pos.items():
            rows.setdefault(round(_y, 3), []).append(_x)
        gaps = [b - a for xs in rows.values() for a, b in zip(sorted(xs), sorted(xs)[1:])]
        need = 2 * r + 8
        if gaps and 0 < min(gaps) < need:
            k = need / min(gaps)
            pos = {_v: (_x * k, _y) for _v, (_x, _y) in pos.items()}
        for v, kids in children.items():
            for idx, c in enumerate(kids):
                if c is not None:
                    lab = ""
                    if "边01" in opts:
                        lab = "0" if idx == 0 else "1"
                    edges.append((v, c, lab))
        names = {v: v.split("#")[0] for v in pos}
    else:  # graph
        lines = [l.strip() for l in body.strip().splitlines() if l.strip()]
        pos, names = {}, {}
        unit = float(opts.get("格", 68))
        for l in lines:
            if l in ("directed", "有向"):
                directed = True
                continue
            m = re.match(r"^(\S+)\s+(-?[\d.]+)\s*[, ]\s*(-?[\d.]+)$", l)
            if m and not re.search(r"->|--|-", m.group(1)):
                pos[m.group(1)] = (float(m.group(2)) * unit, float(m.group(3)) * unit)
                continue
            m = re.match(r"^(\S+?)\s*(->|--|—|-|\s)\s*(\S+?)(?:\s+(\S+))?$", l)
            if not m:
                raise ValueError(f"看不懂的图描述：{l}")
            a, arrow, b, w = m.groups()
            if arrow == "->":
                directed = True
            edges.append((a, b, w or ""))
            for v in (a, b):
                pos.setdefault(v, None)
        missing = [v for v, p in pos.items() if p is None]
        if missing:
            n = len(pos)
            R = unit * max(1.4, n / 3.2)
            for i, v in enumerate(pos):
                if pos[v] is None:
                    ang = -math.pi / 2 + 2 * math.pi * i / n
                    pos[v] = (R + R * math.cos(ang), R + R * math.sin(ang))
        names = {v: v for v in pos}

    xs = [p[0] for p in pos.values()]
    ys = [p[1] for p in pos.values()]
    pad = r + 14
    x0, y0 = min(xs) - pad, min(ys) - pad
    W = max(xs) - min(xs) + 2 * pad
    H = max(ys) - min(ys) + 2 * pad + (15 if sub else 0)
    mid = f"ah_{abs(hash(body)) % 100000}"
    out = [
        f'<svg class="fig" xmlns="http://www.w3.org/2000/svg" viewBox="{x0:.1f} {y0:.1f} {W:.1f} {H:.1f}" '
        f'width="{opts.get("宽", f"{W:.0f}")}" style="max-width:100%">',
        f'<defs><marker id="{mid}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse">'
        f'<path d="M0,0 L10,5 L0,10 z" fill="{INK}"/></marker></defs>',
    ]
    pairs = {(a, b) for a, b, _ in edges}
    for a, b, w in edges:
        (xa, ya), (xb, yb) = pos[a], pos[b]
        L = math.hypot(xb - xa, yb - ya) or 1
        ux, uy = (xb - xa) / L, (yb - ya) / L
        off = 5.5 if (directed and (b, a) in pairs) else 0
        nx, ny = -uy * off, ux * off
        sx, sy = xa + ux * r + nx, ya + uy * r + ny
        ex, ey = xb - ux * (r + (1.5 if directed else 0)) + nx, yb - uy * (r + (1.5 if directed else 0)) + ny
        mk = f' marker-end="url(#{mid})"' if directed else ""
        out.append(f'<line x1="{sx:.1f}" y1="{sy:.1f}" x2="{ex:.1f}" y2="{ey:.1f}" stroke="{INK}" stroke-width="1.45"{mk}/>')
        if w:
            mx, my = (sx + ex) / 2 - uy * 10 + nx * 0.5, (sy + ey) / 2 + ux * 10 + ny * 0.5
            rw = max(len(w) * 8 + 6, 15)
            out.append(
                f'<rect x="{mx - rw / 2:.1f}" y="{my - 9:.1f}" width="{rw:.1f}" height="17" fill="#fff" opacity="0.92"/>'
                f'<text x="{mx:.1f}" y="{my + 4.5:.1f}" font-size="{fs - 2}" text-anchor="middle" fill="#000" font-weight="700">{html.escape(w)}</text>'
            )
    for v, (x, y) in pos.items():
        f = flags.get(v, "")
        fill = "#FFE7A0" if "*" in f else "#fff"
        stroke = "#C62828" if "!" in f else INK
        lab = names[v]
        tfs = fs if len(lab) <= 2 else (fs - 2 if len(lab) <= 4 else fs - 3.5)
        out.append(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="{fill}" stroke="{stroke}" stroke-width="{2.2 if "!" in f else 1.5}"/>'
            f'<text x="{x:.1f}" y="{y + tfs * 0.36:.1f}" font-size="{tfs}" text-anchor="middle" fill="#000">{html.escape(lab)}</text>'
        )
        if v in sub:
            out.append(
                f'<text x="{x:.1f}" y="{y + r + 13:.1f}" font-size="11" text-anchor="middle" fill="#000">{sub[v]}</text>'
            )
    out.append("</svg>")
    return "".join(out)


# ------------------------------------------------------------------ 块级渲染
PANEL_MAP = {
    "原题": ("q", ""),
    "题面": ("q", ""),
    "答案": ("a", "【参考答案】"),
    "参考答案": ("a", "【参考答案】"),
    "勘误": ("err", "【原题 / 旧解析勘误】"),
    "原题勘误": ("err", "【原题勘误】"),
    "解析": ("exp", "【详细解析】"),
    "详细解析": ("exp", "【详细解析】"),
    "要点": ("k", "【讲解要点】"),
    "讲解要点": ("k", "【讲解要点】"),
    "拓展": ("ext", "【举一反三 · 变式延伸】"),
    "延伸": ("ext", "【举一反三 · 变式延伸】"),
    "提示": ("tip", "【提示】"),
    "注意": ("tip", "【注意】"),
    "说明": ("intro", ""),
    "框": ("box", ""),
}

LIST_ITEM = re.compile(r"^(?P<indent>\s*)(?:[-*]|(?P<number>\d+)[.)、])\s+(?P<text>.*)")


def render_list(list_lines: list[str]) -> str:
    """支持嵌套缩进的有序/无序列表与标签条渲染（保留起始编号）。"""
    parsed = []
    for ln in list_lines:
        match = LIST_ITEM.match(ln)
        if match is None:
            raise ValueError(f"无法解析列表项：{ln}")
        indent = len(match["indent"].expandtabs(2))
        number = match["number"]
        start_num = int(number) if number is not None else 1
        parsed.append((indent, number is not None, start_num, match["text"]))

    def build_level(idx: int, min_ind: int):
        ordered = parsed[idx][1]
        base_ind = parsed[idx][0]
        first_num = parsed[idx][2]
        lis = []
        while idx < len(parsed):
            ind, is_ord, _, text = parsed[idx]
            if ind < min_ind:
                break
            if ind == base_ind and is_ord != ordered:
                break
            if ind > base_ind:
                sub_html, idx = build_level(idx, ind)
                if lis:
                    lis[-1] = lis[-1][:-5] + sub_html + "</li>"
                else:
                    lis.append(f"<li>{sub_html}</li>")
                continue
            lm = re.match(r"^(" + "|".join(LABELS) + r")[：:]\s*(.*)", text)
            if lm and not ordered:
                lab_txt = lm.group(1)
                lis.append(
                    f'<li class="lab"><span class="tag">{lab_txt}</span>'
                    f'<span class="lt">{inline(lm.group(2))}</span></li>'
                )
            else:
                lis.append(f"<li>{inline(text)}</li>")
            idx += 1
            while idx < len(parsed) and parsed[idx][0] > base_ind:
                sub_html, idx = build_level(idx, parsed[idx][0])
                lis[-1] = lis[-1][:-5] + sub_html + "</li>"
        if ordered:
            st = f' start="{first_num}"' if first_num > 1 else ""
            return f"<ol{st}>{''.join(lis)}</ol>", idx
        return f"<ul>{''.join(lis)}</ul>", idx

    chunks, pos = [], 0
    while pos < len(parsed):
        chunk, pos = build_level(pos, parsed[pos][0])
        chunks.append(chunk)
    return "".join(chunks)


def render_blocks(lines: list[str], base: Path) -> str:
    out, i = [], 0

    def flush_para(buf):
        if buf:
            out.append("<p>" + "<br>".join(inline(x) for x in buf) + "</p>")

    buf = []
    while i < len(lines):
        l = lines[i]
        s = l.strip()
        if s.startswith(":::") and s != ":::":
            flush_para(buf)
            buf = []
            parts = s[3:].strip().split(None, 1)
            name = parts[0]
            custom_lab = parts[1].strip() if len(parts) > 1 else ""
            depth, j = 1, i + 1
            while j < len(lines):
                t = lines[j].strip()
                if t.startswith("```"):
                    j += 1
                    while j < len(lines) and not lines[j].strip().startswith("```"):
                        j += 1
                elif t.startswith(":::") and t != ":::":
                    depth += 1
                elif t == ":::":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            inner = render_blocks(lines[i + 1 : j], base)
            cls, default_lab = PANEL_MAP.get(name, ("box", ""))
            lab = custom_lab or default_lab
            lab_html = f'<div class="plab">{inline(lab)}</div>' if lab else ""
            # 仅当答案块包含较长文本或较长代码时才允许跨页，避免单个小图导致页底出现空蓝框
            plain_inner = re.sub(r"<svg\b.*?</svg>|<[^>]+>", "", inner, flags=re.S)
            pre_lines = sum(m.group(1).count("\n") + 1 for m in re.finditer(r'<pre class="code"[^>]*>(.*?)</pre>', inner, flags=re.S))
            extra = " long" if (cls == "a" and (len(plain_inner) > 900 or pre_lines > 18)) else ""
            out.append(f'<div class="pp {cls}{extra}">{lab_html}{inner}</div>')
            i = j + 1
            continue

        if s.startswith("```"):
            flush_para(buf)
            buf = []
            info = s[3:].strip()
            kind = (info.split() or [""])[0]
            j = i + 1
            while j < len(lines) and not lines[j].strip().startswith("```"):
                j += 1
            body = "\n".join(lines[i + 1 : j])
            if kind in ("tree", "heap", "graph"):
                out.append(f'<div class="figwrap">{svg_figure(kind, body, parse_opts(info))}</div>')
            elif kind == "svg":
                opts = parse_opts(info)
                cap = f'<div class="cap">{inline(opts["标题"])}</div>' if "标题" in opts else ""
                out.append(f'<div class="figwrap">{body}{cap}</div>')
            else:
                out.append(code_block(body))
            i = j + 1
            continue

        if s.startswith("|"):
            flush_para(buf)
            buf = []
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            rows = [r for r in rows if not all(re.fullmatch(r":?-{2,}:?", c) for c in r)]
            if rows:
                h = "".join(f"<th>{inline(c)}</th>" for c in rows[0])
                body_rows = []
                for r in rows[1:]:
                    tds = []
                    for c in r:
                        vis_len = len(re.sub(r"`|\*\*|</?(?:sub|sup)>", "", c))
                        cls_attr = ' class="l"' if vis_len >= 18 else ""
                        tds.append(f"<td{cls_attr}>{inline(c)}</td>")
                    body_rows.append("<tr>" + "".join(tds) + "</tr>")
                tbl_cls = ' class="longtbl"' if len(rows) > 7 else ""
                out.append(f"<table{tbl_cls}><thead><tr>{h}</tr></thead><tbody>{''.join(body_rows)}</tbody></table>")
            continue

        if LIST_ITEM.match(l):
            flush_para(buf)
            buf = []
            list_lines = []
            while i < len(lines):
                if LIST_ITEM.match(lines[i]):
                    list_lines.append(lines[i])
                    i += 1
                elif lines[i].startswith("  ") and lines[i].strip() and list_lines:
                    list_lines[-1] += " " + lines[i].strip()
                    i += 1
                else:
                    break
            out.append(render_list(list_lines))
            continue

        m = re.match(r"^!\[([^\]]*)\]\(([^)]+)\)(?:\{宽=([\d.]+%?)\})?\s*$", s)
        if m:
            flush_para(buf)
            buf = []
            p = Path(m.group(2))
            for cand in (base / p, ROOT / p, p):
                if cand.exists():
                    p = cand
                    break
            else:
                raise FileNotFoundError(f"找不到图片：{m.group(2)}")
            w = m.group(3) or "85%"
            if not w.endswith("%"):
                w += "px"
            cap = f'<div class="cap">{inline(m.group(1))}</div>' if m.group(1) else ""
            out.append(f'<div class="img"><img src="{p.resolve().as_uri()}" style="width:{w}">{cap}</div>')
            i += 1
            continue

        m = re.match(r"^####\s+(.*)", s)
        if m:
            flush_para(buf)
            buf = []
            out.append(f"<h4>{inline(m.group(1))}</h4>")
            i += 1
            continue

        if not s:
            flush_para(buf)
            buf = []
        else:
            buf.append(s)
        i += 1

    flush_para(buf)
    return "".join(out)


# ------------------------------------------------------------------ 文档解析
def parse_doc(md_text: str):
    md_text = md_text.replace("\r\n", "\n")
    md_text = re.sub(r"<!--.*?-->\n?", "", md_text, flags=re.S)
    lines = md_text.split("\n")

    doc_title = ""
    doc_meta = {}
    intro_lines = []
    sections = []  # [{"title": str, "items": [{"head": str, "meta": dict, "lines": list[str]}]}]

    cur_sec = None
    cur_item = None
    in_meta = False
    in_fence = False

    for line in lines:
        s = line.strip()
        if s.startswith("```"):
            in_fence = not in_fence
            if cur_item is not None:
                cur_item["lines"].append(line)
            elif cur_sec is None:
                intro_lines.append(line)
            continue

        if not in_fence:
            if not doc_title and s.startswith("# ") and not s.startswith("##"):
                doc_title = s[2:].strip()
                in_meta = True
                continue
            if s.startswith("## ") and not s.startswith("###"):
                in_meta = False
                cur_item = None
                cur_sec = {"title": s[3:].strip(), "intro": [], "items": []}
                sections.append(cur_sec)
                continue
            if s.startswith("### ") and not s.startswith("####"):
                if cur_sec is None:
                    cur_sec = {"title": "", "intro": [], "items": []}
                    sections.append(cur_sec)
                cur_item = {"head": s[4:].strip(), "meta": {}, "lines": [], "_reading_meta": True}
                cur_sec["items"].append(cur_item)
                continue

        if cur_item is not None:
            if cur_item["_reading_meta"]:
                mm = re.match(r"^@(\S+?)[:：]\s*(.*)$", s)
                if mm:
                    cur_item["meta"][mm.group(1)] = mm.group(2).strip()
                    continue
                if not s:
                    continue
                cur_item["_reading_meta"] = False
            cur_item["lines"].append(line)
        elif cur_sec is not None:
            cur_sec["intro"].append(line)
        else:
            if in_meta:
                mm = re.match(r"^@(\S+?)[:：]\s*(.*)$", s)
                if mm:
                    doc_meta[mm.group(1)] = mm.group(2).strip()
                    continue
                if s:
                    in_meta = False
            intro_lines.append(line)

    return doc_title, doc_meta, intro_lines, sections


# ------------------------------------------------------------------ 样式表
CSS = """
@page {
  size: A4;
  margin: 15mm 16mm 16mm 16mm;
}
* { box-sizing: border-box; -webkit-print-color-adjust: exact; print-color-adjust: exact }
html, body { margin: 0; padding: 0 }
/* 字体约定：标题、标签、知识点/讲解要点用微软雅黑；具体讲解（答案、解析、拓展、表格）用宋体；全部文字黑色 */
body { font-family: "SimSun", "宋体", serif; color: #000; font-size: 13.8px; line-height: 1.6 }

.cover { text-align: center; padding: 4px 0 10px; border-bottom: 2px solid #000; margin-bottom: 12px }
.cover .kicker { font-family: "Microsoft YaHei", "微软雅黑", sans-serif; font-size: 14px; color: #000; letter-spacing: 2px }
.cover h1 { font-family: "Microsoft YaHei", "微软雅黑", sans-serif; font-size: 22px; font-weight: 700; margin: 4px 0 3px; letter-spacing: 1px; color: #000 }
.cover .sub { font-size: 13px; color: #000; margin-bottom: 8px }
.doc-intro { text-align: left; border: 1px solid #b5c4d6; border-left: 4px solid #2a4f8f; background: #f8fafd; padding: 8px 12px; margin: 8px 0 12px; font-size: 13px; border-radius: 3px; color: #000 }
.doc-intro > * + * { margin-top: 5px }

/* 真题含金量评估卡（白底黑字黑框） */
.rating-card { border: 1.2px solid #000; border-radius: 4px; background: #fff; margin: 10px 0 14px; overflow: hidden; break-inside: avoid; color: #000 }
.rating-head { display: flex; justify-content: space-between; align-items: center; padding: 7px 13px; background: #fff; border-bottom: 1px solid #000 }
.rating-head-title { font-family: "Microsoft YaHei", "微软雅黑", sans-serif; font-size: 14px; font-weight: 700; color: #000; letter-spacing: .5px }
.rating-overall { display: flex; align-items: center; gap: 7px }
.stars { color: #000; font-size: 15px; letter-spacing: 1px; line-height: 1 }
.stars.sm { font-size: 13.5px }
.star-empty { color: #000 }
.rating-tag { font-family: "Microsoft YaHei", "微软雅黑", sans-serif; font-size: 12px; color: #000; background: #fff; border: 1px solid #000; border-radius: 3px; padding: 1px 7px }
.rating-grid { display: flex; border-bottom: 1px solid #000 }
.rating-cell { flex: 1 1 0; padding: 8px 11px; border-right: 1px solid #000; background: #fff }
.rating-cell:last-child { border-right: none }
.rating-metric { display: flex; justify-content: space-between; align-items: center; margin-bottom: 4px }
.rating-label { font-family: "Microsoft YaHei", "微软雅黑", sans-serif; font-size: 12.8px; font-weight: 700; color: #000 }
.rating-score { font-size: 11.5px; color: #000; font-weight: 700 }
.rating-desc { font-size: 12.3px; line-height: 1.5; color: #000 }
.rating-foot { padding: 6px 13px; background: #fff; font-size: 12.6px; color: #000; line-height: 1.55 }
.rating-foot b { color: #000; font-family: "Microsoft YaHei", "微软雅黑", sans-serif; font-weight: 700 }

.secth { font-family: "Microsoft YaHei", "微软雅黑", sans-serif; font-size: 17px; font-weight: 700; color: #000; margin: 18px 0 8px; padding: 3px 0 4px 9px; border-left: 4px solid #2a4f8f; border-bottom: 1.5px solid #c5d4e8; break-after: avoid }
.sec-intro { font-size: 13px; color: #000; margin-bottom: 8px }

.qcard { margin-bottom: 14px }
.qcard + .qcard { border-top: 1px solid #e5ebf2; padding-top: 6px }
.qh { font-family: "Microsoft YaHei", "微软雅黑", sans-serif; font-size: 15px; margin: 10px 0 6px; break-inside: avoid; break-after: avoid; display: flex; align-items: baseline; gap: 7px; flex-wrap: wrap }
.qtitle { color: #000; font-weight: 700 }
.kp { font-family: "Microsoft YaHei", "微软雅黑", sans-serif; font-size: 12px; font-weight: 400; color: #000; border: 1px solid #9cb0c4; border-radius: 3px; padding: 0 6px; background: #f7f9fc }
.ebadge { font-family: "Microsoft YaHei", "微软雅黑", sans-serif; font-size: 11.5px; color: #000; border: 1px solid #d98282; border-radius: 3px; padding: 0 5px; background: #fff4f4 }

.qcard > * + * { margin-top: 7px }
p { margin: 0 }
.pp > * + * { margin-top: 5px }

/* 原题区 */
.pp.q { padding: 2px 0 }

/* 【参考答案】蓝框 */
.pp.a { border: 1.2px solid #2a4f8f; border-radius: 4px; padding: 7px 12px 8px; background: #f6f9fe; color: #000; font-family: "SimSun", "宋体", serif; font-size: 14px; break-inside: avoid }
.pp.a.long { break-inside: auto }

/* 【原题 / 旧解析勘误】提示框 */
.pp.err { border: 1px solid #e2a8a8; border-left: 3.5px solid #c62828; border-radius: 3px; padding: 6px 11px; background: #fff7f7; color: #000; font-size: 13.2px; break-inside: avoid }

/* 【详细解析】区 */
.pp.exp { border-left: 3px solid #6b88a8; padding: 3px 2px 3px 11px; background: #fbfcfe; font-size: 13.5px; color: #000 }

/* 【讲解要点】虚线区：属于“知识点、思路”部分，用微软雅黑 */
.pp.k { border-top: 1px dashed #999; padding: 6px 2px 2px; font-family: "Microsoft YaHei", "微软雅黑", sans-serif; font-size: 13px; color: #000; break-inside: avoid }

/* 【举一反三 · 变式延伸】提示框 */
.pp.ext { border: 1px solid #c3dfd0; border-left: 3.5px solid #2e7d5b; border-radius: 3px; padding: 6px 11px; background: #f6fbf8; color: #000; font-size: 13.2px; break-inside: avoid }

.pp.tip { border-left: 3px solid #b8860b; padding: 3px 10px; background: #fffdf5; font-size: 13.2px; color: #000; break-inside: avoid }
.pp.box { border: 1px solid #bbb; padding: 6px 10px; border-radius: 3px; color: #000 }

.plab { font-family: "Microsoft YaHei", "微软雅黑", sans-serif; font-size: 13px; font-weight: 700; color: #000; margin-bottom: 3px; break-after: avoid }
h4 { font-family: "Microsoft YaHei", "微软雅黑", sans-serif; font-size: 13.5px; font-weight: 700; margin: 5px 0 2px; color: #000; break-after: avoid }

ul, ol { margin: 0; padding-left: 1.45em }
ul ul, ol ul, ol ol, ul ol { margin-top: 2px }
li + li { margin-top: 3px }
li.lab { list-style: none; margin-left: -1.45em; display: flex; gap: 8px; align-items: baseline; break-inside: avoid }
.tag { flex: 0 0 auto; font-family: "Microsoft YaHei", "微软雅黑", sans-serif; font-size: 11.8px; font-weight: 700; color: #000; border: 1.2px solid #000; border-radius: 3px; padding: 0 5px; position: relative; top: -1px; background: #fff; min-width: 48px; text-align: center }
.lt { flex: 1 1 auto }
/* 宋体没有真正的粗体，正文中的加粗强调改用微软雅黑粗体（宋体正文、黑体强调） */
b, strong { font-family: "Microsoft YaHei", "微软雅黑", sans-serif; font-weight: 700 }
pre b, code b { font-family: inherit }

code { font-family: Consolas, "SimSun", monospace; font-size: .91em; padding: 0 2px; background: #f2f4f7; border-radius: 2px; color: #000 }
.pp.a code { color: #000; background: #e8effa }
pre.code { font-family: Consolas, "SimSun", monospace; line-height: 1.4; margin: 2px 0; padding: 5px 0 5px 11px; border-left: 2.2px solid #b5bec8; background: #fafbfc; white-space: pre; overflow: hidden; color: #000; break-inside: avoid }
.pp.a pre.code { border-left-color: #8aa3cc; background: #f2f6fd }
.pp.exp pre.code { break-inside: auto }
.blank { font-weight: 700; color: #000; background: #fdecec; padding: 0 2px; border-radius: 2px }
mark { background: #fff2a8; color: #000; padding: 0 2px }

table { border-collapse: collapse; font-size: 12.6px; break-inside: avoid; font-family: "SimSun", "宋体", serif; color: #000; margin: 3px 0 }
table.longtbl { break-inside: auto }
table.longtbl thead { display: table-header-group }
table.longtbl tr { break-inside: avoid }
th, td { border: 1px solid #666; padding: 2px 7px; text-align: center; vertical-align: middle }
th { font-weight: 700; background: #eef2f6 }
.pp.a th { background: #e4ecf8 }
td.l, th.l { text-align: left }

.figwrap, .img { text-align: center; break-inside: avoid; margin: 4px 0 }
.fig text { font-family: "SimSun", "宋体", serif }
.img img, img.figimg { display: inline-block; max-width: 100% }
.cap { font-size: 11.8px; color: #000; margin-top: 2px }
__PYG__
"""

FIG_SVG = re.compile(r'(<div class="figwrap">\s*)(<svg\b.*?</svg>)', re.S)

# 按打印版心宽度（178mm）排版后，逐个把 .figwrap 下的 SVG 画到 4 倍分辨率画布上，
# 底色取所在容器的背景色（不留透明通道），文字统一黑色、宋体。
RASTER_JS = """<style>body { width: 178mm }</style><script>
window.addEventListener('load', async () => {
  const res = [];
  const bgOf = el => {
    for (let e = el; e; e = e.parentElement) {
      const c = getComputedStyle(e).backgroundColor;
      if (c && c !== 'transparent' && !/rgba\\(.*,\\s*0\\)$/.test(c)) return c;
    }
    return '#fff';
  };
  for (const s of document.querySelectorAll('.figwrap > svg')) {
    const r = s.getBoundingClientRect();
    const w = r.width, h = r.height, k = 4;
    const c = s.cloneNode(true);
    c.setAttribute('width', w);
    c.setAttribute('height', h);
    c.removeAttribute('style');
    const st = document.createElementNS('http://www.w3.org/2000/svg', 'style');
    st.textContent = 'svg{font-family:"SimSun","宋体",serif} text,tspan{fill:#000 !important}';
    c.insertBefore(st, c.firstChild);
    const xml = new XMLSerializer().serializeToString(c);
    try {
      const img = new Image();
      await new Promise((ok, bad) => { img.onload = ok; img.onerror = bad;
        img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(xml); });
      const cv = document.createElement('canvas');
      cv.width = Math.ceil(w * k); cv.height = Math.ceil(h * k);
      const g = cv.getContext('2d');
      g.fillStyle = bgOf(s.parentElement); g.fillRect(0, 0, cv.width, cv.height);
      g.drawImage(img, 0, 0, cv.width, cv.height);
      res.push({w: Math.round(w * 100) / 100, png: cv.toDataURL('image/png')});
    } catch (e) { res.push({w, png: 'ERR ' + e}); }
  }
  const p = document.createElement('pre');
  p.id = 'raster-report';
  p.textContent = JSON.stringify(res);
  document.body.appendChild(p);
});
</script>"""

LAYOUT_JS = """<script>
window.addEventListener('load', () => {
  const out = [];
  const W = document.body.getBoundingClientRect().right;
  document.querySelectorAll('.qcard, .cover').forEach((s, i) => {
    let right = 0, cut = [];
    const title = (s.querySelector('.qtitle, h1') || {textContent: '块' + (i + 1)}).textContent.trim();
    s.querySelectorAll('*').forEach(el => {
      const r = el.getBoundingClientRect();
      if (r.width === 0 && r.height === 0) return;
      right = Math.max(right, r.right - W);
      if (el.tagName === 'PRE' && el.scrollWidth > el.clientWidth + 1) {
        const first = el.textContent.split('\\n').find(l => l.trim().length > 0) || '';
        cut.push(first.slice(0, 32));
      }
    });
    out.push({title, right: Math.round(right), cut});
  });
  const p = document.createElement('pre');
  p.id = 'layout-report';
  p.textContent = JSON.stringify(out);
  document.body.appendChild(p);
});
</script>"""


def find_chrome() -> str:
    cands = [
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    ]
    pw = Path(os.environ.get("LOCALAPPDATA", "")) / "ms-playwright"
    cands += sorted(pw.glob("chromium-*/chrome-win*/chrome.exe"), reverse=True)
    for c in cands:
        if c.exists():
            return str(c)
    raise FileNotFoundError("找不到 Edge/Chromium")


def render_stars(n: int, small: bool = False) -> str:
    n = max(1, min(5, int(n)))
    cls = "stars sm" if small else "stars"
    return f'<span class="{cls}">' + ("★" * n) + f'<span class="star-empty">{"☆" * (5 - n)}</span></span>'


def render_rating_card(doc_meta: dict) -> str:
    if not any(k in doc_meta for k in ("综合含金量", "质量", "难度", "可参考性")):
        return ""

    def split_rating(val: str):
        parts = [x.strip() for x in val.split("|", 1)]
        match = re.search(r"[1-5]", parts[0])
        num = int(match.group(0)) if match else 4
        desc = parts[1] if len(parts) > 1 else ""
        return num, desc

    overall_n, overall_tag = split_rating(doc_meta.get("综合含金量", "4 | 重点参考卷"))
    metrics = [
        ("试题质量", doc_meta.get("质量", "")),
        ("整体难度", doc_meta.get("难度", "")),
        ("可参考性", doc_meta.get("可参考性", "")),
    ]
    cells = []
    for label, raw in metrics:
        if not raw:
            continue
        num, desc = split_rating(raw)
        cells.append(
            f'<div class="rating-cell">'
            f'<div class="rating-metric"><span class="rating-label">{label}</span>'
            f'<span class="rating-score">{render_stars(num, small=True)}</span></div>'
            f'<div class="rating-desc">{inline(desc)}</div></div>'
        )
    foot = ""
    if doc_meta.get("备考定位"):
        foot = f'<div class="rating-foot"><b>备考定位与刷题建议：</b>{inline(doc_meta["备考定位"])}</div>'

    return (
        f'<div class="rating-card">'
        f'<div class="rating-head">'
        f'<span class="rating-head-title">【本卷真题含金量评价】</span>'
        f'<div class="rating-overall">{render_stars(overall_n)}'
        f'<span class="rating-tag">{overall_n} 星' + (f' · {inline(overall_tag)}' if overall_tag else "") + '</span></div>'
        f'</div>'
        f'<div class="rating-grid">{"".join(cells)}</div>'
        f'{foot}</div>'
    )


def build_pdf(md_path: Path, pdf_path: Path) -> list[str]:
    md_path = md_path.resolve()
    pdf_path = pdf_path.resolve()
    pdf_path.parent.mkdir(parents=True, exist_ok=True)

    raw = md_path.read_text(encoding="utf-8-sig")
    doc_title, doc_meta, intro_lines, sections = parse_doc(raw)
    base = md_path.parent

    parts = []
    # 封面头
    kicker = doc_meta.get("眉题", "重庆邮电大学 802 数据结构历年真题详细解析")
    sub = doc_meta.get("副标题", "")
    parts.append(
        f'<div class="cover"><div class="kicker">{inline(kicker)}</div>'
        f'<h1>{inline(doc_title)}</h1>'
        + (f'<div class="sub">{inline(sub)}</div>' if sub else "")
        + "</div>"
    )
    rating_html = render_rating_card(doc_meta)
    if rating_html:
        parts.append(rating_html)
    intro_html = render_blocks(intro_lines, base).strip()
    if intro_html:
        parts.append(f'<div class="doc-intro">{intro_html}</div>')

    q_count = 0
    for sec in sections:
        if sec["title"]:
            parts.append(f'<h2 class="secth">{inline(sec["title"])}</h2>')
        sec_intro = render_blocks(sec["intro"], base).strip()
        if sec_intro:
            parts.append(f'<div class="sec-intro">{sec_intro}</div>')
        for it in sec["items"]:
            q_count += 1
            meta = it["meta"]
            badges = ""
            if meta.get("知识点"):
                badges += f'<span class="kp">{inline(meta["知识点"])}</span>'
            if meta.get("分值"):
                badges += f'<span class="kp">{inline(meta["分值"])}</span>'
            if meta.get("勘误"):
                badges += f'<span class="ebadge">{inline(meta["勘误"])}</span>'
            body_html = render_blocks(it["lines"], base)
            parts.append(
                f'<div class="qcard"><div class="qh"><span class="qtitle">{inline(it["head"])}</span>{badges}</div>'
                f"{body_html}</div>"
            )

    body = "".join(parts)
    body = re.sub(r'<pre class="code">(.*?)</pre>', lambda m: _resize_pre(m.group(0), m.group(1)), body, flags=re.S)
    css = CSS.replace("__PYG__", HtmlFormatter(style="bw").get_style_defs(".code"))
    doc = (
        f'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        f"<title>{html.escape(doc_title)}</title><style>{css}</style></head>"
        f"<body>{body}</body></html>"
    )

    html_path = pdf_path.with_suffix(".html")
    probe = html_path.with_name(html_path.stem + ".layout.html")
    raster_probe = html_path.with_name(html_path.stem + ".raster.html")
    warns = []

    prof = tempfile.mkdtemp(prefix="past_exam_pdf_")
    try:
        cmd_base = [find_chrome(), "--headless", "--disable-gpu", "--no-first-run", f"--user-data-dir={prof}"]
        # 所有示意图（树、堆、图、内联 SVG）先在浏览器里按版心实际尺寸栅格化为 4 倍 PNG 再嵌入，
        # 避免部分 PDF 阅读器 / 转换工具重绘矢量图时出现结点变形、文字丢失。
        n_fig = len(FIG_SVG.findall(doc))
        if n_fig:
            raster_probe.write_text(doc.replace("</body>", RASTER_JS + "</body>"), encoding="utf-8")
            rdom = subprocess.run(
                cmd_base + ["--window-size=794,1123", "--virtual-time-budget=60000", "--dump-dom", raster_probe.as_uri()],
                capture_output=True,
                timeout=180,
            ).stdout.decode("utf-8", "replace")
            rm = re.search(r'<pre id="raster-report">(.*?)</pre>', rdom, flags=re.S)
            imgs = json.loads(html.unescape(rm.group(1))) if rm else []
            if len(imgs) != n_fig or any(not x.get("png", "").startswith("data:image/png") for x in imgs):
                warns.append(f"示意图栅格化失败（{len(imgs)}/{n_fig}），仍为矢量图")
            else:
                it = iter(imgs)

                def to_img(m):
                    x = next(it)
                    return (
                        f'{m.group(1)}<img class="figimg" alt="" src="{x["png"]}" '
                        f'style="width:{x["w"]}px;height:auto">'
                    )

                doc = FIG_SVG.sub(to_img, doc)

        html_path.write_text(doc, encoding="utf-8")
        probe.write_text(doc.replace("</body>", LAYOUT_JS + "</body>"), encoding="utf-8")
        subprocess.run(
            cmd_base + ["--no-pdf-header-footer", f"--print-to-pdf={pdf_path}", html_path.as_uri()],
            check=True,
            capture_output=True,
            timeout=120,
        )
        dom = subprocess.run(
            cmd_base + ["--window-size=794,1123", "--dump-dom", probe.as_uri()],
            capture_output=True,
            timeout=120,
        ).stdout.decode("utf-8", "replace")
    finally:
        shutil.rmtree(prof, ignore_errors=True)
        probe.unlink(missing_ok=True)
        raster_probe.unlink(missing_ok=True)

    # 检查残留未解析的 Markdown / LaTeX / 转义标签符号
    plain_text = re.sub(r"<style.*?</style>|<script.*?</script>|<[^>]+>", "", doc, flags=re.S)
    if "**" in plain_text:
        warns.append("HTML 正文中残留未闭合的 ** 加粗符号，请排查")
    if ":::" in plain_text:
        warns.append("HTML 正文中残留未闭合的 ::: 容器标记，请排查")
    if "$$" in plain_text or "\\frac" in plain_text or "\\text{" in plain_text:
        warns.append("HTML 正文中残留未渲染的 LaTeX 符号（$$ / \\frac / \\text），请改为纯文本或 <sub>/<sup>")
    if "&lt;sub&gt;" in doc or "&lt;sup&gt;" in doc:
        warns.append("HTML 中存在被转义的 <sub>/<sup>（通常是写进了反引号代码内），请移出反引号")

    m = re.search(r'<pre id="layout-report">(.*?)</pre>', dom, flags=re.S)
    if not m:
        warns.append("版面测量失败（--dump-dom 未输出 layout-report）")
    else:
        for r in json.loads(html.unescape(m.group(1))):
            if r["right"] > 3:
                warns.append(f"【{r['title']}】内容超出版心右沿 {r['right']}px")
            for t in r["cut"]:
                warns.append(f"【{r['title']}】代码块被横向截断：{t}…")

    import fitz
    with fitz.open(str(pdf_path)) as pdf_doc:
        print(f"生成完成：A4 {pdf_doc.page_count} 页，共 {q_count} 题 -> {pdf_path}")
    return warns


if __name__ == "__main__":
    if isinstance(sys.stdout, TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) < 2:
        print("用法: python tools/build_past_exam_pdf.py <解析.md> [输出.pdf]")
        sys.exit(1)
    src = Path(sys.argv[1])
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else src.with_suffix(".pdf")
    ws = build_pdf(src, out)
    for w in ws:
        print("警告:", w)
    if not ws:
        print("版面与格式检查通过（0 警告）")
    else:
        sys.exit(2)
