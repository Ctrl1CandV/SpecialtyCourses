"""从已核验的正式卷和 JSON 生成三套可直接上传的押题备课材料。"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

from pypdf import PdfReader


ROOT = Path(__file__).resolve().parents[3]
PROMPTS = ROOT / "课程/DeepSeek讲稿生成"
PAPERS = ROOT / "试卷/2027押题卷"
OUTPUT = ROOT / "课程/课件/2027押题讲解"
SECTIONS = {
    "I": "一、程序阅读",
    "II": "二、填空",
    "III": "三、综合应用",
    "IV": "四、算法设计与分析",
}
QUESTION_MARK = re.compile(r"(?m)^[ \t]*(\d+)\s*[．.]\s*[（(](\d+)\s*分[）)]")
TABLE_ROWS = re.compile(r"(?m)(?:^\|[^\n]*\|\n?)+")


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def pdf_start_pages(path, questions, expected_pages):
    pages = PdfReader(path).pages
    if len(pages) != expected_pages:
        raise ValueError(f"{path.name} 页数与成卷记录不符")
    found = [
        (int(number), int(points), page_number)
        for page_number, page in enumerate(pages, 1)
        for number, points in QUESTION_MARK.findall(page.extract_text() or "")
    ]
    expected = [(q["number"], q["points"]) for q in questions]
    if [(number, points) for number, points, _ in found] != expected:
        raise ValueError(f"{path.name} 的题序或分值无法与 JSON 对齐")
    return {q["id"]: entry[2] for q, entry in zip(questions, found)}


def figure_text(figure):
    caption = figure.get("caption")
    title = f"图题为“{caption}”。" if caption else ""
    if figure["kind"] == "tree":
        descriptions = []
        for node, (left, right) in figure["children"].items():
            descriptions.append(f"{node} 的左孩子为 {left or '空'}、右孩子为 {right or '空'}")
        labels = "左边标0，右边标1。" if figure.get("branch_labels") else ""
        return title + f"根为 {figure['root']}。" + labels + "。".join(descriptions) + "。其余结点为叶结点。"
    if figure["kind"] == "forest":
        children = {}
        for parent, child in figure["edges"]:
            children.setdefault(parent, []).append(child)
        roots = "、".join(figure["roots"])
        descriptions = [f"{parent} 的孩子依次为{'、'.join(nodes)}" for parent, nodes in children.items()]
        return title + f"各树根从左至右为{roots}。" + "。".join(descriptions) + "。其余结点为叶结点。"
    if figure["kind"] == "graph":
        edge_label = "有向弧" if figure["directed"] else "无向边"
        arrow = "→" if figure["directed"] else "—"
        nodes = "、".join(figure["nodes"])
        edges = "、".join(f"{a}{arrow}{b}" + (f"（{values[0]}）" if values else "")
                         for a, b, *values in figure["edges"])
        if any(len(edge) > 2 for edge in figure["edges"]):
            edge_label += "及权值"
        return title + f"顶点为 {nodes}。{edge_label}为 {edges}。"
    raise ValueError(f"未知配图类型 {figure['kind']}")


def format_tables(text):
    return TABLE_ROWS.sub(lambda table: "\n" + table.group().rstrip("\n") + "\n\n", text).strip()


def document_for(record, instructions):
    number = record["paper"]
    source = PAPERS / "源稿" / f"第{number}套.json"
    source_hash = sha256(source)
    if source_hash != record["source_sha256"]:
        raise ValueError(f"第{number}套源稿尚未与正式 PDF 重新绑定")
    questions = json.loads(source.read_text(encoding="utf-8-sig"))["questions"]

    pdfs = {}
    for output in record["outputs"]:
        path = PAPERS / output["file"].replace("\\", "/")
        digest = sha256(path)
        if digest != output["sha256"]:
            raise ValueError(f"{path.name} 指纹与成卷记录不符")
        pdfs[path.parent.name] = (path, digest, pdf_start_pages(path, questions, output["pages"]))
    student, student_hash, student_pages = pdfs["试卷"]
    answer, answer_hash, answer_pages = pdfs["答案"]
    student_record = next(o for o in record["outputs"] if o["file"].endswith(student.name))
    writing_pages = {space["id"]: space["page"] for space in student_record["writing_spaces"]}

    lines = [
        f"# 2027 重邮 802 押题卷第{number}套｜DeepSeek 录制备课",
        "",
        f"随本文件上传《{student.name}》和《{answer.name}》。",
        "平板显示学生卷 PDF。页码从 PDF 第 1 页计。题号用于备课定位，口播可称“第三部分第几题”。",
        f"本卷 {len(questions)} 题，150 分，考试时间 180 分钟。",
        "",
        instructions,
        "",
        "## 卷面定位",
        "",
        "| 题号 | 分值 | 学生卷起始页 | 学生卷续答页 | 答案起始页 |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for q in questions:
        qid = q["id"]
        continuation = writing_pages.get(f"{qid}-续答", "—")
        lines.append(f"| {qid} | {q['points']} | {student_pages[qid]} | {continuation} | {answer_pages[qid]} |")

    section = None
    for q in questions:
        qid = q["id"]
        if section != q["section"]:
            section = q["section"]
            lines.extend(["", f"## {SECTIONS[section]}", ""])
        continuation = writing_pages.get(f"{qid}-续答")
        locate = f"学生卷第 {student_pages[qid]} 页，参考答案第 {answer_pages[qid]} 页"
        if continuation is not None:
            locate += f"，续答区在学生卷第 {continuation} 页"
        elif section == "II":
            end = 5 if q["number"] <= 5 else 10
            locate += f"，第 {writing_pages[f'P{number}-II{end:02d}-草算']} 页同组末尾有草算区"
        lines.extend([f"### {qid}｜{q['points']} 分", "", f"**定位**　{locate}。", ""])
        lines.extend(["**题面**", "", format_tables(q["content"]), ""])
        if figure := q.get("figure"):
            lines.extend(["**卷面图数据**", "", figure_text(figure), ""])
        lines.extend(["**批注与易错点备料**", "", format_tables(q["guide"]), ""])
        lines.extend(["**参考答案与推导**", "", format_tables(q["answer"]), ""])
        if figure := q.get("answer_figure"):
            lines.extend(["**答案配图数据**", "", figure_text(figure), ""])
        lines.extend(["**命题依据（教师备查）**", "", q["basis"], ""])

    lines.extend(
        [
            "## 版本核对（教师备查）",
            "",
            f"- 题源《{source.name}》 SHA-256 `{source_hash}`",
            f"- 学生卷 SHA-256 `{student_hash}`",
            f"- 参考答案 SHA-256 `{answer_hash}`",
        ]
    )
    return "\n".join(lines) + "\n", {
        "paper": number,
        "source_sha256": source_hash,
        "student_sha256": student_hash,
        "answer_sha256": answer_hash,
        "questions": len(questions),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="只比对已生成文件，不写入")
    args = parser.parse_args()
    records = json.loads((PAPERS / "审查/成卷核对.json").read_text(encoding="utf-8"))["papers"]
    if [row["paper"] for row in records] != [1, 2, 3]:
        raise ValueError("成卷核对记录必须按顺序列出三套卷")
    instructions = []
    for name in ("押题PDF讲解提示词.md", "主讲风格参考.md"):
        text = (PROMPTS / name).read_text(encoding="utf-8").strip()
        instructions.append(re.sub(r"(?m)^#{1,5}(?= )", lambda match: "#" + match.group(), text))
    generated = {}
    manifest = []
    revision_path = OUTPUT / "讲稿修订状态.json"
    revisions = {}
    if revision_path.is_file():
        revisions = {r["paper"]: r for r in json.loads(revision_path.read_text(encoding="utf-8"))["papers"]}
    for record in records:
        markdown, binding = document_for(record, "\n\n".join(instructions))
        name = f"第{binding['paper']}套-DeepSeek备课.md"
        generated[name] = markdown.encode("utf-8")
        binding.update(file=name, sha256=hashlib.sha256(generated[name]).hexdigest())
        lecture = OUTPUT / "讲稿" / f"押题卷第{binding['paper']}套-讲稿.md"
        if lecture.is_file():
            binding["lecture_sha256"] = sha256(lecture)
        if revision := revisions.get(binding["paper"]):
            if revision["status"] != "pending_revision":
                raise ValueError("修订状态仅登记尚未审定的讲稿，审定后移除对应记录")
            if (revision["target_source_sha256"] != binding["source_sha256"]
                    or revision["base_lecture_sha256"] != binding.get("lecture_sha256")):
                raise ValueError(f"第{binding['paper']}套题源或讲稿已变动，须先复核讲稿修订任务")
            task = OUTPUT / revision["task_file"]
            if not task.is_file():
                raise ValueError(f"缺少讲稿修订任务 {task.name}")
            binding.update(lecture_status="pending_revision",
                           pending_questions=revision["question_ids"],
                           revision_task=revision["task_file"],
                           revision_task_sha256=sha256(task))
        manifest.append(binding)
    generated["备课材料核对.json"] = (
        json.dumps({"papers": manifest}, ensure_ascii=False, indent=2) + "\n"
    ).encode("utf-8")

    if not args.check:
        OUTPUT.mkdir(parents=True, exist_ok=True)
    for name, content in generated.items():
        path = OUTPUT / name
        if args.check:
            if not path.is_file() or path.read_bytes() != content:
                raise ValueError(f"{name} 与现行题源、PDF、提示词或讲稿不一致")
        else:
            path.write_bytes(content)
        print(name)


if __name__ == "__main__":
    main()
