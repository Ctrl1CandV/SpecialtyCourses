"""讲稿 Markdown → 合成脚本 script.json。

用法: python parse_lecture.py <讲稿.md> <工作目录>
格式依据《课程/AI录课/给Gemini的讲稿改写说明.md》第 5 节：
  ## P{n} 标题（约X分钟）[（不口播）]、【PPT动画·N击】、【点击】、【停顿】/【停顿3秒】、
  【划/圈/框/波浪线/箭头：原文】、【看：原文】（只滚镜头）、【写：短词】、【勾/叉/高亮：第k行】或【勾：表2第3行】、
  【不口播：…】、【待主讲确认：…】；引用块 > 和 ## 附录 之后不口播。
输出同目录 script.json 和便于人工核对的 口播核对.txt。
"""
import json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from speak import speakify, leftovers, risky

MAX_CHUNK = 150          # 单次合成的最大字数，超过按句号切开
PEN = {"划": "underline", "圈": "circle", "框": "box", "波浪线": "wavy", "箭头": "arrow",
       "看": "look"}   # 【看：原文】只滚镜头不落笔（试卷版：讲到下面的图、表时把它滚进画面）
ROW = {"勾": "tick", "叉": "cross", "高亮": "highlight"}
TAG = re.compile(r"【([^】]*)】")

def unspoken_marks(p):
    """【划：X】【箭头：X】里的字只用来定位笔迹、不会读出来。
    若前后口播没说到 X 的大半内容（常见于“看这句：【划：X】为什么呢”），返回这些 X。"""
    plain, spans = "", []
    pos = 0
    for tm in TAG.finditer(p):
        plain += p[pos:tm.start()]; pos = tm.end()
        k, _, v = tm.group(1).partition("：")
        if k in ("划", "箭头") and v:
            # 只查“句子在等它”的位置：前面是冒号，或后面紧跟标点
            if re.search(r"[：:]\s*$", plain) or re.match(r"\s*[。，；、？]", p[tm.end():]):
                spans.append((len(plain), v))
    plain += p[pos:]
    toks = lambda s: re.findall(r"[A-Za-z_]\w*|\d+|[一-鿿]", s)
    out = []
    for at, v in spans:
        want = toks(re.sub(r"\s(?:->|→)\s", " ", v))
        if len(want) < 3:
            continue
        win = plain[max(0, at - 120): at + 90]
        ctx = set(toks(speakify(win)) + toks(win))
        if sum(t in ctx for t in want) / len(want) < 0.5:
            out.append(v)
    return out

def parse(md_path):
    md = open(md_path, encoding="utf-8").read()
    md = re.split(r"\n## 附录", md)[0]
    pages = re.split(r"\n(?=## P\d+)", md)[1:]
    slides, warns = [], []
    for pg in pages:
        head, _, body = pg.partition("\n")
        m = re.match(r"## P(\d+)\s*(.*)", head)
        no, title = int(m.group(1)), m.group(2)
        mins = re.search(r"约\s*([\d.]+)\s*分钟", title)
        sl = {"slide": no, "title": re.sub(r"（[^）]*）", "", title).strip(),
              "minutes": float(mins.group(1)) if mins else None, "spoken": "不口播" not in title, "steps": []}
        nclick = re.search(r"【PPT动画·(\d+)击】", body)
        sl["clicks"] = int(nclick.group(1)) if nclick else 0
        slides.append(sl)
        if not sl["spoken"]:
            continue
        lines = [l for l in body.split("\n") if not l.lstrip().startswith(">")
                 and not re.fullmatch(r"\s*(-{3,}|\*{3,}|_{3,})\s*", l)]     # Markdown 分隔线不是口播
        paras = [p.strip() for p in re.split(r"\n\s*\n", "\n".join(lines)) if p.strip()]
        cur = {"text": "", "click": False, "ann": [], "src": ""}
        pending_click = False

        def close(kind):
            nonlocal cur, pending_click
            if cur["text"].strip():
                cur["text"] = cur["text"].strip()
                cur["end"] = kind
                sl["steps"].append(cur)
            elif cur["ann"] or cur["click"]:   # 没有口播的点击或笔迹：并入下一句
                carry = cur
                cur = {"text": "", "click": carry["click"], "ann": carry["ann"], "src": ""}
                return
            cur = {"text": "", "click": False, "ann": [], "src": ""}

        for p in paras:
            aside = "【题外话】" in p           # 整段题外话：合成时语气放松
            n_before = len(sl["steps"])
            for v in unspoken_marks(p):
                warns.append(f"P{no} 笔迹原文不会读出来，口播前后也没说到，听起来会缺句子：【{v[:30]}】")
            pos = 0
            for tm in TAG.finditer(p):
                piece = p[pos:tm.start()]; pos = tm.end()
                if piece.strip():
                    cur["text"] += speakify(piece); cur["src"] += piece
                tag = tm.group(1)
                if tag.startswith("PPT动画") or tag == "题外话":
                    continue
                if tag == "点击":
                    close("click")
                    cur["click"] = True
                elif tag.startswith("停顿"):
                    sec = re.search(r"([\d.]+)\s*秒", tag)
                    sec = float(sec.group(1)) if sec else 2.0
                    if cur["text"].strip():
                        cur["pause"] = sec
                        close("pause")
                    elif sl["steps"]:              # 单独成段的停顿：算在上一段末尾
                        sl["steps"][-1]["pause"] = sec; sl["steps"][-1]["end"] = "pause"
                elif "：" in tag:
                    k, v = tag.split("：", 1)
                    at = len(cur["text"])
                    if k == "箭头" and re.search(r"\s(?:->|→)\s", v):   # 双目标“A -> B”（两边带空格；rear->next 不拆）
                        a_, b_ = [x.strip() for x in re.split(r"\s(?:->|→)\s", v, 1)]
                        cur["ann"].append({"type": "arrow2", "find": a_, "find2": b_, "at_char": at})
                    elif k in PEN:
                        cur["ann"].append({"type": PEN[k], "find": v, "at_char": at})
                    elif k == "写":
                        cur["ann"].append({"type": "write", "text": v, "at_char": at})
                    elif k in ROW:
                        rm = re.match(r"(?:表(\d+))?第(\d+)行", v)
                        if not rm:
                            warns.append(f"P{no} 无法解析行号：【{tag}】"); continue
                        cur["ann"].append({"type": ROW[k], "table_no": int(rm.group(1) or 1), "row": int(rm.group(2)), "at_char": at})
                    elif k in ("不口播", "待主讲确认", "板书"):
                        continue
                    else:
                        warns.append(f"P{no} 未知标记【{tag}】，已忽略")
                else:
                    warns.append(f"P{no} 未知标记【{tag}】，已忽略")
            rest = p[pos:]
            if rest.strip():
                cur["text"] += speakify(rest); cur["src"] += rest
            close("para")
            if aside:
                for st in sl["steps"][n_before:]: st["aside"] = True
        close("para")
        # 长段按句切开，自纠破折号处切开
        out = []
        for st in sl["steps"]:
            for piece in split_dash(st):
                out.extend(split_long(piece))
        sl["steps"] = out
        n = sum(1 for st in sl["steps"] if st["click"])
        if n != sl["clicks"]:
            warns.append(f"P{no} 【点击】{n} 次，但标注 PPT 动画 {sl['clicks']} 击")
        for st in sl["steps"]:
            lo = leftovers(st["text"])
            if lo:
                warns.append(f"P{no} 可能读错的符号 {''.join(lo)}：{st['text'][:40]}")
            for r in risky(st.get("src", "")):
                warns.append(f"P{no} {r}")
    return slides, warns

