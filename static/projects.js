const kinds = {image:'图片', video:'视频', audio:'音频'}
const states = {waiting:'等待合成', running:'正在合成', done:'合成完成', failed:'未完成'}
const colors = {green:'青绿', blue:'蔚蓝', orange:'暖橙', dark:'荧光黄'}
const path = id => `/api/projects/assets/${Number(id)}/file`
const movie = id => `/api/video/${Number(id)}/file`
const span = scenes => scenes.reduce((n, s) => n + (Number(s.seconds) || 0), 0)
const blank = () => ({title:'', content:{style:'green', face:'default', voice:null, music:null, scenes:[]}})

export async function projects(root, {api, esc, icons, icon, fmt, toast, go, params={}}) {
  const $ = selector => root.querySelector(selector)
  const call = (suffix='', body, method='POST') => api('/projects'+suffix, {method, body})
  const option = (id, label, value) => `<option value="${esc(id)}" ${id===value?'selected':''}>${esc(label)}</option>`
  const button = (action, label, glyph, id='', cls='btn sm') =>
    `<button type="button" class="${cls}" data-paction="${action}" data-id="${id}">${glyph ? icon(glyph):''}${label}</button>`
  const [data, recent] = await Promise.all([api('/projects'),api('/projects/exports')])
  let {assets, projects:library, faces} = data
  let draft = blank(), history = recent, dirty = false, closed = false, timer, pending = false, polling = false
  let picked = new Set(), incoming = params.bundle
  const asset = id => assets.find(a => a.id === id)
  const clip = (a, controls=false) => {
    const url = path(a.id)
    if (a.kind === 'image') return `<img src="${url}" loading="lazy" alt="${esc(a.name)}">`
    if (a.kind === 'video') return `<video src="${url}" playsinline preload="metadata" ${controls?'controls':'muted'}></video>`
    return controls ? `<audio controls src="${url}"></audio>` : icon('audio-lines')
  }
  const tabs = {edit:'剪辑工程', shelf:'我的工程', analyze:'对标分析', jobs:'导出记录'}
  root.className = 'prj stack'
  root.innerHTML = `<div class="row between"><div class="row">${Object.entries(tabs).map(([k,v])=>
    `<button class="btn" data-tab="${k}">${v}</button>`).join('')}</div>
    ${button('studio','快速合成','clapperboard','','s-link')}</div>
    <section class="workspace" data-panel="edit">
      <div class="card pad stack">
        <div class="row between"><h3>分镜时间轴</h3><span id="prj-count" class="tag"></span></div>
        <div id="prj-incoming" class="notice-box" hidden>已带入快速合成草稿。确认下方素材授权后导入图片、视频和已上传的音轨。系统配音不随工程保存。
        ${button('import','导入草稿','import')}</div>
        <div class="stack" id="prj-form"></div>
        <div class="row">${button('save','保存工程','save','','btn primary')}${button('single','保存并导出','film','','btn')}
          ${button('copy','另存为','copy','','s-link')}${button('new','新建','plus','','s-link')}</div>
        <p id="prj-changes" class="hint"></p>
      </div>
      <div class="stack">
        <div class="card pad stack">
          <div class="row between"><h3>个人素材库</h3><span class="muted" id="prj-space"></span></div>
          <label class="row hint"><input type="checkbox" id="prj-authorized">我有权上传和使用这些素材</label>
          <input type="file" id="prj-input" hidden multiple accept=".jpg,.jpeg,.png,.webp,.mp4,.mov,.mkv,.webm,.m4v,.avi,.mp3,.wav,.m4a,.aac,.ogg">
          ${button('pick','上传素材','upload','','btn')}
          <p class="hint">图片、视频或音频，每个文件 ≤ 40 MB。原片声音默认静音，可另选旁白与配乐。</p>
          <input type="search" placeholder="搜索文件名" aria-label="搜索素材" id="prj-search">
          <div class="prj-assets" id="prj-assets"></div>
        </div>
      </div>
    </section>
    <section class="card pad stack" data-panel="shelf" hidden>
      <div class="row between"><h3>我的工程</h3>${button('batch','批量导出','layers','','btn primary')}</div>
      <p class="hint">每次最多选择 8 个工程。排队后仍可继续编辑，导出使用提交时的版本。</p>
      <div id="prj-library"></div>
    </section>
    <section class="grid2" data-panel="analyze" hidden>
      <div class="card pad stack">
        <h3>拆解参考作品</h3>
        <label class="field">要推广的产品与受众<input id="prj-product" maxlength="300" placeholder="例如，面向手冲新手的咖啡体验课"></label>
        <label class="field">参考视频<select id="prj-reference"></select></label>
        <p class="hint">先在剪辑工程上传授权视频。分析前 180 秒的镜头变化，也可只输入以下文字。</p>
        <label class="field">参考口播<textarea id="prj-text" maxlength="10000" placeholder="可粘贴口播或转写文本"></textarea></label>
        <label class="row hint"><input type="checkbox" id="prj-asr">口播留空时，使用本机离线中文模型识别音轨，最长 15 分钟。</label>
        <label class="field">同账号作品标题<textarea id="prj-titles" maxlength="5000" placeholder="每行一个标题，最多 30 条"></textarea></label>
        <label class="row hint"><input type="checkbox" id="prj-consent">我有权分析所选视频和文本</label>
        ${button('analyze','分析参考内容','scan-line','','btn primary')}
      </div>
      <div class="card pad stack">
        <h3>镜头节奏与账号选题</h3>
        <p class="notice-box" id="prj-report">分析后可查看疑似切镜点、口播首尾和标题分类。仅供策划参考。</p>
        <label class="field">原创策划要求<textarea rows="10" id="prj-prompt" maxlength="10000" placeholder="分析结果会在这里生成可编辑的创作要求"></textarea></label>
        <div class="row">${button('create','转到 AI 内容创作','arrow-right','','btn primary')}${button('draft','保存为文稿','save','','btn')}</div>
      </div>
    </section>
    <section class="card pad stack" data-panel="jobs" hidden>
      <div class="row between"><h3>最近导出</h3>${button('refresh','刷新','refresh-cw')}</div>
      <div id="prj-history"></div>
    </section>
    <dialog class="prj-dialog"><div class="row between"><h3></h3>${button('close','关闭','x','','s-link')}</div><div class="prj-media"></div></dialog>
    <div id="prj-busy" class="notice-box" role="status" hidden></div>`
  function show(tab) {
    root.querySelectorAll('[data-panel]').forEach(p=>p.hidden=p.dataset.panel!==tab)
    root.querySelectorAll('[data-tab]').forEach(b=>b.classList.toggle('primary',b.dataset.tab===tab))
    if(tab==='jobs') schedule(0)
    if(tab==='edit' && incoming) $('#prj-incoming').hidden=false
    icons()
  }
  function mark(changed=true) {
    dirty = changed
    const list = draft.content.scenes
    $('#prj-count').textContent = `${list.length} / 24 幕 · ${span(list)} 秒`
    $('#prj-changes').textContent = dirty?'尚未保存，离开页面前请保存工程。':
      draft.id?`已保存 · 版本 ${draft.version} · ${fmt(draft.updated)}`:'保存后可在「我的工程」继续编辑和批量导出。'
  }
  function editor() {
    const c = draft.content
    const audio = assets.filter(a=>a.kind==='audio')
    const options = (values,key) => Object.entries(values).map(([id,label])=>option(id,label,c[key])).join('')
    $('#prj-form').innerHTML = `<label class="field">画面标题<input maxlength="100" data-prop="title" placeholder="一句话介绍产品" value="${esc(draft.title)}"></label>
      <div class="grid2"><label class="field">主题色<select data-prop="style">${options(colors,'style')}</select></label>
      <label class="field">字幕字体<select data-prop="face">${options(faces,'face')}</select></label></div>
      <div id="prj-scenes">${c.scenes.map((s,i)=>{
        const a=asset(s.asset)
        return `<section class="prj-scene" data-scene="${i}">
          <div class="row between"><strong>${String(i+1).padStart(2,'0')}　${esc(a.name)}</strong>
            <div class="row">${i?button('up','上移','arrow-up',i,'s-link'):''}
            ${i<c.scenes.length-1?button('down','下移','arrow-down',i,'s-link'):''}
            ${button('remove','移除','x',i,'s-link danger')}</div></div>
          <div class="prj-cells"><button type="button" class="prj-still" data-paction="preview" data-id="${a.id}" title="预览素材">${clip(a)}</button>
          <div class="stack">
            <div class="row">
            ${a.kind==='video'?`<label class="field">起点（秒）<input data-field="offset" type="number" min="0" max="86400" value="${s.offset}"></label>`:''}
            <label class="field">时长（秒）<input data-field="seconds" min="1" max="180" type="number" value="${s.seconds}"></label></div>
            <label class="field">本幕字幕<textarea rows="2" data-field="caption" maxlength="500" placeholder="可留空">${esc(s.caption)}</textarea></label>
          </div></div></section>`
      }).join('') || `<div class="prj-empty">${icon('film')}<h3>选择第一幕画面</h3><p>在素材库上传图片或视频，再点「加入分镜」。</p></div>`}</div>
      <p class="hint">总时长最多 180 秒，视频不足时循环播放。每幕字幕按字数分页，随镜头切换。竖屏 720 × 1280。</p>
      <div class="grid2">${['voice','music'].map((key,i)=>`<label class="field">${i?'配乐':'旁白'}<select data-prop="${key}"><option value="">不添加</option>
        ${audio.map(a=>option(a.id,a.name,c[key])).join('')}</select></label>`).join('')}</div>`
    mark(dirty)
    icons()
  }
  function materials() {
    const filter = $('#prj-search').value.trim().toLowerCase()
    const list = assets.filter(a=>a.name.toLowerCase().includes(filter))
    $('#prj-space').textContent = `${assets.length} 项 · ${(assets.reduce((n,a)=>n+a.bytes,0)/1024**2).toFixed(1)} MB`
    $('#prj-assets').innerHTML = list.map(a=>`<article class="prj-asset">
      <button class="prj-thumb" data-paction="preview" data-id="${a.id}" aria-label="预览 ${esc(a.name)}">${clip(a)}</button>
      <div><strong>${esc(a.name)}</strong><p class="muted">${kinds[a.kind]} · ${a.metadata.duration?esc(a.metadata.duration)+' 秒':Math.ceil(a.bytes/1024)+' KB'}</p>
      <div class="row">${a.kind==='audio'?button('voice','旁白','mic',a.id,'s-link')+button('music','配乐','music',a.id,'s-link'):
        button('add','加入分镜','plus',a.id,'s-link')}${button('delete','删除',null,a.id,'s-link danger')}</div></div>
      </article>`).join('') || `<div class="hint">${filter?'没有匹配的素材。':'上传后可在多个工程复用素材。'}</div>`
    const ref=$('#prj-reference')
    ref.innerHTML='<option value="">仅分析文字</option>'+assets.filter(a=>a.kind==='video').map(a=>option(a.id,a.name,Number(ref.value))).join('')
    icons()
  }
  function shelf() {
    $('#prj-library').innerHTML=library.map(p=>`<div class="prj-item">
      <label class="row"><input type="checkbox" data-check="${p.id}" ${picked.has(p.id)?'checked':''}><strong>${esc(p.title)}</strong></label>
      <span class="muted">${p.content.scenes.length} 幕 · ${span(p.content.scenes)} 秒 · 版本 ${p.version} · ${fmt(p.updated)}</span>
      <div class="row push">${button('open','继续编辑','pencil',p.id)}${button('drop','删除',null,p.id,'s-link danger')}</div></div>`).join('') ||
      '<p class="hint">还没有工程。先在「剪辑工程」里保存一份分镜。</p>'
    icons()
  }
  function jobs() {
    $('#prj-history').innerHTML=history.map(j=>`<div class="prj-item">
      <strong>${esc(j.title)}</strong><span class="muted">${fmt(j.created)}</span>
      <span class="tag ${j.status==='failed'?'red':''}">${j.error?esc(j.error):states[j.status]}</span>
      <div class="row push">${j.status==='waiting'?button('cancel','取消排队',null,j.id):''}
        ${j.status==='done'?button('play','预览','play',j.id)+
          `<a class="btn sm" href="${movie(j.id)}" download="见微-${j.id}.mp4">下载 MP4</a>`+
          button('publish','排期发布','send',j.id,'btn primary sm'):''}
        ${j.status==='failed'&&j.project?button('open','回到工程','pencil',j.project):''}
      </div></div>`).join('') || '<p class="hint">暂时没有工程导出记录。</p>'
    icons()
    if(history.some(r=>['waiting','running'].includes(r.status))) schedule(3000)
  }
  function schedule(ms) {
    clearTimeout(timer)
    if(!closed) timer=setTimeout(refresh,ms)
  }
  async function refresh() {
    if(closed||polling) return
    polling=true
    try {
      history=await api('/projects/exports')
      if(!closed)jobs()
    } catch(e) {
      if(!closed){ toast(e.message,'error'); schedule(10000) }
    } finally { polling=false }
  }
  function mayLeave() {return !dirty||confirm('当前工程尚未保存，确定放弃本次编辑吗？')}
  function checkRights() {
    if(!$('#prj-authorized').checked) throw Error('请先确认有权使用所选素材。')
  }
  async function upload(files) {
    checkRights()
    const ids=[]
    if(files.some(f=>f.size>40*1024**2)) throw Error('单个素材不能超过 40 MB。')
    try {
      for(const file of files) {
        if(closed) break
        $('#prj-busy').textContent=`正在上传素材 ${ids.length+1} / ${files.length}`
        const body=new FormData()
        body.append('file',file)
        body.append('authorized','true')
        const item=await call('/assets',body)
        assets.unshift(item)
        ids.push(item.id)
      }
      return ids
    } finally {
      $('#prj-search').value=''
      materials()
      editor()
    }
  }
  function open(project) {
    if(project.content?.remix)return go('remix',{project})
    draft=structuredClone(project)
    dirty=false
    editor()
    show('edit')
  }
  async function save(copy=false) {
    if(!draft.title.trim()) throw Error('请填写画面标题。')
    if(!draft.content.scenes.length) throw Error('请先加入一个分镜。')
    const result=await call('',copy?{title:draft.title, content:draft.content}:draft)
    library=[result,...library.filter(p=>p.id!==result.id)]
    picked.delete(result.id)
    open(result)
    shelf()
    return result
  }
  async function enqueue(rows) {
    if(!rows.length||rows.length>8) throw Error('请勾选 1 至 8 个工程。')
    await call('/exports',{projects:rows.map(({id,version})=>({id,version}))})
    toast(`已提交 ${rows.length} 个合成任务。`)
    picked.clear()
    shelf()
    show('jobs')
  }
  async function analyze() {
    const out=await call('/analyze',{
      product:$('#prj-product').value, text:$('#prj-text').value, titles:$('#prj-titles').value,
      asset:Number($('#prj-reference').value)||null, transcribe:$('#prj-asr').checked,
      authorized:$('#prj-consent').checked
    })
    $('#prj-prompt').value=out.prompt
    $('#prj-report').textContent=out.report
    $('#prj-text').value=out.text
  }
  async function busy(work) {
    if(pending) return
    pending=true
    const box=$('#prj-busy')
    box.hidden=false
    box.textContent='正在处理，请稍候…'
    root.querySelectorAll('[data-panel]').forEach(panel=>panel.inert=true)
    try {await work()}
    catch(e){if(!closed)toast(e.message,'error')}
    finally{
      root.querySelectorAll('[data-panel]').forEach(panel=>panel.inert=false)
      box.hidden=true
      pending=false
    }
  }
  function preview(title,html) {
    $('.prj-dialog h3').textContent=title
    $('.prj-media').innerHTML=html
    $('.prj-dialog').showModal()
  }
  async function dispatch(action,id) {
    const a=asset(id), c=draft.content, list=c.scenes
    const p=library.find(r=>r.id===id), job=history.find(r=>r.id===id)
    if(action==='studio'&&mayLeave())return go('video')
    if(action==='import'&&mayLeave()){
      const {files,title,script,seconds,style,voice,music}=incoming
      const ids=await upload(files.concat([voice,music].filter(Boolean)))
      const words=[...script]
      const total=Math.max(files.length, seconds)
      const scenes=files.map((_,i)=>({
        asset:ids[i],offset:0,
        seconds:Math.floor((i+1)*total/files.length)-Math.floor(i*total/files.length),
        caption:words.slice(Math.floor(i*words.length/files.length),Math.floor((i+1)*words.length/files.length)).join('')
      }))
      open({title:title.slice(0,100),content:{style,face:'default',scenes,
            voice:voice?ids[files.length]:null,music:music?ids.at(-1):null}})
      incoming=null
      $('#prj-incoming').hidden=true
      mark()
      return toast('草稿已导入，请核对各幕字幕并保存。')
    }
    if(action==='preview')return preview(a.name,clip(a,true))
    if(action==='play')return preview(job.title,`<video controls playsinline src="${movie(job.id)}"></video>`)
    if(action==='close')return $('.prj-dialog').close()
    if(action==='save'){await save();return toast('工程已保存。')}
    if(action==='copy'){await save(true);return toast('已另存为新工程。')}
    if(action==='single')return enqueue([await save()])
    if(action==='batch')return enqueue(library.filter(p=>picked.has(p.id)))
    if(action==='new'&&mayLeave())return open(blank())
    if(action==='open'&&mayLeave())return open(p)
    if(action==='refresh')return refresh()
    if(action==='cancel'){await call('/exports/'+id+'/cancel',{});return refresh()}
    if(action==='publish'&&mayLeave())return go('publish',{video_id:id,title:job.title,body:job.script})
    if(action==='analyze')return analyze()
    if(['create','draft'].includes(action)){
      const prompt=$('#prj-prompt').value.trim()
      if(!prompt)throw Error('请先分析参考内容或填写策划要求。')
      if(action==='create'){if(mayLeave())go('create',{prompt});return}
      await api('/drafts',{method:'POST',body:{kind:'benchmark',title:'对标策划 · '+$('#prj-product').value,
        body:prompt+'\n\n'+$('#prj-report').textContent}})
      return toast('已保存到我的文稿。')
    }
    if(action==='drop'&&confirm('删除本工程？已导出的成片和素材将保留。')){
      await call('/'+id+'?version='+p.version,{},'DELETE')
      library=library.filter(r=>r.id!==id)
      picked.delete(id)
      if(draft.id===id){
        if(dirty){delete draft.id;delete draft.version;mark()}
        else open(blank())
      }
      shelf()
      return refresh()
    }
    if(action==='delete'){
      if(list.some(s=>s.asset===id)||c.voice===id||c.music===id)throw Error('请先从当前分镜和音轨移除这份素材。')
      if(!confirm('确定删除这份素材文件吗？'))return
      const result=await call('/assets/'+id,{},'DELETE')
      assets=assets.filter(x=>x.id!==id)
      if(result.warning)toast(result.warning,'error')
      materials()
      return editor()
    }
    if(action==='add'){
      if(list.length>=24) throw Error('最多 24 个分镜。')
      list.push({asset:id,seconds:4,offset:0,caption:''})
    } else if(action==='voice'||action==='music') c[action]=id
    else if(action==='remove')list.splice(id,1)
    else if(action==='up'||action==='down')list.splice(id+(action==='up'?-1:1),0,list.splice(id,1)[0])
    else return
    mark()
    editor()
  }
  root.onclick=e=>{
    if(pending)return
    const tab=e.target.closest('[data-tab]')?.dataset.tab
    if(tab)return show(tab)
    const button=e.target.closest('[data-paction]')
    if(button?.dataset.paction==='pick'){
      try {checkRights();$('#prj-input').click()} catch(e){toast(e.message,'error')}
      return
    }
    if(button)busy(()=>dispatch(button.dataset.paction,Number(button.dataset.id)))
  }
  root.oninput=e=>{
    const el=e.target, {prop,field,check}=el.dataset
    if(el.id==='prj-search')return materials()
    if(check)return el.checked?picked.add(Number(check)):picked.delete(Number(check))
    if(field){
      const scene=draft.content.scenes[Number(el.closest('[data-scene]').dataset.scene)]
      scene[field]=field==='caption'?el.value:Number(el.value)
    } else if(prop==='title')draft.title=el.value
    else if(prop)draft.content[prop]=['voice','music'].includes(prop)?Number(el.value)||null:el.value
    else return
    mark()
  }
  $('#prj-input').onchange=e=>{
    const files=Array.from(e.target.files)
    e.target.value=''
    if(files.length)busy(async()=>{await upload(files);toast('已上传到个人素材库。')})
  }
  $('.prj-dialog').onclose=()=>$('.prj-media').replaceChildren()
  editor()
  materials()
  shelf()
  jobs()
  show('edit')
  return ()=>{closed=true;clearTimeout(timer);root.querySelectorAll('video,audio').forEach(el=>el.pause())}
}
