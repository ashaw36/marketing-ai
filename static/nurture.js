export async function nurture(root,{api,user,users,accounts,stages,esc,icons,icon,fmt,jump,toast,params}){
 const admin=user.role==='admin'
 const members=users.filter(r=>admin||r.id===user.id)
 const picks=accounts.filter(r=>!['朋友圈','数字人'].includes(r.channel))
 const post=(path,body)=>api('/nurture'+path,{method:'POST',body})
 const money=n=>n==null?'—':'¥'+(n/100).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2})
 const empty=t=>`<div class="empty-flow">${t}</div>`
 const field=(label,name,attrs='')=>`<label class="field">${label}<input name="${name}" ${attrs}></label>`
 const select=(label,name,options)=>`<label class="field">${label}<select name="${name}">${options}</select></label>`
 const option=(id,name)=>`<option value="${esc(id)}">${esc(name)}</option>`
 const sellers=members.map(r=>option(r.id,r.name)).join('')
 const date=(day=0)=>new Date(Date.now()+28800000+day*864e5).toISOString().slice(0,10)
 const local=days=>new Date(Date.now()+days*864e5-new Date().getTimezoneOffset()*60000).toISOString().slice(0,16)
 const link=(id,label)=>jump('leads',esc(label),null,{id},'s-link')
 const statuses={pending:'待审',active:'运行中',paused:'已暂停',finished:'已结束',hold:'等待结果',ready:'待执行',stopped:'已停止',done:'已完成',queued:'排队中',accepted:'已受理',delivered:'已送达',failed:'失败',cancelled:'已取消',completed:'人工完成',manual:'待人工',uncertain:'待核实',sending:'发送中'}
 const tag=s=>`<span class="tag ${['pending','paused','hold','uncertain'].includes(s)?'gold':['stopped','finished'].includes(s)?'gray':''}">${esc(statuses[s]||s)}</span>`
 const guard=fn=>async e=>{
  e.preventDefault()
  const el=e.submitter||e.currentTarget
  if(el.disabled)return
  el.disabled=true
  try{await fn(e)}catch(err){toast(err.message,'error')}finally{el.disabled=false}
 }
 root.innerHTML=`<div class="stack nurture"><nav class="row between"><div class="tabs-flow">${['跟进计划','通话跟进','营销报表'].map((s,i)=>`<button data-view="${i}">${s}</button>`).join('')}</div>${jump('campaign','触达与审核','send',{},'s-link')}</nav><div class="n-view"></div></div>`
 const nav=root.querySelector('nav')
 async function tab(i){
  nav.querySelectorAll('[data-view]').forEach(b=>b.classList.toggle('on',+b.dataset.view===i))
  const outlet=root.querySelector('.n-view')
  outlet.innerHTML='<div class="stack"><p class="hint wait">正在读取…</p></div>'
  const page=outlet.firstElementChild
  await [plans,calls,report][i](page)
  icons()
 }
 nav.querySelectorAll('[data-view]').forEach(b=>b.onclick=guard(()=>tab(+b.dataset.view)))
 await tab(params?.section==='report'?2:params?.section==='calls'?1:0)

