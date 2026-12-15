"""Render an approved product-mix job locally and verify the published MP4 files."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from fractions import Fraction
from functools import lru_cache
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys
import tempfile

import numpy as np
from PIL import Image, ImageFont, ImageOps

sys.dont_write_bytecode = True
from single_line import validate_plan, clean_text

FLAGS = (sp.CREATE_NO_WINDOW | sp.BELOW_NORMAL_PRIORITY_CLASS) if os.name == 'nt' else 0
FF = ['ffmpeg', '-nostdin', '-hide_banner', '-xerror', '-v', 'error']


def require(test, message):
    if not test:
        raise ValueError(message)


def read(path):
    return json.loads(path.read_text('utf-8-sig'))


def digest(path):
    with path.open('rb') as file:
        return hashlib.file_digest(file, 'sha256').hexdigest()


def run(args, cwd=None):
    r = sp.run([str(a) for a in args], cwd=cwd, capture_output=True, stdin=sp.DEVNULL, creationflags=FLAGS)
    if r.returncode:
        raise RuntimeError(r.stderr.decode('utf-8', 'replace')[-1800:] or f'{args[0]} 退出码 {r.returncode}')
    return r.stdout, r.stderr.decode('utf-8', 'replace')


def streams(path):
    return json.loads(run(['ffprobe', '-v', 'error', '-show_streams', '-of', 'json', path])[0])['streams']


def signature(path):
    s = path.stat()
    return path, s.st_size, s.st_mtime_ns


@lru_cache(maxsize=1024)
def inspect_source(path, size, mtime):
    v = next(s for s in streams(path) if s['codec_type'] == 'video')
    angle = next((s['rotation'] for s in v.get('side_data_list', []) if 'rotation' in s),
                 v.get('tags', {}).get('rotate', 0))
    return digest(path), int(round(float(angle))) % 360, (v['width'], v['height']), float(v.get('duration', 0))


def rotation_filter(s, info):
    # FFmpeg autorotates a real display matrix. A proxy already in display orientation
    # can carry a legacy plan rotation, which must not be applied a second time.
    _, matrix, raw, length = info
    if length:
        require(s['in']+s['source_duration'] <= length+.08, f"素材截点越界 {s['path']}")
    display = (s['display_width'], s['display_height'])
    angle = round(float(s.get('rotation', 0))) % 360
    require(matrix % 90 == angle % 90 == 0, '仅支持直角旋转')
    if matrix:
        require((raw[::-1] if matrix in (90, 270) else raw) == display, f"旋转尺寸不符 {s['path']}")
        return ''
    if angle in (90, 270) and raw == display and raw != raw[::-1]:
        return ''
    require((raw[::-1] if angle in (90, 270) else raw) == display, f"素材尺寸不符 {s['path']}")
    return {0:'', 90:'transpose=cclock,', 180:'hflip,vflip,', 270:'transpose=clock,'}[angle]


def check_audio(a, n):
    require(int(a['sample_rate']) == 48000 and a['channels'] == 2, '需要 48 kHz 立体声')
    require(Fraction(a['time_base'])*int(a['duration_ts'])*48000 == n, '音频与视频总帧数不符')


def preflight(job, item, cfg, p, master):
    fps, w, h, n = (p[k] for k in ('fps','width','height','frames'))
    require(0 < fps < 100 and int(fps) == fps and w % 2 == h % 2 == 0, '帧率或尺寸异常')
    require(all(p[k] == cfg['canvas'][k] for k in ('width','height','fps')), '画幅与任务配置不符')
    require(p['id'] == item['id'] and p['title'] == item['title'], '计划编号或标题与任务不符')
    require(p['voice_name'] == cfg['voice_name'], '音色与任务配置不符')
    require(n*48000 % fps == 0, '总帧数无法对应整数音频采样数')
    a, = streams(master)
    require(a['codec_name'].startswith('pcm_'), '母带需为未压缩 WAV')
    check_audio(a, n*48000//fps)
    metrics = validate_plan(p)
    require(metrics['max_chars'] <= cfg['subtitle_policy']['max_chars'], '字幕行过长')
    script = p.get('script_blocks')
    if script and all(isinstance(b, str) for b in script):
        require(''.join(c['text'] for c in p['captions']) == ''.join(map(clean_text,script)), '字幕与口播原稿不一致')
    sources, filters, last = {}, [], 0
    for shot in p['shots']:
        start, end = shot['start_frame'], shot['end_frame']
        require(start == last and end > start and round(shot['start']*fps) == start
                and round(shot['duration']*fps) == end-start == shot['duration_frames'], '镜头帧不连续')
        require(shot['in'] >= 0 and shot['source_duration'] > 0, '素材入点或时长异常')
        path = (job/shot['path']).resolve(strict=True)
        shot['path'] = str(path)
        info = inspect_source(*signature(path))
        sources[str(path)] = info[0]
        filters.append(rotation_filter(shot, info))
        last = end
    require(last == n, '镜头末帧不齐')
    return sources, filters


def stamp(frame, fps):
    # libass truncates milliseconds. A decisecond PTS can be just below the
    # exact integer in binary. Round the event down strictly, within one frame.
    x = max(0, (frame*100-1)//fps)
    return f'{x//360000}:{x//6000%60:02d}:{x//100%60:02d}.{x%100:02d}'


def colour(rgb, opacity=100):
    require(re.fullmatch('#[0-9a-fA-F]{6}',rgb) and 0 <= opacity <= 100, '颜色或不透明度错误')
    return f'&H{round((100-opacity)*2.55):02X}{rgb[5:7]}{rgb[3:5]}{rgb[1:3]}'


def write_assets(wd, p, cfg, font, mark):
    w,h,fps = p['width'],p['height'],p['fps']
    style = cfg['subtitle_jianying_ui']
    shadow = style['shadow']
    (wd/'fonts').mkdir()
    shutil.copyfile(font,wd/'fonts'/('body'+font.suffix))
    face = ImageFont.truetype(str(font),64)
    family = ' '.join(face.getname())
    require(not any(c in family for c in ',\n\r'), '字体内部名称含 ASS 保留字符')
    size = style['font_size'] * 6 * sum(face.getmetrics())/64
    scale = style['scale_percent']
    x = w/2 + style['position']['x']
    y = h/2 - style['position']['y']
    angle = math.radians(shadow['angle_degrees'])
    sx,sy = x+shadow['distance']*math.cos(angle), y-shadow['distance']*math.sin(angle)
    blur = shadow['blur_percent']*.45
    require(0 < x < w and 0 < y < h and scale > 0 and size > 0, '字幕样式或位置无效')
    with Image.open(mark) as im:
        require(im.format == 'PNG' and list(im.size) == cfg['watermark']['original_size'], '角标文件尺寸错误')
        overlay = ImageOps.fit(im.convert('RGBA'),(w,h),method=Image.Resampling.LANCZOS)
    alpha = overlay.getchannel('A')
    require(alpha.getextrema()[0] == 0 and alpha.getextrema()[1] > 0, '角标必须带有透明区域与可见内容')
    overlay.save(wd/'overlay.png')
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 2
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709
[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
"""
    for key, col in [('Body',colour(style['color'])), ('Shadow',colour(shadow['color'],shadow['opacity_percent']))]:
        header += f'Style: {key},{family},{size:.3f},{col},{col},&H00000000,&H00000000,0,0,0,0,{scale},{scale},0,0,1,0,0,5,0,0,0,1\n'
    header += '[Events]\nFormat: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text\n'
    rows = []
    for c in p['captions']:
        text = c['text']
        require(text.isalnum(), '字幕含标点、空格或换行')
        a,b = stamp(c['start_frame'],fps),stamp(c['end_frame'],fps)
        if shadow['enabled']:
            rows.append(fr'Dialogue: 0,{a},{b},Shadow,,0,0,0,,{{\pos({sx:.2f},{sy:.2f})\blur{blur:.2f}}}{text}')
        rows.append(fr'Dialogue: 1,{a},{b},Body,,0,0,0,,{{\pos({x:.2f},{y:.2f})}}{text}')
    (wd/'cc.ass').write_text(header+'\n'.join(rows)+'\n',encoding='utf-8-sig')
    return overlay, y


