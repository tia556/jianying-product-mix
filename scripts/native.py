"""生成本地可编辑的多时间线剪映工程。默认只写批次工作目录。"""
from __future__ import annotations

import argparse
from functools import lru_cache
import io
import json
import math
import os
from pathlib import Path
import shutil
import subprocess as sp
import tempfile
import wave

from PIL import Image, ImageOps
from common import get_job, load, path, require, sha, digest
from single_line import validate_plan, clean_text
import native_schema as ns


def us(frames, fps):
    require(type(frames) is int and frames >= 0, "时间须为非负整数帧")
    return round(frames*1_000_000/fps)


def span(item, fps):
    a, b = item["start_frame"], item["end_frame"]
    require(a < b and item.get("duration_frames", b-a) == b-a, "无效的片段长度")
    start = us(a, fps)
    return start, us(b, fps)-start


def capture(args):
    r = sp.run(args, stdin=sp.DEVNULL, capture_output=True, timeout=90,
               creationflags=getattr(sp, "CREATE_NO_WINDOW", 0))
    require(not r.returncode, r.stderr.decode("utf-8", "replace")[-500:] or "媒体解析失败")
    return r.stdout


@lru_cache(maxsize=8192)
def probe(src):
    data = json.loads(capture(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
        "stream=width,height,duration:stream_side_data=rotation:format=duration", "-of", "json", str(src)]))
    row = data["streams"][0]
    require(not any(float(x.get("rotation", 0))%360 for x in row.get("side_data_list", [])),
            f"请先在排镜步骤转正视频 {src}")
    dur = row.get("duration")
    if dur in (None, "N/A"):
        dur = data["format"]["duration"]
    return int(row["width"]), int(row["height"]), round(float(dur)*1_000_000)


def picture_scale(w, h, canvas):
    ratio = (w/h)/(canvas["width"]/canvas["height"])
    return ns.clip_settings(round(max(ratio, 1/ratio), 12))