async function plans(page){
 const rows=await api('/nurture/plans')
 const q=s=>page.querySelector(s)
 page.innerHTML=`<div class="workspace"><section class="card pad stack">
 <div class="row between"><h2>安排下一次跟进</h2><span class="tag">先预览，再提交</span></div>
 <form class="stack" id="n-plan">
 <div class="grid2">${field('计划名称','title','required maxlength="100" placeholder="如 展会客户回访"')}${select('执行方式','account',option('','内部任务 · 仅提醒负责人')+picks.map(r=>option(r.id,`${r.channel} · ${r.name}`)).join(''))}</div>
 <label class="field">提醒内容或发送文案<textarea name="body" maxlength="1000" required placeholder="请填写统一内容。提交前请核对客户授权用途。"></textarea></label>
 <div class="grid2">${select('客户阶段','stage',option('','全部阶段')+stages.map(x=>option(x,x)).join(''))}${select('负责人','owner',option('',admin?'全部成员':'我的客户')+sellers)}</div>
 <details><summary>按来源、标签、意向分或复购时间筛选</summary><div class="grid2">
 ${field('来源','source','placeholder="与客户来源一致"')}${field('客户分组','group')}${field('客户标签','tag','placeholder="填写一个完整标签"')}${field('最低意向分','minimum','type="number" value="0" required min="0" max="100"')}${field('距成交至少几天','repurchase','type="number" min="0" max="3650" required value="0"')}<p class="hint">填 0 不限。高于 0 时仅选已成交客户，以首次跟进时间计算。</p></div></details>
 <div class="grid2">${field('开始时间','starts',`type="datetime-local" required value="${local(0)}"`)}${field('截止时间','ends',`type="datetime-local" required value="${local(30)}"`)}${field('跟进轮数','rounds','required type="number" min="1" max="12" value="1"')}${field('每轮间隔天数','days','required type="number" min="1" max="180" value="7"')}</div>
 <div class="notice-box">客户回复、退订、变更负责人或阶段后自动停止。每轮外发均需审核并确认送达，内部任务需手动完成，之后才安排下一轮。</div>
 <div class="row"><button class="btn primary">${icon('users-round')}预览客户名单</button>${jump('leads','客户管理','chevron-right',{},'s-link')}</div>
 </form><div class="stack" data-preview aria-live="polite"></div>
 </section><section class="card pad stack"><div class="row between"><h2>最近计划</h2><button class="flat" data-refresh>${icon('refresh-cw')}刷新</button></div>
 <div data-plans>${rows.map(r=>`<button class="t-row" data-id="${r.id}"><div class="summary"><strong>${esc(r.title)}</strong><p class="quiet">${esc(r.channel||'内部任务')} · ${r.total} 位 · ${fmt(r.starts)} 开始</p></div>${tag(r.status)}${icon('chevron-right')}</button>`).join('')||empty('提交计划后，可在这里审核和跟踪进度。')}</div>
 <div data-detail class="stack"></div></section></div>`
 const form=q('#n-plan'), box=q('[data-preview]')
 q('[data-refresh]').onclick=guard(()=>tab(0))
 form.oninput=()=>{box.replaceChildren()}
 form.onsubmit=guard(async()=>{
  const b=Object.fromEntries(new FormData(form))
  const raw=JSON.stringify(b)
  for(const key of ['starts','ends'])b[key]=Date.parse(b[key])/1000
  const res=await post('/preview',b)
  if(raw!==JSON.stringify(Object.fromEntries(new FormData(form))))return
  if(!res.items.length){
   box.innerHTML=empty('没有符合条件的客户。请检查筛选项和对应渠道的授权有效期。')
   return
  }
  box.innerHTML=`<div class="row between"><h3>${res.more?'前 200 位':res.items.length+' 位'}符合条件</h3><label class="row"><input type="checkbox" data-all>全选</label></div><div class="scroll-flow">${res.items.map((r,i)=>`<label class="pick"><input type="checkbox" data-index="${i}"><div><strong>${esc(r.name)}</strong> · ${esc(r.owner)}<p class="quiet">${esc(r.stage)} · ${r.score} 分 · ${esc(r.source)}${r.scope?' · '+esc(r.scope)+' · '+fmt(r.expires)+' 到期':''}</p></div></label>`).join('')}</div><button class="btn primary" data-save disabled>请勾选客户</button>`
  const save=q('[data-save]'),all=q('[data-all]'),items=[...box.querySelectorAll('[data-index]')]
  box.onchange=e=>{
   if(e.target===all)items.forEach(x=>x.checked=all.checked)
   const n=items.filter(x=>x.checked).length
   all.checked=n===items.length
   all.indeterminate=n>0&&n<items.length
   save.disabled=!n
   save.textContent=n?`提交计划审核 · ${n} 位`:'请勾选客户'
  }
  save.onclick=guard(async()=>{
   const picks=items.filter(x=>x.checked).map(x=>res.items[x.dataset.index]).map(({id,version})=>({id,version}))
   await post('/plans',{...b,picks})
   toast('已提交计划，等待管理员审核')
   await tab(0)
  })
  box.scrollIntoView({block:'nearest'})
 })
 let selected
 async function detail(id){
  selected=id
  const {plan:p,items}=await api('/nurture/plans/'+id)
  if(selected!==id)return
  const btn=(action,label)=>`<button class="btn sm ${action==='end'?'danger':'primary'}" data-action="${action}">${label}</button>`
  const box=q('[data-detail]')
  box.innerHTML=`<div class="line-flow"></div><div class="row between"><h3>${esc(p.title)}</h3>${tag(p.status)}</div>
  <p class="hint">${esc(p.channel||'内部任务')} · ${p.rounds} 轮 · 间隔 ${p.days} 天<br>${fmt(p.starts)} — ${fmt(p.ends)}</p><div class="copy-text inset">${esc(p.body)}</div>
  <div class="scroll-flow">${items.map(x=>`<div class="n-entry"><div class="row between">${link(x.id,x.name)}${tag(x.state)}</div><p class="quiet">${esc(x.owner)} · 已安排 ${x.step} 轮${x.delivery?' · '+esc(statuses[x.delivery]||x.delivery):''}${x.state==='ready'?' · 下次 '+fmt(x.due):''}${x.reason?' · '+esc(x.reason):''}</p>${x.scope?`<p class="quiet">授权 ${esc(x.scope)} · ${fmt(x.expires)} 到期</p>`:''}</div>`).join('')||empty('当前可见名单为空')}</div>
  <div class="row">${admin&&p.status==='pending'?btn('approve','审核启用'):''}${p.status==='active'?btn('pause','暂停')+(admin?btn('run','检查到期任务'):''):''}${admin&&p.status==='paused'?btn('resume','恢复'):''}${p.status!=='finished'?btn('end','结束'):''}${p.account?jump('campaign','审核触达','send',{},'s-link'):jump('tasks','销售任务','list-checks',{},'s-link')}</div>`
  box.querySelectorAll('[data-action]').forEach(b=>b.onclick=guard(async()=>{
   const a=b.dataset.action
   if(['end','pause'].includes(a)&&!confirm('确认'+b.textContent+'计划？未发送的触达会取消，已提交给渠道的任务无法撤回。'))return
   await post('/plans/'+id+'/'+a)
   toast('已更新计划')
   await tab(0)
  }))
  icons()
  box.scrollIntoView({block:'nearest'})
 }
 page.querySelectorAll('[data-id]').forEach(b=>b.onclick=guard(()=>detail(b.dataset.id)))
}
async function calls(page){
 const q=s=>page.querySelector(s)
 page.innerHTML=`<div class="workspace"><section class="card pad stack">
 <div class="row between"><h2>登记通话</h2>${jump('campaign','安排外呼或短信','send',{},'s-link')}</div>
 <form class="row" id="n-find"><div class="summary"><input aria-label="搜索客户" placeholder="输入客户名称、公司或手机号" maxlength="180"></div><button class="btn">${icon('search')}查找</button></form>
 <div data-results class="scroll-flow"></div>
 <div class="inset" data-lead>选择客户后，可核对电话授权、记录原话或上传录音。</div>
 <form class="stack" hidden id="n-call">
 ${select('记录来源','kind',['客户来电','人工回访','录音转写'].map(s=>option(s,s)).join(''))}
 <details><summary>上传录音转写</summary><div class="stack thin">
 <p class="hint">支持 WAV、M4A、MP3、MP4、OGG、FLAC、WebM，最长 15 分钟，最大 25 MB。本地中文识别，可能出现同音错字。工作台不留存原始录音。</p>
 <input type="file" aria-label="通话录音" accept=".mp3,.m4a,.mp4,.wav,.ogg,.webm,.flac">
 <label class="row"><input type="checkbox" name="consent">已取得录音和转写授权</label>
 <button class="btn" type="button" data-transcribe>${icon('audio-lines')}开始转写</button><p class="quiet" data-status role="status"></p></div></details>
 <label class="field">客户原话与沟通内容<textarea name="text" required maxlength="16000" rows="7" placeholder="客户：希望了解实施周期，明天下午方便回电。"></textarea></label>
 <div class="hint">保存后自动提取需求、顾虑和后续动作，同步到客户时间线并停止原有跟进计划。请核对文字，记录中的退订指令会停止营销联系。</div>
 <label class="row"><input type="checkbox" name="handoff">转人工，提醒负责人在 30 分钟内处理</label>
 <div><button class="btn primary">${icon('notebook-pen')}生成摘要并归档</button></div>
 </form></section>
 <section class="card pad stack"><div class="row between"><h2>近期通话摘要</h2>${jump('tasks','查看转人工任务','chevron-right',{},'s-link')}</div>
 <div data-history></div></section></div>`
 const form=q('#n-call'),search=q('#n-find'),status=q('[data-status]')
 let selected,token,busy=false
 async function history(){
  const id=selected?.id
  const rows=await api('/nurture/calls'+(id?'?lead_id='+id:''))
  if(selected?.id!==id)return
  q('[data-history]').innerHTML=rows.map((r,i)=>`<details class="n-entry" ${i===0?'open':''}><summary>${esc(r.name)} · ${esc(r.kind)}</summary><div class="quiet">${fmt(r.created)} · ${esc(r.author)}</div><div class="copy-text inset">${esc(r.summary)}</div>${link(r.lead,'查看客户时间线')}</details>`).join('')||empty('已归档的通话将显示在这里。')
  icons()
 }
 async function choose(id,force=false){
  if(busy||(!force&&form.elements.text.value&&!confirm('重新选择客户会清空未保存的记录，是否继续？')))return
  busy=true
  try{
   const {lead:r}=await api('/leads/'+id)
   selected=r
   token=Array.from(crypto.getRandomValues(new Uint8Array(16))).map(n=>n.toString(16).padStart(2,'0')).join('')
   form.reset()
   status.textContent=''
   const phone=r.identities.find(x=>x.channel==='人工电话'&&x.permission==='已授权'&&/^\+?\d{5,18}$/.test(x.target))
   const ok=phone&&!r.in_pool&&r.permission!=='已拒绝'
   q('[data-lead]').innerHTML=`<div class="row between"><strong>${esc(r.company||r.name||'客户 #'+r.id)}</strong>${link(r.id,'核对授权')}</div>`+(ok?`<p class="quiet">${esc(phone.scope)} · ${fmt(phone.expires)} 到期</p><div class="row"><a href="tel:${phone.target}" class="s-link">${icon('phone')}${esc(phone.target)}</a><a href="sip:${phone.target}" class="s-link">SIP 软电话</a></div>`:'<p class="quiet">暂无有效的人工电话授权，仍可登记来电。</p>')
   form.hidden=false
   icons()
   await history()
  }finally{busy=false}
 }
 search.onsubmit=guard(async()=>{
  const result=await api('/leads?limit=20&q='+encodeURIComponent(search.querySelector('input').value))
  q('[data-results]').innerHTML=result.items.map(r=>`<button class="t-row" data-customer="${r.id}"><span class="summary">${esc(r.company||r.name||'客户 #'+r.id)} · ${esc(r.source)}</span>${tag(r.stage)}${icon('chevron-right')}</button>`).join('')||empty('没有找到匹配客户')
  page.querySelectorAll('[data-customer]').forEach(b=>b.onclick=guard(()=>choose(b.dataset.customer)))
  icons()
 })
 q('[data-transcribe]').onclick=guard(async()=>{
  if(busy)return
  const file=form.querySelector('[type=file]').files[0]
  if(!file||!form.elements.consent.checked)throw new Error('请选择录音并确认授权')
  if(file.size>25*1024*1024)throw new Error('录音超过 25 MB')
  if(form.elements.text.value&&!confirm('用转写结果替换已填写内容？'))return
  busy=true
  form.elements.text.readOnly=true
  status.textContent='正在转写录音，请留在此页面…'
  try{
   const data=new FormData()
   data.append('file',file)
   const r=await post('/transcribe?consent=true&lead_id='+selected.id,data)
   form.elements.text.value=r.text
   form.elements.kind.value='录音转写'
   status.textContent='已转写，请核对内容后保存。'
  }catch(e){status.textContent=e.message}finally{busy=false;form.elements.text.readOnly=false}
 })
 form.onsubmit=guard(async()=>{
  if(busy||!selected)return
  busy=true
  let r
  try{r=await post('/calls',{lead:selected.id,version:selected.version,kind:form.elements.kind.value,text:form.elements.text.value,handoff:form.elements.handoff.checked,token})}
  finally{busy=false}
  toast(r.refused?'已归档，客户已退订':r.task?'已归档并创建转人工任务':'通话已归档')
  await choose(selected.id,true)
 })
 if(params?.id)await choose(params.id)
 else await history()
}
async function report(page){
 const q=s=>page.querySelector(s)
 const labels={all:'获客总数',valid:'可识别客户',high:'高意向',won:'已成交'}
 page.innerHTML=`<form id="n-range" class="n-range card pad">${field('获客开始日','start',`type="date" value="${date(-29)}" required`)}${field('结束日','end',`type="date" value="${date()}" required`)}${field('来源','source','placeholder="全部来源" maxlength="300"')}${select('负责人','owner',option(0,admin?'全部成员':'我的客户')+sellers)}<button class="btn primary">${icon('filter')}查询</button></form>
 <div data-summary class="stack"></div>
 ${admin?`<details class="card pad"><summary>登记营销支出</summary><form id="n-expense" class="stack"><div class="grid3">${field('支出日期','date',`type="date" required max="${date()}" value="${date()}"`)}${field('来源','source','required placeholder="请与客户来源保持一致" maxlength="300"')}${select('负责人','owner',sellers)}${field('支出金额（元）','amount','type="number" required min="0.01" step="0.01" max="100000000"')}${field('备注','note','maxlength="120"')}</div><div><button class="btn primary">保存支出</button></div></form></details>`:''}
 <div data-cost></div>`
 const form=q('#n-range')
 let filter=new URLSearchParams(new FormData(form)),metric='all',num=1,seq=0
 const rate=g=>g.conversion==null?'—':g.conversion+'%'
 function group(title,rows,key){
  return `<section class="card pad stack"><h3>${title}</h3>${rows.length?`<div class="n-scroll"><table><thead><tr>${[title,'获客','可识别','高意向','成交','转化率','已登记成交额','支出','每位可识别客户成本'].map(s=>`<th>${s}</th>`).join('')}</tr></thead><tbody>${rows.map(r=>`<tr><td><button class="s-link" data-key="${key}" data-filter="${esc(r.id)}">${esc(r.name||'未填写')}</button></td><td>${r.total}</td><td>${r.valid}</td><td>${r.high}</td><td>${r.won}</td><td>${rate(r)}</td><td>${money(r.priced?r.revenue:null)}</td><td>${money(r.cost||null)}</td><td>${money(r.per_valid)}</td></tr>`).join('')}</tbody></table></div>`:empty('所选时间内没有记录')}</section>`
 }
 async function draw(scroll=false){
  const id=++seq
  const data=await api('/nurture/report?'+filter+'&page='+num+'&metric='+metric)
  if(seq!==id)return
  const g=data.total
  const kpis=[['all',g.total,`${g.valid} 位可识别`],['high',g.high,'意向分达到 70'],['won',g.won,`转化率 ${rate(g)}`],['valid',money(g.per_valid),`总支出 ${money(g.cost||null)}`]]
  q('[data-summary]').innerHTML=`<div class="grid4 tiles">${kpis.map(([key,n,desc])=>`<button class="card kpi" data-metric="${key}"><span class="hint">${key==='valid'?'可识别客户成本':labels[key]}</span><div class="big-number">${n}</div><div class="hint">${esc(desc)}</div></button>`).join('')}</div>
  <div class="notice-box">已登记成交额 <strong>${money(g.priced?g.revenue:null)}</strong> · ${g.won-g.priced} 位成交客户未填金额。按北京时间筛选获客日期，统计客户当前阶段和负责人。可识别指有手机号或渠道身份且未拒绝联系，实际触达另需渠道授权。支出按登记的发生日期计算。</div>
  ${group('客户来源',data.by_source,'source')}${group('负责人',data.by_owner,'owner')}
  <section data-details class="card pad stack"><div class="row between"><h3>${labels[metric]}明细 · ${data.matched}</h3><div class="tabs-flow">${Object.entries(labels).map(([k,v])=>`<button data-metric="${k}" class="${k===metric?'on':''}">${v}</button>`).join('')}</div></div>
  <div>${data.details.map(r=>`<div class="t-row"><div class="summary">${link(r.id,r.name)}<p class="quiet">${fmt(r.created)} · ${esc(r.source)} · ${esc(r.owner)}</p></div><span class="quiet">${r.score} 分</span>${tag(r.stage)}${r.revenue==null?'':money(r.revenue)}</div>`).join('')||empty('没有符合条件的客户')}</div>
  ${data.matched>30?`<div class="row right"><button class="btn sm" data-page="-1" ${num<=1?'disabled':''}>上一页</button>${num} / ${Math.ceil(data.matched/30)}<button class="btn sm" data-page="1" ${num*30>=data.matched?'disabled':''}>下一页</button></div>`:''}</section>`
  q('[data-cost]').innerHTML=`<section class="card pad"><h3>期间支出 · 最近 50 条</h3>${data.expenses.map(r=>`<div class="t-row"><div class="summary">${esc(r.source)} · ${esc(r.owner)}<p class="quiet">${new Date((r.spent+28800)*1000).toISOString().slice(0,10)} ${esc(r.note)}</p></div><strong>${money(r.cents)}</strong>${admin?`<button class="flat danger" data-delete="${r.id}">撤销</button>`:''}</div>`).join('')||empty('没有支出记录')}</section>`
  page.querySelectorAll('[data-metric]').forEach(b=>b.onclick=guard(()=>{metric=b.dataset.metric;num=1;return draw(true)}))
  page.querySelectorAll('[data-page]').forEach(b=>b.onclick=guard(()=>{num+=+b.dataset.page;return draw(true)}))
  page.querySelectorAll('[data-filter]').forEach(b=>b.onclick=guard(()=>{
   form.elements[b.dataset.key].value=b.dataset.filter
   filter=new URLSearchParams(new FormData(form))
   metric='all';num=1;return draw(true)
  }))
  page.querySelectorAll('[data-delete]').forEach(b=>b.onclick=guard(async()=>{
   if(!confirm('确认撤销这笔支出？'))return
   await api('/nurture/costs/'+b.dataset.delete,{method:'DELETE'})
   await draw()
  }))
  icons()
  if(scroll)q('[data-details]').scrollIntoView({block:'start'})
 }
 form.onsubmit=guard(()=>{filter=new URLSearchParams(new FormData(form));metric='all';num=1;return draw()})
 if(admin)q('#n-expense').onsubmit=guard(async e=>{
  const b=Object.fromEntries(new FormData(e.currentTarget))
  await post('/costs',{...b,cents:Math.round(Number(b.amount)*100)})
  q('#n-expense').reset()
  toast('已登记支出')
  await draw()
 })
 await draw()
}
}
