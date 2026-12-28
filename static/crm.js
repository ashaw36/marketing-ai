import {salesCard} from './sales_assist.js'
// Text returned by people, files and models is inserted only through escaped text.
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
})[c])
const ico = name => '<i aria-hidden="true" data-crm-icon="' + name + '"></i>'
const icons = () => globalThis.lucide?.createIcons({nameAttr: 'data-crm-icon'})
const btn = (action, title, icon = '', cls = 'btn', disabled = false) =>
  '<button type="button" data-crm="' + esc(action) + '" class="' + cls + '"' +
  (disabled ? ' disabled' : '') + '>' + (icon ? ico(icon) : '') + esc(title) + '</button>'
const opt = (value, text, selected) => '<option value="' + esc(value) + '"' +
  (String(value) === String(selected) ? ' selected' : '') + '>' + esc(text) + '</option>'
const opts = (options, selected) => options.map(x => opt(x, x, selected)).join('')
const label = r => r.company || r.name || r.channel_id || r.phone || '客户 #' + r.id
const permissions = ['待确认','已授权','已拒绝']
const eventTypes = ['客户消息','跟进纪要','通话记录','已人工回复','AI 小结','短信回复']
const tag = (text, tint = '') => '<span class="crm-tag ' + tint + '">' + esc(text) + '</span>'
const permitTag = s => tag(s, s === '已授权' ? 'mint' : s === '已拒绝' ? 'red' : 'gray')
const stageTag = s => tag(s, ({'待联系':'gray','接洽中':'blue','方案报价':'amber','已成交':'mint','暂缓':'gray'})[s] || '')
const lifeTag = s => s === 'invalid' ? tag('无效','red') : s === 'customer' ? tag('正式客户','mint') : tag('线索','blue')
const bulkActions = {
  segment:'分组与标签', customer:'转为正式客户', follow:'创建跟进任务', visit:'创建拜访计划',
  assign:'分配负责人', pool:'转入公海', invalidate:'标记无效', restore:'恢复有效', deny:'加入拒绝联系名单'
}
const scoreTag = lead => tag((Number(lead.score) >= 70 ? '高意向 · ' : '') + Number(lead.score) + ' 分',
  lead.score >= 70 ? 'mint' : 'gray')
const date = value => new Date(value * 1000).toLocaleString('zh-CN', {
  year:'numeric', month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit', hour12:false
}).replaceAll('/', '-')
const effective = (r,x) => !r.in_pool && r.lifecycle !== 'invalid' && r.permission !== '已拒绝' && x.permission === '已授权' && x.expires*1000 > Date.now()
const phoneLinks = x => /^\+?\d{5,18}$/.test(x.target) ?
  '<a class="crm-link" data-call-until="' + x.expires + '" href="tel:' + esc(x.target) + '">' + ico('phone') + '拨号</a>' +
  '<a class="crm-link" data-call-until="' + x.expires + '" href="sip:' + esc(x.target) + '">MicroSIP</a>' : ''
const submit = (text, icon = 'check') => '<button type="submit" class="btn primary">' + ico(icon) + esc(text) + '</button>'
const input = (name, title, value, placeholder = '') =>
  '<label>' + esc(title) + '<input name="' + name + '" maxlength="300" placeholder="' + esc(placeholder) + '" value="' + esc(value) + '"></label>'
const localDate = date => new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0,16)
const ago = (due, now = Date.now()) => due * 1000 < now
const today = due => new Date(due * 1000).toDateString() === new Date().toDateString()
const empty = (icon, heading, body, extra = '') =>
  '<div class="crm-empty">' + ico(icon) + '<strong>' + esc(heading) + '</strong><p>' +
  esc(body) + '</p>' + extra + '</div>'
const waiting = '<div class="crm-status" role="status">正在读取…</div>'
const pageNav = (n, page, size) => '<div class="crm-pages"><span>共 ' + n + ' 条</span><div>' +
  btn('prev','上一页','chevron-left','btn',page <= 1) + '<span>' + page + ' / ' +
  Math.max(1,Math.ceil(n/size)) + '</span>' + btn('next','下一页','chevron-right','btn crm-reverse',page*size >= n) + '</div></div>'

