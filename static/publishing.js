export async function publishing(root,{api,esc,toast,go,user,fmt}){
 const admin=user.role==='admin'
 const date=n=>new Date(n*1000).toLocaleString('zh-CN')
 const send=async(path,body,button)=>{
  button.disabled=true
  try{await api('/publishing'+path,{method:'POST',body});toast('记录已更新');await render()}
  catch(e){toast(e.message,'error')}
  finally{button.disabled=false}
 }
 async function render(){
  const {accounts,results}=await api('/publishing')
  const browser=await api('/browser-publish')
  const profiles=new Set(browser.profiles.filter(p=>p.enabled).map(p=>p.account))
  const planned=new Set(browser.runs.filter(r=>r.state!=='cancelled').map(r=>r.job))
  const jobs=(await api('/jobs')).filter(j=>j.kind==='publish'&&j.video_id&&['pending','manual'].includes(j.status)&&!j.tries&&profiles.has(j.account)&&!planned.has(j.id))
  const states={planned:'已生成计划',running:'执行中',posted:'已点击提交',failed:'执行异常',needs_manual:'需人工处理',uncertain:'结果待核实',cancelled:'已取消'}
  const next=r=>{
   if(r.status==='uncertain')return '请先到平台查证，再到矩阵发布登记完成或核实未执行。不要重复提交。'
   if(r.status==='completed')return '主任务已登记完成。'
   if(r.status==='cancelled')return '主任务已取消或归档。'
   if(r.state!=='planned')return ''
   if(r.status==='pending')return '待审核。使用浏览器时请选择转人工处理。'
   if(!r.ready)return '尚未到期或状态已变化，请核对排期和账号后刷新。'
   return browser.live?'等待管理员确认。':'预览模式，未启用真实执行。'
  }
  root.innerHTML=`<div class="stack jw-publishing">
   <div class="card pad stack"><div class="row between"><h3>抖音开放平台</h3>
    <div class="row"><button class="btn" data-jump="settings">登记渠道账号</button><button class="btn primary" data-jump="publish">去排期</button></div></div>
    <p class="muted">账号标识填写授权用户的 open_id。管理员将开放平台颁发的令牌保存在服务器环境变量中，这里只填写别名和授权截止时间。</p>
    <div class="notice-box">例如服务器已配置 DOUYIN_TOKEN_MAIN 时，别名填写 MAIN。每个账号单独配置，令牌失效时停止直连。需已取得视频上传及创建权限。</div>
    ${accounts.map(a=>`<form class="row" data-id="${a.id}"><div class="stack"><strong>${esc(a.name)}</strong><span class="tag ${a.ready?'':'gray'}">${a.ready?'已配置，待平台校验':a.slot?'令牌缺失或已过期':'未绑定直连'}</span></div>
     ${admin?`<label class="field">授权别名<input required name="slot" maxlength="31" placeholder="MAIN" value="${esc(a.slot)}"></label>
      <label class="field">截止时间<input required type="datetime-local" name="expires" value="${a.expires?new Date(a.expires*1000-new Date(a.expires*1000).getTimezoneOffset()*60000).toISOString().slice(0,16):''}"></label>
      <button class="btn">保存绑定</button>${a.slot?'<button class="btn danger" type="button">解除绑定</button>':''}`:esc(a.expires?date(a.expires):'')}</form>`).join('')||'<div class="empty-flow">先在空间设置登记一个抖音账号，再回来绑定授权。</div>'}
   </div>
   <div class="card pad stack"><div class="row between"><h3>作品核验</h3><button class="btn" data-jump="publishing">刷新</button></div>
   ${results.map(r=>`<article class="stack inset"><div class="row between"><strong>${esc(r.title)} · ${esc(r.name)}</strong><span class="muted">任务 #${r.job} · ${fmt(r.updated)}</span></div><p>${esc(r.detail)}</p><div class="hint">作品 ID　${esc(r.item||'未返回')}</div>
    ${r.item&&admin&&r.status==='accepted'?`<form class="row" data-job="${r.job}"><input name="evidence" placeholder="作品链接或审核意见" maxlength="400" required><select name="outcome"><option value="yes">已核实发布</option><option value="no">审核未通过</option></select><button class="btn">登记核验</button></form>`:''}</article>`).join('')||'<div class="empty-flow">直连提交后可在这里核对作品编号与平台审核结果。</div>'}</div>
   <div class="card pad stack"><div class="row between"><h3>本机浏览器自动发布</h3><span class="tag gray">${browser.live?'已启用实时模式':'预览模式'}</span></div>
    <p class="hint">Cookie 只保存在本机 Playwright 浏览器资料中，LLM 只生成不含凭据的动作计划。平台登录过期、验证码或页面变化时会暂停并转人工。</p>
    ${admin?`<form class="row" data-browser-profile><select name="account" required aria-label="选择发布账号"><option value="">${browser.accounts.length?'选择发布账号':'暂无待登记账号'}</option>${browser.accounts.map(a=>`<option value="${a.id}">${esc(a.channel)} · ${esc(a.name)}</option>`).join('')}</select><input name="profile_name" required maxlength="64" placeholder="例如 douyin-main"><button class="btn" ${browser.accounts.length?'':'disabled'}>登记浏览器资料</button></form>`:''}
    ${browser.profiles.map(p=>`<div class="row between"><strong>${esc(p.channel)} · ${esc(p.account_name)}</strong><span class="tag gray">${p.enabled?'已登记':'已停用'}</span></div>`).join('')}
    <div class="notice-box">待审批任务只可预览。使用浏览器时，请在矩阵发布审核并选择「转人工处理」，到期后刷新本页。选择「批准并排期」将交由直连或网关处理，已有浏览器计划会取消。</div>
    <label class="field">计划方式<select id="browser-planner"><option value="rules">本地规则（推荐）</option><option value="model">已配置的 AI 模型</option></select></label>
    ${jobs.length?jobs.slice(0,20).map(j=>`<article class="inset row between"><div><strong>${esc(j.title)}</strong><div class="quiet">任务 #${j.id} · ${esc(j.channel)} · ${esc(j.account_name)} · ${j.status==='pending'?'待审核':'待人工执行'}</div></div><button class="btn sm" data-browser-plan="${j.id}">生成发布计划</button></article>`).join(''):'<div class="empty-flow">暂无可建立浏览器计划的成片发布任务。</div>'}
    ${browser.runs.map(r=>`<article class="inset"><div class="row between"><strong>计划 #${r.id} · ${esc(r.title)}</strong><span class="tag gray">${esc(states[r.state]||r.state)} · ${esc(r.planner||'rules')}</span></div>
      <div class="quiet">主任务 #${r.job} · ${esc(r.channel)} · ${esc(r.account_name)} · ${date(r.due)}</div>
      <p class="hint">${esc(r.status==='uncertain'&&r.detail?r.detail+' ':'')}${esc(next(r))}</p>
      ${admin&&browser.live&&r.ready?`<button class="btn sm" data-browser-run="${r.id}">确认并执行</button>`:''}
      ${['pending','uncertain'].includes(r.status)?'<button class="btn sm" data-jump="publish">前往矩阵发布</button>':''}</article>`).join('')}
   </div></div>`
  root.querySelectorAll('form[data-id],form[data-job]').forEach(f=>{
   const account=f.dataset.id
   f.onsubmit=e=>{
    e.preventDefault()
    const b=Object.fromEntries(new FormData(f))
    if(account)send('',{account,slot:b.slot,expires:Math.floor(new Date(b.expires).getTime()/1000)},e.submitter)
    else send('/check',{job:f.dataset.job,published:b.outcome==='yes',evidence:b.evidence},e.submitter)
   }
   const clear=f.querySelector('button[type=button]')
   if(clear)clear.onclick=()=>{if(confirm('解除直连后，新排期可以通过已配置的通用网关投递。确认解除？'))send('',{account},clear)}
  })
  const profileForm=root.querySelector('[data-browser-profile]')
  if(profileForm)profileForm.onsubmit=async e=>{e.preventDefault();const b=Object.fromEntries(new FormData(profileForm));try{await api('/browser-publish/profiles',{method:'POST',body:b});toast('浏览器资料已登记，请运行本机登录助手');await render()}catch(err){toast(err.message,'error')}}
  root.querySelectorAll('[data-browser-plan]').forEach(button=>button.onclick=async()=>{button.disabled=true;try{const r=await api('/browser-publish/plans',{method:'POST',body:{job:Number(button.dataset.browserPlan),planner:root.querySelector('#browser-planner')?.value||'rules'}});toast(`计划 #${r.id} 已生成，当前不会发布`);await render()}catch(err){toast(err.message,'error')}finally{button.disabled=false}})
  root.querySelectorAll('[data-browser-run]').forEach(button=>button.onclick=async()=>{if(!confirm('确认使用本机已登录的浏览器资料执行这个发布计划？遇到验证码会暂停，平台可能记录一次发布操作。'))return;button.disabled=true;try{const r=await api('/browser-publish/runs/'+button.dataset.browserRun+'/execute',{method:'POST',body:{confirmed:true}});toast(r.detail||'浏览器任务已完成');await render()}catch(err){toast(err.message,'error')}finally{button.disabled=false}})
 }
 await render()
}
