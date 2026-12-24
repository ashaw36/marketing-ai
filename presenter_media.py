"""Local presenter input checks. Never send unselected media or the original video's sound."""
import subprocess
import math

from PIL import Image, ImageOps
import projects
import media_engine as engine
from store import fail

MB=1024**2


def ffmpeg(*args, timeout=200, capture=False):
    try:
        p=subprocess.run([engine._ffmpeg(),'-nostdin','-loglevel','error','-threads','2',
            '-filter_threads','2','-protocol_whitelist','file,pipe',*map(str,args)],
            stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,creationflags=engine._NO_WINDOW,timeout=timeout)
    except (OSError,subprocess.TimeoutExpired):
        raise ValueError('素材预处理超时或视频引擎不可用') from None
    if p.returncode:raise ValueError('素材解码失败，请换用 MP4、JPG 或 WAV')
    return p.stdout


def inspect(path,kind,media):
    meta=projects._metadata(path,media,path.suffix[1:])
    warnings=meta['warnings']=[]
    length=meta.get('duration')
    if media!='image' and (not length or not math.isfinite(length) or length>300):
        fail('文件需有明确时长且不能超过 5 分钟')
    if kind=='reference' and not 10<=length<=20:fail('请上传 10–20 秒清晰、无伴奏的本人说话录音')
    if kind=='audio' and not 2<length<=119:fail('驱动录音需超过 2 秒、最多 119 秒')
    if kind!='face':return meta
    import cv2
    import numpy as np
    if media=='image':
        with Image.open(path) as img:
            img=ImageOps.exif_transpose(img)
            meta.update(width=img.width,height=img.height)
            img.thumbnail((720,720))
            frames=[np.asarray(img.convert('L'))]
    else:
        # The container was already validated against FFmpeg's media format allowlist.
        cap=cv2.VideoCapture(str(path),cv2.CAP_FFMPEG)
        frames=[]
        try:
            meta.update(width=int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),height=int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)))
            for ratio in (0.02,0.28,0.52,0.81):
                cap.set(cv2.CAP_PROP_POS_MSEC,ratio*length*1000)
                ok,frame=cap.read()
                if ok:
                    scale=min(1,720/max(frame.shape[:2]))
                    frames.append(cv2.cvtColor(cv2.resize(frame,None,fx=scale,fy=scale),cv2.COLOR_BGR2GRAY))
        finally:
            cap.release()
        if not frames:fail('未读取到有效画面，请转为 H.264 MP4 后重试')
    detector=cv2.CascadeClassifier(cv2.data.haarcascades+'haarcascade_frontalface_default.xml')
    centers=[]
    counts=[]
    for gray in frames:
        found=detector.detectMultiScale(gray,scaleFactor=1.12,minNeighbors=6,minSize=(45,45))
        counts.append(len(found))
        if len(found)==1:
            x,y,w,h=found[0]
            centers.append(((x+w/2)/gray.shape[1],(y+h/2)/gray.shape[0]))
    if max(counts)>1:warnings.append('抽帧疑似多人，请改用单人正面画面')
    elif not centers:warnings.append('抽帧未检出清晰正脸，请在提交前核对')
    elif min(counts)==0:warnings.append('部分画面正脸不清晰')
    if centers and any(math.dist(pt,centers[0])>0.19 for pt in centers):
        warnings.append('面部位置变化较大，建议固定机位')
    if min(cv2.Laplacian(f,cv2.CV_64F).var() for f in frames)<30:warnings.append('画面可能模糊')
    if any(f.mean()<48 or f.mean()>224 for f in frames):warnings.append('亮度可能不合适')
    if min(meta['width'],meta['height'])<(640 if media=='video' else 400):warnings.append('分辨率偏低，建议使用高清素材')
    meta.update(samples=len(frames),max_faces=max(counts),faces_detected=len(centers))
    return meta


def audio(source,dest):
    ffmpeg('-format_whitelist',engine._AUDIO_FORMATS,'-i',source,'-map','0:a:0','-vn','-ac','1','-ar','24000',
           '-c:a','pcm_s16le','-t','121',dest,timeout=60)
    import wave
    with wave.open(str(dest)) as w:
        duration=w.getnframes()/w.getframerate()
    if not 2<duration<=119:raise ValueError('实际音频需超过 2 秒且不超过 119 秒，请调整文稿或驱动录音')
    return duration


def photo_size(width,height):
    if min(width,height)*min(1,2048/max(1,width,height))<400:
        raise ValueError('照片缩放后短边需至少 400 像素，请换用清晰单人近景并裁去多余背景')


def prepare_face(path,media,seconds,folder):
    if media=='image':
        dest=folder/'face.jpg'
        with Image.open(path) as img:
            img=ImageOps.exif_transpose(img)
            photo_size(*img.size)
            img.thumbnail((2048,2048))
            img.convert('RGB').save(dest,quality=94)
    else:
        dest=folder/'face.mp4'
        # A shorter template is extended by the video engine. Remove its original soundtrack.
        ffmpeg('-format_whitelist',engine._MEDIA_FORMATS,'-i',path,'-map','0:V:0','-an','-sn',
               '-t',f'{max(seconds,2.08):.3f}','-map_metadata','-1','-vf',
               r"scale=if(gte(iw\,ih)\,1280\,720):if(gte(iw\,ih)\,720\,1280):force_original_aspect_ratio=decrease:force_divisible_by=2,pad=max(640\,iw):max(640\,ih):(ow-iw)/2:(oh-ih)/2,setsar=1,fps=25",
               '-c:v','libx264','-threads','2','-preset','veryfast','-pix_fmt','yuv420p','-crf','18',
               '-maxrate','2800k','-bufsize','5600k','-movflags','+faststart',dest)
        if projects._inspect(dest)['duration']<=2:raise ValueError('母版处理后不足生成所需时长，请选用至少 3 秒的视频')
    if dest.stat().st_size>48*MB:raise ValueError('预处理文件超过 48 MB，请缩短母版')
    return dest
