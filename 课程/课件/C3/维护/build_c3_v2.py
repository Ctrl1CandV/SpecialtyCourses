# -*- coding: utf-8 -*-
"""build_c3_v2.py — Restrained academic/teaching PPTX renderer for C3 lessons.

Follows presentation-craft principles:
- Minimalist, calm, non-AI-card visual design cohesive with CQUPT green background.
- High legibility (>=16pt body, 28-30pt titles, crisp Consolas code, generous whitespace).
- Clean horizontal-rule tables, borderless white-canvas diagrams with auto U-routing.
- Deterministic beat-grouped native PowerPoint Appear click animations.

Usage:
    python 课程/课件/C3/维护/build_c3_v2.py C3-A-02 [C3-B-01 ...]
"""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.dml import MSO_LINE_DASH_STYLE
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml import parse_xml
from pptx.oxml.ns import nsdecls, qn
from pptx.util import Inches, Pt

ROOT = Path(__file__).resolve().parents[4]
BG_PATH = ROOT / "课程/素材/底图.jpg"

# Slide dimensions: 16:9 standard (12192000 x 6858000 EMU)
W = 13.333333
H = 7.5
MX = 0.70
CW = W - MX * 2  # 11.933 in
BODY_TOP = 2.02
BODY_BOT = 6.62
BODY_H = BODY_BOT - BODY_TOP  # 4.60 in

FONT_SANS = "Microsoft YaHei"
FONT_MONO = "Consolas"

# Restrained Academic Palette (1 controlled CQUPT green accent + calm ink/grays + sparing alert red)
PAL = {
    "ink": RGBColor(0x1A, 0x1F, 0x24),
    "body": RGBColor(0x2F, 0x37, 0x40),
    "muted": RGBColor(0x66, 0x70, 0x7A),
    "green": RGBColor(0x1D, 0x6A, 0x3A),
    "green_dark": RGBColor(0x16, 0x52, 0x2D),
    "green_mid": RGBColor(0x24, 0x7A, 0x44),
    "green_soft": RGBColor(0xF3, 0xF7, 0xF4),
    "green_head": RGBColor(0xEA, 0xF2, 0xEC),
    "green_border": RGBColor(0xC6, 0xD8, 0xCC),
    "teal": RGBColor(0x1D, 0x6A, 0x3A),
    "teal_soft": RGBColor(0xF5, 0xF8, 0xF6),
    "teal_border": RGBColor(0xD0, 0xDD, 0xD5),
    "red": RGBColor(0xB8, 0x32, 0x27),
    "red_soft": RGBColor(0xFC, 0xF4, 0xF3),
    "red_border": RGBColor(0xE8, 0xC5, 0xC2),
    "amber": RGBColor(0x9A, 0x5B, 0x13),
    "amber_soft": RGBColor(0xFB, 0xF8, 0xF1),
    "amber_border": RGBColor(0xE4, 0xD5, 0xB7),
    "slate": RGBColor(0x47, 0x54, 0x67),
    "slate_soft": RGBColor(0xF7, 0xF8, 0xFA),
    "slate_border": RGBColor(0xD9, 0xDF, 0xE6),
    "divider": RGBColor(0xDC, 0xE2, 0xE8),
    "white": RGBColor(0xFF, 0xFF, 0xFF),
    "code_bg": RGBColor(0xF6, 0xF8, 0xF9),
    "code_kw": RGBColor(0x16, 0x5E, 0x37),
    "code_type": RGBColor(0x1E, 0x4E, 0x8C),
    "code_str": RGBColor(0x9A, 0x5B, 0x13),
    "code_num": RGBColor(0x5B, 0x3C, 0x99),
    "code_cmt": RGBColor(0x6E, 0x77, 0x81),
}

STYLE_MAP = {
    "green": (PAL["green_soft"], PAL["green_border"], PAL["green"], PAL["green_head"]),
    "teal": (PAL["teal_soft"], PAL["teal_border"], PAL["green"], PAL["green_head"]),
    "red": (PAL["red_soft"], PAL["red_border"], PAL["red"], RGBColor(0xFA, 0xE6, 0xE4)),
    "amber": (PAL["amber_soft"], PAL["amber_border"], PAL["amber"], RGBColor(0xF7, 0xEC, 0xD8)),
    "slate": (PAL["slate_soft"], PAL["slate_border"], PAL["slate"], RGBColor(0xEA, 0xEE, 0xF2)),
}

CPP_KEYWORDS = {
    "if", "else", "for", "while", "do", "switch", "case", "break", "continue",
    "return", "sizeof", "struct", "typedef", "enum", "const", "static", "new", "delete",
}
CPP_TYPES = {
    "int", "bool", "void", "char", "long", "short", "unsigned", "signed", "double", "float",
    "size_t", "NULL", "nullptr", "true", "false", "malloc", "calloc", "free", "abort", "printf",
    "LNode", "LinkList", "BiTree", "BiTNode", "BTree", "Graph", "Arc", "State",
    "ORDER_OK", "REORDER", "CYCLE", "Queue", "SqStack", "SharedStack", "DStack", "Stack",
}


def load_yaml_via_node(yaml_path: Path) -> dict[str, Any]:
    script = (
        "const fs=require('fs'), yaml=require(process.argv[2]);"
        "process.stdout.write(JSON.stringify(yaml.load(fs.readFileSync(process.argv[1],'utf8'))));"
    )
    js_yaml = str(ROOT / "tools/node_modules/js-yaml")
    res = subprocess.run(
        ["node", "-e", script, str(yaml_path), js_yaml],
        capture_output=True, text=True, encoding="utf-8", check=True,
    )
    return json.loads(res.stdout)


def char_weight(s: str) -> float:
    w = 0.0
    for ch in s:
        if "\u2e80" <= ch <= "\uffff":
            w += 1.0
        elif ch in "il.,:;'|! ()[]":
            w += 0.34
        else:
            w += 0.56
    return w


def est_lines(text: str, width_in: float, pt: float) -> int:
    clean = re.sub(r"`([^`]+)`", r"\1", str(text))
    clean = re.sub(r"\*\*([^*]+)\*\*", r"\1", clean)
    chars_per_line = max(4.0, (width_in * 72.0) / (pt * 1.08))
    total = 0
    for seg in clean.split("\n"):
        total += max(1, math.ceil(char_weight(seg) / chars_per_line))
    return total


def set_font(run, size: float, color: RGBColor, bold: bool = False, italic: bool = False, face: str = FONT_SANS):
    run.font.name = face
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.italic = italic
    run.font.color.rgb = color
    rPr = run._r.get_or_add_rPr()
    rPr.set("lang", "zh-CN")
    for tag in ("a:ea", "a:cs"):
        el = rPr.find(qn(tag))
        if el is None:
            el = parse_xml(f'<{tag} {nsdecls("a")} typeface="{face}"/>')
            rPr.append(el)
        else:
            el.set("typeface", face)


def set_ea_linebreak(p):
    pPr = p._p.get_or_add_pPr()
    pPr.set("eaLnBrk", "1")
    pPr.set("hangingPunct", "1")
    pPr.set("latinLnBrk", "0")


