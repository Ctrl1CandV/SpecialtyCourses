"""从试卷源稿生成讲义草稿：每题一页，原题、答案逐字取自源稿，主讲解析和命题要点放在注释里供 Gemini 参考。

用法: python draft_exam_handout.py            （生成 2026 真题和三套押题卷的草稿）
输出: 课程/课件/2026真题讲解/AI视频/2026真题-讲义草稿.md
      课程/课件/2027押题讲解/AI视频/押题卷第{k}套-讲义草稿.md
草稿只是起点：Gemini 合并、拆页、删减答案解释并补“要点”，写成同目录的 *-讲义.md。
原题与答案结论不许改字，Claude 用 check_handout() 核对。
"""
import json, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SEC = {"I": "一", "II": "二", "III": "三", "IV": "四"}
SEC_NAME = {"I": "程序阅读", "II": "填空", "III": "综合应用", "IV": "算法设计与分析"}

# 主讲《2026真题解析.md》填空按自己的顺序编 1–9，对应卷面题号如下（卷面二.8 二维数组地址没有写）
USER_FILL = {1: 6, 2: 7, 3: 9, 4: 10, 5: 11, 6: 12, 7: 13, 8: 14, 9: 15}

def user_notes_2026():
    t = (ROOT / "资料/重邮802真题/2026真题解析.md").read_text(encoding="utf-8")
    notes, sec = {}, None
    for line in t.splitlines():
        if line.startswith("## "):
            sec = {"程序阅读题": "I", "填空题": "II", "综合应用题": "III", "算法设计与分析题": "IV"}.get(line[3:].strip())
            continue
        m = re.match(r"^(\d+)\.\s*(.*)", line)
        if m and sec:
            n = int(m.group(1))
            if sec == "II": n = USER_FILL.get(n, n)
            notes[(sec, n)] = m.group(2).strip()
        elif sec == "IV" and line.strip():
            notes[("IV", 0)] = line.strip()
    return notes

def comment(title, text):
    text = text.strip().replace("-->", "—>")
    return f"<!-- {title}：\n{text}\n-->" if text else ""

def page(no, title, qno, points, kp, q, a, notes):
    parts = [f"## P{no} {title}", f"@题号: {qno}", f"@分值: {points}", f"@知识点: {kp}", ""]
    parts += [n for n in notes if n]
    parts += ["", "::: 原题", q.strip(), ":::", "", "::: 答案", a.strip(), ":::", "",
              "::: 要点", "- 知识点：（待写）", "- 思路：（待写）", "- 保分：（待写）", ":::", ""]
    return "\n".join(parts)

def draft_2026():
    src = (ROOT / "课程/课件/2026真题讲解/2026真题-DeepSeek备课.md").read_text(encoding="utf-8")
    notes = user_notes_2026()
    blocks = re.split(r"\n(?=## Z2026-)", src)[1:]
    pages = [cover("2026 重邮802 数据结构真题讲解", "2026 年正式真题",
                   "程序阅读 5 题 · 填空 10 题 · 综合应用 8 题 · 算法设计 3 题")]
    for b in blocks:
        head = b.split("\n", 1)[0]
        m = re.match(r"## Z2026-(I{1,3}V?|IV)(\d+)\s*·\s*(.*)", head)
        sec, n, title = m.group(1), int(m.group(2)), m.group(3).strip()
        subs = dict(re.findall(r"\n### ([^\n]+)\n(.*?)(?=\n### |\Z)", b, flags=re.S))
        q = next(v for k, v in subs.items() if k.startswith("题面"))
        a = next(v for k, v in subs.items() if k.startswith("参考答案"))
        tip = subs.get("教师提示", "")
        un = notes.get((sec, n), "") or (notes.get(("IV", 0), "") if sec == "IV" else "")
        if sec == "II" and n == 8: un = "（主讲解析未写这道题，按同类填空的讲法处理）"
        pages.append(page(len(pages) + 1, title, f"{SEC[sec]}.{n}", "", SEC_NAME[sec], q, a,
                          [comment("主讲解析", un), comment("备课提示", tip)]))
    return "# 2026 重邮802真题讲解\n\n" + "\n".join(pages)

