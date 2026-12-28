// One channel task per recipient / publishing account. A queued task has not
// yet been delivered. Show gateway acceptance separately from final receipts.
const statuses = {
  pending: ['待审核', 'gold'], queued: ['已排期',''], sending: ['提交中','gold'],
  manual: ['待人工执行','gold'], accepted: ['网关已接收','gold'], delivered: ['已送达',''],
  uncertain: ['待核实','red'], failed: ['失败','red'], completed: ['人工已完成',''],
  cancelled: ['已取消','gray']
}
const kindText = {contact:'客户触达', publish:'内容发布', avatar:'数字人制作'}
const labels = {approve:'批准并排期', manual:'转人工处理', complete:'登记完成', cancel:'取消任务', archive:'核实未执行'}
const rules = {
  approve:['pending'], manual:['pending'], complete:['manual','uncertain'], cancel:['pending','queued','manual'], archive:['uncertain']
}
const grant = (r, channel) => r.identities?.find(x=>x.channel===channel && x.permission==='已授权')
const canReach = (r, channel, due = 0) => !r.in_pool && r.permission !== '已拒绝' &&
  (grant(r,channel)?.expires || 0) > Math.max(Date.now()/1000,due || 0)
const customerName = r => r.company || r.name || r.channel_id || r.phone || '客户 #' + r.id
const isoDate = ms => new Date(ms - new Date(ms).getTimezoneOffset()*60000).toISOString().slice(0,16)
const when = unix => new Date(unix*1000).toLocaleString('zh-CN',{
  year:'numeric', month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false
}).replaceAll('/','-')
const videoHTML = id => '<video controls playsinline preload="none" style="display:block;width:100%;max-height:310px;background:#152326;border-radius:10px" src="/api/video/' +
  Number(id) + '/file"></video>'

