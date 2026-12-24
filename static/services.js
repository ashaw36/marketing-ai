export async function services(root,{api,user,esc,icon,icons,fmt,jump,toast}){
 if(user.role!=='admin'){
  root.innerHTML=`<section class="card pad stack"><h2>${icon('lock-keyhole')} 招聘与合同档案仅管理员可访问</h2><p class="hint">一般性问题仍可使用招聘助手和合同助手。请勿提交无权处理的个人资料或合同。</p><div class="row">${jump('hr','招聘助手','user-round-search')}${jump('legal','合同助手','scale')}</div></section>`
  icons()
  return
 }
 const types={role:'招聘岗位',candidate:'候选人',contract:'合同审查',law:'法规依据'}
 const labels={role:'岗位名称',candidate:'姓名或匿名编号',contract:'合同名称',law:'法规名称及版本'}
 const bodyLabels={role:'岗位要求',candidate:'与岗位有关的简历摘录',contract:'合同正文',law:'已核实的条文原文'}
 const instruction={
  role:'登记岗位后，可逐个加入候选人或从获授权的招聘系统导入。面试和进度由经办人确认。',
  candidate:'选择候选人，查看工作经历摘录、起草沟通内容或预约面试。系统不会代发消息或自动决定去留。',
  contract:'保存合同后，可对照正文和登记的法规原文提交复核。请由法律专业人士核实适用范围及效力。',
  law:'按条文和版本登记法规，保留核对链接及有效期。工作台只核对录入日期和原文，不验证法律效力。'
 }
 const post=(p,body)=>api('/services'+p,{method:'POST',body})
 const query=(s,p=root)=>p.querySelector(s)
 const value=f=>Object.fromEntries(new FormData(f))
 const option=(id,label)=>`<option value="${esc(id)}">${esc(label)}</option>`
 const field=(name,label,attrs='required maxlength="120"')=>`<label class="field">${label}<input name="${name}" ${attrs}></label>`
 const area=(name,label,attrs='',text='')=>`<label class="field">${label}<textarea name="${name}" required ${attrs}>${esc(text)}</textarea></label>`
 const confirmBox=`<label class="row"><input type="checkbox" required name="confirm">我已核对内容并确认记录</label>`
 const auth=`<label class="row"><input type="checkbox" required name="authorized">我已获授权处理资料，并已移除无关个人信息</label>${field('proof','授权依据或内部记录编号','maxlength="240" required')}`
 const guard=fn=>async e=>{
  e.preventDefault()
  const el=e.submitter||e.currentTarget
  if(el.disabled)return
  el.disabled=true
  try{await fn(e)}catch(err){toast(err.message,'error')}finally{el.disabled=false}
 }
 const source=m=>`<div class="sv-source"><a target="_blank" rel="noopener noreferrer" href="${esc(m.source)}">${icon('external-link')} ${esc(m.article)}</a> · ${esc(m.region)}<p class="quiet">生效 ${esc(m.effective)} · ${m.until?'最后有效日 '+esc(m.until):'未登记截止日'}</p></div>`
 let kind='role',num=1,parent=null,selected=null,sequence=0
 root.innerHTML=`<div class="stack services"><nav class="row between"><div class="tabs-flow">${Object.entries(types).map(([k,v])=>`<button data-kind="${k}">${v}</button>`).join('')}</div><div class="tag gray">${icon('lock-keyhole')}管理员可见</div></nav><div class="sv-layout">
 <section class="card pad stack"><div class="row between"><h2 data-title></h2><button class="btn sm primary" data-add></button></div><form class="stack thin" data-search><input type="search" aria-label="搜索档案" name="q" placeholder="搜索标题或正文" maxlength="120"><div class="row"><div class="summary"><select name="status" aria-label="按状态筛选"></select></div><button class="btn sm">${icon('search')}查询</button></div></form><div data-scope></div><div data-list class="sv-list"></div><div class="row between" data-pages></div></section>
 <section class="card pad stack" data-panel></section></div></div>`
 const panel=query('[data-panel]'),search=query('[data-search]'),add=query('[data-add]')
 function display(html){
  panel.innerHTML=html
  icons()
 }
 function reveal(){
  if(innerWidth<=900)panel.scrollIntoView({block:'start'})
 }
 function intro(){
  display(`<div class="empty-flow"><span class="s-icon">${icon(kind==='role'||kind==='candidate'?'users-round':'scale')}</span><strong>${types[kind]}</strong><p>${instruction[kind]}</p><button class="btn" data-first>${kind==='candidate'?'前往招聘岗位':'新建'+types[kind]}</button></div>`)
  query('[data-first]').onclick=guard(()=>kind==='candidate'?view('role'):editor(kind))
 }
 async function list(){
  const seq=++sequence
  const params=new URLSearchParams({...value(search),kind,page:num,parent:parent?.id||0})
  const result=await api('/services/cases?'+params)
  if(seq!==sequence)return
  const filter=search.elements.status
  const previous=filter.value
  filter.innerHTML=option('','全部进度')+result.statuses.map(s=>option(s,s)).join('')
  filter.value=previous
  query('[data-title]').textContent=types[kind]+' · '+result.total
  query('[data-scope]').innerHTML=parent?`<button class="s-link" data-clear>${esc(parent.title)} ${icon('x')}</button>`:''
  if(parent)query('[data-clear]').onclick=guard(()=>view(kind))
  query('[data-list]').innerHTML=result.items.map(r=>`<button data-id="${r.id}" class="t-row ${r.id===selected?'sv-active':''}"><span class="summary"><strong>${esc(r.title)}</strong><p class="quiet">${r.role?esc(r.role)+' · ':''}${r.due?'面试 '+fmt(r.due):fmt(r.updated)}</p></span><span class="tag ${r.validity&&r.validity!=='登记有效期内'?'gold':'gray'}">${esc(r.validity||r.status)}</span></button>`).join('')||'<p class="hint">没有匹配的档案。</p>'
  root.querySelectorAll('[data-id]').forEach(b=>b.onclick=guard(()=>detail(+b.dataset.id)))
  query('[data-pages]').innerHTML=result.total>50?`<button data-offset="-1" class="flat" ${num<=1?'disabled':''}>上一页</button><span class="quiet">${num} / ${Math.ceil(result.total/50)}</span><button data-offset="1" class="flat" ${num*50>=result.total?'disabled':''}>下一页</button>`:''
  root.querySelectorAll('[data-offset]').forEach(b=>b.onclick=guard(()=>{num+=+b.dataset.offset;return list()}))
  icons()
 }
 async function view(k,scope=null,id=null){
  kind=k;parent=scope;selected=id;num=1
  search.reset()
  search.elements.status.innerHTML=option('','全部进度')
  root.querySelectorAll('[data-kind]').forEach(b=>b.classList.toggle('on',b.dataset.kind===kind))
  add.innerHTML=icon('plus')+(kind==='candidate'?'从岗位添加':'新建')
  add.onclick=guard(()=>kind==='candidate'?view('role'):editor(kind))
  intro()
  await list()
  if(id&&selected===id)await detail(id)
 }
 root.querySelectorAll('[data-kind]').forEach(b=>b.onclick=guard(()=>view(b.dataset.kind)))
 search.onsubmit=guard(()=>{num=1;return list()})
 await view('role')

function editor(type,role){
 selected=null
 const ats=type==='ats',candidate=type==='candidate'||ats,contract=type==='contract'
 const title=ats?'导入 ATS 候选人':'新建'+types[type]
 const file=ats?`<p class="hint">请上传已授权的 UTF-8 CSV，每次最多 100 人。必填列为候选人编号、姓名、简历。其他列不会入库。同岗位、同一来源及编号会跳过。</p><label class="field">招聘系统导出表<input type="file" accept=".csv,text/csv" required></label>`:''
 const upload=contract||type==='candidate'?`<label class="field">可选，从文件读取文字<input type="file" accept=".docx,.pdf,.txt,.md"></label><p class="quiet">支持 DOCX、PDF、TXT、MD，最大 8 MB。请先移除无关个人信息并核对提取结果。</p>`:''
 const law=type==='law'?`<div class="grid2">${field('article','条款编号')}${field('region','适用地区')}</div>${field('source','法规原文链接','type="url" placeholder="https://" required maxlength="1000"')}<div class="grid2">${field('effective','生效日期','required type="date"')}${field('until','最后有效日（可选）','type="date"')}</div>`:''
 display(`<div class="row between"><h2>${title}</h2><button class="flat" data-close>取消</button></div>
 <form data-editor class="stack">
 ${role?`<strong>岗位 · ${esc(role.title)}</strong>`:''}
 ${candidate||contract?auth:''}
 ${candidate?field('source','投递来源或招聘系统名称','maxlength="60" required'):''}
 ${contract?field('reference','合同编号及版本'):''}
 ${ats?file:`${field('title',labels[type])}${law}${upload}${area('body',bodyLabels[type],`rows="9" maxlength="${contract?60000:type==='role'?6000:16000}"`)}`}
 <button class="btn primary">${icon(ats?'list-checks':'save')}${ats?'预览候选人':'保存档案'}</button></form><div data-preview class="stack"></div>`)
 const form=query('[data-editor]'),fileInput=query('[type=file]',form),box=query('[data-preview]')
 query('[data-close]').onclick=guard(()=>role?view('role',null,role.id):intro())
 form.oninput=()=>box.replaceChildren()
 if(fileInput&&!ats)fileInput.onchange=guard(async()=>{
  const f=fileInput.files[0]
  if(!f)return
  if(!form.elements.authorized.checked){fileInput.value='';throw new Error('请先确认已获资料处理授权')}
  if(form.elements.body.value&&!confirm('用文件文字替换当前正文？'))return
  if(f.size>8*1024*1024)throw new Error('资料超过 8 MB')
  const data=new FormData()
  data.append('file',f)
  const result=await api('/extract',{method:'POST',body:data})
  if(result.text.length>form.elements.body.maxLength)throw new Error('文字过长，请分段核对后粘贴相关内容')
  form.elements.body.value=result.text
 })
 form.onsubmit=guard(async()=>{
  const data={...value(form),kind:type,parent:role?.id,authorized:form.elements.authorized?.checked}
  if(!ats){
   const r=await post('/cases',data)
   toast('档案已保存')
   return view(type,role,r.id)
  }
  const f=fileInput.files[0]
  if(f.size>650000)throw new Error('请分批导入，每批不超过 20 万字符')
  data.csv=new TextDecoder('utf-8',{fatal:true}).decode(await f.arrayBuffer())
  const res=await post('/ats',data)
  if(!form.isConnected||f!==fileInput.files[0]||!form.elements.authorized.checked||form.elements.source.value!==data.source||form.elements.proof.value!==data.proof)return
  const n=res.items.filter(x=>!x.duplicate).length
  box.innerHTML=`<p class="hint">${n} 位待导入 · ${res.items.length-n} 位重复</p><div class="scroll-flow">${res.items.map(x=>`<div class="row between"><span>${esc(x.code)} · ${esc(x.title)}</span><span class="tag">${x.duplicate?'跳过':'新建'}</span></div>`).join('')}</div><button class="btn primary" ${n?'':'disabled'}>确认导入 ${n} 位</button>`
  query('button',box).onclick=guard(async()=>{
   const saved=await post('/ats',{...data,confirm:true})
   toast('已导入 '+saved.created+' 位')
   await view('candidate',role)
  })
 })
 reveal()
}
async function detail(id){
 selected=id
 const r=await api('/services/cases/'+id)
 if(selected!==id)return
 root.querySelectorAll('[data-id]').forEach(b=>b.classList.toggle('sv-active',+b.dataset.id===id))
 const k=r.kind,m=r.meta,archived=r.status==='已归档',role=k==='role'
 const candidate=k==='candidate',contract=k==='contract',law=k==='law'
 const submit=label=>`<div><button class="btn primary">${label}</button></div>`
 const panelForm=(action,label,inside,button,confirm=true)=>`<details class="sv-card"><summary>${label}</summary><form class="stack" data-action="${action}">${inside}${confirm?confirmBox:''}${submit(button)}</form></details>`
 const statuses=r.statuses.filter(s=>s!==r.status&&s!=='已预约')
 const history=r.events.map(e=>{
  const x=e.meta
  return `<div class="sv-event"><div class="row between"><strong>${esc(e.kind)}</strong><span class="quiet">${esc(e.author)} · ${fmt(e.created)}</span></div>
  ${x.after?`<div class="quiet">${esc(x.before)} → ${esc(x.after)}</div>`:''}
  ${x.due?`<p class="quiet">预约时间 ${fmt(x.due)}</p>`:''}
  ${x.quote?`<div class="inset"><strong>合同第 ${x.line} 行</strong><p class="copy-text">${esc(x.quote)}</p>
  <strong>${esc(x.title)} · ${esc(e.validity)}</strong>${source(x)}<p class="copy-text">${esc(x.citation)}</p></div>`:''}
  <p class="copy-text">${esc(e.body)}</p></div>`
 }).join('')
 display(`<div class="row between"><h2>${esc(r.title)}</h2><span class="tag">${esc(r.validity||r.status)}</span></div>
 ${role?`<div class="row">${r.status==='招聘中'?`<button class="btn sm primary" data-person>${icon('user-plus')}添加候选人</button><button class="btn sm" data-import>${icon('file-up')}ATS 导入</button>`:''}<button class="flat" data-people>查看候选人 · ${r.candidates}</button></div>`:''}
 ${candidate?`<p class="hint">${esc(r.role)} · ${esc(m.source)} ${esc(m.code)}${r.due?' · 面试 '+fmt(r.due):''}</p>`:''}
 ${law?source(m):''}
 ${contract?`<p class="hint">合同版本 · ${esc(m.reference)}</p>`:''}
 ${m.proof?`<p class="quiet">授权依据 · ${esc(m.proof)}</p>`:''}
 <details class="sv-card" ${law?'open':''}><summary>${bodyLabels[k]}</summary><div class="copy-text sv-text" data-original>${esc(r.body)}</div></details>
 ${r.analysis?`<div class="copy-text inset sv-analysis">${esc(r.analysis)}</div>`:''}
 <p class="hint">${instruction[k]}</p>
 ${candidate&&!archived?panelForm('draft','沟通草稿',area('body','核对后可由经办人自行使用','rows="4" maxlength="4000"',r.draft),'保存草稿',false)+
 panelForm('appointment',r.due?'调整面试时间':'预约面试',field('due','面试时间','type="datetime-local" required')+area('body','预约方式和经办说明','maxlength="4000"')+'<p class="quiet">只登记已与候选人确认的时间，不会向外发送邀请。</p>','登记预约'):''}
 ${!contract&&r.status!=='已撤回'?panelForm('status',law?'撤回法规依据':'更新进度',`<label class="field">目标状态<select name="status" required><option value="">请选择</option>${statuses.map(s=>option(s,s)).join('')}</select></label>${area('body','变更说明','maxlength="4000"')}${r.due?'<p class="quiet">变更进度后将结束当前预约。</p>':''}`,'确认变更'):''}
 ${contract?panelForm('evidence','提交条款依据',`<label class="field">合同原文<textarea data-original-selection readonly rows="5">${esc(r.body)}</textarea></label>
 <button type="button" class="btn sm" data-quote>引用选中的合同原文</button>${area('quote','待复核条款','maxlength="1600"')}
 <div class="row"><div class="summary"><input aria-label="查找法规" data-term placeholder="输入法规名称或关键词"></div><button type="button" class="btn sm" data-law-search>查找法规</button></div>
 <label class="field">有效期内的依据<select name="law" required><option value="">请先查找并选择</option></select></label>
 <div data-law-preview class="stack thin"></div>
 ${area('citation','引用法规原文','maxlength="1600"')}${area('body','核实事项及适用理由','maxlength="4000"')}`,'提交复核'):''}
 ${contract&&r.status==='待复核'?panelForm('review','登记专业复核意见',`<label class="field">处理结果<select required name="decision"><option value="">请选择</option><option>需补充</option><option>复核已记录</option></select></label>${area('body','复核人员、意见与后续行动','maxlength="4000"')}`,'保存复核意见'):''}
 ${panelForm('note','补充工作记录',area('body','记录内容','maxlength="4000"'),'保存记录',false)}
 <h3>处理记录</h3><div>${history}</div>
 ${archived?'<div><button class="flat danger" data-erase>删除归档资料</button></div>':''}`)
 if(role){
  if(r.status==='招聘中'){
   query('[data-person]').onclick=()=>editor('candidate',r)
   query('[data-import]').onclick=()=>editor('ats',r)
  }
  query('[data-people]').onclick=guard(()=>view('candidate',r))
 }
 if(contract){
  const form=query('[data-action=evidence]'),law=form.elements.law,preview=query('[data-law-preview]')
  query('[data-quote]').onclick=()=>{
   const raw=query('[data-original-selection]')
   const selection=raw.value.slice(raw.selectionStart,raw.selectionEnd)
   if(!selection||selection.length>1600)return toast('请选中 1 至 1600 字原文','error')
   form.elements.quote.value=selection
  }
  query('[data-law-search]').onclick=guard(async()=>{
   const result=await api('/services/cases?kind=law&status='+encodeURIComponent('已登记')+'&q='+encodeURIComponent(query('[data-term]').value))
   const active=result.items.filter(x=>x.validity==='登记有效期内')
   law.innerHTML=option('','请选择')+active.map(x=>option(x.id,x.title+' · '+x.meta.article)).join('')
   preview.textContent=active.length?'显示前 50 条记录中有效的依据，请核对地区和版本。':'未找到有效依据，请先登记或调整关键词。'
   form.elements.citation.value=''
  })
  law.onchange=guard(async()=>{
   preview.replaceChildren()
   form.elements.citation.value=''
   if(!law.value)return
   const ref=await api('/services/cases/'+law.value)
   if(!preview.isConnected)return
   preview.innerHTML=`${source(ref.meta)}<div class="copy-text inset sv-text">${esc(ref.body)}</div>`
   if(ref.body.length<=1600)form.elements.citation.value=ref.body
   icons()
  })
 }
 panel.querySelectorAll('[data-action]').forEach(form=>form.onsubmit=guard(async()=>{
  const b={...value(form),action:form.dataset.action,version:r.version,confirm:form.elements.confirm?.checked}
  if(b.due)b.due=Date.parse(b.due)/1000
  await post('/cases/'+id+'/progress',b)
  toast('已保存处理记录')
  if(!form.isConnected)return
  await list()
  if(selected===id)await detail(id)
 }))
 if(archived)query('[data-erase]').onclick=guard(async()=>{
  if(!confirm('确认永久删除该候选人资料和全部处理记录？删除后无法通过工作台恢复。'))return
  await api('/services/cases/'+id+'?version='+r.version,{method:'DELETE'})
  toast('已删除该候选人资料')
  await view('candidate',parent)
 })
 reveal()
}
}
