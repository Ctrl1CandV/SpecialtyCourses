"""Read-only integrity check for C3, papers, lecture inputs and historical exports.

Uses only Python's standard library. Does not rebuild or modify deliverables.
An edited source/PPT/PDF is reported for review, never overwritten or re-signed.
"""
import hashlib
import json
from pathlib import Path
import posixpath
import re
import sys
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

ROOT = Path(__file__).resolve().parents[1]
C3_NAMESPACES = {'p': 'http://schemas.openxmlformats.org/presentationml/2006/main',
                 'a': 'http://schemas.openxmlformats.org/drawingml/2006/main'}
RELATIONSHIP_ID = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id'


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_hash(path, expected):
    if not path.is_file():
        raise ValueError(f'缺少文件：{path.relative_to(ROOT)}')
    if sha256(path) != expected:
        raise ValueError(f'文件已改动或版本不一致：{path.relative_to(ROOT)}')


def check_c3_presentation(path, pages, expected_animations):
    ns = C3_NAMESPACES
    with ZipFile(path) as package:
        presentation = ElementTree.fromstring(package.read('ppt/presentation.xml'))
        relationships = ElementTree.fromstring(package.read('ppt/_rels/presentation.xml.rels'))
        slide_targets = {item.get('Id'): item.get('Target') for item in relationships
                         if item.get('Type', '').endswith('/slide')}
        slide_parts = []
        for slide_id in presentation.findall('p:sldIdLst/p:sldId', ns):
            target = slide_targets[slide_id.attrib[RELATIONSHIP_ID]]
            part = target.lstrip('/') if target.startswith('/') else posixpath.normpath(f'ppt/{target}')
            slide_parts.append(part)
        declared_slides = {name for name in package.namelist()
                           if re.fullmatch(r'ppt/slides/slide\d+\.xml', name)}
        if len(slide_parts) != len(pages) or len(declared_slides) != len(pages) or set(slide_parts) != declared_slides:
            raise ValueError(f'{path.stem}页数或页面引用与清单不符')

        animations = {}
        for (number, title, _), part in zip(pages, slide_parts):
            slide = ElementTree.fromstring(package.read(part))
            if title not in [item.text for item in slide.findall('.//a:t', ns)]:
                raise ValueError(f'{path.stem} P{number} 的课件标题与讲稿不一致')
            timing = slide.find('p:timing', ns)
            if timing is not None:
                shapes = {shape.get('id') for shape in slide.findall('.//p:cNvPr', ns)}
                targets = {target.get('spid') for target in timing.findall('.//p:spTgt', ns)}
                if not targets or not targets <= shapes:
                    raise ValueError(f'{path.stem} P{number} 的动画目标无效')
                animations[number] = sum(node.get('nodeType') == 'clickEffect'
                                         for node in timing.findall('.//p:cTn', ns))
        if animations != expected_animations:
            raise ValueError(f'{path.stem}逐页点击动画与清单不符')

        for name in package.namelist():
            if not re.fullmatch(r'ppt/notesSlides/notesSlide\d+\.xml', name):
                continue
            note = ElementTree.fromstring(package.read(name))
            for shape in note.findall('.//p:sp', ns):
                placeholder = shape.find('p:nvSpPr/p:nvPr/p:ph', ns)
                if placeholder is not None and placeholder.get('type') == 'body':
                    if any((t.text or '').strip() for t in shape.findall('.//a:t', ns)):
                        raise ValueError(f'{path.stem}的{name}仍有讲稿备注正文')


