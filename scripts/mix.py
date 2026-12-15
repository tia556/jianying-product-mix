"""本地商品混剪。所有生成内容写入 JOB，只有明确给出 --install-root 时才增加剪映草稿。"""
import sys
sys.dont_write_bytecode=True
import argparse, subprocess as sp, importlib.util as util
from common import *
import review, plan, voice

def doctor(d):
    print(sys.executable,sys.version.split()[0])
    missing=[]
    for key in ['ffmpeg','ffprobe']:
        found=shutil.which(key)
        print(key,found or '未发现')
        if not found:missing.append(key)
    for key in ['numpy','scipy','PIL','soundfile','pyloudnorm','faster_whisper','whisper']:
        ok=util.find_spec(key) is not None
        print(key, '可用' if ok else '未安装')
        if not ok and key not in ('faster_whisper','whisper'):missing.append(key)
    if shutil.which('ffmpeg'):
        filters=sp.check_output(['ffmpeg','-hide_banner','-filters'],stderr=sp.STDOUT)
        for token in [b' ass ',b' loudnorm ',b' scale ']:
            if token not in filters:missing.append(token.decode())
    require(sys.version_info>=(3,11) and not missing, '需要 Python 3.11+ 及 '+str(missing))
    j=get_job(d) if d and (d/'job.json').exists() else {}
    cfg=settings(j,d or Path.cwd(),False)
    print('字体',cfg['subtitle_jianying_ui']['font_path'])
    print('角标',cfg['watermark']['path'])
    print('本机运行依赖检查通过，语音识别模型和剪映界面另行验证')

def run(file,d,*args):
    proc=sp.run([sys.executable,'-B','-X','utf8',str(S/file),str(d),*map(str,args)])
    if proc.returncode: raise SystemExit(proc.returncode)

def ensure_audio(d,j,only):
    for r in chosen(j,only):
        uid=r['id']
        track=d/'tracks'/f'{uid}.json'
        master=d/'master'/f'{uid}.wav'
        info=d/'mix_receipts'/f'{uid}.json'
        vf=d/'plans_final'/f'{uid}.json'
        source=load(vf)
        require(r['blocks']==source['script_blocks'] and sha(source['audio_path'])==load(d/'alignment'/f'{uid}.json')['audio_sha256'],'录音或文案发生变化')
        audio_inputs=[r.get('music'),*r.get('effects',[])]
        sig=digest([sha(vf),sha(source['audio_path']),audio_inputs,
                    [sha(path(d,inp['path'])) for inp in audio_inputs if inp and inp.get('path')]])
        if info.is_file():
            rec=load(info)
            require(rec['input']==sig,f'{uid} 的音乐或音效已改变，请新开版本保留原混音')
            if all(Path(f).is_file() and sha(f)==h for f,h in rec['outputs'].items()):
                print(uid,'混音已核验')
                continue
            raise ValueError(f'{uid} 混音文件发生变化，请保留后另开版本')
        require(not master.exists() and not track.exists(),f'{uid} 已有其他混音，另开版本以保留原文件')
        from audio import mix as mix_audio
        mix_audio(d,r)
        t=load(track)
        files=[master,track]+[Path(x['path']) for x in [t['voice'],t.get('music'),*t['effects']] if x]
        save(info,dict(input=sig,outputs={str(f):sha(f) for f in files}),locked=True)

def status(folder):
    """只读剪映的本机目录索引，不动索引和已存在的项目。"""
    import time
    idx=Path(os.environ.get('LOCALAPPDATA',Path.home()/'AppData/Local'))/'JianyingPro/User Data/Projects/com.lveditor.draft/root_meta_info.json'
    require((folder/'draft_meta_info.json').is_file(),'请指定剪映中的工程文件夹，例如 草稿根目录/工程名')
    for n in range(4):
        try:
            rows=load(idx)['all_draft_store']
        except (OSError,ValueError,KeyError):
            rows=[]
        hits=[e for e in rows if Path(e.get('draft_fold_path') or '.').resolve()==folder]
        if hits:break
        if n<3:time.sleep(1)
    require(len(hits)==1,'首页登记尚未确认，请等待原生扫描后重查，不要重复安装或改写索引')
    e=hits[0]
    require(e.get('draft_name') and not e.get('draft_is_invisible') and not e.get('tm_draft_removed')
        and Path(e['draft_json_file']).resolve()==folder/'draft_content.json' and (folder/'draft_content.json').is_file()
        and Path(e['draft_root_path']).resolve()==folder.parent,'首页登记信息与草稿不符')
    print('剪映首页已登记',folder,'。显示名为',e['draft_name'],'。本次只读核对，未通过界面打开。')

