"""批次约定、送审签名和可迁移的样式。"""
from pathlib import Path
import hashlib, json, os, re, tempfile, shutil, sys
from single_line import clean_text, split_text

S=Path(__file__).resolve().parent
ROOT=S.parent
FPS=30
RATE=48000
CTA='点下方链接，价格有惊喜。'

def require(ok, msg):
    if not ok: raise ValueError(msg)

def read(path):
    return Path(path).read_text('utf-8-sig')

def load(path):
    return json.loads(read(path))

def sha(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()

def digest(obj):
    return hashlib.sha256(json.dumps(obj,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def save(path,obj,*,locked=False,bom=False):
    p=Path(path)
    data=obj if isinstance(obj,str) else json.dumps(obj,indent=2,ensure_ascii=False,allow_nan=False)+'\n'
    data=data.encode('utf-8-sig' if bom else 'utf-8')
    if p.exists():
        if p.read_bytes()==data: return
        require(not locked,f'已有内容不同，保留原版，请另开新的批次目录 {p}')
    p.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(delete=False,dir=p.parent) as f:
        f.write(data)
    Path(f.name).replace(p)

def path(d,f):
    require(isinstance(f,(str,Path)) and str(f).strip(), '缺少文件路径')
    return (d/Path(os.path.expandvars(str(f))).expanduser()).resolve()

def valid_name(n):
    require(isinstance(n,str) and 0<len(n)<=85 and n.strip(' .')==n
            and not re.search(r'[<>:"/\\|?*\x00-\x1f]',n)
            and not re.fullmatch(r'(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?',n), f'不安全的文件名 {n!r}')
    return n

def ref_data(j):
    return dict(name=j['name'],product=j['product'],offer=j['offer'],facts=j.get('facts',[]),
        voice_name=j.get('voice_name','真人播客女'),cta=j.get('cta',CTA),terms=j.get('terms',[]),
        items=[{k:r[k] for k in ('id','title','blocks')} for r in j['items']])

def get_job(d, approved=False):
    j=load(d/'job.json')
    valid_name(j['name'])
    require(j.get('items') and isinstance(j['items'],list),'没有条目')
    ids=[r['id'] for r in j['items']]
    require(all(isinstance(i,str) and re.fullmatch(r'[0-9]{1,5}',i) for i in ids) and len(ids)==len(set(ids)),'id 应为不重复的数字字符串')
    for r in j['items']: valid_name(r['title'])
    if approved:
        check_copy(j)
        require((d/'approved.json').is_file() and load(d/'approved.json')==ref_data(j),'缺少本批确认记录或原稿已变动，请使用对应的已审版本')
    return j

def check_copy(j):
    require(all(isinstance(j.get(k),str) and j[k].strip() for k in ('product','offer')),'请注明本批产品与活动，未定则直写尚未确定')
    require(j.get('voice_name','真人播客女').strip(),'请设置配音音色')
    seen=set()
    for r in j['items']:
        b=r.get('blocks')
        require(isinstance(b,list) and len(b)==4 and all(isinstance(s,str) and clean_text(s) for s in b),r['id']+' 需要四段非空口播')
        require(clean_text(b[-1])==clean_text(j.get('cta',CTA)),r['id']+' 结尾与本批指定的引导语不同')
        require(clean_text(''.join(b)) not in seen,r['id']+' 文案与前面的一条完全重复')
        seen.add(clean_text(''.join(b)))
        for expr in j.get('offer_required',[]):
            require(clean_text(expr) in clean_text(b[2]),f"{r['id']} 活动缺少 {expr}")
        for expr in j.get('forbid',[]):
            require(clean_text(expr) not in clean_text(''.join(b)),f"{r['id']} 含本批禁用词 {expr}")

def terms(j):
    return [j['product'],'旗下','旗下的',*j.get('terms',[])]

def phrases(r,j):
    # 优先保留短句语义。细分较长句时由统一标准保护数量及产品词。
    out=[]
    for bi,t in enumerate(r['blocks'],1):
        if bi==4 and clean_text(t)==clean_text(CTA):
            chunks=['点下方链接','价格有惊喜']
        else:
            chunks=[s for s in re.split(r'(?<=[。！？；!?])|(?<=[，,])(?=[^\d])',t) if clean_text(s)]
        if clean_text(t)!=''.join(clean_text(s) for s in chunks): chunks=[t]
        for chunk in chunks:
            lines=split_text(chunk,terms=terms(j))
            for line in lines:
                if out and out[-1][0]==bi and (len(line)<3 or len(out[-1][1])<3) and len(out[-1][1])+len(line)<=11:
                    out[-1]=(bi,out[-1][1]+line)
                else: out.append((bi,line))
    return out

def settings(j,d,write=True):
    cfg=load(S/'settings.json')
    # 在原工作区保留公共标准，移走技能后使用同版快照。
    standard=Path.cwd()/'work'/'subtitle_standard'
    if (standard/'settings.json').is_file() and (standard/'single_line.py').is_file():
        base=load(standard/'settings.json')
        require(base['subtitle_policy']==cfg['subtitle_policy'] and sha(standard/'single_line.py')==sha(S/'single_line.py'),
                '工作区字幕标准有更新，请先同步并验证脚本和设置')
        cfg=base
    cfg['voice_name']=j.get('voice_name','真人播客女')
    style=cfg['subtitle_jianying_ui']
    lib=Path(os.environ.get('LOCALAPPDATA',Path.home()/'AppData/Local'))/'JianyingPro/User Data/Cache/effect'/style['font_resource_id']
    if j.get('font'): font=path(d,j['font'])
    elif style['font_path'] and Path(style['font_path']).is_file(): font=Path(style['font_path'])
    else: font=next(iter(sorted(lib.rglob('*.ttf'))),None)
    require(font and font.is_file(), '找不到字由简宋，请用剪映加载字体或在 job.json 的 font 指定本机字体文件')
    style['font_path']=str(font.resolve())
    wm=cfg['watermark']
    image=path(d,j['watermark']) if j.get('watermark') else ROOT/'assets/warning.png'
    require(image.is_file(),f'找不到角标 {image}')
    if not j.get('watermark'):
        require(sha(image)==wm['sha256'],'标准角标校验失败')
    from PIL import Image
    with Image.open(image) as im:
        require(im.format=='PNG' and 'A' in im.getbands() and im.getchannel('A').getextrema()[0]==0,'需要带透明区域的 PNG 角标')
        wm.update(path=str(image.resolve()),sha256=sha(image),original_size=list(im.size))
    if write: save(d/'settings.json',cfg,locked=True)
    return cfg

def chosen(j,only=None):
    rows=[r for r in j['items'] if not only or only==r['id']]
    require(rows,'未找到指定编号')
    return rows
