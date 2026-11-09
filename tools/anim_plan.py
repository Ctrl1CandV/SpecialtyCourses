# -*- coding: utf-8 -*-
"""anim_plan.py —— 为 C3 课件生成逐击动画计划（只读分析，不写 pptx）

用法:
    python tools/anim_plan.py 课程/课件/C3/C3-B-01/C3-B-01.pptx [--json out.json] [--verbose]

输出每个内容页的“讲演节拍”（beat）列表：
    - 每个 beat 是一次点击后出现的形状集合
    - 文本形状按段落拆（除代码块），支持逐条结论
    - 代码块（底矩形 + 竖条 + 代码文本）合成一个 beat
    - 示意图（Diagram node / 连接线 / 指针标签）合成一个 beat
"""
import json
import re
import sys
import zipfile

NS_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
EMU = 914400.0

STATIC_KICKERS = {"答案代码", "检查答案", "答案", "参考答案"}
CODE_FILL = "F7F9FC"


def slide_xml(z, idx):
    return z.read("ppt/slides/slide%d.xml" % idx).decode("utf-8")


def shape_blocks(xml):
    """按出现顺序返回 spTree 里的形状 XML 片段（sp / pic / graphicFrame）。"""
    body = xml.split("<p:spTree>", 1)[1]
    out = []
    pos = 0
    pat = re.compile(r"<p:(sp|pic|graphicFrame)>")
    while True:
        m = pat.search(body, pos)
        if not m:
            break
        tag = m.group(1)
        end = body.find("</p:%s>" % tag, m.start())
        if end < 0:
            break
        close = len("</p:%s>" % tag)
        out.append((tag, body[m.start():end + close]))
        pos = end + close
    return out


def parse_shape(tag, blk):
    sid = re.search(r'<p:cNvPr id="(\d+)" name="([^"]*)"', blk)
    if not sid:
        return None
    sh = {"id": int(sid.group(1)), "name": sid.group(2), "kind": tag}
    off = re.search(r'<a:off x="(-?\d+)" y="(-?\d+)"[^>]*/>\s*<a:ext cx="(\d+)" cy="(\d+)"', blk)
    if off:
        x, y, cx, cy = (int(v) for v in off.groups())
        sh.update(x=x / EMU, y=y / EMU, w=cx / EMU, h=cy / EMU)
    else:
        sh.update(x=0.0, y=0.0, w=0.0, h=0.0)
    paras = re.findall(r"<a:p[ >].*?</a:p>", blk, re.S)
    texts = []
    for p in paras:
        t = "".join(re.findall(r"<a:t>([^<]*)</a:t>", p))
        texts.append(t)
    sh["paras"] = [t for t in texts]
    sh["text"] = "".join(texts)
    sh["n_para"] = len([t for t in texts if t.strip()])
    fill = re.search(r'<a:solidFill><a:srgbClr val="([0-9A-Fa-f]{6})"/></a:solidFill>', blk)
    sh["fill"] = fill.group(1).upper() if fill else None
    mono = re.search(r'typeface="Consolas"', blk)
    sh["mono"] = bool(mono)
    return sh


def load_slide(z, idx):
    xml = slide_xml(z, idx)
    shapes = [s for s in (parse_shape(t, b) for t, b in shape_blocks(xml)) if s]
    return shapes


