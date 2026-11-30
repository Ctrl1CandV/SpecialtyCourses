"""把幻灯片状态图 + 克隆配音 + 模拟笔迹合成为讲课视频（模拟“手写板 + 电脑 PPT 放映”）。

用法（.venv：numpy、opencv-python-headless、pillow、soundfile；需 ffmpeg）:
  python render.py <工作目录> [--pages 3,4] [--out 视频.mp4] [--preview t1,t2] [--events] [--seed 7]
依赖工作目录里的 script.json（parse_lecture.py）、geo.json 与 slides/（export_ppt.py）、tts/（tts_run.py）。

节奏规则见《课程/AI录课/给Claude的视频合成调整说明.md》第 2、3 节：
停顿分级取随机区间；点击“先出画面再开口”；翻页前后留白；自纠破折号前急停；
红笔只画讲稿标出的【划】【箭头】，笔速接近手写板，笔尖在下笔前后才移动，其余时间静止。
"""
import argparse, json, math, os, random, re, subprocess, sys, zlib
import numpy as np, cv2, soundfile as sf
from PIL import Image, ImageDraw, ImageFont

def imread(path):
    """cv2.imread 在 Windows 上读不了中文路径（如 _tmp/ai_lecture/2026真题），先按字节读再解码。"""
    return cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)

def imwrite(path, img, params=()):
    ok, buf = cv2.imencode(os.path.splitext(path)[1], img, list(params))
    if ok: buf.tofile(path)
    return ok

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
FPS, W, H = 30, 1920, 1080
INK = (38, 28, 222)            # BGR，PPT 红笔
HL = (90, 235, 255)            # BGR 荧光黄
INK_W = 3                      # 笔迹粗细（像素，1080p）
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
LEGACY_ASSETS = os.path.join(ROOT, "_tmp", "ai_lecture")
HANZI = os.path.join(HERE, "node_modules", "hanzi-writer-data")
if not os.path.isdir(HANZI):
    HANZI = os.path.join(LEGACY_ASSETS, "node_modules", "hanzi-writer-data")
LATIN_FONT = "C:/Windows/Fonts/Inkfree.ttf"

ap = argparse.ArgumentParser()
ap.add_argument("work"); ap.add_argument("--pages", default=""); ap.add_argument("--out")
ap.add_argument("--preview", default=""); ap.add_argument("--events", action="store_true")
ap.add_argument("--seed", type=int, default=7)
ap.add_argument("--tempo", type=float, default=0.95, help="基准语速；核心内容在此基础上快 5%–12%，铺垫和题外话慢一些")
ap.add_argument("--legacy", action="store_true", help="旧版 v4：不还原句内停顿、不加换气、合成噪声")
ap.add_argument("--no-calm", dest="calm", action="store_false",
                help="不做 2026-11-28 的“稳重”处理（C3 已交付课程重渲染时用，保持原声音）")
A = ap.parse_args()
BREATH_DIR = os.path.join(ROOT, "课程", "AI录课", "本地归档", "声音", "breath")
if not os.path.isfile(os.path.join(BREATH_DIR, "level.json")):
    BREATH_DIR = os.path.join(LEGACY_ASSETS, "breath")
WORK = A.work
S = json.load(open(os.path.join(WORK, "script.json"), encoding="utf-8"))
G = json.load(open(os.path.join(WORK, "geo.json"), encoding="utf-8"))
MAN = json.load(open(os.path.join(WORK, "tts", "manifest.json"), encoding="utf-8"))
K = W / G["slide_w"]
SCROLL = G.get("scroll")       # 试卷版：A4 页上下拼成长卷，镜头上下滚动（export_pdf.py 竖版 PDF）
PAGES = [int(x) for x in A.pages.split(",") if x]
SLIDES = [sl for sl in S["slides"] if sl["spoken"] and (not PAGES or sl["slide"] in PAGES)]

def R(*key):
    """按内容确定的随机数：同一份讲稿每次渲染结果一致，换 --seed 换一套。"""
    return random.Random(zlib.crc32(("|".join(map(str, key)) + str(A.seed)).encode()))

def ease(u):           # 最小加加速度曲线：起落慢、中间快
    u = min(1.0, max(0.0, u)); return u * u * u * (10 - 15 * u + 6 * u * u)

def hand(u, skew):
    """手写速度曲线：起笔稍快、收笔拖一点（skew<1），不是对称的匀加减速。"""
    u = min(1.0, max(0.0, u)); return ease(u ** skew) * 0.82 + u * 0.18

def rng_range(rnd, lo, hi):
    """区间内取值但偏向中段（三角分布），偶尔贴边，避免看起来是均匀随机。"""
    return rnd.triangular(lo, hi, lo + (hi - lo) * rnd.uniform(0.3, 0.6))

# ------------------------------------------------------------------ 几何工具
def chaikin(pts, n=2):
    pts = np.asarray(pts, float)
    for _ in range(n):
        if len(pts) < 3: break
        q = 0.75 * pts[:-1] + 0.25 * pts[1:]; r = 0.25 * pts[:-1] + 0.75 * pts[1:]
        mid = np.empty((len(q) * 2, 2)); mid[0::2] = q; mid[1::2] = r
        pts = np.vstack([pts[:1], mid, pts[-1:]])
    return pts

def resample(pts, step=2.0):
    pts = np.asarray(pts, float)
    seg = np.linalg.norm(np.diff(pts, axis=0), axis=1)
    L = np.concatenate([[0], np.cumsum(seg)])
    if L[-1] < 1e-6: return pts
    u = np.linspace(0, L[-1], max(2, int(L[-1] / step)))
    return np.stack([np.interp(u, L, pts[:, 0]), np.interp(u, L, pts[:, 1])], 1)

def jitter(pts, amp, rnd):
    pts = np.asarray(pts, float).copy()
    if len(pts) > 2:
        pts[1:-1] += np.array([[rnd.uniform(-amp, amp), rnd.uniform(-amp, amp)] for _ in range(len(pts) - 2)])
    return pts

def wobble(pts, amp, rnd):
    """沿法线方向叠加低频起伏（手腕的慢抖），比逐点噪声更像真手。"""
    pts = resample(pts, 2.0)
    if len(pts) < 3: return pts
    d = np.gradient(pts, axis=0); n = np.stack([-d[:, 1], d[:, 0]], 1)
    n /= (np.linalg.norm(n, axis=1, keepdims=True) + 1e-9)
    u = np.linspace(0, 1, len(pts))
    off = sum(amp * rnd.uniform(0.4, 1.0) * np.sin(2 * math.pi * (f * u) + rnd.uniform(0, 6.3)) for f in (0.7, 1.6, 3.1))
    return pts + n * off[:, None]

def plen(pts):
    return float(np.sum(np.linalg.norm(np.diff(np.asarray(pts, float), axis=0), axis=1)))

def px(b, pad=0):
    x, y, w, h = [v * K for v in b]
    return x - pad, y - pad, w + 2 * pad, h + 2 * pad

class Stroke:
    def __init__(self, pts, dur, kind="ink", width=INK_W, img=None, skew=None, rnd=None):
        self.pts = resample(pts) if pts is not None else None
        self.dur, self.kind, self.width, self.img = dur, kind, width, img
        self.skew = skew if skew is not None else (rnd.uniform(0.78, 0.95) if rnd else 0.88)
        self.t0 = 0.0; self.fade = None; self.gap = 0.1
    def start(self):
        if self.kind == "glyph": a, gx, gy = self.img; return (gx, gy + a.shape[0] * 0.6)
        return tuple(self.pts[0])
    def prog(self, u):
        return hand(u, self.skew)
    def at(self, u):
        u = self.prog(u)
        if self.kind == "glyph": a, gx, gy = self.img; return (gx + a.shape[1] * u, gy + a.shape[0] * 0.6)
        return tuple(self.pts[min(len(self.pts) - 1, int(round(u * (len(self.pts) - 1))))])

