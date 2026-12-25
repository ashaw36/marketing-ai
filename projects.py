"""Private, reusable video projects, immutable render jobs and reference analysis."""
import json
import logging
import os
import re
import secrets
import subprocess
import threading
from collections import Counter
from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from PIL import Image

import media_engine as engine
import store
from security import current, throttle
from store import allrows, choice, clean, db, fail, log, now, number, one

router = APIRouter(prefix='/api/projects')
EXTENSIONS = {
    'image': ('jpg', 'png', 'webp'),
    'video': ('mp4', 'mov', 'mkv', 'webm', 'm4v', 'avi'),
    'audio': ('mp3', 'wav', 'm4a', 'aac', 'ogg'),
}
FILE = re.compile(r'[0-9a-f]{32}\.(' + '|'.join(sum(EXTENSIONS.values(), ())) + ')')
FACE_NAMES = dict(default='默认中文', song='宋体', hei='黑体', kai='楷体')
LIMIT = 40 * 1024**2
ANALYSIS_SLOTS = threading.BoundedSemaphore(2)


def migrate(c):
    c.execute("""CREATE TABLE IF NOT EXISTS project_assets(
        id INTEGER PRIMARY KEY AUTOINCREMENT, author INTEGER NOT NULL REFERENCES users(id),
        filename TEXT UNIQUE NOT NULL, name TEXT NOT NULL, kind TEXT NOT NULL,
        bytes INTEGER NOT NULL, metadata TEXT NOT NULL, created INTEGER NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS video_projects(
        id INTEGER PRIMARY KEY AUTOINCREMENT, author INTEGER NOT NULL REFERENCES users(id),
        title TEXT NOT NULL, content TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1,
        created INTEGER NOT NULL, updated INTEGER NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS project_exports(
        video INTEGER PRIMARY KEY REFERENCES videos(id) ON DELETE CASCADE,
        project INTEGER REFERENCES video_projects(id) ON DELETE SET NULL,
        author INTEGER NOT NULL REFERENCES users(id), content TEXT NOT NULL, created INTEGER NOT NULL)""")
    for table in ('project_assets', 'video_projects', 'project_exports'):
        c.execute(f'CREATE INDEX IF NOT EXISTS {table}_by_author ON {table}(author)')


def _mine(c, table, i, uid):
    item = one(c, f'SELECT * FROM {table} WHERE author=? AND id=?', uid, number(i))
    if not item:
        fail('未找到本人的素材或工程', 404)
    return item


def _path(filename):
    if not FILE.fullmatch(filename):
        fail('素材记录无效')
    return store.ROOT / 'assets' / filename


def _asset(item):
    return {**{k: item[k] for k in ('id', 'name', 'kind', 'bytes', 'created')},
            'metadata': json.loads(item['metadata'])}


def _project(item):
    return {**item, 'content': json.loads(item['content'])}


