"""讲解 PDF（build_exam_pdf.py 的输出）→ 每页画面 + 批注定位，代替 export_ppt.py 用于试卷讲解。

用法: python export_pdf.py <讲义.pdf> <工作目录>     （需先运行 parse_lecture.py）
输出: 工作目录/slides/s{页}_c0.png（1920×1080）、geo.json，格式与 export_ppt.py 相同（每页 0 击），
render.py 不用区分来源。PDF 页面 960×540pt，坐标与 PPT 一致。
"""
import json, os, re, sys
import fitz

def norm(s):
    return re.sub(r"\s+", "", s.replace("−", "-").replace("…", "...").replace(" ", " "))

FOOTER = re.compile(r"^第\s*\d+\s*页\s*共\s*\d+\s*页$")   # 试卷版页脚页码，不参与定位

def page_chars(page, line0=0):
    """按阅读顺序列出页面上每个非空白字符及其外框、所在行号。试卷版的节标记（2px 白字）不算。"""
    chars, line_id = [], line0
    for b in page.get_text("rawdict")["blocks"]:
        for ln in b.get("lines", []):
            line_id += 1
            for sp in ln["spans"]:
                if sp["size"] < 3 or FOOTER.match("".join(ch["c"] for ch in sp["chars"]).strip()): continue
                for ch in sp["chars"]:
                    c = ch["c"]
                    if c.isspace(): continue
                    chars.append((norm(c) or c, fitz.Rect(ch["bbox"]), line_id))
    return chars, line_id

def find_text(chars, target, near=None):
    """返回 (外框[x,y,w,h], 逐行外框列表, 歧义说明或 None)。
    同一原文出现多处时：讲稿可写【圈：V2〔3〕】指定第 3 处（按页面阅读顺序）；
    没指定时，整行恰好是它的（图里的结点、表格单元）优先，再取离 near 最近的，并返回各处上下文供改稿。"""
    pick = None
    m = re.match(r"^(.*?)〔(\d+)〕$", target.strip())
    if m: target, pick = m.group(1), int(m.group(2))
    tn = norm(target)
    if not tn: return None, None, None
    flat = "".join(c for c, _, _ in chars)
    # flat 的下标与 chars 一一对应（每个字符 norm 后仍是 1 个字符；极少数连字展开时退化为逐字比对）
    if len(flat) != len(chars):
        flat = "".join(c[:1] for c, _, _ in chars)
    hits, i = [], flat.find(tn)
    while i >= 0:
        seg = chars[i:i + len(tn)]
        lines = {}
        for _, r, lid in seg:
            lines[lid] = lines.get(lid, fitz.Rect(r)) | r
        box = fitz.Rect(seg[0][1])
        for _, r, _ in seg: box |= r
        ids = [lid for _, _, lid in seg]
        whole_line = len([1 for _, _, lid in chars if lid in set(ids)]) == len(seg)
        dist = 0.0 if near is None else ((box.x0 + box.width / 2 - near[0] - near[2] / 2) ** 2 +
                                         (box.y0 + box.height / 2 - near[1] - near[3] / 2) ** 2) ** 0.5
        ctx = ("〈单独一项：图中结点/表格单元/标签〉" if whole_line
               else "…" + flat[max(0, i - 8):i] + "【" + flat[i:i + len(tn)] + "】" + flat[i + len(tn):i + len(tn) + 8] + "…")
        hits.append(((not whole_line, dist), box, [lines[k] for k in sorted(lines)], ctx))
        i = flat.find(tn, i + 1)
    xywh = lambda r: [r.x0, r.y0, r.width, r.height]
    if not hits: return None, None, None
    if pick is not None:
        if pick > len(hits): return None, None, f"只有 {len(hits)} 处，没有第 {pick} 处"
        _, box, lines, _ = hits[pick - 1]
        return xywh(box), [xywh(r) for r in lines], None
    best = min(hits, key=lambda h: h[0])
    _, box, lines, _ = best
    ties = [h for h in hits if h[0][0] == best[0][0]]
    note = None
    # 短原文（如单个数字）有多处时，即使“单独一项”优先能选出一处，也常落错地方，一律要求写〔序号〕
    if near is None and (len(ties) > 1 or (len(tn) <= 2 and len(hits) > 1)):
        note = f"出现 {len(hits)} 处，现在落在第 {hits.index(best) + 1} 处。各处：" + "；".join(
            f"〔{k + 1}〕{h[3]}" for k, h in enumerate(hits[:8])) + ("；……" if len(hits) > 8 else "")
    return xywh(box), [xywh(r) for r in lines], note