function common(root, ctx) {
  const {api, user, users, toast} = ctx
  const admin = user.role === 'admin'
  const names = new Map(users.map(u => [u.id, u.name]))
  const owner = id => names.get(Number(id)) || ('成员 #' + id)
  const members = (selected, filter = false) => users
    .filter(u => (admin || user.id === u.id) && (u.active || filter || selected === u.id))
    .map(u => opt(u.id, u.name + (u.active ? '' : '（已停用）'), selected)).join('')
  const area = document.createElement('section')
  area.className = 'crm'
  area.innerHTML = '<section class="crm-main"></section><dialog class="crm-panel" aria-label="客户详情"></dialog>' +
    '<dialog class="crm-modal"></dialog>'
  root.replaceChildren(area)
  const main = area.querySelector('.crm-main')
  const panel = area.querySelector('.crm-panel')
  const modal = area.querySelector('.crm-modal')
  const err = e => { if (area.isConnected) toast(e.message || '操作失败，请重试', 'error') }

  // Dialog errors must be visible above the native backdrop.
  function showError(node, e) {
    if (!node?.isConnected) return
    let alert = node.querySelector('.crm-error')
    if (!alert) {
      alert = document.createElement('div')
      alert.className = 'crm-error'
      alert.setAttribute('role','alert')
      node.prepend(alert)
    }
    alert.textContent = e.message || '操作失败，请稍后重试'
    alert.scrollIntoView({block:'nearest'})
  }

  function editor(title, fields, save, onSubmit) {
    modal.setAttribute('aria-label', title)
    modal.innerHTML = '<form><header class="crm-header"><strong>' + esc(title) + '</strong>' +
      btn('close','关闭','x','crm-link') + '</header><div class="crm-modal-fields">' + fields + '</div>' +
      '<footer class="crm-footer">' + btn('cancel','取消') + submit(save) + '</footer></form>'
    const form = modal.querySelector('form')
    form.querySelectorAll('button[type="button"]').forEach(b => b.onclick = () => modal.close())
    const button = form.querySelector('[type="submit"]')
    form.onsubmit = async e => {
      e.preventDefault()
      if (button.disabled) return
      const data = Object.fromEntries(new FormData(form))
      form.querySelector('.crm-error')?.remove()
      form.querySelectorAll('button').forEach(b => b.disabled = true)
      try {
        const after = await onSubmit(data)
        if (!form.isConnected) return
        modal.close()
        await after?.()
      } catch (error) {
        showError(form.querySelector('.crm-modal-fields'), error)
      } finally {
        form.querySelectorAll('button').forEach(b => b.disabled = false)
      }
    }
    modal.oncancel = e => { if (button.disabled) e.preventDefault() }
    icons()
    modal.showModal()
    return form
  }

  function newTask(customer, refresh) {
    const initial = localDate(new Date(Date.now() + 3600000))
    const titleField = '<label>跟进事项<input required maxlength="240" autofocus name="title" placeholder="如 发送报价并确认交货时间"></label>'
    const dateField = '<label>到期时间<input required type="datetime-local" name="due" value="' + initial +
      '" min="1970-01-02T00:00" max="2099-12-31T23:59"></label>'
    const linkField = customer ? '<p class="crm-note">' + ico('user-round') + esc(label(customer)) +
      ' · ' + esc(owner(customer.owner)) + ' 负责</p>' :
      '<label>关联客户（可选）<input id="crm-find" maxlength="180" placeholder="输入企业、联系人或电话查找" autocomplete="off"></label>' +
      '<label><select name="lead" aria-label="匹配的客户">' + opt('', '不关联客户') + '</select></label>' +
      (admin ? '<label>负责人<select name="owner">' + members(user.id) + '</select></label>' : '') +
      '<small class="crm-customer-hint"></small>'
    const form = editor('新建任务',titleField + dateField + linkField,'创建任务', async data => {
      const lead = customer?.id || Number(data.lead) || null
      if (!lead && data.lead === '' && form.querySelector('#crm-find')?.value.trim()) {
        throw new Error('请在下拉列表中选择客户，或清空搜索框创建独立任务')
      }
      const due = Math.floor(new Date(data.due).getTime()/1000)
      await api('/tasks', {method:'POST',body:{title:data.title.trim(), due, lead, owner:Number(data.owner || user.id)}})
      return async () => { toast('已创建销售任务'); await refresh() }
    })
    if (customer) return
    let results = [], timer, ticket = 0
    const lead = form.elements.lead, person = form.elements.owner
    const hint = form.querySelector('.crm-customer-hint')
    const match = form.querySelector('#crm-find')
    lead.onchange = () => {
      const selected = results.find(item => item.id === Number(lead.value))
      if (person) {
        person.disabled = !!selected
        if (selected) person.value = selected.owner
      }
      hint.textContent = selected ? '任务将分配给客户负责人 ' + owner(selected.owner) : ''
    }
    match.oninput = () => {
      clearTimeout(timer)
      const text = match.value.trim(), request = ++ticket
      lead.innerHTML = opt('', '不关联客户')
      lead.onchange()
      if (!text) return
      hint.textContent = '正在查找客户…'
      timer = setTimeout(async () => {
        if (!form.isConnected || !modal.open) return
        try {
          const res = await api('/leads?limit=20&q=' + encodeURIComponent(text))
          if (request !== ticket || !form.isConnected) return
          results = res.items
          lead.innerHTML = opt('', '请选择关联客户') + results.map(r => opt(r.id,
            label(r) + (r.name && r.company ? ' · ' + r.name : '') + ' · #' + r.id)).join('')
          hint.textContent = results.length ? '找到 ' + res.total + ' 位客户，请选择一位' : '没有匹配客户，可换个关键词'
        } catch (e) { if (request === ticket) hint.textContent = e.message }
      }, 250)
    }
  }

  async function toggleTask(button, refresh) {
    if (button.disabled) return
    button.disabled = true
    try {
      const done = button.dataset.done !== '1'
      await api('/tasks/' + Number(button.dataset.task), {method:'PUT', body:{done}})
      if (area.isConnected) { toast(done ? '已完成任务' : '已重新开启'); await refresh() }
    } catch (e) {
      if (button.closest('dialog')) showError(button.closest('.crm-tasks'),e)
      else err(e)
    } finally { button.disabled = false }
  }

  function taskItem(t, detail = false) {
    const late = !t.done && ago(t.due)
    return '<div class="crm-item' + (t.done ? ' crm-done' : '') + '">' +
      '<button class="crm-toggle" type="button" data-task="' + Number(t.id) + '" data-done="' + Number(t.done) +
      '" aria-label="' + (t.done ? '重新开启' : '标记完成') + '：' + esc(t.title) + '" title="' + (t.done ? '重新开启' : '标记完成') + '">' +
      ico(t.done ? 'circle-check' : 'circle') + '</button>' +
      '<div class="crm-task-info"><b>' + esc(t.title) + '</b><div>' +
      (t.lead && !detail ? btn('lead-' + t.lead, t.customer || '客户 #' + t.lead,'user-round','crm-link') : '') +
      '<small>' + esc(owner(t.owner)) + '</small></div></div>' +
      '<div class="crm-due">' + tag(t.done ? '已完成' : late ? '已逾期' : today(t.due) ? '今天' : '待跟进',
        t.done ? 'mint' : late ? 'red' : today(t.due) ? 'amber' : 'gray') +
      '<small>' + esc(date(t.due)) + '</small></div></div>'
  }
  return {area, main, panel, modal, owner, members, admin, err, editor, showError, newTask, toggleTask, taskItem}
}

