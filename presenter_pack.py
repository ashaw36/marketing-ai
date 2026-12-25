"""Offline presenter packaging. User text and paths never enter filter expressions."""
from __future__ import annotations

import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

from PIL import Image, ImageColor, ImageDraw, ImageOps, UnidentifiedImageError

import media_engine as media
import presenter_story as story

FPS = media.FPS
MAX_SECONDS = 300
MAX_PAGES = 240
MAX_PIXELS = 4096 * 2160
MAX_OUTPUT = 256 * 1024 ** 2
DEFAULTS = dict(ratio='9:16', resolution=720, subtitles=True, headline=True,
                highlight='', accent='#46E2BA', layout='insert', cuts='')


def _options(options):
    if not isinstance(options,dict):
        raise ValueError('请检查包装选项。')
    opts = {**DEFAULTS, **options}
    if opts['layout'] not in story.LAYOUTS or not isinstance(opts['cuts'],str) or not re.fullmatch('[HP]{0,16}',opts['cuts']):
        raise ValueError('请核对出镜方式与分镜计划。')
    if opts['ratio'] not in ('9:16','16:9') or type(opts['resolution']) is not int or opts['resolution'] not in (720,1080):
        raise ValueError('支持 9:16 或 16:9，分辨率 720 或 1080。')
    if any(type(opts[k]) is not bool for k in ('subtitles','headline')):
        raise ValueError('请核对字幕及标题开关。')
    if not isinstance(opts['accent'],str) or not re.fullmatch(r'#[0-9a-fA-F]{6}',opts['accent']):
        raise ValueError('品牌配色须为 #RRGGBB。')
    words = opts['highlight']
    if not isinstance(words,str) or len(words)>300:
        raise ValueError('高亮关键词最多 300 字。')
    words = sorted({s.strip() for s in re.split('[,，、;；\n]',words) if s.strip()},key=len,reverse=True)
    if len(words)>24 or any(len(w)>40 for w in words):
        raise ValueError('最多 24 个高亮关键词，每个不超过 40 字。')
    opts['pattern'] = re.compile('('+'|'.join(map(re.escape,words))+')',re.I) if words else None
    return opts


def _local(path, mb):
    p=media._local_path(path)
    if str(p).startswith(('//','\\\\')) or p.stat().st_size > mb*1024**2:
        raise ValueError(f'只支持 {mb} MB 以内的本地素材。')
    return p


def _input(path):
    return ['-protocol_whitelist','file','-format_whitelist',media._MEDIA_FORMATS,
            '-threads','2','-max_pixels',str(MAX_PIXELS),'-i',str(path)]


def _run(folder, args, deadline, error, *, capture=None, limit=600):
    remaining=deadline-time.monotonic()
    if remaining<=0:
        raise TimeoutError('口播包装超时，请缩短素材。')
    cmd=[media._ffmpeg(),'-hide_banner','-nostdin','-nostats','-y','-xerror',
         '-v','info' if capture=='info' else 'error','-filter_threads','2','-filter_complex_threads','2',
         '-max_alloc','134217728',*args]
    with tempfile.TemporaryFile(dir=folder) as output:
        try:
            proc=subprocess.run(cmd,cwd=folder,stdin=subprocess.DEVNULL,
                stderr=output if capture=='info' else subprocess.DEVNULL,
                stdout=output if capture=='markers' else subprocess.DEVNULL,
                creationflags=media._NO_WINDOW,timeout=min(remaining,limit))
        except subprocess.TimeoutExpired:
            raise TimeoutError('口播包装超时，请缩短素材或降低分辨率。') from None
        if proc.returncode:
            raise ValueError(error)
        output.seek(0)
        return output.read(512*1024).decode('utf-8','replace')