def encode(p, master, wd, out, rotation, cpu):
    fps,w,h = p['fps'],p['width'],p['height']
    cmd = FF + ['-y','-filter_complex_threads','3']
    graph, labels = [], []
    for i,(s,turn) in enumerate(zip(p['shots'],rotation)):
        dur, frames = s['source_duration'],s['duration_frames']
        speed = dur*fps/frames
        cmd += ['-threads','2','-ss',f"{s['in']:.8f}",'-t',f'{dur+.08:.8f}','-i',s['path']]
        graph.append(f'[{i}:v:0]{turn}trim=duration={dur:.8f},setpts=(PTS-STARTPTS)/{speed:.9f},'
                     f'fps=fps={fps}:start_time=0:round=near,scale={w}:{h}:force_original_aspect_ratio=increase:'
                     f'force_divisible_by=2:flags=bicubic,crop={w}:{h},setsar=1,format=yuv420p,'
                     f'tpad=stop_mode=clone:stop_duration=0.25,trim=end_frame={frames},settb=1/{fps},setpts=N[v{i}]')
        labels.append(f'[v{i}]')
    count = len(labels)
    cmd += ['-i',master,'-threads','1','-i',wd/'overlay.png']
    graph += [f"{''.join(labels)}concat=n={count}:v=1:a=0,settb=1/{fps},setpts=N,ass=filename=cc.ass:fontsdir=fonts[cc]",
              f'[{count+1}:v]format=yuva420p[wm]','[cc][wm]overlay=0:0:repeatlast=1,format=yuv420p[v]']
    enc = (['-c:v','libx264','-preset','veryfast','-crf','18','-threads','5'] if cpu else
           ['-c:v','h264_nvenc','-preset','p5','-rc','vbr','-cq','18','-b:v','9M','-maxrate','18M','-bufsize','36M'])
    cmd += ['-filter_complex',';'.join(graph),'-map','[v]','-map',f'{count}:a:0',*enc,
            '-g',str(fps*2),'-r',str(fps),'-pix_fmt','yuv420p','-colorspace','bt709','-color_trc','bt709',
            '-color_primaries','bt709','-c:a','aac','-b:a','256k','-ar','48000','-ac','2','-movie_timescale','48000',
            '-movflags','+faststart','-metadata','title='+p['title'],out]
    run(cmd,wd)