def split_dash(st):
    t = st["text"]; i = t.find("——")
    if i < 8:
        return [st]
    a = {"text": t[:i].rstrip("，, "), "click": st["click"], "ann": [], "src": st["src"], "end": "dash"}
    b = {"text": t[i + 2:].lstrip("，, "), "click": False, "ann": [], "src": "", "end": st.get("end", "para")}
    if st.get("aside"): a["aside"] = b["aside"] = True
    if "pause" in st: b["pause"] = st["pause"]
    for an in st["ann"]:
        if an["at_char"] <= i: a["ann"].append(an)
        else: b["ann"].append(dict(an, at_char=max(0, an["at_char"] - i - 2)))
    return [a] + split_dash(b)

def split_long(st):
    t = st["text"]
    if len(t) <= MAX_CHUNK:
        return [st]
    cuts, start = [], 0
    for m in re.finditer(r"[。！？]", t):
        if m.end() - start >= MAX_CHUNK * 0.45:
            cuts.append(m.end()); start = m.end()
    if not cuts or cuts[-1] != len(t):
        if cuts and len(t) - cuts[-1] < 25: cuts[-1] = len(t)
        else: cuts.append(len(t))
    pieces, a = [], 0
    for i, b in enumerate(cuts):
        piece = {"text": t[a:b].strip(), "click": st["click"] and i == 0, "ann": [], "src": st["src"] if i == 0 else "",
                 "end": "sent" if i < len(cuts) - 1 else st.get("end", "para")}
        if st.get("aside"): piece["aside"] = True
        if i == len(cuts) - 1 and "pause" in st: piece["pause"] = st["pause"]
        for an in st["ann"]:
            if a <= an["at_char"] < b or (i == len(cuts) - 1 and an["at_char"] >= b):
                piece["ann"].append(dict(an, at_char=an["at_char"] - a))
        pieces.append(piece); a = b
    return pieces

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    md, work = sys.argv[1], sys.argv[2]
    os.makedirs(work, exist_ok=True)
    slides, warns = parse(md)
    json.dump({"source": os.path.abspath(md), "slides": slides}, open(os.path.join(work, "script.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    with open(os.path.join(work, "口播核对.txt"), "w", encoding="utf-8") as f:
        for sl in slides:
            f.write(f"\n===== P{sl['slide']} {sl['title']}（{'口播' if sl['spoken'] else '不口播'}，{sl['clicks']}击）\n")
            for st in sl["steps"]:
                f.write(("【点击】" if st["click"] else "") + ("【题外话】" if st.get("aside") else "") + st["text"] + (f"  〔停{st['pause']}秒〕" if "pause" in st else "") + "\n")
                for an in st["ann"]:
                    f.write(f"    ↳ {an}\n")
    nchar = sum(len(st["text"]) for sl in slides for st in sl["steps"])
    n_aside = sum(1 for sl in slides for st in sl["steps"] if st.get("aside"))
    c_aside = sum(len(st["text"]) for sl in slides for st in sl["steps"] if st.get("aside"))
    # 成片时长估算：v7 八节成片实测约 380 字/分（已含停顿、换气、翻页和笔迹；A-02 13539 字 35.4 分钟）
    print(f"{len(slides)} 页，{sum(len(sl['steps']) for sl in slides)} 段口播，{nchar} 字，"
          f"估计成片约 {nchar/380:.0f} 分钟（{nchar/400:.0f}–{nchar/360:.0f}）；题外话 {n_aside} 段 {c_aside} 字")
    for w in warns: print("警告:", w)