# ------------------------------------------------------------------ 空白处摆放
_blank, _blank_oy = {}, {}
def blank_map(s):
    """可写字的空白区。幻灯片版是整页；试卷版是这一节在长卷上的范围（_blank_oy 记它的上沿），纸面外不写。"""
    if s not in _blank:
        if SCROLL:
            g = G["slides"][str(s)]; oy = max(0, int(g["y0"]) - 200)
            img = compose(oy, int(g["y1"]) + 200 - oy)
            ink = (cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) < 235).astype(np.uint8)
            x0 = int(SCROLL["x0"]); ink[:, :x0 + 40] = 1; ink[:, x0 + SCROLL["w"] - 40:] = 1
            _blank_oy[s] = oy
        else:
            n = G["slides"][str(s)]["nclick"]
            g = cv2.cvtColor(imread(os.path.join(WORK, "slides", f"s{s}_c{n}.png")), cv2.COLOR_BGR2GRAY)
            ink = (g < 235).astype(np.uint8)
            ink[:int(H * 0.12)] = 1; ink[int(H * 0.93):] = 1          # 机构页眉页脚
            _blank_oy[s] = 0
        _blank[s] = cv2.dilate(ink, np.ones((13, 13), np.uint8))
    return _blank[s]

def free_segment(s, p0, p1):
    occ = blank_map(s); oy = _blank_oy[s]
    for u in np.linspace(0, 1, 25):
        x, y = int(p0[0] + (p1[0] - p0[0]) * u), int(p0[1] + (p1[1] - p0[1]) * u) - oy
        if not (40 <= x < W - 40 and 0 <= y < occ.shape[0]) or occ[y, x]: return False
    return True

def find_blank(s, w, h, near, taken):
    occ = blank_map(s).copy(); oy = _blank_oy[s]
    for (x, y, ww, hh) in taken:
        occ[max(0, int(y) - oy):max(0, int(y + hh) - oy), max(0, int(x)):int(x + ww)] = 1
    nx, ny, nw, nh = near
    cands = [(nx + nw + 30, ny + nh / 2 - h / 2), (nx, ny + nh + 18), (nx + nw * 0.4, ny + nh + 18),
             (nx + nw + 30, ny + nh + 10), (nx - w - 30, ny + nh / 2 - h / 2)]
    for yy in range(int(ny - 200), int(ny + 500), 40):
        for xx in range(120, W - 120, 60):
            cands.append((xx, yy))
    for (x, y) in cands:
        x, y = int(x), int(y)
        if x < 60 or y - oy < 0 or x + w > W - 60 or y + h - oy > occ.shape[0]: continue
        if occ[y - oy:y - oy + int(h), x:x + int(w)].any(): continue
        return x, y
    return None

# ------------------------------------------------------------------ 试卷版长卷与镜头
_paper = {}
def compose(y, h=H):
    """长卷上从 y 开始、高 h 的一段画面：灰底上放纸页，纸边加一点阴影。"""
    bg = SCROLL["bg"]; x0 = int(SCROLL["x0"])
    out = np.empty((h, W, 3), np.uint8); out[:] = bg
    for k, pg in enumerate(SCROLL["pages"]):
        top, ph = int(pg["y"]), int(pg["h"])
        if top + ph + 8 <= y or top >= y + h: continue
        if k not in _paper: _paper[k] = imread(os.path.join(WORK, "slides", pg["file"]))
        img = _paper[k]; pw = img.shape[1]
        a, b = max(top, y), min(top + ph, y + h)
        sa, sb = max(top + 5, y), min(top + ph + 5, y + h)        # 阴影：右下偏 5px
        if sb > sa: out[sa - y:sb - y, x0 + 5:x0 + pw + 5] = (np.array(bg) * 0.82).astype(np.uint8)
        if b > a: out[a - y:b - y, x0:x0 + pw] = img[a - top:b - top]
    return out

CAM = []                      # (t0, t1, y_from, y_to) 镜头滚动，互不重叠
def cam_y(t):
    y = 0.0
    for (t0, t1, ya, yb) in CAM:
        if t < t0: return y
        if t <= t1: return ya + (yb - ya) * ease((t - t0) / max(1e-6, t1 - t0))
        y = yb
    return y

def scroll_dur(d, rnd):
    return min(1.5, max(0.6, 0.55 + 0.22 * math.log2(1 + abs(d) / 250))) * rnd.uniform(0.95, 1.1)

def clamp_y(y):
    return float(min(max(0.0, y), max(0.0, SCROLL["strip_h"] - H)))

# ------------------------------------------------------------------ 各类批注（返回笔画；时长按手写板实测：划线 220–300px/s）
def underline_one(x, y, w, h, rnd):
    yy = y + h + rnd.uniform(3, 7)
    x0 = x + rnd.uniform(-10, 4); x1 = x + w + rnd.uniform(-4, 14)
    rise = -min(math.tan(math.radians(rnd.uniform(0.2, 1.6))) * (x1 - x0), rnd.uniform(2.5, 6))   # 右手划线略往上走，长线也不超过几像素
    sag = rnd.uniform(-1.0, 2.5)
    n = 12
    pts = [(x0 + (x1 - x0) * i / n, yy + rise * i / n + sag * math.sin(math.pi * i / n)) for i in range(n + 1)]
    # 落笔小钩、收笔轻挑
    hook = [(x0 - rnd.uniform(1, 4), yy - rnd.uniform(1.5, 4))]
    flick = [(x1 + rnd.uniform(3, 8), yy + rise - rnd.uniform(1, 4))]
    pts = chaikin(np.vstack([hook, pts, flick]), 2)
    pts = wobble(pts, rnd.uniform(0.4, 0.9), rnd)
    L = plen(pts)
    dur = min(0.90, max(0.50, L / rnd.uniform(200, 280)))
    return Stroke(pts, dur, rnd=rnd)

def mk_underline(a, rnd):
    lines = a["geo"].get("lines")
    if lines:
        lines = [l for l in lines if l[2] * K > 45] or [max(lines, key=lambda l: l[2])]
        out = []
        for l in lines:
            st = underline_one(*px(l), rnd); st.gap = rnd.uniform(0.18, 0.32); out.append(st)
        return out
    return [underline_one(*px(a["geo"]["box"]), rnd)]

def arrow_strokes(tail, tip, rnd, bend):
    tail, tip = np.array(tail, float), np.array(tip, float)
    d = tip - tail; L = np.linalg.norm(d); d /= L; n = np.array([-d[1], d[0]])
    mid = (tail + tip) / 2 + n * bend * L
    shaft = chaikin([tail, mid, tip], 4)
    shaft = wobble(shaft, rnd.uniform(0.3, 0.8), rnd)
    # 箭头方向按箭杆末端切线
    e = shaft[-1] - shaft[-6]; e /= np.linalg.norm(e) + 1e-9; m = np.array([-e[1], e[0]])
    tip = shaft[-1]
    lw = rnd.uniform(16, 24); a1 = math.radians(rnd.uniform(24, 36)); a2 = math.radians(rnd.uniform(24, 36))
    w1 = tip - e * lw * math.cos(a1) + m * lw * math.sin(a1)
    w2 = tip - e * lw * rnd.uniform(0.85, 1.1) * math.cos(a2) - m * lw * math.sin(a2)
    s1 = Stroke(shaft, rnd.uniform(0.45, 0.70), rnd=rnd)
    s2 = Stroke(chaikin([w1, (w1 + tip) / 2 + m * rnd.uniform(-1, 1), tip + e * rnd.uniform(0, 2)], 2), rnd.uniform(0.10, 0.14), rnd=rnd)
    s3 = Stroke(chaikin([tip + rnd.uniform(-1.5, 1.5), (tip + w2) / 2, w2], 2), rnd.uniform(0.10, 0.14), rnd=rnd)
    s2.gap = rnd.uniform(0.05, 0.09); s3.gap = rnd.uniform(0.04, 0.08)
    return [s1, s2, s3]

