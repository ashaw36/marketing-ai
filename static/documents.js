import {audienceLabel,libraryLabel} from './knowledge.js'

export async function documents(root,{api,esc,toast,fmt,user,users}){
 const admin=user.role==='admin'
 const time=t=>new Date(t*1000).toLocaleString('zh-CN',{hour12:false})
 const local=t=>t?new Date((t-new Date(t*1000).getTimezoneOffset()*60)*1000).toISOString().slice(0,16):''
 const badge=d=>d.expires&&d.expires<=Date.now()/1000?'已下架':d.scope==='team'?'全员':d.scope==='unit'?d.unit:'仅管理员'
 const member=id=>users.find(u=>u.id===id)?.name||'成员'
 const get=s=>root.querySelector(s)
 async function post(path,b,button){
  button.disabled=true
  try{await api('/documents/'+path,{method:'POST',body:b});toast('已更新');await draw()}
  catch(e){toast(e.message,'error')}
  finally{button.disabled=false}
 }
 async function draw(){
  const search=get('.doc-search')?.value||''
  const library=get('.doc-library')?.value||''
  const [{items,units,gaps},{libraries}]=await Promise.all([api('/documents'),api('/documents/libraries')])
  if(items.some(d=>d.library==='other'))libraries.push({id:'other',name:'其他资料'})
  function policy(d){
   const rule=d.library==='blocked'
   const fixed=rule||d.audience!=='internal'
   return `${rule&&!d.triggers.length?'<p class="hint">旧版规则尚未生效，请在禁止回答知识库补充触发词。</p>':''}
    ${fixed?'<p class="hint">'+(rule?'规则仅限管理员维护。':'公开资料面向全员。如需缩小范围，请先在知识库将使用场景改为「仅内部」。')+'</p>':''}
    <form class="row"><label class="field">访问范围<select name="scope" ${fixed?'disabled':''}>${[['team','企业全员'],['unit','指定部门或岗位'],['admin','仅管理员']].map(([v,n])=>'<option value="'+v+'" '+(d.scope===v?'selected':'')+'>'+n+'</option>').join('')}</select></label>
    <label class="field" ${d.scope==='unit'?'':'hidden'}>部门或岗位<input name="unit" maxlength="40" value="${esc(d.unit)}" placeholder="与成员分组一致"></label>
    <label class="field">截止时间，留空为长期<input type="datetime-local" name="expires" value="${local(d.expires)}"></label>
    <button class="btn primary">更新范围</button></form>
    <div class="row"><button class="btn history">查看历史版本</button>
    ${!d.expires||d.expires>Date.now()/1000?'<button class="btn" data-jump="knowledge" data-arg="'+esc(JSON.stringify({library:d.library,doc:d.id}))+'">查看'+(rule?'规则':'资料')+'</button>':''}</div><div class="doc-revs"></div>`
  }
  root.innerHTML=`<div class="stack jw-documents">
  <section class="card pad stack"><div class="row between"><h3>资料范围与版本 · ${items.length}</h3><button class="btn" data-jump="knowledge">编辑知识库</button></div>
  <p class="hint">到期后资料停止引用，禁止回答规则停止拦截。管理员可清空截止时间或设置新的截止时间以重新启用。</p>
  <div class="doc-filters"><input type="search" class="doc-search" placeholder="搜索标题、类别或使用场景" aria-label="搜索资料">
   <select class="doc-library" aria-label="按知识库筛选"><option value="">全部知识库</option>${libraries.filter(l=>admin||l.id!=='blocked').map(l=>'<option value="'+esc(l.id)+'">'+esc(l.name)+'</option>').join('')}</select></div>
  <div class="doc-list">${items.map(d=>`<details data-doc="${d.id}" data-library="${esc(d.library)}"><summary><b>${esc(d.title)}</b> <span class="tag gray">${esc(libraryLabel(d,libraries))}</span> <span class="tag">${esc(badge(d))}</span><span class="tag gray">${audienceLabel(d)}</span><span class="hint">v${d.version}</span></summary>
   <div class="stack inset"><p class="muted">${esc(d.author)} · 更新于 ${time(d.created)} · ${d.expires?time(d.expires)+' 到期':'长期有效'}</p>
   ${admin?policy(d):''}
   </div></details>`).join('')}<p class="empty-flow" hidden>${items.length?'没有匹配的资料。':'暂无可查阅的资料。'}</p></div>
  </section>
  <div class="jw-doc-grid">
   <section class="card pad stack"><h3>待补充的问题 · ${gaps.length}</h3><div class="hint">知识库问答未检索到引用时会记录问题的前 300 字。管理员可以复核并关闭。</div>
   ${gaps.map(g=>`<article class="inset stack"><p>${esc(g.question)}</p><div class="row between"><span class="hint">${esc(member(g.author))} · ${fmt(g.created)} · ${g.hits} 次</span>${admin?'<button class="btn sm" data-resolve="'+g.id+'">标为已处理</button>':''}</div></article>`).join('')||'<p class="muted">当前没有待补充的问题</p>'}</section>
   ${admin?`<section class="card pad stack"><h3>成员资料权限</h3><p class="hint">每位成员设置一个部门或岗位，按名称精确匹配。留空仅能读取全员资料。管理员可管理全部资料。</p>
   ${users.filter(u=>u.active&&u.role!=='admin').map(u=>`<form class="row" data-unit="${u.id}"><label class="field">${esc(u.name)}<input maxlength="40" name="unit" value="${esc(units.find(r=>r.user===u.id)?.unit)}" placeholder="例如，华南销售"></label><button class="btn">保存</button></form>`).join('')||'<button class="btn" data-jump="settings">添加团队成员</button>'}</section>`:''}
  </div></div>`
  const query=get('.doc-search'),group=get('.doc-library')
  query.value=search
  if(libraries.some(l=>l.id===library))group.value=library
  function filter(){
   const word=query.value.toLowerCase().trim()
   root.querySelectorAll('[data-doc]').forEach(el=>{
    el.hidden=!!((group.value&&el.dataset.library!==group.value)||!el.querySelector('summary').textContent.toLowerCase().includes(word))
   })
   get('.doc-list .empty-flow').hidden=!!get('[data-doc]:not([hidden])')
  }
  query.oninput=group.onchange=filter
  filter()
  if(!admin)return
  root.querySelectorAll('[data-unit]').forEach(f=>f.onsubmit=e=>{e.preventDefault();post('units',{user:f.dataset.unit,unit:f.elements.unit.value},e.submitter)})
  root.querySelectorAll('[data-resolve]').forEach(b=>b.onclick=()=>post('resolve',{id:b.dataset.resolve},b))
  for(const d of items){
   const el=get('[data-doc="'+d.id+'"]')
   const form=el.querySelector('form')
   form.elements.scope.onchange=()=>{
    form.elements.unit.closest('label').hidden=form.elements.scope.value!=='unit'
    form.elements.unit.required=form.elements.scope.value==='unit'
   }
   form.elements.scope.onchange()
   form.onsubmit=e=>{
    e.preventDefault()
    const b=Object.fromEntries(new FormData(e.target))
    post('policy',{...b,scope:form.elements.scope.value,id:d.id,version:d.version,expires:b.expires?Date.parse(b.expires)/1000:0},e.submitter)
   }
   el.querySelector('.history').onclick=async()=>{
    try{
     const rows=await api('/documents/history/'+d.id)
     const box=el.querySelector('.doc-revs')
     const rule=d.library==='blocked'
     const content=rule?'规则名称、触发词和处理说明':'标题和正文'
     box.innerHTML=rows.map(r=>`<details><summary>v${r.version} · ${esc(r.title)} · ${esc(libraryLabel(r,libraries))} · ${audienceLabel(r)} · ${r.scope?esc(badge(r)):'旧版未记录范围'} · ${esc(r.actor)} · ${time(r.created)}</summary>
      ${rule?'<p class="hint">触发词 · '+esc(r.triggers.join('、')||'旧版未设置触发词，无法直接恢复')+'</p>':''}
      <article>${esc(r.body)}</article><button class="btn" data-rev="${r.id}" ${rule&&!r.triggers.length?'disabled':''}>恢复此版${content}</button></details>`).join('')||'<p class="muted">尚无旧版本</p>'
     box.querySelectorAll('button').forEach(b=>b.onclick=()=>{if(confirm('保留现有知识库、使用场景、范围与有效期，恢复旧版'+content+'？'))post('rollback',{history:b.dataset.rev,version:d.version},b)})
    }catch(e){toast(e.message,'error')}
   }
  }
 }
 await draw()
}
