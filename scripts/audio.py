"""本地 48 kHz 分轨混音。输入计划只读，选曲、音效时刻由任务给出。"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

import numpy as np
import pyloudnorm as pyln
import soundfile as sf
from scipy import ndimage, signal

SR, FPS = 48000, 30
STEP = SR // FPS
POUR = "瓶里倒酒咚咚咚音效"
POUR_ID = "6979951886828948767"
POUR_SHA = "8d5a8c2788ff6cdf3a636024a314e31af233d8b0737db1f85654c26c9a6df87f"
# 名称、动作前帧数、整段帧数、峰值目标 dBFS。倒酒不可合成。
FX = {
    "glass": ("瓶底轻落", 1, 13, -12.7),
    "tap": ("指尖轻点", 1, 7, -14.2),
    "box": ("盒面轻落", 3, 15, -13.3),
    "paper": ("纸面翻动", 4, 13, -17.8),
    "swoosh": ("轻扫", 7, 14, -16.8),
    "shutter": ("快门", 1, 8, -13.8),
    "reveal": ("揭晓", 1, 24, -16.3),
}


def read(path):
    return Path(path).read_text(encoding="utf-8-sig")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def local(job, value):
    name = os.path.expandvars(str(value or ""))
    require(name and "://" not in name, "请提供本地文件")
    f = (job / name).resolve(strict=True)
    require(f.is_file(), f"文件不存在 {f}")
    return f


def cache_audio(resource_id):
    """只查本机已下载清单。资源可能经剪映更新，绝不按时长推断名称。"""
    root = Path(os.environ["LOCALAPPDATA"]) / "JianyingPro/User Data/Cache/music"
    for r in json.loads(read(root / "downLoadcfg"))["list"]:
        if str(r.get("resourceId")) == str(resource_id):
            p = (root / r["path"]).resolve()
            if p.is_relative_to(root.resolve()) and p.is_file():
                return p
    raise FileNotFoundError(f"剪映下载清单没有可用的素材 {resource_id}")


def decode(path, offset, length):
    require(math.isfinite(offset) and offset >= 0, "offset 必须是非负秒数")
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin",
               "-protocol_whitelist", "file,pipe", "-ss", str(offset), "-i", str(path),
               "-map", "0:a:0", "-t", str(length / SR + .05), "-ac", "2",
               "-ar", str(SR), "-f", "f32le", "-"]
    result = subprocess.check_output(command, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    audio = np.frombuffer(result, "<f4").reshape(-1, 2)[:length].astype(float)
    require(len(audio) == length, f"{path.name} 从 {offset} 秒处剩余不足 {length/SR:.3f} 秒，请重选起点或素材")
    require(np.isfinite(audio).all() and np.max(abs(audio)) > 1e-6, f"{path.name} 片段静音或含无效采样")
    return audio


def db(x):
    return 20 * np.log10(np.maximum(x, 1e-10))


def gain(x):
    return 10 ** (x / 20)


def loud(x):
    value = float(pyln.Meter(SR).integrated_loudness(x))
    require(math.isfinite(value), "音轨无有效响度，请检查源音频")
    return value


def true_peak(x):
    # 4 倍过采样估计重建峰值
    high = signal.resample_poly(x, 4, 1, axis=0, window=("kaiser", 8.0))
    return float(db(np.max(abs(high))))


def low_cut(x, hz):
    return signal.sosfilt(signal.butter(2, hz, "highpass", fs=SR, output="sos"), x, axis=0)


def bell(x, hz, quality, amount):
    a = 10 ** (amount / 40)
    w = 2 * np.pi * hz / SR
    co, si = -2 * np.cos(w), np.sin(w) / (2 * quality)
    return signal.lfilter([1 + si*a, co, 1 - si*a], [1 + si/a, co, 1 - si/a], x, axis=0)


def energy(x):
    size = 240
    return np.sqrt((x[:len(x)//size*size].reshape(-1, size, 2) ** 2).mean(axis=(1, 2)) + 1e-12)


def smooth(values, radius):
    return ndimage.gaussian_filter1d(values, radius)


def lift(values, width):
    return ndimage.maximum_filter1d(values, width)


def expand(values, length, block=240):
    pos = np.arange(len(values)) * block + block / 2
    return np.interp(np.arange(length), pos, values)[:, None]


def limit_curve(x, ceiling):
    # 短时立体声联动削峰，同一个系数分配给所有轨，合并后能还原母带。
    blocks = np.max(abs(x).reshape(-1, 80, 2), axis=(1, 2))
    delta = np.maximum(0, db(blocks)-ceiling)
    for i in range(1, len(delta)):
        delta[i] = max(delta[i], delta[i-1] * .969)
    return gain(-expand(smooth(lift(delta, 13), 1.5), len(x), 80))


def voice(path, length):
    x, sr = sf.read(str(path), always_2d=True)
    require(sr == SR and len(x) == length and x.shape[1] in (1, 2),
            f"{path.name} 需为单声道或立体声 48000 Hz WAV，正好 {length} 个采样")
    require(np.isfinite(x).all() and np.max(abs(x)) > 1e-6, f"{path.name} 静音或含无效采样")
    if x.shape[1] == 1:
        x = np.repeat(x, 2, axis=1)
    x = bell(bell(low_cut(x, 68), 7100, 1, -1.35), 290, .86, -.55)
    dynamic = smooth(lift(db(smooth(energy(x), 7)), 20), 6)
    x *= gain(expand(-.35 * np.clip(dynamic + 22, -4, 10), len(x)))
    for target in (-15.7, -15.45):
        x *= gain(target - loud(x))
        x *= limit_curve(x, -3.6)
    return x


def ramp(time, start, end):
    return .5 - .5 * np.cos(np.pi * np.clip((time - start) / (end - start), 0, 1))


def music(job, spec, plan, vox):
    path = local(job, spec["path"]) if spec.get("path") else cache_audio(spec["resource_id"])
    offset = float(spec.get("offset", 0))
    x = decode(path, offset, len(vox))
    x = low_cut(x, 57)
    for hz, q, amount in ((470, .8, -1.25), (2050, .66, -3.3), (4900, 1, -1.35)):
        x = bell(x, hz, q, amount)
    x = .89 * x + .11 * x.mean(axis=1, keepdims=True)
    rms = db(smooth(energy(x), 72))
    curve = np.clip((np.median(rms) - rms) * .48, -3.8, 2.7)
    density = np.clip((db(smooth(energy(vox), 10)) + 30) / 14, 0, 1)
    curve -= 3.6 * smooth(lift(density, 15), 16)
    t = (np.arange(len(rms)) + .5) * 240 / SR
    curve += 1.4 * np.exp(-.5 * ((t - .28) / .52) ** 2)
    for part in plan.get("sections", []):
        at = part["start_frame"] / FPS if "start_frame" in part else float(part["start"])
        if part.get("key") in ("activity", "offer"):
            curve += 1.65 * np.exp(-.5 * ((t - at + .14) / .55) ** 2)
        if part.get("key") == "cta":
            curve -= 1.65 * ramp(t, at - .22, at + .2)
    t, end = np.arange(len(x)) / SR, len(x) / SR
    x *= gain(expand(curve, len(x)))
    x *= (ramp(t, 0, .045) * (1 - ramp(t, end - .68, end - .012)))[:, None]
    gap = float(spec.get("gap_lu", 14.5))
    require(10 <= gap <= 24, "gap_lu 建议在 10 到 24 之间")
    x *= gain(loud(vox) - gap - loud(x))
    return x, {"name": spec.get("name") or path.stem, "source": str(path), "offset": offset}


def local_pitch(bg, sample):
    if bg is None:
        return 660.0
    piece = bg[max(0, sample-7200):sample+28800].mean(axis=1)
    amp = np.abs(np.fft.rfft(np.hanning(len(piece))*piece, n=SR))
    notes = np.arange(32, 70)
    weights = [sum(amp[round(440 * 2**((n-69)/12) * k)] / (k**1.3) for k in range(1, 5))
               for n in notes]
    return 440 * 2 ** (((notes[np.argmax(weights)] - 69) % 12) / 12)


def synth(kind, rng, f0):
    _, pre, frames, _ = FX[kind]
    t = (np.arange(STEP * frames) - STEP * pre) / SR

    def hit(hz, decay, onset=0, bend=0):
        z = np.maximum(0, t - onset)
        wave = np.sin(2*np.pi*hz*z + bend*(1-np.exp(-z/.012)))
        return wave * (1-np.exp(-z/.001)) * np.exp(-z/decay)

    def noise(lo, hi):
        filt = signal.butter(2, (lo, hi), "bandpass", fs=SR, output="sos")
        v = signal.sosfilt(filt, rng.normal(size=t.shape))
        return v / np.std(v)

    def pulse(center, rise, decay):
        return np.exp(-np.maximum(0, (center-t)/rise)-np.maximum(0, (t-center)/decay))

    if kind == "glass":
        y = .78*hit(171, .037, bend=1.9) + .31*hit(365, .034) + .13*hit(1382, .089, .002)
        y += .09*hit(2310, .105, .003) + .38*noise(180, 4050)*pulse(0, .001, .012)
    elif kind == "tap":
        r = rng.uniform(.89, 1.15)
        y = .61*hit(548*r, .02) + .46*hit(1055*r, .011) + .45*hit(272*r, .024)
        y += .3*noise(725, 4400)*pulse(.001, .001, .006)
    elif kind == "shutter":
        y = noise(1000, 8100)*(pulse(0, .001, .009)+.71*pulse(.064, .002, .014))
        y += .62*hit(483, .018) + .42*hit(286, .016, .063) + .24*hit(1480, .018, .003)
    elif kind == "box":
        y = noise(125, 1300)*(.24*pulse(0, .003, .021) + .09*pulse(-.022, .03, .035))
        y += .74*hit(155, .061, bend=2.6) + .49*hit(289, .036) + .19*hit(531, .022, .024)
    elif kind == "paper":
        y = noise(270, 4700)*(.37*pulse(-.05, .035, .015) + .83*pulse(.01, .03, .041)
                              + .39*pulse(.08, .017, .024))
        y += .68*noise(150, 600)*pulse(0, .054, .081)
    elif kind == "swoosh":
        y = noise(150, 780)*pulse(-.045, .064, .078)
        y += noise(530, 2400)*pulse(0, .055, .032) + .26*noise(2200, 5200)*pulse(.03, .024, .028)
    elif kind == "reveal":
        y = .14*hit(f0*.5, .086) + .095*hit(f0*2.005, .18, .119)
        for dt, freq, weight in ((0, f0, 1.), (.115, 1.5*f0, .80)):
            y += weight*(.85*hit(freq, .112, dt) + .29*hit(freq*2.008, .092, dt)
                         + .075*hit(freq*3.94, .067, dt) + .04*noise(1500, 6200)*pulse(dt, .002, .018))
    else:
        raise ValueError(f"未知合成动作 {kind}")
    return np.repeat(y[:, None], 2, axis=1)


def action(job, cue, frames, bg, rng):
    kind = cue["kind"]
    frame = round(float(cue["time"]) * FPS)
    require(0 <= frame < frames, f"动作时刻越界 {cue['time']}")
    extra = {}
    if kind == "pour":
        require((cue.get("name") or POUR) == POUR and str(cue.get("resource_id", POUR_ID)) == POUR_ID,
                f"仅可用 {POUR}")
        path = local(job, cue["path"]) if cue.get("path") else cache_audio(POUR_ID)
        require(hashlib.sha256(path.read_bytes()).hexdigest() == POUR_SHA, "无法核实指定倒酒声，未使用替代音效")
        require(cue.get("note") and cue.get("duration"), "倒酒须注明真实画面动作及倒酒时长 duration")
        n = round(float(cue["duration"]) * FPS)
        require(1 <= n <= frames-frame, "倒酒时长超出片段")
        offset = float(cue.get("offset", 0))
        y = decode(path, offset, n*STEP)
        extra = {"source": str(path), "resource_id": POUR_ID, "offset": offset}
        label, start, target = POUR, frame, -16.
    else:
        require(kind in FX and not cue.get("path") and not cue.get("resource_id"),
                f"{kind} 只支持指定动作的合成音效，不读取其他采样")
        label, lead, count, target = FX[kind]
        label = cue.get("name") or label
        require("倒酒" not in label and POUR not in label, "倒酒禁止使用合成音效")
        raw = synth(kind, rng, local_pitch(bg, frame*STEP) if kind == "reveal" else 0)
        start = max(0, frame-lead)
        stop = min(frames, frame-lead+count)
        y = raw[(start-frame+lead)*STEP:(stop-frame+lead)*STEP]
        n = stop-start
    t = np.arange(len(y))/SR
    y *= (ramp(t, 0, min(.012, t[-1]*.2)) * (1-ramp(t, t[-1]-min(.045, t[-1]*.35), t[-1])))[:, None]
    require(np.max(abs(y)) > 1e-7, f"{kind} 片段为空")
    y *= gain(target-db(np.max(abs(y))))
    info = dict(time=round(frame/FPS, 6), kind=kind, name=label, note=cue.get("note", ""),
                start_frame=start, frames=n, **extra)
    return info, y, slice(start*STEP, (start+n)*STEP)


def write_pcm(path, x):
    require(np.isfinite(x).all() and np.max(abs(x)) < 1, f"{path.name} 分轨削波或无效")
    sf.write(str(path), x, SR, subtype="PCM_24")
    return sf.read(str(path), always_2d=True)[0]


def mix(job, item):
    key = item["id"]
    plan = json.loads(read(job/"plans_final"/(key+".json")))
    n = plan["frames"]
    require(plan["id"] == key and plan["fps"] == FPS and isinstance(n, int) and n >= FPS,
            "计划编号、帧数或帧率错误")
    require(abs(plan["duration"]-n/FPS) < 1e-5, "计划时长不对齐")
    dest, master = job/"tracks", job/"master"
    voice_file = local(job, plan["audio_path"])
    require(voice_file.suffix.lower() == ".wav", "口播源必须为 WAV")
    vox = voice(voice_file, n*STEP)
    bg, meta = None, None
    if item.get("music") is not None:
        bg, meta = music(job, item["music"], plan, vox)
    seed = int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "big")
    rng = np.random.default_rng(seed)
    fx = [action(job, cue, n, bg, rng) for cue in item.get("effects", [])]
    fx.sort(key=lambda e: e[2].start)
    bus = vox.copy() if bg is None else vox + bg
    end = 0
    for c, y, section in fx:
        require(section.start >= end, f"{c['time']} 秒音效重叠，请调整动作时间或减少提示音")
        bus[section] += y
        end = section.stop

    correction = gain(-15.2-loud(bus))
    bus *= correction
    scale = limit_curve(bus, -2.2)
    ceiling = bus * scale
    scale *= correction * gain(min(0, -1.85-true_peak(ceiling)))
    del bus, ceiling
    require(not dest.is_symlink() and not master.is_symlink(), "输出目录不可为软链接")
    dest.mkdir(exist_ok=True)
    master.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=job, prefix=".mix-") as stage:
        stage = Path(stage)
        def stem(name, data, info):
            filename = key + "_" + name + ".wav"
            info.update(path=str(dest/filename), frames=len(data)//STEP)
            return write_pcm(stage/filename, data)

        voice_data = {"name": plan["voice_name"]}
        vox = stem("vox", vox*scale, voice_data)
        bus = vox.copy()
        if bg is not None:
            bg = stem("bg", bg*scale, meta)
            bus += bg
        peak = None
        for i, (cue, data, section) in enumerate(fx, 1):
            y = stem(f"fx{i}", data*scale[section], cue)
            peak = max(-200 if peak is None else peak, float(db(np.max(abs(y)))))
            bus[section] += y
        output = write_pcm(stage/(key+".wav"), bus)
        met = dict(lufs=round(loud(output), 3), true_peak=round(true_peak(output), 3),
                   voice_lufs=round(loud(vox), 3),
                   music_lufs=None if bg is None else round(loud(bg), 3),
                   fx_peak=None if peak is None else round(peak, 3))
        require(-16 <= met["lufs"] <= -14.6 and met["true_peak"] < -1.55,
                f"响度或峰值超出目标，请复核素材和混音 {met}")
        if meta:
            require(abs(met["voice_lufs"]-met["music_lufs"]-float(item["music"].get("gap_lu", 14.5))) < 1.5,
                    "人声与音乐响度差异常")
        info = dict(id=key, frames=n, voice_gain=1., voice=voice_data, music=meta,
                    effects=[c for c, _, _ in fx], metrics=met)
        receipt = stage/(key+".json")
        receipt.write_text(json.dumps(info, ensure_ascii=False, indent=2, allow_nan=False), "utf8")
        outputs = [(p, (master if p.name == key+".wav" else dest)/p.name) for p in stage.glob("*.wav")]
        sources = {voice_file} | {Path(m["source"]) for m in [meta, *info["effects"]] if m and "source" in m}
        require(not any(p.resolve() in sources for _, p in outputs), "输入音频和写入路径冲突")
        for temp, target in outputs:
            temp.replace(target)
        receipt.replace(dest/receipt.name)
        print(key, met, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job", type=Path)
    parser.add_argument("--only", nargs="+", metavar="ID")
    args = parser.parse_args()
    job = args.job.resolve(strict=True)
    items = json.loads(read(job/"job.json"))["items"]
    ids = [x["id"] for x in items]
    require(ids and all(isinstance(x, str) and re.fullmatch("[0-9]+", x) for x in ids)
            and len(ids) == len(set(ids)), "每条 id 必须是唯一的数字字符串")
    chosen = set(args.only or ids)
    require(chosen.issubset(ids), f"找不到编号 {chosen-set(ids)}")
    for item in items:
        if item["id"] in chosen:
            try:
                mix(job, item)
            except (ValueError, OSError, KeyError, subprocess.CalledProcessError) as exc:
                parser.error(f"{item['id']} 混音失败，停止后续处理。{exc}")


if __name__ == "__main__":
    main()