export function mountLeads(root, ctx) {
  const {api, user, stages, toast, go, params = {}} = ctx
  const {area, main, panel, owner, members, admin, editor, showError, err, newTask, toggleTask, taskItem} = common(root,ctx)
  const size = 20
  let page = 1, ticket = 0, timer, detailTicket = 0, detail = null
  let batch = Array.isArray(params.ids) ? params.ids.map(Number).filter(i=>Number.isSafeInteger(i) && i>0) : []
  let preselect = batch.length > 0, currentPage = []
  const chosen = new Map()
  let routing = null
  main.innerHTML = '<div class="card crm-list"><div class="crm-toolbar"><div><strong>统一线索池</strong>' +
    '<span class="crm-total"></span></div><div>' +
    (admin ? btn('routing','分配设置','sliders-horizontal') : '') +
    btn('claim','领取客户','user-check','btn',true) +
    '<button type="button" class="btn" data-growth-list="review">身份待核对</button>' +
    btn('import','表格与广告导入','file-up') + btn('export-all','导出全部','file-down') +
    btn('acquire','批量获客','user-search') + btn('create','新增客户','user-round-plus','btn primary') + '</div></div>' +
    '<form class="crm-filters"><label class="crm-search">' + ico('search') +
    '<input type="search" name="q" maxlength="180" placeholder="搜索企业、联系人、电话、分组或标签" aria-label="搜索客户"></label>' +
    '<label class="crm-search crm-source">' + ico('filter') +
    '<input type="search" name="source" maxlength="300" placeholder="来源或广告活动" aria-label="线索来源"></label>' +
    '<select name="lifecycle" aria-label="客户状态">'+opt('','全部状态')+opt('lead','线索')+opt('customer','正式客户')+opt('invalid','无效客户')+'</select>'+
    '<select name="stage" aria-label="客户阶段">' + opt('', '全部阶段') + opts(stages) + '</select>' +
    '<select name="permission" aria-label="客户授权">' + opt('', '全部授权状态') + opts(permissions) + '</select>' +
    (admin ? '<select name="assignee" aria-label="归属成员">' + opt('', '全部负责人') + members(null, true) + '</select>' : '') +
    '<select name="sort" aria-label="排序">'+opt('', '最近更新')+opt('score','意向从高到低')+opt('created','最新入库')+'</select>'+
    (admin ? '<label class="crm-high"><input type="checkbox" name="pool">待领取</label>' : '') +
    '<label class="crm-high"><input type="checkbox" name="overdue">跟进逾期</label>' +
    '<label class="crm-high"><input type="checkbox" name="high"' + (params.high === true || params.high === 'true' ? ' checked' : '') +
      '>高意向</label>' + btn('clear','重置','','crm-link') +
    '</form><div class="crm-bulk crm-wrap" hidden><label class="crm-high"><input type="checkbox" data-check-page>全选本页</label>'+
    '<small data-count></small><span data-batch-filter>'+btn('clear','本批次 · 查看全部','x','crm-link')+'</span>'+
    '<div class="crm-wrap" data-selected hidden><select aria-label="批量操作">'+
    Object.entries(bulkActions).filter(([id])=>admin || !['assign','pool'].includes(id)).map(([key,text])=>opt(key,text)).join('')+
    '</select>'+btn('bulk','执行','check','btn sm')+
    '<button type="button" class="btn sm" data-growth-batch="">授权回访计划</button>'+
    btn('export-chosen','导出所选','file-down','btn sm')+'</div></div>'+
    '<div class="crm-results" aria-live="polite"></div></div>'
  const filters = main.querySelector('form'), results = main.querySelector('.crm-results')
  const count = main.querySelector('.crm-total')
  const bulkBar = main.querySelector('.crm-bulk'), checkPage = bulkBar.querySelector('[data-check-page]')
  function updateSelection() {
    const selected = currentPage.filter(r=>chosen.get(r.id)===r.version)
    const ids = selected.map(r=>r.id)
    bulkBar.hidden = !currentPage.length && !batch.length
    bulkBar.querySelector('[data-batch-filter]').hidden = !batch.length
    bulkBar.querySelector('[data-selected]').hidden = !ids.length
    bulkBar.querySelector('[data-growth-batch]').dataset.growthBatch = ids.join(',')
    bulkBar.querySelector('[data-count]').textContent = ids.length ? '已选 '+ids.length+' 位' : '勾选后可批量处理'
    checkPage.checked = !!ids.length && ids.length===currentPage.length
    checkPage.indeterminate = !!ids.length && !checkPage.checked
    checkPage.disabled = !currentPage.length
    for (const input of results.querySelectorAll('[data-pick]')) {
      input.checked = ids.includes(Number(input.dataset.pick))
      input.closest('tr').classList.toggle('crm-picked',input.checked)
    }
    return selected
  }
  checkPage.onchange = () => {
    chosen.clear()
    if (checkPage.checked) currentPage.forEach(r=>chosen.set(r.id,r.version))
    updateSelection()
  }
  results.onchange = e => {
    if (!e.target.matches('[data-pick]')) return
    const r = currentPage.find(x=>x.id===Number(e.target.dataset.pick))
    if (r) e.target.checked ? chosen.set(r.id,r.version) : chosen.delete(r.id)
    updateSelection()
  }

  async function exportLeads(button, selected) {
    if (button.disabled || (selected && !selected.length)) return
    button.disabled = true
    try {
      const query = selected ? '?ids='+selected.map(r=>r.id).join(',') : ''
      const response = await fetch('/api/export'+query, {headers:{'X-Flow':'1'},cache:'no-store'})
      if (!response.ok) {
        const data=await response.json().catch(()=>({}))
        throw new Error(data.detail || '导出失败，请刷新后重试')
      }
      const a = document.createElement('a')
      a.href = URL.createObjectURL(await response.blob())
      a.download = 'flow-leads.csv'
      a.click()
      setTimeout(()=>URL.revokeObjectURL(a.href),30000)
    } catch(e) {err(e)}
    finally {button.disabled=false}
  }

  function applyBulk(action, rows, inDetail = false) {
    if (!rows.length) return toast('请先选择客户','error')
    const items = rows.map(({id,version})=>({id,version}))
    const advice = {
      segment:'填写分组会替换原分组，标签会追加并去重。空白项保持原值。',
      customer:'保留原有销售阶段和成交记录，未成交的线索也可建为正式客户。',
      assign:'按新负责人同步未完成待办，取消等待中的触达。公海客户将直接分配。',
      pool:'移交未完成待办，取消等待中的触达。原销售将无法查看客户。',
      follow:'为每位客户的负责人创建一项内部待办，不会发送消息。',
      visit:'为每位客户的负责人创建一项内部拜访待办，请先核对预约安排。',
      invalidate:'移出公海并暂停主动触达，取消等待任务。已提交给渠道的任务请到渠道核查。',
      restore:'恢复原客户状态，保留拒绝联系记录。原有授权不会自动恢复。',
      deny:'停止所有渠道的营销触达并取消等待任务。已提交给渠道的任务请到渠道核查。'
    }
    let fields = '<div class="crm-note">'+esc(rows.slice(0,3).map(label).join('、'))+
      (rows.length>3 ? ' 等 '+rows.length+' 位' : '')+'</div><small>'+esc(advice[action])+'</small>'
    if (action==='segment') fields+=input('group_name','新分组','','例如 华东经销商')+input('tags','追加标签','','以逗号分隔')
    if (action==='assign') fields+='<label>新负责人<select name="owner" required>'+opt('','请选择负责人')+members(null)+'</select></label>'
    if (action==='follow' || action==='visit') fields+=
      '<label>任务事项<input name="title" required maxlength="230" placeholder="'+(action==='visit'?'如 到店演示新品':'如 核实客户需求')+'"></label>'+
      '<label>计划时间<input type="datetime-local" required name="due" max="2099-12-31T23:59" value="'+localDate(new Date(Date.now()+3600000))+'"></label>'
    if (action==='deny' || action==='invalidate') fields+='<label>'+(action==='deny'?'拒联依据':'无效原因')+
      '<textarea name="proof" required rows="3" maxlength="500"></textarea></label>'
    editor(bulkActions[action]+' · '+rows.length+' 位',fields,'确认'+bulkActions[action],async data=>{
      if (action==='segment') data.tags=data.tags.split(/[,，、]/).map(t=>t.trim()).filter(Boolean)
      if (data.due) data.due=Math.floor(Date.parse(data.due)/1000)
      const res=await api('/crm/bulk',{method:'POST',body:{action,items,...data}})
      return async()=>{
        chosen.clear()
        toast(bulkActions[action]+'已完成，共 '+res.count+' 位')
        await Promise.all([reload(),inDetail && openLead(rows[0].id,true)])
      }
    })
  }
  async function loadRouting() {
    routing = await api('/crm/routing')
    const el = main.querySelector('[data-crm="claim"]')
    el.disabled = routing.pool === 0
    el.innerHTML = ico('user-check') + '领取客户 · ' + Number(routing.pool)
    el.title = '按进入公海的顺序领取一位客户'
    icons()
    return routing
  }
  async function routingAction(id,b) {
    if (b.disabled) return
    b.disabled = true
    try {
      if (id==='claim') {
        const record = await api('/crm/claim',{method:'POST',body:{}})
        toast('已领取一位客户，待办已同步')
        await Promise.all([reload(),openLead(record.id)])
      } else {
        const s = await loadRouting()
        editor('客户分配设置',
          '<label>新线索分配<select name="mode">' + opt('manual','由管理员分配',s.mode) +
          opt('round_robin','自动轮流分配给在职销售',s.mode) + '</select></label>' +
          '<small>适用于管理员批量导入及新接待的咨询。指定负责人或由销售自行录入时，保留指定归属。没有可用销售时由原负责人接收。</small>' +
          '<label>导入与领取后首次跟进时限（小时）<input name="hours" type="number" required min="0" max="720" step="1" value="'+Number(s.hours)+'"></label>' +
          '<small>设为 0 关闭提醒。设置后，新增客户会创建跟进任务，超时显示在客户列表和跟进任务中。</small>' +
          '<div class="crm-note">公海有 '+Number(s.pool)+' 位待领取客户。管理员可在客户详情中将客户转入公海，销售按顺序领取后才可查看资料。</div>',
          '保存设置',async data=>{
            await api('/crm/routing',{method:'PUT',body:{mode:data.mode,hours:Number(data.hours)}})
            return () => {toast('客户分配设置已更新');return reload()}
          })
      }
    } catch(e){err(e)}
    finally {if(id==='claim')loadRouting().catch(err);else b.disabled=false}
  }
  const values = () => {
    const query = new URLSearchParams()
    for (const [key, value] of new FormData(filters)) if (value.trim()) query.set(key, value.trim())
    if (batch.length) query.set('ids',batch.join(','))
    return query
  }
  function row(r) {
    return '<tr data-open="' + Number(r.id) + '"><td><div class="crm-id"><label class="crm-high"><input type="checkbox" data-pick="'+
      Number(r.id)+'" aria-label="选择'+esc(label(r))+'"></label><div>' + btn('lead-' + r.id, label(r),'','crm-name') +
      '<small>' + esc([r.company ? r.name : '',r.city].filter(Boolean).join(' · ') || r.source) + '</small>' +
      (r.group_name || r.tags.length ? '<small class="crm-segment">'+esc([r.group_name,...r.tags.slice(0,2)].filter(Boolean).join(' · '))+'</small>' : '') + '</div></div></td>' +
      '<td>' + esc(r.phone || r.channel_id || '暂无') + '<small>' + esc(r.phone && r.channel_id ? r.channel_id : r.source) + '</small></td>' +
      '<td title="' + esc(r.reason) + '">' + scoreTag(r) + '</td><td>' + stageTag(r.stage) +
      (r.lifecycle==='lead'?'':'<small>'+lifeTag(r.lifecycle)+'</small>')+'</td>' +
      '<td>' + permitTag(r.permission) + '</td><td>' + (r.in_pool?tag('待领取','amber'):esc(owner(r.owner))) +
      (r.overdue?'<small>'+tag(r.overdue+' 项逾期','red')+'</small>':'')+'</td>' +
      '<td><small>' + esc(date(r.updated)) + '</small></td><td>' + btn('lead-' + r.id, '跟进','chevron-right','crm-link crm-reverse') + '</td></tr>'
  }
  async function reload() {
    clearTimeout(timer)
    loadRouting().catch(err)
    const request = ++ticket, query = values()
    const active = Boolean(query.size)
    query.set('page',page)
    query.set('limit',size)
    if (!results.firstChild) results.innerHTML = waiting
    try {
      const res = await api('/leads?' + query)
      if (!area.isConnected || ticket !== request) return
      if (!res.items.length && res.total && page > 1) {
        page = Math.ceil(res.total/size)
        return reload()
      }
      count.textContent = res.total + ' 位'
      currentPage=res.items
      for (const [id,version] of chosen) if (!currentPage.some(r=>r.id===id && r.version===version)) chosen.delete(id)
      if (preselect) currentPage.forEach(r=>chosen.set(r.id,r.version))
      preselect=false
      results.innerHTML = res.total ?
        '<div class="crm-scroll"><table><thead><tr><th>客户名称</th><th>联系方式</th><th>意向评分</th><th>销售阶段</th>' +
        '<th>联系授权</th><th>负责人</th><th>最近更新</th><th>操作</th></tr></thead><tbody>' +
        res.items.map(row).join('') + '</tbody></table></div>' + pageNav(res.total,page,size) :
        active ? empty('search','没有匹配的客户','可以更换关键词或调整筛选条件。',btn('clear','清空筛选')) :
        empty('users-round','建立第一份客户档案','手工新增客户，或在获客工作区批量导入已有名单。',
          btn('create','新增客户','user-round-plus','btn primary'))
      updateSelection()
      icons()
    } catch (error) {
      if (!area.isConnected || ticket !== request) return
      count.textContent = ''
      currentPage=[]
      chosen.clear()
      updateSelection()
      results.innerHTML = empty('circle-alert','无法读取客户', error.message, btn('reload','重试','refresh-ccw'))
      icons()
    }
  }

  function edit(r = {}) {
    const updating = Boolean(r.id)
    const profile = '<div class="crm-grid">' +
      input('company','企业名称',r.company,'企业或门店') + input('name','联系人',r.name,'姓名或昵称') +
      input('phone','电话',r.phone,'手机或座机号码') + input('channel_id','社媒账号',r.channel_id,'微信号等') +
      input('city','城市',r.city) + input('source','客户来源',r.source || '手工录入') +
      (admin ? '<label>负责人<select name="owner">' + members(r.owner || user.id) + '</select></label>' : '') +
      (updating ? '<label>销售阶段<select name="stage">' + opts(stages,r.stage) + '</select></label>' : '') +
      '</div><label>客户需求与备注<textarea name="note" rows="3" maxlength="6000" placeholder="记录客户的需求、预算或关注点">' +
      esc(r.note) + '</textarea></label>'
    const consent =
      '<div class="crm-rule"></div><div class="crm-grid">' +
      input('group_name','客户分组',r.group_name,'如 华南经销商') +
      input('tags','标签',r.tags?.join('，'),'使用逗号分隔') +
      '</div><label>自定义字段<textarea name="custom" rows="3" placeholder="每行一项，例如：&#10;预计采购量：200 件&#10;交货地点：深圳">' +
      esc(Object.entries(r.custom||{}).map(([k,v])=>k+'：'+v).join('\n'))+'</textarea></label>' +
      (updating ? '<div class="crm-grid" data-sale><label>成交金额（元）<input name="money" type="number" min="0" max="9999999999.99" step="0.01" value="' +
        (r.deal_cents==null?'':(r.deal_cents/100).toFixed(2)) + '"></label>' +
        '<label>成交时间<input type="datetime-local" name="won_at" value="' + localDate(new Date(r.won_at ? r.won_at*1000 : Date.now())) + '"></label></div>' : '') +
      '<small>联系授权需在客户详情中按渠道登记。更改电话、社媒账号或负责人将停止待执行的触达任务。</small>'
    const form = editor(updating ? '编辑客户' : '新增客户', profile + consent, updating ? '保存修改' : '创建客户', async data => {
      const custom = Object.create(null)
      for (const raw of data.custom.split(/\r?\n/)) {
        if(!raw.trim())continue
        const pos = raw.search(/[:：]/), key = raw.slice(0,pos).trim(), value = raw.slice(pos+1).trim()
        if(pos<1 || !key || !value || key in custom) throw new Error('请按「名称：内容」填写自定义字段，名称不可重复')
        custom[key]=value
      }
      const payload = {...data, owner:Number(data.owner || user.id),custom,
        tags:data.tags.split(/[,，、]/).map(t=>t.trim()).filter(Boolean)}
      if(data.stage==='已成交'){
        payload.deal_cents=data.money ? Math.round(Number(data.money)*100) : null
        payload.won_at=data.won_at ? Math.floor(Date.parse(data.won_at)/1000) : null
      }
      delete payload.money
      if (!Object.entries(data).some(([k,v]) => ['name','company','channel_id','phone','note'].includes(k) && v.trim())) {
        throw new Error('请至少填写联系人、企业、电话、社媒账号或需求备注中的一项')
      }
      let id = r.id
      if (updating) {
        await api('/leads/' + id, {method:'PUT',body:{...payload,version:r.version}})
      } else {
        const result = await api('/leads/batch', {method:'POST', body:{rows:[payload],owner:payload.owner}})
        if (result.reviews?.length) return () => toast('资料已保存至「身份待核对」，请管理员核实后入库')
        if (!result.added) throw new Error('已存在相同的客户或联系方式，请在列表中搜索')
        id = result.ids[0]
      }
      return async () => {
        toast(updating ? '客户信息已更新' : '客户已创建')
        if (!updating) page = 1
        await Promise.all([reload(), openLead(id, updating)])
      }
    })
    if (updating) {
      const stage = form.elements.stage
      stage.onchange = () => {form.querySelector('[data-sale]').style.display=stage.value==='已成交'?'grid':'none'}
      stage.onchange()
    }
  }

  async function identityEditor(r,preset) {
    const settings = routing || await loadRouting()
    const channels=settings.channels
    const form=editor('渠道身份与授权',
      '<label>渠道<select name="channel">'+opts(channels,preset || channels.find(ch=>!r.identities.some(x=>x.channel===ch)))+'</select></label>' +
      '<label>号码或平台账号<input required name="target" maxlength="300"></label>' +
      '<label>联系授权<select name="permission">'+opts(permissions)+'</select></label>' +
      '<label>允许的联系范围<input name="scope" maxlength="160" placeholder="如 本次试用预约及交付通知"></label>' +
      '<label>授权有效至<input name="expires" type="datetime-local" max="2099-12-31T23:59"></label>'+
      '<label>授权或拒绝依据<textarea name="proof" rows="3" maxlength="500" placeholder="登记日期、同意内容和可核查的记录编号"></textarea></label>' +
      '<small>每个渠道单独登记。修改授权会停止此渠道等待中的任务。对已拒绝的渠道，管理员需凭新的授权记录重新启用。</small>',
      '保存渠道',async data=>{
        if(data.permission==='已授权' && !(Date.parse(data.expires)>Date.now()))throw new Error('请填写将来的授权截止时间')
        await api('/leads/'+r.id+'/identity',{method:'PUT',body:{...data,version:r.version,
          expires:data.expires?Math.floor(Date.parse(data.expires)/1000):0}})
        return async()=>{toast('已保存渠道资料');await Promise.all([reload(),openLead(r.id,true)])}
      })
    const fields=form.elements
    fields.permission.onchange=()=>{
      const active=fields.permission.value==='已授权'
      for(const key of ['scope','expires','proof'])fields[key].required=active
      fields.expires.disabled=!active
    }
    fields.channel.onchange=()=>{
      const ch=fields.channel.value, item=r.identities.find(x=>x.channel===ch)
      fields.target.value=item?.target || (['人工电话','AI 外呼','短信'].includes(ch)?r.phone:'')
      fields.target.readOnly=Boolean(item?.verified)
      fields.permission.value=item?.permission==='已过期'?'待确认':item?.permission || '待确认'
      fields.scope.value=item?.scope || ''
      fields.proof.value=item?.proof || ''
      fields.expires.value=item?.expires?localDate(new Date(item.expires*1000)):''
      fields.permission.onchange()
    }
    fields.channel.onchange()
  }

  function channelPanel(r) {
    const profile = [r.group_name,...r.tags].filter(Boolean).map(v=>tag(v,'blue')).join(' ')
    const custom = Object.entries(r.custom).map(([k,v])=>'<div><small>'+esc(k)+'</small><b>'+esc(v)+'</b></div>').join('')
    const won = r.stage==='已成交'?'<div class="crm-note">'+ico('badge-check')+
      (r.deal_cents==null?'成交金额未登记':'成交金额 ¥'+(r.deal_cents/100).toLocaleString('zh-CN',{minimumFractionDigits:2}))+
      (r.won_at?' · '+esc(date(r.won_at)):'')+'</div>':''
    return (profile?'<div class="crm-wrap">'+profile+'</div>':'') + (custom?'<div class="crm-custom">'+custom+'</div>':'')+won+
      '<small>线索来源 · '+esc(r.sources.join(' / '))+'</small>'+
      (r.lifecycle==='invalid'?'<div class="crm-warning">无效原因 · '+esc(r.invalid_reason)+'。已暂停主动触达。</div>':'')+
      '<div class="crm-wrap"><button type="button" class="btn sm" data-growth-lead="'+Number(r.id)+'">AI 客户分析与触达</button>'+
      (r.lifecycle==='lead'?btn('bulk-customer','转为正式客户','badge-check','crm-link'):'')+
      (r.lifecycle==='invalid'?btn('bulk-restore','恢复有效','rotate-ccw','crm-link'):btn('bulk-invalidate','标记无效','ban','crm-link crm-red'))+
      (admin && !r.in_pool && r.lifecycle!=='invalid'?btn('pool','转入公海','users-round','crm-link'):'')+'</div>'+
      '</div><section class="crm-identities"><div class="crm-split"><strong>渠道身份与授权</strong>'+
      btn('identity','登记渠道','plus','btn')+'</div>'+
      (r.in_pool?'<div class="crm-note">客户正在公海等待领取，暂停主动触达。</div>':'')+
      (r.permission==='已拒绝'?'<div class="crm-warning">客户已拒绝所有营销联系。恢复单个渠道需管理员登记新依据。</div>':'')+
      (r.legacy_permission?'<details><summary>旧版记录 · '+esc(r.legacy_permission)+'</summary><p>'+esc(r.legacy_proof || '无依据')+
        '</p><small>仅供复核。请重新按渠道登记有效授权。</small></details>':'')+
      (r.identities.map((x,index)=>{
        const service=x.channel==='微信客服', enabled=effective(r,x)
        const status=service?'仅限接待':x.permission
        return '<div class="crm-channel"><div class="crm-split"><div class="crm-wrap"><b>'+esc(x.channel)+'</b>'+
          permitTag(status)+(x.verified?tag('平台核实','blue'):'')+'</div>'+
          (service?'':btn('identity-'+index,'修改','pencil','crm-link'))+'</div><span>'+esc(x.target)+'</span>'+
          (service?'<small>该身份随官方咨询绑定，不授予站外营销权限。</small>':
            (x.bound_account?'<small>限原咨询账号 · '+esc(ctx.accounts?.find(a=>a.id===x.bound_account)?.name || '#'+x.bound_account)+'</small>':'')+
            '<small>'+esc([x.scope,x.expires?'有效至 '+date(x.expires):''].filter(Boolean).join(' · ') || '未登记授权范围')+'</small>'+
            (x.proof?'<details><summary>查看依据</summary><p>'+esc(x.proof)+'</p></details>':'')+
            (enabled?'<div class="crm-wrap">'+(x.channel==='人工电话'?phoneLinks(x):btn('out-'+x.channel,'创建触达任务','send','crm-link'))+'</div>':''))+
          '</div>'
      }).join('') || '<small>新增身份时请核实联系方式、允许的联系范围和授权期限。</small>')+
      (r.permission!=='已拒绝'?'<div>'+btn('optout','登记全部退订','shield-off','crm-link crm-red')+'</div>':'')+
      '</section><div data-sales-card></div>'
  }

  function remove(r) {
    editor('删除客户', '<p class="crm-warning">将永久删除「' + esc(label(r)) +
      '」及其跟进记录、关联任务和触达记录。此操作无法撤销。</p>' +
      '<label>输入客户编号 ' + Number(r.id) + ' 确认删除<input name="confirm" inputmode="numeric" required autocomplete="off"></label>',
      '确认删除', async data => {
        if (data.confirm.trim() !== String(r.id)) throw new Error('客户编号不匹配')
        await api('/leads/' + r.id, {method:'DELETE'})
        return async () => { panel.close(); toast('客户及关联记录已删除'); await reload() }
      }).querySelector('[type="submit"]').classList.add('crm-danger')
  }

  function timeline(events) {
    if (!events.length) return '<p class="crm-note">还没有跟进记录</p>'
    return '<ol class="crm-line">' + events.map(e => '<li><div class="crm-line-top"><b>' + esc(e.kind) +
      '</b><small>' + esc(e.author) + ' · ' + esc(date(e.created)) + '</small></div>' +
      (e.body.length > 380 ? '<details><summary>' + esc(e.body.slice(0,125)) + '… 展开</summary><p>' + esc(e.body) + '</p></details>' :
        '<p>' + esc(e.body) + '</p>') +
      (['客户消息','短信回复','通话记录','来电'].includes(e.kind) ?
        btn('use-' + e.id, '引用到助手','sparkles','crm-link') : '') + '</li>').join('') + '</ol>'
  }
  function assistant(answer) {
    if (!answer) return ''
    if (answer.blocked) return '<div class="crm-error" role="alert">'+esc(answer.text)+'</div>'
    return '<div class="crm-result"><div><strong>' + (answer.type === 'call' ? '通话小结' : '回复建议') +
      '</strong>' + tag(answer.mode === 'model' ? 'AI 模型' : '本地检索与规则','mint') + '</div>' +
      '<textarea aria-label="助手草稿" rows="5" maxlength="16000">' + esc(answer.text) + '</textarea>' +
      (answer.sources?.length ? '<details><summary>参考资料 · ' + answer.sources.length + '</summary>' +
        answer.sources.map(s => '<p><b>' + esc(s.title) + '</b><br>' + esc(s.snippet) + '</p>').join('') + '</details>' : '') +
      '<div class="crm-wrap">' + btn('copy','复制','copy','crm-link') +
      (answer.type === 'call' ? btn('summary','保存小结','notebook-pen','crm-link') :
        btn('draft','转为触达草稿','arrow-up-right','crm-link')) + '<span class="crm-feedback" role="status"></span></div></div>'
  }

  function renderDetail(d, keep) {
    const r = d.lead, current = panel.querySelector('.crm-inner')
    const scroll = keep ? current?.scrollTop || 0 : 0
    const openTasks = d.tasks.filter(t => !t.done)
    const recent = d.events.find(e => ['客户消息','短信回复','通话记录','来电'].includes(e.kind))
    const answer = keep ? detail?.answer : null
    const text = keep ? panel.querySelector('#crm-text')?.value || '' : ''
    const kind = keep ? panel.querySelector('#crm-kind')?.value || eventTypes[0] : eventTypes[0]
    detail = {...d, answer}
    panel.innerHTML = '<header class="crm-header"><strong>客户详情</strong><div class="crm-wrap">' +
      btn('refresh','刷新','refresh-ccw','crm-link') + btn('close','关闭','x','crm-link') + '</div></header>' +
      '<div class="crm-inner"><div class="crm-profile"><div class="crm-split"><div class="crm-id">' +
      '<span class="crm-initial">' + esc([...label(r)][0]) + '</span><div><h2>' + esc(label(r)) + '</h2><small>' +
      esc([r.company ? r.name : '',r.city,r.source].filter(Boolean).join(' · ')) + '</small></div></div>' +
      btn('edit','编辑','pencil') + '</div><div class="crm-wrap">' + lifeTag(r.lifecycle) + stageTag(r.stage) + scoreTag(r) + permitTag(r.permission) +
      '<small>' + esc(owner(r.owner)) + ' 负责</small></div><div class="crm-contacts"><div>联系电话<b>' +
      esc(r.phone || '未填写') + '</b></div><div>社媒账号<b>' + esc(r.channel_id || '未填写') + '</b></div></div>' +
      '<details><summary>需求与评分理由</summary><p>' + esc(r.note || '暂无需求备注') +
      '</p><p>评分依据 · ' + esc(r.reason) + '</p></details>' +
      channelPanel(r) +
      '<section class="crm-tasks"><div class="crm-split"><strong>待办任务 · ' + openTasks.length +
      '</strong>' + btn('task','新建任务','plus','crm-link') + '</div>' +
      openTasks.map(t => taskItem(t,true)).join('') + '</section>' +
      '<section class="crm-compose"><div class="crm-split"><strong>记录跟进</strong>' +
      '<select id="crm-kind" aria-label="跟进类型">' + opts(eventTypes, kind) + '</select></div>' +
      '<textarea id="crm-text" maxlength="16000" rows="4" aria-label="跟进内容" placeholder="粘贴客户原话、通话记录或跟进纪要。生成建议后可编辑，保存记录不会发送消息。">' +
      esc(text) + '</textarea><div class="crm-wrap">' + btn('sales','回复建议','sparkles','crm-link') +
      btn('call','通话小结','audio-lines','crm-link') + btn('log','保存记录','check','btn primary') + '</div>' +
      '<div class="crm-assistant">' + assistant(answer) + '</div></section>' +
      '<section class="crm-history"><div class="crm-split"><strong>跟进时间线</strong><small>最近 ' + d.events.length +
      ' 条</small></div>' + timeline(d.events) + '</section><div class="crm-split"><small>客户 #' + Number(r.id) +
      ' · 建档于 ' + esc(date(r.created)) + '</small>' + (admin ? btn('delete','删除客户','trash-2','crm-link crm-red') : '') + '</div></div>'
    const insight=panel.querySelector('[data-sales-card]')
    salesCard(insight,ctx,r.id,()=>openLead(r.id,true)).catch(e=>showError(insight,e))
    if (recent?.body || r.note) panel.querySelector('#crm-text').placeholder =
      '粘贴原话或输入跟进纪要。留空时，助手会参考最新客户原话或需求备注。保存记录不会发送消息。'
    panel.querySelector('.crm-inner').scrollTop = scroll
    panel.querySelector('.crm-assistant').oninput = e => {
      if (e.target.tagName === 'TEXTAREA' && detail?.answer) detail.answer.text = e.target.value
    }
    icons()
  }

  async function openLead(id, keep = false) {
    const request = ++detailTicket
    if (!keep) {
      detail = null
      panel.innerHTML = '<header class="crm-header"><strong>客户详情</strong>' + btn('close','关闭','x','crm-link') + '</header>' + waiting
      if (!panel.open) panel.showModal()
    }
    try {
      const data = await api('/leads/' + Number(id))
      if (area.isConnected && request === detailTicket && panel.open) renderDetail(data, keep)
    } catch (e) {
      if (request === detailTicket && panel.open) {
        panel.querySelector('.crm-status')?.remove()
        showError(panel.querySelector('.crm-inner') || panel, e)
      }
    }
  }

  async function saveEvent(kind, body) {
    if (!body.trim()) throw new Error('请先填写跟进内容')
    const id = detail.lead.id
    await api('/leads/' + id + '/events', {method:'POST',body:{kind,body:body.trim()}})
    if (!area.isConnected) return
    reload()
    if (panel.open && detail?.lead.id === id) {
      if (kind !== 'AI 小结') panel.querySelector('#crm-text').value = ''
      else detail.answer = null
      await openLead(id,true)
      if (!panel.open) return
      panel.querySelector('.crm-compose')?.insertAdjacentHTML('afterbegin','<div role="status" class="crm-success">已保存到跟进时间线</div>')
    }
  }

  panel.onclose = () => {
    if (panel.open) return
    detailTicket++
    detail = null
    panel.innerHTML = ''
  }
  panel.onclick = async e => {
    const call = e.target.closest('[data-call-until]')
    if(call && Number(call.dataset.callUntil)*1000<=Date.now()){
      e.preventDefault()
      showError(panel.querySelector('.crm-identities'),new Error('电话授权已到期，请重新核实'))
      return
    }
    const b = e.target.closest('button')
    if (!b || b.disabled) return
    const id = b.dataset.crm
    if (id === 'close') return panel.close()
    if (!detail) return
    const {lead:r, events} = detail
    const refresh = () => Promise.all([openLead(r.id,true), reload()])
    if (b.dataset.task) return toggleTask(b,refresh)
    if (!id) return
    if (id.startsWith('bulk-')) return applyBulk(id.slice(5),[r],true)
    if(id==='identity' || id.startsWith('identity-')){
      const channel=id==='identity'?undefined:r.identities[Number(id.slice(9))]?.channel
      return identityEditor(r,channel).catch(e=>showError(panel.querySelector('.crm-identities'),e))
    }
    if(id==='pool')return editor('将客户转入公海',
      '<p class="crm-note">领取后，客户及未完成的待办将转给领取人。等待中的触达任务会取消，原销售将无法查看客户。</p>',
      '确认转入',async ()=>{
        await api('/leads/'+r.id+'/pool',{method:'POST',body:{version:r.version}})
        return async()=>{panel.close();toast('客户已转入公海');await reload()}
      })
    if(id==='optout')return editor('确认全部退订',
      '<p class="crm-warning">所有渠道的营销授权均将失效，并取消所有等待任务。已提交给渠道的任务需在渠道核查。</p>'+
      '<label>退订依据<textarea required name="proof" maxlength="500" rows="2" placeholder="客户原话、日期或记录编号"></textarea></label>',
      '确认退订',async data=>{
        await api('/leads/'+r.id,{method:'PUT',body:{version:r.version,permission:'已拒绝',proof:data.proof}})
        return async()=>{toast('已停止所有渠道营销触达');await refresh()}
      })
    const compose = panel.querySelector('.crm-compose')
    const input = panel.querySelector('#crm-text')
    const select = panel.querySelector('#crm-kind')
    const output = panel.querySelector('.crm-assistant')
    compose.querySelector('.crm-error')?.remove()
    compose.querySelector('.crm-success')?.remove()
    if (id === 'edit') return edit(r)
    if (id === 'refresh') return refresh()
    if (id === 'delete') return remove(r)
    if (id === 'task') return newTask(r,refresh)
    if (id.startsWith('use-')) {
      const ev = events.find(v => v.id === Number(id.slice(4)))
      if (ev) {
        input.value = ev.body
        select.value = ev.kind === '来电' ? '通话记录' : ev.kind
        input.focus()
      }
      return
    }
    if (id === 'draft' || id.startsWith('out-')) {
      if (r.permission === '已拒绝') return showError(compose, new Error('客户已拒绝联系'))
      const channel = id === 'draft' ? r.identities.find(x=>x.channel!=='人工电话' && effective(r,x))?.channel : id.slice(4)
      if(!channel)return showError(compose,new Error('请先为该客户登记有效渠道授权'))
      const body = id === 'draft' ? detail.answer.text : ''
      return go('campaign',{id:r.id,body,channel})
    }
    if (compose.dataset.busy) return
    compose.dataset.busy = 'true'
    b.disabled = true
    try {
      if (id === 'log') return await saveEvent(select.value,input.value)
      if (id === 'summary') return await saveEvent('AI 小结',detail.answer.text)
      if (id === 'copy') {
        if (!navigator.clipboard?.writeText) {
          output.querySelector('textarea').select()
          throw new Error('已选中文字，请按 Ctrl+C 或使用系统复制')
        }
        await navigator.clipboard.writeText(detail.answer.text)
        output.querySelector('.crm-feedback').textContent = '已复制'
        return
      }
      if (id !== 'sales' && id !== 'call') return
      const recent = events.find(v => (id === 'call' ? ['通话记录','来电'] : ['客户消息','短信回复','通话记录','来电']).includes(v.kind))
      const prompt = input.value.trim() || recent?.body || (id === 'sales' ? r.note : '')
      if (!prompt) throw new Error(id === 'sales' ? '请粘贴客户原话' : '请粘贴通话记录')
      if (prompt.length > 10000) throw new Error('助手单次支持 10,000 字，请将通话内容分段处理')
      const original = b.innerHTML
      b.textContent = '生成中…'
      let result
      try {
        const options=id==='sales'?{lead_id:r.id,include_memory:!!panel.querySelector('[data-sales-memory]')?.checked}:{}
        result = await api('/generate',{method:'POST',body:{kind:id,prompt,options}})
      } finally { b.innerHTML = original }
      if (!output.isConnected || detail?.lead.id !== r.id) return
      detail.answer = {...result,type:id}
      output.innerHTML = assistant(detail.answer)
      icons()
      output.scrollIntoView({block:'nearest'})
    } catch (e) { showError(compose, e) }
    finally { b.disabled = false; delete compose.dataset.busy }
  }

  function growthChanged(e) {
    if (e.detail?.kind !== 'lead' || !area.isConnected) return
    reload()
    const id = Number(e.detail.id)
    if (panel.open && detail?.lead.id === id) openLead(id,true)
  }
  root.addEventListener('growth-change',growthChanged)
  const fromFirst = () => { page = 1; chosen.clear(); return reload() }
  filters.onsubmit = e => { e.preventDefault(); fromFirst() }
  filters.onchange = e => { if (e.target.type !== 'search') fromFirst() }
  filters.oninput = e => {
    if (e.target.type !== 'search' || e.isComposing) return
    clearTimeout(timer)
    timer = setTimeout(fromFirst, 240)
  }
  main.onclick = e => {
    if (e.target.closest('.crm-high')) return
    const b = e.target.closest('button')
    if (!b) {
      const row = e.target.closest('tr[data-open]')
      if (row && !window.getSelection()?.toString()) openLead(row.dataset.open)
      return
    }
    const id = b.dataset.crm
    if (!id) return
    if (id==='bulk') return applyBulk(bulkBar.querySelector('select').value,updateSelection())
    if (id==='export-chosen' || id==='export-all') return exportLeads(b,id==='export-chosen'?updateSelection():null)
    if (id==='import') return go('acquire',{source:'file'})
    if (id==='routing' || id==='claim') return routingAction(id,b)
    if (id === 'clear') {
      filters.reset()
      batch=[]
      preselect=false
      filters.elements.high.checked = false
      fromFirst()
    } else if (id === 'prev' || id === 'next') {
      chosen.clear()
      page += id === 'prev' ? -1 : 1
      reload()
      main.scrollIntoView({block:'start'})
    } else if (id === 'create') edit()
    else if (id === 'reload') reload()
    else if (id === 'acquire') go('acquire')
    else if (id.startsWith('lead-')) openLead(id.slice(5))
  }
  icons()
  reload()
  if (Number(params.id) > 0) openLead(params.id)
  else if (params.create) edit()
  const interval = setInterval(()=>{if (area.isConnected && !document.hidden && !panel.open && !chosen.size && !area.querySelector('.crm-modal[open]'))reload()},60000)
  return () => {
    root.removeEventListener('growth-change',growthChanged)
    clearInterval(interval)
    clearTimeout(timer)
    ticket++
    detailTicket++
    for (const dlg of area.querySelectorAll('dialog[open]')) dlg.close()
  }
}

