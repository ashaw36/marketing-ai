// Library, cited Q&A and private HR / contract workspaces.
// API data is assigned to textContent or escaped before insertion into markup.
const esc = s => String(s ?? '').replace(/[&<>"']/g, ch => (
  {'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[ch]
))
const icon = name => '<i aria-hidden="true" data-lucide="'+name+'"></i>'
const paint = () => window.lucide?.createIcons()
const formatDate = unix => unix ? new Date(unix * 1000).toLocaleDateString('zh-CN') : ''
const excerpt = (text, n) => {
  const s = String(text || '').trim().replace(/\s+/g, ' ')
  return s.length > n ? s.slice(0, n) + '…' : s
}
const maxPrompt = 10000
const maxDoc = 50000
const maxDraft = 40000
const upload = '<input type="file" class="kb-file" accept=".txt,.md,.pdf,.docx,.xlsx,.pptx,.png,.jpeg,.jpg,.webp" hidden>'
const uploadBtn = '<button class="kb-link kb-upload" type="button">'+icon('paperclip')+'导入文件</button>'+upload

function waiting(button, title) {
  const initial = button.innerHTML
  button.disabled = true
  button.setAttribute('aria-busy', 'true')
  button.innerHTML = '<span class="kb-spinner"></span>'+title
  return () => {
    button.innerHTML = initial
    button.disabled = false
    button.removeAttribute('aria-busy')
  }
}

function linkFile(area, target, options, onImported) {
  const {api, toast} = options
  const file = area.querySelector('.kb-file')
  const open = area.querySelector('.kb-upload')
  open.onclick = () => file.click()
  file.onchange = async () => {
    const f = file.files[0]
    file.value = ''
    if (!f) return
    if (!/\.(txt|md|docx|pdf|xlsx|pptx|png|jpe?g|webp)$/i.test(f.name) || f.size >= 8*1024*1024 || !f.size) {
      toast('请选择小于 8 MB 的非空 TXT、MD、Office、PDF 或图片文件。','error')
      return
    }
    const done = waiting(open, '提取中')
    try {
      const data = new FormData()
      data.append('file', f)
      const {text} = await api('/extract', {method:'POST', body:data})
      if (!area.isConnected) return
      if (!text?.trim()) throw new Error('没有提取到文字，请粘贴可复制的正文。')
      if (target.value.trim() && !window.confirm('用文件中的文字替换当前正文？')) return
      target.value = text
      target.dispatchEvent(new Event('input', {bubbles:true}))
      onImported?.(f.name.replace(/\.[^.]+$/, ''))
      target.focus()
      toast('文字已提取，请检查内容。')
    } catch (e) {
      toast(e.message, 'error')
    } finally { done() }
  }
}

function counter(target, count, limit) {
  const update = () => {
    const num = [...target.value].length
    count.textContent = num.toLocaleString('zh-CN') + ' / ' + limit.toLocaleString('zh-CN')
    count.classList.toggle('kb-over', num > limit)
    target.setCustomValidity(num > limit ? '内容较长，请分段提交。' : '')
  }
  target.addEventListener('input', update)
  update()
}

function copyText(button, text, toast) {
  button.onclick = async () => {
    try {
      await navigator.clipboard.writeText(text())
      toast('已复制')
    } catch {
      toast('无法写入剪贴板，请选中文字手动复制。','error')
    }
  }
}

const audiences = {internal:'仅内部', support:'公开客服', marketing:'公开营销'}
const restricted = new Set(['price', 'hiring', 'policy', 'contract', 'blocked'])
const isRule = doc => doc?.library === 'blocked'
const custom = {id:'other', name:'其他资料', icon:'folder', fields:[], description:'保留原有自定义分类'}
const byId = (libraries, id) => libraries.find(lib => lib.id === id) || custom

export function libraryLabel(d, libraries) {
  return d.library === 'other' ? d.category : byId(libraries, d.library).name
}
export function audienceLabel(d) {
  return isRule(d) ? '拦截规则' : audiences[d.audience] || audiences.internal
}

function editDocument(parent, doc, options, reload, editing = false) {
  const {api, toast, user, libraries, selected} = options
  const admin = user.role === 'admin' && !options.readOnly
  const id = doc?.library || (selected && selected !== 'other' ? selected : 'product')
  const rule = id === 'blocked'
  if (!admin && (editing || rule)) return
  const dialog = document.createElement('dialog')
  dialog.className = 'kb-dialog'
  dialog.setAttribute('aria-labelledby', 'kb-doc-heading')
  parent.append(dialog)
  dialog.onclose = () => dialog.remove()
  let lock = false
  const close = () => {
    if (!lock && (!dialog.dataset.dirty || confirm('确定放弃未保存的修改？'))) dialog.close()
  }
  dialog.oncancel = e => { e.preventDefault(); close() }
  const find = selector => dialog.querySelector(selector)
  const noun = rule ? '规则' : '资料'
  function draw() {
    const heading = editing ? (doc ? '编辑' : '新增') + noun : doc.title
    dialog.innerHTML = `<header><h2 id="kb-doc-heading">${esc(heading)}</h2>
      <button type="button" class="kb-link kb-close" aria-label="关闭">${icon('x')}</button></header>`
    find('.kb-close').onclick = close
    if (editing) editor()
    else {
      const access = doc.scope === 'admin' ? '仅管理员' : doc.scope === 'unit' ? doc.unit : '企业全员'
      dialog.insertAdjacentHTML('beforeend', `<div class="kb-meta">
        <span class="kb-tag">${esc(libraryLabel(doc, libraries))}</span>${esc(access)} · ${audienceLabel(doc)}
        <span>${esc(doc.author)} · ${formatDate(doc.created)} · v${esc(doc.version)}</span>
        ${doc.expires ? '<span>'+formatDate(doc.expires)+' 到期</span>' : ''}</div>
        ${rule ? '<div class="kb-triggers">触发词'+(doc.triggers.map(t=>'<span class="kb-tag">'+esc(t)+'</span>').join('')||'未配置，请编辑规则并设置触发词后生效。')+'</div><strong>处理说明</strong>' : ''}
        <article class="kb-body">${esc(doc.body)}</article>
        <footer>${admin ? '<button class="kb-link kb-delete">'+icon('trash-2')+'删除</button>':''}
          <button class="btn kb-copy">${icon('copy')}复制${rule?'说明':'全文'}</button>
          ${admin ? '<button class="btn primary kb-modify">'+icon('pencil')+'编辑'+noun+'</button>':''}</footer>`)
      copyText(find('.kb-copy'), () => doc.body, toast)
      if (admin) {
        find('.kb-modify').onclick = () => { if (!lock) { editing = true; draw(); dialog.scrollTop = 0 } }
        find('.kb-delete').onclick = async () => {
          const consequence = rule ? '此规则将不再拦截提问。' : '删除后将无法用于检索。'
          if (lock || !confirm('确定删除《'+doc.title+'》？'+consequence)) return
          lock = true
          const done = waiting(find('.kb-delete'), '删除中')
          try {
            await api('/docs/'+doc.id, {method:'DELETE'})
            dialog.close()
            toast(noun+'已删除')
            await reload()
          } catch (e) { toast(e.message, 'error') }
          finally { lock = false; done() }
        }
      }
    }
    paint()
  }

  function editor() {
    const choices = libraries.filter(l => (l.id === 'blocked') === rule && (l.id !== 'other' || doc?.library === 'other'))
    dialog.insertAdjacentHTML('beforeend', `<form class="kb-edit">
      <div class="kb-fields">
        <label>${rule?'规则名称':'标题'}<input required name="title" maxlength="100" placeholder="${rule?'例如，禁止承诺收益':'例如，标准版交付说明'}"></label>
        <label>所属知识库<select name="library" ${rule?'disabled':''}>${choices.map(l=>
          '<option value="'+esc(l.id)+'">'+esc(l.id==='other'?doc.category:l.name)+'</option>').join('')}</select></label>
      </div>
      <div class="kb-fields kb-policy">
        <label>访问范围<select name="scope" ${rule?'disabled':''}><option value="team">企业全员</option><option value="unit">指定部门或岗位</option><option value="admin">仅管理员</option></select></label>
        <label class="kb-unit" hidden>部门或岗位<input name="unit" maxlength="40" placeholder="与资料管理中的分组一致"></label>
        <label ${rule?'hidden':''}>使用场景<select name="audience"></select></label>
        <label>截止时间（可选）<input type="datetime-local" name="expires"></label>
      </div>
      <div class="notice-box kb-policy-note"></div>
      ${rule ? `<label>触发词<textarea required name="triggers" rows="2" placeholder="例如，保证收益、稳赚不赔"></textarea></label>
        <p class="kb-small">每项 2 至 60 个字，最多 40 项。用换行、逗号或顿号分隔。</p>`
        : `<details class="kb-template"><summary></summary><div class="kb-template-fields"></div>
        <button class="kb-link kb-apply" type="button">${icon('list-plus')}追加到正文</button></details>`}
      <div class="kb-row"><label for="kb-doc-body">${rule?'处理说明':'资料正文'}</label>${rule?'':uploadBtn}</div>
      <textarea id="kb-doc-body" name="body" rows="7" placeholder="${rule?'说明禁答原因或应转交的负责人，不要录入秘密原文。':'直接输入正文，也可按模板填写或导入小于 8 MB 的文本、Office、PDF 或图片。'}"></textarea>
      <div class="kb-row kb-small"><span>${rule?'规则仅供管理员维护，不作为问答资料。':'请核对访问范围和内容，移除个人隐私。'}</span><span class="kb-count"></span></div>
      <footer><button class="btn kb-cancel" type="button">取消</button>
        <button class="btn primary" type="submit">${icon('check')}${doc?'保存修改':rule?'启用规则':'确认入库'}</button></footer></form>`)
    const form = find('.kb-edit')
    const {title, body, scope, unit, expires, library, audience, triggers} = form.elements
    title.value = doc?.title || ''
    body.value = doc?.body || ''
    library.value = id
    scope.value = rule ? 'admin' : doc?.scope || (restricted.has(id) ? 'admin' : 'team')
    unit.value = doc?.unit || ''
    if (doc?.expires) expires.value = new Date((doc.expires-new Date(doc.expires*1000).getTimezoneOffset()*60)*1000).toISOString().slice(0,16)
    if (rule) triggers.value = (doc?.triggers || []).join('\n')
    const lib = () => byId(libraries, library.value)
    function policy(previous = 'internal') {
      const group = lib()
      const allowPublic = group.public && scope.value === 'team'
      const department = scope.value === 'unit'
      find('.kb-unit').hidden = !department
      unit.required = department
      unit.disabled = !department
      audience.replaceChildren(new Option(audiences.internal, 'internal'))
      audience.disabled = !allowPublic
      if (allowPublic) {
        audience.add(new Option(audiences.support,'support'))
        audience.add(new Option(audiences.marketing,'marketing'))
        audience.value = previous
      }
      let note = '仅供有权限的成员查询。'
      if (rule) note = '使用商业机密、禁止承诺、敏感信息等类别的关键词拦截问题。只写触发词和处理方式，切勿填写实际机密。'
      else if (audience.value === 'support') note = '可用于访客客服答复和营销创作，请确认内容可对外公开。'
      else if (audience.value === 'marketing') note = '可用于对外营销创作，请确认内容可公开。'
      else if (['hiring','contract'].includes(group.id)) note = '仅供授权成员查询。对应助手命中后在本机处理。'
      else if (group.sales) note = '仅供授权成员查询及销售回复拟稿，发送前请复核。'
      if (group.public && !allowPublic) note += '如需公开使用，请先选择企业全员。'
      const box = find('.kb-policy-note')
      box.textContent = note
      box.classList.toggle('warning', rule || audience.value !== 'internal')
    }
    policy(doc?.audience || 'internal')
    scope.onchange = audience.onchange = () => policy(audience.value)

    const template = find('.kb-template')
    function applyTemplate() {
      if (!template) return false
      const fields = [...template.querySelectorAll('[data-field]')]
      const parts = fields.filter(t => t.value.trim()).map(t => t.dataset.field+'：'+t.value.trim())
      if (!parts.length) return false
      body.value = [body.value.trimEnd(), ...parts].filter(Boolean).join('\n')
      body.dispatchEvent(new Event('input', {bubbles:true}))
      fields.forEach(t => t.value = '')
      template.open = false
      return true
    }
    function showTemplate() {
      const fields = lib().fields
      template.hidden = !fields.length
      template.open = false
      find('.kb-template summary').textContent = '按模板填写 · '+fields.join('、')
      find('.kb-template-fields').innerHTML = fields.map(s => `<label>${esc(s)}<textarea data-field="${esc(s)}" rows="2"></textarea></label>`).join('')
    }
    if (!rule) {
      showTemplate()
      find('.kb-apply').onclick = () => {
        if (!applyTemplate()) return toast('请先填写一项模板内容。','error')
        body.focus()
        body.setSelectionRange(body.value.length, body.value.length)
      }
      library.onchange = () => {
        if (applyTemplate()) toast('已将原模板内容保留在正文中。')
        if (restricted.has(library.value) && scope.value === 'team') scope.value = 'admin'
        policy()
        showTemplate()
      }
      linkFile(form, body, options, name => { if (!title.value.trim()) title.value = name.slice(0, 100) })
    }
    form.oninput = () => { dialog.dataset.dirty = 'true' }
    counter(body, find('.kb-count'), maxDoc)
    find('.kb-cancel').onclick = close
    form.onsubmit = async e => {
      e.preventDefault()
      if (lock || find('.kb-upload')?.disabled) return
      applyTemplate()
      if (!body.reportValidity()) return
      const payload = {
        title:title.value.trim(), body:body.value.trim(), library:library.value, audience:audience.value,
        scope:scope.value, unit:unit.disabled?'':unit.value.trim(), expires:expires.value?Date.parse(expires.value)/1000:0
      }
      if (doc) payload.version = doc.version
      if (library.value === 'other') payload.category = doc.category
      if (rule) {
        payload.triggers = [...new Set(triggers.value.split(/[\n,，、]+/).map(t => t.trim()).filter(Boolean))]
        if (!payload.triggers.length || payload.triggers.length > 40 || payload.triggers.some(t => [...t].length < 2 || [...t].length > 60)) {
          triggers.focus()
          return toast('请填写 1 至 40 个触发词，每项 2 至 60 个字。','error')
        }
      }
      if (!payload.title || !payload.body) return toast(rule ? '请填写规则名称和处理说明。' : '请完整填写标题和正文。','error')
      lock = true
      const done = waiting(find('button[type=submit]'), '保存中')
      try {
        await api(doc ? '/docs/'+doc.id : '/docs', {method:doc ? 'PUT':'POST', body:payload})
        dialog.close()
        toast(doc ? noun+'已更新' : rule ? '规则已启用' : '已加入'+lib().name)
        await reload(payload.library)
      } catch (e) { toast(e.message, 'error') }
      finally { lock = false; done() }
    }
    title.focus()
  }
  draw()
  dialog.showModal()
}

function knowledge(area, options) {
  const {api, toast, user} = options
  const admin = user.role === 'admin'
  area.innerHTML = `<section class="card kb-directory">
      <div class="kb-row"><h3>${icon('library')}知识库目录</h3>
        <button class="kb-link" data-jump="documents" title="访问范围、历史版本及待补充问题">${icon('settings-2')}资料管理</button></div>
      <button class="kb-toggle" aria-controls="kb-groups" aria-expanded="false"></button>
      <div id="kb-groups" class="kb-groups" role="group" aria-label="选择知识库"></div></section>
    <section class="card kb-catalog">
      <div class="kb-row"><h3><span class="kb-current">全部资料</span><span class="kb-total"></span></h3>
        ${admin ? '<button class="btn primary kb-add" disabled>'+icon('plus')+'新增资料</button>' : ''}</div>
      <div class="kb-filter"><div>${icon('search')}<input type="search" aria-label="搜索资料" placeholder="搜索标题或正文"></div></div>
      <div class="kb-list" aria-live="polite">正在加载资料…</div></section>
    <section class="card kb-chat"></section>`
  const find = selector => area.querySelector(selector)
  const list = find('.kb-list'), search = find('input'), add = find('.kb-add')
  const toggle = find('.kb-toggle'), groups = find('.kb-groups'), chat = find('.kb-chat')
  let docs = [], libraries = [], selected = '', limit = 24, revision = 0
  const records = () => docs.filter(d => selected ? d.library === selected : !isRule(d))
  const open = doc => editDocument(area, doc, {...options, libraries, selected}, load, !doc)
  const label = () => selected ? byId(libraries, selected).name : '全部资料'
  const testing = () => selected === 'blocked'
  const ref = (s, index) => {
    const button = document.createElement('button')
    button.className = 'kb-ref'
    button.innerHTML = `<strong>${testing()?'':'['+(index+1)+'] '}${esc(s.title)}</strong>
      <span>${testing()?'查看命中规则':esc(s.snippet)}</span>`
    button.onclick = () => {
      const doc = docs.find(d => d.id === s.id && isRule(d) === testing())
      doc ? open(doc) : toast('来源已变更，请刷新资料库。','error')
    }
    return button
  }
  function conversation() {
    const check = testing()
    const action = check ? '测试' : '提问'
    const current = label()
    chat.innerHTML = `<div class="kb-row"><h3>${icon(check?'shield-check':'messages-square')}${check?'规则测试':'知识问答'}</h3>
      <button class="kb-link kb-clear" hidden>${icon('rotate-ccw')}重新${action}</button></div>
      <div class="kb-answer" aria-live="polite"></div>
      <form class="kb-ask">
        <textarea rows="3" required maxlength="1200" aria-label="${check?'测试禁答问题':'向知识库提问'}" placeholder="${check?'输入一个模拟问题，检查会命中哪些规则。':'输入问题，例如，标准版的交付周期是多久？'}"></textarea>
        <div class="kb-row"><span class="kb-small">${esc(current)} · Ctrl + Enter</span>
          <button class="btn primary" type="submit">${icon(check?'shield-check':'arrow-up')}${action}</button></div></form>
      <p class="kb-small">${check?'仅测试已生效的规则，不会生成答复。':'未找到资料时，问题前 300 字会记录到「资料管理」供本人和管理员复核。'}</p>`
    const form = find('.kb-ask'), query = find('textarea'), ask = find('button[type=submit]')
    const answer = find('.kb-answer'), clear = find('.kb-clear')
    function welcome() {
      clear.hidden = true
      const title = check ? '检查问题是否会被拦截' : '从'+(selected ? current : '企业资料')+'中找答案'
      const hint = check ? '输入客户可能提出的问题。命中后，点击规则即可查看和修改。'
        : '根据可访问的资料回答，点击引用即可核对原文。'
      answer.innerHTML = `<div class="kb-welcome"><div class="kb-mark">${icon(check?'shield-check':'book-open-check')}</div>
        <h4>${esc(title)}</h4><p>${hint}</p><div class="kb-prompts"></div></div>`
      if (!check) records().slice(0, 3).forEach(doc => {
        const b = document.createElement('button')
        b.className = 'kb-prompt'
        b.textContent = '《'+excerpt(doc.title, 20)+'》有哪些要点？'
        b.onclick = () => { query.value = b.textContent; query.focus() }
        find('.kb-prompts').append(b)
      })
    }
    clear.onclick = () => { welcome(); paint(); query.focus() }
    query.onkeydown = e => {
      if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && !e.isComposing) {
        e.preventDefault()
        form.requestSubmit()
      }
    }
    form.onsubmit = async e => {
      e.preventDefault()
      const prompt = query.value.trim()
      if (ask.disabled || !prompt) return
      if (!records().length) return toast(check?'请先新增禁止回答规则。':'所选范围暂无可查询的资料。','error')
      const done = waiting(ask, check?'测试中':'查询中')
      query.readOnly = true
      clear.hidden = true
      try {
        const result = check
          ? await api('/documents/check', {method:'POST', body:{question:prompt}})
          : await api('/generate', {method:'POST', body:{kind:'knowledge', prompt, options:selected?{library:selected}:{}}})
        if (!form.isConnected) return
        query.value = ''
        answer.innerHTML = '<div class="kb-question">'+esc(prompt)+'</div>'
        if (check) {
          answer.insertAdjacentHTML('beforeend', '<h4>'+(result.blocked?'已拦截 · 命中 '+result.matches.length+' 条规则':'未命中当前规则')+'</h4>')
        } else {
          answer.insertAdjacentHTML('beforeend', `<div class="kb-row">
            <span class="kb-tag">${result.blocked?'已拦截':esc(result.model)}</span>
            <button class="kb-link kb-copy">${icon('copy')}复制</button></div>
            <div class="kb-body">${esc(result.text)}</div>`)
          copyText(find('.kb-copy'), () => result.text, toast)
          if (result.sources?.length) answer.insertAdjacentHTML('beforeend','<h4>参考资料 · '+result.sources.length+'</h4>')
        }
        const sources = check ? result.matches : result.sources || []
        sources.forEach((s, index) => answer.append(ref(s, index)))
        answer.scrollTop = 0
        paint()
      } catch (error) { if (form.isConnected) toast(error.message, 'error') }
      finally { query.readOnly = false; clear.hidden = !answer.querySelector('.kb-question'); done() }
    }
    welcome()
  }

  function renderList() {
    const keyword = search.value.trim().toLowerCase()
    const filtered = records().filter(d => !keyword ||
      [d.title, d.category, d.body, ...(d.triggers || [])].join(' ').toLowerCase().includes(keyword))
    find('.kb-total').textContent = filtered.length
    list.replaceChildren()
    if (!filtered.length) {
      const title = keyword ? '没有找到匹配结果' : testing() ? '还没有禁止回答规则' : '暂无可查阅的资料'
      const hint = keyword ? '试试其他关键词或切换知识库。' : !admin ? '请联系管理员添加资料或开通访问权限。' :
        testing() ? '点击「新增规则」，设置触发词和内部处理说明。' : '点击「新增资料」，按模板填写或直接导入文件。'
      list.innerHTML = `<div class="kb-empty">${icon(testing()?'shield':'files')}<h4>${title}</h4><p>${hint}</p></div>`
    }
    filtered.slice(0, limit).forEach(d => {
      const btn = document.createElement('button')
      btn.className = 'kb-item'
      const preview = isRule(d) ? d.triggers.length ? '触发词 · '+d.triggers.join('、') : '待配置 · 设置触发词后生效' : d.body
      const meta = isRule(d) ? '仅管理员' : d.audience !== 'internal' ? audienceLabel(d) : d.scope === 'admin' ? '仅管理员' : d.scope === 'unit' ? d.unit : '仅内部'
      btn.innerHTML = `<span class="kb-doc-icon">${icon(isRule(d)?'shield-check':'file-text')}</span>
        <span class="kb-info"><strong>${esc(d.title)}</strong><span class="kb-excerpt">${esc(excerpt(preview, 80))}</span>
        <span class="kb-meta"><span class="kb-tag">${esc(selected && selected!=='other'?meta:libraryLabel(d, libraries))}</span>
        ${selected?'':esc(meta)+' · '}${formatDate(d.created)}</span></span>${icon('chevron-right')}`
      btn.onclick = () => open(d)
      list.append(btn)
    })
    if (filtered.length > limit) {
      const more = document.createElement('button')
      more.className = 'kb-link kb-more'
      more.textContent = '显示更多（剩余 '+(filtered.length-limit)+' 项）'
      more.onclick = () => { limit += 24; renderList() }
      list.append(more)
    }
    paint()
  }
  function select(id) {
    selected = id
    toggle.innerHTML = icon('folders')+esc(label())+icon('chevron-down')
    toggle.setAttribute('aria-expanded', 'false')
    groups.querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.library === id)))
    find('.kb-current').textContent = label()
    if (add) add.innerHTML = icon('plus')+(testing()?'新增规则':'新增资料')
    search.placeholder = testing() ? '搜索规则名称、触发词或说明' : '搜索标题或正文'
    search.value = ''
    limit = 24
    list.scrollTop = 0
    conversation()
    renderList()
  }
  function directory() {
    const counts = new Map()
    for (const d of docs) counts.set(d.library, (counts.get(d.library) || 0)+1)
    const all = {id:'', name:'全部资料', icon:'layers', description:''}
    counts.set('', docs.length-(counts.get('blocked') || 0))
    groups.innerHTML = [all, ...libraries].map(lib => {
      const locked = lib.id === 'blocked' && !admin
      return `<button class="kb-group" data-library="${esc(lib.id)}" ${locked?'disabled title="仅管理员可管理规则"':''}>
        ${icon(esc(lib.icon || 'book-open'))}
        <span><strong>${esc(lib.name)}</strong>${lib.description ? '<small>'+esc(lib.description)+'</small>' : ''}</span>
        ${locked?icon('lock'):'<span class="kb-num">'+(counts.get(lib.id) || 0)+'</span>'}</button>`
    }).join('')
  }
  async function load(destination) {
    const version = ++revision
    if (add) add.disabled = true
    try {
      const [records, config] = await Promise.all([api('/docs'), api('/documents/libraries')])
      if (!area.isConnected || version !== revision) return
      docs = records.filter(d => admin || !isRule(d))
      libraries = config.libraries.filter(l => l.id !== 'other')
      if (docs.some(d => d.library === 'other')) libraries.push(custom)
      directory()
      const id = version === 1 ? options.params?.library : selected && destination ? destination : selected
      select((admin || id !== 'blocked') && libraries.some(l => l.id === id) ? id : '')
      if (version === 1 && options.params?.doc) {
        const doc = records.find(d => d.id === options.params.doc && d.library === selected)
        if (doc) open(doc)
        else toast('资料已变更或不可查阅。','error')
      }
      if (add) add.disabled = false
    } catch (e) {
      if (!area.isConnected || version !== revision) return
      groups.replaceChildren()
      chat.replaceChildren()
      list.innerHTML = '<button class="kb-link kb-more">加载失败，点击重试</button>'
      find('.kb-more').onclick = () => load()
      toast(e.message, 'error')
    }
  }
  if (add) add.onclick = () => open(null)
  toggle.onclick = () => toggle.setAttribute('aria-expanded', String(toggle.getAttribute('aria-expanded') !== 'true'))
  groups.onclick = e => {
    const b = e.target.closest('button')
    if (!b || b.disabled) return
    if (toggle.getAttribute('aria-expanded') === 'true') toggle.focus()
    select(b.dataset.library)
  }
  search.oninput = () => { limit = 24; list.scrollTop = 0; renderList() }
  return load()
}