def add_rich_runs(p, text: str, size: float, base_color: RGBColor, accent_color: RGBColor, base_bold: bool = False):
    """Parse **bold** (including **`code`**) and `code` tokens cleanly into native PPTX runs."""
    set_ea_linebreak(p)
    text = re.sub(r"\*\*([^*\n]+)\*\*([：:，。；、）])", r"**\1\2**", text)
    text = re.sub(r"`([^`\n]+)`([：:，。；、）])", r"`\1\2`", text)
    pattern = re.compile(r"(\*\*[^*\n]+\*\*|`[^`\n]+`)")
    pos = 0
    for m in pattern.finditer(text):
        if m.start() > pos:
            r = p.add_run()
            r.text = text[pos:m.start()]
            set_font(r, size, base_color, bold=base_bold, face=FONT_SANS)
        tok = m.group(0)
        if tok.startswith("**"):
            inner = tok[2:-2]
            sub_pat = re.compile(r"`([^`\n]+)`")
            spos = 0
            for sm in sub_pat.finditer(inner):
                if sm.start() > spos:
                    r = p.add_run()
                    r.text = inner[spos:sm.start()]
                    set_font(r, size, accent_color, bold=True, face=FONT_SANS)
                r = p.add_run()
                r.text = sm.group(1)
                set_font(r, max(12.0, size - 0.5), accent_color, bold=True, face=FONT_MONO)
                spos = sm.end()
            if spos < len(inner):
                r = p.add_run()
                r.text = inner[spos:]
                set_font(r, size, accent_color, bold=True, face=FONT_SANS)
        else:
            r = p.add_run()
            r.text = tok[1:-1]
            set_font(r, max(12.0, size - 0.5), PAL["green_dark"], bold=False, face=FONT_MONO)
        pos = m.end()
    if pos < len(text):
        r = p.add_run()
        r.text = text[pos:]
        set_font(r, size, base_color, bold=base_bold, face=FONT_SANS)


def add_cpp_runs(p, line: str, size: float):
    cmt_idx = line.find("//")
    code_part = line if cmt_idx < 0 else line[:cmt_idx]
    cmt_part = "" if cmt_idx < 0 else line[cmt_idx:]

    tok_re = re.compile(
        r'([①②③④⑤⑥⑦⑧⑨⑩]|\(\d+\)_{2,}|_{3,}|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|\b[A-Za-z_]\w*\b|\b\d+\b)'
    )
    pos = 0
    for m in tok_re.finditer(code_part):
        if m.start() > pos:
            r = p.add_run()
            r.text = code_part[pos:m.start()]
            set_font(r, size, PAL["ink"], face=FONT_MONO)
        tok = m.group(0)
        r = p.add_run()
        r.text = tok
        if "___" in tok or tok in "①②③④⑤⑥⑦⑧⑨⑩":
            set_font(r, size, PAL["red"], bold=True, face=FONT_MONO)
        elif tok[0] in ('"', "'"):
            set_font(r, size, PAL["code_str"], face=FONT_MONO)
        elif tok[0].isdigit():
            set_font(r, size, PAL["code_num"], face=FONT_MONO)
        elif tok in CPP_KEYWORDS:
            set_font(r, size, PAL["code_kw"], bold=True, face=FONT_MONO)
        elif tok in CPP_TYPES:
            set_font(r, size, PAL["code_type"], bold=True, face=FONT_MONO)
        else:
            set_font(r, size, PAL["ink"], face=FONT_MONO)
        pos = m.end()
    if pos < len(code_part):
        r = p.add_run()
        r.text = code_part[pos:]
        set_font(r, size, PAL["ink"], face=FONT_MONO)
    if cmt_part:
        r = p.add_run()
        r.text = cmt_part
        set_font(r, size, PAL["code_cmt"], italic=True, face=FONT_MONO)


def disable_shadow(shape):
    shape.shadow.inherit = False
    spPr = shape._element.spPr
    effectLst = spPr.find(qn("a:effectLst"))
    if effectLst is None:
        spPr.append(parse_xml(f'<a:effectLst {nsdecls("a")}/>'))
    style = shape._element.find(qn("p:style"))
    if style is not None:
        eff = style.find(qn("a:effectRef"))
        if eff is not None:
            eff.set("idx", "0")


def set_round_radius(shape, radius: float = 0.04):
    try:
        shape.adjustments[0] = radius
    except Exception:
        pass


def add_rect(slide, x, y, w, h, fill: RGBColor | None = None, line: RGBColor | None = None,
             line_w: float = 1.0, rounded: bool = False, radius: float = 0.04, name: str = "Box",
             dashed: bool = False):
    kind = MSO_SHAPE.ROUNDED_RECTANGLE if rounded else MSO_SHAPE.RECTANGLE
    sh = slide.shapes.add_shape(kind, Inches(x), Inches(y), Inches(w), Inches(h))
    sh.name = name
    if rounded:
        set_round_radius(sh, radius)
    if fill is None:
        sh.fill.background()
    else:
        sh.fill.solid()
        sh.fill.fore_color.rgb = fill
    if line is None:
        sh.line.fill.background()
    else:
        sh.line.color.rgb = line
        sh.line.width = Pt(line_w)
        if dashed:
            sh.line.dash_style = MSO_LINE_DASH_STYLE.DASH
    disable_shadow(sh)
    return sh


def add_textbox(slide, x, y, w, h, name: str = "Text"):
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tb.name = name
    tf = tb.text_frame
    tf.word_wrap = True
    tf.margin_left = Inches(0.02)
    tf.margin_right = Inches(0.02)
    tf.margin_top = Inches(0.02)
    tf.margin_bottom = Inches(0.02)
    return tb, tf


class BeatTracker:
    def __init__(self):
        self.groups: dict[int, list[int]] = {}

    def register(self, beat: int, *shapes):
        if beat <= 0:
            return
        bucket = self.groups.setdefault(beat, [])
        for sh in shapes:
            if sh is not None:
                bucket.append(sh.shape_id)


def render_bg_and_chrome(slide, page_no: int, total: int, kicker: str | None = None, title: str | None = None):
    bg = slide.shapes.add_picture(str(BG_PATH), Inches(0), Inches(0), width=Inches(W), height=Inches(H))
    bg.name = "Institutional background"

    # Quiet page number in bottom-right
    tb, tf = add_textbox(slide, W - 1.75, 6.72, 1.05, 0.28, name="Page number")
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.RIGHT
    r = p.add_run()
    r.text = f"{page_no} / {total}"
    set_font(r, 11.5, PAL["muted"], face=FONT_SANS)

    if kicker:
        # Plain academic section label (no noisy pill box)
        ktb, ktf = add_textbox(slide, MX, 0.94, CW, 0.30, name="Kicker")
        ktf.margin_left = Inches(0)
        ktf.margin_top = Inches(0)
        kp = ktf.paragraphs[0]
        kr = kp.add_run()
        kr.text = kicker
        set_font(kr, 13.5, PAL["green"], bold=True, face=FONT_SANS)

    if title:
        ttb, ttf = add_textbox(slide, MX, 1.26, CW, 0.56, name="Slide title")
        ttf.margin_left = Inches(0)
        ttf.margin_top = Inches(0)
        tp = ttf.paragraphs[0]
        set_ea_linebreak(tp)
        tr = tp.add_run()
        tr.text = title
        tsize = 28.0 if char_weight(title) <= 21 else (25.5 if char_weight(title) <= 25 else 23.0)
        set_font(tr, tsize, PAL["ink"], bold=True, face=FONT_SANS)

        # Single crisp academic hairline divider
        add_rect(slide, MX, 1.88, CW, 0.014, fill=PAL["divider"], name="Header rule")


