import {salesAgents, insightText} from './sales_assist.js'
// Website conversations never enter browser storage. Poll only the active
// workspace and preserve staff drafts in memory while switching visitors.
export function inbox(root, ctx) {
  const {api, user, icon, icons, esc, fmt, toast, go} = ctx
  const admin = user.role === 'admin'
  const find = s => root.querySelector(s)
  let disposed = false, tab = ctx.params?.tab === 'settings' ? 'settings' :
    (admin && ctx.params?.tab === 'agents' ? 'agents':'messages'), loadedAgents = false
  let selected = null, info = null, current = null, pending = false
  let detailController, listController, latestList = '', latestMessages = '', dirty = false
  const drafts = new Map()
  const writes = new AbortController()
  const active = () => !disposed && root.isConnected
  const label = m => m.name?.trim() || '访客 '+m.id
  const selectedItem = () => info?.items.find(m => m.id === selected)
  const open = flag => flag ? '已开启' : '已关闭'
  const indicator = flag => '<span class="tag '+(flag ? '':'gray')+'">'+icon(flag?'radio':'power')+open(flag)+'</span>'
  const empty = (ic, title, tip) => '<div class="empty-flow jw-ib-empty"><span class="s-icon">'+icon(ic)+'</span><strong>'+title+'</strong><p>'+tip+'</p></div>'
  const field = (title, value, key, button) => '<label class="field">'+title+
    '<span class="jw-ib-copy"><textarea rows="'+(key === 'url' ? 1:3)+'" class="path-text" readonly data-text="'+key+'">'+esc(value)+
    '</textarea><button type="button" class="btn sm" data-copy="'+key+'">'+icon('copy')+button+'</button></span></label>'
  const state = '<div class="row between jw-ib-toolbar"><div class="tabs-flow" aria-label="客服管理">'+
    '<button type="button" data-tab="messages">访客会话 <span data-badge></span></button>'+
    '<button type="button" data-tab="settings">接待与接入</button>'+
    (admin?'<button type="button" data-tab="agents">AI 销售员工</button>':'')+'</div>'+
    '<div class="row"><span data-enabled></span><button type="button" class="btn sm" data-refresh>'+icon('refresh-cw')+'刷新</button></div></div>'
  root.innerHTML = '<div class="stack jw-ib">'+state+
    '<div class="notice-box warning" role="status" hidden data-warning></div>'+
    '<div class="notice-box warning" data-off hidden>官网接待已关闭，仍可查看已有会话。启用前请在知识库添加使用场景为「公开客服」的资料。'+
    (admin?'<button class="s-link" type="button" data-configure>配置接待 '+icon('arrow-right')+'</button>':'需要开放访客入口时，请联系管理员。')+'</div>'+
    '<div data-page="messages" class="jw-ib-desk card"><div class="jw-ib-left">'+
    '<div class="jw-ib-filter"><div class="row between"><h3>最近会话</h3><span class="quiet">每 5 秒刷新</span></div>'+
    '<input type="search" placeholder="搜索访客或最近消息" aria-label="搜索访客或最近消息" autocomplete="off">'+
    '<div class="row quiet"><label><input type="checkbox" data-unread>只看未读</label><span data-count></span></div></div>'+
    '<div class="jw-ib-list" aria-label="访客列表"><div class="empty-flow">读取中…</div></div></div>'+
    '<section class="jw-ib-right" aria-label="当前对话">'+empty('messages-square','选择一位访客','在这里查看会话记录，也可以接手回复。')+'</section></div>'+
    '<div data-page="settings" class="grid2" hidden></div><div data-page="agents" hidden></div></div>'
  const warn = find('[data-warning]'), reload = find('[data-refresh]'), list = find('.jw-ib-list')
  const panel = find('.jw-ib-right'), setup = find('[data-page=settings]')
  const search = find('input[type=search]'), unread = find('[data-unread]')
  const showWarning = text => {
    warn.textContent = text
    warn.hidden = !text
  }

  function showPage(next) {
    if (pending) return
    tab = next
    root.querySelectorAll('[data-page]').forEach(p => {p.hidden = p.dataset.page !== tab})
    root.querySelectorAll('[data-tab]').forEach(b => {
      const on = b.dataset.tab === tab
      b.classList.toggle('on', on)
      b.setAttribute('aria-pressed', String(on))
    })
    if (next !== 'messages') {
      detailController?.abort()
      find('[data-off]').hidden = true
      if (next === 'agents' && admin && !loadedAgents) {
        loadedAgents = true
        salesAgents(find('[data-page=agents]'), {...ctx,showSettings:()=>showPage('settings')})
      }
    } else {
      find('[data-off]').hidden = !info || info.enabled
      if (selected && !document.hidden) loadMessages()
    }
  }

  function renderList() {
    if (!info) return
    const query = search.value.trim().toLowerCase()
    const filtered = info.items.filter(m => (!unread.checked || m.unread) &&
      (!query || (label(m)+' '+(m.last||'')).toLowerCase().includes(query)))
    const unreadTotal = info.items.reduce((sum,m) => sum + (Number(m.unread)||0),0)
    find('[data-badge]').textContent = unreadTotal ? '('+unreadTotal+')':''
    find('[data-count]').textContent = filtered.length+' 个会话'
    const content = filtered.map(m =>
      '<button type="button" class="jw-ib-item" data-thread="'+Number(m.id)+'" aria-pressed="'+(m.id===selected)+'">'+
      '<span class="avatar">'+esc([...label(m)][0])+'</span><span class="jw-ib-summary">'+
      '<span class="row between"><strong class="ellipsis">'+esc(label(m))+'</strong><span class="quiet">'+esc(fmt(m.updated))+'</span></span>'+
      '<span class="ellipsis muted">'+esc(m.last || '暂无消息')+'</span>'+
      '<span class="row"><span class="quiet">'+(m.takeover?'人工接待':'自动接待')+'</span>'+
      (m.unread?'<span class="jw-ib-dot">'+esc(m.unread)+' 条未读</span>':'')+'</span></span></button>').join('') ||
      (info.items.length ? empty('search','没有匹配的会话','试试其他关键词或取消未读筛选。') :
        empty('inbox','暂无会话','访客发起咨询后，会话将出现在这里。'))
    if (content === latestList) return
    latestList = content
    const previous = list.scrollTop
    const focus = list.contains(document.activeElement) ? document.activeElement?.dataset?.thread : ''
    list.innerHTML = content
    list.scrollTop = previous
    if (focus) list.querySelector('[data-thread="'+Number(focus)+'"]')?.focus({preventScroll:true})
    icons()
  }

  function displayThread() {
    const item = selectedItem()
    if (!item) return
    panel.innerHTML =
      '<header class="row between"><div class="summary"><h3 class="long" data-name></h3><div class="quiet" data-state>正在加载会话…</div></div>'+
      '<div class="row"><button type="button" class="flat" data-crm>'+icon('contact-round')+'客户档案</button>'+
      '<button type="button" class="btn sm" data-switch disabled>切换接待</button></div></header>'+
      '<details class="jw-ib-facts" hidden><summary>沟通摘要 · 仅内部可见</summary><div class="hint" data-facts></div><div class="hint" data-next></div></details>'+
      '<div class="jw-ib-history" role="log" aria-label="会话消息"></div>'+
      '<form class="jw-ib-compose" hidden><textarea rows="3" maxlength="2000" required aria-label="人工回复" placeholder="回复当前访客，请避免发送内部信息"></textarea>'+
      '<div class="row between"><span class="quiet">Ctrl + Enter 发送</span><button class="btn primary" type="submit">'+icon('send')+'发送回复</button></div></form>'+
      '<div class="jw-ib-auto muted">'+icon('bot')+' 切换为人工接待后可以直接回复访客。</div>'
    find('[data-name]').textContent = label(item)
    find('[data-crm]').hidden = !item.lead
    find('[data-crm]').onclick = () => {
      const lead = selectedItem()?.lead
      if (lead && !pending) go('leads', {id:lead})
    }
    find('[data-switch]').onclick = () => {
      if (!current || pending) return
      const take = !current.takeover
      if (!take && !confirm('恢复自动接待后，新消息将由助手处理。确认继续？')) return
      changeThread('PUT', {takeover:take}, take ? '已切换为人工接待':'已恢复自动接待')
    }
    const editor = find('.jw-ib-compose textarea')
    editor.value = drafts.get(selected) || ''
    editor.oninput = () => {
      if (editor.value) drafts.set(selected,editor.value)
      else drafts.delete(selected)
    }
    editor.onkeydown = e => {
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter' && !e.isComposing) {
        e.preventDefault()
        editor.form.requestSubmit()
      }
    }
    editor.form.onsubmit = e => {
      e.preventDefault()
      if (!current?.takeover || pending) return
      const text = editor.value.trim()
      if (!text) return toast('请输入回复内容。','error')
      changeThread('POST', {text}, '回复已提交')
    }
    icons()
  }

  function renderMessages(target) {
    const item = selectedItem()
    if (!item || !current || target !== selected) return
    item.unread = 0
    item.takeover = current.takeover
    renderList()
    find('[data-name]').textContent = label(item)
    find('[data-state]').textContent = current.takeover ? '人工接待中'+(current.handoff?' · '+current.handoff:'') : '自动接待中'
    find('[data-crm]').hidden = !item.lead
    const toggle = find('[data-switch]')
    const card = current.insight
    find('.jw-ib-facts').hidden = !card
    if (card) {
      find('[data-facts]').textContent = insightText(card) || '暂未提取到具体需求'
      find('[data-next]').textContent = '下一步 · '+card.suggestion
      const facts = find('.jw-ib-facts')
      if(current.takeover && facts.dataset.mode!=='staff')facts.open=true
      facts.dataset.mode=current.takeover?'staff':'auto'
      facts.querySelector('summary').textContent = '沟通摘要 · 意向 '+Number(card.score)+' 分 · '+
        Number(card.count)+' 条客户原话'+(card.employee?' · '+card.employee:'')+' · 仅内部可见'
    }
    toggle.disabled = pending
    toggle.textContent = current.takeover ? '恢复自动接待' : '人工接管'
    find('.jw-ib-compose').hidden = !current.takeover
    find('.jw-ib-auto').hidden = current.takeover
    const history = find('.jw-ib-history')
    const names = {visitor:'访客', ai:'AI 助手', staff:'人工客服'}
    const html = current.messages.map(message => {
      const role = Object.hasOwn(names,message.role) ? message.role:'visitor'
      return '<div class="jw-ib-message jw-ib-'+role+'"><div class="quiet">'+names[role]+' · '+esc(fmt(message.created))+'</div>'+
        '<div class="jw-ib-bubble" dir="auto">'+esc(message.text)+'</div></div>'
    }).join('') || '<div class="empty-flow">暂无消息</div>'
    if (latestMessages !== html) {
      const bottom = !latestMessages || history.scrollHeight-history.scrollTop-history.clientHeight<80
      latestMessages = html
      history.innerHTML = html
      if (bottom) history.scrollTop = history.scrollHeight
    }
  }

  async function loadMessages() {
    if (pending || !selected || tab!=='messages' || !active() || document.hidden) return
    detailController?.abort()
    const controller = detailController = new AbortController(), target = selected
    try {
      const data = await api('/inbox/'+target, {signal:controller.signal})
      if (active() && !controller.signal.aborted && target===selected && selectedItem()) {
        current = data
        renderMessages(target)
      }
    } catch (e) {
      if (!active() || controller.signal.aborted || target !== selected) return
      current = null
      find('[data-switch]').disabled = true
      find('[data-state]').textContent = '读取失败，请刷新'
      find('.jw-ib-compose').hidden = true
      find('.jw-ib-auto').hidden = true
      find('.jw-ib-facts').hidden = true
      find('[data-facts]').textContent = ''
      find('[data-next]').textContent = ''
      find('.jw-ib-history').textContent = ''
      latestMessages = ''
      showWarning(e.message)
    }
  }

  async function changeThread(method, body, success) {
    if (!current || !selectedItem() || pending) return
    const id = selected, editor = find('.jw-ib-compose textarea')
    const button = method==='POST' ? find('.jw-ib-compose button') : find('[data-switch]')
    detailController?.abort()
    listController?.abort()
    pending = true
    find('[data-switch]').disabled = true
    find('.jw-ib-compose button').disabled = true
    editor.readOnly = true
    button.classList.add('wait')
    try {
      await api('/inbox/'+id, {method, body, signal:writes.signal})
      if (!active()) return
      if (method==='POST') {
        drafts.delete(id)
        editor.value = ''
      }
      toast(success)
    } catch (e) {
      if (active()) toast(e.message+(method==='POST'?' 请先核对记录，避免重复发送。':''),'error')
    } finally {
      pending = false
      if (active()) {
        button.classList.remove('wait')
        editor.readOnly = false
        find('.jw-ib-compose button').disabled = false
        await refresh(true)
      }
    }
  }

  function makeSetup(url) {
    const snippet = '<a href="'+esc(url)+'" target="_blank" rel="noopener noreferrer">在线咨询</a>'
    const iframe = '<iframe title="在线咨询" src="'+esc(url)+'" width="100%" height="600" loading="lazy" referrerpolicy="no-referrer"></iframe>'
    setup.innerHTML =
      '<section class="card pad stack"><div class="row between"><h3 class="row">'+icon('bot')+'自动接待</h3><span data-current></span></div>'+
      '<div class="notice-box">'+icon('shield-check')+'访客客服只读取有效的「公开客服」资料。请先在 FAQ 等知识库添加资料，访问范围选择「企业全员」，使用场景选择「公开客服」。</div>'+
      '<form class="stack"><label class="pick"><input type="checkbox" name="enabled" '+(admin?'':'disabled')+'>开放官网访客咨询入口</label>'+
      '<label class="field">访客欢迎语<textarea name="welcome" rows="4" maxlength="500" required '+(admin?'':'readonly')+'></textarea></label>'+
      (admin?'<div class="row"><button type="submit" class="btn primary">'+icon('save')+'保存接待设置</button><span class="quiet" data-unsaved></span></div>':
        '<p class="hint">仅管理员可修改接待设置。</p>')+'</form>'+
      '<div class="line-flow"></div><div class="stack thin"><h3>助手人设</h3><p class="hint copy-text" data-agent></p>'+
      '<div class="row"><button type="button" class="s-link" data-knowledge>'+icon('book-open-text')+'维护知识库</button>'+
      '<button type="button" class="s-link" data-agent-link>'+icon('settings-2')+'助手设置</button>'+
      (admin?'<button type="button" class="s-link" data-manage-agents>'+icon('bot')+'管理 AI 销售员工</button>':'')+'</div></div>'+
      '<p class="hint">接待前请核对对外口径。避免在可检索材料中放入个人资料、内部价格或未公开的合同。</p></section>'+
      '<section class="card pad stack"><div class="row between"><h3 class="row">'+icon('globe')+'官网接入</h3>'+
      '<a class="btn sm" target="_blank" rel="noopener noreferrer" href="'+esc(url)+'">'+icon('external-link')+'预览入口</a></div>'+
      '<div class="notice-box warning">本机地址仅供演示。对外开放前，请部署可从外部访问的 HTTPS 服务，并在公网域名下重新复制链接。</div>'+
      field('访客链接',url,'url','复制链接')+
      field('嵌入官网的咨询按钮',snippet,'snippet','复制代码')+
      '<p class="hint">添加按钮后，访客点击将在新窗口打开咨询页。关闭接待时入口可预览，无法开始新咨询。</p>'+
      '<details class="jw-ib-embed"><summary>直接在官网内嵌客服窗口</summary><div class="stack thin">'+
      '<p class="hint">嵌入前请在服务端 .env 中设置官网域名并重启。例如，<span class="path-text">CHAT_FRAME_ORIGIN=https://www.example.com</span>。浏览器阻止内嵌时，可以使用上面的咨询按钮。</p>'+
      field('内嵌客服窗口',iframe,'iframe','复制代码')+'</div></details></section>'
    const form = setup.querySelector('form')
    const welcome = form.elements.namedItem('welcome'), enabled = form.elements.namedItem('enabled')
    const update = () => {
      dirty = welcome.value !== info.welcome || enabled.checked !== info.enabled
      if (admin) find('[data-unsaved]').textContent = dirty?'修改未保存':''
    }
    form.oninput = update
    form.onsubmit = async e => {
      e.preventDefault()
      if (!admin || pending) return
      const body = {enabled:enabled.checked, welcome:welcome.value.trim()}
      if (!body.welcome) return toast('请填写欢迎语。','error')
      if (body.enabled && !info.enabled && !confirm('确认已核对公开资料并开启访客接待？启用后，可访问此地址的访客可以发起咨询。')) return
      listController?.abort()
      const button = form.querySelector('button')
      button.classList.add('wait')
      pending = button.disabled = enabled.disabled = welcome.readOnly = true
      try {
        await api('/inbox', {method:'PUT', body, signal:writes.signal})
        if (!active()) return
        dirty = false
        toast('接待设置已保存')
      } catch (err) {
        if (active()) toast(err.message,'error')
      } finally {
        button.classList.remove('wait')
        pending = button.disabled = enabled.disabled = welcome.readOnly = false
        if (active()) await refresh(true)
      }
    }
    find('[data-knowledge]').onclick = () => go('knowledge')
    find('[data-agent-link]').onclick = () => go('settings')
    if (admin) find('[data-manage-agents]').onclick = () => showPage('agents')
    setup.querySelectorAll('[data-copy]').forEach(button => {
      button.onclick = async () => {
        const value = find('[data-text="'+button.dataset.copy+'"]').value
        try {
          await navigator.clipboard.writeText(value)
          if (active()) toast('已复制')
        } catch {
          find('[data-text="'+button.dataset.copy+'"]').select()
          toast('已选中文字，请手动复制。')
        }
      }
    })
    icons()
  }
  function updateSettings() {
    const url = new URL(info.link || '/chat',location.origin)
    if (url.origin !== location.origin || !['http:','https:'].includes(url.protocol) || url.username || url.password || url.search || url.hash) {
      throw new Error('客服地址无效，请检查部署配置。')
    }
    if (setup.dataset.url !== url.href) {
      makeSetup(url.href)
      setup.dataset.url = url.href
    }
    if (!dirty) {
      find('[name=welcome]').value = info.welcome || ''
      find('[name=enabled]').checked = Boolean(info.enabled)
      if (admin) find('[data-unsaved]').textContent = ''
    }
    find('[data-agent]').textContent = info.agent || '尚未设置人设。'
    find('[data-current]').innerHTML = indicator(info.enabled)
    find('[data-enabled]').innerHTML = indicator(info.enabled)
    find('[data-off]').hidden = tab !== 'messages' || info.enabled
    icons()
  }

  async function refresh(force=false) {
    if (pending || !active() || (!force && (document.hidden || reload.disabled))) return
    listController?.abort()
    const controller = listController = new AbortController()
    reload.disabled = true
    if (force) reload.classList.add('wait')
    try {
      const data = await api('/inbox', {signal:controller.signal})
      if (!active() || controller.signal.aborted) return
      info = data
      showWarning('')
      updateSettings()
      renderList()
      if (selected && !selectedItem()) {
        detailController?.abort()
        drafts.delete(selected)
        selected = current = null
        panel.innerHTML = empty('messages-square','请选择会话','此会话已不在当前列表中。')
        icons()
      } else if (tab==='messages' && selected && !document.hidden) await loadMessages()
    } catch (e) {
      if (active() && !controller.signal.aborted) {
        showWarning(e.message+' 请点击刷新重试。')
        if (!info) list.textContent = '暂无可显示的会话。'
      }
    } finally {
      if (listController === controller) {
        reload.disabled = false
        reload.classList.remove('wait')
      }
    }
  }
  search.oninput = unread.onchange = renderList
  list.onclick = e => {
    const button = e.target.closest('[data-thread]')
    if (!button || pending) return
    const id = Number(button.dataset.thread)
    if (!info.items.some(m => m.id === id)) return
    if (selected !== id) {
      selected = id
      current = null
      latestMessages = ''
      renderList()
      displayThread()
    }
    if (window.matchMedia('(max-width: 780px)').matches) panel.scrollIntoView({block:'start'})
    loadMessages()
  }
  reload.onclick = () => refresh(true)
  root.querySelectorAll('[data-tab]').forEach(b => b.onclick = () => showPage(b.dataset.tab))
  if (admin) find('[data-configure]').onclick = () => showPage('settings')
  showPage(tab)
  refresh(true)
  const timer = setInterval(() => refresh(), 5000)
  const visibility = () => { if (!document.hidden) refresh() }
  document.addEventListener('visibilitychange', visibility)
  return () => {
    disposed = true
    clearInterval(timer)
    document.removeEventListener('visibilitychange', visibility)
    listController?.abort()
    detailController?.abort()
    writes.abort()
    drafts.clear()
  }
}
