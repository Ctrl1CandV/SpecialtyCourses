"""按 script.json 逐段合成主讲克隆配音，并用语音识别回听，念错就重试。

用法（在 videovoice 环境、-I 模式下运行）:
  python -I tts_run.py <工作目录> [--voice A] [--only s3_01,s3_02]
输出: 工作目录/tts/{key}.wav 与 manifest.json（文本或声音配置变化的段才重做）。
"""
import sys, os, json, difflib, re, subprocess, argparse
from pathlib import Path
sys.stdout.reconfigure(encoding="utf-8")
import torch
os.environ["PATH"] = os.path.join(os.path.dirname(torch.__file__), "lib") + os.pathsep + os.environ["PATH"]
import numpy as np, soundfile as sf

ROOT = Path(__file__).resolve().parents[2]
MODEL_CACHE = Path.home() / ".cache/modelscope/models"
VOICE_CONFIG = ROOT / "课程/AI录课/本地归档/声音/voices.json"

ap = argparse.ArgumentParser()
ap.add_argument("work"); ap.add_argument("--voice"); ap.add_argument("--only", default="")
ap.add_argument("--voice-config", type=Path, default=VOICE_CONFIG, help="本地声音配置，参考音放在配置同目录的 ref/")
ap.add_argument("--model", type=Path, default=MODEL_CACHE / "OpenBMB--VoxCPM2/snapshots/master")
ap.add_argument("--denoiser", type=Path, default=MODEL_CACHE / "iic--speech_zipenhancer_ans_multiloss_16k_base/snapshots/master")
ap.add_argument("--asr-model", default="mobiuslabsgmbh/faster-whisper-large-v3-turbo")
args = ap.parse_args()
if not args.voice_config.is_file():
    ap.error(f"本地声音配置不可用：{args.voice_config}。可通过 --voice-config 指定配置。")
V = json.loads(args.voice_config.read_text(encoding="utf-8"))
vname = args.voice or V["default"]; voice = V[vname]
ref = args.voice_config.resolve().parent / "ref" / f"voice_{vname}.wav"
if not os.path.exists(ref):
    ref.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(voice["start"]), "-to", str(voice["end"]), "-i", voice["source"],
                    "-vn", "-ac", "1", "-ar", "48000", "-af", "highpass=f=70,loudnorm=I=-18:TP=-2", ref], check=True)

from voxcpm import VoxCPM
from faster_whisper import WhisperModel
tts = VoxCPM(voxcpm_model_path=str(args.model), zipenhancer_model_path=str(args.denoiser), enable_denoiser=True)
asr = WhisperModel(args.asr_model, device="cuda", compute_type="float16")
sr = tts.tts_model.sample_rate
tdir = os.path.join(args.work, "tts"); os.makedirs(tdir, exist_ok=True)
mpath = os.path.join(tdir, "manifest.json")
man = json.load(open(mpath, encoding="utf-8")) if os.path.exists(mpath) else {}
norm = lambda s: re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", s).lower()
only = set(x for x in args.only.split(",") if x)

def trim(w, thr=0.01):
    idx = np.where(np.abs(w) > thr)[0]
    if len(idx) == 0: return w
    return w[max(0, idx[0] - int(0.03 * sr)): min(len(w), idx[-1] + int(0.08 * sr))]

S = json.load(open(os.path.join(args.work, "script.json"), encoding="utf-8"))
todo = [(f"s{sl['slide']}_{k:02d}", st) for sl in S["slides"] if sl["spoken"] for k, st in enumerate(sl["steps"])]
for n, (key, st) in enumerate(todo):
    if only and key not in only: continue
    if not only and key in man and man[key]["text"] == st["text"] and man[key].get("voice") == vname: continue
    best = None
    for attempt in range(3):
        w = tts.generate(text=st["text"], prompt_wav_path=str(ref), prompt_text=voice["text"], reference_wav_path=str(ref),
                         cfg_value=voice["cfg"], inference_timesteps=voice["steps"], denoise=True)
        w = trim(np.asarray(w, dtype=np.float32))
        p = os.path.join(tdir, f"{key}.wav"); sf.write(p, w, sr)
        segs, _ = asr.transcribe(p, language="zh", initial_prompt="以下是普通话的数据结构课程讲解。")
        hyp = "".join(s.text for s in segs)
        score = difflib.SequenceMatcher(None, norm(st["text"]), norm(hyp)).ratio()
        cpm = len(norm(st["text"])) / (len(w) / sr) * 60
        print(f"[{n+1}/{len(todo)}] {key} try{attempt} score={score:.2f} {len(w)/sr:.1f}s {cpm:.0f}字/分 | {hyp[:60]}", flush=True)
        # 主讲本来语速快、偶尔吞字，所以门槛放宽，只排除明显念错或语速异常的
        if best is None or score > best[0]: best = (score, w, hyp)
        if score >= 0.8 and 150 <= cpm <= 520: break
    w = best[1]
    if voice.get("target_cpm"):
        cpm = len(norm(st["text"])) / (len(w) / sr) * 60
        if cpm > voice["target_cpm"] * 1.04:
            f = max(0.85, voice["target_cpm"] / cpm)
            tmp = os.path.join(tdir, "_tmp.wav"); sf.write(tmp, w, sr)
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", tmp, "-af", f"atempo={f:.3f}", os.path.join(tdir, f"{key}.wav")], check=True)
            w, _ = sf.read(os.path.join(tdir, f"{key}.wav"), dtype="float32")
    sf.write(os.path.join(tdir, f"{key}.wav"), w, sr)
    man[key] = {"text": st["text"], "voice": vname, "dur": len(w) / sr, "score": best[0], "asr": best[2]}
    json.dump(man, open(mpath, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
low = [k for k, v in man.items() if v["score"] < 0.8]
print("DONE", f"低分段 {low}" if low else "")