class Batch:
    def __init__(self, job, root, target):
        self.job, self.root, self.target = job, root, target
        self.config = load(job/"settings.json")
        self.canvas = self.config["canvas"]
        self.fps = self.canvas["fps"]
        self.hashes, self.external = {}, {}
        self.font = self.config["subtitle_jianying_ui"]
        fid = str(self.font["font_resource_id"])
        require(fid.isascii() and fid.isdigit(), "无法识别字体资源号")
        font = path(job, self.font["font_path"])
        require(font.suffix.lower() in {".ttf", ".otf", ".ttc"}, "需使用本机字体文件")
        self.font_path = self.embed(font, "fonts/"+fid, "font"+font.suffix.lower())
        wm = self.config.get("watermark")
        self.mark = None
        if wm and wm.get("enabled", True):
            image = path(job, wm["path"])
            with Image.open(image) as src:
                require(src.format == "PNG" and "A" in src.getbands(), "角标需为透明 PNG")
                lo, hi = src.getchannel("A").getextrema()
                require(lo == 0 and hi > 0, "角标需要透明区域和可见图案")
                require(wm.get("original_size", list(src.size)) == list(src.size), "角标尺寸已变化")
                self.mark = src.convert("RGBA")
            require(not wm.get("sha256") or sha(image) == wm["sha256"], "角标与已确认版本不同")
            self.mark_path = self.embed(image, "images")
        self.embed_all = bool(load(job/"job.json").get("embed_videos", False))

    def embed(self, src, group, filename=None):
        require(src.is_file(), f"文件不存在 {src}")
        checksum = sha(src)
        rel = Path("Resources") / group / (filename or checksum[:24]+src.suffix.lower())
        dest = self.root/rel
        if not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dest)
        require(sha(dest) == checksum, f"资源复制校验失败 {src}")
        self.hashes[rel.as_posix()] = checksum
        return (self.target/rel).as_posix()

    def video(self, src):
        if self.embed_all or src.is_relative_to(self.job):
            return self.embed(src, "video")
        st = src.stat()
        self.external[str(src)] = [st.st_size, st.st_mtime_ns]
        return str(src)

    def cover(self, src, frame):
        decoded = capture(["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{frame:.6f}", "-threads", "2",
            "-i", str(src), "-map", "0:v:0", "-frames:v", "1", "-vf",
            "scale=270:480:force_original_aspect_ratio=increase,crop=270:480,setsar=1",
            "-threads", "1", "-c:v", "png", "-f", "image2pipe", "-"])
        with Image.open(io.BytesIO(decoded)) as image:
            cover = image.convert("RGBA")
        if self.mark:
            cover.alpha_composite(ImageOps.fit(self.mark, cover.size, method=Image.Resampling.LANCZOS))
        return cover.convert("RGB")

    def audio_clip(self, doc, tr, row, total, gain=1., full=False):
        n, start = row["frames"], row.get("start_frame", 0)
        require(n > 0 and start+n <= total and (not full or (start == 0 and n == total)), "音轨时长不匹配")
        require(math.isfinite(gain) and 0 < gain <= 10, "无效音量")
        file = path(self.job, row["path"])
        with wave.open(str(file), "rb") as w:
            require(w.getnchannels() in (1, 2) and w.getframerate() == 48000 and
                    w.getnframes() == round(n*48000/self.fps), f"请使用与画面帧数相符的 48kHz WAV {file}")
        begin = us(start, self.fps)
        ns.audio(doc, tr, row.get("name") or row.get("title") or file.stem, self.embed(file, "audio"),
                 begin, us(start+n, self.fps)-begin, us(n, self.fps), gain)

    def sound(self, doc, mix, plan):
        total = plan["frames"]
        require(mix["id"] == plan["id"] and mix["frames"] == total, "音源编号或帧数不匹配")
        voice = plan["voice_name"]
        require(voice == self.config["voice_name"] == mix["voice"]["name"], "旁白音色不符")
        self.audio_clip(doc, ns.track(doc, "audio", voice), mix["voice"], total, float(mix.get("voice_gain", 1)), True)
        if mix.get("music"):
            self.audio_clip(doc, ns.track(doc, "audio", "背景音乐"), mix["music"], total, full=True)
        layers = []
        for item in sorted(mix.get("effects", []), key=lambda x: x["start_frame"]):
            for lane in layers:
                if item["start_frame"] >= lane["end"]:
                    break
            else:
                suffix = f" {len(layers)+1}" if layers else ""
                lane = dict(track=ns.track(doc, "audio", "动作音效"+suffix))
                layers.append(lane)
            self.audio_clip(doc, lane["track"], item, total)
            lane["end"] = item["start_frame"] + item["frames"]

    def timeline(self, item):
        uid = item["id"]
        p = load(self.job/"plans_final"/(uid+".json"))
        mix = load(self.job/"tracks"/(uid+".json"))
        source = self.job/"plans_source"/(uid+".json")
        validate_plan(p, source=load(source) if source.is_file() else None)
        require(p["id"] == uid and p["title"] == item["title"], "计划与条目编号或标题不一致")
        if "blocks" in item:
            require(item["blocks"] == p["script_blocks"] and
                    clean_text("".join(item["blocks"])) == "".join(x["text"] for x in p["captions"]),
                    f"{uid} 字幕与原稿不一致")
        require(all(p[k] == self.canvas[k] for k in ("width","height","fps")), "画幅或帧率不一致")
        length = us(p["frames"], self.fps)
        name = uid+"_"+item["title"]
        doc = ns.document(name, length, **self.canvas)
        video = ns.track(doc, "video", "产品画面", muted=True)
        used, cursor = {}, 0
        for shot in p["shots"]:
            start, dur = span(shot, self.fps)
            require(start == cursor, "画面时间不连续")
            src = path(self.job, shot["path"])
            w, h, full = probe(src)
            require((w, h) == (shot["display_width"], shot["display_height"]) and not shot["rotation"],
                    f"源视频尺寸或方向有变化 {src}")
            offset = round(shot["in"]*1_000_000)
            requested = round(shot["source_duration"]*1_000_000)
            require(requested > 0 and offset >= 0 and offset+requested <= full+1000, f"源区间不合法 {src}")
            take = min(requested, full-offset)
            require(take > 0, f"没有可剪区间 {src}")
            if src not in used:
                used[src] = ns.picture(doc, self.video(src), w, h, full)
            ns.segment(doc, video, used[src], start, dur, source=dict(start=offset, duration=take),
                       volume=0., clip=picture_scale(w, h, self.canvas))
            if not cursor:
                cover = self.cover(src, (offset+min(600000, take//2))/1_000_000)
            cursor += dur
        require(cursor == length and length > 0, "画面末帧与时间线不一致")
        text = ns.track(doc, "text", "字幕 | "+self.font["font_name"])
        for line in p["captions"]:
            ns.subtitle(doc, text, line["text"], *span(line, self.fps), self.font, self.font_path)
        self.sound(doc, mix, p)
        if self.mark:
            mark = ns.track(doc, "video", "角标 | 顶层透明PNG")
            mid = ns.picture(doc, self.mark_path, *self.mark.size)
            ns.segment(doc, mark, mid, 0, length, source=dict(start=0, duration=length), volume=0.,
                       clip=picture_scale(*self.mark.size, self.canvas))
        row = dict(id=uid, name=name, timeline_id=doc["id"], frames=p["frames"], duration_us=length,
                   captions=len(p["captions"]), shots=len(p["shots"]), music=int(bool(mix.get("music"))),
                   effects=len(mix.get("effects", [])), watermark=bool(self.mark))
        return doc, cover, row


def verify(folder, target, docs):
    proj = load(folder/"Timelines/project.json")
    layout = load(folder/"timeline_layout.json")
    info = load(folder/"draft_meta_info.json")
    ids = [d["id"] for d in docs]
    require(len(set(ids)) == len(ids) and proj["id"] == info["draft_id"] and Path(info["draft_fold_path"]) == target,
            "工程编号或路径不一致")
    require(proj["config"]["render_index_track_mode_on"] and proj["main_timeline_id"] == layout["activeTimeline"] == ids[0]
            and [r["id"] for r in proj["timelines"]] == layout["dockItems"][0]["timelineIds"] == ids,
            "时间线布局有误")
    for loc, doc in [(folder, docs[0])] + [(folder/"Timelines"/doc["id"], doc) for doc in docs]:
        require((loc/"draft_cover.jpg").stat().st_size and all(load(loc/f) == doc for f in ns.MIRRORS),
                "时间线封面或镜像验证失败")
        table = {m["id"]:m for items in doc["materials"].values() for m in items}
        z = 0
        for tr in doc["tracks"]:
            end = 0
            for seg in tr["segments"]:
                t = seg["target_timerange"]
                require(end <= t["start"] and t["duration"] > 0, "片段重叠或无长度")
                end = t["start"]+t["duration"]
                require(end <= doc["duration"] and seg["material_id"] in table and
                        all(x in table for x in seg["extra_material_refs"]), "轨道越界或素材编号错误")
                if tr["type"] != "audio":
                    require(seg["track_render_index"] == z, "画面层级有误")
            if tr["type"] != "audio":
                require(end == doc["duration"], "可视轨道末帧不一致")
                z += 1


def build(job, data, folder, target):
    batch = Batch(job, folder, target)
    rows, covers, docs = [], [], []
    for item in data["items"]:
        doc, cover, row = batch.timeline(item)
        docs.append(doc)
        covers.append(cover)
        rows.append(row)
    uid = ns.project(folder, target, docs)
    for doc, image in zip(docs, covers):
        image.save(folder/"Timelines"/doc["id"]/"draft_cover.jpg", quality=93)
    shutil.copyfile(folder/"Timelines"/docs[0]["id"]/"draft_cover.jpg", folder/"draft_cover.jpg")
    verify(folder, target, docs)
    return dict(project_id=uid, name=data["name"], project_path=str(target), timelines=rows,
                external_sources=batch.external, embedded_files=len(batch.hashes), free_layers=True,
                mirrors_verified=True, registration_checked=False, native_open_verified=False)


def clean_target(root, name):
    require(root.is_dir() and root.parent != root, "请选择已存在的本机剪映草稿目录")
    dst = root/name
    require(not os.path.lexists(dst) and dst.resolve().parent == root, f"已有同名项目或路径不安全，拒绝覆盖 {dst}")
    return dst


def run(job, install_root=None):
    job = job.resolve(strict=True)
    raw = load(job/"job.json")
    data = get_job(job, approved=any("blocks" in it for it in raw["items"]))
    name = data["name"]
    require(not Path(name).is_reserved() and name.casefold() != "report.json", "工程名不合法")
    output = job/"native"
    if install_root is not None:
        require(os.name == "nt", "可选的本机剪映安装步骤仅适用于 Windows")
        root = install_root.resolve(strict=True)
        require(not job.is_relative_to(root) and not root.is_relative_to(job), "草稿根目录和批次目录必须分开")
        target = clean_target(root, name)
    else:
        require(not os.path.lexists(output), "已有本地草稿，请保留原版本并为修改版建立新批次")
        target = output/name
    # 在扫描目录外组装。Windows 的 rename 不替换已存在的同名目录。
    parent = root.parent if install_root is not None else job
    with tempfile.TemporaryDirectory(dir=parent, prefix=".native-build-") as temp:
        stage = Path(temp)/"native"
        project = stage/name
        project.mkdir(parents=True)
        report = build(job, data, project, target)
        if install_root is None:
            ns.write(stage/"report.json", report)
            require(not os.path.lexists(output), "暂存期间出现同名目录")
            stage.rename(output)
        else:
            require(clean_target(root, name) == target, "目标目录变化")
            project.rename(target)
    return report


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("job", type=Path)
    cli.add_argument("--install-root", type=Path, help="显式将新草稿另存到现有剪映本地草稿根目录")
    args = cli.parse_args()
    result = run(args.job, args.install_root)
    print(json.dumps(dict(path=result["project_path"], timelines=len(result["timelines"]),
                          external_sources=len(result["external_sources"])), ensure_ascii=False))
