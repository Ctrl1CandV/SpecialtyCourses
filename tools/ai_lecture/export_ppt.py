"""用 PowerPoint 按点击状态导出每页画面，并定位讲稿批注引用的原文。

用法: python export_ppt.py <课件.pptx> <工作目录>     （需先运行 parse_lecture.py）
输出: 工作目录/slides/s{页}_c{击}.png（1920×1080）、geo.json
  geo.json["slides"][页] = {nclick, reveal: [每一击新出现内容的外框], tables: [...], ann: {"步_序": {...}}}
只支持“出现”类动画；其他效果按“出现”处理并给出警告。
"""
import json, os, re, shutil, sys
import win32com.client

def norm(s):
    return re.sub(r"\s+", "", s.replace("−", "-").replace("…", "...").replace(" ", " "))

def iter_shapes(shapes):
    for sh in shapes:
        if sh.Type == 6:      # 组合
            yield from iter_shapes(sh.GroupItems)
        else:
            yield sh

def bounds(tr):
    return [tr.BoundLeft, tr.BoundTop, tr.BoundWidth, tr.BoundHeight]

def find_text(slide, target, near=None, page_h=540.0):
    """在整页文本框和表格中找原文，返回 (外框pt, 来源)。先精确再去空白模糊匹配。
    同一原文出现多处时（短的数字、变量名最常见）：整框正好是这段文字的优先，页脚（页码）最后，
    给了 near（箭头起点）时取离它最近的。曾把箭头终点“5”指到页码“5/17”上。"""
    hits = []
    tn = norm(target)
    cands = []
    for sh in iter_shapes(slide.Shapes):
        if sh.HasTable:
            T = sh.Table
            top = sh.Top
            for r in range(1, T.Rows.Count + 1):
                left = sh.Left
                for c in range(1, T.Columns.Count + 1):
                    cs = T.Cell(r, c).Shape
                    cw = T.Columns(c).Width; ch = T.Rows(r).Height
                    if cs.HasTextFrame and cs.TextFrame.HasText:
                        cands.append(("cell", cs.TextFrame.TextRange, [left, top, cw, ch]))
                    left += cw
                top += T.Rows(r).Height
        elif sh.HasTextFrame and sh.TextFrame.HasText:
            # 小的带边框/底色的文字框（如数组格子），箭头要停在框外
            boxed = None
            try:
                if (sh.Line.Visible or sh.Fill.Visible) and sh.Width < 220 and sh.Height < 70:
                    boxed = [sh.Left, sh.Top, sh.Width, sh.Height]
            except Exception:
                pass
            cands.append(("shape", sh.TextFrame.TextRange, boxed))
    for exact in (True, False):
        for kind, tr, cell in cands:
            text = tr.Text
            if exact:
                i = text.find(target)
                if i < 0: continue
                sub = tr.Characters(i + 1, len(target))
            else:
                # 去空白后匹配，再映射回原字符区间
                idx = [k for k, ch in enumerate(text) if not ch.isspace()]
                flat = norm(text)
                i = flat.find(tn)
                if i < 0 or not tn: continue
                a, b = idx[i], idx[i + len(tn) - 1]
                sub = tr.Characters(a + 1, b - a + 1)
            b = bounds(sub)
            lines = []
            for li in range(1, 12):           # 跨行原文按行给框，划线才能画在每一行下面
                L = sub.Lines(li, 1)
                if L.Length == 0: break
                lines.append(bounds(L))
            outer = None
            if kind == "shape" and cell:
                outer = cell
            elif kind == "cell":   # 单元格内的 Bound 相对单元格左侧和垂直中线
                cl, ct, cw, chh = cell
                fix = lambda q: [cl + q[0], ct + chh / 2 + q[1], q[2], q[3]]
                b = fix(b); lines = [fix(q) for q in lines]
            whole = norm(text) == tn
            footer = b[1] > page_h * 0.88
            dist = 0.0 if near is None else ((b[0] + b[2] / 2 - near[0] - near[2] / 2) ** 2 + (b[1] + b[3] / 2 - near[1] - near[3] / 2) ** 2) ** 0.5
            hits.append(((footer, not whole, dist), (b, ("精确" if exact else "去空白匹配"), lines, outer)))
        if hits:
            return min(hits, key=lambda h: h[0])[1]
    return None, None, None, None