def render_cover(slide, data: dict[str, Any], page_no: int, total: int):
    render_bg_and_chrome(slide, page_no, total)

    # Clean vertical line accent on left
    add_rect(slide, MX, 1.32, 0.055, 1.68, fill=PAL["green"], name="Cover accent")

    kicker = data.get("kicker", "重邮802 数据结构冲刺课程")
    ktb, ktf = add_textbox(slide, MX + 0.24, 1.30, CW - 0.3, 0.34, name="Cover kicker")
    ktf.margin_left = Inches(0)
    kp = ktf.paragraphs[0]
    kr = kp.add_run()
    kr.text = kicker
    set_font(kr, 15, PAL["green"], bold=True)

    ttb, ttf = add_textbox(slide, MX + 0.24, 1.68, CW - 0.3, 0.80, name="Slide title")
    ttf.margin_left = Inches(0)
    tp = ttf.paragraphs[0]
    tr = tp.add_run()
    tr.text = data["title"]
    set_font(tr, 38 if char_weight(data["title"]) <= 16 else 33, PAL["ink"], bold=True)

    if data.get("subtitle"):
        stb, stf = add_textbox(slide, MX + 0.24, 2.52, CW - 0.3, 0.46, name="Cover subtitle")
        stf.margin_left = Inches(0)
        sp = stf.paragraphs[0]
        sr = sp.add_run()
        sr.text = data["subtitle"]
        set_font(sr, 20, PAL["muted"], bold=False)

    # Restrained horizontal outline ("本节内容导览") — hairlines + clean typography, no heavy cards
    roadmap = data.get("roadmap", [])
    if roadmap:
        add_rect(slide, MX, 3.30, CW, 0.015, fill=PAL["divider"], name="Roadmap divider")
        ltb, ltf = add_textbox(slide, MX, 3.44, CW, 0.34, name="Roadmap label")
        ltf.margin_left = Inches(0)
        lp = ltf.paragraphs[0]
        lr = lp.add_run()
        lr.text = "本节内容导览"
        set_font(lr, 14.5, PAL["green"], bold=True)

        n = len(roadmap)
        gap = 0.42
        cw_col = (CW - gap * (n - 1)) / n
        col_y = 3.92
        for i, item in enumerate(roadmap):
            cx = MX + i * (cw_col + gap)
            add_rect(slide, cx, col_y, 0.42, 0.04, fill=PAL["green"], name=f"Roadmap mark {i+1}")

            ctb, ctf = add_textbox(slide, cx, col_y + 0.14, cw_col, 0.44, name=f"Roadmap title {i+1}")
            ctf.margin_left = Inches(0)
            cp = ctf.paragraphs[0]
            r0 = cp.add_run()
            r0.text = f"{item.get('tag', f'0{i+1}')}  "
            set_font(r0, 16, PAL["green"], bold=True, face=FONT_MONO)
            r1 = cp.add_run()
            r1.text = item["title"]
            set_font(r1, 18 if n <= 3 else 16.5, PAL["ink"], bold=True)

            dtb, dtf = add_textbox(slide, cx, col_y + 0.62, cw_col, 1.15, name=f"Roadmap desc {i+1}")
            dtf.margin_left = Inches(0)
            dp = dtf.paragraphs[0]
            dp.line_spacing = 1.32
            add_rich_runs(dp, item["desc"], 16.0, PAL["body"], PAL["ink"])

    if data.get("meta"):
        add_rect(slide, MX, 5.96, CW, 0.012, fill=PAL["divider"], name="Meta divider")
        mtb, mtf = add_textbox(slide, MX, 6.10, CW, 0.36, name="Cover meta")
        mtf.margin_left = Inches(0)
        mp = mtf.paragraphs[0]
        mr = mp.add_run()
        mr.text = data["meta"]
        set_font(mr, 14, PAL["muted"])


def render_section(slide, b: dict[str, Any], x: float, y: float, w: float, h: float, tracker: BeatTracker):
    """Restrained unboxed teaching block: clean heading + readable >=16pt bullets on white canvas."""
    beat = int(b.get("beat", 0))
    style = b.get("style", "green")
    _, _, ac_c, _ = STYLE_MAP.get(style, STYLE_MAP["green"])
    shapes = []
    cur_y = y

    if b.get("title"):
        hdr_size = float(b.get("title_size", 18.5))
        hdr_lines = est_lines(str(b["title"]), w, hdr_size)
        hdr_h = hdr_lines * (hdr_size / 72.0) * 1.30 + 0.08
        tb, tf = add_textbox(slide, x, cur_y, w, hdr_h, name="Section title")
        tf.margin_left = Inches(0)
        tf.margin_top = Inches(0)
        p = tf.paragraphs[0]
        p.line_spacing = 1.18
        add_rich_runs(p, str(b["title"]), hdr_size, ac_c if style != "slate" else PAL["ink"], ac_c, base_bold=True)
        shapes.append(tb)
        cur_y += hdr_h + 0.04
        if b.get("divider", False):
            div = add_rect(slide, x, cur_y, w, 0.012, fill=PAL["divider"], name="Section rule")
            shapes.append(div)
            cur_y += 0.10

    avail_h = max(0.3, y + h - cur_y)
    items = b.get("items")
    text = b.get("text")
    if items:
        size = float(b.get("font_size", 17.5))
        while size > 15.0:
            need = sum(est_lines(it, w - 0.24, size) * (size / 72.0) * 1.40 + 0.12 for it in items)
            if need <= avail_h + 0.06:
                break
            size -= 0.5
        tb, tf = add_textbox(slide, x, cur_y, w, avail_h, name="Section bullets")
        tf.margin_left = Inches(0)
        for idx, it in enumerate(items):
            p = tf.paragraphs[0] if idx == 0 else tf.add_paragraph()
            p.space_after = Pt(8 if size >= 16.5 else 5)
            p.line_spacing = 1.28
            rb = p.add_run()
            rb.text = "•  "
            set_font(rb, size, ac_c, bold=True)
            add_rich_runs(p, str(it), size, PAL["body"], ac_c)
        shapes.append(tb)
    elif text:
        size = float(b.get("font_size", 17.5))
        while size > 15.0:
            need = est_lines(text, w, size) * (size / 72.0) * 1.40
            if need <= avail_h + 0.06:
                break
            size -= 0.5
        tb, tf = add_textbox(slide, x, cur_y, w, avail_h, name="Section text")
        tf.margin_left = Inches(0)
        p = tf.paragraphs[0]
        p.line_spacing = 1.30
        add_rich_runs(p, str(text), size, PAL["body"], ac_c)
        shapes.append(tb)

    tracker.register(beat, *shapes)


