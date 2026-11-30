"""量每段合成配音的音高（中位基频）和语速，给 render.py 把偏高、偏急的段往主讲本人的音区拉。

用法（videovoice 环境，有 librosa）:
  python -I prosody.py <工作目录>
输出: 工作目录/tts/prosody.json，{段号: {f0, cpm}}；只重量 wav 比记录新的段。
主讲 2026-11-28 觉得“偏急促偏高昂”的句子太多，要多一些低沉稳重的。参考音 voice_A 中位基频约 151Hz，
合成段中位 155Hz、90 分位 176Hz，偏高的主要是上半段。
"""
import json, os, re, sys
import numpy as np, soundfile as sf, librosa

sys.stdout.reconfigure(encoding="utf-8")
work = sys.argv[1]
tdir = os.path.join(work, "tts")
man = json.load(open(os.path.join(tdir, "manifest.json"), encoding="utf-8"))
path = os.path.join(tdir, "prosody.json")
old = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {}
norm = lambda s: re.sub(r"[^一-鿿A-Za-z0-9]", "", s)
res, n = {}, 0
for k, v in man.items():
    wav = os.path.join(tdir, k + ".wav")
    if not os.path.exists(wav): continue
    if k in old and old[k].get("mtime") == os.path.getmtime(wav):
        res[k] = old[k]; continue
    w, sr = sf.read(wav, dtype="float32")
    if w.ndim > 1: w = w.mean(1)
    w16 = librosa.resample(w, orig_sr=sr, target_sr=16000)
    f0, vf, _ = librosa.pyin(w16, fmin=70, fmax=400, sr=16000, frame_length=1024)
    f = f0[vf]
    res[k] = {"f0": float(np.median(f)) if len(f) else 0.0, "cpm": len(norm(v["text"])) / (len(w) / sr) * 60,
              "mtime": os.path.getmtime(wav)}
    n += 1
json.dump(res, open(path, "w", encoding="utf-8"), indent=0)
a = np.array([[r["f0"], r["cpm"]] for r in res.values() if r["f0"] > 0])
print(f"量了 {n} 段，共 {len(res)} 段；基频 10/50/90 分位 {np.percentile(a[:, 0], [10, 50, 90]).round(0)}，"
      f"语速 {np.percentile(a[:, 1], [10, 50, 90]).round(0)} 字/分")
