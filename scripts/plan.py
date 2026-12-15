"""根据实际口播的词时间戳切分字幕和画面。"""
from common import *
from voice import words, norm, text
from difflib import SequenceMatcher
from bisect import bisect_left
from functools import lru_cache
import subprocess as sp, math, io
from single_line import normalize_plan, validate_plan, to_srt

def span(a,b):
    return dict(start_frame=a,end_frame=b,start=a/FPS,duration=(b-a)/FPS)

def spoken_digits(match):
    raw=match.group()
    if len(raw)>4 or raw.startswith('0'): return raw
    buf=''
    for idx,c in enumerate(raw):
        place=len(raw)-idx-1
        if c=='0':
            if int(raw[idx:]) and not buf.endswith('零'):buf+='零'
        else:
            if not (place==1 and c=='1' and not buf):buf+='零一二三四五六七八九'[int(c)]
            buf+=['','十','百','千'][place]
    return buf

def align(d,j,r):
    import soundfile as sf
    uid=r['id']
    ref=r if r.get('voice') and r.get('asr') else load(d/'voice'/f'{uid}.json')
    wav=path(d,ref['voice'])
    info=sf.info(wav)
    require(info.samplerate==RATE and info.frames%1600==0 and info.format=='WAV','请先用 voice 准备 48 kHz 且整帧的 WAV')
    n=info.frames//1600
    require(750<=n<=1200,f'{uid} 为 {n/30:.2f} 秒，超出 25–40 秒，请先核对停顿或修订文案后重录')
    asr=load(path(d,ref['asr']))
    if isinstance(asr,dict):
        if 'sha256' in asr: require(asr['sha256']==sha(wav),f'{uid} 词时间戳对应不同音频')
        require(abs(asr.get('duration',n/30)-n/30)<.07,'词时间戳总时长不同')
    ws=words(asr)
    require(ws,f'{uid} 需最终音频的词级时间戳')
    lines=phrases(r,j)
    expected=''.join(norm(t) for _,t in lines)
    actual=[]
    times=[]
    last=-1
    for w in ws:
        x,y=float(w['start']),float(w['end'])
        require(0<=x<=y<=n/30+.10 and last<=x,f'{uid} 词级时间戳有误 {w}')
        last=x
        s=norm(text(w))
        # 识别常把五十三写成 53。只调整识别副本，不改原文、数量或时间。
        variant=re.sub(r'[0-9]+',spoken_digits,s)
        if variant in expected and s not in expected:s=variant
        for k,c in enumerate(s):
            actual.append(c)
            times.append((x+(y-x)*k/len(s))*30)
    require(len(times)>0 and times[0]<=12 and float(ws[-1]['end'])*FPS>=n-15, f'{uid} 首尾未对齐，请核对原音及 ASR')
    got=''.join(actual)
    match=SequenceMatcher(None,expected,got,autojunk=False)
    require(match.ratio()>=.83,f'{uid} 录音与口播相似度仅 {match.ratio():.1%}，禁止按字数均分')
    anchors={a+k:times[b+k] for a,b,m in match.get_matching_blocks() for k in range(m)}
    anchors[0]=0
    anchors[len(expected)]=n
    keys=sorted(anchors)
    def frame(i):
        if i in anchors:return round(anchors[i])
        k=bisect_left(keys,i)
        lo,hi=keys[k-1:k+1]
        return round(anchors[lo]+(anchors[hi]-anchors[lo])*(i-lo)/(hi-lo))
    start=0
    caps=[]
    warnings=[]
    for block,line in lines:
        stop=start+len(line)
        a,b=frame(start),frame(stop)
        coverage=sum(k in anchors for k in range(start,stop))/len(line)
        require(b>a and coverage>=.25,f'{uid} 缺少可靠的时间锚点 {line}，请复核')
        if b-a<12 or coverage<.67: warnings.append(line)
        caps.append(dict(text=line,block=block,**span(a,b)))
        start=stop
    diffs=[[expected[i:k],got[m:l]] for op,i,k,m,l in match.get_opcodes() if op!='equal']
    if clean_text(j.get('cta',CTA))==clean_text(CTA):
        require(got.endswith(norm(CTA)) or r.get('verified_cta')==sha(wav),f'{uid} 识别的结尾为 {got[-12:]}，请先核听')
    require(''.join(c['text'] for c in caps)==''.join(clean_text(t) for t in r['blocks']),'原稿与字幕不一致')
    sections=[]
    for bi,key in enumerate(['intro','features','activity','cta'],1):
        rows=[c for c in caps if c['block']==bi]
        sections.append(dict(key=key,block=bi,**span(rows[0]['start_frame'],rows[-1]['end_frame'])))
    base=dict(id=uid,title=r['title'],name=uid+'_'+r['title'],width=1080,height=1920,fps=FPS,frames=n,duration=n/FPS,
        voice_name=j.get('voice_name','真人播客女'),audio_path=str(wav),script_blocks=r['blocks'],sections=sections,captions=caps,shots=[])
    save(d/'alignment'/(uid+'.json'),dict(audio_sha256=sha(wav),similarity=match.ratio(),differences=diffs,review=warnings))
    return base,asr

@lru_cache(maxsize=4096)
def probe(p):
    require(p.is_file(),f'素材不存在 {p}')
    v=json.loads(sp.check_output(['ffprobe','-v','error','-select_streams','v:0','-show_entries',
      'stream=width,height,duration:stream_side_data=rotation:format=duration','-of','json',str(p)]))
    stream=v['streams'][0]
    w,h=int(stream['width']),int(stream['height'])
    rot=next((int(q['rotation']) for q in stream.get('side_data_list',[]) if 'rotation' in q),0)
    if rot%180:w,h=h,w
    return dict(display_width=w,display_height=h,rotation=rot,length=float(stream.get('duration') or v['format']['duration']))

