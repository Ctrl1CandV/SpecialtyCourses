# 工具

从项目根目录运行。Python环境需要reportlab、pypdf、pypdfium2、PyMuPDF、Pillow、PyYAML、python-pptx；Node依赖见本目录package.json和lockfile。

| 用途 | 入口 |
|---|---|
| 题库查询/导出/导入 | `python tools/题库/tiku.py` |
| 六套模拟卷交付核验 | `python tools/verify_exam_delivery.py` |
| 当前C3与2027押题交付核对 | `python -B tools/verify_current_delivery.py`，用Python标准库只读检查现行讲稿、课件与动画清单、试卷及备课材料 |
| 六套卷蓝图一致性核对 | `python tools/exam_blueprint.py` |
| 冲刺合集PDF生成与代码验证 | `python -B tools/build_sprint_collection.py`；`python -B tools/verify_sprint_collection.py`（需要g++，可用`--compiler`指定路径） |
| 历年真题详细解析与勘误 PDF 构建 | `python -B tools/build_past_exam_pdf.py <源稿.md> <候选.pdf>`，需要 Pygments、PyMuPDF 和 Chromium 浏览器；[构建与核对说明](../资料/重邮802真题/历年真题详细解析/README.md) |
| 旧设计种子验算（当前部分输入绑定已失效） | `verify_exam_seeds.py`；保留作历史核验来源，不自动重绑定 |
| 六套卷成品及MD生成 | `build_exam_papers.py`、`build_exam_answers.py`及配图脚本 |
| 登记新路径下的交付清单，不生成ZIP | `python tools/package_exam_delivery.py` |
| 2027三套押题试卷与答案生成 | `python tools/build_2027_prediction.py`（`--papers 1`选套；`--render`同时生成临时预览，仍会更新正式PDF与记录） |
| C3与押题讲解的DeepSeek输入 | 参见[生成说明](../课程/DeepSeek讲稿生成/README.md)，现成输入随各课程保存 |
| 去年三套押题答案生成 | `python tools/build_prediction_answers.py 一`（或二、三） |
| 押题答案算法功能验证 | `python tools/verify_prediction_algorithms.py` |
| 押题答案逐页渲染与边界检查 | `python tools/verify_prediction_layout.py 一`（或二、三） |
| 去年机构三套模拟答案生成 | `python tools/build_institution_mock_answers.py 一`（或二、三） |
| 模拟答案指纹、版面与六道C算法验算 | `python tools/verify_institution_mock_answers.py --render --algorithms`；算法验算需要GCC |
| 通用PPT生成 | `render-pptx.js`；内容规范见[CONTENT-SPEC.md](CONTENT-SPEC.md) |
| C3候选课件生成 | `node 课程/课件/C3/维护/render_c3.mjs C3-A-01`，使用@oai/artifact-tool，候选和DeepSeek输入写入临时区 |
| 分析候选课件的动画计划 | `python -B tools/anim_plan.py <候选.pptx> --verbose`，只读分析PPT，可用 `--json` 另存计划 |
| 向候选副本写入动画 | `python -B tools/apply_anim.py <候选副本.pptx>` 会改写传入文件的动画，`--dry` 可先预览计划，`--only 5,7,9` 可限定页码 |
| C2-B-pro旧构建来源和只读结构检查 | [c2b](c2b/)，先读[当前文件依据](../课程/课件/C2/C2-B-pro/当前文件依据.md) |
| AI 录课与试卷讲解 | [分段配音、画面导出与合成](ai_lecture/README.md) · [本地资产归档](../课程/AI录课/归档与复跑.md) |
| 主讲视频转写 | `transcribe.py` |

`check.js`会调用渲染器覆盖PPT。C3和已手改课件的版本核对使用对应只读工具。动画写入工具只对临时区候选副本使用，现行PPT中主讲已调整的动画以实际放映为准。

## 在另一台电脑继续维护

现行PPT、PDF和讲稿可直接打开审阅。重新生成候选时，在`tools/`运行`npm ci`安装锁定的Node依赖。2027押题PDF生成需要Python的reportlab、pypdf和Windows宋体、黑体，预览另需pypdfium2。代码验算需要支持C++17的g++，优先读取`CXX`或PATH中的`g++`，C3另支持`C3_GXX`。

C3候选使用Codex随附的`@oai/artifact-tool`及Presentations技能。新电脑有Codex时，通过工作区依赖工具查找本机运行库，按需设置`RUNTIME_NODE_MODULES`、`PRESENTATIONS_SKILL`、`C3_PYTHON`。C3生成器只产出候选，`--publish`已禁用。需更改成品时，逐页比较并保留现行PPT的手工动画。 [C3维护入口](../课程/课件/C3/README.md)

改题、改课后先执行对应数值和代码检查、逐页审阅及讲稿同步，再更新核对记录。只读校验用于发现版本差异。逐击效果和讲解节奏另做人工放映检查。`.gitattributes`保留参与指纹核对的文件原字节，避免跨电脑换行转换使指纹失配。

[project_paths.py](project_paths.py)集中定义业务目录并解析[目录迁移表](目录迁移.csv)中的历史出处。已审查JSON的内容哈希和原始路径不随搬家改写；新文档和新功能直接使用当前路径。临时编译、截图和中间产物写到`_tmp/`。
