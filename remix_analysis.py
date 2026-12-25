"""Bounded local analysis. No remote inference or unverified identity guesses."""
import hashlib
import json
import re
import subprocess
from io import BytesIO
from pathlib import Path

from fastapi import HTTPException
from PIL import Image, ImageOps

import media_engine as engine
import projects
from store import fail

LABELS = (
    ('brand', r'logo|标志|商标|品牌|水印|片尾|片头'),
    ('reference', r'对标|样片|参考|竞品|范例'),
    ('person', r'口播|主播|演示人|数字人|真人|讲解|访谈|采访|出镜|人像'),
    ('scene', r'实景|会议|工厂|工地|仓库|生产线|门店|场景|办公室|街景|厂房|车间|店铺|展厅|店面|室内|外景'),
    ('product', r'产品|实物|商品|样品|包装|细节|特写|实拍|套装|新品|货品|咖啡|茶叶|饮料|服装|设备|零件|机器'),
)
CATEGORIES = tuple(k for k, _ in LABELS) + ('other',)


def _samples(path, when):
    proc = subprocess.run([engine._ffmpeg(), '-nostdin', '-v', 'error',
        '-protocol_whitelist', 'file,pipe', '-format_whitelist', engine._MEDIA_FORMATS,
        '-max_pixels', str(engine._MAX_PIXELS), '-threads', '2', '-ss', str(when), '-i', str(path),
        '-map', '0:V:0', '-frames:v', '1', '-vf', 'scale=960:960:force_original_aspect_ratio=decrease',
        '-filter_threads', '2', '-f', 'image2pipe', '-c:v', 'mjpeg', '-q:v', '3', 'pipe:1'],
        capture_output=True, timeout=20, creationflags=engine._NO_WINDOW)
    if not proc.returncode and proc.stdout:
        with Image.open(BytesIO(proc.stdout)) as im:
            return im.convert('RGB')


def _wave(path):
    """Find energy onsets in an existing recording, in seconds. No synthesized sound."""
    import numpy as np
    result = subprocess.run([engine._ffmpeg(), '-nostdin', '-v', 'error', '-threads', '2',
        '-protocol_whitelist', 'file,pipe', '-format_whitelist', engine._AUDIO_FORMATS, '-i', str(path),
        '-map', '0:a:0', '-t', '180', '-ar', '8000', '-ac', '1', '-f', 's16le', 'pipe:1'],
        capture_output=True, timeout=35, creationflags=engine._NO_WINDOW)
    samples = np.frombuffer(result.stdout, dtype='<i2').astype('float32') / 32768
    windows = samples.size // 160
    if result.returncode or windows < 5:
        return [], 0, 0
    rms = np.sqrt((samples[:windows*160].reshape(windows,160)**2).mean(axis=1))
    novelty = np.diff(rms, prepend=rms[0])
    minimum = max(float(np.percentile(novelty, 87)), .009)
    peaks = []
    for i in np.flatnonzero(novelty > minimum):
        if not peaks or i - peaks[-1] >= 10:
            peaks.append(i)
        elif novelty[i] > novelty[peaks[-1]]:
            peaks[-1] = i
    coverage = float(np.mean(rms > .003))
    clipping = float(np.mean(np.abs(samples) > .995))
    return [round(int(i) * .02, 2) for i in peaks], coverage, clipping


def _measure(frames):
    import cv2
    import numpy as np
    cascade = cv2.CascadeClassifier(cv2.data.haarcascades+'haarcascade_frontalface_default.xml')
    samples = []
    for point, image in frames:
        view = image.copy()
        view.thumbnail((640,640))
        rgb = np.asarray(view.convert('RGB'))
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        faces = len(cascade.detectMultiScale(gray, scaleFactor=1.15, minNeighbors=6, minSize=(36,36)))
        sharpness = cv2.Laplacian(gray, cv2.CV_64F).var()
        exposure = gray.mean()
        contrast = gray.std()
        sharp = min(1, sharpness / 160)
        tonal = max(0, 1-abs(exposure-126)/124)
        score = min(1,contrast/37)*28 + sharp*33 + tonal*39
        samples.append((round(score), point, faces, round(exposure), round(sharpness)))
    quality = round(sum(s[0] for s in samples)/len(samples))
    return quality, max(s[2] for s in samples), samples