def main(pptx, work):
    sys.stdout.reconfigure(encoding="utf-8")
    S = json.load(open(os.path.join(work, "script.json"), encoding="utf-8"))
    wcopy = os.path.abspath(os.path.join(work, "work.pptx")); shutil.copy(pptx, wcopy)
    out = os.path.abspath(os.path.join(work, "slides")); os.makedirs(out, exist_ok=True)
    pp = win32com.client.DispatchEx("PowerPoint.Application")
    pres = pp.Presentations.Open(wcopy, ReadOnly=False, WithWindow=False)
    geo = {"slide_w": pres.PageSetup.SlideWidth, "slide_h": pres.PageSetup.SlideHeight, "slides": {}}
    warns = []
    if pres.Slides.Count != len(S["slides"]):
        warns.append(f"PPT 有 {pres.Slides.Count} 页，讲稿有 {len(S['slides'])} 页")
    for sl in S["slides"]:
        si = sl["slide"]
        if si > pres.Slides.Count:
            warns.append(f"P{si} 超出 PPT 页数"); continue
        s = pres.Slides(si)
        seq = s.TimeLine.MainSequence
        g = 0; group_of = {}
        for i in range(1, seq.Count + 1):
            e = seq.Item(i)
            if e.Timing.TriggerType == 1: g += 1
            if e.EffectType != 1:
                warns.append(f"P{si} 第{i}个动画不是“出现”（类型 {e.EffectType}），按出现处理")
            if e.Exit:
                warns.append(f"P{si} 第{i}个动画是退出动画，当前不支持")
            group_of.setdefault(e.Shape.Name, g)
        nclick = g
        if nclick != sl["clicks"]:
            warns.append(f"P{si} PPT 实际 {nclick} 击，讲稿写 {sl['clicks']} 击")
        top = list(s.Shapes)
        reveal = []
        for k in range(nclick + 1):
            for sh in top:
                sh.Visible = group_of.get(sh.Name, 0) <= k
            s.Export(os.path.join(out, f"s{si}_c{k}.png"), "PNG", 1920, 1080)
            if k > 0:
                boxes = [[sh.Left, sh.Top, sh.Width, sh.Height] for sh in top if group_of.get(sh.Name) == k]
                if boxes:
                    x0 = min(b[0] for b in boxes); y0 = min(b[1] for b in boxes)
                    x1 = max(b[0] + b[2] for b in boxes); y1 = max(b[1] + b[3] for b in boxes)
                    reveal.append([x0, y0, x1 - x0, y1 - y0])
                else:
                    reveal.append(None)
        for sh in top: sh.Visible = True
        tables = sorted([sh for sh in iter_shapes(s.Shapes) if sh.HasTable], key=lambda t: (round(t.Top / 20), t.Left))
        tinfo = []
        for t in tables:
            rows, y = [], t.Top
            for r in range(1, t.Table.Rows.Count + 1):
                h = t.Table.Rows(r).Height; rows.append([t.Left, y, t.Width, h]); y += h
            tinfo.append({"box": [t.Left, t.Top, t.Width, t.Height], "rows": rows})
        anns = {}
        for k, st in enumerate(sl["steps"]):
            for j, a in enumerate(st.get("ann", [])):
                key = f"{k}_{j}"
                if "find" in a:
                    b, how, lines, outer = find_text(s, a["find"], page_h=geo["slide_h"])
                    if b is None:
                        warns.append(f"P{si} 找不到【{a['type']}】原文：{a['find']}")
                        anns[key] = {"missing": True}
                    else:
                        anns[key] = {"box": b}
                        if lines and len(lines) > 1: anns[key]["lines"] = lines
                        if outer: anns[key]["outer"] = outer
                        if how != "精确": warns.append(f"P{si} 原文经{how}找到：{a['find']}")
                        if "find2" in a:
                            b2, how2, _, outer2 = find_text(s, a["find2"], near=b, page_h=geo["slide_h"])
                            if b2 is None:
                                warns.append(f"P{si} 找不到箭头终点原文：{a['find2']}"); anns[key] = {"missing": True}
                            else:
                                anns[key]["box2"] = b2
                                if outer2: anns[key]["outer2"] = outer2
                elif "row" in a:
                    tn = a.get("table_no", 1)
                    if tn > len(tinfo):
                        warns.append(f"P{si} 没有第{tn}张表"); anns[key] = {"missing": True}; continue
                    rows = tinfo[tn - 1]["rows"]
                    r = a["row"] + 1          # 讲稿行号从表头下第一行算 1
                    if r > len(rows):
                        warns.append(f"P{si} 表{tn}没有第{a['row']}行"); anns[key] = {"missing": True}; continue
                    anns[key] = {"box": rows[r - 1]}
                else:
                    anns[key] = {}
        geo["slides"][str(si)] = {"nclick": nclick, "reveal": reveal, "tables": tinfo, "ann": anns}
    pres.Close(); pp.Quit()
    json.dump(geo, open(os.path.join(work, "geo.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"导出 {len(geo['slides'])} 页到 {out}")
    for w in warns: print("警告:", w)

if __name__ == "__main__":
    main(os.path.abspath(sys.argv[1]), sys.argv[2])