def render_card(slide, b: dict[str, Any], x: float, y: float, w: float, h: float, tracker: BeatTracker):
    """Clean, understated note/card container (flat light tint + thin hairline accent, no heavy AI badge chrome)."""
    beat = int(b.get("beat", 0))
    style = b.get("style", "slate")
    bg_c, bd_c, ac_c, _ = STYLE_MAP.get(style, STYLE_MAP["slate"])
    shapes = []

    card = add_rect(slide, x, y, w, h, fill=bg_c, line=bd_c, line_w=0.8, rounded=False, name="Note box")
    bar = add_rect(slide, x, y, 0.045, h, fill=ac_c, name="Note accent")
    shapes.extend([card, bar])

    cur_y = y + 0.14
    inner_x = x + 0.22
    inner_w = w - 0.36

    if b.get("title"):
        full_hdr = (f"{b['badge']} · " if b.get("badge") else "") + str(b["title"])
        hdr_size = 16.5 if char_weight(full_hdr) <= 24 else 15.5
        hdr_lines = est_lines(full_hdr, inner_w, hdr_size)
        hdr_h = hdr_lines * (hdr_size / 72.0) * 1.32 + 0.08
        tb, tf = add_textbox(slide, inner_x, cur_y, inner_w, hdr_h, name="Note title")
        tf.margin_left = Inches(0)
        tf.margin_top = Inches(0)
        p = tf.paragraphs[0]
        p.line_spacing = 1.18
        if b.get("badge"):
            r0 = p.add_run()
            r0.text = f"{b['badge']} · "
            set_font(r0, hdr_size - 0.5, ac_c, bold=True)
        add_rich_runs(p, str(b["title"]), hdr_size, PAL["ink"], ac_c, base_bold=True)
        shapes.append(tb)
        cur_y += hdr_h + 0.04

    avail_h = max(0.3, y + h - cur_y - 0.10)
    items = b.get("items")
    text = b.get("text")
    if items:
        size = float(b.get("font_size", 16.5))
        while size > 13.5:
            need = sum(est_lines(it, inner_w - 0.20, size) * (size / 72.0) * 1.36 + 0.09 for it in items)
            if need <= avail_h + 0.06:
                break
            size -= 0.5
        tb, tf = add_textbox(slide, inner_x, cur_y, inner_w, avail_h, name="Note items")
        tf.margin_left = Inches(0)
        tf.margin_top = Inches(0.02)
        for idx, it in enumerate(items):
            p = tf.paragraphs[0] if idx == 0 else tf.add_paragraph()
            p.space_after = Pt(6 if size >= 15.5 else 4)
            p.line_spacing = 1.24
            rb = p.add_run()
            rb.text = "•  "
            set_font(rb, size, ac_c, bold=True)
            add_rich_runs(p, str(it), size, PAL["body"], ac_c)
        shapes.append(tb)
    elif text:
        size = float(b.get("font_size", 16.5))
        while size > 13.5:
            need = est_lines(text, inner_w, size) * (size / 72.0) * 1.36
            if need <= avail_h + 0.06:
                break
            size -= 0.5
        tb, tf = add_textbox(slide, inner_x, cur_y, inner_w, avail_h, name="Note text")
        tf.margin_left = Inches(0)
        p = tf.paragraphs[0]
        p.line_spacing = 1.26
        add_rich_runs(p, str(text), size, PAL["body"], ac_c)
        shapes.append(tb)

    tracker.register(beat, *shapes)


def render_code(slide, b: dict[str, Any], x: float, y: float, w: float, h: float, tracker: BeatTracker):
    """Restrained academic code block: light neutral canvas + thin left accent line, no dark chrome header."""
    beat = int(b.get("beat", 0))
    shapes = []
    lbl_h = 0.32 if b.get("title") else 0.0

    if lbl_h > 0:
        ltb, ltf = add_textbox(slide, x, y, w, lbl_h, name="Code label")
        ltf.margin_left = Inches(0)
        ltf.margin_top = Inches(0)
        lp = ltf.paragraphs[0]
        lr = lp.add_run()
        lr.text = b["title"]
        set_font(lr, 14, PAL["green"], bold=True, face=FONT_SANS)
        if b.get("tag"):
            r2 = lp.add_run()
            r2.text = f"   ({b['tag']})"
            set_font(r2, 12.5, PAL["muted"], face=FONT_MONO)
        shapes.append(ltb)

    box_y = y + lbl_h + (0.04 if lbl_h > 0 else 0.0)
    box_h = max(0.8, h - lbl_h - (0.04 if lbl_h > 0 else 0.0))

    box = add_rect(slide, x, box_y, w, box_h, fill=PAL["code_bg"], line=PAL["slate_border"],
                   line_w=0.8, rounded=False, name="Code box")
    bar = add_rect(slide, x, box_y, 0.045, box_h, fill=PAL["green"], name="Code bar")
    shapes.extend([box, bar])

    code_lines = b["text"].strip("\n").split("\n")
    n_lines = len(code_lines)
    ln_prefix_chars = 4 if b.get("line_numbers", True) else 0
    max_len = max((len(l) + ln_prefix_chars for l in code_lines), default=1)
    avail_h = box_h - 0.24
    avail_w = w - 0.34

    lsp = 1.08 if n_lines >= 20 else 1.18
    pitch = 1.48 if n_lines >= 20 else 1.60
    size_h = (avail_h * 72.0) / max(1, n_lines * pitch)
    size_w = (avail_w * 72.0) / max(1, max_len * 0.60)
    size = min(17.0, size_h, size_w)
    size = max(10.0, math.floor(size * 2) / 2.0)

    hl_set = set(b.get("highlight_lines", []))

    tb, tf = add_textbox(slide, x + 0.16, box_y + 0.10, w - 0.26, avail_h + 0.06, name="Code text")
    tf.word_wrap = False
    tf.margin_left = Inches(0.02)
    tf.margin_top = Inches(0.02)
    tf.margin_bottom = Inches(0.02)

    for idx, line in enumerate(code_lines, 1):
        p = tf.paragraphs[0] if idx == 1 else tf.add_paragraph()
        p.line_spacing = lsp
        p.space_after = Pt(0)
        p.space_before = Pt(0)
        if b.get("line_numbers", True):
            rn = p.add_run()
            prefix = "▸" if idx in hl_set else " "
            rn.text = f"{idx:2d}{prefix} "
            set_font(rn, max(10.0, size - 1.0), PAL["red"] if idx in hl_set else PAL["muted"],
                     bold=(idx in hl_set), face=FONT_MONO)
        add_cpp_runs(p, line, size)

    shapes.append(tb)
    tracker.register(beat, *shapes)


