"""Explicitly configured, user-confirmed digital human service adapters.

Only the selected media, scripted speech and a reusable voice id leave the console.
Provider URLs are fixed or administrator-configured. OSS transfers never carry the API key.
"""
import base64
import math
import os
import re
import secrets
import time
from pathlib import Path
from urllib.parse import urlsplit
import httpx
import presenter_media as media
import presenter_oss as oss
import store

DASH='https://dashscope.aliyuncs.com/api/v1'
TTS='/services/aigc/multimodal-generation/generation'
ENROLL='/services/audio/tts/customization'
COSY='/services/audio/tts/SpeechSynthesizer'
PERSONAL='cosyvoice-v3.5-flash'
SYNTH='/services/aigc/image2video/video-synthesis'
PRESETS=[dict(id=i,name=n) for i,n in [('Cherry','芊悦 · 女声'),('Ethan','晨煦 · 男声'),
        ('Serena','苏瑶 · 女声'),('Chelsie','千雪 · 女声'),('Ryan','甜茶 · 男声'),('Vivian','十三 · 女声')]]
ID=re.compile('[A-Za-z0-9_-]{1,128}')
VOICE_ID=re.compile(r'[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}')


class Uncertain(Exception):
    """A paid action may have been accepted. Operator reconciliation is required."""


def _voice_path(ident):
    if not isinstance(ident,str) or not re.fullmatch('[0-9a-f]{32}',ident):
        raise Uncertain
    return store.ROOT/'presenter-temp'/(ident+'.wav')


def discard_voice(remote):
    if not isinstance(remote,str) or not remote.startswith('localv_'):
        return False
    try:path=_voice_path(remote[7:])
    except Uncertain:return False
    path.unlink(missing_ok=True)
    try:path.parent.rmdir()
    except OSError:pass
    return True


def cleanup_voice(max_age=86400):
    folder=store.ROOT/'presenter-temp'
    try:paths=folder.glob('[0-9a-f]'*32+'.wav')
    except OSError:return 0
    removed=0
    for path in paths:
        try:
            if path.is_file() and time.time()-path.stat().st_mtime>max_age:
                path.unlink();removed+=1
        except OSError:pass
    try:folder.rmdir()
    except OSError:pass
    return removed


def config():
    backend=os.getenv('PRESENTER_PROVIDER','bailian').strip().lower()
    if backend=='selfhost':
        host=os.getenv('PRESENTER_GPU_URL','').strip().rstrip('/')
        key=os.getenv('JW_GPU_KEY','').strip()
        u=urlsplit(host)
        if u.scheme=='https' and u.hostname and not (u.username or u.password or u.fragment or u.query) and len(key)>=32:
            return backend,host,key
    elif backend=='bailian':
        key=os.getenv('PRESENTER_BAILIAN_KEY','').strip()
        workspace=os.getenv('PRESENTER_WORKSPACE','').strip()
        if key and (not workspace or re.fullmatch('[a-zA-Z0-9-]{1,63}',workspace)):
            return backend,('https://'+workspace+'.cn-beijing.maas.aliyuncs.com/api/v1' if workspace else DASH),key
    return 'off','',''


def pricing(model,seconds,script='',resolution='480P'):
    # Round up to whole seconds and whole fen to err on the side of a lower spend.
    rate=8 if model=='video' else 0 if model=='voice' else 90 if resolution=='720P' else 50
    return math.ceil(seconds)*rate+math.ceil(len(script)*2*80/10000)


def estimate_seconds(script):
    return max(3,math.ceil(len(re.sub(r'\s','',script))/4))


def validate_length(kind,duration):
    if kind=='image' and duration>=20:raise ValueError('照片驱动音频必须短于 20 秒，请缩短文稿或使用视频母版')
    if not 2<duration<=119:raise ValueError('驱动音频需超过 2 秒、最长 119 秒')


def _oss(url):
    if not isinstance(url,str):raise ValueError('平台缺少素材地址')
    u=urlsplit(url)
    if u.scheme not in ('https','http') or not u.hostname or u.port not in (None,443) or u.username or u.password or not u.hostname.endswith('.aliyuncs.com'):
        raise ValueError('平台素材地址未通过域名校验')
    return u._replace(scheme='https').geturl()


def _save(client,url,dest,headers=None,limit=100*media.MB):
    with client.stream('GET',url,headers=headers or {}) as r:
        r.raise_for_status()
        with dest.open('xb') as out:
            for chunk in r.iter_bytes(1024**2):
                if out.tell()+len(chunk)>limit:raise ValueError('服务商结果超过文件大小上限')
                out.write(chunk)
            if not out.tell():raise ValueError('服务商未返回文件内容')


