# -*- coding: utf-8 -*-
"""apply_anim.py —— 给 C3 课件写入“逐击出现”动画（Appear，按讲演节拍）

用法:
    python tools/apply_anim.py 课程/课件/C3/C3-B-01/C3-B-01.pptx [--dry]
    python tools/apply_anim.py 课程/课件/C3/C3-B-01/C3-B-01.pptx --only 5,7,9

规则（与 anim_plan.py 一致）：
    - 封面、答案页（栏目为“答案代码/检查答案”）、板书页保持静态
    - 代码块（底色矩形 + 竖条 + 代码）、示意图（结点 + 连线 + 指针标签）各为一击
    - 表格整体一击
    - 正文段落逐段一击（多段文本框按段拆分）
请传入候选副本。写入前将原文件备份到系统临时目录 c3_anim_backup/。
"""
import os
import re
import shutil
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import anim_plan as AP

STATIC_SLIDES = {1}
STATIC_KICKERS = {"答案代码", "检查答案", "答案", "参考答案"}

EFFECT = (
    '<p:par><p:cTn id="{cid}" presetID="1" presetClass="entr" presetSubtype="0" '
    'fill="hold" grpId="0" nodeType="{node}"><p:stCondLst><p:cond delay="0"/>'
    '</p:stCondLst><p:childTnLst><p:set><p:cBhvr><p:cTn id="{sid}" dur="1" fill="hold">'
    '<p:stCondLst><p:cond delay="0"/></p:stCondLst></p:cTn><p:tgtEl>{tgt}</p:tgtEl>'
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


class Ids:
    def __init__(self):
        self.n = 2          # 1 与 2 留给 tmRoot / mainSeq

    def next(self):
        self.n += 1
        return self.n


def build_timing(beats, ids):
    groups, blds = [], []
    for b in beats:
        effects = []
        for k, sh in enumerate(b["shapes"]):
            node = "clickEffect" if k == 0 else "withEffect"
            if b["by_para"]:
                for p in range(sh["n_para"]):
                    tgt = ('<p:spTgt spid="%d"><p:txEl><p:pRg st="%d" end="%d"/></p:txEl>'
                           '</p:spTgt>' % (sh["id"], p, p))
                    effects.append(EFFECT.format(cid=ids.next(), sid=ids.next(),
                                                 node="clickEffect" if p == 0 else "withEffect",
                                                 tgt=tgt))
                blds.append('<p:bldP spid="%d" grpId="0" build="p"/>' % sh["id"])
            else:
                tgt = '<p:spTgt spid="%d"/>' % sh["id"]
                effects.append(EFFECT.format(cid=ids.next(), sid=ids.next(),
                                             node=node, tgt=tgt))
                blds.append('<p:bldP spid="%d" grpId="0"/>' % sh["id"])
        groups.append(GROUP.format(gid=ids.next(), hid=ids.next(),
                                   effects="".join(effects)))

    bld = ("<p:bldLst>%s</p:bldLst>" % "".join(blds)) if blds else ""
    return (
        '<p:timing><p:tnLst><p:par><p:cTn id="1" dur="indefinite" restart="never" '
        'nodeType="tmRoot"><p:childTnLst><p:seq concurrent="1" nextAc="seek">'
        '<p:cTn id="2" dur="indefinite" nodeType="mainSeq"><p:childTnLst>%s'
        '</p:childTnLst></p:cTn><p:prevCondLst><p:cond evt="onPrev" delay="0">'
        '<p:tgtEl><p:sldTgt/></p:tgtEl></p:cond></p:prevCondLst><p:nextCondLst>'
        '<p:cond evt="onNext" delay="0"><p:tgtEl><p:sldTgt/></p:tgtEl></p:cond>'
        '</p:nextCondLst></p:seq></p:childTnLst></p:cTn></p:par></p:tnLst>%s</p:timing>'
        % ("".join(groups), bld)
    )


def strip_timing(xml):
    return re.sub(r"<p:timing>.*?</p:timing>", "", xml, flags=re.S)


def plan_deck(path):
    z = zipfile.ZipFile(path)
    n = len([x for x in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", x)])
    out = []
    for i in range(1, n + 1):
        shapes = AP.load_slide(z, i)
        static, beats = AP.classify(shapes)
        kicker = ""
        for s in static:
            if s["y"] < 1.45 and s["text"].strip():
                kicker = s["text"].strip()
                break
        skip = i in STATIC_SLIDES or kicker in STATIC_KICKERS
        out.append({"slide": i, "kicker": kicker, "beats": [] if skip else beats,
                    "skipped": skip, "xml": AP.slide_xml(z, i)})
    z.close()
    return out


def apply(path, dry=False, only=None):
    plans = plan_deck(path)
    new_xml = {}
    total_effects = 0
    for p in plans:
        if only and p["slide"] not in only:
            continue
        xml = strip_timing(p["xml"])
        if p["beats"]:
            timing = build_timing(p["beats"], Ids())
            xml = xml.replace("</p:sld>", timing + "</p:sld>")
            total_effects += sum(
                (s["n_para"] if b["by_para"] else 1) for b in p["beats"] for s in b["shapes"])
        new_xml[p["slide"]] = xml

    if dry:
        print("%s: %d slides, %d effects (dry run)" % (os.path.basename(path),
                                                       len(new_xml), total_effects))
        for p in plans:
            if p["beats"]:
                print("  P%-2d %-6s %d 击" % (p["slide"], p["kicker"], len(p["beats"])))
        return total_effects

    import tempfile
    bak = os.path.join(tempfile.gettempdir(), "c3_anim_backup")
    os.makedirs(bak, exist_ok=True)
    shutil.copy2(path, os.path.join(bak, os.path.basename(path)))
    tmp = path + ".tmp"
    zin = zipfile.ZipFile(path)
    zout = zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED)
    for item in zin.infolist():
        data = zin.read(item.filename)
        m = re.match(r"ppt/slides/slide(\d+)\.xml$", item.filename)
        if m and int(m.group(1)) in new_xml:
            data = new_xml[int(m.group(1))].encode("utf-8")
        zout.writestr(item, data)
    zout.close()
    zin.close()
    os.replace(tmp, path)
    print("%s: %d slides, %d effects" % (os.path.basename(path), len(new_xml), total_effects))
    return total_effects


if __name__ == "__main__":
    p = sys.argv[1]
    only = None
    if "--only" in sys.argv:
        only = {int(x) for x in sys.argv[sys.argv.index("--only") + 1].split(",")}
    apply(p, dry="--dry" in sys.argv, only=only)