def render_table(slide, b: dict[str, Any], x: float, y: float, w: float, h: float, tracker: BeatTracker):
    """Academic horizontal-rule table: calm light-sage header, hairline row rules, >=16pt legible text."""
    beat = int(b.get("beat", 0))
    head = b["head"]
    rows = b["rows"]
    all_rows = [head] + rows
    nr, nc = len(all_rows), len(head)
    hl_rows = set(b.get("highlight_rows", []))
    err_rows = set(b.get("error_rows", []))

    if b.get("col_ratios"):
        ratios = b["col_ratios"]
        total_r = sum(ratios)
        col_ws = [w * (r / total_r) for r in ratios]
    else:
        weights = [max(4.5, max(min(26.0, char_weight(str(r[c]))) for r in all_rows)) for c in range(nc)]
        tot_w = sum(weights)
        col_ws = [w * (cw / tot_w) for cw in weights]

    size = float(b.get("font_size", 16.5))
    while size > 13.0:
        need = sum(
            max(est_lines(str(r[c]), col_ws[c] - 0.18, size) for c in range(nc)) * (size / 72.0) * 1.38 + 0.18
            for r in all_rows
        )
        if need <= h + 0.05:
            break
        size -= 0.5

    row_hs = []
    for r in all_rows:
        ml = max(est_lines(str(r[c]), col_ws[c] - 0.18, size) for c in range(nc))
        row_hs.append(ml * (size / 72.0) * 1.38 + 0.18)
    tot_h = sum(row_hs)
    scale = min(1.0, h / tot_h) if tot_h > 0 else 1.0
    row_hs = [rh * scale for rh in row_hs]

    tbl_shape = slide.shapes.add_table(nr, nc, Inches(x), Inches(y), Inches(w), Inches(sum(row_hs)))
    tbl_shape.name = "Data table"
    tbl = tbl_shape.table
    for c, cw in enumerate(col_ws):
        tbl.columns[c].width = Inches(cw)
    for r_idx, rh in enumerate(row_hs):
        tbl.rows[r_idx].height = Inches(rh)

    for r_idx, r_vals in enumerate(all_rows):
        for c_idx, val in enumerate(r_vals):
            cell = tbl.cell(r_idx, c_idx)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.margin_left = Inches(0.11)
            cell.margin_right = Inches(0.11)
            cell.margin_top = Inches(0.05)
            cell.margin_bottom = Inches(0.05)
            cell.fill.solid()
            if r_idx == 0:
                cell.fill.fore_color.rgb = PAL["green_head"]
            elif r_idx in err_rows:
                cell.fill.fore_color.rgb = PAL["red_soft"]
            elif r_idx in hl_rows:
                cell.fill.fore_color.rgb = PAL["green_soft"]
            else:
                cell.fill.fore_color.rgb = PAL["white"]

            # Clean academic horizontal rules only (no vertical cage bars)
            tcPr = cell._tc.get_or_add_tcPr()
            for side in ("lnL", "lnR", "lnT", "lnB"):
                for old in tcPr.findall(qn(f"a:{side}")):
                    tcPr.remove(old)
                if side in ("lnL", "lnR"):
                    tcPr.append(parse_xml(f'<a:{side} {nsdecls("a")}><a:noFill/></a:{side}>'))
                elif side == "lnT":
                    if r_idx == 0:
                        tcPr.append(parse_xml(
                            f'<a:lnT {nsdecls("a")} w="19050"><a:solidFill><a:srgbClr val="1D6A3A"/></a:solidFill></a:lnT>'
                        ))
                    else:
                        tcPr.append(parse_xml(f'<a:lnT {nsdecls("a")}><a:noFill/></a:lnT>'))
                else:  # lnB
                    if r_idx == 0:
                        clr, w_emu = "1D6A3A", "15875"
                    elif r_idx == nr - 1:
                        clr, w_emu = "475467", "15875"
                    else:
                        clr, w_emu = "DCE2E8", "9525"
                    tcPr.append(parse_xml(
                        f'<a:lnB {nsdecls("a")} w="{w_emu}"><a:solidFill><a:srgbClr val="{clr}"/></a:solidFill></a:lnB>'
                    ))

            p = cell.text_frame.paragraphs[0]
            p.line_spacing = 1.15
            set_ea_linebreak(p)
            if r_idx == 0:
                run = p.add_run()
                run.text = str(val)
                set_font(run, size, PAL["green_dark"], bold=True)
            else:
                base_c = PAL["red"] if r_idx in err_rows else PAL["ink"]
                acc_c = PAL["red"] if r_idx in err_rows else PAL["green"]
                add_rich_runs(p, str(val), size, base_c, acc_c, base_bold=(c_idx == 0 and b.get("bold_col0", False)))

    tracker.register(beat, tbl_shape)


def add_arrow_connector(slide, x1, y1, x2, y2, color: RGBColor, width_pt: float = 1.7, directed: bool = True, dashed: bool = False):
    conn = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2))
    conn.line.color.rgb = color
    conn.line.width = Pt(width_pt)
    if dashed:
        conn.line.dash_style = MSO_LINE_DASH_STYLE.DASH
    if directed:
        ln = conn.line._get_or_add_ln()
        ln.append(parse_xml(f'<a:tailEnd {nsdecls("a")} type="triangle" w="med" len="med"/>'))
    disable_shadow(conn)
    return conn