def _request(client,method,url,auth,**kwargs):
    with client.stream(method,url,headers=auth,**kwargs) as res:
        if 400<=res.status_code<500 and res.status_code not in (408,429):
            raise ValueError(f'服务拒绝请求（HTTP {res.status_code}），请核对地域、权限与素材规格')
        res.raise_for_status()
        body=bytearray()
        for chunk in res.iter_bytes(32768):
            body.extend(chunk)
            if len(body)>512*1024:raise RuntimeError('服务回执过大')
        import json
        obj=json.loads(body)
        if not isinstance(obj,dict):raise RuntimeError('服务回执无效')
        if obj.get('code'):
            code=str(obj['code'])
            raise ValueError('服务商返回错误 '+(code if re.fullmatch(r'[\w.]{1,65}',code) else '，请查控制台'))
        return obj


def _paid(client,url,auth,body,required):
    try:
        result=_request(client,'POST',url,auth,json=body)
        for k in required:result=result[k]
        if not isinstance(result,str) or not result:raise KeyError
        return result
    except ValueError as exc:
        import json
        if type(exc) is ValueError and not isinstance(exc,json.JSONDecodeError):raise
        raise Uncertain from None
    except (OSError,httpx.HTTPError,KeyError,TypeError,RuntimeError):
        raise Uncertain from None


def _policy(client,auth,model):
    return _request(client,'GET',DASH+'/uploads',{**auth,'Content-Type':'application/json'},params={'action':'getPolicy','model':model})['data']


def _upload(client,auth,model,path):
    policy=_policy(client,auth,model)
    name=secrets.token_hex(16)+path.suffix
    key=policy['upload_dir'].rstrip('/')+'/'+name
    params={'OSSAccessKeyId':policy['oss_access_key_id'],'Signature':policy['signature'],'policy':policy['policy'],
            'x-oss-object-acl':policy['x_oss_object_acl'],'x-oss-forbid-overwrite':policy['x_oss_forbid_overwrite'],
            'key':key,'success_action_status':'200'}
    with path.open('rb') as src:
        res=client.post(_oss(policy['upload_host']),data=params,files={'file':(name,src)})
        res.raise_for_status()
    return 'oss://'+key


def _auth(key):
    return {'Authorization':'Bearer '+key}


def _endpoint_label(host):
    """Return a non-secret endpoint label for diagnostics and audit logs."""
    if not isinstance(host, str) or not host:
        return ''
    try:
        u=urlsplit(host)
    except ValueError:
        return ''
    if u.scheme not in ('http','https') or not u.hostname:
        return ''
    return u.hostname.lower() + (u.path.rstrip('/') if u.path not in ('','/') else '')


def diagnostics():
    """Describe local configuration without returning a credential or secret value."""
    name,host,key=config()
    return {
        'provider': name,
        'configured': name!='off',
        'endpoint': _endpoint_label(host),
        'workspace': os.getenv('PRESENTER_WORKSPACE','').strip() if name=='bailian' else '',
        'storage': 'private_oss' if name=='bailian' and oss.enabled() else ('trial' if name=='bailian' else ''),
        'key_present': bool(key),
    }


def check_connection():
    """Run the read-only provider check and return a redacted result for CLI use."""
    report=diagnostics()
    if not report['configured']:
        return {**report,'ready':False,'message':'未配置数字人服务。请在本机运行「配置数字人.cmd」'}
    try:
        ready,message=connection()
    except Exception:
        return {**report,'ready':False,'message':'连接检查失败，请核对地域、权限、额度和存储配置'}
    return {**report,'ready':bool(ready),'message':str(message)[:240]}


def connection():
    name,host,key=config()
    if name=='off':return False,'未配置服务。可在工作台目录运行「配置数字人.cmd」'
    with httpx.Client(timeout=35,trust_env=False,follow_redirects=False) as client:
        if name=='selfhost':
            ready=_request(client,'GET',host+'/health',_auth(key)).get('ready') is True
            return ready,'口型服务就绪' if ready else '模型尚未就绪'
        if oss.enabled():
            oss.validate()
            return True,'私有 OSS 配置本地检查通过，需在实际提交时核验平台和存储权限'
        policy=_policy(client,_auth(key),'videoretalk')
        _oss(policy['upload_host'])
        return True,'北京区临时存储鉴权成功，未上传素材、未验证付费模型权限'