def _inspect(folder,path,deadline):
    info=_run(folder,[*_input(path),'-map','0:V:0','-frames:v','1','-abort_on','empty_output_stream',
                      '-f','null','-'],deadline,'无法解码口播视频，请使用不超过 4K 的本地视频。',
              capture='info',limit=25)
    match=re.search(r'^  Duration: (\d+):(\d+):(\d+(?:\.\d+)?)',info,re.M)
    if not match:
        raise ValueError('未能读取视频时长，请转为标准 MP4。')
    seconds=int(match[1])*3600+int(match[2])*60+float(match[3])
    if not .2<=seconds<=MAX_SECONDS:
        raise ValueError(f'口播视频时长须在 0.2 至 {MAX_SECONDS} 秒之间。')
    audio=re.search(r'^  Stream #0:\d+.*?: Audio: (\w+)',info,re.M)
    return seconds, audio[1] if audio else None


def _audio_input(path):
    return ['-protocol_whitelist','file','-format_whitelist','wav','-i',str(path)]


def _silences(folder,path,seconds,deadline):
    inputs=_audio_input(path) if path.suffix.lower()=='.wav' else _input(path)
    output=_run(folder,[*inputs,'-map','0:a:0','-t',str(seconds),'-af',
        'silencedetect=noise=-36dB:d=0.18,ametadata=mode=print:file=-','-f','null','-'],
        deadline,'无法分析原始音轨，请检查音频编码。',capture='markers',limit=60)
    pauses=[]
    start=None
    for key,value in re.findall(r'^lavfi\.silence_(start|end)=(-?\d+(?:\.\d+)?)',output,re.M):
        if key=='start':
            start=max(0,float(value))
        elif start is not None:
            pauses.append((start,min(seconds,float(value))))
            start=None
    if start is not None:
        pauses.append((start,seconds))
    return pauses


def _wrap(text,font,width,pattern=None):
    """Split at Mandarin sentence boundaries, then fit each card to two lines."""
    result=[]
    for sentence in re.split(r'(?<=[。！？!?；;])|[\r\n]+',text):
        if not sentence.strip():
            continue
        lines=media._lines(sentence,font,width)
        if len(lines)>2:
            # Prefer natural clause boundaries over hard wraps for long speech.
            chunks=re.split(r'(?<=[，、：])|(?<=,)\s+',sentence)
            pack=''
            for chunk in chunks:
                if pack and len(media._lines(pack+chunk,font,width))>2:
                    result.extend(_pairs(media._lines(pack,font,width)))
                    pack=''
                pack+=chunk
            lines=media._lines(pack,font,width)
        result.extend(_pairs(lines))
    return [_balanced(lines,font,width,pattern) for lines in result]


def _balanced(lines,font,width,pattern):
    """Keep the keyword and punctuation together, avoiding a one-glyph last line."""
    if len(lines)!=2:
        return lines
    text=''.join(lines)
    if text.isascii():
        return lines
    matches=list(pattern.finditer(text)) if pattern else []
    def cost(i):
        if any(m.start()<i<m.end() for m in matches):
            return 1000
        if text[i] in '，。！？；：、」】.,!?':
            return 1000
        left,right=font.getlength(text[:i]),font.getlength(text[i:])
        if left>width or right>width:
            return 1000
        return abs(left-right)/width-(.42 if text[i-1] in '，、；：' else 0)
    cut=min(range(1,len(text)),key=cost)
    return [text[:cut],text[cut:]] if cost(cut)<1000 else lines


def _pairs(lines):
    return [lines[i:i+2] for i in range(0,len(lines),2)]