def verify_c3():
    courses = ROOT / '课程/课件/C3'
    lessons = read_json(courses / '维护/成品核对.json')['lessons']
    expected_ids = ['C3-A-01', 'C3-A-02'] + [f'C3-B-{i:02}' for i in range(1, 8)]
    if sorted(row['id'] for row in lessons) != expected_ids:
        raise ValueError('C3课程清单不是当前九节课')
    for row in lessons:
        ident = row['id']
        directory = courses / ident
        for name, key in [('deck.yaml', 'source_sha256'),
                          ('备课资料.md', 'preparation_sha256'),
                          ('DeepSeek输入.md', 'deepseek_sha256'),
                          (f'{ident}-讲稿.md', 'lecture_sha256'),
                          (f'{ident}.pptx', 'pptx_sha256')]:
            check_hash(directory / name, row[key])
        check_hash(ROOT / '课程/素材/底图.jpg', row['background_sha256'])
        lecture = (directory / f'{ident}-讲稿.md').read_text(encoding='utf-8-sig')
        pages = re.findall(r'^## P(\d+) (.+?)（(?:约(\d+)分钟|不口播)）[ \t]*$', lecture, re.M)
        if [int(number) for number, _, _ in pages] != list(range(1, row['pages'] + 1)):
            raise ValueError(f'{ident}讲稿页序与清单不符')
        if f'{sum(int(minutes or 0) for _, _, minutes in pages)}min' != row['duration']:
            raise ValueError(f'{ident}讲稿估时与清单不符')
        check_c3_presentation(directory / f'{ident}.pptx', pages, row['animation_clicks'])
    animated_pages = sum(len(row['animation_clicks']) for row in lessons)
    clicks = sum(sum(row['animation_clicks'].values()) for row in lessons)
    print(f'C3：9节、{sum(r["pages"] for r in lessons)}页，动画{animated_pages}页、{clicks}个点击组。课件、讲稿及备课资料指纹一致。')