def scan(d,j,thumb):
    from PIL import Image, ImageDraw
    import concurrent.futures as cf
    files=set()
    for source in j['sources']:
        src=path(d,source)
        require(src.exists(),f'找不到素材目录 {src}')
        for f in ([src] if src.is_file() else src.rglob('*')):
            if f.suffix.lower() in ('.mp4','.mov','.mkv','.m4v','.avi','.mts','.webm') and f.is_file() and d not in f.parents:
                files.add(f)
    require(files,'目录里未找到素材，素材请放在批次输出目录之外')
    def one(f):
        try:return dict(path=str(f),**probe(f))
        except Exception as ex:return dict(path=str(f),error=str(ex))
    with cf.ThreadPoolExecutor(4) as pool:
        index={f'V{i:04d}':r for i,r in enumerate(pool.map(one,sorted(files)),1)}
    save(d/'inventory.json',index,locked=True)
    print('登记',len(index),'段，异常',sum('error' in r for r in index.values()))
    if not thumb:return
    folder=d/'contact'
    folder.mkdir(exist_ok=True)
    def grid(item):
        key,v=item
        out=Image.new('RGB',(306,207),'#191919')
        ImageDraw.Draw(out).text((4,184),f"{key}   {v.get('length',0):.1f}s",fill='white')
        if 'error' not in v:
            for b,frac in enumerate((.18,.50,.82)):
                t=v['length']*frac
                png=sp.check_output(['ffmpeg','-v','error','-nostdin','-ss',str(t),'-threads','2','-i',v['path'],'-frames:v','1',
                  '-vf','scale=100:178:force_original_aspect_ratio=decrease','-c:v','png','-threads','1','-f','image2pipe','-'])
                if png:out.paste(Image.open(io.BytesIO(png)),(102*b,0))
        return out
    pairs=list(index.items())
    with cf.ThreadPoolExecutor(3) as pool:
        for k in range(0,len(pairs),12):
            file=folder/f'{1+k//12:03d}.jpg'
            if file.is_file():continue
            sheet=Image.new('RGB',(924,836),'#222222')
            for i,tile in enumerate(pool.map(grid,pairs[k:k+12])):sheet.paste(tile,(308*(i%3),209*(i//3)))
            sheet.save(file,quality=91)

def vertical(d,p,geom):
    w,h=geom['display_width'],geom['display_height']
    if not geom['rotation'] and w*16==h*9:return p
    cache=d/'vertical'
    cache.mkdir(exist_ok=True)
    dest=cache/(digest([str(p),p.stat().st_mtime_ns,p.stat().st_size])+'.mp4')
    if not dest.exists():
        tmp=dest.with_suffix('.tmp.mp4')
        sp.run(['ffmpeg','-nostdin','-v','error','-y','-i',str(p),'-map','0:v:0','-an','-vf',
                'scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1',
                '-c:v','libx264','-preset','veryfast','-crf','16','-pix_fmt','yuv420p','-threads','4',str(tmp)],check=True)
        tmp.rename(dest)
        print('已生成竖屏副本，请检查居中裁切',p.name)
    return dest

def assemble(d,r,base):
    refs=r.get('shots')
    require(isinstance(refs,list) and refs,f"{r['id']} 请按字幕行选择实际镜头，填写 shots")
    index=load(d/'inventory.json') if (d/'inventory.json').exists() else {}
    def first(s):
        if 'line' in s:
            require(type(s['line']) is int and 1<=s['line']<=len(base['captions']),'line 从 1 开始')
            return base['captions'][s['line']-1]['start_frame']
        return s['frame']
    starts=[first(s) for s in refs]+[base['frames']]
    require(starts[0]==0,'首个镜头必须从第 1 行或第 0 帧开始')
    out=[]
    for s,a,b in zip(refs,starts,starts[1:]):
        require(type(a) is int and b>a,'镜头未按时间正序或越界')
        p=path(d,s['path'] if s.get('path') else index[s['source']]['path'])
        original=p
        p=vertical(d,p,probe(p))
        meta=probe(p)
        offset=float(s.get('in',0))
        duration=(b-a)/FPS
        take=float(s.get('source_duration',duration))
        require(0<=offset and take>0 and offset+take<=meta['length']+.001,f'{p.name} 从 {offset:.2f} 起不足 {take:.2f} 秒，请更换切点或补镜')
        out.append({'path':str(p),'in':offset,'source_duration':take,'duration_frames':b-a,'source_proof':str(original),
           'display_width':meta['display_width'],'display_height':meta['display_height'],'rotation':meta['rotation'],
           'native_sound':False,'visual_role':s.get('role',''),'source_note':s.get('note',''),**span(a,b)})
    base['shots']=out

def build_plans(d,j,only=None,captions_only=False):
    settings(j,d)
    for r in chosen(j,only):
        uid=r['id']
        base,asr=align(d,j,r)
        if not captions_only: assemble(d,r,base)
        plan=normalize_plan(base,asr=asr,terms=terms(j))
        checked=validate_plan(plan,source=base)
        listing='\n'.join(f"{i:02d}  {c['start_frame']:4d}  {c['start']:6.2f}s  {c['text']}" for i,c in enumerate(plan['captions'],1))
        save(d/'alignment'/(uid+'.txt'),listing)
        if not captions_only:
            save(d/'plans_source'/(uid+'.json'),base,locked=True)
            save(d/'plans_final'/(uid+'.json'),plan,locked=True)
            save(d/'srt'/(uid+'.srt'),to_srt(plan),locked=True,bom=True)
        print(uid,checked['segments'],'句',len(plan['shots']),'镜头',round(plan['duration'],2),'秒')
