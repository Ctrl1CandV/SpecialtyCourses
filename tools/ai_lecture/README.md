# AI 录课视频管线

把「PPT + 讲稿」合成为主讲克隆声音讲解、带点击动画和红笔批注的录课视频。
讲稿写法见 `课程/AI录课/给Gemini的讲稿改写说明.md` 第 5 节；节奏和笔迹要求见 `课程/AI录课/给Claude的视频合成调整说明.md`。
成片索引、私有声音配置、依赖和归档复跑方法见 [AI 录课归档与复跑](../../课程/AI录课/归档与复跑.md)。

## 四步

工作目录建议放 `_tmp/ai_lecture/<课号>/`（不进 Git）。以 C3-A-02 为例：

```powershell
# 1. 讲稿 → script.json 和人工核对用的 口播核对.txt（任意 Python）
python tools/ai_lecture/parse_lecture.py 课程/课件/C3/C3-A-02/C3-A-02-讲稿.md _tmp/ai_lecture/C3-A-02

# 2. PPT → 每一击的画面 slides/s{页}_c{击}.png 和批注坐标 geo.json（系统 Python，需要 PowerPoint 与 pywin32）
python tools/ai_lecture/export_ppt.py 课程/课件/C3/C3-A-02/C3-A-02.pptx _tmp/ai_lecture/C3-A-02

# 3. 克隆配音（videovoice 环境；只重做文字变了的段；--only 指定段号）
$voicePython = Join-Path $env:USERPROFILE '.conda/envs/videovoice/python.exe'
& $voicePython -I tools/ai_lecture/tts_run.py _tmp/ai_lecture/C3-A-02

# 4. 合成视频（_tmp/ai_lecture/.venv；--pages 只做部分页，--events 只打印时间线，--preview 输出指定秒的画面）
_tmp/ai_lecture/.venv/Scripts/python.exe tools/ai_lecture/render.py _tmp/ai_lecture/C3-A-02 --out _tmp/ai_lecture/C3-A-02/成片.mp4
```

每一步的警告都要看：点击数和 PPT 动画数对不上、批注原文在 PPT 里找不到、可能读错的符号，以及会读得别扭的写法（整行代码、指针星号、单个 `&`、printf）。

读法约定：两边带空格的 `s -> a` 读“s 到 a”（图的弧、路径），`p->next` 读“p 的 next”；`【箭头：A -> B】` 只在 `->` 两边带空格时拆成两端。

## 各文件

| 文件 | 作用 |
|---|---|
| `speak.py` | 代码、公式转口语读法（`O(n+M)` → “O n 加 M”，`a[i]` → “a i”） |
| `parse_lecture.py` | 解析讲稿标记；在“——”处切开，便于自纠前急停；识别【题外话】段落；按实测 380 字/分估算成片时长 |
| `export_ppt.py` | 只支持“出现”动画；跨行原文按行给框；`【箭头：A -> B】` 两端都定位；同一原文出现多处时，整框正好是这段文字的优先、页脚页码最后、箭头终点取离起点最近的 |
| `本地归档/声音/voices.json` | 私有克隆声音配置，默认 A（主讲选定） |
| `tts_run.py` | VoxCPM2 克隆 + faster-whisper 回听，念错重试 |
| `render.py` | 停顿分级、点击/翻页节奏、手写板笔迹与笔尖移动、轻微变速、混音与编码 |

## 节奏参数（render.py，按调整说明定稿版）