def mk_arrow(a, rnd):
    """单目标：从附近空白处画一支短箭头指向原文的一端（长行指向行首或行尾），箭头尖停在文字/框外。"""
    x, y, w, h = px(a["geo"].get("outer") or a["geo"]["box"], 2 if a["geo"].get("outer") else 0)
    s = a["slide"]; occ = blank_map(s)
    cy = y + h / 2; e = min(w * 0.25, 40)
    # (锚点, 方向角)：锚点在文字边缘，方向是箭头从哪边来
    cands = [((x, cy), 215), ((x, cy), 145), ((x + w, cy), 330), ((x + w, cy), 30), ((x + w, cy), 0),
             ((x + e, y + h), 240), ((x + e, y), 120), ((x, cy), 180), ((x + w - e, y + h), 300), ((x + w - e, y), 60)]
    L = rnd.uniform(85, 125); best = None
    for rank, (anc, ang) in enumerate(cands):
        d = np.array([math.cos(math.radians(ang)), -math.sin(math.radians(ang))]); anc = np.array(anc, float)
        tip = None
        for r in np.arange(3, 120, 2):                 # 从锚点往外走出所在的框，再留 4px
            q = anc + d * r
            if not (40 <= q[0] < W - 40 and 0 <= q[1] < H): break
            if not occ[int(q[1]), int(q[0])]: tip = anc + d * (r + 4); break
        if tip is None: continue
        tail = tip + d * L
        free = np.mean([0 <= int(p_[1]) < H and 40 <= int(p_[0]) < W - 40 and not occ[int(p_[1]), int(p_[0])]
                        for p_ in (tip + (tail - tip) * u for u in np.linspace(0.05, 1, 20))])
        score = free - 0.02 * rank - 0.004 * np.linalg.norm(tip - anc)
        if best is None or score > best[0]: best = (score, tip, tail)
    if best is None:
        tip = (x - 8, cy); tail = (tip[0] - L, tip[1] + L * 0.45)
    else:
        _, tip, tail = best
    return arrow_strokes(tail, tip, rnd, rnd.uniform(-0.12, 0.12))

def mk_arrow2(a, rnd):
    """双目标：从 A 画一条弧线箭头指向 B。"""
    ax, ay, aw, ah = px(a["geo"].get("outer") or a["geo"]["box"]); bx, by, bw, bh = px(a["geo"].get("outer2") or a["geo"]["box2"])
    ac = np.array([ax + aw / 2, ay + ah / 2]); bc = np.array([bx + bw / 2, by + bh / 2])
    def edge(c, w, h, toward, pad):
        d = toward - c; t = min((w / 2 + pad) / (abs(d[0]) + 1e-9), (h / 2 + pad) / (abs(d[1]) + 1e-9))
        return c + d * t
    tail = edge(ac, aw * 0.8, ah, bc, rnd.uniform(6, 12)); tip = edge(bc, bw, bh, ac, rnd.uniform(9, 13))
    # 弧线往空白多的一侧弯，尽量不压过中间的格子
    mag = rnd.uniform(0.18, 0.28); occ = blank_map(a["slide"]); best = None
    for sgn in (1, -1):
        dd = tip - tail; nn = np.array([-dd[1], dd[0]]) / (np.linalg.norm(dd) + 1e-9)
        mid = (tail + tip) / 2 + nn * sgn * mag * np.linalg.norm(dd)
        pts = [(1 - u) ** 2 * tail + 2 * (1 - u) * u * mid + u * u * tip for u in np.linspace(0.15, 0.85, 30)]
        hit = sum(1 for q in pts if 0 <= int(q[1]) < H and 0 <= int(q[0]) < W and occ[int(q[1]), int(q[0])])
        if best is None or hit < best[0]: best = (hit, sgn)
    st = arrow_strokes(tail, tip, rnd, best[1] * mag)
    st[0].dur = min(0.75, max(0.45, plen(st[0].pts) / rnd.uniform(380, 480)))
    return st

def mk_wavy(a, rnd):
    x, y, w, h = px(a["geo"]["box"]); yy = y + h + 5; n = max(8, int(w / 9))
    pts = chaikin([(x + w * i / n, yy + 4 * math.sin(i * math.pi / 2) + rnd.uniform(-0.8, 0.8)) for i in range(n + 1)], 2)
    return [Stroke(pts, max(0.85, min(1.35, 0.5 + w / 420)), rnd=rnd)]

def mk_circle(a, rnd):
    x, y, w, h = px(a["geo"]["box"], 3)
    cx, cy, rx, ry = x + w / 2, y + h / 2, w / 2 + 8, h / 2 + 9
    a0 = math.radians(rnd.uniform(195, 220)); sw = math.radians(rnd.uniform(370, 395)); ph = rnd.uniform(0, 3)
    pts = [(cx + rx * (1 + 0.07 * math.sin(u * 5 + ph) + 0.06 * u) * math.cos(a0 - sw * u),
            cy + ry * (1 + 0.07 * math.sin(u * 5 + ph) + 0.06 * u) * math.sin(a0 - sw * u)) for u in np.linspace(0, 1, 61)]
    return [Stroke(pts, max(0.85, min(1.35, 0.5 + plen(pts) / 1500)), rnd=rnd)]

def mk_box(a, rnd):
    x, y, w, h = px(a["geo"]["box"], 7); j = lambda: rnd.uniform(-2.5, 2.5)
    p = [(x + j(), y + j()), (x + w + j(), y + j()), (x + w + j(), y + h + j()), (x + j(), y + h + j()), (x + 8, y - 1)]
    pts = chaikin(resample(p, 30), 1)
    return [Stroke(pts, 0.9 + plen(pts) / 1400, rnd=rnd)]

def mark_pos(a):
    x, y, w, h = px(a["geo"]["box"])
    if a["type"] in ("tick", "cross") and "row" in a:
        return x + w - 70, y + h / 2, h * 0.6
    return x + w / 2, y + h / 2, max(w, h) * 0.9

def mk_tick(a, rnd):
    cx, cy, s = mark_pos(a)
    pts = chaikin([(cx - s * 0.45, cy), (cx - s * 0.1, cy + s * 0.35 + rnd.uniform(-2, 2)), (cx + s * 0.55, cy - s * 0.5)], 2)
    return [Stroke(pts, 0.45, rnd=rnd)]

def mk_cross(a, rnd):
    cx, cy, s = mark_pos(a); s *= 0.5
    s1 = Stroke([(cx - s, cy - s), (cx + s, cy + s + 2)], 0.3, rnd=rnd); s2 = Stroke([(cx + s + 1, cy - s), (cx - s, cy + s)], 0.3, rnd=rnd)
    s2.gap = rnd.uniform(0.18, 0.3)
    return [s1, s2]

def mk_highlight(a, rnd):
    x, y, w, h = px(a["geo"]["box"]); yy = y + h / 2
    pts = [(x + 12, yy + 1), (x + w * 0.5, yy - 1), (x + w - 12, yy + 1)]
    return [Stroke(pts, 0.5 + w / 1400, kind="hl", width=int(h * 0.62), rnd=rnd)]

_hz = {}
def hanzi(ch):
    if ch not in _hz:
        p = os.path.join(HANZI, ch + ".json")
        _hz[ch] = json.load(open(p, encoding="utf-8")) if os.path.exists(p) else None
    return _hz[ch]