def tables_of(page):
    out = []
    try:
        tabs = page.find_tables().tables
    except Exception:
        return out
    for t in sorted(tabs, key=lambda t: (round(t.bbox[1] / 20), t.bbox[0])):
        rows = [[r.bbox[0], r.bbox[1], r.bbox[2] - r.bbox[0], r.bbox[3] - r.bbox[1]] for r in t.rows]
        x0, y0, x1, y1 = t.bbox
        out.append({"box": [x0, y0, x1 - x0, y1 - y0], "rows": rows})
    return out

def locate_anns(sl, chars, tinfo, warns, tag):
    anns = {}
    for k, st in enumerate(sl["steps"]):
        for j, a in enumerate(st.get("ann", [])):
            key = f"{k}_{j}"
            if "find" in a:
                b, lines, note = find_text(chars, a["find"])
                if note:
                    warns.append(f"{tag} 【{a['type']}：{a['find']}】{note}。请换成本节唯一的原文，或在原文后加〔序号〕指定")
                if b is None:
                    warns.append(f"{tag} 找不到【{a['type']}】原文：{a['find']}"); anns[key] = {"missing": True}; continue
                anns[key] = {"box": b}
                if len(lines) > 1: anns[key]["lines"] = lines
                if "find2" in a:
                    b2, _, _ = find_text(chars, a["find2"], near=b)
                    if b2 is None:
                        warns.append(f"{tag} 找不到箭头终点原文：{a['find2']}"); anns[key] = {"missing": True}
                    else:
                        anns[key]["box2"] = b2
            elif "row" in a:
                tn = a.get("table_no", 1)
                if tn > len(tinfo):
                    warns.append(f"{tag} 没有第{tn}张表"); anns[key] = {"missing": True}; continue
                rows = tinfo[tn - 1]["rows"]; r = a["row"] + 1
                if r > len(rows):
                    warns.append(f"{tag} 表{tn}没有第{a['row']}行"); anns[key] = {"missing": True}; continue
                anns[key] = {"box": rows[r - 1]}
            else:
                anns[key] = {}
    return anns

# ------------------------------------------------------------------ 试卷版：A4 竖页上下拼成一条长卷，视频里上下滚动
PAPER_W = 1500                 # 纸面在 1920 宽画面里的宽度（像素）
PAGE_GAP, TOP_PAD = 28, 36