def render_diagram(slide, b: dict[str, Any], x: float, y: float, w: float, h: float, tracker: BeatTracker):
    """Clean borderless diagram directly on white canvas (no heavy box frame)."""
    beat = int(b.get("beat", 0))
    shapes = []

    pad_x = min(0.70, w * 0.07)
    pad_top = 0.36 if b.get("title") else 0.18
    pad_bot = 0.42 if b.get("caption") else 0.18
    area_w = max(1.0, w - pad_x * 2)
    area_h = max(0.8, h - pad_top - pad_bot)

    if b.get("title"):
        ttb, ttf = add_textbox(slide, x, y, w, 0.32, name="Diagram title")
        ttf.margin_left = Inches(0)
        tp = ttf.paragraphs[0]
        tr = tp.add_run()
        tr.text = b["title"]
        set_font(tr, 15, PAL["green"], bold=True)
        shapes.append(ttb)

    def get_pos(item):
        return (x + pad_x + (item["x"] / 100.0) * area_w, y + pad_top + (item["y"] / 100.0) * area_h)

    nodes_list = b.get("nodes", [])
    min_dx = 999.0
    for i in range(len(nodes_list)):
        for j in range(i + 1, len(nodes_list)):
            if abs(nodes_list[i]["y"] - nodes_list[j]["y"]) < 14:
                dx = abs(nodes_list[i]["x"] - nodes_list[j]["x"]) / 100.0 * area_w
                if dx > 0.05:
                    min_dx = min(min_dx, dx)
    max_row_nw = max(0.62, min_dx - 0.12) if min_dx < 900 else 2.40

    node_boxes = {}
    for n in nodes_list:
        px, py = get_pos(n)
        label = str(n["text"])
        shape_kind = n.get("shape", "rect")
        hl = n.get("highlight", False)
        is_ellipse = shape_kind == "ellipse"
        if is_ellipse:
            nw = min(max_row_nw, max(0.60, char_weight(label) * 0.23 + 0.28))
            nh = min(0.60, nw if len(label) <= 2 else 0.56)
        else:
            nw = min(max_row_nw, min(2.40, max(0.90, char_weight(label) * 0.23 + 0.34)))
            nh = 0.58

        if hl is True or hl == "green":
            fc, lc, tc = PAL["green"], PAL["green_dark"], PAL["white"]
        elif hl == "red":
            fc, lc, tc = PAL["red_soft"], PAL["red"], PAL["red"]
        elif hl == "amber":
            fc, lc, tc = PAL["amber_soft"], PAL["amber"], PAL["amber"]
        elif hl == "muted":
            fc, lc, tc = PAL["slate_soft"], PAL["muted"], PAL["muted"]
        else:
            fc, lc, tc = PAL["white"], PAL["slate"], PAL["ink"]

        if is_ellipse:
            sh = slide.shapes.add_shape(MSO_SHAPE.OVAL, Inches(px - nw / 2), Inches(py - nh / 2), Inches(nw), Inches(nh))
            sh.name = f"Diagram node {n['id']}"
            sh.fill.solid(); sh.fill.fore_color.rgb = fc
            sh.line.color.rgb = lc; sh.line.width = Pt(1.6)
            disable_shadow(sh)
        else:
            sh = add_rect(slide, px - nw / 2, py - nh / 2, nw, nh, fill=fc, line=lc, line_w=1.6,
                          rounded=(shape_kind == "round"), radius=0.14, name=f"Diagram node {n['id']}",
                          dashed=(hl == "muted"))

        tf = sh.text_frame
        tf.word_wrap = False
        tf.vertical_anchor = MSO_ANCHOR.MIDDLE
        tf.margin_left = Inches(0.03); tf.margin_right = Inches(0.03)
        tf.margin_top = Inches(0.02); tf.margin_bottom = Inches(0.02)
        p = tf.paragraphs[0]
        p.alignment = PP_ALIGN.CENTER
        r = p.add_run()
        r.text = label
        fsize = 15.5 if char_weight(label) <= 6 else 13.5
        set_font(r, fsize, tc, bold=bool(hl and hl != "muted"))

        shapes.append(sh)
        node_boxes[n["id"]] = (px, py, nw, nh)

    up_rails = 0
    dn_rails = 0
    for e in b.get("edges", []):
        ax, ay, aw, ah = node_boxes[e["from"]]
        bx, by, bw, bh = node_boxes[e["to"]]
        dx, dy = bx - ax, by - ay
        ehl = e.get("highlight", False)
        ec = PAL["red"] if (ehl is True or ehl == "red") else (PAL["green"] if ehl == "green" else PAL["muted"])
        w_pt = 2.0 if ehl else 1.6
        directed = e.get("directed", True) is not False
        dashed = bool(e.get("dashed", False))

        blocked = False
        if abs(dy) < 0.30:
            xlo, xhi = min(ax, bx), max(ax, bx)
            for nid, (cx, cy, _, _) in node_boxes.items():
                if nid not in (e["from"], e["to"]) and abs(cy - ay) < 0.45 and xlo + 0.1 < cx < xhi - 0.1:
                    blocked = True
                    break

        if blocked:
            go_down = (e.get("arc") == "down") or (e.get("arc") != "up" and dx < 0)
            if go_down:
                dn_rails += 1
                sy = ay + ah / 2.0 + 0.02
                ty = by + bh / 2.0 + 0.02
                ry = min(y + h - 0.24, max(sy, ty) + 0.24 + (dn_rails - 1) * 0.18)
            else:
                up_rails += 1
                sy = ay - ah / 2.0 - 0.02
                ty = by - bh / 2.0 - 0.02
                ry = max(y + 0.36, min(sy, ty) - 0.24 - (up_rails - 1) * 0.18)
            c1 = add_arrow_connector(slide, ax, sy, ax, ry, color=ec, width_pt=w_pt, directed=False, dashed=dashed)
            c2 = add_arrow_connector(slide, ax, ry, bx, ry, color=ec, width_pt=w_pt, directed=False, dashed=dashed)
            c3 = add_arrow_connector(slide, bx, ry, bx, ty, color=ec, width_pt=w_pt, directed=directed, dashed=dashed)
            shapes.extend([c1, c2, c3])
            if e.get("label"):
                lw = max(0.70, char_weight(str(e["label"])) * 0.20 + 0.22)
                lx = (ax + bx) / 2.0 - lw / 2.0
                ly = ry - 0.14
                lbox = add_rect(slide, lx, ly, lw, 0.28, fill=PAL["white"], line=None, name="Edge label")
                ltf = lbox.text_frame; ltf.vertical_anchor = MSO_ANCHOR.MIDDLE
                lp = ltf.paragraphs[0]; lp.alignment = PP_ALIGN.CENTER
                lr = lp.add_run(); lr.text = str(e["label"])
                set_font(lr, 12.5, ec if ehl else PAL["green"], bold=True)
                shapes.append(lbox)
            continue

        dist = math.hypot(dx, dy) or 1.0
        ux, uy = dx / dist, dy / dist

        def clip_dist(w_box, h_box, vx, vy):
            tx = (w_box / 2.0 + 0.03) / abs(vx) if abs(vx) > 1e-6 else 1e9
            ty = (h_box / 2.0 + 0.03) / abs(vy) if abs(vy) > 1e-6 else 1e9
            return min(tx, ty)

        d1 = clip_dist(aw, ah, ux, uy)
        d2 = clip_dist(bw, bh, -ux, -uy)
        x1, y1 = ax + ux * d1, ay + uy * d1
        x2, y2 = bx - ux * d2, by - uy * d2

        conn = add_arrow_connector(slide, x1, y1, x2, y2, color=ec, width_pt=w_pt, directed=directed, dashed=dashed)
        shapes.append(conn)

        if e.get("label"):
            mx, my = (x1 + x2) / 2.0, (y1 + y2) / 2.0
            lw = max(0.60, char_weight(str(e["label"])) * 0.20 + 0.20)
            vertical = abs(dx) < abs(dy) * 0.7
            lx = mx + (0.08 if vertical else -lw / 2.0)
            ly = my - (0.14 if vertical else 0.32)
            lbox = add_rect(slide, lx, ly, lw, 0.28, fill=PAL["white"], line=None, name="Edge label")
            ltf = lbox.text_frame; ltf.vertical_anchor = MSO_ANCHOR.MIDDLE
            lp = ltf.paragraphs[0]; lp.alignment = PP_ALIGN.CENTER
            lr = lp.add_run(); lr.text = str(e["label"])
            set_font(lr, 12.5, ec if ehl else PAL["green"], bold=True)
            shapes.append(lbox)

    # Clean direct text labels (no floating rounded pills)
    for l in b.get("labels", []):
        px, py = get_pos(l)
        txt = str(l["text"])
        lw = min(w - 0.20, max(1.0, char_weight(txt) * 0.22 + 0.24))
        lx = max(x + 0.08, min(x + w - lw - 0.08, px - lw / 2.0))
        ly = max(y + 0.04, min(y + h - 0.34, py - 0.16))
        lstyle = l.get("style", "green")
        _, _, lac, _ = STYLE_MAP.get(lstyle, STYLE_MAP["green"])
        ltb, ltf = add_textbox(slide, lx, ly, lw, 0.34, name="Diagram label")
        lp = ltf.paragraphs[0]; lp.alignment = PP_ALIGN.CENTER
        lr = lp.add_run(); lr.text = txt
        set_font(lr, 14.5, lac, bold=True)
        shapes.append(ltb)

    if b.get("caption"):
        ctb, ctf = add_textbox(slide, x, y + h - 0.34, w, 0.30, name="Diagram caption")
        cp = ctf.paragraphs[0]
        cp.alignment = PP_ALIGN.CENTER
        cr = cp.add_run()
        cr.text = str(b["caption"])
        set_font(cr, 14, PAL["muted"])
        shapes.append(ctb)

    tracker.register(beat, *shapes)


def render_banner(slide, b: dict[str, Any], x: float, y: float, w: float, h: float, tracker: BeatTracker):
    """Understated horizontal callout strip (light neutral tint + thin 2pt left line, >=16pt text)."""
    beat = int(b.get("beat", 0))
    style = b.get("style", "green")
    bg_c, _, ac_c, _ = STYLE_MAP.get(style, STYLE_MAP["green"])
    box = add_rect(slide, x, y, w, h, fill=bg_c, line=None, name="Callout bg")
    bar = add_rect(slide, x, y, 0.05, h, fill=ac_c, name="Callout bar")
    tb, tf = add_textbox(slide, x + 0.22, y + 0.04, w - 0.34, h - 0.08, name="Callout text")
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    p = tf.paragraphs[0]
    p.line_spacing = 1.18
    if b.get("badge"):
        r0 = p.add_run()
        r0.text = f"{b['badge']}："
        set_font(r0, 16, ac_c, bold=True)
    add_rich_runs(p, str(b["text"]), 16, PAL["ink"], ac_c)
    tracker.register(beat, box, bar, tb)