SYMBOLS = {"→": [[(0.05, 0.55), (0.95, 0.55)], [(0.7, 0.35), (0.95, 0.55), (0.7, 0.75)]],
           "=": [[(0.15, 0.42), (0.85, 0.42)], [(0.15, 0.66), (0.85, 0.66)]],
           "+": [[(0.15, 0.55), (0.85, 0.55)], [(0.5, 0.22), (0.5, 0.88)]],
           "-": [[(0.15, 0.55), (0.85, 0.55)]],
           "!": [[(0.5, 0.12), (0.47, 0.68)], [(0.46, 0.86), (0.47, 0.9)]],
           "≤": [[(0.8, 0.2), (0.2, 0.45), (0.8, 0.7)], [(0.2, 0.85), (0.8, 0.85)]]}

def write_size(a):
    return a.get("size", 30) * K

def write_extent(a):
    sc = write_size(a)
    return sum(0.35 * sc if c == " " else (0.92 * sc if hanzi(c) else 0.6 * sc) for c in a["text"]) + 10, sc * 1.25

def mk_write(a, rnd):
    sc0 = write_size(a); x0, y0 = a["pos_px"]
    strokes = []; x = x0; base = 0.0
    for ch in a["text"]:
        if ch == " ": x += sc0 * 0.35; continue
        sc = sc0 * rnd.uniform(0.84, 1.1); rot = math.radians(rnd.uniform(-7, 5))
        base += rnd.uniform(-0.06, 0.06) * sc; dy = base
        d = hanzi(ch)
        first = len(strokes)
        if d:
            shear = rnd.uniform(-0.28, -0.06); sx = rnd.uniform(0.85, 1.08); cs = []
            for med in d["medians"]:
                med = np.asarray(med, float)
                if len(med) >= 2:
                    med[0] = med[0] + (med[1] - med[0]) * rnd.uniform(0, 0.22)
                    med[-1] = med[-1] + (med[-1] - med[-2]) * rnd.uniform(-0.2, 0.18)
                ox, oy = rnd.gauss(0, 0.035) * sc, rnd.gauss(0, 0.035) * sc
                ss = rnd.uniform(0.82, 1.08); sr = math.radians(rnd.uniform(-7, 7)); mc = med.mean(0); pts = []
                for (mx, my) in med:
                    qx, qy = (mx - mc[0]) * ss, (my - mc[1]) * ss
                    qx, qy = qx * math.cos(sr) - qy * math.sin(sr), qx * math.sin(sr) + qy * math.cos(sr)
                    u, v = (mc[0] + qx - 512) * sx, (900 - (mc[1] + qy)) - 388
                    u, v = u * math.cos(rot) - v * math.sin(rot), u * math.sin(rot) + v * math.cos(rot)
                    u += shear * v
                    pts.append((x + sc / 2 + u * sc / 1024 + ox, y0 + sc / 2 + dy + v * sc / 1024 + oy))
                cs.append(chaikin(jitter(resample(pts, sc * 0.12), sc * 0.03, rnd), 3))
            merged = [cs[0]]
            for p in cs[1:]:
                if np.linalg.norm(merged[-1][-1] - p[0]) < sc * 0.22 and rnd.random() < 0.35:
                    merged[-1] = np.vstack([merged[-1], chaikin([merged[-1][-1], (merged[-1][-1] + p[0]) / 2, p[0]], 2), p])
                else:
                    merged.append(p)
            for p in merged:
                st = Stroke(p, 0.09 + plen(p) / (sc * 4.2), width=max(2, round(sc / 25)))
                st.gap = rnd.uniform(0.07, 0.16); strokes.append(st)
            x += sc * sx * rnd.uniform(0.8, 0.95)
        elif ch in SYMBOLS:
            w = sc * (0.8 if ch != "!" else 0.4)
            for seg in SYMBOLS[ch]:
                p = chaikin(jitter([(x + qx * w + rnd.uniform(-2, 2), y0 + qy * sc + dy + rnd.uniform(-2, 2)) for qx, qy in seg], 2, rnd), 2)
                st = Stroke(p, 0.1 + plen(p) / (sc * 4.5), width=max(2, round(sc / 25))); st.gap = rnd.uniform(0.06, 0.12)
                strokes.append(st)
            x += w + sc * 0.08
        else:
            f = ImageFont.truetype(LATIN_FONT, int(sc * 0.95))
            bb = f.getbbox(ch); gw = bb[2] + 4; gh = int(sc * 1.25)
            im = Image.new("L", (gw, gh), 0)
            ImageDraw.Draw(im).text((2, int(sc * 0.02)), ch, font=f, fill=255, stroke_width=1, stroke_fill=255)
            arr = np.array(im)
            sh = rnd.uniform(-0.3, -0.05)
            Mx = cv2.getRotationMatrix2D((gw / 2, gh / 2), rnd.uniform(-8, 6), rnd.uniform(0.9, 1.08))
            Mx[0, 1] += sh; Mx[0, 2] -= sh * gh / 2
            arr = cv2.warpAffine(arr, Mx, (gw + 6, gh))
            st = Stroke(None, 0.2 + 0.05 * gw / 30, kind="glyph", img=(arr, int(x), int(y0 + dy + rnd.uniform(-3, 3))))
            st.gap = rnd.uniform(0.06, 0.12); strokes.append(st)
            x += gw * 0.9
        if len(strokes) > first:
            strokes[first].gap = rnd.uniform(0.12, 0.28)     # 字与字之间稍停
    return strokes


MAKERS = dict(underline=mk_underline, wavy=mk_wavy, circle=mk_circle, box=mk_box, tick=mk_tick, cross=mk_cross,
              highlight=mk_highlight, arrow=mk_arrow, arrow2=mk_arrow2, write=mk_write)

# ------------------------------------------------------------------ 配音：轻微变速
BASE_TEMPO = A.tempo       # 默认 0.95：0.97 与 0.92 主讲都觉得自然，取中间；句间快慢见 plan_tempo
LOW_WORDS = ("易错", "反例", "越界", "漏", "保底", "阅卷", "考场", "注意", "千万", "一定要", "记住", "总结",
             "小结", "所以说", "说到底", "最后再", "一定要多", "祝", "加油", "不对", "哦不是", "等一下", "极端")

def _low_score(sl, k, st):
    t = st["text"]; prev = sl["steps"][k - 1] if k > 0 else None
    sc = sum(1 for w in LOW_WORDS if w in t)
    if sc == 0: return 0                                     # 至少要有一个提醒类词
    if prev and prev.get("end") == "dash": sc += 2           # 自纠后的那句
    if k == len(sl["steps"]) - 1: sc += 1                    # 页尾小结
    if len(t) < 12: sc -= 2
    return sc

LOW = {}
def pick_low():
    """每页最多挑 2 句“压低放慢”，只挑得分高的，保证是“偶尔”。"""
    for sl in S["slides"]:
        if not sl["spoken"]: continue
        sc = sorted(((_low_score(sl, k, st), k) for k, st in enumerate(sl["steps"])), reverse=True)
        for v, k in sc[:3 if A.calm else 2]:              # 稳重版每页最多 3 句
            if v >= 2: LOW[(sl["slide"], k)] = True
pick_low()

FAST_WORDS = ("核心", "关键", "本质", "其实就是", "说白了", "也就是说", "直接", "就是把", "换句话说")
STEP_WORDS = re.compile(r"第\s*\d+\s*(步|轮|趟)|然后|接着|紧接着|再往|最后一步|此时|这时")

def _fast_score(sl, k, st):
    """主讲讲核心内容（推演、代码、划重点的那几句）会明显变快；铺垫、设问、题外话慢一些。"""
    t, src = st["text"], st.get("src", "")
    sc = 0
    if st.get("ann"): sc += 1                                # 划了重点的句子
    if "`" in src or len(re.findall(r"[A-Za-z_]{2,}", t)) >= 3: sc += 1     # 讲代码、变量
    if STEP_WORDS.search(t): sc += 1                         # 一步步推演
    if any(w in t for w in FAST_WORDS): sc += 1
    if k == 0 and not st.get("ann"): sc -= 1                 # 开场铺垫
    if t.rstrip().endswith(("？", "?")): sc -= 1             # 设问，留给学生想
    return sc

