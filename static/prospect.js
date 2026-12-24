const sourceNames={local:'离线整理',qcc:'企查查',company:'授权企业库',social:'授权社媒'}
const kinds={comments:'评论',works:'作品',business:'企业'}
const demo='@体验店A：咖啡机多少钱？\n@体验店A：下周想预约演示，有现货吗？\n@门店B：暂不采购\n@门店C：确定采购三台，能否本月送达？\n@门店D：不要再联系'
const ratio=(a,b)=>b?Math.round(100*a/b)+'%':'—'

export async function prospect(root,{api,esc,toast,user,users,fmt,jump,icons}){
 const $=s=>root.querySelector(s)
 const read=path=>api('/prospect'+path)
 const send=(path,body,method='POST')=>api('/prospect'+path,{method,body})
 const admin=user.role==='admin'
 const options=(entries,value)=>Object.entries(entries).map(([k,v])=>`<option value="${esc(k)}" ${String(value)===k?'selected':''}>${esc(v)}</option>`).join('')
 const button=(action,label,css='btn')=>`<button type="button" data-pro="${action}" class="${css}">${label}</button>`
 const budget=q=>`<span class="tag gray">团队今日检索 ${q.used} / ${q.limit} 次</span>`
 let index, id=0, tab='商机检索', page=1, q='', mode='', data, busy=false
 let selection=new Set(), targetOwner=''
 root.className='prospect stack'
 function frame(html){
  root.innerHTML=`<div class="row between"><div class="tabs-flow">${['商机检索','成交话术'].map(t=>button(t,t,t===tab?'on':'')).join('')}</div>
    ${tab==='商机检索'?button('new','＋ 新建方案'):jump('knowledge','打开知识库','book-open-text')}</div>${html}`
  icons()
 }
 function reset(){
  page=1;q='';mode='';targetOwner='';selection.clear()
 }
 async function start(wanted){
  index=await read('')
  id=wanted??index.plans[0]?.id??0
  reset()
  if(id)return load()
  frame(`<div class="workspace"><section class="card pad stack">
   <div class="row between"><h2>新建检索方案</h2>${budget(index.quota)}</div>
   <label class="field">一句话描述目标<input name="need" maxlength="240" placeholder="例如，帮我找成都需要采购咖啡机的咖啡店"></label>
   <div class="grid2">
    <label class="field">数据来源<select name="source">${options(Object.fromEntries(Object.entries(sourceNames).map(([k,v])=>[k,v+(index.configured[k]?'':' · 未配置')])),'local')}</select></label>
    <label class="field">内容类型<select name="kind">${options(kinds,'comments')}</select></label>
    <label class="field">地区<input name="region" maxlength="40" placeholder="可选，如成都"></label>
    <label class="field">平台名称<input name="platform" maxlength="40" placeholder="查询社媒时必填"></label>
   </div>
   <div class="row between">${button('suggest','生成检索词')}<span class="hint">本机提取，保存前可修改</span></div>
   <label class="field">检索词<input name="words" placeholder="最多 6 组，用逗号隔开"></label>
   <div class="row">${button('save','保存方案','btn primary')}${button('example','载入示例')}</div>
   <p class="hint">保存不会调用外部平台。选择离线整理后，可粘贴评论或导入已获授权的表格。</p>
  </section><div class="stack"><section class="card pad stack"><h3>已保存的方案</h3>
  ${index.plans.map(p=>`<button type="button" class="t-row" data-pro="open" data-id="${p.id}"><span class="summary">${esc(p.need)}<br><span class="hint">${sourceNames[p.source]} · ${esc(p.creator)}</span></span><span class="tag">${p.count} 条</span></button>`).join('')||'<p class="muted">还没有方案。点击「载入示例」可直接体验评论整理和意向复核。</p>'}
  </section><section class="card pad stack thin"><h3>数据使用范围</h3><p class="hint">请仅整理企业有权处理的内容。检索结果须先标注意向，再选择是否转入客户管理。入库不会授予营销权限。</p></section></div></div>`)
 }
 function sourceChanged(){
  const s=$('[name=source]').value
  $('[name=kind]').innerHTML=options(s==='local'?kinds:s==='social'?{comments:'评论',works:'作品'}:{business:'企业'})
  $('[name=platform]').disabled=['qcc','company'].includes(s)
 }
 function inputData(){
  return Object.fromEntries(['need','source','kind','region','platform'].map(k=>[k,$('[name='+k+']').disabled?'':$('[name='+k+']').value.trim()]))
 }
 async function suggest(){
  const result=await send('/suggest',inputData())
  $('[name=region]').value=result.region
  $('[name=words]').value=result.keywords.join('，')
 }
 function controls(p){
  if(p.source==='local')return `<label class="field">原始记录<textarea id="prospect-text" placeholder="每行一条，使用 @账号：内容 标识同一人的多轮评论"></textarea></label>
   <div class="row"><input aria-label="导入 CSV 或 Excel" id="prospect-file" type="file" accept=".csv,.xlsx"><a href="/api/template">下载模板</a></div>
   <div class="row">${button('collect','整理商机','btn primary')}${p.kind==='comments'?button('paste','载入示例'):''}</div>
   <p class="hint">表格与粘贴内容二选一。企业记录请使用含企业名称的表格。相同平台内，用 @账号 或「社媒账号」合并多轮评论。</p>`
  const configured=index.configured[p.source]
  return `<div class="grid2"><label class="field">查询范围<select id="prospect-word"><option value="">全部检索词 · ${p.keywords.length} 次</option>${options(Object.fromEntries(p.keywords.map(w=>[w,w])))}</select></label>
   <label class="field">页码<input id="prospect-page" type="number" min="1" max="100" value="1"></label></div>
   ${configured?`<div class="row">${button('search','执行检索','btn primary')}<span class="hint">每个词每页扣减 1 次预算</span></div>`:'<div class="inset hint">此接口未配置，请联系管理员开通授权，或新建离线方案。</div>'}
   ${p.source==='social'?`<p class="hint">第一页使用增量游标，其余页面按页码查询。定时按所有检索词读取一页，失败后暂停。</p>
   ${admin&&configured?`<div class="row"><select aria-label="定时间隔" id="prospect-schedule">${options({0:'关闭定时',30:'每 30 分钟',60:'每小时',180:'每 3 小时',360:'每 6 小时',1440:'每天'},p.interval_min)}</select>${button('schedule','保存定时')}</div>`:''}
   ${p.interval_min?`<div class="hint">下次检索 ${fmt(p.next_run)}</div>`:''}`:''}`
 }
 function metric(title,value){
  return `<div class="inset"><div class="quiet">${title}</div><h2>${value}</h2></div>`
 }
 async function load(example=false){
  data=await read('/plans/'+id+'?'+new URLSearchParams({page,q,mode}))
  const {plan:p,stats:s,history,quota}=data
  const count=s.tp+s.fp+s.fn+s.tn
  const switcher=index.plans.map(t=>`<option value="${t.id}" ${t.id===id?'selected':''}>#${t.id} · ${esc(t.need)} · ${esc(t.creator)}</option>`).join('')
  frame(`<div class="row"><select aria-label="切换检索方案" id="prospect-switch">${switcher}</select>${budget(quota)}${button('refresh','刷新')}${button('delete','删除方案','flat danger')}</div>
  <div class="grid2"><section class="card pad stack thin">
   <div class="row between"><h3>${sourceNames[p.source]} · ${kinds[p.kind]}</h3><span class="hint">${esc([p.region,p.platform].filter(Boolean).join(' · '))}</span></div>
   <div class="row">${p.keywords.map(w=>`<span class="tag">${esc(w)}</span>`).join('')}</div>
   ${controls(p)}
  </section><section class="card pad stack">
   <div class="row between"><h3>意向复核</h3><span class="hint">已标注 ${count} / ${s.n} 条</span></div>
   <div class="grid2">${metric('高意向 ≥ 70 分',s.hot)}${metric('判断准确率',ratio(s.tp+s.tn,count))}${metric('高意向精确率',ratio(s.tp,s.tp+s.fp))}${metric('有效召回率',ratio(s.tp,s.tp+s.fn))}</div>
   <div class="hint">命中 ${s.tp} · 误判 ${s.fp} · 漏判 ${s.fn} · 正确排除 ${s.tn}<br>仅按本方案已标注样本计算。企业与作品不推断购买意向，需人工判断。</div>
   ${history.length?`<details><summary>近期检索 · ${esc(history[0].outcome)}</summary><div class="scroll-flow">${history.map(r=>`<p class="hint">${fmt(r.created)} · ${esc(r.keyword)} 第 ${r.page} 页 · ${r.outcome} ${r.total!=null?'返回 '+r.total+' 条，新增 '+r.added+' 条':''} ${r.matches!=null?'共匹配 '+r.matches+' 条':''}</p>`).join('')}</div></details>`:''}
  </section></div><section class="card pad stack" id="prospect-list"></section>`)
  if(example&&$('#prospect-text'))$('#prospect-text').value=demo
  drawList()
 }
 function drawList(){
  const {items,total}=data
  const refs=items.filter(r=>selection.has(r.id))
  const ready=refs.filter(r=>r.label==='有效'&&!r.imported&&!r.blocked)
  $('#prospect-list').innerHTML=`<div class="row between"><h3>候选商机 <span class="hint">${total} 条</span></h3>
  <div class="row"><input id="prospect-q" type="search" maxlength="120" placeholder="搜索商机和原文" value="${esc(q)}">
  <select aria-label="筛选商机" id="prospect-mode">${options({'':'全部',hot:'高意向',new:'待标注',yes:'有效',no:'无效',errors:'误判和漏判',blocked:'拒绝联系',imported:'已入库'},mode)}</select>${button('filter','筛选')}</div></div>
  ${items.length?`<div class="row inset"><label class="row"><input type="checkbox" id="prospect-all" ${refs.length===items.length?'checked':''}>本页全选</label>
   ${button('有效','标为有效','btn sm')}${button('无效','标为无效','btn sm')}${button('清除','清除标注','flat')}
   ${admin?`<select aria-label="客户负责人" id="prospect-owner"><option value="">按默认规则分配</option>${options(Object.fromEntries(users.filter(u=>u.active).map(u=>[u.id,u.name])),targetOwner)}</select>`:''}
   ${button('入库','有效商机入库（'+ready.length+'）','btn primary')}</div>
   <div class="hint">已选 ${refs.length} 条。仅已标注有效且未拒绝联系的记录可入库，联系方式授权另行核对。</div>
   ${items.map(r=>`<div class="job"><input type="checkbox" aria-label="选择商机 ${r.id}" data-candidate="${r.id}" ${selection.has(r.id)?'checked':''}>
   <div class="stack"><div class="row"><strong>${esc(r.data.company||r.data.name||r.data.channel_id||'未署名')}</strong><span class="hint">${esc([r.data.city,r.data.source,r.data.phone].filter(Boolean).join(' · '))}</span>
   <span class="tag ${r.score>=70?'gold':'gray'}">${r.score} 分</span>${r.label?`<span class="tag">${r.label}</span>`:''}${r.blocked?'<span class="danger">拒绝联系</span>':''}
   ${r.lead?jump('leads','查看客户','arrow-right',{id:r.lead},'flat'):r.imported?'已入库':''}</div>
   <p class="copy-text">${esc(r.data.note.slice(0,200))}</p><p class="hint">${esc(r.reason)}</p>
   <details><summary>查看依据与来源 · ${r.turns.length} 条</summary>${r.turns.map(t=>`<div class="inset"><p class="quiet">${esc([fmt(t.timestamp),t.keyword,t.page?'第 '+t.page+' 页':'本地导入',t.ref,t.url].filter(Boolean).join(' · '))}</p><p class="copy-text">${esc(t.text)}</p></div>`).join('')}</details></div></div>`).join('')}
   <div class="row right">${page>1?button('prev','上一页'):''}第 ${page} 页${page*20<total?button('next','下一页'):''}</div>`:'<div class="empty-flow">暂无匹配商机。先整理数据，或调整筛选条件。</div>'}`
  icons()
 }
 async function plays(){
  const [customers,records]=await Promise.all([api('/leads?stage='+encodeURIComponent('已成交')+'&limit=500'),read('/plays')])
  frame(`<div class="split"><section class="card pad stack"><h3>提炼成交经验</h3>
   <p class="hint">从已成交客户最近的真实对话中提取最多 5 组问答，按异议分类并初步脱敏。仅在本机处理。</p>
   <label class="field">已成交客户<select id="prospect-lead"><option value="">请选择</option>${customers.items.filter(r=>r.permission!=='已拒绝').map(r=>`<option value="${r.id}">#${r.id} ${esc(r.company||r.name||r.channel_id)}</option>`).join('')}</select></label>
   <label class="field">授权依据<input id="prospect-proof" maxlength="200" placeholder="如已签内部经验复用同意书，编号 A001"></label>
   <label class="row"><input id="prospect-grant" type="checkbox">已获客户授权，允许提炼为内部话术</label>
   <div class="row">${button('extract','提炼并送审','btn primary')}${jump('leads','客户管理','arrow-right')}</div>
   <p class="hint">请在客户档案记录「客户消息」及「已人工回复」。管理员核对后可将通用答法加入「话术」，供销售内部参考。</p>
  </section><section class="card pad stack"><h3>话术审核记录</h3>
   ${records.map(r=>`<details class="inset" data-play="${r.id}" ${r.id===records[0].id?'open':''}><summary>${esc(r.title)} · ${r.status}</summary><div class="stack thin">
   <div class="row">${jump('leads','源客户 #'+r.lead,'arrow-right',{id:r.lead},'flat')}<span class="quiet">${fmt(r.created)} · 事件 ${esc(r.evidence)}</span></div>
   <p class="hint">授权依据 · ${esc(r.proof)}</p>
   ${admin&&r.status==='待审核'?`<label class="field">标题<input name="title" maxlength="100" value="${esc(r.title)}"></label>
   <label class="field">编辑复用内容<textarea name="body" rows="9" maxlength="6000">${esc(r.body)}</textarea></label>
   <label class="field">审核意见<input name="note" maxlength="240" placeholder="驳回时必填"></label>
   <label class="row"><input type="checkbox" name="checked">已复核授权，删除身份、地址及敏感交易信息</label>
   <div class="row">${button('通过','通过并入库','btn primary')}${button('驳回','驳回')}</div>`:`<p class="copy-text">${esc(r.body)}</p><p class="hint">${esc(r.note)} ${r.doc?'知识库 #'+r.doc:''}</p>`}
   </div></details>`).join('')||'<div class="empty-flow">还没有提交的成交话术。</div>'}
  </section></div>`)
 }
 async function handle(a,el){
  const path='/plans/'+id
  if(a==='成交话术'){tab=a;return plays()}
  if(a==='商机检索'){tab=a;return start()}
  if(a==='new')return start(0)
  if(a==='open')return start(Number(el.dataset.id))
  if(a==='suggest')return suggest()
  if(a==='example'){
   $('[name=source]').value='local';sourceChanged()
   $('[name=need]').value='寻找成都需要采购咖啡机的咖啡店'
   $('[name=platform]').value='演示评论'
   $('[name=region]').value='成都'
   return suggest()
  }
  if(a==='save'){
   if(!$('[name=words]').value.trim())await suggest()
   const result=await send('/plans',{...inputData(),keywords:$('[name=words]').value.split(/[,，、;；]/).map(t=>t.trim()).filter(Boolean)})
   const withDemo=$('[name=platform]').value==='演示评论'
   index=await read('');id=result.id;reset();return load(withDemo)
  }
  if(a==='paste'){$('#prospect-text').value=demo;return}
  if(a==='delete'){
   if(!confirm('删除本方案及其候选商机？已入库客户保留。'))return
   await send(path,{},'DELETE');return start()
  }
  if(a==='search'||a==='collect'){
   let result
   if(a==='collect'){
    const file=$('#prospect-file').files[0],text=$('#prospect-text').value.trim()
    if(file&&text)throw new Error('请只保留文件或粘贴内容中的一项')
    if(file){
     const body=new FormData();body.append('file',file)
     const rows=await api('/import',{method:'POST',body})
     result=await send(path+'/local',{rows})
    }else result=await send(path+'/local',{text})
   }else{
    result=await send(path+'/search',{page:$('#prospect-page').value,keyword:$('#prospect-word').value})
   }
   toast('新增 '+result.added+' 条，更新 '+result.updated+' 条，重复 '+result.skipped+' 条')
   reset();return load()
  }
  if(a==='schedule'){
   await send(path+'/schedule',{interval_min:$('#prospect-schedule').value},'PUT')
   toast('已更新定时设置');return load()
  }
  if(['filter','next','prev','refresh'].includes(a)){
   if(a==='filter'){q=$('#prospect-q').value;mode=$('#prospect-mode').value;page=1}
   if(a==='prev')page--
   if(a==='next')page++
   selection.clear();return load()
  }
  if(['有效','无效','清除','入库'].includes(a)){
   const items=data.items.filter(r=>selection.has(r.id)&&(a!=='入库'||(r.label==='有效'&&!r.blocked&&!r.imported))).map(({id,version})=>({id,version}))
   if(!items.length)throw new Error(a==='入库'?'请先勾选并标注有效商机':'请勾选商机')
   const result=await send(path+'/review',{items,action:a,owner:$('#prospect-owner')?.value})
   toast(a==='入库'?'已入库 '+result.added+' 条，跳过重复 '+result.skipped+' 条':result.skipped?'已跳过拒绝联系的 '+result.skipped+' 条，其余标注已更新':'已更新标注')
   if(a==='入库')selection.clear()
   if(mode)page=1
   return load()
  }
  if(a==='extract'){
   await send('/plays',{lead:$('#prospect-lead').value,proof:$('#prospect-proof').value,authorized:$('#prospect-grant').checked})
   toast('已提炼，等待管理员复核');return plays()
  }
  if(a==='通过'||a==='驳回'){
   const box=el.closest('[data-play]'),field=k=>box.querySelector('[name='+k+']')
   await send('/plays/'+box.dataset.play,{action:a,title:field('title').value,body:field('body').value,note:field('note').value,checked:field('checked').checked},'PUT')
   toast(a==='通过'?'已加入内部话术':'已驳回');return plays()
  }
 }
 async function act(a,el){
  if(busy)return
  busy=true;el.disabled=true;root.setAttribute('aria-busy','true')
  try{await handle(a,el)}
  catch(error){toast(error.message,'error')}
  finally{busy=false;el.disabled=false;root.removeAttribute('aria-busy')}
 }
 root.onclick=e=>{
  const el=e.target.closest('[data-pro]')
  if(el)act(el.dataset.pro,el)
 }
 root.onchange=e=>{
  const el=e.target
  if(el.name==='source')sourceChanged()
  if(el.id==='prospect-owner')targetOwner=el.value
  if(el.id==='prospect-switch'){el.dataset.id=el.value;act('open',el)}
  if(el.id==='prospect-all'){selection=new Set(el.checked?data.items.map(r=>r.id):[]);drawList()}
  if(el.dataset.candidate){selection[el.checked?'add':'delete'](Number(el.dataset.candidate));drawList()}
 }
 await start()
}