def render_bullets(slide, b: dict[str, Any], x: float, y: float, w: float, h: float, tracker: BeatTracker):
    beat = int(b.get("beat", 0))
    items = b["items"]
    size = float(b.get("font_size", 18.0))
    while size > 15.0:
        need = sum(est_lines(it, w - 0.28, size) * (size / 72.0) * 1.42 + 0.12 for it in items)
        if need <= h + 0.06:
            break
        size -= 0.5
    tb, tf = add_textbox(slide, x, y, w, h, name="Bullets")
    tf.margin_left = Inches(0)
    for idx, it in enumerate(items):
        p = tf.paragraphs[0] if idx == 0 else tf.add_paragraph()
        p.space_after = Pt(10 if size >= 17.0 else 6)
        p.line_spacing = 1.30
        rb = p.add_run()
        rb.text = "•  "
        set_font(rb, size, PAL["green"], bold=True)
        add_rich_runs(p, str(it), size, PAL["body"], PAL["green"])
    tracker.register(beat, tb)


def render_block_in_zone(slide, b: dict[str, Any], x: float, y: float, w: float, h: float, tracker: BeatTracker):
    t = b["type"]
    if t == "section":
        render_section(slide, b, x, y, w, h, tracker)
    elif t == "card":
        render_card(slide, b, x, y, w, h, tracker)
    elif t == "code":
        render_code(slide, b, x, y, w, h, tracker)
    elif t == "table":
        render_table(slide, b, x, y, w, h, tracker)
    elif t == "diagram":
        render_diagram(slide, b, x, y, w, h, tracker)
    elif t == "banner":
        render_banner(slide, b, x, y, w, h, tracker)
    elif t == "bullets":
        render_bullets(slide, b, x, y, w, h, tracker)
    elif t == "cards_row":
        cards = b["cards"]
        gap = 0.34
        cw_each = (w - gap * (len(cards) - 1)) / len(cards)
        for idx, c in enumerate(cards):
            c_copy = dict(c)
            if "beat" not in c_copy and "beat" in b:
                c_copy["beat"] = b["beat"]
            if c_copy.get("plain", False):
                render_section(slide, c_copy, x + idx * (cw_each + gap), y, cw_each, h, tracker)
            else:
                render_card(slide, c_copy, x + idx * (cw_each + gap), y, cw_each, h, tracker)
    elif t == "split":
        ratios = b.get("ratios", [0.54, 0.46])
        gap = 0.36
        tot = sum(ratios)
        lw = (w - gap) * (ratios[0] / tot)
        rw = (w - gap) * (ratios[1] / tot)
        render_zone(slide, b["left"], x, y, lw, h, tracker)
        render_zone(slide, b["right"], x + lw + gap, y, rw, h, tracker)
    else:
        raise ValueError(f"Unsupported block type: {t}")


def default_block_weight(b: dict[str, Any]) -> float:
    if "h" in b:
        return float(b["h"])
    t = b["type"]
    if t == "banner":
        return 0.72
    if t == "diagram":
        return 2.40
    if t == "table":
        return min(3.6, 0.60 + len(b.get("rows", [])) * 0.48)
    if t == "code":
        return min(4.3, 0.60 + len(b["text"].strip("\n").split("\n")) * 0.27)
    if t in ("card", "section"):
        items = b.get("items", [])
        if items:
            return min(3.6, 0.70 + len(items) * 0.50)
        return 1.35
    if t in ("split", "cards_row"):
        return 3.8
    return 1.8


def render_zone(slide, blocks: list[dict[str, Any]], x: float, y: float, w: float, h: float, tracker: BeatTracker):
    if not blocks:
        return
    gap = 0.20
    avail = h - gap * (len(blocks) - 1)
    fixed_idx = {}
    for i, b in enumerate(blocks):
        if "h" in b:
            fixed_idx[i] = float(b["h"])
        elif b["type"] == "banner":
            lines_n = est_lines(b.get("text", ""), w - 0.6, 16)
            fixed_idx[i] = 0.62 if lines_n <= 1 else 0.90
    fixed_sum = sum(fixed_idx.values())
    flex_indices = [i for i in range(len(blocks)) if i not in fixed_idx]
    rem = max(0.5, avail - fixed_sum)
    flex_weights = [default_block_weight(blocks[i]) for i in flex_indices]
    fw_sum = sum(flex_weights) or 1.0

    heights = []
    for i in range(len(blocks)):
        if i in fixed_idx:
            heights.append(fixed_idx[i])
        else:
            heights.append(rem * (default_block_weight(blocks[i]) / fw_sum))

    cur_y = y
    for b, bh in zip(blocks, heights):
        render_block_in_zone(slide, b, x, cur_y, w, bh, tracker)
        cur_y += bh + gap


def build_timing_xml(groups: dict[int, list[int]]) -> str:
    EFFECT = (
        '<p:par><p:cTn id="{cid}" presetID="1" presetClass="entr" presetSubtype="0" '
        'fill="hold" grpId="0" nodeType="{node}"><p:stCondLst><p:cond delay="0"/>'
        '</p:stCondLst><p:childTnLst><p:set><p:cBhvr><p:cTn id="{sid}" dur="1" fill="hold">'
        '<p:stCondLst><p:cond delay="0"/></p:stCondLst></p:cTn><p:tgtEl>'
        '<p:spTgt spid="{spid}"/></p:tgtEl>'
        '<p:attrNameLst><p:attrName>style.visibility</p:attrName></p:attrNameLst>'
        '</p:cBhvr><p:to><p:strVal val="visible"/></p:to></p:set></p:childTnLst>'
        '</p:cTn></p:par>'
    )
    GROUP = (
        '<p:par><p:cTn id="{gid}" fill="hold"><p:stCondLst><p:cond delay="indefinite"/>'
        '</p:stCondLst><p:childTnLst><p:par><p:cTn id="{hid}" fill="hold">'
        '<p:stCondLst><p:cond delay="0"/></p:stCondLst><p:childTnLst>{effects}'
        '</p:childTnLst></p:cTn></p:par></p:childTnLst></p:cTn></p:par>'
    )
    nid = 2
    def nxt():
        nonlocal nid
        nid += 1
        return nid

    g_xmls, blds = [], []
    for beat in sorted(groups):
        spids = groups[beat]
        if not spids:
            continue
        effs = []
        for idx, spid in enumerate(spids):
            node = "clickEffect" if idx == 0 else "withEffect"
            effs.append(EFFECT.format(cid=nxt(), sid=nxt(), node=node, spid=spid))
            blds.append(f'<p:bldP spid="{spid}" grpId="0"/>')
        g_xmls.append(GROUP.format(gid=nxt(), hid=nxt(), effects="".join(effs)))

    bld_xml = f"<p:bldLst>{''.join(blds)}</p:bldLst>" if blds else ""
    return (
        '<p:timing><p:tnLst><p:par><p:cTn id="1" dur="indefinite" restart="never" '
        'nodeType="tmRoot"><p:childTnLst><p:seq concurrent="1" nextAc="seek">'
        '<p:cTn id="2" dur="indefinite" nodeType="mainSeq"><p:childTnLst>%s'
        '</p:childTnLst></p:cTn><p:prevCondLst><p:cond evt="onPrev" delay="0">'
        '<p:tgtEl><p:sldTgt/></p:tgtEl></p:cond></p:prevCondLst><p:nextCondLst>'
        '<p:cond evt="onNext" delay="0"><p:tgtEl><p:sldTgt/></p:tgtEl></p:cond>'
        '</p:nextCondLst></p:seq></p:childTnLst></p:cTn></p:par></p:tnLst>%s</p:timing>'
        % ("".join(g_xmls), bld_xml)
    )