def check_ink(wd, p, cfg, movie, overlay, y):
    """Make a reference glyph mask once per line and compare the encoded pixels on every frame."""
    w,h,fps = p['width'],p['height'],p['fps']
    style = cfg['subtitle_jianying_ui']
    top = max(0,int(y - style['font_size']*6*style['scale_percent']/100 - 16)//2*2)
    bottom = min(h, int(2*y-top+2)//2*2)
    area = bottom-top
    pick = "select='" + '+'.join(f"eq(n,{c['start_frame']})" for c in p['captions']) + "'"
    crop = f'crop={w}:{area}:0:{top},format=gray'
    reference = (wd/'cc.ass').read_text('utf-8-sig')
    reference = re.sub(r'(?m)^(Style: Body,[^,]+,[^,]+,)&H[0-9a-fA-F]+',r'\g<1>&H00FFFFFF',reference)
    (wd/'ink.ass').write_text('\n'.join(line for line in reference.splitlines()
                                        if not line.startswith('Dialogue: 0,'))+'\n',encoding='utf-8-sig')
    raw = ['-fps_mode','passthrough','-threads','1','-pix_fmt','gray','-f','rawvideo','-']
    pre = FF + ['-threads','2','-filter_threads','1']
    b = run(pre+['-f','lavfi','-i',f"color=black:size={w}x{h}:rate={fps}:duration={p['frames']/fps:.9f}",
                '-vf',pick+',ass=filename=ink.ass:fontsdir=fonts,'+crop,*raw],wd)[0]
    masks = np.frombuffer(b,np.uint8).reshape(len(p['captions']),area,w)
    alpha = np.asarray(overlay.getchannel('A'))[top:bottom]
    rgb = bytes.fromhex(style['color'][1:])
    target = float(np.dot(list(rgb), [.2126,.7152,.0722]))
    reports = []
    with tempfile.TemporaryFile(dir=wd) as err, sp.Popen([*pre,'-i',movie,'-map','0:v:0','-vf',crop,*raw],
                 stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=err, creationflags=FLAGS) as proc:
        try:
            for c, mask in zip(p['captions'],masks):
                ys,xs = np.where(mask>225)
                require(len(xs)>10 and xs.min()>0 and xs.max()<w-1 and ys.min()>0 and ys.max()<area-1,
                        f"字幕不可见或发生裁切 {c['text']}")
                require(not np.any(alpha[ys,xs]>30), f"角标遮挡字幕 {c['text']}")
                require(np.ptp(ys) < style['font_size']*6*style['scale_percent']/100*1.4, '字幕疑似换行')
                worst=0.
                for frame in range(c['start_frame'],c['end_frame']):
                    buf = proc.stdout.read(w*area)
                    require(len(buf) == w*area, f'无法解码第 {frame} 帧')
                    gray = np.frombuffer(buf,np.uint8).reshape(area,w)[ys,xs]
                    diff = abs(float(gray.mean())-target)
                    require(diff<42, f"第 {frame} 帧字幕核验失败 {c['text']} 亮度差 {diff:.2f}")
                    worst = max(worst,diff)
                reports.append({'text':c['text'],'start_frame':c['start_frame'],'end_frame':c['end_frame'],
                                'width':int(np.ptp(xs))+1,'height':int(np.ptp(ys))+1,'max_luma_error':round(worst,2)})
            require(not proc.stdout.read(1), '多出视频帧')
            if proc.wait():
                err.seek(0)
                raise ValueError(err.read().decode('utf8','replace')[-800:])
        finally:
            if proc.poll() is None:
                proc.kill()
    return reports


def check_overlay(movie, p, overlay):
    mark = np.asarray(overlay)
    ys,xs = np.where(mark[:,:,3]>math.floor(.5*mark[:,:,3].max()))
    pixels = mark[ys,xs].astype(np.float32)
    alpha = pixels[:,3:4]/255
    low = pixels[:,:3]*alpha
    high = low + 255*(1-alpha)
    n = p['frames']
    for frame in (0,n//2,n-1):
        data = run(FF+['-threads','2','-ss',f"{frame/p['fps']:.9f}",'-i',movie,'-frames:v','1',
                        '-pix_fmt','rgb24','-f','rawvideo','-'])[0]
        pic = np.frombuffer(data,np.uint8).reshape(p['height'],p['width'],3)[ys,xs]
        require(float(np.median(np.maximum(low-pic,pic-high)))<36, f'第 {frame} 帧角标核验异常')


def verify(movie, master, p, cfg, wd, overlay, y):
    n,fps = p['frames'],p['fps']
    v,a = streams(movie)
    require((v['width'],v['height'],int(v['nb_frames'])) == (p['width'],p['height'],n)
            and v['codec_name']=='h264' and Fraction(v['avg_frame_rate'])==fps
            and v['start_pts']==a['start_pts']==0 and a['codec_name']=='aac'
            and int(v['duration_ts'])*Fraction(v['time_base'])==Fraction(n,fps),'成片音画规格不符')
    require(not any(s.get('rotation',0) for s in v.get('side_data_list',[])), '输出残留旋转标记')
    samples = n*48000//fps
    check_audio(a,samples)
    ink = check_ink(wd,p,cfg,movie,overlay,y)
    check_overlay(movie,p,overlay)
    def decode(path):
        b=run(FF+['-i',path,'-map','0:a:0','-f','f32le','-'])[0]
        return np.frombuffer(b,dtype='<f4').reshape(-1,2)
    ref, got = decode(master),decode(movie)
    require(len(ref)==samples and samples<=len(got)<samples+1024,'音频采样长度不符')
    corr=[float(np.corrcoef(ref[:,i],got[:samples,i])[0,1]) for i in (0,1)]
    require(all(r>.96 for r in corr),'母带与导出音频差异异常')
    _,log = run(['ffmpeg','-nostdin','-hide_banner','-nostats','-xerror','-i',movie,'-map','0:a:0',
                 '-af',f'atrim=end_sample={samples},loudnorm=I=-16:TP=-1:LRA=11:print_format=json','-f','null','-'])
    stats = json.loads(re.findall(r'\{[^{}]*"input_i"[^{}]*\}',log)[-1])
    lufs,peak,lra = (float(stats[k]) for k in ('input_i','input_tp','input_lra'))
    require(all(map(math.isfinite,(lufs,peak,lra))),'响度无效')
    return dict(frames=n,seconds=n/fps,width=p['width'],height=p['height'],fps=fps,shots=len(p['shots']),
                captions=len(ink),caption_checks=ink,ink_frames=n,channels=2,sample_rate=48000,samples=samples,
                lufs=lufs,true_peak=peak,lra=lra,audio_correlation=corr,sha256=digest(movie),bytes=movie.stat().st_size)


def publish(temp, target):
    # Windows rename rejects existing files. Link has the same no-clobber guarantee on POSIX.
    if os.name=='nt':
        temp.rename(target)
    else:
        os.link(temp,target)
        temp.unlink()


def render(job, item, cfg, cpu):
    uid,title = item['id'],item['title']
    require(re.fullmatch(r'[a-zA-Z0-9_-]+',uid), '编号只允许字母数字下划线和连字符')
    require(title and not re.search(r'[\\/:*?"<>|\x00-\x1f]',title) and not title.endswith((' ','.')),
            f'标题不能作为文件名 {title!r}')
    plan = job/'plans_final'/f'{uid}.json'
    master = job/'master'/f'{uid}.wav'
    qc, dest = job/'qc', job/'exports'
    result = qc/f'{uid}.json'
    pending = qc/f'.{uid}.pending.json'
    final = dest/f'{uid}_{title}.mp4'
    font = (job/cfg['subtitle_jianying_ui']['font_path']).resolve(strict=True)
    mark = (job/cfg['watermark']['path']).resolve(strict=True)
    p = read(plan)
    sources, rotations = preflight(job,item,cfg,p,master)
    watch = [plan,master,font,mark,job/'settings.json',job/'job.json',*map(Path,sources)]
    before = [signature(f) for f in watch]
    keyinfo = dict(sources=sources,plan=digest(plan),master=digest(master),font=digest(font),
                   mark=digest(mark),settings=cfg,item=item)
    require(keyinfo['mark']==cfg['watermark']['sha256'].lower(), '角标 SHA-256 与设置不符')
    key = hashlib.sha256(json.dumps(keyinfo,sort_keys=True).encode()).hexdigest()
    if final.exists():
        ticket = result if result.exists() else pending
        require(ticket.exists(), f'成片已存在且缺少核验记录，保留原文件 {final}')
        cached = read(ticket)
        require(cached['key']==key and cached['sha256']==digest(final),f'成片或输入已变化，不能覆盖 {final}')
        if ticket==pending:
            publish(pending,result)
        print(f'{uid} 已核验，跳过',flush=True)
        return cached
    if result.exists():
        require(read(result)['key']==key, f'该编号有另一版校验记录 {result}')
    with tempfile.TemporaryDirectory(dir=qc,prefix=f'.render-{uid}-') as tmp:
        wd=Path(tmp)
        overlay,y=write_assets(wd,p,cfg,font,mark)
        movie=wd/'render.mp4'
        try:
            encode(p,master,wd,movie,rotations,cpu)
        except RuntimeError as exc:
            if cpu:
                raise
            print(f'{uid} 正在改用 CPU 编码 {str(exc)[-250:]}',flush=True)
            cpu=True
            encode(p,master,wd,movie,rotations,True)
        info=verify(movie,master,p,cfg,wd,overlay,y)
        require(before==[signature(f) for f in watch],f'渲染期间输入有变化，已停止发布 {uid}')
        info.update(id=uid,title=title,file=final.name,path=str(final),key=key,master_sha256=keyinfo['master'],
                    encoder='libx264' if cpu else 'h264_nvenc',watermark_sha256=keyinfo['mark'])
        record=wd/'receipt.json'
        record.write_text(json.dumps(info,indent=2,ensure_ascii=False,allow_nan=False),'utf8')
        record.replace(pending)
        publish(movie,final)
        pending.replace(result)
        print(f"{uid} 已完成 {info['seconds']:.2f} 秒 {info['lufs']:.2f} LUFS {info['true_peak']:.2f} dBTP",flush=True)
        return info


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('job',type=Path)
    parser.add_argument('--only',nargs='+',help='仅导出这些编号')
    parser.add_argument('--workers',type=int,default=2)
    parser.add_argument('--cpu',action='store_true')
    args=parser.parse_args()
    job=args.job.resolve(strict=True)
    items=read(job/'job.json')['items']
    cfg=read(job/'settings.json')
    require(shutil.which('ffmpeg') and shutil.which('ffprobe'), '需在 PATH 中提供 ffmpeg 和 ffprobe')
    require(items and len({x['id'].casefold() for x in items})==len(items), '编号为空或重复')
    if args.only:
        items=[x for x in items if x['id'] in args.only]
        require(len(items)==len(set(args.only)),'指定编号不存在')
    for name in ('qc','exports'):
        d=job/name
        d.mkdir(exist_ok=True)
        require(d.resolve()==d,'输出位置不能是外部链接')
    cpu=args.cpu or 'h264_nvenc' not in run(FF+['-encoders'])[0].decode('utf8','replace')
    failures=[]
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        tasks={pool.submit(render,job,item,cfg,cpu):item['id'] for item in items}
        for task in as_completed(tasks):
            try:
                task.result()
            except Exception as exc:
                failures.append(f'{tasks[task]} {exc}')
                print(failures[-1],file=sys.stderr,flush=True)
    if failures:
        raise SystemExit(f'{len(failures)} 条未发布，已保留此前通过校验的成片。')


if __name__=='__main__':
    main()