const work = {
  hr: {
    name:'招聘助手', icon:'contact-round', help:'请先移除姓名、电话和身份证号等个人信息。由招聘团队复核岗位要求与经历，不据此自动录用或淘汰。',
    tabs:[
      {label:'岗位说明', field:'岗位名称', example:'例如，区域销售经理', body:'职责及任职要求',
       placeholder:'说明目标客户、日常职责、所需经验、汇报对象等。', action:'起草岗位说明', intro:'整理岗位目标、职责、任职条件和面试问题。'},
      {label:'简历对照', field:'岗位要求', example:'岗位名称、关键技能与考核目标', body:'脱敏简历',
       placeholder:'粘贴候选人的工作经历与项目成果，或导入简历文件。', action:'对照简历', intro:'对照岗位需要查看经历证据与待核实的问题。'}
    ]
  },
  legal: {
    name:'法务助手', icon:'scale', help:'请先移除个人信息和商业秘密。结果用于初步梳理风险，重要合同及法律决定请交由专业律师复核。',
    tabs:[
      {label:'合同审查', body:'合同正文', placeholder:'粘贴需要审查的条款，保留原有段落便于定位，或导入可选中文字的合同文件。',
       action:'审查合同', intro:'回到原文定位续约、违约责任、付款条件等需要确认的条款。'},
      {label:'法务咨询', body:'咨询问题与背景', placeholder:'请说明业务背景、适用地区、双方关系和需要解决的问题。如有相关条款，可一起粘贴。',
       action:'梳理问题', intro:'按问题梳理可用事实、潜在风险以及需要补充的材料。'}
    ]
  }
}