TEMPO = {}
def plan_tempo():
    """每句定一个语速：按内容分快慢三档，再与前后句平滑，像一段一段地快起来、慢下来；每页整体再有小幅漂移。"""
    for sl in S["slides"]:
        if not sl["spoken"]: continue
        rp = R("pagetempo", sl["slide"]); drift = rp.uniform(-0.015, 0.015)
        raw = []
        for k, st in enumerate(sl["steps"]):
            rnd = R("tempo", sl["slide"], k); sc = _fast_score(sl, k, st)
            if A.calm:            # 稳重版：核心句只快一点，平时略慢
                f = (rnd.uniform(1.04, 1.07) if sc >= 3 else rnd.uniform(1.02, 1.05) if sc == 2
                     else rnd.uniform(0.99, 1.02) if sc == 1 else rnd.uniform(0.95, 0.98))
            else:
                f = (rnd.uniform(1.08, 1.12) if sc >= 3 else rnd.uniform(1.05, 1.08) if sc == 2
                     else rnd.uniform(1.0, 1.04) if sc == 1 else rnd.uniform(0.95, 0.99))
            raw.append(f)
        for k, st in enumerate(sl["steps"]):
            nb = [raw[j] for j in (k - 1, k + 1) if 0 <= j < len(raw)]
            f = 0.6 * raw[k] + 0.4 * (sum(nb) / len(nb) if nb else raw[k])
            TEMPO[(sl["slide"], k)] = round(BASE_TEMPO * (f + drift), 3)
plan_tempo()

PROS = {}
if A.calm and os.path.exists(os.path.join(WORK, "tts", "prosody.json")):
    PROS = json.load(open(os.path.join(WORK, "tts", "prosody.json"), encoding="utf-8"))
F0_HOME, CPM_CAP = 152.0, 370.0    # 主讲参考音中位基频约 151Hz；成片语速超过 370 字/分的部分压掉六成多

def calm(key, f, pitch):
    """稳重版（主讲 2026-11-28：偏急促偏高昂的句子太多）：偏高的段把基频往 152Hz 拉回 65%（最多降 1.6 个半音），
    偏快的段把超出 370 字/分的部分压掉 65%。只动偏高、偏快的段，平稳的段不变。"""
    p = PROS.get(key)
    if not p: return f, pitch
    if p["f0"] > F0_HOME:
        target = F0_HOME + 0.35 * (p["f0"] - F0_HOME)
        pitch = pitch * max(2 ** (-1.6 / 12), target / p["f0"])
    if p["cpm"] * f > CPM_CAP:
        f = (CPM_CAP + 0.35 * (p["cpm"] * f - CPM_CAP)) / p["cpm"]
    return round(f, 3), round(pitch, 3)

def tempo_of(sl, k, st):
    """返回 (语速, 音高)。压低句：慢 8%–12%、音高降约 0.4 个半音（保留共振峰）；题外话慢约 5%；其余按 plan_tempo。"""
    rnd = R("tempo", sl["slide"], k); key = f"s{sl['slide']}_{k:02d}"
    scale = BASE_TEMPO / 0.97                                # 慢版整体同比例放慢
    if LOW.get((sl["slide"], k)):
        return calm(key, round(rnd.uniform(0.88, 0.92) * scale, 3), round(rnd.uniform(0.972, 0.98), 3))
    if A.legacy: return BASE_TEMPO, 1.0
    if st.get("aside"):                                      # 题外话：像聊天，慢一点
        return calm(key, round(BASE_TEMPO * rnd.uniform(0.94, 0.97), 3), 1.0)
    return calm(key, TEMPO[(sl["slide"], k)], 1.0)

def stretch_pauses(w, sr, rnd):
    """合成配音句内的停顿偏短偏碎（中位 0.25s，主讲 0.30s），轻拉一点：短停顿 ×1.15–1.35，
    长停顿 ×1.0–1.15，偶尔多停一下“想一想”。段与段之间的停顿已由 end_pause 给够，
    整片停顿占比以主讲实测 21–25% 为准（同一测法下旧版 27%），不能再往上加太多。"""
    hop = int(0.01 * sr); n = len(w) // hop
    if n < 30: return w
    rms = np.sqrt((w[:n * hop].reshape(n, hop) ** 2).mean(1) + 1e-12)
    thr = max(1e-4, np.percentile(rms, 95) * 10 ** (-38 / 20))
    sil = rms < thr
    gaps, i = [], 5
    while i < n - 5:
        if sil[i]:
            j = i
            while j < n - 5 and sil[j]: j += 1
            if j - i >= 12 and j < n - 5: gaps.append((i, j))
            i = j
        else:
            i += 1
    if not gaps: return w
    out, last = [], 0
    for a, b in gaps:
        g = (b - a) / 100
        new = g * rnd.uniform(1.15, 1.35) if g < 0.2 else g * rnd.uniform(1.0, 1.15)
        if g >= 0.2 and rnd.random() < 0.03: new += rnd.uniform(0.2, 0.4)
        new = min(new, max(g, 0.8))
        mid = (a + b) // 2 * hop
        out += [w[last:mid], np.zeros(int((new - g) * sr), np.float32)]
        last = mid
    out.append(w[last:])
    return np.concatenate(out)

VOICE = {}
def voice_file(sl, k, st):
    key = f"s{sl['slide']}_{k:02d}"
    src = os.path.join(WORK, "tts", f"{key}.wav")
    if not os.path.exists(src): return None, len(st["text"]) / 5.5
    f, pitch = tempo_of(sl, k, st)
    if f == 1.0 and pitch == 1.0:
        out = src
    else:
        os.makedirs(os.path.join(WORK, "tts_var"), exist_ok=True)
        out = os.path.join(WORK, "tts_var", f"{key}_{f:.3f}_{pitch:.3f}.wav")
        if not os.path.exists(out) or os.path.getmtime(out) < os.path.getmtime(src):
            af = (f"rubberband=tempo={f}:pitch={pitch}:formant=preserved:pitchq=quality,volume=-1dB" if pitch != 1.0
                  else f"atempo={f}")
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", src, "-af", af, out], check=True)
    if not A.legacy:                                         # 句内停顿还原
        p2 = out[:-4].replace(os.sep + "tts" + os.sep, os.sep + "tts_var" + os.sep) + f"_p{A.seed}.wav"
        os.makedirs(os.path.dirname(p2), exist_ok=True)
        if not os.path.exists(p2) or os.path.getmtime(p2) < os.path.getmtime(out):
            w, wsr = sf.read(out, dtype="float32")
            if w.ndim > 1: w = w.mean(1)
            sf.write(p2, stretch_pauses(w, wsr, R("pause", key)), wsr)
        out = p2
    info = sf.info(out)
    VOICE[key] = out
    return out, info.frames / info.samplerate

# ------------------------------------------------------------------ 时间线
def end_pause(sl, k, st, rnd):
    """一段口播结束后的静音。区间取自调整说明第 2 节。"""
    nxt = sl["steps"][k + 1] if k + 1 < len(sl["steps"]) else None
    text = st["text"].rstrip()
    if nxt is None:                                         # 页尾：翻页前留白（主讲 2026-11-23：比原来的 1.2–1.9s 再长些）
        p = rng_range(rnd, 2.00, 2.80)
        if "pause" in st: p = max(p, st["pause"] + rnd.uniform(-0.25, 0.25))
        return p
    if "pause" in st:                                       # 讲稿显式停顿 ±0.2
        return max(0.4, st["pause"] + rnd.uniform(-0.25, 0.25))
    if st.get("end") == "dash":                             # 自纠前急停
        return rnd.uniform(0.18, 0.30)
    if nxt.get("click"):                                    # 点击前
        return rng_range(rnd, 0.35, 0.55)
    if st.get("end") == "sent":                             # 同段内句尾
        p = rng_range(rnd, 0.45, 0.80)
    else:                                                   # 段落切换
        p = rng_range(rnd, 1.10, 1.80)
    if text.endswith(("？", "?")): p += rnd.uniform(0.1, 0.35)      # 设问后留一点想的时间
    if rnd.random() < 0.1: p += rnd.uniform(0.15, 0.4)              # 偶尔多喘一口
    return p

