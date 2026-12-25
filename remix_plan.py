"""Private semantic retrieval and duration-aware storyboard assembly."""
from collections import Counter
import json
import math
import random
import re

from projects import _integer, _mine
from store import choice, clean, fail

MODES = ('semantic','product','template','beat','presenter','avatar','custom')
OPTIONS = {
    'mode': MODES,
    'transition': ('cut','fade','flash'),
    'subtitle': ('box','outline','accent','none'),
    'matching': ('smart','order','random'),
    'template': ('story','qa','show'),
}
ALIASES = (
    ('scene', r'场景|现场|门店|入店|店铺|到店|车间|厂房|环境|产线|生产|探店|空间'),
    ('person', r'真人|出镜|人物|主讲|咨询|团队|同事|店员|讲解|员工|老板|工程师|介绍'),
    ('product', r'细节|做工|包装|产品|商品|使用|实物|样品|型号|材质|外观|实拍|新款|对比|展示'),
    ('brand', r'品牌|商标|地址|联系我们|关注|预约|留言|私信|咨询|评论区'),
    ('coffee', r'咖啡|挂耳|意式|手冲|拿铁|烘焙|豆子|美式'),
    ('food', r'餐饮|美味|口感|食材|品尝|试吃|招牌菜|美食|点单'),
    ('construction', r'施工|建材|装修|验收|工地|设计师|家装|施工队|安装'),
    ('manufacturing', r'制造|机床|工艺|制造商|机械|车床|配件|加工|生产线|设备|零件'),
)


def options(body):
    out = {k: choice(clean(body.get(k,opts[0]),20),opts) for k,opts in OPTIONS.items()}
    out.update(seconds=_integer(body.get('seconds',3),1,15),repeat=_integer(body.get('repeat',0),0,24),
               original=body.get('original',False),remix=True)
    if type(out['original']) is not bool:
        fail('保留原声设置有误')
    for k in ('music','voice','intro','outro','logo','anchor'):
        out[k] = _integer(body[k]) if body.get(k) is not None else None
    if out['mode']=='beat' and not out['music']:
        fail('音乐卡点需选择已有授权的背景音乐')
    if out['music'] and out['music']==out['voice']:
        fail('旁白与背景音乐请选择不同的音频')
    return out


def validate_extra(c,u,body,out):
    """Run after the ordinary private project and timeline validation."""
    extras = options(body)
    for k in ('logo','anchor','intro','outro'):
        if extras.get(k):
            row = _mine(c,'project_assets',extras[k],u['id'])
            choice(row['kind'],['image'] if k=='logo' else ['video'] if k=='anchor' else ['image','video'])
            if k=='anchor' and not json.loads(row['metadata']).get('audio'):
                fail('口播视频需含有音轨')
    if extras['mode'] in ('presenter','avatar') and not extras['anchor']:
        fail('请选择已有声音的授权口播视频')
    if extras['anchor'] and extras['voice']:
        fail('保留口播原音时不能叠加另一条旁白')
    if extras['repeat'] and max(Counter(s['asset'] for s in out['scenes']).values()) > extras['repeat']:
        fail('素材使用次数超出限制，请换用其他素材或调整重复上限')
    for scene, item in zip(out['scenes'],body['scenes']):
        scene['reason'] = clean(item.get('reason'),150)
        kind = _mine(c,'project_assets',scene['asset'],u['id'])['kind']
        meta = json.loads(_mine(c,'project_assets',scene['asset'],u['id'])['metadata'])
        scene['has_audio'] = kind == 'video' and meta.get('audio') is True
    if extras['original'] and not any(s['has_audio'] for s in out['scenes']):
        fail('保留原声至少需要一幕带音轨的本机视频')
    if extras['anchor'] and not _mine(c,'project_assets',extras['anchor'],u['id']):
        fail('口播素材不可用')
    out.update(extras)
    out['seconds'] = sum(s['seconds'] for s in out['scenes'])
    return out


