"""隔离的朗读工作稿、静音紧剪和原生读音的词级定位。"""
from common import *
import subprocess as sp, tempfile, uuid
from difflib import SequenceMatcher

def seed(d,j,location):
    from native_schema import document,track,subtitle,meta,mirrors
    cfg=settings(j,d)
    name=valid_name(j['name']+'_配音工作稿')
    if location:
        root=Path(location).resolve()
        require(root.is_dir(),f'请指定已有的本地剪映草稿目录 {root}')
    else:
        root=d/'seed'
        root.mkdir(exist_ok=True)
    target=root/name
    require(not target.exists(),f'配音工作稿已存在，保留原件 {target}')
    slot=58_000_000
    doc=document(name,len(j['items'])*slot-2_000_000)
    tr=track(doc,'text','配音稿')
    style=cfg['subtitle_jianying_ui']
    for n,r in enumerate(j['items']):
        subtitle(doc,tr,'\n'.join(r['blocks']),n*slot,slot-2_000_000,style,style['font_path'],narration=True)
    require(len(tr['segments'])==len(j['items']),'工作稿文本段数不一致')
    with tempfile.TemporaryDirectory(dir=root.parent if location else root) as tmp:
        stage=Path(tmp)/name
        stage.mkdir()
        mirrors(stage,doc)
        save(stage/'draft_meta_info.json',meta(target,doc['id'],doc['duration']))
        require(not target.exists(),'目标名称冲突')
        stage.rename(target)
    print('已建文本工作稿，待剪映朗读',target)