def build(delay):
    t = 0.6; states, voice, anns = [], [], []
    for si, sl in enumerate(SLIDES):
        s = sl["slide"]; rs = R("page", s); click = 0
        states.append((0.0 if si == 0 else t, s, 0))
        t += rng_range(rs, 1.50, 2.20) if si > 0 else 0.6     # 翻页后先扫一眼标题（原 0.80–1.25s，主讲觉得翻页太赶）
        for k, st in enumerate(sl["steps"]):
            key = f"s{s}_{k:02d}"; rk = R("step", key)
            t += delay.get(key, 0.0)
            if st.get("click"):
                click += 1; states.append((t, s, click)); t += rng_range(rk, 0.45, 0.75)   # 先出画面再开口
            if st.get("aside") and not A.legacy and (k == 0 or not sl["steps"][k - 1].get("aside")):
                t += rk.uniform(0.3, 0.6)                    # 进题外话前多停一下，像换口气聊开
            _, dur = voice_file(sl, k, st)
            voice.append((t, key, dur))
            for j, a in enumerate(st.get("ann", [])):
                g = G["slides"][str(s)]["ann"].get(f"{k}_{j}", {})
                if g.get("missing") or not g.get("box"): continue
                kw = t + dur * a.get("at_char", 0) / max(1, len(st["text"]))
                ra = R("annt", key, j)
                anns.append(dict(a, t=max(t - 0.1, kw + ra.uniform(-0.10, 0.35)), slide=s, key=key, geo=g, click=click))
            t += dur + end_pause(sl, k, st, rk)
    if not PAGES:                    # 末尾不口播的页（如课后答案）停留展示几秒
        for sl in S["slides"]:
            if not sl["spoken"] and sl["slide"] > SLIDES[-1]["slide"]:
                states.append((t, sl["slide"], G["slides"][str(sl["slide"])]["nclick"])); t += 6.0
    return states, voice, anns, t + 1.2

INK_SLOW = (1.0, 1.0) if A.legacy else (1.45, 1.75)

def fitts(d, rnd):
    return (0.25 + 0.12 * math.log2(1 + d / 30)) * rnd.uniform(0.9, 1.2)

def schedule(anns, states):
    """按真人手写板的节奏排笔画：笔尖先悬空移过去、停一下再落笔；画完抬笔稍微挪开就不动了。"""
    ink, moves = [], []              # moves: (t0, t1, 路径点 Nx2) 笔尖悬空移动
    pos = START_POS; busy = 0.0; taken = {}

    def travel(t_start, p0, p1, rnd, dur=None):
        d = math.dist(p0, p1)
        if d < 2: return t_start
        dur = dur or fitts(d, rnd)
        p0a, p1a = np.array(p0), np.array(p1)
        nrm = np.array([-(p1[1] - p0[1]), p1[0] - p0[0]]) / (d + 1e-9)
        c = (p0a + p1a) / 2 + nrm * rnd.uniform(-0.15, 0.15) * d
        # 稍微冲过头再拉回（大于 150px 的移动才会）
        over = p1a + (p1a - c) / (np.linalg.norm(p1a - c) + 1e-9) * rnd.uniform(3, 9) if d > 150 else p1a
        u = np.linspace(0, 1, 40)[:, None]
        path = (1 - u) ** 2 * p0a + 2 * (1 - u) * u * c + u * u * over
        if d > 150: path = np.vstack([path, chaikin([over, (over + p1a) / 2, p1a], 1)])
        moves.append((t_start, t_start + dur, path))
        return t_start + dur

    page_of = {}
    for (ts, s, c) in states: page_of.setdefault(s, ts)
    # 试卷版镜头：换题时把题目滚到画面上方；要划的地方不在画面舒适区（上 10%–下 90%）时先滚过去，
    # 滚动和笔迹不重叠。滚动时笔尖停在屏幕原处不动（像真人滚鼠标），所以它在长卷上的位置跟着变。
    CAM.clear(); cam = {"y": 0.0, "free": 0.0, "i": 0}
    sect = sorted((ts, s) for s, ts in page_of.items())
    def cam_to(t0, y_new, rnd):
        nonlocal pos
        y_new = clamp_y(y_new)
        if abs(y_new - cam["y"]) < 4: return
        d = scroll_dur(y_new - cam["y"], rnd)
        CAM.append((t0, t0 + d, cam["y"], y_new))
        pos = (pos[0], pos[1] + (y_new - cam["y"]))
        cam["y"] = y_new; cam["free"] = t0 + d
    def flush_sections(t_lim):
        while cam["i"] < len(sect) and sect[cam["i"]][0] <= t_lim:
            ts, s = sect[cam["i"]]; cam["i"] += 1
            y0 = G["slides"][str(s)]["y0"]
            if not (cam["y"] <= y0 <= cam["y"] + 0.45 * H):
                cam_to(max(ts + 0.1, busy + 0.1, cam["free"]), y0 - 0.04 * H, R("camsec", s))
    for a in sorted(anns, key=lambda a: a["t"]):
        s = a["slide"]; rnd = R("ann", a["key"], a["type"], a.get("find", a.get("text", "")), a.get("row", ""))
        a = dict(a)
        if SCROLL: flush_sections(a["t"])
        if a["type"] == "look":        # 【看：原文】只滚镜头：把它滚到画面上方 8% 处，下面的图表跟着进画面
            if SCROLL:
                top = a["geo"]["box"][1]; cy = cam["y"]
                if not (cy + 0.03 * H <= top <= cy + 0.35 * H):
                    cam_to(max(busy + 0.25, cam["free"], a["t"] - 0.3), top - 0.08 * H, R("look", a["key"], a.get("find", "")))
            continue
        if a["type"] == "write":
            near = px(a["geo"]["box"]) if a["geo"].get("box") else (W * 0.1, H * 0.3, W * 0.3, 50)
            w, h = write_extent(a)
            spot = find_blank(s, w, h, near, [x[:4] for x in taken.get(s, [])])
            if spot is None:
                print(f"警告: P{s} 找不到空白写『{a['text']}』，跳过"); continue
            a["pos_px"] = spot; taken.setdefault(s, []).append((spot[0], spot[1], w, h, "write"))
        strokes = MAKERS[a["type"]](a, rnd)
        if not strokes: continue
        slow = rnd.uniform(*INK_SLOW)                  # 主讲 2026-11-23：写字、划线比原来慢
        for st in strokes:
            st.dur *= slow
            if hasattr(st, "gap"): st.gap *= slow
        if SCROLL:
            ys = [y for stt in strokes for y in ((stt.pts[:, 1].min(), stt.pts[:, 1].max()) if stt.pts is not None
                                                 else (stt.img[2], stt.img[2] + stt.img[0].shape[0]))]
            top, bot = min(ys) - 12, max(ys) + 12
            cy = cam["y"]
            if not (cy + 0.10 * H <= top and bot <= cy + 0.90 * H):
                # 像真人滚鼠标：只滚到够用再留点余量（往下滚时目标落在画面 3/4 处，往上滚时落在 1/4 处），
                # 刚才讲的地方尽量还留在画面里，题目和答案之间来回时不会大跳。节首还能一起看见就停在节首。
                sy = G["slides"][str(s)]["y0"] - 0.04 * H
                if sy <= top - 0.06 * H and bot <= sy + 0.88 * H and abs(sy - cy) <= abs(top - cy): yn = sy
                elif bot - top > 0.7 * H: yn = top - 0.08 * H
                elif bot > cy + 0.90 * H: yn = bot - 0.75 * H
                else: yn = top - 0.25 * H
                rc = R("cam", a["key"], a["type"], a.get("find", ""))
                dd = scroll_dur(clamp_y(yn) - cy, rc)
                cam_to(max(busy + 0.25, cam["free"], a["t"] - 0.6 - dd - 0.2), yn, rc)
        first = strokes[0].start()
        hover = rnd.uniform(0.12, 0.28)
        tr = fitts(math.dist(pos, first), rnd)
        t_move = max(a["t"] - tr - hover, busy + rnd.uniform(0.5, 0.9), page_of[s] + 0.3, cam["free"] + 0.15)
        tt = travel(t_move, pos, first, rnd, tr) + hover
        for n, st in enumerate(strokes):
            if n > 0:
                p0 = strokes[n - 1].at(1.0); p1 = st.start()
                moves.append((tt, tt + st.gap, np.array([p0, ((p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2 - 5), p1])))
                tt += st.gap
            st.t0 = tt; tt += st.dur
            ink.append((s, st, a))
        end = strokes[-1].at(1.0)
        away = (end[0] + rnd.uniform(15, 45), end[1] + rnd.uniform(10, 40))     # 抬笔往右下挪开一点
        tt = travel(tt + rnd.uniform(0.02, 0.08), end, away, rnd, rnd.uniform(0.3, 0.5))
        busy = tt; pos = away
    if SCROLL: flush_sections(float("inf"))
    hls =[st for _, st, _ in ink if st.kind == "hl"]
    for i, st in enumerate(hls[:-1]): st.fade = hls[i + 1].t0
    return ink, moves

rnd0 = R("cursor-start")
START_POS = (W * rnd0.uniform(0.70, 0.80), H * rnd0.uniform(0.55, 0.70))
delay = {}
for it in range(8):
    states, voice, anns, TOTAL = build(delay)
    ink, moves = schedule(anns, states)
    page_end = {s: TOTAL for (_, s, _) in states}
    for i in range(1, len(states)):
        if states[i][1] != states[i - 1][1]: page_end[states[i - 1][1]] = states[i][0]
    changed = False
    for s, st, a in ink:                       # 翻页前笔迹要写完并停留一会
        over = st.t0 + st.dur + 0.8 - page_end[s]
        if over > 0:
            nxt = next((sl for sl in SLIDES if sl["slide"] > s), None)
            if nxt:
                key = f"s{nxt['slide']}_00"; delay[key] = delay.get(key, 0) + over; changed = True
                break
    if not changed: break
SLIDE_END = page_end
print(f"总长 {TOTAL:.1f}s，{len(voice)} 段配音，{len(anns)} 处笔迹，{len(ink)} 笔")

# ------------------------------------------------------------------ 笔尖位置
moves.sort(key=lambda m: m[0])
draws = sorted([(st.t0, st.t0 + st.dur, st) for _, st, _ in ink], key=lambda d: d[0])

def cursor(t):
    """笔尖在屏幕上的位置。试卷版里笔迹按长卷坐标记，画的时候减去当时的镜头位置；
    闲着时停在屏幕上最后的位置（滚动时不跟着纸走）。"""
    sh = (lambda p, tt: (p[0], p[1] - cam_y(tt))) if SCROLL else (lambda p, tt: p)
    for (a0, a1, st) in draws:
        if a0 <= t <= a1: return sh(st.at((t - a0) / st.dur), t), True
    last_t, last_p = 0.0, START_POS
    for m in moves:
        if m[0] <= t <= m[1]:
            path = m[2]; u = ease((t - m[0]) / max(1e-6, m[1] - m[0]))
            L = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(path, axis=0), axis=1))])
            if L[-1] < 1e-6: return sh(tuple(path[-1]), t), False
            return sh((float(np.interp(u * L[-1], L, path[:, 0])), float(np.interp(u * L[-1], L, path[:, 1]))), t), False
        if m[1] < t and m[1] > last_t: last_t, last_p = m[1], tuple(m[2][-1])
    for d in draws:
        if d[1] < t and d[1] > last_t: last_t, last_p = d[1], d[2].at(1.0)
    return sh(last_p, last_t), False

