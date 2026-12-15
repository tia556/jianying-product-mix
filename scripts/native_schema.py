"""剪映专业版桌面草稿的空白结构工厂。所有时间单位均为整数微秒。"""
from __future__ import annotations

import json
from math import gcd
from pathlib import Path
import time
from uuid import uuid4

MIRRORS = ("draft_content.json", "draft_info.json", "draft_content.json.bak", "template.tmp", "template-2.tmp")
MATERIAL_KINDS = """ai_translates audio_balances audio_effects audio_fades audio_track_indexes audios beats
canvases chromas color_curves common_mask digital_humans drafts effects flowers green_screens handwrites hsl
images log_color_wheels loudnesses manual_deformations masks material_animations material_colors multi_language_refs
placeholders plugin_effects primary_color_wheels realtime_denoises shapes smart_crops smart_relights sound_channel_mappings
speeds stickers tail_leaders text_templates texts time_marks transitions video_effects video_trackings videos
vocal_beautifys vocal_separations""".split()


def guid():
    return str(uuid4()).upper()


def write(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def mirrors(out_folder, doc):
    folder = Path(out_folder)
    folder.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    for name in MIRRORS:
        with (folder / name).open("xb") as dst:
            dst.write(payload)


def meta(target_folder, project_id, duration_us):
    target = Path(target_folder).absolute()
    now = time.time_ns() // 1000
    return dict(draft_id=project_id, draft_name=target.name, draft_fold_path=target.as_posix(),
                draft_root_path=target.parent.as_posix(), tm_duration=duration_us, tm_draft_create=now,
                tm_draft_modified=now, tm_draft_removed=0, draft_cover="", draft_deeplink_url="",
                draft_is_invisible=False, draft_is_ai_packaging_used=False, draft_is_ai_shorts=False,
                draft_is_ai_translate=False, draft_is_article_video_draft=False, draft_is_from_deeplink="false",
                draft_is_web_article_video=False, draft_materials=[dict(type=i, value=[]) for i in (0, 1, 2, 3, 6, 7, 8)],
                draft_materials_copied_info=[], draft_segment_extra_info=[], draft_new_version="",
                draft_removable_storage_device="", draft_cloud_materials=[], draft_cloud_purchase_info="",
                draft_cloud_template_id="", draft_cloud_tutorial_info="", draft_cloud_last_action_download=False,
                draft_cloud_capcut_purchase_info="", draft_cloud_videocut_purchase_info="",
                cloud_package_completed_time="", draft_enterprise_info=dict(draft_enterprise_id="",
                draft_enterprise_name="", draft_enterprise_extra="", draft_enterprise_material=[]))


def document(name, duration_us, width=1080, height=1920, fps=30):
    now = int(time.time())
    d = gcd(width, height)
    platform = dict(app_id=3704, app_source="lv", app_version="5.9.0", os="windows")
    config = dict(adjust_max_index=1, attachment_info=[], combination_max_index=1, export_range=None,
                  extract_audio_last_index=1, lyrics_recognition_id="", lyrics_sync=True, lyrics_taskinfo=[],
                  maintrack_adsorb=True, material_save_mode=0, multi_language_current="none",
                  multi_language_list=[], multi_language_main="none", multi_language_mode="none",
                  original_sound_last_index=1, record_audio_last_index=1, sticker_max_index=1,
                  subtitle_keywords_config=None, subtitle_recognition_id="", subtitle_sync=True,
                  subtitle_taskinfo=[], system_font_list=[], video_mute=False, zoom_info_params=None)
    canvas = dict(width=width, height=height, ratio=f"{width//d}:{height//d}")
    keys = "adjusts audios effects filters handwrites stickers texts videos".split()
    return dict(id=guid(), name=name, duration=duration_us, fps=fps, canvas_config=canvas, config=config,
                color_space=0, cover=None, create_time=now, update_time=now, extra_info=None, source="default",
                render_index_track_mode_on=True, free_render_index_mode_on=False, group_container=None,
                keyframe_graph_list=[], keyframes={key: [] for key in keys}, version=360000, new_version="110.0.0",
                last_modified_platform=platform.copy(), platform=platform, relationships=[], mutable_config=None,
                retouch_cover=None, static_cover_image_path="", time_marks=None, tracks=[],
                materials={key: [] for key in MATERIAL_KINDS})


def track(doc, kind, name, muted=False):
    layer = dict(id=uuid4().hex, type=kind, name=name, attribute=int(muted),
                 flag=0, is_default_name=False, segments=[])
    doc["tracks"].append(layer)
    return layer


def clip_settings(scale=1., x=0., y=0.):
    return dict(alpha=1., flip=dict(horizontal=False, vertical=False), rotation=0.,
                scale=dict(x=scale, y=scale), transform=dict(x=x, y=y))


def segment(doc, tr, material_id, start, length, source=None, volume=1., clip=None):
    kind = tr["type"]
    idx = doc["tracks"].index(tr)
    z = sum(t["type"] != "audio" for t in doc["tracks"][:idx])
    speed = source["duration"]/length if kind == "video" else 1.
    seg = dict(id=uuid4().hex, material_id=material_id, speed=speed, volume=volume, last_nonzero_volume=volume or 1.,
               track_attribute=0, track_render_index=z if kind != "audio" else 0, render_index=idx if kind == "audio" else 0,
               target_timerange=dict(start=start, duration=length), source_timerange=source,
               common_keyframes=[], keyframe_refs=[], extra_material_refs=[], visible=True, reverse=False, clip=clip,
               is_tone_modify=False, enable_adjust=True, enable_color_correct_adjust=False, enable_color_curves=True,
               enable_color_match_adjust=False, enable_color_wheels=True, enable_lut=True, enable_smart_color_adjust=False)
    if kind != "text":
        speed_id = uuid4().hex
        seg["extra_material_refs"].append(speed_id)
        doc["materials"]["speeds"].append(dict(id=speed_id, mode=0, type="speed", speed=speed, curve_speed=None))
        seg["hdr_settings"] = dict(intensity=1., mode=1, nits=1000) if kind == "video" else None
    if clip is not None:
        seg["uniform_scale"] = dict(on=True, value=1.)
    tr["segments"].append(seg)
    return seg


def rgb(hex_color):
    color = hex_color.lstrip("#")
    if len(color) != 6:
        raise ValueError("请使用六位十六进制颜色")
    return [int(color[i:i+2], 16)/255 for i in (0, 2, 4)]


def subtitle(doc, tr, text, start_us, length_us, spec, font_path, narration=False):
    sh = spec["shadow"]
    shadows = []
    if sh["enabled"] and not narration:
        shadows.append(dict(diffuse=sh["blur_percent"]/100/6, alpha=sh["opacity_percent"]/100,
                            distance=sh["distance"], angle=sh["angle_degrees"],
                            content=dict(solid=dict(color=rgb(sh["color"])))))
    path = Path(font_path).as_posix()
    fid = str(spec["font_resource_id"])
    name = spec["font_name"]
    solid = dict(render_type="solid", solid=dict(alpha=1., color=rgb(spec["color"])))
    style = dict(fill=dict(alpha=1., content=solid), range=[0, len(text)], size=6 if narration else spec["font_size"],
                 bold=False, italic=False, underline=False, strokes=[], font=dict(id=fid, path=path), shadows=shadows)
    mid = uuid4().hex
    content = json.dumps(dict(styles=[style], text=text), ensure_ascii=False)
    doc["materials"]["texts"].append(dict(id=mid, content=content, typesetting=0, alignment=1, letter_spacing=0.,
          line_spacing=.02, line_feed=1, line_max_width=.85 if narration else .70, force_apply_line_max_width=False,
          check_flag=39, type="subtitle", global_alpha=1., font_path=path, font_resource_id=fid, font_name=name,
          font_id=fid, font_title=name))
    canvas = doc["canvas_config"]
    pos = spec["position"]
    clip = clip_settings() if narration else clip_settings(spec["scale_percent"]/100,
            pos["x"]*2/canvas["width"], pos["y"]*2/canvas["height"])
    return segment(doc, tr, mid, start_us, length_us, clip=clip)


def picture(doc, path, width, height, duration=None):
    mid = uuid4().hex
    crop = dict(upper_left_x=0., upper_left_y=0., upper_right_x=1., upper_right_y=0.,
                lower_left_x=0., lower_left_y=1., lower_right_x=1., lower_right_y=1.)
    doc["materials"]["videos"].append(dict(id=mid, material_id=mid, local_material_id="", audio_fade=None,
          category_id="", category_name="local", check_flag=63487, crop=crop, crop_ratio="free", crop_scale=1.,
          path=str(path), material_name=Path(path).name, media_path="", width=width, height=height,
          type="photo" if duration is None else "video", duration=duration or 10_800_000_000))
    return mid


def audio(doc, tr, name, path, start, length, duration, volume):
    mid = uuid4().hex
    doc["materials"]["audios"].append(dict(id=mid, local_material_id=mid, music_id=mid, app_id=0, category_id="",
          category_name="local", check_flag=3, copyright_limit_type="none", duration=duration, effect_id="",
          formula_id="", name=name, path=str(path), source_platform=0, type="extract_music", wave_points=[]))
    return segment(doc, tr, mid, start, length, source=dict(start=0, duration=duration), volume=volume)


def project(folder, target, docs):
    p = Path(folder)
    now = time.time_ns() // 1000
    uid = guid()
    ids = [d["id"] for d in docs]
    rows = [dict(id=d["id"], name=d["name"], is_marked_delete=False, create_time=now, update_time=now) for d in docs]
    cfg = dict(color_space=-1, hdr_vivid=False, mixed_track_mode_on=False, render_index_track_mode_on=True, use_float_render=False)
    data = dict(id=uid, main_timeline_id=ids[0], timelines=rows, create_time=now, update_time=now, version=0, config=cfg)
    dock = dict(dockIndex=0, ratio=1, timelineIds=ids, timelineNames=[d["name"] for d in docs])
    for doc in docs:
        child = p/"Timelines"/doc["id"]
        mirrors(child, doc)
        attach = child/"common_attachment"
        attach.mkdir()
        write(attach/"attachment_pc_timeline.json",
              dict(reference_lines_config=dict(horizontal_lines=[], vertical_lines=[], is_lock=False, is_visible=False),
                   safe_area_type=0))
    mirrors(p, docs[0])
    write(p/"Timelines/project.json", data)
    write(p/"Timelines/project.json.bak", data)
    write(p/"timeline_layout.json", dict(activeTimeline=ids[0], dockItems=[dock], layoutOrientation=1))
    info = meta(target, uid, docs[0]["duration"])
    info["draft_cover"] = "draft_cover.jpg"
    write(p/"draft_meta_info.json", info)
    return uid