def classify(shapes):
    """返回 (静态形状, [beat...])；beat = {'shapes': [shape], 'by_para': bool}"""
    static, body = [], []
    for sh in shapes:
        if sh["kind"] == "pic" and sh["w"] > 10:
            static.append(sh)                      # 底图
        elif sh["name"] == "Slide title":
            static.append(sh)
        elif sh["y"] > 6.5 and sh["x"] > 11:
            static.append(sh)                      # 页码
        elif sh["y"] < 1.45:
            static.append(sh)                      # 栏目小字（含“答案代码”等）
        else:
            body.append(sh)

    beats = []
    used = set()

    # 1) 代码块：代码文本 + 同位置的底色矩形 / 竖条
    code_texts = [s for s in body if s["mono"] and s["text"].strip()]
    for ct in code_texts:
        group = [ct]
        for s in body:
            if s is ct or s["id"] in used:
                continue
            if not s["text"].strip() and s["w"] >= ct["w"] - 0.1 and \
               abs(s["y"] - ct["y"]) < 0.45 and s["h"] <= ct["h"] + 0.4:
                group.append(s)
        for s in group:
            used.add(s["id"])
        beats.append({"shapes": group, "by_para": False, "kind": "code"})

    # 2) 示意图：Diagram node 及其连接线、指针标签
    nodes = [s for s in body if s["id"] not in used and s["name"].startswith("Diagram node")]
    clusters = []
    for n in nodes:
        placed = False
        for c in clusters:
            vgap = max(0.0, max(c["y0"], n["y"]) - min(c["y1"], n["y"] + n["h"]))
            if vgap < 1.2:
                c["x0"] = min(c["x0"], n["x"]); c["x1"] = max(c["x1"], n["x"] + n["w"])
                c["y0"] = min(c["y0"], n["y"]); c["y1"] = max(c["y1"], n["y"] + n["h"])
                c["nodes"].append(n)
                placed = True
                break
        if not placed:
            clusters.append({"x0": n["x"], "x1": n["x"] + n["w"],
                             "y0": n["y"], "y1": n["y"] + n["h"], "nodes": [n]})

    for c in clusters:
        group = list(c["nodes"])
        pad = 0.35
        for s in body:
            if s["id"] in used or s in group:
                continue
            cx = s["x"] + s["w"] / 2
            cy = s["y"] + s["h"] / 2
            if c["x0"] - pad <= cx <= c["x1"] + pad and c["y0"] - 0.75 <= cy <= c["y1"] + 0.35:
                group.append(s)
        for s in group:
            used.add(s["id"])
        beats.append({"shapes": group, "by_para": False, "kind": "diagram",
                      "top": min(s["y"] for s in group)})

    # 3) 其余：表格整体一击，正文按段落
    for s in body:
        if s["id"] in used:
            continue
        if s["kind"] == "graphicFrame":
            beats.append({"shapes": [s], "by_para": False, "kind": "table"})
        elif s["text"].strip():
            by_para = s["n_para"] >= 2 and not s["mono"]
            beats.append({"shapes": [s], "by_para": by_para,
                          "kind": "text", "top": s["y"]})
        else:
            nearest = None
            for b in beats:
                btop = min(x["y"] for x in b["shapes"])
                gap = abs(btop - s["y"])
                if gap <= 1.0 and (nearest is None or gap < nearest[0]):
                    nearest = (gap, b)
            if nearest:
                nearest[1]["shapes"].append(s)
            else:
                static.append(s)

    # 4) 窄小的标注文字（坐标轴、path[i] 之类）并入最近的图形/表格节拍
    def beat_top(b):
        return min(x["y"] for x in b["shapes"])

    labels = [b for b in beats if b["kind"] == "text" and len(b["shapes"]) == 1
              and b["shapes"][0]["w"] < 3.0 and b["shapes"][0]["h"] < 0.9
              and b["shapes"][0]["n_para"] <= 1]
    for lb in labels:
        sh = lb["shapes"][0]
        host = None
        best = 1.6
        for b in beats:
            if b is lb or b["kind"] == "text":
                continue
            d = abs(beat_top(b) - sh["y"])
            if d < best:
                best, host = d, b
        if host is not None:
            host["shapes"].extend(lb["shapes"])
            beats.remove(lb)

    for b in beats:
        if "top" not in b:
            b["top"] = min(s["y"] for s in b["shapes"])
    beats.sort(key=lambda b: (round(b["top"], 2), min(s["x"] for s in b["shapes"])))
    return static, beats


def main():
    path = sys.argv[1]
    verbose = "--verbose" in sys.argv
    out = None
    if "--json" in sys.argv:
        out = sys.argv[sys.argv.index("--json") + 1]

    z = zipfile.ZipFile(path)
    n = len([x for x in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", x)])
    plans = []
    for i in range(1, n + 1):
        shapes = load_slide(z, i)
        static, beats = classify(shapes)
        kicker = [s["text"] for s in static if s["y"] < 1.45 and s["text"].strip()]
        title = [s["text"] for s in static if s["name"] == "Slide title"]
        plan = {
            "slide": i,
            "kicker": kicker[0] if kicker else "",
            "title": title[0] if title else "",
            "static": [s["id"] for s in static],
            "beats": [{"ids": [s["id"] for s in b["shapes"]],
                       "by_para": b["by_para"], "kind": b["kind"]} for b in beats],
        }
        plans.append(plan)
        if verbose:
            print("P%d [%s] %s" % (i, plan["kicker"], plan["title"]))
            for b in beats:
                desc = []
                for s in b["shapes"]:
                    t = s["text"].replace("\n", " ")[:18] or s["name"][:18]
                    desc.append(t)
                tag = "para" if b["by_para"] else b["kind"]
                print("    - %-7s %s" % (tag, " | ".join(desc)))
    if out:
        with open(out, "w", encoding="utf-8") as f:
            json.dump(plans, f, ensure_ascii=False, indent=1)
        print("plan ->", out)
    if not verbose:
        tot = sum(len(p["beats"]) for p in plans)
        print("%s: %d slides, %d beats" % (path.split("/")[-1], n, tot))


if __name__ == "__main__":
    main()