def draw_cursor(img, pos, down):
    """PPT 放映里选了笔以后，指针是一个红色小圆点。"""
    x, y = int(round(pos[0] * 4)), int(round(pos[1] * 4))
    cv2.circle(img, (x, y), 4 * 4, (255, 255, 255), -1, cv2.LINE_AA, 2)
    cv2.circle(img, (x, y), 3 * 4, INK, -1, cv2.LINE_AA, 2)

# ------------------------------------------------------------------ 逐帧
_img = {}
def slide_img(s, c):
    if (s, c) not in _img: _img[(s, c)] = imread(os.path.join(WORK, "slides", f"s{s}_c{c}.png"))
    return _img[(s, c)]

def state_at(t):
    cur = states[0]
    for st in states:
        if st[0] <= t: cur = st
    return cur

def visible(t):
    _, s, c = state_at(t); out = []
    for ss, st, a in ink:
        if t < st.t0: continue
        if not SCROLL and (ss != s or t >= SLIDE_END[s]): continue     # 试卷版笔迹留在纸上，随纸滚走
        u = st.prog(min(1.0, (t - st.t0) / st.dur))
        fa = 1.0 if (st.fade is None or t <= st.fade) else max(0.0, 1 - (t - st.fade) / 0.3)
        if fa > 0: out.append((st, u, fa))
    return s, c, out

def frame_key(t):
    s, c, vis = visible(t); p, _ = cursor(t)
    cy = int(round(cam_y(t))) if SCROLL else 0
    vis = [v for v in vis if not SCROLL or on_screen(v[0], cy)]
    return (s, c, cy, tuple((id(st), round(u, 4), round(fa, 3)) for st, u, fa in vis), int(p[0] * 2), int(p[1] * 2))

def on_screen(st, cy):
    if not hasattr(st, "_yr"):
        st._yr = ((st.pts[:, 1].min(), st.pts[:, 1].max()) if st.pts is not None
                  else (st.img[2], st.img[2] + st.img[0].shape[0]))
    return st._yr[1] >= cy - 20 and st._yr[0] <= cy + H + 20

def draw_ink(mask, pts, width):
    """两端细、中间正常粗，模拟落笔收笔的压感。"""
    n = len(pts)
    if n < 2: return
    P = np.round(pts * 8).astype(np.int32)
    a = max(2, int(n * 0.06)); b = max(a + 1, int(n * 0.92))
    cv2.polylines(mask, [P[:a + 1]], False, 255, max(1, width - 1), cv2.LINE_AA, 3)
    cv2.polylines(mask, [P[a:b + 1]], False, 255, width, cv2.LINE_AA, 3)
    if b < n - 1: cv2.polylines(mask, [P[b:]], False, 255, max(1, width - 1), cv2.LINE_AA, 3)

