"""Render the supplied 2026 paper's answer manuscript with project PDF styles."""
from pathlib import Path
import re
import sys

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.platypus import CondPageBreak, PageBreak, Paragraph, SimpleDocTemplate

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools"))
from build_2027_prediction import blocks, init, normalize, rich, styles


def render(source, output):
    init()
    st = styles()
    st["q"].fontSize = 11.4
    st["q"].spaceBefore = 10
    st["q"].textColor = colors.HexColor("#233B52")
    st["section"].fontSize = 14
    st["section"].textColor = colors.HexColor("#1E3B53")
    st["body"].leading = 15
    st["body"].spaceAfter = 6
    st["code"].leading = 10.2
    breaks = {1: {4}, 3: {2, 3, 5, 6, 8}, 4: {2, 3}}
    text = source.read_text(encoding="utf-8-sig")
    available = set(pdfmetrics.getFont("PredSong").face.charToGlyph)
    missing = {c for c in normalize(text) if ord(c) > 32 and ord(c) not in available}
    if missing:
        raise ValueError(f"字体缺字：{''.join(sorted(missing))}")

    story = []
    section_count = 0
    lines = re.split(r"(?m)^(#{1,3} .+)$", text)
    for i in range(1, len(lines), 2):
        heading, body = lines[i], lines[i + 1]
        if heading.startswith("# "):
            story.append(Paragraph(rich(heading[2:]), st["title"]))
        elif heading.startswith("## "):
            if section_count:
                story.append(PageBreak())
            section_count += 1
            story.append(Paragraph(rich(heading[3:]), st["section"]))
        else:
            number = int(re.match(r"### (\d+)\.", heading)[1])
            if number in breaks.get(section_count, set()):
                story.append(PageBreak())
            else:
                story.append(CondPageBreak(70))
            story.append(Paragraph(rich(heading[4:]), st["q"]))
        if section_count == 4:
            body = re.sub(r"(?ms)^```c\n(.*?)^```$", lambda m: "```c\n" + "\n".join(
                line for line in m[1].splitlines() if line.strip()
            ) + "\n```", body)
        story.extend(blocks(body, st, table_padding=3.5))
    if section_count != 4:
        raise ValueError(f"预期 4 个大题，实有 {section_count}")

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setStrokeColor(colors.HexColor("#C9D4DE"))
        canvas.setLineWidth(0.5)
        canvas.line(19*mm, 14*mm, A4[0]-19*mm, 14*mm)
        canvas.setFont("PredSong", 9)
        canvas.setFillColor(colors.HexColor("#435566"))
        canvas.drawString(19*mm, 9*mm, "重邮 2026 年 802 数据结构真题参考答案")
        canvas.drawRightString(A4[0]-19*mm, 9*mm, f"第 {doc.page} 页")
        canvas.restoreState()

    output.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(
        str(output), pagesize=A4, leftMargin=19*mm, rightMargin=19*mm,
        topMargin=16*mm, bottomMargin=18*mm,
        title="重邮 2026 年 802 数据结构真题参考答案",
    )
    doc.build(story, onFirstPage=footer, onLaterPages=footer)


if __name__ == "__main__":
    render(Path(sys.argv[1]), Path(sys.argv[2]))