- 句尾 0.45–0.80s，段落 1.10–1.80s，问句再加 0.1–0.35s，偶尔多停 0.15–0.4s。
- 显式【停顿X秒】±0.25s；“——”自纠前 0.18–0.30s。
- 点击前 0.35–0.55s，出画后 0.45–0.75s 再开口；页尾 2.00–2.80s，翻页后 1.50–2.20s（2026-11-23 主讲觉得翻页太赶，从 1.2–1.9 / 0.8–1.25 拉长）。
- 划线按 200–280px/s，限 0.50–0.90s；箭头杆 0.45–0.70s，两翼各 0.10–0.14s。以上所有笔画（含手写字和笔画间隔）再整体放慢 1.45–1.75 倍（`INK_SLOW`，主讲 2026-11-23 要求写字划线更慢）。
- 下笔时间在关键词前 0.10s 到后 0.35s；两处笔迹至少隔 0.5–0.9s。
- 配音基准 0.95 倍速（`--tempo`），按内容快慢变化：划了重点、讲代码变量、一步步推演、“核心/本质/说白了”的句子快 5%–12%，页首铺垫和设问慢一点，与前后句平滑；每页整体再漂移 ±1.5%。题外话 0.94–0.97 倍基准，进题外话前多停 0.3–0.6s。
- 每页最多 2 句提醒/反例/小结句“压低放慢”（0.88–0.92 倍速，降约 0.4 个半音，保留共振峰，−1dB）。
- 句内停顿轻拉：短停顿 ×1.15–1.35，长停顿 ×1.0–1.15，偶尔多停 0.2–0.4s。整片停顿占比约 29%（主讲实测 21–25%，句间停顿已经给够，不再往上加）。
- 换气：句间空隙 ≥1s 时 45%、0.55–1s 时 25% 放一个主讲本人的吸气声（`课程/AI录课/本地归档/声音/breath/`，由 `breath_lib.py` 截取，只用谱线弱的 17 个），电平按源录音换算再降 2–6dB；底噪用真实房间底噪，比人声低 51dB。
- 响度两遍标准化到 −16 LUFS、峰值 −1.5dB。`--legacy` 回到 v4 做法（无句内拉伸、无换气、合成噪声）。
- 末尾不口播的页（如课后答案）停留 6 秒。
- 随机数按内容固定，重复渲染结果一致；换 `--seed` 换一套。

改进依据和试听记录见 `课程/AI录课/Claude合成改进计划.md` 第 6 节。

## 试卷讲解：PDF 画面代替 PPT

试卷讲解用一份 A4 竖版、排成试卷样子的讲解 PDF 当画面（原题照卷面排，题下写参考答案和要点，没有动画），视频里镜头上下滚动（主讲 2026-11-28 定，旧的 16:9 版用 `--slides`）。讲稿格式不变、不写【点击】，`## P{n}` 对应讲义的一节。写作要求见 `课程/AI录课/给Gemini的试卷讲解说明.md`。

```powershell
# 0. 从源稿生成每题一页的讲义草稿（原题、答案逐字取自源稿）
python tools/ai_lecture/draft_exam_handout.py
# 1. 讲义.md → A4 试卷版 PDF（本机 Edge 无头打印，约 3 秒），检查代码横向溢出和每节的定位标记
python tools/ai_lecture/build_exam_pdf.py 课程/课件/2026真题讲解/AI视频/2026真题-讲义.md
# 2. 代替 export_ppt.py：竖版 PDF → slides/paper_*.png（纸宽 1500px）和 geo.json（长卷坐标、每节上下沿；批注只在本节范围内按文字定位）
python tools/ai_lecture/export_pdf.py <讲义.pdf> <工作目录>
```

之后的配音和合成与课程相同。讲义源里的 ```` ```tree ````、```` ```heap ````、```` ```graph ```` 会画成矢量图，结点文字可以直接被批注定位。

试卷版的镜头（render.py 读到 geo.json 里的 `scroll` 自动启用）：换节时把节首滚到画面上方；要划的地方不在画面 10%–90% 内就先滚过去，只滚到够用（往下滚时目标落在 3/4 处，往上滚落在 1/4 处），滚动 0.6–1.5 秒、和笔迹不重叠；滚动时笔尖停在屏幕原处。笔迹留在纸上随纸滚走。

## 稳重版声音（2026-11-28）

主讲觉得“偏急促偏高昂”的句子太多。先在 videovoice 环境量每段的音高和语速：

```powershell
$voicePython = Join-Path $env:USERPROFILE '.conda/envs/videovoice/python.exe'
& $voicePython -I tools/ai_lecture/prosody.py _tmp/ai_lecture/2026真题
```

render.py 读 `tts/prosody.json`：中位基频高于 152Hz（主讲参考音约 151Hz）的段往回拉 65%，最多降 1.6 个半音（保留共振峰）；成片语速超过 370 字/分的部分压掉 65%；核心句提速从 5%–12% 降到 2%–7%；“压低放慢”句每页最多 3 句。C3 已交付课程重渲染时加 `--no-calm`，保持原来的声音。