def main_scroll(pdf, work, S):
    out = os.path.join(work, "slides"); os.makedirs(out, exist_ok=True)
    doc = fitz.open(pdf)
    Z = PAPER_W / doc[0].rect.width; X0 = (1920 - PAPER_W) / 2
    pages, y = [], TOP_PAD
    for i, page in enumerate(doc):
        pix = page.get_pixmap(matrix=fitz.Matrix(Z, Z), alpha=False)
        fn = f"paper_{i + 1:03d}.png"; pix.save(os.path.join(out, fn))
        pages.append({"file": fn, "y": y, "h": pix.height}); y += pix.height + PAGE_GAP
    strip_h = y - PAGE_GAP + TOP_PAD
    tr = lambda r, p: fitz.Rect(X0 + r.x0 * Z, pages[p]["y"] + r.y0 * Z, X0 + r.x1 * Z, pages[p]["y"] + r.y1 * Z)
    # 全文字符（长卷坐标）、表格、节标记
    chars, lid, tabs, marks = [], 0, [], {}
    for i, page in enumerate(doc):
        cs, lid = page_chars(page, lid)
        chars += [(c, tr(r, i), l) for c, r, l in cs]
        for t in tables_of(page):
            x, yy, w, h = t["box"]
            tabs.append({"box": [X0 + x * Z, pages[i]["y"] + yy * Z, w * Z, h * Z],
                         "rows": [[X0 + a * Z, pages[i]["y"] + b * Z, c * Z, d * Z] for a, b, c, d in t["rows"]]})
        for m in re.finditer(r"§P(\d+)§", page.get_text()):
            hit = page.search_for(m.group(0))
            if hit: marks[int(m.group(1))] = tr(hit[0], i).y0
    warns = []
    nos = sorted(marks)
    geo = {"slide_w": 1920, "slide_h": strip_h, "source": os.path.abspath(pdf), "slides": {},
           "scroll": {"pages": pages, "x0": X0, "w": PAPER_W, "strip_h": strip_h, "bg": [226, 223, 220]}}
    for sl in S["slides"]:
        si = sl["slide"]
        if si not in marks:
            warns.append(f"P{si} 在 PDF 里没有对应的节"); continue
        y0 = marks[si] - 6
        nxt = [marks[n] for n in nos if marks[n] > marks[si]]
        y1 = (min(nxt) if nxt else strip_h) - 6
        cs = [c for c in chars if y0 <= (c[1].y0 + c[1].y1) / 2 < y1]
        ts = [t for t in tabs if y0 <= t["box"][1] + t["box"][3] / 2 < y1]
        if sl["clicks"]:
            warns.append(f"P{si} 讲稿写了 {sl['clicks']} 击，PDF 没有动画，按 0 击处理")
        anns = locate_anns(sl, cs, ts, warns, f"P{si}")
        geo["slides"][str(si)] = {"nclick": 0, "reveal": [], "tables": ts, "ann": anns, "y0": y0, "y1": y1}
    json.dump(geo, open(os.path.join(work, "geo.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"试卷版：{doc.page_count} 页拼成 {strip_h}px 长卷，{len(geo['slides'])} 节")
    for w in warns: print("警告:", w)

def main(pdf, work):
    sys.stdout.reconfigure(encoding="utf-8")
    S = json.load(open(os.path.join(work, "script.json"), encoding="utf-8"))
    doc = fitz.open(pdf)
    if doc[0].rect.height > doc[0].rect.width:          # 竖版 = 试卷版
        return main_scroll(pdf, work, S)
    out = os.path.join(work, "slides"); os.makedirs(out, exist_ok=True)
    W, H = doc[0].rect.width, doc[0].rect.height
    geo = {"slide_w": W, "slide_h": H, "source": os.path.abspath(pdf), "slides": {}}
    warns = []
    if doc.page_count != len(S["slides"]):
        warns.append(f"PDF 有 {doc.page_count} 页，讲稿有 {len(S['slides'])} 页")
    for sl in S["slides"]:
        si = sl["slide"]
        if si > doc.page_count:
            warns.append(f"P{si} 超出 PDF 页数"); continue
        page = doc[si - 1]
        page.get_pixmap(matrix=fitz.Matrix(1920 / W, 1080 / H), alpha=False).save(os.path.join(out, f"s{si}_c0.png"))
        if sl["clicks"]:
            warns.append(f"P{si} 讲稿写了 {sl['clicks']} 击，PDF 没有动画，按 0 击处理")
        chars, _ = page_chars(page); tinfo = tables_of(page)
        anns = locate_anns(sl, chars, tinfo, warns, f"P{si}")
        geo["slides"][str(si)] = {"nclick": 0, "reveal": [], "tables": tinfo, "ann": anns}
    json.dump(geo, open(os.path.join(work, "geo.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"导出 {len(geo['slides'])} 页到 {out}")
    for w in warns: print("警告:", w)

if __name__ == "__main__":
    main(os.path.abspath(sys.argv[1]), sys.argv[2])
