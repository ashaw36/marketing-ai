"""Author-private, time-limited scene cache and offline remix renderer."""
from pathlib import Path
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time

from PIL import Image, ImageOps

import media_engine as engine
import store

WIDTH, HEIGHT, FPS = engine.WIDTH, engine.HEIGHT, engine.FPS
TTL=24*3600
CAP_BYTES=800*1024**2
MAX_ENTRY=100*1024**2
MAX_TOTAL=320*1024**2
TRANSITIONS={'cut','fade','flash'}
SUBTITLES={'box','outline','accent','none'}


def cache_dir(uid):
    return store.ROOT/'remix-cache'/str(int(uid))


def _purge(uid):
    folder=cache_dir(uid)
    try:
        if not folder.exists():return
        if folder.is_symlink():folder.unlink();return
        candidates=[]
        now=time.time()
        for p in folder.iterdir():
            if p.is_symlink():
                p.unlink(missing_ok=True)
            elif not p.is_file():
                shutil.rmtree(p)
            elif p.suffix=='.mp4':
                stat=p.stat()
                if now-stat.st_mtime>TTL:p.unlink(missing_ok=True)
                else:candidates.append((stat.st_mtime,stat.st_size,p))
        kept=0
        for stamp,size,p in sorted(candidates,reverse=True):
            if size>MAX_ENTRY or kept+size>CAP_BYTES:p.unlink(missing_ok=True)
            else:kept+=size
    except OSError:
        pass


def invalidate(uid):
    folder=cache_dir(uid)
    if folder.is_symlink():
        folder.unlink(missing_ok=True)
    elif folder.is_dir():
        shutil.rmtree(folder)


def _hash(path):
    state=hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda:f.read(1024**2),b''):state.update(block)
    return state.hexdigest()


def _asset_path(paths, asset):
    """Resolve ids from project jobs and API test fixtures consistently."""
    path = paths.get(str(asset))
    if path is None:
        path = paths.get(asset)
    if path is None:
        raise ValueError('混剪引用的素材路径不可用，请刷新方案后重试')
    return Path(path)


def _ffmpeg(args,dest,message,timeout=300):
    dest=Path(dest)
    proc=subprocess.run([engine._ffmpeg(),'-hide_banner','-nostdin','-loglevel','error','-xerror',
        '-threads','2','-filter_complex_threads','2','-protocol_whitelist','file,pipe',
        *map(str,args),'-movflags','+faststart',str(dest)],stdin=subprocess.DEVNULL,
        capture_output=True,timeout=timeout,creationflags=engine._NO_WINDOW)
    if proc.returncode or not dest.is_file() or not dest.stat().st_size:
        dest.unlink(missing_ok=True)
        raise ValueError(message)
    if dest.stat().st_size>MAX_ENTRY:
        dest.unlink(missing_ok=True)
        raise ValueError('分镜临时片段超过 100 MB，请压缩原素材或缩短镜头')


def _logo(path,folder):
    try:
        with Image.open(path) as img:
            if img.width*img.height>16_000_000:raise ValueError()
            layer=ImageOps.contain(ImageOps.exif_transpose(img).convert('RGBA'),(128,128))
    except (OSError,ValueError,Image.DecompressionBombError):
        raise ValueError('Logo 图片无法读取') from None
    canvas=Image.new('RGBA',(WIDTH,HEIGHT),(0,0,0,0))
    canvas.alpha_composite(layer,(WIDTH-layer.width-36,36))
    destination=Path(folder)/'brand.png'
    canvas.save(destination,optimize=True)
    return destination


def _clip(source,out,logo,scene,title,style,subtitle,face):
    engine.render_video([str(source)],str(out),title,scene.get('caption',''),None,None,
        scene['seconds'],style,scenes=[dict(asset=scene['asset'],offset=scene.get('offset',0),
        seconds=scene['seconds'],caption=scene.get('caption',''))],face=face,subtitle=subtitle)
    if not logo:return
    with tempfile.TemporaryDirectory(prefix='logo-clip-',dir=Path(out).parent) as tmp:
        layer=_logo(logo,tmp)
        branded=Path(tmp)/'brand.mp4'
        _ffmpeg(['-i',str(out),'-i',str(layer),'-filter_complex',
            '[0:v]setpts=PTS-STARTPTS[b];[1:v]format=rgba[l];[b][l]overlay=0:0:format=auto,format=yuv420p[v]',
            '-map','[v]','-map_metadata','-1','-an','-c:v','libx264','-threads','2','-preset','veryfast',
            '-crf','19','-r',str(FPS),'-t',str(scene['seconds'])],branded,'Logo 合成失败')
        os.replace(branded,out)