def submit(job,assets,voice,folder,guard,save_voice):
    name,host,key=config()
    auth=_auth(key)
    private = name=='bailian' and oss.enabled()
    if private:oss.validate()
    voice_only=job['options'].get('layout')=='voice'
    shape='image' if voice_only else job['media']
    wav=folder/'drive.wav'
    model='videoretalk' if shape=='video' else 'wan2.2-s2v'
    with httpx.Client(timeout=httpx.Timeout(150,connect=12),trust_env=False,follow_redirects=False) as client:
        if job['mode']=='drive':
            seconds=media.audio(assets['audio'],wav)
        else:
            if name!='bailian':raise ValueError('当前服务只支持完整录音驱动')
            personal=voice['kind']=='personal'
            remote=voice['voice_id']
            if personal and not remote:
                reference=folder/'sample.wav'
                media.audio(assets['reference'],reference)
                guard('正在创建本人授权音色',12)
                data={'model':'voice-enrollment','input':{'action':'create_voice','prefix':'jwvoice',
                      'target_model':PERSONAL,'audio':'data:audio/wav;base64,'+base64.b64encode(reference.read_bytes()).decode()}}
                remote=_paid(client,host+ENROLL,auth,data,('output','voice_id'))
                if not VOICE_ID.fullmatch(remote):raise Uncertain
                save_voice(remote)
            if personal:
                import time
                for _ in range(30):
                    guard('核对定制音色状态',18)
                    r=_request(client,'POST',host+ENROLL,auth,json={'model':'voice-enrollment',
                           'input':{'action':'query_voice','voice_id':remote}})
                    if r['output']['status']=='OK':break
                    if r['output']['status']!='DEPLOYING':raise ValueError('音色尚不可用，请检查服务商控制台')
                    time.sleep(2)
                else:raise ValueError('音色准备超时，请稍后重试')
            guard('正在处理口播文案和授权音色',23)
            payload={'model':PERSONAL if personal else 'qwen3-tts-flash','input':{'text':job['script'],'voice':remote}}
            payload['input'].update({'format':'wav','sample_rate':24000} if personal else {'language_type':'Chinese'})
            src=_paid(client,host+(COSY if personal else TTS),auth,payload,('output','audio','url'))
            _save(client,_oss(src),folder/'speech.wav',limit=30*media.MB)
            seconds=media.audio(folder/'speech.wav',wav)
        if name=='bailian':
            validate_length(shape,seconds)
            price=pricing('voice' if voice_only else shape,seconds,
                           job['script'] if job['mode']=='render' else '',job['options']['photo_resolution'])
            if price>job['budget']:
                raise ValueError(f'按实际录音估算 ¥{price/100:.2f} 超出预算，未提交视频。已完成的语音环节可能计费')
        if voice_only:
            ident=secrets.token_hex(16)
            durable=_voice_path(ident)
            durable.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
            import shutil
            try:
                shutil.copyfile(wav,durable)
                guard('语音已生成，正在准备产品画面',60)
            except BaseException:
                discard_voice('localv_'+ident)
                raise
            return 'localv_'+ident,price
        guard('准备形象素材',30)
        face=media.prepare_face(assets['face'],shape,seconds,folder)
        guard('上传已授权素材',35)
        if name=='selfhost':
            with face.open('rb') as f,wav.open('rb') as a:
                try:
                    ref=_request(client,'POST',host+'/renders',auth,data={'client_id':job['request_id'],'expires':str(job['expires'])},
                                 files={'face':(face.name,f),'audio':(wav.name,a)})['job_id']
                except (KeyError,httpx.HTTPError):raise Uncertain from None
            price=0
        elif name=='bailian':
            def upload(path):
                if private:return oss.upload(path,expires=job['expires'])
                return _upload(client,auth,model,path)
            inp={('video_url' if shape=='video' else 'image_url'):upload(face)}
            guard('上传驱动录音',40)
            inp['audio_url']=upload(wav)
            guard('提交口型生成任务',45)
            params={'video_extension':True} if shape=='video' else {'resolution':job['options']['photo_resolution']}
            headers={**auth,'X-DashScope-Async':'enable'}
            if not private:headers['X-DashScope-OssResourceResolve']='enable'
            ref=_paid(client,host+SYNTH,headers,
                      dict(model=model,input=inp,parameters=params),('output','task_id'))
        else:raise ValueError('数字人服务未配置')
        if not isinstance(ref,str) or not ID.fullmatch(ref):raise Uncertain
        return ref,price


def poll(job,path):
    name,host,key=config()
    auth=_auth(key)
    ref=job['remote']
    if ref.startswith('localv_'):
        ident=ref[7:]
        source=_voice_path(ident)
        if not source.is_file():raise Uncertain
        import shutil
        shutil.copyfile(source,path)
        discard_voice(ref)
        return True
    if not ID.fullmatch(ref):raise Uncertain
    with httpx.Client(timeout=httpx.Timeout(120,connect=10),trust_env=False,follow_redirects=False) as client:
        if name=='selfhost':
            endpoint=host+'/renders/'+ref
            result=_request(client,'GET',endpoint,auth)
            if result['job_id']!=ref:raise Uncertain
            state=result['state']
            if state in ('queued','rendering'):return False
            if state=='failed':raise ValueError('自建口型渲染失败，请核对服务日志和人物素材')
            if state!='done':raise Uncertain
            _save(client,endpoint+'/file',path,auth)
        elif name=='bailian':
            result=_request(client,'GET',host+'/tasks/'+ref,auth)['output']
            if result['task_id']!=ref:raise Uncertain
            state=result['task_status']
            if state in ('PENDING','RUNNING'):return False
            if state in ('FAILED','CANCELED'):
                code=result.get('code','')
                raise ValueError('视频生成失败或被取消，请核对平台任务 '+ref+(' · '+code if isinstance(code,str) and re.fullmatch(r'[\w.]{1,65}',code) else ''))
            if state!='SUCCEEDED':raise Uncertain
            url=result.get('video_url') or result['results']['video_url']
            _save(client,_oss(url),path)
        else:raise Uncertain
    return True