def _refs(b,lib):
    opts = options(b)
    opts['style'] = choice(clean(b.get('style','green'),16),('green','blue','orange','dark'))
    opts['face'] = 'default'
    for key in ('music','voice','intro','outro','logo','anchor'):
        ref = opts[key]
        if ref is None:
            continue
        types = ('audio',) if key in ('music','voice') else ('image',) if key=='logo' else ('image','video')
        if lib[ref]['kind'] not in types:
            fail('片头片尾需选择图片或视频，标志需为图片，音乐和旁白需为音频')
    if opts['anchor'] and opts['mode'] not in ('presenter','avatar'):
        opts['anchor'] = None
    return opts


def _parts(script,options,source_seconds):
    target = options['seconds']
    count = 0
    if source_seconds:
        if not 1 <= source_seconds <= 180:
            fail('请先将口播视频或旁白调整到 1–180 秒')
        count = min(24,max(1,round(source_seconds/target)))
    if options['mode']=='custom':
        parts = [p.strip() for p in script.splitlines() if p.strip()]
    else:
        sentences = [s.strip() for s in re.split(r'(?<=[。？！!?；;])|\n+',script) if s.strip()]
        # Keep all copy, including punctuation, when merging a long brief.
        count = count or max(len(sentences),math.ceil(len(script)/max(15,target*6)))
        count = min(count,24,180//target)
        if not source_seconds:
            count = max(count,3 if options['mode']=='template' else 2 if options['intro'] and options['outro'] else 1)
        plain = ''.join(sentences)
        count = min(count,len(plain))
        points = [0]+[m.end() for m in re.finditer(r'[，。！？；：、,.!?;\s]',plain)]
        parts, start = [],0
        for idx in range(count-1):
            n = count-idx
            length = (len(plain)-start)/n
            cut = start + max(1,round(length))
            boundaries = [x for x in points if start < x <= len(plain)-(n-1)
                          and abs(x-cut) <= length*.55]
            if boundaries:
                cut = min(boundaries,key=lambda t:abs(t-cut))
            parts.append(plain[start:cut])
            start = cut
        parts.append(plain[start:])
    if not 1<=len(parts)<=24 or max(map(len,parts))>500:
        fail('请分段制作。每条最多 24 幕，每幕不超过 500 字')
    if options['intro'] and options['outro'] and len(parts)<2:
        fail('同时指定片头片尾时请至少安排两幕')
    durations = [target]*len(parts)
    if source_seconds:
        total = math.ceil(source_seconds)
        if len(parts)>total:
            fail('旁白过短，每幕至少需要 1 秒')
        # Assign integral project lengths by cumulative share without rounding drift.
        weights = [len(p) for p in parts]
        cursor = 0
        for i in range(len(parts)):
            end = i+1+round((total-len(parts))*sum(weights[:i+1])/sum(weights))
            durations[i] = end-cursor
            cursor = end
    if sum(durations)>180:
        fail('成片最长 180 秒，请缩短分镜时长')
    return list(zip(parts,durations))


def _terms(text):
    text=text.lower()
    keys = set(re.findall(r'[a-z0-9]{2,24}',text))
    for section in re.findall(r'[\u3400-\u9fff]+',text):
        keys.update(section[i:i+2] for i in range(len(section)-1))
    groups = {group for group,pattern in ALIASES if re.search(pattern,text)}
    return keys,groups


def _evidence(a):
    m = a['analysis']
    terms, groups = _terms(' '.join([a['name'], *m['tags'], m['ocr'], m['transcript']]))
    groups.add(m['category'])
    return terms,groups


def _goal(opts,i,count):
    if opts['mode']=='product':
        return 'product'
    if opts['mode']=='template':
        order = {'story':('scene','product','brand'),'show':('product','scene','product'),
                 'qa':('person','product','person')}[opts['template']]
        return order[0 if i==0 else 2 if i==count-1 else 1]
    if opts['anchor']:
        return 'product'
    return ''


def _best(opts, choices, i, count, caption, used, prev, alt, version=0):
    keys, groups = _terms(caption)
    goal = _goal(opts,i,count)
    ranked = []
    for j,a in enumerate(choices):
        m = a['analysis']
        if not m['usable'] or opts['repeat'] and used[a['id']]>=opts['repeat']:
            continue
        words,features = _evidence(a)
        direct = keys & words
        related = groups & features
        score = min(6,len(direct))*9 + min(3,len(related))*6 + m['quality']*.12
        reason = '画面质量与多样性'
        if related:
            reason = '场景或产品主题相近'
        if direct:
            reason = '标签或文本匹配「'+sorted(direct)[0]+'」'
        if goal in features:
            score += 34
            reason = '符合模板的镜头类型' if opts['mode']=='template' else '产品展示'
        if m['category']=='reference':
            score -= 40
        if opts['matching']=='order':
            score = 1000 - (j-i-version)%len(choices)
            reason = '按素材顺序'
        elif opts['matching']=='random':
            score = random.random()*40
            reason = '打散素材顺序'
        elif version:
            score += 24 if (j-i-version)%len(choices)==0 else 0
        score -= used[a['id']]*12 + (35 if a['id']==prev else 0)
        if a['id']==alt:
            score -= 1000
        ranked.append((score, a['id'], a, reason))
    if not ranked:
        fail('可用素材不足，请补充画面或提高重复上限')
    _,_,asset,reason = max(ranked,key=lambda x:x[:2])
    return asset,reason


def _offset(a,seconds,take):
    if a['kind']!='video':
        return 0
    duration=a['metadata'].get('duration') or 0
    last = max(0,math.floor(duration-seconds))
    cuts = [0,*sorted(set(math.ceil(t) for t in a['analysis']['cuts'] if 0<t<=last))]
    if len(cuts)>1:
        return cuts[take%len(cuts)]
    return (take*seconds)%(last+1)


def _scene(a,caption,seconds,reason,take,point=None):
    return dict(asset=a['id'],caption=caption,seconds=seconds,reason=reason,
                offset=point if point is not None else _offset(a,seconds,take))


def _usable(choices):
    filtered = [a for a in choices if a['analysis']['usable']]
    if not filtered:
        fail('请至少选择一项可用图片或视频')
    return filtered


def build(b,choices,lib):
    opts = _refs(b,lib)
    choices = _usable(choices)
    title = clean(b.get('title'),100,True)
    script = clean(b.get('script'),6000,True)
    count = _integer(b.get('count',1),1,8)
    notes = []
    if opts['mode'] in ('presenter','avatar'):
        clips = [a for a in choices if a['kind']=='video' and a['metadata'].get('audio')]
        if not clips:
            fail('请选择已获授权、带原声音轨的完整口播视频')
        if opts['anchor'] and not any(a['id']==opts['anchor'] for a in clips):
            fail('指定的口播视频不在所选有声视频中')
        opts['anchor'] = opts['anchor'] or clips[0]['id']
        if opts['voice']:
            fail('口播混剪会沿用首段有声视频原音，请取消另配的旁白')
        opts['original'] = True
        notes.append('沿用「'+lib[opts['anchor']]['name']+'」整段原音，插入产品画面时保持口播连续，请确认脚本与原声一致。')
    if opts['mode']=='beat' and not lib[opts['music']]['analysis']['beats']:
        fail('所选音频未检测到明显节奏，请选择其他音频或改用普通混剪')
    audio = opts['anchor'] or opts['voice']
    length = lib[audio]['metadata'].get('duration') if audio else None
    if audio and not length:
        fail('无法获取录音时长，请更换音轨')
    parts = _parts(script,opts,length)
    if any(len(p)>seconds*9 for p,seconds in parts):
        notes.append('部分字幕较密，请适当延长镜头或精简文字。')
    if any(a['analysis']['duplicate_of'] for a in choices):
        notes.append('存在相同文件，建议检查重复素材。')
    if any(a['analysis']['quality']<35 for a in choices):
        notes.append('部分素材画质评分较低，提交前请核对清晰度与明暗。')
    if opts['mode']=='beat':
        notes.append('实际切点会向附近音量起伏对齐，片长保持不变。')
    if not audio and not opts['music'] and not opts['original']:
        notes.append('未选择声音，成片将静音。')
    if opts['mode']=='beat':
        rhythm=lib[opts['music']]['analysis']['beats']
        targetbeats=[]
        for point in range(opts['seconds'],sum(seconds for _,seconds in parts),opts['seconds']):
            nearest=min(rhythm,key=lambda t:abs(t-point),default=None)
            if nearest is not None and abs(nearest-point)<=min(1.0,opts['seconds']*.3):
                targetbeats.append(nearest)
        if targetbeats and len(parts)>1:
            starts=[0]
            cursor=0
            for _,span in parts[:-1]:
                cursor+=span
                nearest=min(targetbeats,key=lambda t:abs(t-cursor))
                if abs(nearest-cursor)<=min(1.0,opts['seconds']*.3) and nearest-starts[-1]>=1:
                    starts.append(nearest)
                else:
                    starts.append(cursor)
            starts.append(sum(span for _,span in parts))
            parts=[(part,starts[i+1]-starts[i]) for i,(part,_) in enumerate(parts)]
            if any(span<1 for _,span in parts):
                notes.append('节奏点过密，保持部分镜头原时长')
    plans=[]
    for variant in range(count):
        used = Counter()
        scenes=[]
        for index,(caption,seconds) in enumerate(parts):
            first,last = index==0,index==len(parts)-1
            forced = (first and opts['intro']) or (last and opts['outro'])
            point = None
            if forced:
                a, reason = lib[forced], '固定片头' if first else '固定片尾'
            elif opts['anchor'] and (first or last or index%3==0 or len(choices)==1):
                a, reason = lib[opts['anchor']], '口播出镜'
            else:
                candidates = [a for a in choices if a['id']!=opts['anchor']] or choices
                alt = plans[-1]['content']['scenes'][index]['asset'] if variant else 0
                a, reason = _best(opts,candidates,index,len(parts),caption,used,scenes[-1]['asset'] if scenes else 0,alt,variant)
            if opts['repeat'] and used[a['id']]>=opts['repeat']:
                fail('指定的片头、片尾或口播镜头超过重复上限，请增加可用次数')
            if a['id']==opts['anchor']:
                point = sum(s['seconds'] for s in scenes)
            scenes.append(_scene(a,caption,seconds,reason,used[a['id']]+variant,point))
            used[a['id']]+=1
        suffix = f' · {variant+1}' if count>1 else ''
        plans.append(dict(title=title[:100-len(suffix)]+suffix,content=dict(opts,scenes=scenes,seconds=sum(s['seconds'] for s in scenes))))
    if count>1:
        sequences = {tuple((s['asset'],s['offset']) for s in p['content']['scenes']) for p in plans}
        if len(sequences)<count:
            notes.append('候选镜头有限，部分版本画面相同。可补充素材后重新匹配。')
    return {'plans':plans,'notes':notes}


def replace(opts,index,choices,lib):
    scenes=opts['scenes']
    old=scenes[index]
    others=Counter(s['asset'] for n,s in enumerate(scenes) if n!=index)
    choices = _usable(choices)
    prev=scenes[index-1]['asset'] if index else None
    a,reason=_best(opts,choices,index,len(scenes),old['caption'],others,prev,old['asset'])
    point = sum(s['seconds'] for s in scenes[:index]) if a['id']==opts['anchor'] else None
    scene=_scene(a,old['caption'],old['seconds'],reason,others[a['id']],point)
    if scene['asset']==old['asset'] and scene['offset']==old['offset']:
        duration = a['metadata'].get('duration') or 0
        if a['kind']!='video' or point is not None or duration<old['seconds']+1:
            fail('没有另一段可匹配画面，请增加素材或调整重复限制')
        scene['offset']=(old['offset']+old['seconds'])%(math.floor(duration-old['seconds'])+1)
    return scene