def _video_join(clips,durations,out,mode,total):
    if mode=='cut' or len(clips)==1:
        manifest=Path(out).parent/'concat.txt'
        manifest.write_text('ffconcat version 1.0\n'+''.join("file '"+Path(c).as_posix().replace("'","'\\''")+"'\n" for c in clips),encoding='utf-8')
        _ffmpeg(['-f','concat','-safe','0','-i',str(manifest),'-map','0:v:0','-an','-c:v','copy',
                 '-t',str(total),'-map_metadata','-1'],out,'分镜拼接失败',timeout=180)
        return
    inputs=[]
    graph=[]
    for i,path in enumerate(clips):
        inputs+=['-i',path]
        graph.append(f'[{i}:v:0]settb=AVTB,fps={FPS},scale={WIDTH}:{HEIGHT},setsar=1,format=yuv420p[v{i}]')
    current='v0'
    cursor=0.0
    duration=min(.2,min(durations)/3)
    transition='fadewhite' if mode=='flash' else 'fade'
    for i in range(1,len(clips)):
        cursor+=durations[i-1]-duration
        graph.append(f'[{current}][v{i}]xfade=transition={transition}:duration={duration:.3f}:offset={cursor:.3f}[x{i}]')
        current=f'x{i}'
    overlap=duration*(len(clips)-1)
    graph.append(f'[{current}]tpad=stop_mode=clone:stop_duration={overlap:.3f},trim=duration={total:.3f}[outv]')
    _ffmpeg([*inputs,'-filter_complex',';'.join(graph),'-map','[outv]','-an','-map_metadata','-1',
             '-c:v','libx264','-threads','3','-preset','veryfast','-crf','19','-r',str(FPS),
             '-t',str(total)],out,'转场合成失败，请改用硬切或缩短视频')


def _audio(args,dest,seconds,message):
    temp=Path(str(dest)+'.audio.mp4')
    _ffmpeg([*args,'-map_metadata','-1','-c:v','copy','-t',str(seconds),
        '-c:a','aac','-b:a','160k','-movflags','+faststart'],temp,message)
    os.replace(temp,dest)


def _attach_audio(final,content,paths,metadata):
    duration=content['seconds']
    args=['-i',str(final)]
    filters=[]
    tracks=[]
    n=1
    def add_track(i,volume,tag):
        nonlocal filters
        filters.append(f'[{i}:a:0]asetpts=PTS-STARTPTS,atrim=duration={duration},'
            'aformat=sample_rates=44100:channel_layouts=stereo,aresample=44100,'
            f'loudnorm=I=-20:TP=-3:LRA=11,volume={volume},apad=whole_dur={duration},'
            f'atrim=duration={duration}[{tag}]')
        tracks.append(f'[{tag}]')
    if content.get('anchor'):
        anchor=content['anchor']
        args+=['-stream_loop','-1','-i',str(_asset_path(paths,anchor))]
        add_track(n,1.0,'anchor');n+=1
    elif content.get('original'):
        audible={i for i,s in enumerate(content['scenes'])
                 if s.get('has_audio') and metadata.get(s['asset'],{}).get('audio')}
        if audible:
            labels=[]
            for idx,scene in enumerate(content['scenes']):
                labels.append(f'[o{idx}]')
                # Keep later source audio aligned with its shot across stills and silent video.
                if idx not in audible:
                    filters.append(f'anullsrc=r=44100:cl=stereo:d={scene["seconds"]}[o{idx}]')
                    continue
                args+=['-stream_loop','-1','-ss',str(scene.get('offset',0)),
                       '-i',str(_asset_path(paths,scene['asset']))]
                filters.append(f'[{n}:a:0]asetpts=PTS-STARTPTS,atrim=duration={scene["seconds"]},'
                    'aformat=sample_rates=44100:channel_layouts=stereo,aresample=44100,'
                    'loudnorm=I=-20:TP=-3:LRA=11,apad=whole_dur='+str(scene['seconds'])+
                    ',atrim=duration='+str(scene['seconds'])+f'[o{idx}]')
                n+=1
            filters.append(''.join(labels)+f'concat=n={len(labels)}:v=0:a=1[original]')
            tracks.append('[original]')
    voice=content.get('voice')
    if voice:
        args+=['-stream_loop','-1','-i',str(_asset_path(paths,voice))]
        add_track(n,1.0,'voice');n+=1
    music=content.get('music')
    if music:
        args+=['-stream_loop','-1','-i',str(_asset_path(paths,music))]
        add_track(n,.20 if tracks else 1.0,'music');n+=1
    if not tracks:
        return
    if len(tracks)>1:
        filters.append(''.join(tracks)+f'amix=inputs={len(tracks)}:normalize=0,alimiter=limit=0.96,'
            f'afade=t=out:st={max(0,duration-.35):.3f}:d={min(.35,duration/3):.3f}[mixed]')
    else:
        filters.append(tracks[0]+f'alimiter=limit=0.96,afade=t=out:st={max(0,duration-.35):.3f}:'
            f'd={min(.35,duration/3):.3f}[mixed]')
    tmp=Path(str(final)+'.mix.mp4')
    _ffmpeg([*args,'-filter_complex',';'.join(filters),'-map','0:v:0','-map','[mixed]',
        '-c:v','copy','-c:a','aac','-b:a','160k','-t',str(duration)],tmp,
        '原声或背景音合成失败，请检查已选音轨')
    os.replace(tmp,final)


