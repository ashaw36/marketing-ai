"""Bounded extraction for Office Open XML, images and mixed PDF files."""
from contextlib import closing
from io import BytesIO
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import zipfile

from defusedxml import ElementTree
from PIL import Image, ImageOps
from store import BASE, fail

lock=threading.Lock()


def read_image(image):
    if os.name!='nt':fail('图片识别需使用已安装中文识别组件的 Windows 服务')
    if image.width*image.height>25_000_000:fail('图片像素过大，请先压缩到 2500 万像素以内')
    image=ImageOps.exif_transpose(image)
    image.thumbnail((3000,3000))
    if image.width<40 or image.height<20:fail('图片过小，无法识别')
    with tempfile.TemporaryDirectory(prefix='jianwei-ocr-') as folder:
        name=Path(folder)/'page.png'
        image.convert('RGB').save(name)
        source=(BASE/'ops'/'Read-Image.ps1').read_text('utf-8')
        ps=Path(os.environ['SYSTEMROOT'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
        try:
            result=subprocess.run([str(ps),'-NoProfile','-NonInteractive','-Command',
                '& { '+source+' } $env:JW_OCR_PATH'],env={**os.environ,'JW_OCR_PATH':str(name)},
                timeout=25,capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW)
        except subprocess.TimeoutExpired:fail('图像识别超时，请降低分辨率或减少页数')
        if result.returncode:fail('系统识别失败，请在 Windows 语言选项安装简体中文光学字符识别')
        return re.sub(r'(?<=[\u3400-\u9fff]) +(?=[\u3400-\u9fff])','',result.stdout.decode('utf-8')).strip()


def office(raw,ext):
    with zipfile.ZipFile(BytesIO(raw)) as z:
        info=z.infolist()
        if len(info)>1500 or sum(x.file_size for x in info)>50_000_000:fail('文档解压后过大')
        if ext=='.pptx':
            names=[n for n in z.namelist() if re.fullmatch(r'ppt/slides/slide\d+\.xml',n)]
            if len(names)>200:fail('请将幻灯片拆分至 200 页以内')
            for name in sorted(names,key=lambda s:int(s[16:-4])):
                root=ElementTree.fromstring(z.read(name))
                yield '\n'.join(''.join(t.text or '' for t in p.findall('.//{*}t')) for p in root.findall('.//{*}p'))
            return
    from openpyxl import load_workbook
    book=load_workbook(BytesIO(raw),read_only=True,data_only=True,keep_links=False)
    try:
        used=0
        for sheet in book.worksheets:
            if sheet.sheet_state!='visible':continue
            if (sheet.max_column or 0)>256 or (sheet.max_row or 0)>10000:
                fail('工作表过大，请限制在 256 列、1 万行内')
            yield '【'+sheet.title+'】'
            for i,row in enumerate(sheet.values):
                used+=len(row)
                if used>200000 or i>=10000 or len(row)>256:fail('工作簿过大，请拆分后再导入')
                yield '  '.join(str(v) for v in row if v is not None)
    finally:
        book.close()


def pdf(raw):
    import pypdfium2 as pdfium
    count=0
    with pdfium.PdfDocument(raw) as doc:
        if len(doc)>120:fail('PDF 最多 120 页')
        for page in doc:
            with closing(page.get_textpage()) as text:
                line=text.get_text_bounded().strip()
            if not line:
                count+=1
                if count>12:fail('单次最多识别 12 页扫描件，请分批导入')
                w,h=page.get_size()
                if not 0<max(w,h)<20000:fail('PDF 尺寸异常')
                scale=min(3,2600/max(w,h))
                if not math.isfinite(scale):fail('PDF 尺寸异常')
                bitmap=page.render(scale=scale)
                try:line=read_image(bitmap.to_pil())
                finally:bitmap.close()
            page.close()
            yield line


def extract(raw,ext):
    if not lock.acquire(False):fail('另一份资料正在解析，请稍后重试',429)
    try:
        if ext in ('.png','.jpg','.jpeg','.webp'):
            with Image.open(BytesIO(raw)) as image:return read_image(image)
        parts=[]
        length=0
        for part in (pdf(raw) if ext=='.pdf' else office(raw,ext)):
            length+=len(part)+1
            if length>100001:fail('提取内容超过 10 万字，请分批导入')
            if part.strip():parts.append(part)
        return '\n'.join(parts)
    finally:
        lock.release()