export async function distribution(root,ctx) {
  const {api, go, toast, mode, icon, icons, esc, user, params={}, config={}, accounts=[], users=[]} = ctx
  const admin = user.role === 'admin', contact = mode === 'campaign'
  const $ = sel => root.querySelector(sel)
  const $$ = sel => [...root.querySelectorAll(sel)]
  const button = (action, name, glyph, cls='btn', disabled=false) =>
    `<button type="button" class="${cls}" data-dist="${esc(action)}"${disabled?' disabled':''}>${glyph?icon(glyph):''}${esc(name)}</button>`
  const option = (id, name, selected) =>
    `<option value="${esc(id)}"${String(id)===String(selected)?' selected':''}>${esc(name)}</option>`
  const member = id => users.find(u=>u.id===id)?.name || '成员 #' + id
  const hint = (text, warning=false) =>
    `<div class="notice-box${warning?' warning':''}">${icon(warning?'circle-alert':'shield-check')}${esc(text)}</div>`
  const scheduled = isoDate(Date.now()+3600000)
  let kind = contact ? 'contact' : params.kind === 'avatar' ? 'avatar' : 'publish'
  let videos = [], selectedCustomer = null, queryPage = 1, hits = [], total = 0, searching = false
  let lookup = 0, timer, jobsTicket = 0, tab = 'all', jobs = [], queuePage = 1
  let busy = false, submitted = false
  const picked = new Map(), selection = new Set()
  const load = async () => {
    const [v,c] = await Promise.all([
      !contact ? api('/video') : [],
      contact && Number(params.id) ? api('/leads/' + Number(params.id)) : null,
    ])
    videos = v.filter(row => row.status === 'done')
    selectedCustomer = c?.lead || null
  }
  const accountsFor = k => accounts.filter(a => {
    if (k === 'avatar') return a.channel === '数字人'
    return !(k === 'publish' ? ['短信','AI 外呼','数字人'] : ['朋友圈','数字人']).includes(a.channel)
  })

  await load()
  if (!root.isConnected) return
  root.innerHTML = `<div class="stack">
    <div class="workspace">
      <section class="card pad stack">
        <div class="row between"><h2>${contact?'新建客户触达':'准备发布内容'}</h2>
          ${button('write',contact?'生成营销文案':'创作文案','sparkles','s-link')}
        </div>
        ${contact ? '' : `<div class="tabs-flow" id="dist-kinds">${button('publish','矩阵发布','','')}${button('avatar','数字人制作','','')}</div>`}
        <label class="field">任务标题<input id="dist-title" maxlength="500" value="${esc(params.title || (contact && selectedCustomer ? '跟进 · '+customerName(selectedCustomer) : ''))}"
          placeholder="${contact?'如 春季新品老客回访':'标题将随内容提交给渠道'}"></label>
        ${contact ? '' : `<div id="dist-videos" class="stack thin">
          <div class="row between"><strong>关联成片</strong>${button('video','进入视频工作室','video','s-link')}</div>
          <select id="dist-video" aria-label="选择成片">${option('',videos.length?'不附带视频':'暂无成片，可先提交纯文字任务')}
            ${videos.map(v=>option(v.id,(v.title || '未命名成片')+' · #'+v.id,params.video_id)).join('')}</select>
          <div id="dist-player" hidden></div>
        </div>
        <div id="dist-avatar" hidden>${hint('将脚本提交给已登记的数字人服务。形象与声音需先在服务商处完成授权和配置，服务账号对应具体制作方案。')}</div>`}
        <label class="field"><span class="row between"><span id="dist-body-label">发布正文</span><span id="dist-counter" class="muted"></span></span>
          <textarea id="dist-body" rows="8" maxlength="20000" placeholder="输入或粘贴要审核的内容">${esc(params.body)}</textarea>
        </label>
        <div class="row between">
          <label class="row"><input id="dist-later" type="checkbox">指定执行时间</label>
          <span class="hint" id="dist-now">审核通过后执行</span>
          <input type="datetime-local" aria-label="执行时间" id="dist-due" style="width:auto;max-width:100%" value="${scheduled}" hidden>
        </div>
        <div id="dist-notice"></div>
        <div class="row between">
          ${button('preview','预览任务','monitor-play')}
          ${button('submit','提交审核','send','btn primary')}
        </div>
      </section>
      <section class="card pad stack">
        <div class="row between"><h2 id="dist-destination"></h2>
          ${admin?button('accounts','登记账号','settings-2','s-link'):''}
        </div>
        <div id="dist-accounts"></div>
        ${contact?`<div class="line-flow"></div>
          <div class="row between"><strong>已授权客户</strong>${button('leads','客户管理','contact-round','s-link')}</div>
          <div id="dist-origin"></div>
          <input type="search" id="dist-search" aria-label="搜索已授权客户" placeholder="搜索客户、电话、城市或需求" maxlength="180">
          <div class="row between"><span class="tag" id="dist-count"></span><div class="row">
            ${button('pick-page','选中本页','','s-link') + button('clear-targets','清空','','s-link')}</div>
          </div>
          <div id="dist-targets"></div>
          <details><summary style="cursor:pointer;color:var(--primary)">查看已选客户</summary><div id="dist-picked" class="scroll-flow" style="margin-top:9px"></div></details>`:''}
        <div class="line-flow"></div>
        ${hint(config.gateway?'网关已配置。管理员审核后可按排期转交网关，或交由人工执行。':'已绑定直连服务的账号可独立排期。其余任务请由管理员转为人工处理并登记结果。',!config.gateway)}
      </section>
    </div>
    <section class="card pad stack" id="dist-queue" style="scroll-margin-top:85px">
      <div class="row between"><div class="row"><h2>${contact?'触达队列':'发布与制作队列'}</h2><span class="tag gray" id="dist-total"></span></div>
        ${button('refresh','刷新队列','refresh-cw','btn sm')}
      </div>
      <div id="dist-filter" class="tabs-flow"></div>
      <div id="dist-commands" class="row"></div>
      <div id="dist-jobs" aria-live="polite" class="long">正在读取队列…</div>
    </section>
  </div>
  <dialog id="dist-dialog" style="margin:auto;padding:0;border:0;color:var(--ink);background:#fff;border-radius:15px;width:min(610px,94vw);max-height:88dvh;box-shadow:0 12px 80px #142f3980"></dialog>`

  const title = $('#dist-title'), body = $('#dist-body'), video = $('#dist-video')
  const later = $('#dist-later'), due = $('#dist-due'), dialog = $('#dist-dialog')
  const pickedAccounts = () => $$('#dist-accounts input:checked').map(input => accounts.find(a => a.id===Number(input.value))).filter(Boolean)
  const chosen = () => pickedAccounts()[0]
  const dateLabel = () => later.checked && due.value ? when(Date.parse(due.value)/1000) : '审核通过后执行'
  const enable = () => {
    const count = contact ? picked.size : pickedAccounts().length
    if (contact) $('#dist-count').textContent = '已选 ' + picked.size + ' / 200'
    const submit = $('[data-dist="submit"]')
    submit.disabled = busy || submitted || !count || !chosen()
    const text = submitted ? '已提交' : '提交审核' + (count ? ' · ' + count : '')
    if (submit.lastChild?.nodeType === Node.TEXT_NODE) submit.lastChild.nodeValue = text
    else submit.append(document.createTextNode(text))
    $('#dist-counter').textContent = body.value.length.toLocaleString() + ' / 20,000'
  }
  const changed = () => { submitted = false; enable() }
  function renderAccounts() {
    const list = accountsFor(kind)
    $('#dist-destination').textContent = contact?'触达账号':kind==='avatar'?'数字人服务账号':'发布账号'
    $('#dist-notice').innerHTML = hint(contact ?
      '仅显示已登记授权的客户。请确认授权涵盖所选渠道、营销内容与联系时段。' :
      kind==='avatar'?'使用获得本人授权的形象、音色和脚本。制作任务需单独审核。':'提交后每个账号各生成一项待审核任务。请确认文案、音乐和视频拥有使用权。')
    if (!contact) {
      $$('#dist-kinds button').forEach(b => {
        b.classList.toggle('on',b.dataset.dist===kind)
        b.setAttribute('aria-pressed', String(b.dataset.dist===kind))
      })
      $('#dist-videos').hidden = kind==='avatar'
      $('#dist-avatar').hidden = kind!=='avatar'
      if (kind==='avatar') $('#dist-player video')?.pause()
    }
    const initial = contact ? list.find(a=>a.channel===params.channel) || (!params.channel ? list[0] : null) : null
    $('#dist-accounts').innerHTML = list.length ?
      `<div class="stack thin">${!contact?`<div class="row between"><span class="muted">可多选，共 ${list.length} 个账号</span>${button('select-accounts','全选 / 取消','','s-link')}</div>`:''}
        <div class="scroll-flow">${list.map(a=>`<label class="pick"><input type="${contact?'radio':'checkbox'}" name="dist-channel" value="${Number(a.id)}"${a.id===initial?.id?' checked':''}>
          <span class="summary long"><b>${esc(a.name)}</b><br><span class="muted">${esc(a.channel)} · ${esc(a.remote_id)}</span></span></label>`).join('')}</div>
        ${contact && params.channel && !initial?hint('未找到 '+params.channel+' 账号，请先登记或明确改选其他渠道。',true):''}
      </div>` :
      `<div class="inset stack thin"><strong>暂无可用账号</strong><p class="hint">${admin?'请先登记':'请联系管理员登记'}${contact?'企业微信、微信、短信或 AI 外呼等账号':kind==='avatar'?'数字人服务账号':'抖音、视频号、小红书等发布账号'}。</p></div>`
    updateLabel()
    changed()
    icons()
  }
  function updateLabel() {
    const ch = chosen()?.channel
    $('#dist-body-label').textContent = kind==='avatar'?'数字人口播脚本':contact?
      ch==='AI 外呼'?'外呼话术':ch==='短信'?'短信正文':'沟通内容':'发布正文'
    body.placeholder = ch==='AI 外呼'?'填写来电身份说明、咨询问题和转人工条件':contact?'填写拟发送的内容，提交后需管理员审核':'在这里编辑正文或口播脚本'
  }
  function showVideo(fill) {
    const v = videos.find(v=>v.id===Number(video.value))
    $('#dist-player').hidden = !v
    $('#dist-player').innerHTML = v ? videoHTML(v.id) : ''
    if (v && fill) {
      if (!title.value.trim()) title.value = v.title
      if (!body.value.trim()) body.value = v.script
    }
    changed()
  }
  body.oninput = title.oninput = changed
  later.onchange = () => {
    $('#dist-now').hidden = later.checked
    due.hidden = !later.checked
    changed()
  }
  due.oninput = changed
  if (video) video.onchange = () => showVideo(true)

  function selectionList(modified=true) {
    $('#dist-picked').innerHTML = [...picked.values()].map(r =>
      `<div class="row between inset"><span class="summary long">${esc(customerName(r))}</span>${button('remove-'+r.id,'移除','','s-link')}</div>`
    ).join('') || '<span class="hint">尚未选择客户</span>'
    $$('#dist-targets input').forEach(i => { i.checked = picked.has(Number(i.value)) })
    if (modified) changed()
    else enable()
  }
  function targets() {
    const channel = chosen()?.channel
    $('[data-dist="pick-page"]').disabled = searching || !hits.some(r => canReach(r,channel))
    $('#dist-targets').innerHTML = !channel ? '<p class="hint">请先选择触达账号。</p>' : searching ?
      '<p class="hint">正在查找已授权客户…</p>' : !total ? '<div class="inset hint">暂无匹配的已授权客户。可在客户管理中核对授权依据及联系方式。</div>' :
      `<div class="stack thin"><div class="scroll-flow">${hits.map(r => {
        const ok = canReach(r,channel)
        const auth = grant(r,channel)
        const target = ok ? [auth.target,auth.scope,'有效至 '+when(auth.expires)].join(' · ') : '本渠道未授权或已到期'
        return `<label class="pick"><input type="checkbox" value="${Number(r.id)}"${ok?'':' disabled'}${picked.has(r.id)?' checked':''}>
          <span class="summary long">${esc(customerName(r))}<br><span class="muted">${esc(target)}</span></span>
          ${r.score>=70?'<span class="tag">高意向</span>':''}</label>`
      }).join('')}</div><div class="row between">
        ${button('back','上一页','','btn sm',queryPage<=1)}
        <span class="hint">${queryPage} / ${Math.ceil(total/20)} · ${total} 位</span>
        ${button('forward','下一页','','btn sm',queryPage*20>=total)}</div></div>`
    icons()
  }
  async function searchLeads() {
    clearTimeout(timer)
    const current = ++lookup
    const channel = chosen()?.channel
    searching = true
    hits=[]
    targets()
    if (!channel) { searching = false; return }
    const query = new URLSearchParams({q:$('#dist-search').value.trim(), permission:'已授权',channel,page:queryPage,limit:20})
    try {
      const result = await api('/leads?' + query)
      if (current!==lookup || !root.isConnected) return
      hits = result.items
      total = result.total
      let modified = false
      for (const r of hits) {
        const previous = picked.get(r.id)
        if (previous && (!canReach(r,channel) || previous.version!==r.version)) {
          picked.delete(r.id)
          modified = true
        }
      }
      searching = false
      targets()
      selectionList(modified)
      if (modified) toast('部分客户信息已变化，已取消勾选，请重新核对','error')
    } catch (error) {
      if (!root.isConnected || current!==lookup) return
      searching = false
      $('#dist-targets').innerHTML = hint(error.message,true)+button('retry','重新加载','refresh-cw','s-link')
      icons()
    }
  }
  function channelChanged(allowInitial=false) {
    const channel = chosen()?.channel
    picked.clear()
    updateLabel()
    let notice = ''
    if (selectedCustomer) {
      if (canReach(selectedCustomer,channel) && channel && allowInitial) picked.set(selectedCustomer.id,selectedCustomer)
      else if (selectedCustomer.permission!=='已授权' || selectedCustomer.in_pool) {
        notice = hint(customerName(selectedCustomer)+' 尚未授权或已拒绝联系，本次已排除。',true)
      } else if (channel && !canReach(selectedCustomer,channel)) {
        notice = hint(customerName(selectedCustomer)+' 缺少本渠道的有效授权，请先核对客户资料。',true)
      }
    }
    if (!allowInitial && channel) notice += '<p class="hint">渠道已更改，请重新核对并勾选客户。</p>'
    $('#dist-origin').innerHTML = notice
    queryPage = 1
    selectionList()
    return searchLeads()
  }
  $('#dist-accounts').onchange = () => contact ? channelChanged() : changed()
  if (contact) {
    $('#dist-search').oninput = e => {
      if (e.isComposing) return
      lookup++
      clearTimeout(timer)
      queryPage = 1
      timer = setTimeout(() => { if (root.isConnected) searchLeads() },230)
    }
    $('#dist-targets').onchange = e => {
      const row = hits.find(item => item.id === Number(e.target.value))
      if (!row || !canReach(row,chosen()?.channel)) return
      if (e.target.checked && picked.size>=200) {
        e.target.checked=false
        return toast('每批最多 200 位客户','error')
      }
      if (e.target.checked) picked.set(row.id,row)
      else picked.delete(row.id)
      selectionList()
    }
  }

  function openDialog(heading, content, confirmText, action) {
    dialog.innerHTML = `<div class="stack pad long"><div class="row between"><h2>${esc(heading)}</h2>
      ${button('close-dialog','关闭','x','s-link')}</div>${content}
      <div class="form-error" role="alert" hidden></div>
      <div class="row right">${button('close-dialog',action?'返回':'知道了')}
      ${action ? button('confirm',confirmText,'check','btn primary'):''}</div></div>`
    dialog.setAttribute('aria-label',heading)
    dialog.oncancel = e => { if (busy) e.preventDefault() }
    dialog.onclose = () => { if (!dialog.open) dialog.innerHTML = '' }
    icons()
    if (!dialog.open) dialog.showModal()
    if (!action) return
    const confirm = dialog.querySelector('[data-dist="confirm"]')
    confirm.onclick = async () => {
      if (busy) return
      const error = dialog.querySelector('.form-error')
      error.hidden = true
      busy = true
      confirm.disabled = true
      try {
        await action()
        dialog.close()
      } catch (e) {
        error.textContent = e.message
        error.hidden = false
      } finally {
        busy = false
        confirm.disabled = false
        enable()
      }
    }
  }
  function mediaFor(job) {
    return job.video_id ? `<details><summary>查看成片 #${Number(job.video_id)}</summary>
      ${videoHTML(job.video_id)}<a class="s-link" download href="/api/video/${Number(job.video_id)}/file">下载成片</a></details>`:''
  }
  function preview(submit) {
    const recipients = [...picked.values()]
    const selected = pickedAccounts()
    const v = kind==='publish' ? Number(video.value) || null : null
    const time = later.checked ? Math.floor(Date.parse(due.value)/1000) : null
    if (!title.value.trim() || !body.value.trim()) return toast('请先填写任务标题和正文','error')
    if (title.value.length>500 || body.value.length>20000) return toast('标题最多 500 字，正文最多 20,000 字，请精简后重试','error')
    if (later.checked && (!time || time*1000<=Date.now() || time*1000>Date.now()+730*86400000)) {
      return toast('请选择未来两年内的执行时间','error')
    }
    if (submit && (!selected.length || contact && !recipients.length)) return toast('请先选择账号和目标','error')
    if (selected.length>200 || recipients.length>200) return toast('单批最多 200 项','error')
    if (contact && recipients.some(r=>!canReach(r,selected[0]?.channel,time))) {
      return toast('部分客户的渠道授权已过期或未覆盖排期，请重新核对','error')
    }
    const payload = {kind,title:title.value.trim(), body:body.value.trim(), video_id:v, due:time,
      accounts:selected.map(a=>a.id), leads:recipients.map(r=>r.id),
      versions:Object.fromEntries(recipients.map(r=>[r.id,r.version]))}
    const html = `<div class="inset stack thin">
      <div class="row"><span class="tag">${kindText[kind]}</span><span class="muted">${esc(dateLabel())}</span></div>
      <strong>${esc(payload.title)}</strong>
      <div class="copy-text" style="max-height:230px;overflow:auto">${esc(payload.body)}</div>${mediaFor(payload)}
      </div><div class="stack thin"><b>账号 · ${selected.length}</b>
      <div class="scroll-flow">${selected.map(a=>`<div>${esc(a.channel)} · ${esc(a.name)} · ${esc(a.remote_id)}</div>`).join('')||'尚未选择'}</div></div>
      ${contact ? `<div class="stack thin"><b>客户 · ${recipients.length}</b><div class="scroll-flow">
        ${recipients.map(r=>`<div>${esc(customerName(r))} · ${esc(grant(r,selected[0]?.channel)?.target)} · ${esc(grant(r,selected[0]?.channel)?.scope)}</div>`).join('')||'尚未选择'}</div></div>`:''}
      ${hint('本次仅提交审核。通过管理员确认后才会进入执行队列。')}`
    openDialog(submit?'确认提交审核':'任务预览',html,'确认提交',submit ? async () => {
      if (submitted) throw new Error('此内容已经提交，请先检查队列')
      const res = await api('/jobs',{method:'POST',body:payload})
      submitted = true
      toast('已提交 ' + res.ids.length + ' 项任务，等待审核')
      tab='pending'; queuePage=1; selection.clear()
      await refreshQueue()
      if (root.isConnected) $('#dist-queue').scrollIntoView({block:'start'})
    } : null)
  }

  const groups = {
    all:['全部',()=>true],
    pending:['待审核',j=>j.status==='pending'],
    manual:['人工处理',j=>['manual','uncertain'].includes(j.status)],
    active:['执行中',j=>['queued','sending','accepted'].includes(j.status)],
    done:['已完成',j=>['completed','delivered'].includes(j.status)],
    stopped:['失败或取消',j=>['failed','cancelled'].includes(j.status)]
  }
  const can = (j,action) => (admin || (action==='cancel' && j.creator===user.id)) && rules[action].includes(j.status)
  const eligible = j => Object.keys(rules).some(action=>can(j,action))
  const visibleJobs = () => jobs.filter(groups[tab][1])
  const pagedJobs = () => visibleJobs().slice((queuePage-1)*12,queuePage*12)
  function jobContent(j,full=false) {
    const [name,tint] = statuses[j.status] || ['未知状态','gray']
    const target = j.lead ? `<div class="row"><b>${esc(j.customer || ('客户 #'+ j.lead))}</b>
      <span class="muted">${esc(j.sent_to)}</span>${full?'':button('lead-'+j.lead,'客户详情','','s-link')}</div>` : ''
    const details = `<p class="hint">创建人 ${esc(member(j.creator))} · ${esc(when(j.created))}</p>
      <div class="copy-text" style="max-height:240px;overflow:auto">${esc(j.body)}</div>${mediaFor(j)}`
    return `<div class="stack thin"><div class="row">
       <span class="tag ${tint}">${name}</span><b class="long">${esc(j.title)}</b>
       <span class="muted">#${Number(j.id)}</span></div>
       <div class="row hint"><span>${kindText[j.kind]} · ${esc(j.channel)} · ${esc(j.account_name)}${j.route?' · '+esc(j.route):''}</span>
       <span>${icon('calendar-clock')} ${esc(when(j.due))}</span></div>${target}
       ${j.lead && ['pending','queued','manual'].includes(j.status) ? '<div class="hint">'+esc(j.consent_scope || '待核查授权')+' · '+
         (j.consent_state==='已授权' && j.consent_expires*1000>Date.now()?'有效至 '+esc(when(j.consent_expires)):'授权失效，禁止执行')+'</div>' : ''}
       ${j.result?`<div class="hint copy-text">${esc(j.result)}</div>`:''}
       ${full?details:`<details><summary>查看内容与记录</summary>${details}
          <div class="row">${button('copy-'+j.id,'复制正文','copy','s-link')}</div></details>`}
      </div>`
  }
  function commands() {
    const rows = jobs.filter(j=>selection.has(j.id))
    const ready=rows.every(j=>j.route===undefined?config.gateway:!!j.route)
    const selectables = pagedJobs().filter(eligible)
    const allChecked = selectables.length && selectables.every(j=>selection.has(j.id))
    const actions = rows.length ? Object.keys(rules).filter(action=>rows.every(j=>can(j,action))) : []
    $('#dist-commands').innerHTML = !selectables.length && !rows.length ? '' :
      `${button('select-jobs',allChecked?'取消本页':'全选本页','list-checks','btn sm',!selectables.length)}
       <span class="hint">已选 ${rows.length} 项</span>
       ${rows.length?button('clear-jobs','清空','','s-link'):''}
       ${actions.map(action=>button('act-'+action,labels[action],'',
          action==='approve' && ready?'btn sm primary':action==='cancel'?'btn sm danger':'btn sm',action==='approve' && !ready)).join('')}
       ${actions.includes('approve') && !ready?'<span class="hint">所选任务有未接入的渠道，请检查账号或选择人工处理。</span>':''}
       ${rows.length && !actions.length?'<span class="hint">请勾选状态相同的任务。</span>':''}`
    $$('#dist-jobs [data-job]').forEach(input=>{ input.checked = selection.has(Number(input.dataset.job)) })
    icons()
  }
  function renderQueue() {
    const filtered = visibleJobs()
    queuePage = Math.min(queuePage,Math.ceil(filtered.length/12)||1)
    $('#dist-total').textContent = jobs.length + ' 项'
    $('#dist-filter').innerHTML = Object.entries(groups).map(([id,[text,fn]])=>
      button('filter-'+id, text + ' ' + jobs.filter(fn).length, '', id===tab?'on':'')).join('')
    $('#dist-jobs').innerHTML = !filtered.length ?
      `<div class="empty-flow"><span class="s-icon">${icon('list-checks')}</span><strong>${jobs.length?'此状态下暂无任务':'暂无渠道任务'}</strong>
      <span>提交后可在这里核对内容、排期和执行结果。</span></div>` :
      pagedJobs().map(j=>`<div class="job"><input type="checkbox" data-job="${Number(j.id)}" aria-label="选择任务 #${Number(j.id)}"${eligible(j)?'':' disabled'}>${jobContent(j)}</div>`).join('') +
      (filtered.length > 12 ? `<div class="row right">${button('jobs-prev','上一页','','btn sm',queuePage<=1)}
        <span class="muted">${queuePage} / ${Math.ceil(filtered.length/12)}</span>
        ${button('jobs-next','下一页','','btn sm',queuePage*12>=filtered.length)}</div>` : '')
    commands()
  }
  async function refreshQueue() {
    const request = ++jobsTicket
    try {
      const all = await api('/jobs')
      if (!root.isConnected || request!==jobsTicket) return
      jobs = all.filter(j => contact ? j.kind==='contact' : j.kind!=='contact')
      selection.clear()
      renderQueue()
      if (all.length>=500) $('#dist-total').textContent += ' · 仅含最近 500 项渠道任务'
    } catch (error) {
      if (request===jobsTicket && root.isConnected) {
        jobs=[]
        selection.clear()
        $('#dist-filter').innerHTML = $('#dist-commands').innerHTML = ''
        $('#dist-jobs').innerHTML = hint(error.message,true)
        icons()
      }
    }
  }

  function review(action) {
    const rows = jobs.filter(j=>selection.has(j.id))
    if (!rows.length || rows.length>200 || rows.some(j=>!can(j,action))) {
      return toast('请重新选择可操作的任务，每次最多 200 项','error')
    }
    const descriptions = {
      approve:'批准后，已到期的任务可能立即对外发布、发送消息或拨打电话。请逐项核实内容、授权范围、目标和执行时间。',
      manual:'仅将任务交给人工执行，系统不会自动发送。请在实际操作后登记执行结果。',
      complete:'仅在确认已实际完成，或已核实渠道送达后登记。所填记录将应用到所有选中任务。',
      archive:'仅在已确认渠道未执行时归档。此操作不会撤销外部任务，也不会自动重新投递。',
      cancel:'取消后将从待执行任务中移除，已取消的任务无法重新开启。'
    }
    const content = hint(descriptions[action], action!=='manual') +
      `<div class="stack">${rows.map(j=>`<div class="inset">${jobContent(j,true)}</div>`).join('')}</div>` +
      (['complete','archive'].includes(action)?`<label class="field">执行结果与凭据<textarea id="dist-proof" rows="3" maxlength="1000"
        placeholder="填写渠道、执行时间、结果或回执编号" required></textarea></label>`:'') +
      (action==='approve'?`<label class="pick"><input type="checkbox" id="dist-ack">已逐项核对账号、收件人、内容和时间，同意实际执行</label>`:'')
    openDialog(labels[action] + ' · ' + rows.length + ' 项', content, '确认'+labels[action], async () => {
      const result = $('#dist-proof')?.value.trim() || ''
      if (['complete','archive'].includes(action) && !result) throw new Error('请填写执行结果')
      if (action==='approve' && !$('#dist-ack').checked) throw new Error('请先确认已核对执行内容')
      await api('/jobs/review',{method:'POST',body:{ids:rows.map(j=>j.id),action,result}})
      toast('已更新 ' + rows.length + ' 项任务')
      await refreshQueue()
    })
  }
  $('#dist-jobs').onchange = e => {
    const input = e.target, id = Number(input.dataset.job)
    if (!id) return
    input.checked ? selection.add(id) : selection.delete(id)
    commands()
  }
  root.onclick = async event => {
    const b = event.target.closest('[data-dist]')
    if (!b || b.disabled || busy) return
    const a = b.dataset.dist
    if (a==='close-dialog') return dialog.close()
    if (a==='confirm') return
    if (a==='write') return go('writing',{kind:contact?'campaign':'content',draft:{title:title.value,body:body.value}})
    if (a==='accounts') return go('settings',{tab:'accounts'})
    if (a==='leads') return go('leads',selectedCustomer ? {id:selectedCustomer.id} : {})
    if (a==='video') return go('video')
    if (a==='publish' || a==='avatar') {
      if (kind===a) return
      kind=a
      renderAccounts()
    } else if (a==='select-accounts') {
      const inputs = $$('#dist-accounts input')
      const select = inputs.some(input=>!input.checked)
      inputs.forEach(input=>input.checked=select)
      changed()
    } else if (a==='preview' || a==='submit') preview(a==='submit')
    else if (a==='back' || a==='forward' || a==='retry') {
      if (a!=='retry') queryPage+=a==='back'?-1:1
      await searchLeads()
    } else if (a==='pick-page') {
      for (const r of hits) {
        if (picked.size>=200) { toast('每批最多选择 200 位客户','error'); break }
        if (canReach(r,chosen()?.channel)) picked.set(r.id,r)
      }
      selectionList()
    } else if (a==='clear-targets') { picked.clear(); selectionList() }
    else if (a.startsWith('remove-')) { picked.delete(Number(a.slice(7))); selectionList() }
    else if (a==='refresh') await refreshQueue()
    else if (a.startsWith('filter-')) {
      selection.clear()
      tab=a.slice(7)
      queuePage=1
      renderQueue()
    } else if (a==='jobs-prev' || a==='jobs-next') {
      queuePage += a==='jobs-prev'?-1:1
      renderQueue()
      $('#dist-queue').scrollIntoView({block:'start'})
    } else if (a==='select-jobs') {
      const rows = pagedJobs().filter(eligible)
      const all = rows.every(j=>selection.has(j.id))
      rows.forEach(j=>all ? selection.delete(j.id) : selection.add(j.id))
      commands()
    } else if (a==='clear-jobs') { selection.clear(); commands() }
    else if (a.startsWith('act-')) review(a.slice(4))
    else if (a.startsWith('lead-')) go('leads',{id:Number(a.slice(5))})
    else if (a.startsWith('copy-')) {
      const j = jobs.find(j=>j.id===Number(a.slice(5)))
      try { await navigator.clipboard.writeText(j.body); toast('已复制任务正文') }
      catch { toast('无法访问剪贴板，请手动选择正文进行复制','error') }
    }
  }
  renderAccounts()
  if (!contact) showVideo(true)
  await Promise.all([refreshQueue(),contact?channelChanged(true):null])
}
