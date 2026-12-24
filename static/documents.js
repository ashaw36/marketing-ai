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
  const {items,units,gaps}=await api('/documents')
  root.innerHTML=`<div class="stack jw-documents">
  <section class="card pad stack"><div class="row between"><h3>资料范围与版本 · ${items.length}</h3><button class="btn" data-jump="knowledge">编辑知识库</button></div>
  <p class="hint">到期后自动停止问答和引用。公开客服及营销资料面向全员，敏感资料请在首次入库时指定访问范围。</p>
  <input type="search" class="doc-search" placeholder="搜索资料标题或分类" aria-label="搜索资料标题或分类">
  <div class="doc-list">${items.map(d=>`<details data-doc="${d.id}"><summary><b>${esc(d.title)}</b> <span class="tag gray">${esc(d.category)}</span> <span class="tag">${esc(badge(d))}</span><span class="hint">v${d.version}</span></summary>
   <div class="stack inset"><p class="muted">${esc(d.author)} · 更新于 ${time(d.created)} · ${d.expires?time(d.expires)+' 到期':'长期有效'}</p>
   ${admin?`<form class="row"><label class="field">访问范围<select name="scope">${[['team','企业全员'],['unit','指定部门或岗位'],['admin','仅管理员']].map(([v,n])=>'<option value="'+v+'" '+(d.scope===v?'selected':'')+'>'+n+'</option>').join('')}</select></label>
   <label class="field">部门或岗位<input name="unit" maxlength="40" value="${esc(d.unit)}" placeholder="与成员分组一致"></label>
   <label class="field">截止时间，留空为长期<input type="datetime-local" name="expires" value="${local(d.expires)}"></label>
   <button class="btn primary">更新范围</button></form>
   <div class="row"><button class="btn history">查看历史版本</button></div><div class="doc-revs"></div>`:''}
   </div></details>`).join('')||'<div class="empty-flow">暂无资料，先在企业知识库导入文档。</div>'}</div>
  </section>
  <div class="jw-doc-grid">
   <section class="card pad stack"><h3>待补充的问题 · ${gaps.length}</h3><div class="hint">知识库问答未检索到引用时会记录问题的前 300 字。管理员可以复核并关闭。</div>
   ${gaps.map(g=>`<article class="inset stack"><p>${esc(g.question)}</p><div class="row between"><span class="hint">${esc(member(g.author))} · ${fmt(g.created)} · ${g.hits} 次</span>${admin?'<button class="btn sm" data-resolve="'+g.id+'">标为已处理</button>':''}</div></article>`).join('')||'<p class="muted">当前没有待补充的问题</p>'}</section>
   ${admin?`<section class="card pad stack"><h3>成员资料权限</h3><p class="hint">每位成员设置一个部门或岗位，按名称精确匹配。留空仅能读取全员资料。管理员可管理全部资料。</p>
   ${users.filter(u=>u.active&&u.role!=='admin').map(u=>`<form class="row" data-unit="${u.id}"><label class="field">${esc(u.name)}<input maxlength="40" name="unit" value="${esc(units.find(r=>r.user===u.id)?.unit)}" placeholder="例如，华南销售"></label><button class="btn">保存</button></form>`).join('')||'<button class="btn" data-jump="settings">添加团队成员</button>'}</section>`:''}
  </div></div>`
  get('.doc-search').oninput=e=>root.querySelectorAll('[data-doc]').forEach(el=>el.hidden=!el.querySelector('summary').textContent.toLowerCase().includes(e.target.value.toLowerCase().trim()))
  if(!admin)return
  root.querySelectorAll('[data-unit]').forEach(f=>f.onsubmit=e=>{e.preventDefault();post('units',{user:f.dataset.unit,unit:f.elements.unit.value},e.submitter)})
  root.querySelectorAll('[data-resolve]').forEach(b=>b.onclick=()=>post('resolve',{id:b.dataset.resolve},b))
  for(const d of items){
   const el=get('[data-doc="'+d.id+'"]')
   el.querySelector('form').onsubmit=e=>{
    e.preventDefault()
    const b=Object.fromEntries(new FormData(e.target))
    post('policy',{...b,id:d.id,version:d.version,expires:b.expires?Date.parse(b.expires)/1000:0},e.submitter)
   }
   el.querySelector('.history').onclick=async()=>{
    try{
     const rows=await api('/documents/history/'+d.id)
     const box=el.querySelector('.doc-revs')
     box.innerHTML=rows.map(r=>`<details><summary>v${r.version} · ${esc(r.title)} · ${esc(r.category)} · ${esc(r.actor)} · ${time(r.created)}</summary><article>${esc(r.body)}</article><button class="btn" data-rev="${r.id}">恢复此版标题和正文</button></details>`).join('')||'<p class="muted">尚无旧版本</p>'
     box.querySelectorAll('button').forEach(b=>b.onclick=()=>{if(confirm('保留现有分类、范围与有效期，恢复旧版标题和正文？'))post('rollback',{history:b.dataset.rev,version:d.version},b)})
    }catch(e){toast(e.message,'error')}
   }
  }
 }
 await draw()
}