def inject_animations(pptx_path: Path, slide_beats: dict[int, dict[int, list[int]]]):
    tmp = pptx_path.with_suffix(".pptx.tmp")
    with zipfile.ZipFile(pptx_path, "r") as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            m = re.fullmatch(r"ppt/slides/slide(\d+)\.xml", item.filename)
            if m:
                snum = int(m.group(1))
                groups = slide_beats.get(snum)
                if groups:
                    xml = data.decode("utf-8")
                    xml = re.sub(r"<p:timing>.*?</p:timing>", "", xml, flags=re.S)
                    xml = xml.replace("</p:sld>", build_timing_xml(groups) + "</p:sld>")
                    data = xml.encode("utf-8")
            zout.writestr(item, data)
    os.replace(tmp, pptx_path)


def describe_block_md(b: dict[str, Any]) -> str:
    t = b["type"]
    if t == "bullets":
        return "\n".join(f"- {it}" for it in b["items"])
    if t in ("card", "section"):
        hdr = f"**{b.get('title', '')}**" if b.get("title") else ""
        if b.get("items"):
            body = "\n".join(f"- {it}" for it in b["items"])
        else:
            body = str(b.get("text", ""))
        return f"{hdr}\n{body}".strip()
    if t == "cards_row":
        return "\n\n".join(describe_block_md(dict(type="card", **c)) for c in b["cards"])
    if t == "split":
        return "\n\n".join([describe_block_md(x) for x in b["left"]] + [describe_block_md(x) for x in b["right"]])
    if t == "code":
        return f"```cpp\n{b['text'].strip()}\n```"
    if t == "table":
        row = lambda vals: "| " + " | ".join(str(v).replace("|", "\\|").replace("\n", "<br>") for v in vals) + " |"
        return "\n".join([row(b["head"]), row(["---"] * len(b["head"]))] + [row(r) for r in b["rows"]])
    if t == "diagram":
        nodes = "、".join(n["text"] for n in b.get("nodes", []))
        cap = b.get("caption", "")
        return f"- 示意图结点：{nodes}" + (f"\n- 图注：{cap}" if cap else "")
    if t == "banner":
        return f"> {b.get('badge', '')} {b.get('text', '')}".strip()
    return str(b)


def write_deepseek_input(lesson_dir: Path, deck: dict[str, Any]):
    meta = deck["meta"]
    prep = (lesson_dir / "备课资料.md").read_text(encoding="utf-8-sig")
    shared = ROOT / "课程/DeepSeek讲稿生成"
    prompt = (shared / "C3逐页讲稿提示词.md").read_text(encoding="utf-8-sig")
    voice = (shared / "主讲风格参考.md").read_text(encoding="utf-8-sig")
    nest = lambda s: re.sub(r"^(#{1,5})(?= )", r"\1#", s.strip(), flags=re.M)

    mins = meta["page_minutes"]
    pages_md = []
    for idx, sl in enumerate(deck["slides"]):
        tstr = "参考页，不口播" if mins[idx] == 0 else f"约{mins[idx]}分钟"
        if sl["type"] == "cover":
            lines = [f"- {sl.get(k)}" for k in ("kicker", "title", "subtitle", "meta") if sl.get(k)]
            for r in sl.get("roadmap", []):
                lines.append(f"- 导览：{r['title']} — {r['desc']}")
            content = "\n".join(lines)
        else:
            parts = [f"页眉：{sl.get('kicker', meta['stage'])}"] + [describe_block_md(b) for b in sl.get("blocks", [])]
            content = "\n\n".join(p for p in parts if p)
        pages_md.append(f"### P{idx+1} {sl['title']}（{tstr}）\n\n{content}")

    out = "\n\n".join([
        f"# {meta['id']} {meta['title']} DeepSeek输入",
        f"对应课件 {meta['id']}.pptx，共 {len(deck['slides'])} 页，预计 {meta['duration'].replace('min', '')} 分钟。",
        nest(prompt), nest(voice), "## PPT 逐页内容", *pages_md, nest(prep), "",
    ])
    (lesson_dir / "DeepSeek输入.md").write_text(out, encoding="utf-8")


def has_diagram(blocks: list[dict[str, Any]]) -> bool:
    for b in blocks:
        if b["type"] == "diagram":
            return True
        if b["type"] == "split" and (has_diagram(b["left"]) or has_diagram(b["right"])):
            return True
    return False


def build_lesson(lesson_id: str, out_pptx: Path | None = None, write_ds: bool = True) -> dict[str, Any]:
    lesson_dir = ROOT / "课程/课件/C3" / lesson_id
    deck = load_yaml_via_node(lesson_dir / "deck.yaml")
    slides_spec = deck["slides"]
    total = len(slides_spec)

    prs = Presentation()
    prs.slide_width = Inches(W)
    prs.slide_height = Inches(H)
    blank_layout = prs.slide_layouts[6]

    slide_beats: dict[int, dict[int, list[int]]] = {}
    diagram_pages = 0

    for idx, sl in enumerate(slides_spec, 1):
        slide = prs.slides.add_slide(blank_layout)
        tracker = BeatTracker()
        if sl["type"] == "cover":
            render_cover(slide, sl, idx, total)
        else:
            render_bg_and_chrome(slide, idx, total, kicker=sl.get("kicker", deck["meta"]["stage"]), title=sl["title"])
            blocks = sl.get("blocks", [])
            if has_diagram(blocks):
                diagram_pages += 1
            render_zone(slide, blocks, MX, BODY_TOP, CW, BODY_H, tracker)
        if tracker.groups:
            slide_beats[idx] = tracker.groups

    target = out_pptx or (lesson_dir / f"{lesson_id}.pptx")
    prs.save(str(target))
    inject_animations(target, slide_beats)
    if write_ds:
        write_deepseek_input(lesson_dir, deck)

    anim_map = {str(k): len(v) for k, v in sorted(slide_beats.items())}
    return {
        "id": lesson_id,
        "pages": total,
        "duration": deck["meta"]["duration"],
        "diagram_pages": diagram_pages,
        "animation_clicks": anim_map,
        "total_clicks": sum(anim_map.values()),
        "pptx": str(target),
    }


def main():
    args = sys.argv[1:]
    ids = [a for a in args if not a.startswith("--")]
    if not ids:
        print("Usage: python build_c3_v2.py C3-A-02 [C3-B-01 ...]")
        sys.exit(1)
    for lid in ids:
        info = build_lesson(lid)
        print(json.dumps(info, ensure_ascii=False))


if __name__ == "__main__":
    main()