export function mountTasks(root, ctx) {
  const {api, go, params = {}} = ctx
  const {area, main, admin, members, owner, newTask, toggleTask, taskItem} = common(root,ctx)
  let items = [], tab = 'pending', page = 1, ticket = 0
  const size = 20
  const filters = [
    ['pending','待完成','list-todo',t => !t.done],
    ['overdue','已逾期','alarm-clock',t => !t.done && ago(t.due)],
    ['today','今日到期','calendar-days',t => !t.done && today(t.due)],
    ['done','已完成','circle-check',t => !!t.done],
  ]
  if (filters.some(([key]) => key === params.filter)) tab = params.filter
  main.innerHTML = '<div class="crm-stats" aria-label="按进度过滤"></div>' +
    '<div class="card crm-task-card"><div class="crm-toolbar"><div><strong>跟进任务</strong>' +
    '<span class="crm-total"></span></div><div>' + btn('reload','刷新','refresh-ccw') +
    btn('new','新建任务','plus','btn primary') + '</div></div><div class="crm-filters">' +
    '<label class="crm-search">' + ico('search') + '<input type="search" placeholder="搜索任务或客户" aria-label="搜索任务或客户"></label>' +
    (admin ? '<select aria-label="按负责人筛选">' + opt('','全部负责人') + members(null,true) + '</select>' : '') +
    '<small>按到期时间排序</small></div><div class="crm-results" aria-live="polite">' + waiting + '</div></div>'
  const results = main.querySelector('.crm-results'), stats = main.querySelector('.crm-stats')
  const search = main.querySelector('input')
  const assignee = main.querySelector('select')

  function render() {
    const key = search.value.trim().toLowerCase()
    const visible = items.filter(t => (!assignee?.value || t.owner === Number(assignee.value)) &&
      [t.title, t.customer, owner(t.owner)].join(' ').toLowerCase().includes(key))
    stats.innerHTML = filters.map(([id,title,glyph,match]) =>
      '<button type="button" class="card crm-stat crm-' + id + '" data-crm="tab-' + id + '" aria-pressed="' +
      (tab === id) + '"><span>' + ico(glyph) + '</span><div>' + title + '<b>' +
      visible.filter(match).length + '</b></div></button>').join('')
    const list = visible.filter(filters.find(([id]) => tab === id)[3])
    page = Math.min(page, Math.ceil(list.length/size) || 1)
    main.querySelector('.crm-total').textContent = list.length + ' 条'
    results.innerHTML = (items.length >= 1500 ? '<p class="crm-note">当前只展示按到期时间排列的前 1,500 项任务。</p>' : '') +
      (list.length ? '<div class="crm-tasks">' + list.slice((page-1)*size,page*size).map(t => taskItem(t)).join('') +
      '</div>' + pageNav(list.length,page,size) :
      empty('clipboard-check',items.length ? '此筛选下暂无任务' : '安排下一次客户跟进',
        items.length ? '可尝试切换状态或负责人。' : '关联客户并设置到期时间，任务将分配给对应负责人。',
        items.length ? btn('clear','清空筛选') : btn('new','新建任务','plus','btn primary')))
    icons()
  }
  async function reload() {
    const request = ++ticket
    try {
      const rows = await api('/tasks')
      if (!area.isConnected || ticket !== request) return
      items = rows
      render()
    } catch (e) {
      if (!area.isConnected || ticket !== request) return
      results.innerHTML = empty('circle-alert','暂时无法读取任务', e.message, btn('reload','重试'))
      icons()
    }
  }
  const create = () => newTask(null, () => {
    search.value = ''
    if (assignee) assignee.value = ''
    page = 1
    tab = 'pending'
    return reload()
  })
  main.oninput = e => { if (!e.isComposing) {page = 1; render()} }
  main.onclick = e => {
    const b = e.target.closest('button')
    if (!b || b.disabled) return
    if (b.dataset.task) return toggleTask(b, reload)
    const id = b.dataset.crm
    if (id === 'new') return create()
    if (id === 'reload') return reload()
    if (id.startsWith('lead-')) return go('leads',{id:Number(id.slice(5))})
    if (id === 'clear') {
      search.value = ''
      if (assignee) assignee.value = ''
      tab = 'pending'
      page = 1
    }
    if (id.startsWith('tab-')) { tab = id.slice(4); page = 1 }
    if (id === 'prev' || id === 'next') { page += id === 'next' ? 1 : -1; main.scrollIntoView({block:'start'}) }
    render()
  }
  icons()
  reload()
  if (params.create) create()
  return () => {
    ticket++
    for (const dlg of area.querySelectorAll('dialog[open]')) dlg.close()
  }
}
