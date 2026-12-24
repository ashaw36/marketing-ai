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
    ${r.item&&admin&&r.status==='accepted'?`<form class="row" data-job="${r.job}"><input name="evidence" placeholder="作品链接或审核意见" maxlength="400" required><select name="outcome"><option value="yes">已核实发布</option><option value="no">审核未通过</option></select><button class="btn">登记核验</button></form>`:''}</article>`).join('')||'<div class="empty-flow">直连提交后可在这里核对作品编号与平台审核结果。</div>'}</div></div>`
  root.querySelectorAll('form').forEach(f=>{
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
 }
 await render()
}