def main():
    a=argparse.ArgumentParser(description=__doc__)
    sub=a.add_subparsers(dest='cmd',required=True)
    for command in ['doctor','new','review','approve','scan','seed','voice','captions','plan','build','draft','check','status']:
        z=sub.add_parser(command)
        if command=='doctor':z.add_argument('job',type=Path,nargs='?')
        else:z.add_argument('job',type=Path)
        if command=='new':
            z.add_argument('--name',required=True)
            z.add_argument('--product',required=True)
            z.add_argument('--offer',required=True)
            z.add_argument('--count',type=int,required=True)
            z.add_argument('--source',action='append',default=[])
            z.add_argument('--cta',default=CTA)
        if command=='scan':z.add_argument('--thumbs',action='store_true')
        if command=='approve':z.add_argument('--digest',required=True)
        if command in ('voice','captions','plan','build'):z.add_argument('--only')
        if command in ('seed','draft'):z.add_argument('--install-root',type=Path)
        if command=='voice':
            z.add_argument('--source',type=Path)
            z.add_argument('--model',type=Path,required=True)
            z.add_argument('--device',choices=['cpu','cuda'],default='cpu')
        if command=='build':
            z.add_argument('--cpu',action='store_true')
            z.add_argument('--workers',type=int,default=2)
    args=a.parse_args()
    cmd=args.cmd
    d=args.job.resolve() if args.job else None
    if cmd=='doctor':
        doctor(d)
        return
    if cmd=='status':
        status(d)
        return
    if cmd=='new':
        require(1<=args.count<=999,'请指定条数')
        require(not d.exists() or (d.is_dir() and not any(d.iterdir())),'需要新的批次目录')
        j=dict(name=valid_name(args.name),product=args.product,offer=args.offer,facts=[],terms=[],offer_required=[],forbid=[],
               cta=args.cta,voice_name='真人播客女',sources=[str(Path(f).resolve()) for f in args.source],
               items=[dict(id=f'{i:02d}',title=f'第{i:02d}条',blocks=['','','',args.cta],shots=[],music=None,effects=[]) for i in range(1,args.count+1)])
        save(d/'job.json',j,locked=True)
        print(d/'job.json')
        return
    j=get_job(d,approved=cmd not in ('scan','review','approve'))
    if cmd=='scan': plan.scan(d,j,args.thumbs)
    elif cmd=='review': review.review(d,j)
    elif cmd=='approve': review.approve(d,j,args.digest)
    elif cmd=='seed': voice.seed(d,j,args.install_root)
    elif cmd=='voice': voice.prepare(d,j,args.source,args.model.resolve(),args.device,args.only)
    elif cmd in ('captions','plan'):plan.build_plans(d,j,args.only,cmd=='captions')
    elif cmd=='check': review.check(d,j)
    elif cmd in ('build','draft'):
        only=getattr(args,'only',None)
        plan.build_plans(d,j,only)
        ensure_audio(d,j,only)
        require(j==get_job(d,True),'运行时批次设置被修改，请重新核对')
        if cmd=='draft':
            run('native.py',d,*(['--install-root',args.install_root] if args.install_root else []))
        else:
            run('render.py',d,'--workers',max(1,min(4,args.workers)),*(['--only',only] if only else []),*(['--cpu'] if args.cpu else []))
            if not only or all((d/'qc'/(r['id']+'.json')).is_file() for r in j['items']):review.check(d,j)
if __name__=='__main__':
    try:main()
    except (ValueError,KeyError,FileNotFoundError,FileExistsError,RuntimeError) as ex:
        raise SystemExit(f'已停止，{ex}')
