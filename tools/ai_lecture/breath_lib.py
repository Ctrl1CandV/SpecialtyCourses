"""从主讲本人的录课里截取吸气声和房间底噪，供 render.py 混音使用。

用法（.venv）:
  python breath_lib.py <输出目录> <录课视频1> [<录课视频2> ...]
输出:
  breath_XX.wav     候选吸气声（48k 单声道，按得分排序），breaths.json 记录来源时间与特征
  roomtone.wav      约 20 秒底噪（取最安静、无瞬态的停顿拼接）
  breaths_sheet.png 候选吸气声的频谱图联系表，人工看一眼剔除咔哒声、咂嘴声
  level.json        源录音的讲话电平，混音时据此把吸气和底噪对齐到合成人声的电平
"""
import sys, os, json, subprocess
import numpy as np, soundfile as sf

SR = 48000
HOP = int(0.01 * SR)

def load(path):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.float32).copy()

def frames(x, win):
    n = (len(x) - win) // HOP
    idx = np.arange(win)[None, :] + HOP * np.arange(n)[:, None]
    return x[idx]

def analyse(x):
    f = frames(x, int(0.03 * SR))
    rms = np.sqrt((f ** 2).mean(1) + 1e-12)
    db = 20 * np.log10(rms)
    spec = np.abs(np.fft.rfft(f * np.hanning(f.shape[1]), axis=1)) ** 2
    fr = np.fft.rfftfreq(f.shape[1], 1 / SR)
    hf = spec[:, (fr > 1500) & (fr < 7000)].sum(1) / (spec[:, fr > 80].sum(1) + 1e-12)
    # 基音强度：16k 下 80–400Hz 的归一化自相关峰值
    g = f[:, ::3]; g = g - g.mean(1, keepdims=True)
    ac = np.fft.irfft(np.abs(np.fft.rfft(g, 2 * g.shape[1], axis=1)) ** 2, axis=1)[:, :g.shape[1]]
    ac = ac / (ac[:, :1] + 1e-12)
    pitch = ac[:, 40:200].max(1)
    crest = np.abs(f).max(1) / (rms + 1e-9)
    return db, hf, pitch, crest

def runs(mask, minlen):
    out, i, n = [], 0, len(mask)
    while i < n:
        if mask[i]:
            j = i
            while j < n and mask[j]: j += 1
            if j - i >= minlen: out.append((i, j))
            i = j
        else:
            i += 1
    return out

def main():
    outdir, srcs = sys.argv[1], sys.argv[2:]
    os.makedirs(outdir, exist_ok=True)
    cands, tones, speech_levels = [], [], []
    for si, src in enumerate(srcs):
        x = load(src)
        db, hf, pitch, crest = analyse(x)
        voiced = (pitch > 0.55) & (db > np.percentile(db, 40))
        speech_db = np.percentile(db[voiced], 75)
        floor = np.percentile(db, 5)
        speech_levels.append(float(speech_db))
        # 讲话之间的停顿：前后 0.2s 内无浊音
        near = np.convolve(voiced.astype(float), np.ones(41), "same") > 0
        # 吸气：停顿里比底噪高 8dB 以上、比讲话低 8dB 以上、高频占比高、无基音、无尖峰
        br = (~near) & (db > floor + 8) & (db < speech_db - 8) & (hf > 0.35) & (pitch < 0.45) & (crest < 6)
        for a, b in runs(br, 15):
            if b - a > 70: continue
            seg = slice(max(0, a - 3), min(len(db), b + 3))
            score = float(hf[a:b].mean() - pitch[a:b].mean() + 0.02 * (b - a) - 0.05 * np.abs(np.diff(db[a:b])).mean())
            cands.append(dict(src=si, a=a, b=b, score=score, db=float(db[a:b].max() - speech_db), dur=(b - a) / 100))
        # 底噪：离讲话远、接近底噪、无尖峰的连续段
        quiet = (~near) & (db < floor + 4) & (crest < 5)
        for a, b in runs(quiet, 40):
            tones.append((si, a, b, x[a * HOP:b * HOP].copy(), float(speech_db)))
        cands_x = cands  # noqa
        globals()[f"X{si}"] = x
    # 去掉互相太近的候选，按得分取前 40
    cands.sort(key=lambda c: -c["score"])
    keep = []
    for c in cands:
        if all(not (c["src"] == k["src"] and abs(c["a"] - k["a"]) < 300) for k in keep):
            keep.append(c)
        if len(keep) >= 40: break
    meta = []
    for i, c in enumerate(keep):
        x = globals()[f"X{c['src']}"]
        a, b = (c["a"] - 4) * HOP, (c["b"] + 6) * HOP
        w = x[a:b].copy()
        n = int(0.02 * SR); w[:n] *= np.linspace(0, 1, n); w[-n:] *= np.linspace(1, 0, n)
        sf.write(os.path.join(outdir, f"breath_{i:02d}.wav"), w, SR)
        meta.append(dict(file=f"breath_{i:02d}.wav", src=os.path.basename(srcs[c["src"]]), t=round(c["a"] / 100, 2),
                         dur=round(len(w) / SR, 2), rel_db=round(c["db"], 1), score=round(c["score"], 3),
                         speech_db=speech_levels[c["src"]]))
    json.dump(meta, open(os.path.join(outdir, "breaths.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    # 底噪：最长的若干段拼成 20 秒，段间 50ms 交叉淡化
    tones.sort(key=lambda t: -(t[2] - t[1]))
    bed, need = [], 20 * SR
    fade = int(0.05 * SR)
    for si, a, b, w, sdb in tones:
        if sum(len(v) for v in bed) >= need: break
        bed.append(w)
    out = bed[0]
    for w in bed[1:]:
        r = np.linspace(0, 1, fade)
        out = np.concatenate([out[:-fade], out[-fade:] * (1 - r) + w[:fade] * r, w[fade:]])
    sf.write(os.path.join(outdir, "roomtone.wav"), out[:need], SR)
    rt_db = float(20 * np.log10(np.sqrt((out ** 2).mean()) + 1e-12))
    json.dump(dict(speech_db=float(np.mean(speech_levels)), roomtone_db=rt_db, n_breaths=len(meta)),
              open(os.path.join(outdir, "level.json"), "w"), indent=1)
    sheet(outdir, meta)
    print(f"吸气候选 {len(meta)} 个，底噪 {len(out[:need]) / SR:.1f}s，底噪比讲话低 {np.mean(speech_levels) - rt_db:.1f}dB")

def sheet(outdir, meta):
    import cv2
    tiles = []
    for m in meta:
        w, _ = sf.read(os.path.join(outdir, m["file"]), dtype="float32")
        f = frames(np.pad(w, (0, 2048)), 1024)
        s = 10 * np.log10(np.abs(np.fft.rfft(f * np.hanning(1024), axis=1)) ** 2 + 1e-10)[:, :256]
        s = np.clip((s - s.max() + 70) / 70, 0, 1)
        img = cv2.resize((s.T[::-1] * 255).astype(np.uint8), (240, 120))
        img = cv2.applyColorMap(img, cv2.COLORMAP_MAGMA)
        cv2.putText(img, f"{m['file'][7:9]} {m['dur']}s {m['rel_db']}dB", (4, 14), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1)
        tiles.append(img)
    while len(tiles) % 6: tiles.append(np.zeros_like(tiles[0]))
    rows = [np.hstack(tiles[i:i + 6]) for i in range(0, len(tiles), 6)]
    cv2.imwrite(os.path.join(outdir, "breaths_sheet.png"), np.vstack(rows))

if __name__ == "__main__":
    main()