def verify():
    verify_c3()

    base = ROOT / '试卷/2027押题卷'
    papers = read_json(base / '审查/成卷核对.json')['papers']
    if sorted(row['paper'] for row in papers) != [1, 2, 3]:
        raise ValueError('押题卷清单不是当前三套卷')
    total = 0
    questions_by_paper = {}
    for row in papers:
        number = row['paper']
        source = base / '源稿' / f'第{number}套.json'
        check_hash(source, row['source_sha256'])
        data = read_json(source)
        qs = data['questions']
        if len(qs) != (24 if number == 1 else 25):
            raise ValueError(f'卷{number}题数不符')
        if [sum(q['points'] for q in qs if q['section'] == s)
                for s in ('I', 'II', 'III', 'IV')] != [20, 30, 70, 30]:
            raise ValueError(f'卷{number}分值不符')
        if len({q['id'] for q in qs}) != len(qs):
            raise ValueError(f'卷{number}存在重复题号')
        questions_by_paper[number] = [(q['id'], q['points']) for q in qs]
        for kind in ('试卷', '答案'):
            if not (base / '源稿' / kind / f'第{number}套{kind}.md').is_file():
                raise ValueError(f'卷{number}缺少{kind}可读源稿')
        if len(row['outputs']) != 2:
            raise ValueError(f'卷{number}PDF交付数量不符')
        for output in row['outputs']:
            path = base / output['file'].replace('\\', '/')
            check_hash(path, output['sha256'])
            if not path.read_bytes().startswith(b'%PDF-'):
                raise ValueError(f'PDF格式不符：{path.relative_to(ROOT)}')
        for q in qs:
            if q.get('figure') and not (base / '源稿/配图' / f'{q["id"]}.svg').is_file():
                raise ValueError(f'缺少配图：{q["id"]}')
        total += len(qs)
    if list((base / '源稿/讲解').glob('*.md')):
        raise ValueError('押题卷仍保留旧讲解稿')
    print(f'押题卷：3套、{total}题，题源与6份PDF指纹一致，各卷150分。')
    teaching = ROOT / '课程/课件/2027押题讲解'
    preparation = read_json(teaching / '备课材料核对.json')['papers']
    if sorted(row['paper'] for row in preparation) != [1, 2, 3]:
        raise ValueError('押题讲解备课清单不是当前三套卷')
    revision_file = teaching / '讲稿修订状态.json'
    revisions = {r['paper']: r for r in read_json(revision_file)['papers']} if revision_file.is_file() else {}
    pending = []
    for row in preparation:
        number = row['paper']
        check_hash(base / '源稿' / f'第{number}套.json', row['source_sha256'])
        check_hash(base / '成品/试卷' / f'重邮802押题卷第{number}套.pdf', row['student_sha256'])
        check_hash(base / '成品/答案' / f'重邮802押题卷第{number}套参考答案.pdf', row['answer_sha256'])
        check_hash(teaching / row['file'], row['sha256'])
        lecture = teaching / '讲稿' / f'押题卷第{number}套-讲稿.md'
        check_hash(lecture, row['lecture_sha256'])
        headings = re.findall(r'^## (P\d+-I{1,3}V?\d{2})｜学生卷第\d+页｜(\d+)分[ \t]*$',
                              lecture.read_text(encoding='utf-8-sig'), re.M)
        if [(ident, int(points)) for ident, points in headings] != questions_by_paper[number]:
            raise ValueError(f'押题卷第{number}套讲稿题序或分值与题源不符')
        if number in revisions:
            revision = revisions[number]
            if (row.get('lecture_status') != 'pending_revision'
                    or revision['status'] != 'pending_revision'
                    or revision['target_source_sha256'] != row['source_sha256']
                    or revision['base_lecture_sha256'] != row['lecture_sha256']
                    or revision['question_ids'] != row.get('pending_questions')
                    or revision['task_file'] != row.get('revision_task')):
                raise ValueError(f'卷{number}讲稿修订任务与当前底稿或题源不一致')
            question_ids = {ident for ident, _ in questions_by_paper[number]}
            if not revision['question_ids'] or not set(revision['question_ids']) <= question_ids:
                raise ValueError(f'卷{number}待修订题号无效')
            check_hash(teaching / row['revision_task'], row['revision_task_sha256'])
            pending.extend(revision['question_ids'])
        elif row.get('lecture_status') == 'pending_revision':
            raise ValueError(f'卷{number}缺少讲稿修订状态记录')
    prompts = ROOT / '课程/DeepSeek讲稿生成'
    for name in ('README.md', '主讲风格参考.md', 'C3逐页讲稿提示词.md', '押题PDF讲解提示词.md'):
        if not (prompts / name).is_file():
            raise ValueError(f'缺少DeepSeek生成资料：{name}')
    print('押题备课：3套材料绑定当前题源与6份PDF，讲稿文件题序、分值及文件指纹相符。')
    if pending:
        print('讲稿内容待DeepSeek修订并审定：' + '、'.join(pending) + '。上述文件核验通过不表示旧讲稿内容已同步。')
    official = ROOT / '课程/课件/2026真题讲解'
    official_record = read_json(official / '备课材料核对.json')
    for item in [official_record['student'], official_record['answer'], *official_record['inputs']]:
        check_hash(ROOT / item['path'], item['sha256'])
    expected = ([f'Z2026-I{i:02d}' for i in range(1, 6)]
                + [f'Z2026-II{i:02d}' for i in range(6, 16)]
                + [f'Z2026-III{i:02d}' for i in range(1, 9)]
                + [f'Z2026-IV{i:02d}' for i in range(1, 4)])
    official_text = (official / '2026真题-DeepSeek备课.md').read_text(encoding='utf-8')
    if (official_record['question_count'] != 26
            or [item['id'] for item in official_record['page_map']] != expected
            or re.findall(r'^## (Z2026-[IV]+\d{2}) ·', official_text, re.M) != expected):
        raise ValueError('2026真题备课题号或页码清单不完整')
    if official_record['status'] == 'awaiting_deepseek_generation':
        print('2026正式真题：26题备课及提示词与两份PDF绑定，完整讲稿待DeepSeek生成。')
    elif official_record['status'] == 'reviewed':
        lecture_record = official_record['lecture']
        lecture = ROOT / lecture_record['path']
        check_hash(lecture, lecture_record['sha256'])
        headings = re.findall(r'^## (Z2026-[IV]+\d{2})｜([^｜]+)｜试卷PDF第([\d—]+)页（印刷第([\d—]+)页）',
                              lecture.read_text(encoding='utf-8-sig'), re.M)
        page_map = [(item['id'], item['original_number'], item['student_pdf_pages'], item['student_printed_pages'])
                    for item in official_record['page_map']]
        if headings != page_map:
            raise ValueError('2026真题讲稿题号或页码与核对记录不符')
        print('2026正式真题：26题讲稿题号、双页码及文件指纹与备课记录相符。')
    archive = ROOT / '资料/历史参考/2026-10-04排版导出'
    records = read_json(archive / '存档核对.json')['files']
    for row in records:
        check_hash(archive / row['file'], row['sha256'])
    print(f'历史排版：{len(records)}份成品、源稿与维护依据原字节一致。')
    print('只核对版本和结构；不替代内容审校或实际放映。')


if __name__ == '__main__':
    try:
        verify()
    except (OSError, ValueError, KeyError, TypeError, BadZipFile, ElementTree.ParseError) as error:
        print(f'核对失败：{error}', file=sys.stderr)
        sys.exit(1)