def _faces():
    return {k: name for k, name in FACE_NAMES.items() if k == 'default' or
            (Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts' / engine.FACES[k]).is_file()}


@router.get('')
def overview(u=Depends(current)):
    with db() as c:
        assets = allrows(c, 'SELECT * FROM project_assets WHERE author=? ORDER BY id DESC', u['id'])
        rows = allrows(c, 'SELECT * FROM video_projects WHERE author=? ORDER BY updated DESC,id DESC', u['id'])
    return {'projects': [_project(x) for x in rows], 'assets': [_asset(x) for x in assets], 'faces': _faces()}


def _inspect(path, *, audio=False, cuts=False):
    # Explicit stream mapping ignores audio cover art. Do not use an input playlist or a remote protocol.
    args = [engine._ffmpeg(), '-hide_banner', '-nostdin', '-xerror', '-protocol_whitelist', 'file',
            '-format_whitelist', engine._AUDIO_FORMATS if audio else engine._MEDIA_FORMATS,
            '-threads', '2', '-max_pixels', str(engine._MAX_PIXELS), '-i', str(path),
            '-map', '0:a:0' if audio else '0:V:0']
    if cuts:
        args += ['-t', '180', '-filter_threads', '2', '-vf',
                 r'fps=5,scale=160:90,select=gt(scene\,0.28),metadata=mode=print:file=-']
    else:
        args += ['-frames:a' if audio else '-frames:v', '1', '-abort_on', 'empty_output_stream']
    try:
        proc = subprocess.run(args + ['-f', 'null', '-'], stdin=subprocess.DEVNULL, capture_output=True,
                              creationflags=engine._NO_WINDOW, timeout=90 if cuts else 18)
    except (subprocess.TimeoutExpired, OSError):
        fail('无法在限定时间内读取媒体，请检查 FFmpeg 或压缩后重试。')
    if proc.returncode:
        fail('媒体格式与内容不符，或文件已损坏。请转成 H.264 MP4 或常用音频格式。')
    info = proc.stderr.decode('utf-8', 'replace')
    if cuts:
        return [float(x) for x in re.findall(rb'pts_time:([\d.]+)', proc.stdout)]
    match = re.search(r'^  Duration: (\d+):(\d+):([\d.]+)', info, re.M)
    duration = round(int(match[1])*3600 + int(match[2])*60 + float(match[3]), 2) if match else None
    return {'duration': duration, 'audio': bool(re.search(r'Stream #0:\d+.*: Audio:', info))}


def _metadata(path, kind, ext):
    if kind == 'image':
        try:
            with Image.open(path, formats=[{'jpg': 'JPEG', 'png': 'PNG', 'webp': 'WEBP'}[ext]]) as img:
                if img.width * img.height > engine._MAX_PIXELS or getattr(img, 'is_animated', False):
                    fail('请使用 4000 万像素以内的静态图片。')
                img.load()
                return {'width': img.width, 'height': img.height}
        except (OSError, ValueError, Image.DecompressionBombError):
            fail('图片损坏或格式不符合扩展名。')
    return _inspect(path, audio=kind == 'audio')


@router.post('/assets')
def upload(file: UploadFile, authorized: bool = Form(False), u=Depends(current)):
    if not authorized:
        fail('请确认有权上传和使用该素材。')
    name = clean((file.filename or '').replace('\\', '/').split('/')[-1], 180, True)
    ext = Path(name).suffix[1:].lower()
    if ext == 'jpeg':
        ext = 'jpg'
    kind = next((k for k, exts in EXTENSIONS.items() if ext in exts), None)
    if not kind:
        fail('请使用支持的图片、视频或音频格式。')
    if not ANALYSIS_SLOTS.acquire(False):
        fail('正在处理其他素材，请稍后再试。', 429)
    path = _path(secrets.token_hex(16) + '.' + ext)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('xb') as out:
            while chunk := file.file.read(1024**2):
                if out.tell() + len(chunk) > LIMIT:
                    fail('单个素材不能超过 40 MB。')
                out.write(chunk)
            size = out.tell()
        if not size:
            fail('不能上传空文件。')
        meta = _metadata(path, kind, ext)
        with db(True) as c:
            totals = one(c, 'SELECT count(*) n,coalesce(sum(bytes),0) used FROM project_assets WHERE author=?', u['id'])
            if totals['n'] >= 500 or totals['used'] + size > 2 * 1024**3:
                fail('个人素材库最多保存 500 项、共 2 GB，请清理闲置素材。')
            i = c.execute("""INSERT INTO project_assets(author,filename,name,kind,bytes,metadata,created)
                            VALUES(?,?,?,?,?,?,?)""", (u['id'], path.name, name, kind, size, json.dumps(meta), now())).lastrowid
            log(c, u, '上传授权素材', i)
            return _asset(_mine(c, 'project_assets', i, u['id']))
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    finally:
        ANALYSIS_SLOTS.release()


@router.get('/assets/{i}/file')
def preview(i: int, u=Depends(current)):
    with db() as c:
        path = _path(_mine(c, 'project_assets', i, u['id'])['filename'])
    if not path.is_file():
        fail('素材文件已缺失，请重新上传。', 404)
    return FileResponse(path, filename=f'asset-{i}{path.suffix}', content_disposition_type='inline')


def _ids(content):
    return {s['asset'] for s in content['scenes']} | {content.get(k) for k in
        ('logo','music','voice','anchor','intro','outro')}


@router.delete('/assets/{i}')
def delete_asset(i: int, u=Depends(current)):
    with db(True) as c:
        item = _mine(c, 'project_assets', i, u['id'])
        rows = c.execute("""SELECT content FROM video_projects WHERE author=? UNION ALL
            SELECT p.content FROM project_exports p JOIN videos v ON v.id=p.video
            WHERE p.author=? AND v.status IN ('running','waiting')""", (u['id'], u['id']))
        if any(i in _ids(json.loads(row[0])) for row in rows):
            fail('素材仍被工程或合成任务引用。请先移除引用，并等待合成结束。', 409)
        path = _path(item['filename'])
        c.execute('DELETE FROM project_assets WHERE id=?', (i,))
        log(c, u, '删除素材', i)
    try:
        path.unlink(missing_ok=True)
    except OSError:
        logging.warning('Asset %s is locked on disk after removal; cleanup required.', i)
        return {'ok': True, 'warning': '素材已移出列表，文件被占用，请联系管理员清理。'}
    try:
        import remix_render
        remix_render.invalidate(u['id'])
    except (ImportError,OSError):
        logging.warning('Remix derivative cache cleanup is pending for user %s',u['id'])
    return {'ok': True}


def _integer(x, low=1, high=2**53):
    if type(x) is not int:
        fail('请填写整数。')
    return number(x, low, high)


def _validate(c, u, body):
    if not isinstance(body, dict):
        fail('工程内容格式有误。')
    scenes = body.get('scenes')
    if not isinstance(scenes, list) or not 1 <= len(scenes) <= 24:
        fail('每个工程需要 1 至 24 个分镜。')
    content = {'face': choice(clean(body.get('face'), 16) or 'default', _faces()),
               'style': choice(clean(body.get('style'), 16) or 'green', engine.COLORS), 'scenes': []}
    for key in ('voice', 'music'):
        asset = body.get(key)
        if asset is not None:
            choice(_mine(c, 'project_assets', _integer(asset), u['id'])['kind'], ['audio'])
        content[key] = asset
    for scene in scenes:
        if not isinstance(scene, dict):
            fail('分镜内容格式有误。')
        asset = _mine(c, 'project_assets', _integer(scene.get('asset')), u['id'])
        choice(asset['kind'], ['image', 'video'])
        offset = _integer(scene.get('offset', 0), 0, 86400)
        duration = json.loads(asset['metadata']).get('duration')
        if offset and (asset['kind'] != 'video' or (duration and offset >= duration)):
            fail('分镜起点必须在视频时长以内。')
        content['scenes'].append({'asset': asset['id'], 'offset': offset,
                                  'seconds': _integer(scene.get('seconds'), 1, 180),
                                  'caption': clean(scene.get('caption'), 500)})
    if sum(s['seconds'] for s in content['scenes']) > 180 or len(_script(content)) > 6000:
        fail('工程总长不能超过 180 秒，字幕合计最多 6000 字。')
    # Remix plans carry an explicit private recipe; reject partial forged options.
    if type(body.get('remix')) is bool and body['remix']:
        import remix_plan
        content = remix_plan.validate_extra(c,u,body,content)
    elif any(k in body for k in ('anchor','intro','outro','logo')) or body.get('original') is True:
        fail('混剪配置不完整，请重新生成方案')
    return content


def _script(content):
    return '\n'.join(s['caption'] for s in content['scenes'] if s['caption'])


def _version(c, u, i, version):
    item = _mine(c, 'video_projects', i, u['id'])
    if item['version'] != _integer(version):
        fail('工程已在其他页面更新，请刷新后重新打开。', 409)
    return item


@router.post('')
def save(b: dict, u=Depends(current)):
    title = clean(b.get('title'), 100, True)
    with db(True) as c:
        content = json.dumps(_validate(c, u, b.get('content')), ensure_ascii=False)
        if b.get('id') is not None:
            i = _version(c, u, _integer(b['id']), b.get('version'))['id']
            c.execute('UPDATE video_projects SET title=?,content=?,updated=?,version=version+1 WHERE id=?',
                      (title, content, now(), i))
        else:
            if one(c, 'SELECT count(*) n FROM video_projects WHERE author=?', u['id'])['n'] >= 100:
                fail('最多保存 100 个工程，请清理旧工程。')
            i = c.execute('INSERT INTO video_projects(author,title,content,created,updated) VALUES(?,?,?,?,?)',
                          (u['id'], title, content, now(), now())).lastrowid
        log(c, u, '保存视频工程', i)
        return _project(_mine(c, 'video_projects', i, u['id']))


@router.delete('/{i}')
def remove(i: int, version: int, u=Depends(current)):
    with db(True) as c:
        _version(c, u, i, version)
        c.execute('DELETE FROM video_projects WHERE id=?', (i,))
        log(c, u, '删除视频工程', i)
    return {'ok': True}


@router.post('/exports')
def enqueue(b: dict, u=Depends(current)):
    batch = b.get('projects')
    if not isinstance(batch, list) or not 1 <= len(batch) <= 8 or not all(isinstance(p, dict) for p in batch):
        fail('请选择 1 至 8 个工程。')
    videos = []
    selected = set()
    with db(True) as c:
        queued = one(c, """SELECT count(*) n FROM project_exports p JOIN videos v ON v.id=p.video
                          WHERE v.status IN ('waiting','running')""")['n']
        if queued + len(batch) > 16:
            fail('当前合成队列繁忙，请稍后分批提交。', 429)
        for row in batch:
            item = _version(c, u, _integer(row.get('id')), row.get('version'))
            if item['id'] in selected:
                fail('同一批次不能重复选择工程。')
            selected.add(item['id'])
            if one(c, """SELECT 1 FROM project_exports p JOIN videos v ON v.id=p.video
                      WHERE p.project=? AND p.content=? AND v.title=? AND v.status IN ('waiting','running')""",
                   item['id'], item['content'], item['title']):
                fail('工程已排队，请等待合成完成。', 409)
            script = _script(json.loads(item['content']))
            video = c.execute("INSERT INTO videos(title,script,status,author,created) VALUES(?,?,'waiting',?,?)",
                              (item['title'], script, u['id'], now())).lastrowid
            c.execute('INSERT INTO project_exports(video,project,author,content,created) VALUES(?,?,?,?,?)',
                      (video, item['id'], u['id'], item['content'], now()))
            log(c, u, '工程导出', video)
            videos.append(video)
    return {'videos': videos}


@router.get('/exports')
def history(u=Depends(current)):
    with db() as c:
        return allrows(c, """SELECT v.*, p.project FROM videos v JOIN project_exports p ON v.id=p.video
                             WHERE p.author=? ORDER BY v.id DESC LIMIT 60""", u['id'])


@router.post('/exports/{i}/cancel')
def cancel(i: int, u=Depends(current)):
    with db(True) as c:
        row = c.execute("""UPDATE videos SET status='failed',error='用户已取消排队' WHERE id=?
                           AND status='waiting' AND id IN (SELECT video FROM project_exports WHERE author=?)""",
                        (i, u['id']))
        if not row.rowcount:
            fail('只能取消本人尚未开始的导出。', 409)
        log(c, u, '取消工程导出', i)
    return {'ok': True}


def tick():
    with db(True) as c:
        item = one(c, """SELECT v.*,p.content FROM project_exports p JOIN videos v ON v.id=p.video
                         WHERE v.status='waiting' ORDER BY v.id LIMIT 1""")
        if not item:
            return False
        i = item['id']
        c.execute("UPDATE videos SET status='running' WHERE id=?", (i,))
    try:
        content = json.loads(item['content'])
        scenes = content['scenes']
        with db() as c:
            records = {k:_mine(c,'project_assets',k,item['author']) for k in _ids(content) if k}
            paths = {k:str(_path(row['filename'])) for k,row in records.items()}
            metadata = {k:json.loads(row['metadata']) for k,row in records.items()}
        output = store.ROOT / 'videos' / f'{i}.mp4'
        if content.get('remix'):
            import remix_render
            remix_render.render(content,paths,item['title'],item['script'],str(output),item['author'],metadata)
        else:
            engine.render_video([paths[s['asset']] for s in scenes], str(output), item['title'], item['script'],
                                paths.get(content.get('music')), paths.get(content.get('voice')),
                                sum(s['seconds'] for s in scenes), content['style'], scenes=scenes, face=content['face'])
        error = ''
    except (ValueError, RuntimeError, TimeoutError) as exc:
        error = str(exc)[:320] or '合成失败，请检查素材。'
    except HTTPException as exc:
        error = exc.detail
    except Exception:
        logging.exception('Project export failed for video %s', i)
        error = '合成失败，请检查素材与磁盘空间。'
    with db(True) as c:
        c.execute("UPDATE videos SET status=?,error=? WHERE id=?", ('failed' if error else 'done', error, i))
    return True


def worker(stop):
    while not stop.is_set():
        try:
            if tick():
                continue
        except Exception:
            logging.exception('Project queue error')
        stop.wait(2)


TOPICS = (
    ('价格与选择', r'费用|价格|报价|多少钱|预算|性价比|贵|便宜|怎么选|对比|测评'),
    ('操作教程', r'如何|怎么|步骤|手把手|教程|方法|技巧|攻略|指南'),
    ('常见误区', r'别再|千万|踩坑|避坑|误区|不要|为什么|当心|错误'),
    ('案例复盘', r'实测|案例|真实|体验|探店|复盘|客户|前后'),
    ('活动信息', r'体验日|报名|限时|折扣|福利|优惠|直播|新品|上新'),
)


def _category(line):
    return next((label for label, regex in TOPICS if re.search(regex, line)), '其他')


def _reference(path, metadata, use_asr):
    duration = metadata.get('duration')
    cuts = []
    for t in _inspect(path, cuts=True):
        if (not duration or t < duration) and t < 180 and t - (cuts[-1] if cuts else 0) >= .4:
            cuts.append(t)
    end = min(180, duration) if duration else None
    lines = [f'视频时长 {duration or "未知"} 秒，分析前 {end or "至多 180"} 秒，检测到 {len(cuts)} 个疑似切镜点。']
    if cuts:
        lines.append('切镜时间（秒）  ' + '  /  '.join(f'{x:g}' for x in cuts[:30]) + (' …' if len(cuts) > 30 else ''))
    if end:
        lines.append(f'估计平均每镜 {end/(len(cuts)+1):.1f} 秒。渐变、快速运动和相近画面可能影响判断。')
    spoken = ''
    if use_asr:
        if not metadata.get('audio'):
            lines.append('未检测到音轨，可手动填写口播。')
        else:
            try:
                import transcript
                spoken = clean(transcript.transcribe(path), 10000)
                if not spoken:
                    lines.append('没有识别到口播，请手动填写。')
            except (RuntimeError, ValueError) as exc:
                lines.append(f'转写未完成，请手动填写口播。{str(exc)[:180]}')
            except ImportError:
                lines.append('当前未安装转写模块，请手动填写口播。')
    return lines, cuts, end, spoken


@router.post('/analyze')
def analyze(b: dict, u=Depends(current)):
    if b.get('authorized') is not True:
        fail('请确认有权分析这些参考内容。')
    product = clean(b.get('product'), 300, True)
    titles = [clean(t, 200) for t in clean(b.get('titles'), 5000).splitlines() if t.strip()]
    if len(titles) > 30:
        fail('每次最多分析 30 条账号选题。')
    text = clean(b.get('text'), 10000)
    source = b.get('asset')
    if not (source or text or titles):
        fail('请选择参考视频、粘贴口播或账号标题。')
    throttle(('reference', u['id']), 18, 60)
    report, cuts, end = [], [], None
    if source:
        with db() as c:
            item = _mine(c, 'project_assets', _integer(source), u['id'])
        choice(item['kind'], ['video'])
        if not ANALYSIS_SLOTS.acquire(False):
            fail('正在分析其他素材，请稍后再试。', 429)
        try:
            report, cuts, end, spoken = _reference(_path(item['filename']), json.loads(item['metadata']),
                                                  b.get('transcribe') is True and not text)
            text = text or spoken
        finally:
            ANALYSIS_SLOTS.release()
    groups = Counter(_category(t) for t in titles)
    if titles:
        report += [f'账号样本共 {len(titles)} 条，按标题关键词归类。',
                   '  ·  '.join(f'{name} {count} 条' for name, count in groups.most_common())]
    if text:
        sentences = [s.strip() for s in re.split(r'(?<=[。！？!?])|\n+', text) if s.strip()]
        if sentences:
            report.append(f'口播约 {len(text)} 字，分为 {len(sentences)} 句。')
            report.append('开头  ' + sentences[0][:100])
            if len(sentences) > 1:
                report.append('收尾  ' + sentences[-1][:100])
    angle = next((name for name, _ in groups.most_common() if name != '其他'), _category(text))
    if angle == '其他':
        angle = '使用场景与常见问题'
    timing = f'参考样本平均每镜 {end/(len(cuts)+1):.1f} 秒。' if end else ''
    prompt = (f'为「{product}」创作一条原创短视频。选题方向为{angle}。{timing}\n'
              '第一幕，用目标顾客会问的具体问题开场，带出实际使用场景。\n'
              '第二幕，实拍产品或服务的一处细节，并给出可核实的判断方法。\n'
              '第三幕，说明适用范围和限制，邀请观众提出需求。\n'
              '请给出标题、各幕秒数、镜头和口播。缺少依据的价格、案例与效果请标成待核实。')
    with db(True) as c:
        log(c, u, '分析授权参考内容', source or '文字')
    return {'report': '\n'.join(report), 'cuts': cuts, 'text': text, 'prompt': prompt}