def render(t):
    s, c, vis = visible(t)
    if SCROLL:
        cy = int(round(cam_y(t))); frame = compose(cy)
        vis = [v for v in vis if on_screen(v[0], cy)]
    else:
        cy = 0; frame = slide_img(s, c).copy()
    off = np.array([0.0, cy])
    hl = np.zeros((H, W), np.uint8); ink_m = np.zeros((H, W), np.uint8)
    for st, u, fa in vis:
        if st.kind == "glyph":
            arr, gx, gy = st.img; ww = int(arr.shape[1] * u); gy -= cy
            if ww > 0:
                a0 = max(0, -gy); a1 = min(arr.shape[0], H - gy)
                if a1 > a0:
                    sub = ink_m[gy + a0:gy + a1, gx:gx + ww]
                    np.maximum(sub, arr[a0:a0 + sub.shape[0], :sub.shape[1]], out=sub)
            continue
        n = max(2, int(math.ceil(u * len(st.pts))))
        pts = st.pts - off if cy else st.pts
        if st.kind == "hl":
            tmp = np.zeros((H, W), np.uint8); cv2.polylines(tmp, [np.round(pts[:n]).astype(np.int32)], False, int(255 * fa), st.width, cv2.LINE_AA)
            np.maximum(hl, tmp, out=hl)
        else:
            draw_ink(ink_m, pts[:n] if n < len(pts) else pts, st.width)
    if hl.any():
        a = (hl.astype(np.float32) / 255 * 0.55)[..., None]
        frame = (frame * (1 - a) + (frame.astype(np.float32) * np.array(HL, np.float32) / 255) * a).astype(np.uint8)
    if ink_m.any():
        a = (ink_m.astype(np.float32) / 255)[..., None]
        frame = (frame * (1 - a) + np.array(INK, np.float32) * a).astype(np.uint8)
    p, down = cursor(t)
    draw_cursor(frame, p, down)
    return frame

def build_audio(path):
    sr = 48000; total = np.zeros(int(TOTAL * sr) + sr, np.float32)
    for ts, key, _ in voice:
        p = VOICE.get(key)
        if not p: continue
        w, wsr = sf.read(p, dtype="float32")
        if w.ndim > 1: w = w.mean(1)
        if wsr != sr:
            n = int(len(w) * sr / wsr); w = np.interp(np.linspace(0, len(w) - 1, n), np.arange(len(w)), w).astype(np.float32)
        f = int(0.01 * sr); w[:f] *= np.linspace(0, 1, f); w[-f:] *= np.linspace(1, 0, f)
        i = int(ts * sr); total[i:i + len(w)] += w[:len(total) - i]
    if A.legacy or not os.path.exists(os.path.join(BREATH_DIR, "level.json")):
        rng = np.random.default_rng(1)
        noise = np.convolve(rng.standard_normal(len(total)).astype(np.float32), np.ones(24) / 24, "same")
        total += noise * 10 ** (-58 / 20) / (noise.std() + 1e-9)
    else:
        add_breath_and_room(total, sr)
    sf.write(path, total, sr)

def speech_db(x, sr):
    """和 breath_lib 同口径的讲话电平（浊音帧 dB 的 75 分位），取前 3 分钟估计。"""
    import breath_lib
    assert sr == breath_lib.SR
    x = x[:int(min(len(x), 180 * sr))]
    db, hf, pitch, crest = breath_lib.analyse(x)
    voiced = (pitch > 0.55) & (db > np.percentile(db, 40))
    return float(np.percentile(db[voiced], 75))

def add_breath_and_room(total, sr):
    """真实底噪 + 真实吸气声。电平按“源录音里底噪、吸气相对讲话的分贝差”对齐到合成人声。"""
    lv = json.load(open(os.path.join(BREATH_DIR, "level.json")))
    meta = json.load(open(os.path.join(BREATH_DIR, "breaths.json"), encoding="utf-8"))
    syn_db = speech_db(total, sr)
    gain = 10 ** ((syn_db - lv["speech_db"]) / 20)               # 源录音 → 合成人声的电平换算（底噪按各源平均）
    room, rsr = sf.read(os.path.join(BREATH_DIR, "roomtone.wav"), dtype="float32")
    reps = int(np.ceil(len(total) / len(room)))
    bed = np.tile(np.concatenate([room, room[::-1]]), reps // 2 + 1)[:len(total)]   # 正反拼接，接缝无跳变
    total += bed * gain
    # 只用谱线弱（不像哼声）、高频为主的吸气
    good = [m for m in meta if m.get("peak", 99) < 12.5 and m.get("hilo", 0) > 12 and -41 < m["rel_db"] < -19]
    if not good: return
    clips = {m["file"]: sf.read(os.path.join(BREATH_DIR, m["file"]), dtype="float32")[0] for m in good}
    rnd = R("breath"); recent = []; n_used = 0
    prev_end = 0.0
    for ts, key, dur in voice:
        gap = ts - prev_end
        p = 0.45 if gap >= 1.0 else (0.25 if gap >= 0.55 else 0.0)
        if rnd.random() < p:
            m = rnd.choice([m for m in good if m["file"] not in recent] or good)
            w = clips[m["file"]] * 10 ** ((syn_db - m["speech_db"] + rnd.uniform(-6, -2)) / 20)   # 按吸气所在源录音的讲话电平换算
            end = ts - rnd.uniform(0.04, 0.12); start = end - len(w) / sr
            if start > prev_end + 0.15:
                i = int(start * sr); total[i:i + len(w)] += w[:len(total) - i]
                recent = (recent + [m["file"]])[-5:]; n_used += 1
        prev_end = ts + dur
    print(f"换气 {n_used} 处（{len(good)} 个吸气素材），底噪比人声低 {lv['speech_db'] - lv['roomtone_db']:.0f}dB")

def loudnorm2(src, dst):
    """两遍响度标准化到 −16 LUFS、峰值 −1.5dB（单遍会差 1dB 左右）。"""
    r = subprocess.run(["ffmpeg", "-hide_banner", "-i", src, "-af", "loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json",
                        "-f", "null", "-"], capture_output=True, text=True, encoding="utf-8", errors="ignore")
    js = json.loads(r.stderr[r.stderr.rfind("{"):r.stderr.rfind("}") + 1])
    af = (f"loudnorm=I=-16:TP=-1.5:LRA=11:measured_I={js['input_i']}:measured_TP={js['input_tp']}:"
          f"measured_LRA={js['input_lra']}:measured_thresh={js['input_thresh']}:offset={js['target_offset']}:linear=true")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", src, "-af", af, "-ar", "48000", dst], check=True)

if __name__ == "__main__":
    if A.events:
        for (ts, s, c) in states: print(f"{ts:7.2f}  P{s} 第{c}击")
        for ts, key, d in voice: print(f"{ts:7.2f}  {key} 配音 {d:.1f}s")
        for s, st, a in ink: print(f"{st.t0:7.2f} +{st.dur:.2f} P{s} {a['type']} {a.get('find', a.get('text', ''))}")
        for (t0, t1, ya, yb) in CAM: print(f"{t0:7.2f} +{t1 - t0:.2f} 滚动 {ya:.0f} → {yb:.0f}")
        sys.exit()
    if A.preview:
        os.makedirs(os.path.join(WORK, "preview"), exist_ok=True)
        for x in [float(v) for v in A.preview.split(",")]:
            imwrite(os.path.join(WORK, "preview", f"f_{x:07.2f}.jpg"), render(x), [cv2.IMWRITE_JPEG_QUALITY, 90])
        sys.exit()
    out = A.out or os.path.join(WORK, "out.mp4")
    mix = os.path.join(WORK, "voice_mix.wav"); build_audio(mix)
    mixn = os.path.join(WORK, "voice_mix_norm.wav"); loudnorm2(mix, mixn)
    ff = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
                           "-i", mixn, "-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "19", "-b:v", "0", "-pix_fmt", "yuv420p",
                           "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
                           "-movflags", "+faststart", "-shortest", out], stdin=subprocess.PIPE)
    nf = int(TOTAL * FPS); pk = pb = None; reused = 0
    for i in range(nf):
        k = frame_key(i / FPS)
        if k != pk: pb = render(i / FPS).tobytes(); pk = k
        else: reused += 1
        ff.stdin.write(pb)
        if i % 1800 == 0: print(f"frame {i}/{nf}", flush=True)
    ff.stdin.close(); ff.wait()
    print("wrote", out, f"复用 {reused}/{nf} 帧")
