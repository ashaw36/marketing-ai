// One dialog for the same actions from search results, CRM and saved lists.
const localTime = ms => new Date(ms - new Date(ms).getTimezoneOffset()*60000).toISOString().slice(0,16)
const unix = value => Math.floor(new Date(value).getTime()/1000)
const modes = {all:'全部标记',favorite:'我的收藏',target:'目标名单',map:'已查商家',review:'身份待核对',draft:'私信草稿'}

export async function openGrowth(root, entry, ctx) {
  const {api,go,toast,esc,fmt,user,users,accounts,config} = ctx
  const dialog = document.createElement('dialog')
  dialog.className = 'gw'
  dialog.setAttribute('aria-labelledby','gw-title')
  root.append(dialog)
  dialog.innerHTML = '<header><h2 id="gw-title">正在读取…</h2><button class="btn sm" data-gw="close" aria-label="关闭窗口">关闭</button></header><div class="gw-body"></div>'
  dialog.onclose = () => dialog.remove()
  dialog.showModal()
  const el = s => dialog.querySelector(s)
  const field = name => el('[name="'+name+'"]')
  const value = name => field(name)?.value.trim() || ''
  const post = (path,body) => api(path,{method:'POST',body})
  const btn = (code,label,primary=false,disabled=false) => `<button type="button" class="btn sm ${primary?'primary':''}" data-gw="${code}" ${disabled?'disabled':''}>${label}</button>`
  const opt = (k,v) => `<option value="${esc(k)}">${esc(v)}</option>`
  const accountOptions = rows => opt('','请选择账号')+rows.map(a=>opt(a.id,a.channel+' · '+a.name)).join('')
  const memberOptions = users.filter(u=>u.active).map(u=>opt(u.id,u.name)).join('')
  const hint = text => `<p class="hint">${esc(text)}</p>`
  const admin = user.role==='admin'
  const now = Date.now()
  let kind = entry.growthLead?'lead':'candidate', id = Number(entry.growthId||entry.growthLead)
  let mode = entry.growthList, page=1, query='', data, customer, preview, busy=false
  const start = entry.growthBatch?.split(',').filter(Boolean).map(Number)
  function render(title,html) {
    if (!dialog.open) return
    el('h2').textContent=title
    el('.gw-body').innerHTML=html
    dialog.scrollTop=0
  }
  function jump(to,params) { dialog.close();go(to,params) }
  function change() {
    root.dispatchEvent(new CustomEvent('growth-change',{detail:{id,kind,lead:data.lead,version:data.version,imported:data.imported}}))
  }
  async function list() {
    const result=await api('/growth/list?'+new URLSearchParams({mode,page,q:query}))
    render('我的获客记录',`<div class="row">${Object.entries(modes).map(([k,v])=>btn('filter-'+k,v,k===mode)).join('')}</div>
      <div class="gw-search"><input name="q" value="${esc(query)}" placeholder="查找客户、留言或标签" maxlength="100">${btn('search','搜索')}</div>
      <div class="gw-list">${result.items.map(x=>`<button class="gw-result" data-gw="open-${x.id}">
       <div><b>${esc(x.name)}</b> <span>${esc(x.platform)} · ${fmt(x.updated)}</span></div>
       <p>${esc(x.note||'暂无备注')}</p>
       <div class="row">${[x.favorite?'已收藏':'',x.target?'目标客户':'',x.imported?'已入池':'',x.blocked?'拒绝联系':'',...x.tags].filter(Boolean).map(t=>'<span class="tag">'+esc(t)+'</span>').join('')}</div>
      </button>`).join('')||hint(mode==='review'?'暂无待核对身份。':mode==='draft'?'暂无待提交的私信。自有咨询和命中意向的社媒评论入池后会自动拟稿。':'暂无记录。可在商家或企业详情中收藏、打标签或加入目标名单。')}</div>
      <div class="row between">${btn('prev','上一页',false,page<=1)}第 ${page} 页${btn('next','下一页',false,!result.more)}</div>`)
  }
  function analysis(r) {
    const report=r.report
    return `<section><h3>AI 客户分析</h3>
      <div class="gw-search"><input aria-label="本企业产品" name="product" maxlength="160" list="gw-products" placeholder="输入本企业产品或选择销售员工的产品" value="${esc(report.product||r.products[0]||'')}">
      <datalist id="gw-products">${r.products.map(t=>opt(t,t)).join('')}</datalist>${btn('analyze','生成分析',true)}</div>
      ${config.model?'<label class="gw-check"><input type="checkbox" name="model">使用已配置模型，提交遮盖联系方式后的备注、行业、意向分和产品资料</label>':hint('当前使用本地规则。配置模型后可选择 AI 深度分析。')}
      ${report.fields?`<div class="gw-analysis">${Object.entries(report.fields).map(([k,v])=>`<div><b>${esc(k)}</b><p>${esc(v)}</p></div>`).join('')}</div>
       ${hint((report.model?'模型分析':'本地规则')+' · '+fmt(report.created)+' · 已保存。实际需求、岗位和产品匹配需由销售核实。')}`:''}</section>`
  }
  function review(r) {
    const pending=r.review
    if(!pending)return ''
    const social=pending.kind==='social'
    const title=social?'手机号相同，平台身份待核对':pending.kind==='switchboard'?'不同企业共用电话，待核对':'同城同名企业，待核对'
    const intro=social?'请对照原留资表单与本次私信。确认关联后会保留两次咨询，电话授权不会用于私信。':
      '确认合并会保留来源和备注，原客户档案与授权不变。独立建档时，共用号码仅存为“共用总机”，不用于发送。'
    const evidence=pending.evidence
    const rows=pending.matches.map(m=>'<div class="gw-summary"><b>'+esc('#'+m.id+' · '+[m.company,m.name,m.city,m.phone,m.source].filter(Boolean).join(' · '))+
      '</b><p>'+esc(m.note||'暂无备注')+'</p>'+(m.blocked?hint('原客户已拒联或无效，关联后继续禁止触达。'):'')+
      btn('merge-'+m.id,social?'确认关联此客户':'合并至此客户',true)+'</div>').join('')
    const grant=social&&evidence?'<label class="gw-check"><input type="checkbox" name="grant">核验并单独登记本次 '+esc(r.platform)+' 授权</label>'+
      hint([r.account,evidence.scope,evidence.proof,'至 '+fmt(evidence.expires)].join(' · ')):
      social?hint('本次没有可登记的有效授权，需在客户档案中单独登记。'):''
    const noMatch=admin?'原始表单、账号或联系方式存在冲突，无法直接合并。请先核实客户档案。':'请管理员核对双方资料后处理。'
    return '<section><h3>'+title+'</h3>'+hint(intro)+(rows?grant+rows+(!social?btn('separate','保留为独立客户'):''):hint(noMatch))+'</section>'
  }
  function draft(r) {
    if (!r.draft) return ''
    const senders=accounts.filter(a=>a.channel===r.platform&&(!r.grant?.bound_account||r.grant.bound_account===a.id)&&(!r.account||a.remote_id===r.account))
    const source=({model:'模型拟稿',waiting:'本地草稿，等待模型处理',failed:'模型未完成，已保留本地草稿',rules:'本地规则拟稿'})[r.writing]
    return `<section><h3>社媒私信草稿</h3>${hint(source+' · 请核对沟通内容和授权范围。')}
      <textarea rows="3" name="dm" maxlength="1000" ${r.job?'readonly':''}>${esc(r.draft)}</textarea>
      ${r.job?hint('已提交任务 #'+r.job+'，请在私域与外呼中查看审核和投递状态。')+btn('campaign','查看审核队列'):`
        ${r.grant?hint('已登记授权 · '+r.grant.scope+' · 有效至 '+fmt(r.grant.expires)):hint('尚无匹配的渠道授权。请在客户档案核实账号、授权范围、依据和有效期。')}
        ${senders.length?'':hint('请先在空间设置登记对应的社媒账号。')}
        <div class="gw-columns"><label>私信账号<select name="sender">${accountOptions(senders)}</select></label><label>计划发送时间<input type="datetime-local" name="dmTime" value="${localTime(now+3600000)}"></label></div>
        <div class="row">${config.model?btn('rewrite','AI 重拟'):''}${btn('submit','提交管理员审核',true,!r.grant||!senders.length)}${btn('crm','查看渠道授权')}</div>
        ${config.model?hint('AI 重拟将向已配置模型提交遮盖常见联系方式后的咨询文本，请先确认可使用。'):''}${hint('管理员批准后按排期提交。未接通授权私信网关时仅可转人工处理。')}`}</section>`
  }
  async function detail(changed=false) {
    const prior=data
    const keep=changed&&field('dm')&&!data?.job ? {dm:field('dm').value,sender:value('sender'),dmTime:value('dmTime')} : null
    const r=data=await api('/growth/detail/'+kind+'/'+id)
    const d=r.data
    customer=r.lead?(await api('/leads/'+r.lead)).lead:null
    if(changed)change()
    if(!dialog.open)return
    const candidate=kind==='candidate'
    const canImport=!r.imported&&!r.blocked&&r.label!=='无效'&&(r.kind==='business'||r.label==='有效')
    const name=d.company||d.name||d.channel_id||'未署名客户'
    render(name,`<div class="row">${mode?btn('back','返回列表'):''}<span class="tag">${esc(d.source)}</span>
     <span class="tag gray">${r.score} 分</span>${r.blocked?'<span class="tag red">已拒联或无效</span>':''}
     ${customer?btn('crm','客户档案 #'+r.lead):''}${candidate&&r.exportable&&r.can_edit?`<a class="btn sm" download href="/api/growth/export/${id}">导出资料</a>`:''}</div>
     <div class="gw-summary"><b>${esc([d.company&&d.name,d.city,d.phone,d.channel_id,d.wechat].filter(Boolean).join(' · '))}</b>
     <p>${esc(d.note||'暂无备注')}</p>${hint(r.reason)}</div>
     ${review(r)}
     ${candidate&&r.can_edit?`<section><div class="row"><label class="gw-check"><input type="checkbox" name="favorite" ${r.favorite?'checked':''}>收藏</label>
       <label class="gw-check"><input type="checkbox" name="target" ${r.target?'checked':''}>加入目标名单</label>${btn('saved','查看名单')}</div>
       <div class="gw-search"><input aria-label="商机标签" name="tags" placeholder="客户标签，多个用逗号隔开" value="${esc(r.tags.join('，'))}">${btn('mark','保存标记')}</div>
       ${hint('入池时将标签追加到客户档案。移除档案标签需在客户档案中操作。'+(r.exportable?'':'当前记录不允许导出。'))}
       ${!customer&&!r.review?(r.imported?hint('已处理，关联客户已删除或由其他成员负责。'):canImport?`<div class="row">${admin?`<select name="owner" aria-label="入库分配">${opt('','按默认规则分配')+memberOptions}</select>`:''}${btn('import','确认有效并导入 CRM',true)}</div>
       ${hint('入池后可分配、创建拜访或加入授权回访计划。')}`:hint('需先在商机列表标为有效。拒联和无效记录不可入池。')):''}</section>`:''}
      ${draft(r)}
      ${customer&&!r.blocked?`<section><h3>下一步</h3>
       <div class="row">${btn('visit','创建拜访计划')}${btn('follow','创建跟进任务')}${btn('plan','加入授权回访计划',true)}</div>
       ${admin?`<div class="gw-search"><select name="assignee" aria-label="负责人">${memberOptions}</select>${btn('assign','分配业务员')}</div>`:''}
       <div class="gw-task" hidden><label>任务内容<input name="title" maxlength="230"></label>
       <label>计划时间<input type="datetime-local" name="due" value="${localTime(now+86400000)}"></label>${btn('create','确认创建',true)}</div></section>`:''}
      ${r.can_edit===false?'':analysis(r)}`)
    if(field('assignee'))field('assignee').value=String(customer.owner)
    if(field('sender')?.options.length===2)field('sender').selectedIndex=1
    if(keep&&field('sender')&&!r.job&&r.draft&&r.lead===prior.lead&&r.data.note===prior.data.note){
      if(keep.dm!==prior.draft)field('dm').value=keep.dm
      field('sender').value=keep.sender
      field('dmTime').value=keep.dmTime
    }
  }
  function plan(ids) {
    if(!ids?.length||ids.length>200)throw new Error('每次请选择 1–200 位客户')
    const available=accounts.filter(a=>!['数字人','朋友圈'].includes(a.channel))
    preview=null
    render('授权回访 · '+ids.length+' 位客户',`${!start?btn('detail','返回详情'):''}
      ${available.length?'':hint('还没有回访账号。请管理员先在空间设置登记渠道账号。')+btn('settings','查看设置')}
      <div class="gw-columns"><label>计划名称<input name="name" maxlength="100" value="客户需求回访"></label>
       <label>回访账号<select name="account">${accountOptions(available)}</select></label>
       <label>开始时间<input type="datetime-local" name="starts" value="${localTime(now+3600000)}"></label>
       <label>截止时间<input type="datetime-local" name="ends" value="${localTime(now+86400000*30)}"></label>
       <label>轮次<input type="number" name="rounds" min="1" max="12" value="1"></label>
       <label>间隔天数<input type="number" name="days" min="1" max="180" value="7"></label></div>
      <label>回访内容<textarea rows="3" maxlength="1000" name="body">您好，您之前咨询的需求还有哪些问题需要我们协助确认？</textarea></label>
      ${hint('只有授权覆盖全部轮次的客户会进入预选。计划和实际外发分别审核，客户回复或撤销授权后停止后续触达。')}
      ${btn('preview','核对授权与名单',true,!available.length)}<div class="gw-preview" aria-live="polite"></div>`)
    if(available.length===1)field('account').selectedIndex=1
    el('.gw-body').oninput=()=>{preview=null;const area=el('.gw-preview');if(area)area.replaceChildren()}
  }
  async function checkPlan() {
    if(!value('account'))throw new Error('请先选择回访账号')
    const body={ids:start||[data.lead],account:Number(value('account')),title:value('name'),body:value('body'),
      starts:unix(value('starts')),ends:unix(value('ends')),rounds:Number(value('rounds')),days:Number(value('days'))}
    const result=await post('/nurture/preview',body)
    preview={...body,picks:result.items.map(({id,version})=>({id,version}))}
    el('.gw-preview').innerHTML=`<h3>符合 ${result.items.length} 位 · 排除 ${result.excluded.length} 位</h3>
       ${result.items.map(x=>hint(x.name+' · '+x.scope+' · 至 '+fmt(x.expires))).join('')}
       ${result.excluded.map(x=>hint(x.name+' · '+x.reason)).join('')}
       ${btn('confirm','提交符合条件的客户审核',true,!result.items.length)}`
  }
  async function action(code) {
    if(code.startsWith('filter-')){mode=code.slice(7);page=1;query='';return list()}
    if(code.startsWith('open-')){kind='candidate';id=Number(code.slice(5));return detail()}
    if(code==='saved'){mode='all';page=1;return list()}
    if(code==='back')return list()
    if(code==='prev'||code==='next'){page+=code==='prev'?-1:1;return list()}
    if(code==='search'){query=value('q');page=1;return list()}
    if(code==='detail')return detail()
    if(code==='crm')return jump('leads',{id:data.lead})
    if(code==='campaign'||code==='settings')return jump(code)
    if(code==='plan')return plan([data.lead])
    if(code==='preview')return checkPlan()
    if(code==='confirm'&&preview){
      const r=await post('/nurture/plans',preview)
      toast('已提交回访计划 #'+r.id+'，等待审核')
      return jump('nurture')
    }
    if(code.startsWith('merge-')||code==='separate'){
      const separate=code==='separate'
      const m=separate?data.review.matches[0]:data.review.matches.find(x=>x.id===Number(code.slice(6)))
      const grant=!!field('grant')?.checked
      const msg=separate?'确认独立建档？共用号码将仅保留为资料。':'确认与客户 #'+m.id+' 关联？'+(grant?'将同时登记上述渠道授权。':'不会新增任何联系授权。')
      if(!m||!window.confirm(msg))return
      await post('/growth/review/'+id,{action:separate?'separate':'merge',version:data.version,lead:m.id,lead_version:m.version,grant})
      await detail(true);toast(separate?'已保留为独立客户':'已关联客户，原始来源已保留')
      return
    }
    if(code==='mark'){
      await post('/growth/mark/'+id,{version:data.version,tags:value('tags').split(/[,，、]/).map(t=>t.trim()).filter(Boolean),
        favorite:field('favorite').checked,target:field('target').checked})
      await detail(true);toast('已保存收藏、名单与标签')
    }
    if(code==='import'){
      const r=await post('/growth/import',{items:[{id,version:data.version}],owner:Number(value('owner'))||null})
      await detail(true);toast(r.reviews?.length?'已转入身份待核对，请管理员确认。':r.added?'已进入统一线索池':'已有相同线索，未重复入库。请核对客户归属。')
    }
    if(code==='analyze'){
      await post('/growth/analyze/'+kind+'/'+id,{version:data.version,product:value('product'),model:!!field('model')?.checked})
      await detail(true);el('.gw-analysis')?.scrollIntoView({block:'nearest'})
    }
    if(code==='visit'||code==='follow'){
      const task=el('.gw-task')
      task.hidden=false;task.dataset.action=code
      field('title').value=code==='visit'?'现场确认业务需求':'确认产品需求与下一步'
      field('title').focus()
    }
    if(code==='assign'||code==='create'){
      const assign=code==='assign'
      await post('/crm/bulk',{items:[{id:customer.id,version:customer.version}],action:assign?'assign':el('.gw-task').dataset.action,
        owner:Number(value('assignee')),title:value('title'),due:unix(value('due'))})
      await detail(true);toast(assign?'已更新负责人':'已创建销售任务')
    }
    if(code==='rewrite'){
      const r=await post('/growth/rewrite/'+id,{version:data.version})
      field('dm').value=r.body
    }
    if(code==='submit'){
      await post('/growth/submit/'+id,{version:data.version,lead_version:data.lead_version,body:value('dm'),
        account:Number(value('sender')),due:unix(value('dmTime'))})
      await detail(true);toast('已提交管理员审核，尚未外发')
    }
  }
  dialog.onclick=async e=>{
    const b=e.target.closest('[data-gw]')
    if(!b||busy||b.disabled)return
    if(b.dataset.gw==='close')return dialog.close()
    busy=true;b.disabled=true
    const body=el('.gw-body')
    body.inert=true
    const text=b.textContent
    b.textContent='处理中…'
    try{await action(b.dataset.gw)}catch(err){toast(err.message,'error')}
    finally{busy=false;body.inert=false;b.disabled=false;b.textContent=text}
  }
  dialog.onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing&&e.target.name==='q')el('[data-gw=search]').click()}
  try{
    if(mode)await list()
    else if(start)plan(start)
    else await detail()
  }catch(err){dialog.close();throw err}
}
