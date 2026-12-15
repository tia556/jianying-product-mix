"""本地送审和成片逐条审看，不请求网络。"""
from common import *
from html import escape
from urllib.parse import quote
from single_line import validate_plan, to_srt

CSS="""*{box-sizing:border-box}body{background:#151412;color:#f7f1e8;font:16px/1.65 'Microsoft YaHei',sans-serif;
margin:0;font-variant-numeric:tabular-nums}main{max-width:1020px;margin:auto;padding:28px}header,small{color:#e9c283}
h1{font:600 32px/1.3 SimSun,serif;margin:10px 0}h2{font-size:22px;margin:0 0 6px}article{border-top:1px solid #473c32;margin-top:25px;padding:22px 0}
b{font-weight:500;color:#e9c283;margin-right:15px}button,a{font:inherit;cursor:pointer;border-radius:6px;text-decoration:none;color:inherit}
button{background:#372f29;border:1px solid #645140;padding:5px 13px}button:hover,a:hover{background:#51372d}
a{display:grid;grid-template-columns:36px 1fr 88px;text-align:left;padding:11px}
[aria-current=true],#end{background:#ecd099;color:#261914}nav{display:flex;align-items:center;gap:9px;flex-wrap:wrap}
#list{margin-top:18px;overflow:auto;max-height:58vh}.player{display:grid;grid-template-columns:minmax(250px,42%) 1fr;gap:4vw}
video{max-height:90vh;width:100%;aspect-ratio:9/16;background:#000;border-radius:9px}
@media(max-width:760px){.player{display:block}main{padding:14px}video{max-height:48vh}#list{max-height:40vh}h1{font-size:24px}}"""
def html(j,body):
    return '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'+escape(j['name'])+'</title><style>'+CSS+'</style>'+body+'</html>'

def review(d,j):
    check_copy(j)
    sig=digest(ref_data(j))
    target=d/'reviews'/sig[:16]
    body='<main><header>口播审阅　/　'+str(len(j['items']))+' 条　/　'+sig[:16]+'</header><h1>'+escape(j['name'])+'</h1><p>本批活动　'+escape(j['offer'])+'</p>'
    texts=[]
    for r in j['items']:
        title=r['id']+'　'+r['title']
        preview=phrases(r,j)
        n=sum(len(x) for _,x in preview)
        body+=f'<article><h2>{escape(title)}</h2><small>{n} 字　·　预计 {len(preview)} 屏字幕　·　时长以实际配音为准</small>'
        for label,s in zip(['开头与产品','卖点','活动','引导'],r['blocks']):
            body+='<p><b>'+label+'</b>'+escape(s)+'</p>'
        body+='<details><summary>查看单行字幕</summary>'+'<br>'.join(escape(t) for _,t in preview)+'</details></article>'
        texts.append(title+'\n'+'\n'.join(r['blocks']))
    save(target/'copy.html',html(j,body+'</main>'))
    save(target/'copy.txt','\n\n'.join(texts),bom=True)
    save(target/'review.json',ref_data(j),locked=True)
    print(target/'copy.html')
    print('本批送审标识',sig[:16])

def approve(d,j,signature):
    check_copy(j)
    sig=digest(ref_data(j))[:16]
    require(signature==sig,'送审标识已变动，不能确认旧版文案')
    require(load(d/'reviews'/sig/'review.json')==ref_data(j),'文件与送审时不同')
    save(d/'approved.json',ref_data(j),locked=True)
    print('已记录本批确认稿',sig)

def check(d,j):
    videos=[]
    total=0
    for r in j['items']:
        uid=r['id']
        p=load(d/'plans_final'/f'{uid}.json')
        validate_plan(p,source=load(d/'plans_source'/f'{uid}.json'))
        require(read(d/'srt'/f'{uid}.srt')==to_srt(p),'SRT 与计划不符')
        t=load(d/'tracks'/f'{uid}.json')
        report=load(d/'qc'/f'{uid}.json')
        movie=Path(report['path'])
        require(p['frames']==report['frames']==t['frames']==report['ink_frames'] and
                p['id']==t['id']==report['id']==uid and p['script_blocks']==r['blocks'] and
                report['master_sha256']==sha(d/'master'/f'{uid}.wav') and
                report['watermark_sha256']==load(d/'settings.json')['watermark']['sha256']
                and movie.parent.resolve()==(d/'exports').resolve() and sha(movie)==report['sha256'],uid+' 的交付记录不匹配')
        total+=p['frames']
        videos.append(dict(id=uid,title=r['title'],url=quote('exports/'+movie.name,safe='/'),
            offer=p['sections'][2]['start'],end=p['sections'][3]['start'],seconds=p['duration'],
            song=(t.get('music') or {}).get('name','无配乐'),fx=len(t.get('effects',[])),lufs=report['lufs']))
    page="""<main class="player"><video id="v" controls playsinline preload="metadata"></video><section>
<header>竖屏成片　/　1080 × 1920　/　30 帧</header><h1 id="title"></h1><p id="spec"></p>
<nav><button id="full">从头播放</button><button id="offer">听活动段</button><button id="end">听结尾</button>
<label><input id="auto" type="checkbox"> 连播</label></nav><div id="list"></div></section></main>
<script>
const clips=DATA;
const el=id=>document.getElementById(id),v=el('v');
let pos=0,mode='full';
const links=clips.map((x,k)=>{
 let a=document.createElement('a');a.href=x.url;
 for(let s of [x.id,x.title,x.seconds.toFixed(2)+' 秒']){let q=document.createElement('span');q.textContent=s;a.append(q)}
 a.onclick=e=>{if(e.ctrlKey||e.shiftKey||e.metaKey)return;e.preventDefault();show(k,true)};
 el('list').append(a);return a
});
function show(i,play){
 pos=i;const c=clips[i];
 links.forEach((a,k)=>a.setAttribute('aria-current',k===i?'true':'false'));
 el('title').textContent=c.id+'　'+c.title;
 el('spec').textContent=c.song+'　·　'+c.fx+' 处音效　·　'+c.lufs+' LUFS';
 if(v.getAttribute('src')!==c.url)v.src=c.url;
 if(play){v.currentTime=mode==='full'?0:Math.max(0,c[mode]-1.5);links[i].scrollIntoView({block:'nearest'});v.play().catch(()=>{})}
}
for(let m of ['full','end','offer'])el(m).onclick=()=>{mode=m;show(pos,true)};
v.onended=()=>{if(el('auto').checked&&pos+1<clips.length)show(pos+1,true)};
show(0,false)
</script>""".replace('=DATA','= '+json.dumps(videos,ensure_ascii=False).replace('<','\\u003c'))
    save(d/'review.html',html(j,page))
    save(d/'delivery.json',dict(count=len(videos),frames=total,items=videos))
    print('已检查',len(videos),'条',total,'帧',d/'review.html')