def cleanup(data):
    """按 5 毫秒短窗保留轻声，缩短超过 0.22 秒的停顿。"""
    import numpy as np
    require(len(data)>RATE and np.isfinite(data).all(),'音频过短或包含无效采样')
    size=RATE//200
    blocks=data[:len(data)//size*size].reshape(-1,size)
    peak=float(np.max(np.abs(data)))
    require(peak>.0001,'音频接近静音')
    active=np.flatnonzero(np.sqrt(np.mean(blocks.astype(float)**2,axis=1))>peak*.003)
    require(active.size>0,'未检测到有效声音')
    segments=[]
    left=max(0,(int(active[0])-5)*size)
    for k in np.flatnonzero(np.diff(active)>44):
        right=(int(active[k])+12)*size
        segments.append([left,right])
        left=(int(active[k+1])-9)*size
    segments.append([left,min(len(data),(int(active[-1])+9)*size)])
    result=[]
    for a,b in segments:
        chunk=data[a:b].copy()
        m=min(144,len(chunk)//4)
        if m:
            chunk[:m]*=np.linspace(0,1,m)
            chunk[-m:]*=np.linspace(1,0,m)
        result.append(chunk)
    data=np.concatenate(result)
    return np.pad(data,(0,(-len(data))%(RATE//FPS)))

def model_runner(model,device,prompt):
    import numpy as np
    if model.is_file() and model.suffix=='.pt':
        import whisper
        instance=whisper.load_model(str(model),device=device)
        def run(samples):
            from scipy.signal import resample_poly
            out=instance.transcribe(resample_poly(samples,1,3).astype('float32'),language='zh',word_timestamps=True,
                condition_on_previous_text=False,initial_prompt=prompt,fp16=device=='cuda',verbose=None)
            return [dict(word=w['word'],start=float(w['start']),end=float(w['end'])) for s in out['segments'] for w in s['words']]
    else:
        require((model/'model.bin').is_file() and (model/'tokenizer.json').is_file(),'请指定本地 faster-whisper 模型目录或 OpenAI Whisper 的 .pt 文件')
        from faster_whisper import WhisperModel
        instance=WhisperModel(str(model),device=device,compute_type='int8' if device=='cpu' else 'float16',local_files_only=True)
        def run(samples):
            from scipy.signal import resample_poly
            segs,_=instance.transcribe(resample_poly(samples,1,3).astype('float32'),language='zh',word_timestamps=True,
                condition_on_previous_text=False,initial_prompt=prompt,beam_size=5,vad_filter=False)
            return [dict(word=w.word,start=w.start,end=w.end) for s in segs for w in s.words]
    return run

def words(obj):
    return obj if isinstance(obj,list) else obj.get('words') or [w for s in obj.get('segments',[]) for w in s.get('words',[])]

def text(w):
    return w.get('word',w.get('text',''))

def norm(t):
    trans=str.maketrans('買賣漲貴禮兩價點鏈接驚雙裝醬請餘贈門會顧廠實貴裡間廣過說樣線費難離頭產這們貪糧麥與','买卖涨贵礼两价点链接惊双装酱请余赠门会顾厂实贵里间广过说样线费难离头产这们贪粮麦与')
    return clean_text(t).translate(trans).lower()

def prepare(d,j,source,model,device,only):
    import soundfile as sf, numpy as np
    from scipy.optimize import linear_sum_assignment
    items=chosen(j,only)
    if source:
        require(not only,'自动匹配需要按整批录音进行')
        paths=sorted(p.resolve() for p in Path(source).glob('*') if p.suffix.lower() in ('.wav','.mp3','.aac','.m4a','.flac'))
    else:
        paths=[path(d,r['recording']) for r in items]
    require(len(paths)==len(items),f'朗读原音共 {len(paths)} 个，需要 {len(items)} 个。可用 recording 明确指定逐条录音')
    runner=None
    cache=d/'cache'/'voice'
    cache.mkdir(exist_ok=True,parents=True)
    prompt='，'.join(terms(j))[:140]
    records=[]
    for i,p in enumerate(paths,1):
        require(p.is_file(),f'录音不存在 {p}')
        key=digest([sha(p),str(model),prompt,1])
        wav=cache/(key+'.wav')
        asr=cache/(key+'.json')
        if not asr.exists() or not wav.exists():
            if runner is None: runner=model_runner(model,device,prompt)
            audio=sp.check_output(['ffmpeg','-nostdin','-v','error','-i',str(p),'-map','0:a:0','-ar','48000','-ac','1','-f','f32le','-'])
            final=cleanup(np.frombuffer(audio,dtype='<f4'))
            sf.write(wav,final,RATE,subtype='PCM_16')
            ws=runner(sf.read(wav,dtype='float32')[0])
            require(ws and all(w['word'] is not None for w in ws),f'没有词时间戳 {p}')
            save(asr,dict(words=ws,duration=len(final)/RATE,sha256=sha(wav)))
        require(sha(wav)==load(asr)['sha256'],'录音缓存与识别结果不同')
        body=norm(''.join(text(w) for w in words(load(asr))))
        records.append((wav,asr,body))
        print(i,len(paths),body[:26],flush=True)
    def score(r,q):
        a=norm(''.join(r['blocks']))
        b=q[2]
        sim=lambda x,y:SequenceMatcher(None,x,y,autojunk=False).ratio()
        return .73*sim(a,b)+.27*sim(a[:22],b[:22])
    scores=np.array([[score(r,q) for q in records] for r in items])
    pairs=list(zip(*linear_sum_assignment(-scores))) if source else [(i,i) for i in range(len(items))]
    result={}
    for i,k in pairs:
        uid=items[i]['id']
        if source and len(items)>1:
            require(scores[i,k]-max(np.delete(scores[i],k))>.02,f'{uid} 有多个接近的录音，请核对后用 recording 指定')
        require(scores[i,k]>=.73,f'{uid} 识别与口播差异较大，请核听或换用较大的本地模型')
        wav,asr,_=records[k]
        result[uid]=dict(recording=str(paths[k]),voice=str(wav),asr=str(asr),score=float(scores[i,k]))
    for uid,binding in result.items():save(d/'voice'/f'{uid}.json',binding,locked=True)
    print('已核对录音',len(result),'条，请抽听接点和活动数量')