def cover(title, kicker, sub):
    return (f"## P1 {title}\n@类型: 封面\n@小标题: 重邮802 数据结构 · {kicker}\n@副标题: {sub}\n\n"
            "::: 要点\n- 知识点：这道题考的是哪一块\n- 思路：遇到了怎么下手、分几步\n- 技巧：有什么省时间、少出错的办法\n"
            "- 保分：写不出来或怕写错时，怎么尽量多拿分\n:::\n")

def draft_2027(k):
    d = json.loads((ROOT / f"试卷/2027押题卷/源稿/第{k}套.json").read_text(encoding="utf-8"))
    fig_dir = ROOT / "试卷/2027押题卷/源稿/配图"
    pages = [cover(f"2027 重邮802 押题卷第{k}套讲解", f"2027 押题卷第{k}套", "")]
    for q in d["questions"]:
        sec, n = q["section"], q["number"]
        body_q = q["content"]
        fig = fig_dir / f"{q['id']}.svg"
        if fig.exists(): body_q += f"\n\n![](试卷/2027押题卷/源稿/配图/{fig.name}){{宽=45%}}"
        body_a = q["answer"]
        afig = fig_dir / f"{q['id']}-答案.svg"
        if afig.exists(): body_a += f"\n\n![](试卷/2027押题卷/源稿/配图/{afig.name}){{宽=45%}}"
        title = re.sub(r"\s+", "", q["content"].split("\n")[0])[:18]
        notes = [comment("命题讲解要点", q.get("guide", "")), comment("命题依据", q.get("basis", "")),
                 "<!-- 迁移/预测题位：会做很厉害，不会也不必慌，讲保分思路 -->" if q.get("prediction") else ""]
        pages.append(page(len(pages) + 1, title, f"{SEC[sec]}.{n}", f"{q['points']}分", SEC_NAME[sec],
                          body_q, body_a, notes))
    return f"# 2027 重邮802押题卷第{k}套讲解\n\n" + "\n".join(pages)

def norm(s):
    s = re.sub(r"<!--.*?-->", "", s, flags=re.S)
    return re.sub(r"[\s`*=|>:#\-]+", "", s)

def check_handout(final_md, draft_md):
    """核对 Gemini 的讲义：草稿里原题/答案代码的每一行都必须原样出现在讲义的代码块里（允许分页拆开）。"""
    f = Path(final_md).read_text(encoding="utf-8"); d = Path(draft_md).read_text(encoding="utf-8")
    n = lambda s: re.sub(r"\s+", "", s)
    blocks = lambda t: re.findall(r"```(?:cpp|c)\n(.*?)```", t, flags=re.S)
    have = {n(l) for c in blocks(f) for l in c.split("\n") if n(l)}
    probs = []
    for code in blocks(d):
        lines = [l.strip() for l in code.split("\n") if n(l)]
        miss = [l for l in lines if n(l) not in have]
        if miss:
            probs.append(f"代码块「{lines[0][:40]}」有 {len(miss)} 行改动或缺失：" + " | ".join(miss[:5]))
    return probs

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    out = ROOT / "课程/课件/2026真题讲解/AI视频"; out.mkdir(parents=True, exist_ok=True)
    (out / "2026真题-讲义草稿.md").write_text(draft_2026(), encoding="utf-8")
    out2 = ROOT / "课程/课件/2027押题讲解/AI视频"; out2.mkdir(parents=True, exist_ok=True)
    for k in (1, 2, 3):
        (out2 / f"押题卷第{k}套-讲义草稿.md").write_text(draft_2027(k), encoding="utf-8")
    print("草稿已生成：", out, out2)
