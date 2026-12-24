const states = {
  queued:'待提交', submitting:'提交中', rendering:'渲染中', fetching:'接收成片', review:'待核账',
  failed:'服务商失败', closed:'已核账', verify:'待核验', approved:'核验通过', rejected:'未通过'
}
const currency = fen => fen == null ? '待回执' : '¥ '+(fen/100).toFixed(2)
function amount(text) {
  if (!/^\d{1,7}(?:\.\d{1,2})?$/.test(text)) throw Error('请填写有效金额，最多两位小数。')
  return Math.round(Number(text)*100)
}
const requestID = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), x=>x.toString(16).padStart(2,'0')).join('')
const date = ts => new Date(ts*1000).toLocaleDateString('zh-CN')
const file = id => '/api/video/'+Number(id)+'/file'

export async function avatars(root,ctx){
  if(ctx.user.role!=='admin'||ctx.release<7||!ctx.release)return legacy(root,ctx)
  if(!document.querySelector('link[data-presenter]')){
    const link=document.createElement('link')
    link.rel='stylesheet';link.dataset.presenter='1';link.href='/static/presenter.css'
    document.head.append(link)
  }
  const {presenter}=await import('./presenter.js')
  if(!root.isConnected)return
  root.innerHTML='<div class="stack"><div data-new></div><details class="card pad"><summary style="cursor:pointer">旧版网关与手动成片归档</summary><div data-old style="margin-top:16px"></div></details></div>'
  const main=await presenter(root.querySelector('[data-new]'),ctx)
  let old,closed=false
  const container=root.querySelector('[data-old]')
  container.parentElement.ontoggle=async()=>{
    if(!container.parentElement.open||old||closed)return
    old=()=>{}
    try{old=await legacy(container,ctx);if(closed)old?.()}catch(e){old=null;ctx.toast(e.message,'error')}
  }
  return ()=>{closed=true;main?.();old?.()}
}
async function legacy(root, {user, api, esc, icon, icons, fmt, toast, go}) {
  const admin = user.role==='admin'
  const $ = selector=>root.querySelector(selector)
  const post = (path,body)=>api('/avatars'+path,{method:'POST',body})
  const input = (name,label,hint='',size=80) => `<label class="field">${label}<input name="${name}" required placeholder="${hint}" maxlength="${size}"></label>`
  const money = (label,defaultValue='') => `<label class="field">${label}<input type="number" required name="money" min="0" max="1000000" step="0.01" placeholder="0.00" value="${defaultValue}"></label>`
  const btn = (action,label,glyph,id,cls='btn sm') => `<button type="button" class="${cls}" data-av="${action}" data-id="${id}">${glyph?icon(glyph):''}${label}</button>`
  let data=await api('/avatars')
  let outgoing=false, timer, closed=false, sending=false, runningID=requestID(), lastPayload
  const profile = id=>data.profiles.find(p=>p.id===id)
  const active = p=>p.active && p.expires*1000>Date.now()
  const enabled = ()=>admin&&data.gateway&&data.worker
  root.className='av-content stack'
  root.innerHTML=`<section class="card pad">
      <div class="row between"><h3>形象与音色授权</h3>${admin?btn('register','登记授权','plus',0,'btn primary sm'):''}</div>
      <p class="hint">一份档案对应一组获授权的形象和音色。请在授权范围内使用，发布前核对口型、文案及合成内容标识。</p>
      <div id="av-profiles" class="av-profiles"></div>
    </section>
    <div class="workspace">
      <section class="card pad stack">
        <div class="row between"><h3>口播记录</h3>${btn('refresh','刷新','refresh-cw',0,'s-link')}</div>
        <div id="av-total" class="notice-box"></div>
        <div id="av-rows"></div>
      </section>
      <section class="card pad stack">
        <div class="row"><button class="btn sm primary" data-av="local">导入成片</button>
          ${admin?'<button class="btn sm" data-av="gateway">授权网关</button>':''}</div>
        <p id="av-info" class="hint"></p>
        <form id="av-request" class="stack">
          <label class="field">形象与音色<select name="profile" required></select></label>
          ${input('title','成片标题','例如，产品操作演示',100)}
          <label class="field">口播文稿<textarea name="script" rows="4" required maxlength="6000" placeholder="请核对文案和授权范围"></textarea></label>
          <label class="field" id="av-file">已有 MP4 成片<input type="file" name="file" accept=".mp4,video/mp4" required></label>
          <div id="av-cost"></div>
          <label class="row hint"><input type="checkbox" name="authorized" required><span id="av-consent"></span></label>
          <button class="btn primary" type="submit">导入成片</button>
        </form>
      </section>
    </div>
    <dialog class="av-dialog"><div class="row between"><h3></h3>${btn('close','关闭','x',0,'s-link')}</div>
      <form id="av-action" class="stack"></form></dialog>`
  const dialog=$('.av-dialog'), request=$('#av-request'), action=$('#av-action')
  function mode(online) {
    outgoing=online
    $('[data-av="local"]').classList.toggle('primary',!online)
    $('[data-av="gateway"]')?.classList.toggle('primary',online)
    $('#av-info').textContent=online?
      !data.gateway?'管理员需先配置授权网关和密钥，当前可导入已有成片。':
      !data.worker?'渠道工作线程已关闭，暂时不能下单。':'提交后服务商可能收费。费用上限需由网关执行，回执金额将记录在左侧。':
      '上传有权使用的完整 MP4，单个文件最多 100 MB。归档后由管理员核验，审核前不能发布。'
    request.elements.file.disabled=$('#av-file').hidden=online
    $('#av-cost').innerHTML=money(online?'单次费用上限（元）':'本次实际费用（元）',online?'':'0')
    $('#av-consent').textContent=online?'已获授权，同意将形象编号、音色编号及文稿提交至配置的服务商。':'确认形象、音色、成片和文稿均已获授权。'
    request.elements.authorized.checked=false
    request.querySelector('button').textContent=online?'提交渲染任务':'导入成片'
    available()
  }
  function available() {
    request.querySelector('button').disabled=sending||!data.profiles.some(active)||(outgoing&&!enabled())
  }
  function draw() {
    const options=data.profiles.filter(active)
    const selected=Number(request.elements.profile.value)
    request.elements.profile.innerHTML=options.map(p=>`<option value="${p.id}" ${p.id===selected?'selected':''}>${esc(p.name)} · #${p.id}</option>`).join('') ||
      '<option value="">请先由管理员登记有效授权</option>'
    available()
    $('#av-profiles').innerHTML=data.profiles.map(p=>`<article>
      <div class="row between"><strong>${esc(p.name)} · #${p.id}</strong>
      <span class="tag ${active(p)?'':'gray'}">${active(p)?'有效':p.revoked?'已撤销':'已过期'}</span></div>
      <div class="row between"><span class="hint">有效至 ${date(p.expires)}</span>${admin?btn('detail','凭证',null,p.id,'s-link'):''}</div>
      </article>`).join('')||'<div class="hint">暂未登记授权档案。只有管理员可以登记和撤销。</div>'
    $('#av-total').textContent=`${admin?'团队':'个人'}累计已登记费用 ${currency(data.totals.total)} · ${data.totals.pending} 项费用待确认`
    $('#av-rows').innerHTML=data.runs.map(r=>{
      const p=profile(r.profile), valid=p&&active(p)
      return `<article class="av-row">
        <div class="row between"><strong>${esc(r.title)}</strong>
          <span class="tag ${['review','failed','rejected'].includes(r.state)?'red':''}">${states[r.state]}</span></div>
        <p class="hint">${esc(r.profile_name)} · ${fmt(r.created)} · ${r.source==='import'?'本地导入':'授权网关'} · ${currency(r.cost)}</p>
        ${r.source==='gateway'?`<details><summary>请求编号与费用上限</summary><p class="hint">${esc(r.client_id)} · ${currency(r.budget)}</p>
          <p class="hint">服务商任务 ${esc(r.remote_id||'等待回执')}</p></details>`:''}
        ${!valid?'<p class="hint danger">授权已失效，禁止发布。</p>':''}
        ${r.message?`<p class="hint danger">${esc(r.message)}</p>`:''}
        ${r.decision?`<p class="hint">${esc(r.reviewer_name)} · ${esc(r.decision)}</p>`:''}
        <div class="row">${r.video?btn('video',r.state==='verify'&&admin?'预览并核验':'预览成片','play',r.id):''}
        ${valid&&r.state==='approved'?btn('publish','排期发布','send',r.id,'btn sm primary'):''}
        ${admin&&['review','failed'].includes(r.state)?btn('settle','核对费用','receipt',r.id):''}</div></article>`
    }).join('')||'<p class="hint">导入已有样片后，在此核对口播和费用。</p>'
    icons()
    clearTimeout(timer)
    if(!closed&&data.runs.some(r=>['queued','submitting','rendering','fetching'].includes(r.state))) {
      timer=setTimeout(()=>refresh().catch(e=>toast(e.message,'error')),10000)
    }
  }
  async function refresh(){
    data=await api('/avatars')
    if(!closed)draw()
  }
  function modal(title,html,handler=null) {
    $('.av-dialog h3').textContent=title
    action.innerHTML=html
    action.onsubmit=async e=>{
      e.preventDefault()
      if(!handler||sending)return
      const form=new FormData(action), submitter=e.submitter?.value
      await operate(async()=>{
        await handler(Object.fromEntries(form),submitter)
        dialog.close()
      })
    }
    dialog.showModal()
    icons()
  }
  async function operate(fn) {
    if(sending)return
    sending=true
    available()
    action.querySelectorAll('[type="submit"]').forEach(b=>b.disabled=true)
    try {
      await fn()
      await refresh()
    } catch(e) {if(!closed)toast(e.message,'error')}
    finally {
      sending=false
      action.querySelectorAll('[type="submit"]').forEach(b=>b.disabled=false)
      available()
    }
  }
  function register() {
    modal('登记授权档案',`
      ${input('name','档案名称','便于团队识别的名称')}
      <div class="grid2">${input('face_id','形象编号','平台或内部编号',128)}${input('voice_id','音色编号','平台或内部编号',128)}</div>
      <p class="hint">编号仅支持英文字母、数字、下划线和短横线。填写合同编号和授权范围即可，请勿粘贴证件或密钥。</p>
      ${input('face_proof','形象授权依据','凭证编号、适用场景',500)}
      ${input('voice_proof','音色授权依据','凭证编号、适用场景',500)}
      <label class="field">共同有效期至<input name="expires" type="date" required max="2099-12-31"></label>
      <p class="hint">取两项授权中较早的到期日，按本机时区当天结束时失效。</p>
      <label class="row hint"><input type="checkbox" required>已取得形象、音色及营销用途授权。</label>
      <button type="submit" class="btn primary">保存授权档案</button>`,
      async fields=>{
        await post('/profiles',{...fields,expires:Math.floor(new Date(fields.expires+'T23:59:59').getTime()/1000),authorized:true})
        toast('授权档案已保存。')
      })
  }
  function detail(p) {
    modal(p.name,`<div class="notice-box">
      形象编号　${esc(p.face_id)}<br>授权依据　${esc(p.face_proof)}<br><br>
      音色编号　${esc(p.voice_id)}<br>授权依据　${esc(p.voice_proof)}<br>有效至　${date(p.expires)}</div>
      ${p.revoked?'已撤销':'<p class="hint">撤销会阻止后续投递，已提交的外部任务和线上作品请同步联系渠道处理。</p><button type="submit" class="btn danger">撤销此授权</button>'}`,
      async()=>{if(confirm('撤销后不可恢复。确定撤销本组形象与音色授权吗？'))await post('/profiles/'+p.id+'/revoke',{})})
  }
  function watch(r) {
    const review=admin&&r.state==='verify'
    modal(r.title,`<video controls playsinline src="${file(r.video)}"></video>
      <p class="hint">${esc(r.profile_name)} · ${r.duration?r.duration+' 秒':'时长未知'} · ${r.has_audio?'含音轨':'未检测到音轨，无法通过核验'}</p>
      <p class="notice-box">${esc(r.script)}</p>
      ${review?`<p class="hint">请完整播放，核对口型同步、形象与音色授权、文稿和合成内容标识。</p>
      ${input('memo','核验说明','记录核验结论与依据',500)}
      <div class="row"><button class="btn" type="submit" value="reject">未通过</button>
      <button class="btn primary" type="submit" value="approve" ${!r.has_audio||!active(profile(r.profile))?'disabled':''}>核验通过</button></div>`:''}`,
      review?(fields,button)=>post('/runs/'+r.id+'/verify',{memo:fields.memo,approve:button==='approve'}):null)
  }
  function settle(r) {
    modal('人工核账',`<p class="notice-box">请求编号　${esc(r.client_id)}<br>服务商任务　${esc(r.remote_id||'未知')}<br>
      服务商登记费用　${currency(r.cost)}</p>
      <p class="hint">先向服务商核对扣费和成片，再记录结果。结账后不再轮询，已有成片可另行导入，避免重复记录费用。</p>
      ${money('实际费用（元）')}${input('memo','核账依据','关联回执或对账单号',500)}
      <button class="btn primary" type="submit">结账并关闭</button>`,
      fields=>post('/runs/'+r.id+'/reconcile',{cost:amount(fields.money),memo:fields.memo}))
  }
  request.onsubmit=e=>{
    e.preventDefault()
    const form=new FormData(request)
    operate(async()=>{
      const cost=amount(form.get('money'))
      if(outgoing){
        const payload={profile:Number(form.get('profile')),title:form.get('title'),script:form.get('script'),budget:cost,confirmed:true}
        if(!confirm(`允许将文稿及授权编号提交给已配置的服务商？本次费用上限为 ${currency(cost)}。`))return
        const snapshot=JSON.stringify(payload)
        if(lastPayload!==snapshot)runningID=requestID()
        lastPayload=snapshot
        await post('/runs',{...payload,client_id:runningID})
        lastPayload=null
      } else {
        if(form.get('file').size>100*1024**2)throw Error('成片不能超过 100 MB。')
        form.set('cost',String(cost))
        form.set('authorized','true')
        await post('/import',form)
      }
      toast(outgoing?'任务已排队，等待服务商回执。':'已回库，等待管理员核验。')
      request.reset()
      mode(false)
    })
  }
  dialog.onclose=()=>action.replaceChildren()
  root.onclick=e=>{
    const b=e.target.closest('[data-av]')
    if(!b||sending)return
    const id=Number(b.dataset.id)
    const r=data.runs.find(item=>item.id===id)
    switch(b.dataset.av){
      case 'register':return register()
      case 'refresh':return operate(async()=>{})
      case 'local':return mode(false)
      case 'gateway':return mode(true)
      case 'detail':return detail(profile(id))
      case 'close':return dialog.close()
      case 'video':return watch(r)
      case 'publish':return go('publish',{title:r.title,body:r.script,video_id:r.video})
      case 'settle':return settle(r)
    }
  }
  mode(false)
  draw()
  return ()=>{closed=true;clearTimeout(timer);dialog.close()}
}