def render(content,paths,title,script,output,uid,metadata=None):
    metadata=metadata or {}
    scenes=content.get('scenes')
    if not isinstance(scenes,list) or not 1<=len(scenes)<=24:
        raise ValueError('混剪分镜数量或时长无效')
    total=sum(s['seconds'] for s in scenes)
    if total>180 or content.get('seconds')!=total:raise ValueError('混剪总时长与分镜不一致')
    style=content.get('style','green')
    if style not in engine.COLORS:raise ValueError('请选择有效字幕主题')
    transition=content.get('transition','cut')
    subtitle=content.get('subtitle','box')
    if transition not in TRANSITIONS or subtitle not in SUBTITLES:
        raise ValueError('字幕或转场选项无效')
    _purge(uid)
    folder=cache_dir(uid)
    folder.mkdir(parents=True,exist_ok=True)
    logo_path=_asset_path(paths,content['logo']) if content.get('logo') else None
    logo_digest=_hash(logo_path) if logo_path else ''
    fingerprint=[]
    clips=[]
    seconds_used=0
    sources_total=0
    for ix,scene in enumerate(scenes):
        source=_asset_path(paths,scene['asset'])
        sources_total+=source.stat().st_size
        if sources_total>MAX_TOTAL:raise ValueError('混剪素材合计不得超过 320 MB')
        if scene['seconds']<1 or scene['seconds']>180:raise ValueError('每幕时长须在 1 至 180 秒')
        if not isinstance(scene.get('caption',''),str) or len(scene.get('caption',''))>500:
            raise ValueError('单幕字幕不得超过 500 字')
        keydata=dict(source=_hash(source),offset=scene.get('offset',0),seconds=scene['seconds'],
            caption='' if subtitle=='none' else scene.get('caption',''),
            title=title if ix==0 else '',style=style,face=content.get('face','default'),
            subtitle=subtitle,logo=logo_digest)
        key=hashlib.sha256(json.dumps(keydata,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        clip=folder/(key+'.mp4')
        fingerprint.append(key)
        if clip.is_symlink():raise ValueError('混剪缓存路径异常')
        if clip.is_file() and clip.stat().st_size<=MAX_ENTRY and time.time()-clip.stat().st_mtime<=TTL:
            try:os.utime(clip,None)
            except OSError:pass
        else:
            with tempfile.TemporaryDirectory(prefix='remix-clip-',dir=store.ROOT) as temp:
                target=Path(temp)/'scene.mp4'
                _clip(source,target,logo_path,scene,title if ix==0 else '',style,subtitle,
                      content.get('face','default'))
                try:
                    with target.open('rb') as inp,clip.open('xb') as out:
                        shutil.copyfileobj(inp,out,1024**2)
                except FileExistsError:
                    pass
        clips.append(clip)
        seconds_used+=scene['seconds']
    if not any(Path(p).resolve().is_relative_to(folder.resolve()) for p in clips):
        raise RuntimeError('混剪缓存无效')
    _purge(uid)
    out=Path(output)
    with tempfile.TemporaryDirectory(prefix='remix-assembled-',dir=out.parent) as temp:
        target=Path(temp)/'video.mp4'
        _video_join(clips,[s['seconds'] for s in scenes],target,transition,total)
        _attach_audio(target,content,paths,metadata)
        if target.stat().st_size>256*1024**2:
            raise ValueError('混剪成片超过 256 MB，请压缩素材或缩短视频')
        os.replace(target,out)
    return {'cache_keys':fingerprint,'seconds':seconds_used}
