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

function editDocument(parent, doc, options, reload, editing = false) {
  const {api, toast, user} = options
  const admin = user.role === 'admin'
  const dialog = document.createElement('dialog')
  dialog.className = 'kb-dialog'
  parent.append(dialog)
  dialog.onclose = () => dialog.remove()
  let lock = false
  const close = () => {
    if (!lock && (!dialog.dataset.dirty || confirm('确定放弃未保存的修改？'))) dialog.close()
  }
  dialog.oncancel = e => { e.preventDefault(); close() }
  function draw() {
    dialog.innerHTML = '<header><h2>'+esc(editing ? doc ? '编辑资料' : '新增资料' : doc.title)+'</h2>'+
      '<button type="button" class="kb-link kb-close" aria-label="关闭">'+icon('x')+'</button></header>' +
      (editing ?
        '<form class="kb-edit"><div class="kb-fields"><label>标题<input required name="title" maxlength="100" placeholder="例如，标准版报价与交付周期"></label>'+
        '<label>分类<input name="category" list="kb-categories" required maxlength="24">'+
        '<datalist id="kb-categories"><option>产品</option><option>公开营销</option><option>公开客服</option><option>话术</option><option>常见问题</option><option>制度</option><option>服务</option></datalist></label></div>'+
        '<div class="notice-box">「公开客服」可供访客直接查询。「公开营销」和「公开客服」用于创作与营销。「产品」「服务」「话术」「常见问题」也会用于销售回复草稿。其他分类仅供团队内部查阅。</div>'+
        (options.release>=6?'<div class="kb-fields"><label>访问范围<select name="scope"><option value="team">企业全员</option><option value="unit">指定部门或岗位</option><option value="admin">仅管理员</option></select></label><label>部门或岗位<input name="unit" maxlength="40" placeholder="与资料管理中的分组一致"></label></div><label>截止时间，留空为长期<input type="datetime-local" name="expires"></label>':'')+
        '<div class="kb-row"><label for="kb-doc-body">资料正文</label>'+uploadBtn+'</div>'+
        '<textarea id="kb-doc-body" name="body" required rows="12" placeholder="粘贴正文，或导入文本、Office、PDF 或图片（小于 8 MB）。"></textarea>'+
        '<div class="kb-row kb-small"><span>请先移除个人隐私和敏感信息，核对访问范围。</span><span class="kb-count"></span></div>'+
        '<footer><button class="btn kb-cancel" type="button">取消</button>'+
        '<button class="btn primary" type="submit">'+icon('check')+(doc ? '保存修改':'确认入库')+'</button></footer></form>'
        :
        '<div class="kb-meta"><span class="kb-tag">'+esc(doc.category)+'</span><span>'+esc(doc.author)+'</span><span>'+formatDate(doc.created)+'</span></div>'+
        '<article class="kb-body">'+esc(doc.body)+'</article>'+
        '<footer>'+(admin ? '<button class="kb-link kb-delete">'+icon('trash-2')+'删除</button>':'')+
        '<button class="btn kb-copy">'+icon('copy')+'复制全文</button>'+
        (admin ? '<button class="btn primary kb-modify">'+icon('pencil')+'编辑资料</button>':'')+'</footer>')
    const find = selector => dialog.querySelector(selector)
    find('.kb-close').onclick = close
    paint()
    if (!editing) {
      copyText(find('.kb-copy'), () => doc.body, toast)
      if (!admin) return
      find('.kb-modify').onclick = () => { if (!lock) { editing = true; draw() } }
      find('.kb-delete').onclick = async () => {
        if (lock || !confirm('确定删除《'+doc.title+'》？删除后将无法用于检索。')) return
        lock = true
        const done = waiting(find('.kb-delete'), '删除中')
        try {
          await api('/docs/'+doc.id, {method:'DELETE'})
          dialog.close()
          toast('资料已删除')
          await reload()
        } catch (e) { toast(e.message, 'error') }
        finally { lock = false; done() }
      }
      return
    }
    const form = find('form')
    const title = form.elements.namedItem('title')
    const body = form.elements.namedItem('body')
    title.value = doc?.title || ''
    body.value = doc?.body || ''
    form.elements.namedItem('category').value = doc?.category || '产品'
    if(options.release>=6){
      form.elements.scope.value=doc?.scope||'team'
      form.elements.unit.value=doc?.unit||''
      if(doc?.expires)form.elements.expires.value=new Date((doc.expires-new Date(doc.expires*1000).getTimezoneOffset()*60)*1000).toISOString().slice(0,16)
    }
    form.oninput = () => { dialog.dataset.dirty = 'true' }
    counter(body, find('.kb-count'), maxDoc)
    linkFile(form, body, options, name => { if (!title.value.trim()) title.value = name.slice(0, 100) })
    find('.kb-cancel').onclick = close
    form.onsubmit = async e => {
      e.preventDefault()
      if (lock || find('.kb-upload').disabled) return
      const payload = Object.fromEntries(new FormData(form))
      if (doc) payload.version=doc.version
      if(options.release>=6)payload.expires=payload.expires?Date.parse(payload.expires)/1000:0
      if (['title','category','body'].some(k=>!payload[k].trim())) return toast('请完整填写标题、分类和正文。','error')
      lock = true
      const done = waiting(find('button[type=submit]'), '保存中')
      try {
        await api(doc ? '/docs/'+doc.id : '/docs', {method:doc ? 'PUT':'POST', body:payload})
        dialog.close()
        toast(doc ? '资料已更新' : '已加入企业知识库')
        await reload()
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
  area.innerHTML = '<section class="card kb-catalog">'+
    (options.release>=6?'<p class="hint">未命中资料时，问题前 300 字会记录到「资料管理」供本人和管理员复核。</p>':'')+
    '<div class="kb-row"><h3>'+icon('library')+'企业资料 <span class="kb-total"></span></h3>'+
    (admin ? '<button class="btn primary kb-add">'+icon('plus')+'新增资料</button>':'')+'</div>'+
    '<div class="kb-filter"><div>'+icon('search')+'<input type="search" aria-label="搜索资料" placeholder="搜索标题或正文"></div>'+
    '<select aria-label="选择分类"><option value="">全部分类</option></select></div>'+
    '<div class="kb-list" aria-live="polite">正在加载资料…</div></section>'+
    '<section class="card kb-chat"><div class="kb-row"><h3>'+icon('messages-square')+'知识问答</h3>'+
    '<button class="kb-link kb-clear" hidden>'+icon('rotate-ccw')+'重新提问</button></div>'+
    '<div class="kb-answer" aria-live="polite"></div>'+
    '<form class="kb-ask"><textarea rows="3" required maxlength="1200" aria-label="向知识库提问" placeholder="输入业务问题，例如，标准版的交付周期是多久？"></textarea>'+
    '<div class="kb-row"><span class="kb-small">仅检索企业资料 · Ctrl + Enter</span>'+
    '<button class="btn primary" type="submit">'+icon('arrow-up')+'提问</button></div></form></section>'
  const find = selector => area.querySelector(selector)
  const list = find('.kb-list'), answer = find('.kb-answer'), search = find('input'), category = find('select')
  const form = find('.kb-ask'), query = find('textarea'), ask = find('button[type=submit]'), clear = find('.kb-clear')
  let docs = [], limit = 24, revision = 0
  function welcome() {
    clear.hidden = true
    answer.innerHTML = '<div class="kb-welcome"><div class="kb-mark">'+icon('book-open-check')+'</div>'+
      '<h4>从企业资料中找答案</h4><p>输入产品、报价或服务问题，查看相关原文和出处。</p>'+
      '<div class="kb-prompts"></div></div>'
    docs.slice(0, 3).forEach(doc => {
      const b = document.createElement('button')
      b.className = 'kb-prompt'
      b.textContent = '《'+excerpt(doc.title, 20)+'》有哪些要点？'
      b.onclick = () => { query.value = b.textContent; query.focus() }
      find('.kb-prompts').append(b)
    })
  }
  function render() {
    const keyword = search.value.trim().toLowerCase()
    const filtered = docs.filter(d => (!category.value || category.value === d.category) &&
      (!keyword || (d.title+' '+d.body).toLowerCase().includes(keyword)))
    find('.kb-total').textContent = docs.length
    list.replaceChildren()
    if (!filtered.length) {
      list.innerHTML = '<div class="kb-empty">'+icon('files')+'<h4>'+(docs.length ? '没有匹配的资料' : '还没有企业资料')+'</h4><p>'+
        (docs.length ? '换个关键词或分类。' : admin ? '点击「新增资料」，可以直接输入文字或导入 TXT、MD、PDF、DOCX 文件。' : '请联系管理员添加资料。')+'</p></div>'
    }
    filtered.slice(0, limit).forEach(d => {
      const btn = document.createElement('button')
      btn.className = 'kb-item'
      btn.innerHTML = '<span class="kb-doc-icon">'+icon('file-text')+'</span><span class="kb-info"><strong>'+esc(d.title)+
        '</strong><span class="kb-excerpt">'+esc(excerpt(d.body, 80))+'</span>'+
        '<span class="kb-meta"><span class="kb-tag">'+esc(d.category)+'</span>'+formatDate(d.created)+' · '+esc(d.author)+'</span></span>'+icon('chevron-right')
      btn.onclick = () => editDocument(area, d, options, load)
      list.append(btn)
    })
    if (filtered.length > limit) {
      const more = document.createElement('button')
      more.className = 'kb-link kb-more'
      more.textContent = '显示更多（剩余 '+(filtered.length-limit)+' 篇）'
      more.onclick = () => { limit += 24; render() }
      list.append(more)
    }
    paint()
  }
  async function load() {
    const version = ++revision
    try {
      const records = await api('/docs')
      if (!area.isConnected || version !== revision) return
      docs = records
      category.replaceChildren(new Option('全部分类', ''))
      Array.from(new Set(docs.map(d => d.category))).forEach(c => category.add(new Option(c, c)))
      search.value = ''
      limit = 24
      welcome()
      render()
    } catch (e) {
      if (!area.isConnected) return
      list.innerHTML = '<button class="kb-link kb-more">加载失败，点击重试</button>'
      find('.kb-more').onclick = load
      toast(e.message, 'error')
    }
  }
  if (admin) find('.kb-add').onclick = () => editDocument(area, null, options, load, true)
  search.oninput = category.onchange = () => { limit = 24; render() }
  clear.onclick = () => { welcome(); paint(); query.focus() }
  query.onkeydown = e => {
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && !e.isComposing) {
      e.preventDefault()
      form.requestSubmit()
    }
  }
  form.onsubmit = async e => {
    e.preventDefault()
    if (ask.disabled || !query.value.trim()) return
    if (!docs.length) return toast('请先添加企业资料。','error')
    const prompt = query.value.trim(), version = revision
    const done = waiting(ask, '查询中')
    query.readOnly = true
    clear.hidden = true
    try {
      const result = await api('/generate', {method:'POST', body:{kind:'knowledge', prompt}})
      if (!area.isConnected || version !== revision) return
      query.value = ''
      clear.hidden = false
      answer.innerHTML = '<div class="kb-question">'+esc(prompt)+'</div><div class="kb-row"><span class="kb-tag">'+
        esc(result.model)+'</span><button class="kb-link kb-copy">'+icon('copy')+'复制</button></div>'+
        '<div class="kb-body">'+esc(result.text)+'</div>'
      copyText(find('.kb-copy'), () => result.text, toast)
      if (result.sources.length) {
        const heading = document.createElement('h4')
        heading.textContent = '参考资料 · '+result.sources.length
        answer.append(heading)
        result.sources.forEach((s, index) => {
          const ref = document.createElement('button')
          ref.className = 'kb-ref'
          ref.innerHTML = '<strong>['+(index+1)+'] '+esc(s.title)+'</strong><span>'+esc(s.snippet)+'</span>'
          ref.onclick = () => {
            const d = docs.find(record => record.id === s.id)
            d ? editDocument(area, d, options, load) : toast('来源已变更，请刷新资料库。','error')
          }
          answer.append(ref)
        })
      }
      answer.scrollTop = 0
      paint()
    } catch (error) { toast(error.message, 'error') }
    finally { query.readOnly = false; done() }
  }
  welcome()
  paint()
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
      '<p class="kb-note">'+icon('shield-check')+spec.help+'</p>'+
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
      out.innerHTML = '<div class="kb-row"><span class="kb-tag">'+esc(current.result.model)+'</span><button class="kb-copy kb-link">'+icon('copy')+'复制</button></div>'+
        '<label>文稿标题<input required class="kb-output-title" maxlength="100"></label>'+
        '<label class="kb-fill">内容<textarea class="kb-output" required rows="14"></textarea></label>'+
        '<div class="kb-row"><span class="kb-small kb-output-count"></span><button class="btn primary kb-save">'+icon('save')+'保存到我的文稿</button></div>'
      const title = find('.kb-output-title'), text = find('.kb-output'), save = find('.kb-save')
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
      if (current.result && !find('.kb-save').disabled && !confirm('新结果将替换尚未保存的内容，继续生成？')) return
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