def _allocate(pages, start, end, pauses=()):
    """Distribute text over active speech, snapping nearby cuts to actual pauses."""
    if len(pages)>MAX_PAGES or end-start<len(pages):
        raise ValueError('字幕太密，请精简口播或延长视频。')
    if not pages:
        return []
    silences=[(max(start,round(a*FPS)),min(end,round(b*FPS))) for a,b in pauses if b>a]
    active=[]
    head=start
    for a,b in silences:
        if a>head:
            active.append((head,a))
        head=max(head,b)
    if end>head:
        active.append((head,end))
    voiced=sum(b-a for a,b in active)
    if voiced<max(len(pages),FPS*.2):
        active=[(start,end)]
        voiced=end-start
        silences=[]
    weights=[max(2,sum(.5 if ch.isascii() or ch in '，。！？；：、' else 1 for ch in ''.join(page))) for page in pages]
    first,last=active[0][0],active[-1][1]
    step=max(1,min(8,(last-first)//len(pages)))
    cuts=[first]
    running=0
    for i,weight in enumerate(weights[:-1],1):
        running+=weight
        offset=voiced*running/sum(weights)
        point=last
        for a,b in active:
            if offset<=b-a:
                point=round(a+offset)
                break
            offset-=b-a
        nearest=min(silences,key=lambda s:min(abs(s[0]-point),abs(s[1]-point)),default=None)
        if nearest and min(abs(nearest[0]-point),abs(nearest[1]-point))<=FPS*.38:
            point=round(sum(nearest)/2)
        cuts.append(max(cuts[-1]+step,min(point,last-step*(len(pages)-i))))
    cuts.append(last)
    return list(zip(cuts,cuts[1:],pages))


def _schedule(script,cues,font,width,frames,pauses,pattern=None):
    if cues is None or cues==[]:
        return _allocate(_wrap(script,font,width,pattern),0,frames,pauses)
    if not isinstance(cues,list) or len(cues)>MAX_PAGES:
        raise ValueError('请提供不超过 240 条的字幕时间轴。')
    schedule=[]
    count=0
    prior=0
    for cue in cues:
        if not isinstance(cue,dict) or not isinstance(cue.get('text'),str) or not cue['text'].strip():
            raise ValueError('每条字幕需填写原文和起止秒数。')
        a,b=cue.get('start'),cue.get('end')
        if any(type(v) not in (int,float) or not 0<=v<=MAX_SECONDS+.04 or not math.isfinite(v) for v in (a,b)):
            raise ValueError('字幕时间须为有效秒数。')
        start,end=round(a*FPS),min(frames,round(b*FPS))
        if a<prior or start>=end or b*FPS>frames+1:
            raise ValueError('字幕时间轴重叠、超出视频或不足一帧。')
        count+=len(cue['text'])
        if count>6000:
            raise ValueError('字幕原文总计不能超过 6000 字。')
        schedule.extend(_allocate(_wrap(cue['text'],font,width,pattern),start,end))
        prior=b
    if len(schedule)>MAX_PAGES:
        raise ValueError('排版后最多支持 240 页字幕。')
    return schedule


def _still(path,logo=False):
    try:
        with Image.open(path,formats=('PNG','JPEG','WEBP')) as image:
            if image.width*image.height>16_000_000 or getattr(image,'is_animated',False):
                raise ValueError('请使用不超过 1600 万像素的静态图片。')
            image.draft('RGB',(2048,2048))
            return ImageOps.exif_transpose(image).convert('RGBA')
    except UnidentifiedImageError:
        if logo:
            raise ValueError('品牌标志需为 PNG、JPG 或 WebP 静态图片。') from None
        return None
    except (Image.DecompressionBombError,OSError):
        raise ValueError('图片损坏或分辨率过高。') from None


def _header(folder,w,unit,logo,accent):
    pad=round(unit*.056)
    size=round(unit*.026)
    font=media._font(size)
    top=round(unit*.061)
    h=round(unit*.17)
    strip=Image.new('RGBA',(w,h))
    draw=ImageDraw.Draw(strip)
    text='AI 合成内容'
    chip_w=round(font.getlength(text))+size*2
    chip_h=round(size*1.88)
    x=w-pad-chip_w
    draw.rounded_rectangle((x,top,x+chip_w,top+chip_h),chip_h//2,(10,19,31,185))
    draw.ellipse((x+size*.56,top+chip_h*.39,x+size*.98,top+chip_h*.61),fill=accent)
    draw.text((x+size*1.3,top+chip_h/2),text,font=font,anchor='lm',fill='white')
    if logo:
        img=_still(logo,True)
        img.thumbnail((round(unit*.25),round(unit*.074)),Image.Resampling.LANCZOS)
        margin=round(size*.55)
        x=pad+margin
        y=top+chip_h//2-img.height//2
        draw.rounded_rectangle((pad,y-margin,x+img.width+margin,y+img.height+margin),
                               margin,(250,251,253,228))
        strip.alpha_composite(img,(x,y))
    strip.save(folder/'header.png')


def _headline(folder,w,unit,title,accent):
    """Editorial lower third leaves the central face and upper branding visible."""
    inner=round(w*.82)
    for factor in (.076,.067,.058,.049,.042):
        size=round(unit*factor)
        font=media._font(size)
        lines=media._lines(' '.join(title.split()),font,inner)
        if len(lines)<=2:
            break
    if len(lines)>2:
        lines=lines[:2]
        while lines[-1] and font.getlength(lines[-1]+'…')>inner:
            lines[-1]=lines[-1][:-1]
        lines[-1]+='…'
    if len(lines)==2 and font.getlength(lines[-1])<font.getlength(lines[0])*.55:
        for width in range(inner-16,inner//2,-16):
            pair=media._lines(' '.join(title.split()),font,width)
            if len(pair)!=2:
                break
            lines=pair
    pitch=round(size*1.32)
    inset=round(unit*.032)
    height=pitch*len(lines)+2*inset
    layer=Image.new('RGBA',(w,height))
    pen=ImageDraw.Draw(layer)
    left=round(w*.055)
    right=left+round(max(font.getlength(line) for line in lines))+2*inset
    pen.rounded_rectangle((left,0,right,height-1),inset//2,fill=(11,21,33,209))
    pen.rounded_rectangle((left+inset,round(inset*.64),left+inset*4,round(inset*.88)),inset//9,fill=accent)
    for idx,line in enumerate(lines):
        pen.text((left+inset,inset+pitch*(idx+.56)),line,fill='white',font=font,anchor='lm')
    layer.save(folder/'title.png')
    return height


def _line(draw,text,y,font,width,opts):
    x=(width-font.getlength(text))/2
    parts=opts['pattern'].split(text) if opts['pattern'] else [text]
    r,g,b=ImageColor.getrgb(opts['accent'])
    dark=(r*299+g*587+b*114)<125000
    for idx,part in enumerate(parts):
        if not part:
            continue
        span=font.getlength(part)
        color='white'
        if idx%2:
            if dark:
                # Keep dark brand colors legible on the black caption plate.
                half=round(font.size*.58)
                draw.rounded_rectangle((x-2,y-half,x+span+2,y+half),half//4,fill=opts['accent'])
            else:
                color=opts['accent']
        draw.text((x,y),part,font=font,fill=color,anchor='lm')
        x+=span


def _caption_layers(folder,w,font,opts,schedule,frames):
    pitch=round(font.size*1.43)
    height=pitch*2+font.size
    blank=Image.new('RGBA',(w,height))
    blank.save(folder/'blank.png')
    manifest=[]
    cursor=0
    for i,(a,b,lines) in enumerate(schedule):
        if a>cursor:
            manifest.append((cursor,a,'blank.png'))
        layer=blank.copy()
        draw=ImageDraw.Draw(layer)
        left=round((w-max(font.getlength(line) for line in lines))/2-font.size*.59)
        top=height-len(lines)*pitch-round(font.size*.55)
        draw.rounded_rectangle((left,top,w-left,height-1),font.size//3,fill=(9,17,26,212))
        for j,line in enumerate(lines):
            _line(draw,line,top+pitch*(j+.7),font,w,opts)
        filename=f'sub{i}.png'
        layer.save(folder/filename,compress_level=2)
        manifest.append((a,b,filename))
        cursor=b
    if cursor<frames:
        manifest.append((cursor,frames,'blank.png'))
    media._manifest(folder,manifest,0,frames)
    return height


def _canvas(stream,label,w,h):
    # Match the display aspect without cutting off faces or product labels.
    # The outer fill is cropped before scaling so extreme inputs stay bounded.
    return [
        f'[{stream}]fps={FPS},split=2[{label}back][{label}sharp]',
        rf'[{label}back]crop=min(iw\,ih*{w}/{h}):min(ih\,iw*{h}/{w}),'
        f'scale={w//8}:{h//8},setsar=1,boxblur=7:2,eq=brightness=-0.15:saturation=0.8,'
        f'scale={w}:{h}:flags=bilinear[{label}blur]',
        f'[{label}sharp]scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2:'
        f'flags=lanczos,setsar=1[{label}fit]',
        f'[{label}blur][{label}fit]overlay=(W-w)/2:(H-h)/2:shortest=1[{label}]'
    ]


def _product(folder,product,w,h,duration):
    image=_still(product)
    if image is None:
        inputs=['-stream_loop','-1','-t',f'{duration:.3f}',*_input(product)]
        graph=_canvas('1:V:0','product',w,h)
    else:
        # Alpha products sit on a light studio backdrop. Fit the whole packshot.
        size=(round(w*1.25),round(h*1.25))
        stage=Image.new('RGB',size,'#F0F3F4')
        image=ImageOps.contain(image,size,Image.Resampling.LANCZOS)
        stage.paste(image,((size[0]-image.width)//2,(size[1]-image.height)//2),image)
        stage.save(folder/'product.png',compress_level=1)
        count=max(1,round(duration*FPS))
        inputs=['-protocol_whitelist','file','-i','product.png']
        graph=[f"[1:v:0]zoompan=z='1.035-0.035*on/{count}':x='iw/2-iw/zoom/2':"
               f"y='ih/2-ih/zoom/2':d={count}:s={w}x{h}:fps={FPS},setsar=1[product]"]
    return inputs,graph


def _broll(folder,product,w,h,start,duration):
    inputs,graph=_product(folder,product,w,h,duration)
    fade=round(min(.18,duration*.2),3)
    graph.extend([
        f'[product]format=yuva420p,fade=t=in:st=0:d={fade}:alpha=1,'
        f'fade=t=out:st={duration-fade:.3f}:d={fade}:alpha=1,setpts=PTS-STARTPTS+{start:.3f}/TB[insert]',
        '[presenter][insert]overlay=0:0:eof_action=pass:repeatlast=0[withproduct]'])
    return inputs,graph


def _shots(folder,product,w,h,script,seconds,opts):
    layout=opts['layout']
    windows=story.ranges(layout,script,seconds,opts['cuts'])
    if layout=='full' and product is None:
        return [],['[presenter]null[withproduct]']
    if layout=='insert':
        a,b=windows[0]
        return _broll(folder,product,w,h,a,b-a)
    inputs,graph=_product(folder,product,w,h,seconds)
    if layout=='voice':
        graph.append('[product]null[withproduct]')
    elif layout=='pip':
        pw,ph=round(w*.145)*2,round(h*.145)*2
        pad=round(min(w,h)*.048)
        top=round(min(w,h)*.16)
        graph += [
            f'[presenter]scale={pw}:{ph},setsar=1,pad=iw+8:ih+8:4:4:white[inset]',
            f'[product][inset]overlay=W-w-{pad}:{top}:repeatlast=1[withproduct]']
    else:
        # Filter expressions contain validated numeric boundaries only.
        expr='+'.join(f'between(t,{a:.4f},{b:.4f})' for a,b in windows) or '0'
        graph.append(f"[presenter][product]overlay=0:0:enable='{expr}':repeatlast=1[withproduct]")
    return inputs,graph


def package(source:Path,target:Path,script:str,title:str,options:dict,product:Path|None=None,
            logo:Path|None=None,cues:list|None=None,*,sample=False) -> None:
    """Burn overlays onto authorized local footage and preserve its first audio track."""
    if not isinstance(script,str) or len(script)>6000 or not isinstance(title,str) or len(title)>500:
        raise ValueError('口播文稿最多 6000 字，标题最多 500 字。')
    opts=_options(options)
    source=_local(source,100)
    product=_local(product,40) if product is not None else None
    if not product and opts['layout'] not in ('full',):
        raise ValueError('所选出镜方式需要一份授权产品图片或视频。')
    logo=_local(logo,40) if logo is not None else None
    dest=media._local_path(target,input_file=False)
    if dest in (source,product,logo):
        raise ValueError('成片不能覆盖原始素材。')
    if str(dest).startswith(('//','\\\\')):
        raise ValueError('请选择本地输出路径。')
    if opts['subtitles'] and not script.strip() and not cues:
        raise ValueError('请填写字幕原文、提供时间轴或关闭字幕。')
    unit=360 if sample else opts['resolution']
    w,h=unit,unit*16//9
    if opts['ratio']=='16:9':
        w,h=h,w
    deadline=time.monotonic()+600
    with tempfile.TemporaryDirectory(prefix='presenter-',dir=dest.parent) as tmp:
        folder=Path(tmp)
        wav=source.suffix.lower()=='.wav' and opts['layout']=='voice'
        if wav:
            import wave
            with wave.open(str(source)) as src:
                seconds=src.getnframes()/src.getframerate()
            if not .2<=seconds<=MAX_SECONDS:
                raise ValueError('录音时长超限。')
            audio='pcm_s16le'
        else:
            seconds,audio=_inspect(folder,source,deadline)
        if sample:seconds=min(seconds,8)
        frames=round(seconds*FPS)
        inputs=_audio_input(source) if wav else _input(source)
        graph=[] if opts['layout']=='voice' else _canvas('0:V:0','presenter',w,h)
        live='presenter'
        index=1
        if wav:
            extra,effects=_product(folder,product,w,h,seconds)
            inputs+=extra
            graph+=effects
            live='product'
            index+=1
            soundtrack=['-map','0:a:0','-c:a','aac','-b:a','160k']
        elif product and opts['layout']!='full':
            extra,effects=_shots(folder,product,w,h,script,seconds,opts)
            inputs+=extra
            graph+=effects
            live='withproduct'
            index+=1
        _header(folder,w,unit,logo,opts['accent'])
        inputs+=['-protocol_whitelist','file','-i','header.png']
        graph.append(f'[{live}][{index}:v]overlay=0:0:repeatlast=1[branded]')
        index+=1
        live='branded'
        if opts['headline'] and title.strip():
            height=_headline(folder,w,unit,title,opts['accent'])
            inputs+=['-protocol_whitelist','file','-i','title.png']
            pos=round(h*(.675 if w<h else .68))-height
            graph.append(f"[{live}][{index}:v]overlay=0:{pos}:enable='lt(t,2)'[titled]")
            index+=1
            live='titled'
        if opts['subtitles']:
            font=media._font(round(unit*(.054 if w<h else .051)))
            pauses=_silences(folder,source,seconds,deadline) if audio and not cues else []
            schedule=_schedule(script,cues,font,round(w*.83),frames,pauses,opts['pattern'])
            height=_caption_layers(folder,w,font,opts,schedule,frames)
            inputs+=['-protocol_whitelist','file','-f','concat','-safe','1','-i','captions.txt']
            pos=round(h*(.86 if w<h else .91))-height
            graph.append(f'[{index}:v]format=rgba,fps={FPS}[text]')
            graph.append(f'[{live}][text]overlay=0:{pos}:repeatlast=1[captioned]')
            live='captioned'
        graph.append(f'[{live}]format=yuv420p[output]')
        if not wav:
            soundtrack=['-an']
        if audio and not wav:
            soundtrack=['-map','0:a:0','-c:a','copy'] if audio=='aac' else ['-map','0:a:0','-c:a','aac','-b:a','160k']
        stage=folder/'output.mp4'
        _run(folder,[*inputs,'-filter_complex',';'.join(graph),'-map','[output]',*soundtrack,
            '-map_metadata','-1','-map_chapters','-1','-abort_on','empty_output+empty_output_stream',
            '-c:v','libx264','-threads','3','-preset','veryfast','-crf','24' if sample else '18','-maxrate','6200k','-bufsize','12400k',
            '-t',str(seconds),'-fs',str(MAX_OUTPUT),'-movflags','+faststart','output.mp4'],
            deadline,'包装失败，请检查源视频、产品素材和剩余磁盘空间。')
        if not stage.is_file() or not 0<stage.stat().st_size<MAX_OUTPUT:
            raise ValueError('成片为空或超过 256 MB，请缩短原片。')
        length,has_sound=_inspect(folder,stage,deadline)
        if abs(length-seconds)>.12 or bool(audio)!=bool(has_sound):
            raise ValueError('成片时长或音轨与原片不一致，请检查源文件。')
        os.replace(stage,dest)