function workspace(area, options) {
  const {mode, api, toast, go} = options
  const spec = work[mode]
  const library = mode === 'hr' ? 'hiring' : 'contract'
  const libraryName = mode === 'hr' ? '招聘知识库' : '合同知识库'
  const state = [{}, {}]
  let active = 0
  function draw() {
    const task = spec.tabs[active], current = state[active]
    area.innerHTML = '<section class="card kb-input"><div class="kb-row"><h3>'+icon(spec.icon)+spec.name+'</h3></div>'+
      '<nav class="kb-tabs" aria-label="选择任务">'+spec.tabs.map((t, i) => '<button aria-pressed="'+(active === i)+'">'+t.label+'</button>').join('')+'</nav>'+
      '<form><div class="kb-work-form">'+
      (task.field ? '<label>'+task.field+'<textarea class="kb-topic" required rows="'+(active ? 3:1)+'" placeholder="'+task.example+'" maxlength="'+(active ? 3000:100)+'"></textarea></label>' : '')+
      '<div class="kb-row"><label for="kb-text">'+task.body+'</label>'+uploadBtn+'</div>'+
      '<textarea id="kb-text" required rows="'+(task.field ? 9:14)+'" placeholder="'+task.placeholder+'"></textarea>'+
      '<div class="kb-row kb-small"><span>TXT / MD / PDF / DOCX · 小于 8 MB</span><span class="kb-count"></span></div></div>'+
      '<p class="kb-note">'+icon('shield-check')+spec.help+'命中'+libraryName+'资料时在本机处理，未命中时输入可能发送给已配置的模型。</p>'+
      '<button type="submit" class="btn primary kb-start">'+icon('sparkles')+task.action+'</button></form></section>'+
      '<section class="card kb-results"><div class="kb-row"><h3>'+icon('notebook-pen')+'工作结果</h3>'+
      '<button class="kb-link kb-library">'+icon('folder-open')+'我的文稿</button></div>'+
      '<div class="kb-result" aria-live="polite"></div></section>'
    const find = selector => area.querySelector(selector)
    const form = find('form'), body = find('#kb-text'), field = find('.kb-topic'), submit = find('.kb-start'), out = find('.kb-result')
    body.value = current.body || ''
    if (field) field.value = current.field || ''
    const sync = () => {
      current.body = body.value
      current.field = field?.value || ''
    }
    form.oninput = sync
    find('.kb-library').onclick = () => go('library')
    area.querySelectorAll('.kb-tabs button').forEach((button, i) => {
      button.onclick = () => {
        if (i === active || submit.disabled || find('.kb-upload').disabled) return
        sync()
        active = i
        draw()
      }
    })
    counter(body, find('.kb-count'), maxPrompt)
    linkFile(form, body, options, name => { current.filename = name })
    function result() {
      if (!current.result) {
        out.innerHTML = '<div class="kb-welcome"><div class="kb-mark">'+icon('text-search')+'</div><h4>'+task.label+'</h4>'+
          '<p>'+task.intro+'</p><p class="kb-small">结果可编辑，确认保存后加入「我的文稿」。</p></div>'
        return
      }
      if (current.result.blocked) {
        out.innerHTML = '<div class="kb-welcome"><div class="kb-mark">'+icon('shield-alert')+'</div><h4>已拦截</h4><p>'+esc(current.result.text)+'</p></div>'
        return
      }
      out.innerHTML = '<div class="kb-row"><span class="kb-tag">'+esc(current.result.model)+'</span><button class="kb-copy kb-link">'+icon('copy')+'复制</button></div>'+
        '<label>文稿标题<input required class="kb-output-title" maxlength="100"></label>'+
        '<label class="kb-fill">内容<textarea class="kb-output" required rows="14"></textarea></label>'+
        '<div class="kb-row"><span class="kb-small kb-output-count"></span><button class="btn primary kb-save">'+icon('save')+'保存到我的文稿</button></div>'
      const title = find('.kb-output-title'), text = find('.kb-output'), save = find('.kb-save')
      if (current.result.sources?.length) {
        const sources = document.createElement('details')
        sources.className = 'kb-sources'
        sources.innerHTML = '<summary>'+libraryName+'参考资料 · '+current.result.sources.length+'</summary>'
        current.result.sources.forEach((source, index) => {
          const ref = document.createElement('button')
          ref.className = 'kb-ref'
          ref.innerHTML = '<strong>['+(index+1)+'] '+esc(source.title)+'</strong><span>'+esc(source.snippet)+'</span>'
          ref.onclick = async () => {
            const done = waiting(ref, '读取中')
            try {
              const docs = await api('/docs')
              if (!ref.isConnected) return
              const doc = docs.find(d => d.id === source.id && d.library === library)
              if (!doc) return toast('该资料已变更或不可查阅。','error')
              editDocument(area, doc, {...options, readOnly:true, libraries:[{id:library,name:libraryName}]})
            } catch (e) { toast(e.message, 'error') }
            finally { done() }
          }
          sources.append(ref)
        })
        out.append(sources)
      }
      title.value = current.title
      text.value = current.text
      counter(text, find('.kb-output-count'), maxDraft)
      const syncOutput = () => {
        current.title = title.value
        current.text = text.value
        save.disabled = current.saved === JSON.stringify([title.value, text.value])
      }
      title.oninput = text.oninput = syncOutput
      syncOutput()
      copyText(find('.kb-copy'), () => text.value, toast)
      save.onclick = async () => {
        if (save.disabled || !text.reportValidity() || !title.reportValidity()) return
        const done = waiting(save, '保存中')
        text.readOnly = title.readOnly = true
        submit.disabled = true
        try {
          await api('/drafts', {method:'POST', body:{kind:mode, title:title.value.trim(), body:text.value.trim()}})
          current.saved = JSON.stringify([title.value, text.value])
          toast('已保存至我的文稿')
        } catch (e) { toast(e.message, 'error') }
        finally {
          text.readOnly = title.readOnly = false
          submit.disabled = false
          done()
          syncOutput()
        }
      }
    }
    form.onsubmit = async e => {
      e.preventDefault()
      if (submit.disabled || find('.kb-upload').disabled) return
      sync()
      if (!current.body.trim() || (field && !current.field.trim())) return toast('请补充必要信息。', 'error')
      if (current.result && !current.result.blocked && !find('.kb-save').disabled && !confirm('新结果将替换尚未保存的内容，继续生成？')) return
      const prompt = mode === 'hr' ? (active ? '岗位要求：'+current.field+'\n简历：'+current.body :
        '岗位：'+current.field+'\n职责和要求：'+current.body) : (active ? '法律咨询：' : '')+current.body
      if ([...prompt].length > maxPrompt) return toast('输入内容合计超出上限，请分段处理。','error')
      const done = waiting(submit, '处理中')
      find('.kb-upload').disabled = true
      if (field) field.readOnly = true
      body.readOnly = true
      out.innerHTML = '<div class="kb-welcome"><span class="kb-spinner"></span><p>正在分析材料，请稍候。</p></div>'
      try {
        const data = await api('/generate', {method:'POST', body:{kind:mode, prompt}})
        current.result = data
        current.text = data.text
        current.saved = null
        current.title = task.label + ' · ' + excerpt(current.field || current.filename || current.body, 34)
      } catch (err) { toast(err.message, 'error') }
      finally {
        done()
        find('.kb-upload').disabled = false
        if (field) field.readOnly = false
        body.readOnly = false
        result()
        paint()
      }
    }
    result()
    paint()
  }
  draw()
}

export function mountKnowledge(root, options) {
  const area = document.createElement('div')
  area.className = 'kb-shell '+(options.mode === 'knowledge' ? 'kb-knowledge' : 'kb-work')
  root.replaceChildren(area)
  return options.mode === 'knowledge' ? knowledge(area, options) : workspace(area, options)
}