def _labels(name, texts, faces, kind):
    evidences = (Path(name).stem, *texts)
    tags, category = [], None
    for text in evidences:
        for group, pattern in LABELS:
            found = re.findall(pattern, text, re.I)
            if found:
                category = category or group
                tags.extend(found[:4])
    tags += re.findall(r'[a-zA-Z][\w-]{1,17}|[\u3400-\u9fff]{2,14}', Path(name).stem)[:4]
    if faces:
        tags.append('单人正脸' if faces == 1 else '多人画面')
        category = category or 'person'
    tags.append(dict(image='图片',video='视频',audio='音频')[kind])
    return category or 'other', list(dict.fromkeys(tags))[:20]


def analyze(row, old, transcribe=False, ocr=False):
    path = projects._path(row['filename'])
    meta = json.loads(row['metadata'])
    kind = row['kind']
    if not path.is_file():
        fail('素材已缺失，请重新上传',404)
    with path.open('rb') as f:
        digest = hashlib.file_digest(f, 'sha256').hexdigest()
    report = dict(quality=0, faces=0, cuts=[], beats=[], samples=[], notes=[], ocr='', transcript='',
                  usable=True, width=meta.get('width'), height=meta.get('height'))
    if old:
        report.update(old)
    notes = report['notes']
    frames = []
    try:
        if kind == 'image':
            with Image.open(path) as im:
                orientation = ImageOps.exif_transpose(im)
                report.update(width=orientation.width,height=orientation.height)
                orientation.thumbnail((1400,1400))
                frames.append((0, orientation.convert('RGB')))
        elif kind == 'video':
            report['cuts'] = cuts = []
            limit = min(180,meta.get('duration') or 180)
            for point in projects._inspect(path,cuts=True):
                if point < limit and point - (cuts[-1] if cuts else 0) >= .4:
                    cuts.append(point)
            points = [0]
            if limit > .8:
                points += [round(limit*.35,2),round(limit*.75,2)]
            for point in points:
                image = _samples(path,point)
                if image:
                    frames.append((point,image))
            if not frames:
                report.update(usable=False, quality=0)
                notes.append('未读取到画面，请重新编码')
        if frames:
            quality, faces, sampled = _measure(frames)
            if kind == 'image' and min(report['width'],report['height']) < 360:
                quality = max(0,quality-10)
                notes.append('小尺寸图片放大可能模糊')
            report.update(quality=quality,faces=faces,samples=[
                dict(time=t,quality=q,faces=n,light=e,sharpness=s) for q,t,n,e,s in sampled])
            if quality < 35:
                notes.append('抽样画面明暗、对比度或清晰度偏低，请预览确认')
        if kind == 'audio' or meta.get('audio'):
            beats, talk, clipping = _wave(path)
            report['beats'] = beats
            if kind == 'audio':
                report['quality'] = max(0, round(100*min(talk/.75,1)-min(30,clipping*500)))
            if talk < .02:
                notes.append('音轨可能静音或声音很小')
            if clipping > .01:
                notes.append('可能有音频削波失真')
    except (subprocess.TimeoutExpired, OSError, ValueError, RuntimeError, HTTPException) as exc:
        if not frames and kind != 'audio':
            report['usable'] = False
        notes.append('部分画面或音轨分析未完成，请检查素材编码')
    if transcribe and (meta.get('audio') or kind == 'audio') and not report['transcript']:
        try:
            import transcript
            report['transcript'] = transcript.transcribe(path)[:4000]
        except (ImportError, ValueError, RuntimeError):
            notes.append('离线转写未完成，请核实音轨和本机中文模型')
    if ocr and frames and not report['ocr']:
        try:
            import extraction
            if not extraction.lock.acquire(False):
                fail('识别组件繁忙',429)
            try:
                texts = [extraction.read_image(frame) for _, frame in frames[:2]]
                report['ocr'] = '\n'.join(dict.fromkeys(t for t in texts if t))[:2400]
            finally:
                extraction.lock.release()
        except (HTTPException, OSError, ImportError, RuntimeError):
            notes.append('文字识别未完成，请核对 Windows OCR 安装情况')
    report['category'],report['tags'] = _labels(row['name'],[report['ocr'],report['transcript']],report['faces'],kind)
    if report['cuts']:
        report['tags'].append('多镜头')
    if report['beats'] and kind == 'audio':
        report['tags'].append('有节奏起伏')
    report['notes'] = list(dict.fromkeys(notes))
    report['digest'] = digest
    return digest,report
