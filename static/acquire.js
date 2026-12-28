const sources = {
  comments: ['粘贴评论', 'messages-square'],
  file: ['导入表格', 'sheet'],
  amap: ['高德地图', 'map-pin'],
  company: ['企业查询', 'building-2'],
  social: ['授权社媒', 'radio'],
}
const pageSize = 20
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
})[c])
const icon = name => '<i aria-hidden="true" data-aqi="' + name + '"></i>'
const icons = () => globalThis.lucide?.createIcons({nameAttr: 'data-aqi'})
const action = (id, text, glyph, cls = 'btn', disabled = false) =>
  '<button type="button" class="' + cls + '" data-do="' + id + '"' + (disabled ? ' disabled' : '') + '>' +
    (glyph ? icon(glyph) : '') + esc(text) + '</button>'

// Suggest short phrases from readable model output without treating it as markup.
function suggestions(text) {
  const words = new Set()
  let region = '', section = ''
  for (const raw of text.split('\n')) {
    let line = raw.replace(/[*\x60#]/g, '').replace(/^\s*(?:[-•]|\d+[.、])\s*/, '').trim()
    if (!line) continue
    const heading = line.match(/^(?:【([^】]+)】|([^：:]{1,16})[:：])/)
    if (heading) {
      section = heading[1] || heading[2]
      line = line.slice(heading[0].length).trim()
    }
    if (/排除|负面|说明|注意/.test(section) || !line) continue
    if (/地区|区域|城市/.test(section)) {
      if (!region && !/待指定|未提供|不限/.test(line) && line.length <= 16) region = line
      continue
    }
    for (const part of line.split(/[,，；;、/|]/)) {
      let word = part.replace(/[“”"'。？?]/g, '').trim()
      if (region && word.startsWith(region + ' ')) word = word.slice(region.length).trim()
      if (word && word.length <= 24 && !/复筛|建议|说明|例如|按存续|关键词[:：]/.test(word)) words.add(word)
      if (words.size === 12) break
    }
    if (words.size === 12) break
  }
  return {words: [...words], region}
}

export function mountAcquire(root, {api, toast, go, config = {}, user, users = [], fmt, params = {}}) {
  const el = document.createElement('section')
  el.className = 'aq'
  const q = selector => el.querySelector(selector)
  const states = Object.fromEntries(Object.keys(sources).map(k => [k, {
    keyword: '', region: '', text: '', file: null, rows: [], page: 1,
    checked: new Set(), saved: new Set(), searched: false, more: false,
    query: null, busy: false, receipt: null,
  }]))
  let history = null, destination = ''
  const destinations = user.role === 'admin' ? '<select aria-label="入库分配" id="aq-assign" style="max-width:166px"><option value="">默认分配策略</option><option value="pool">放入公海待领取</option>' + users.filter(x => x.active).map(x=>'<option value="'+x.id+'">分配给 '+esc(x.name)+'</option>').join('') + '</select>' : ''
  async function syncHistory(){
    try {
      history=await api('/amap/history')
      renderHistory()
    } catch(error) { if(el.isConnected && source==='amap') toast(error.message,'error') }
  }
  function renderHistory(){
    const panel=q('[data-aq-history]')
    if (!history || !panel) return
    const used = '今日团队已请求 '+history.used+' 次，'+(history.limit ? '本地预算还可用 '+history.remaining+' 次':'本地未设上限')
    panel.innerHTML='<div class="quiet">'+used+'。供应商额度请在高德控制台查看。</div>'+
      (history.recent.length ? '<details><summary>我的近期查询</summary>'+history.recent.map((h,i)=>
        '<button type="button" class="t-row" data-do="history-'+i+'"><span class="summary"><strong>'+esc(h.region||'全国')+' · '+esc(h.keyword)+'</strong><small>'+fmt(h.requested)+' · 第 '+h.page+' 页 · '+esc(h.outcome)+(h.count!=null?' '+h.count+' 条':'')+'</small></span>填入</button>').join('')+'</details>':'')
  }
  const initial = params.tab || params.source
  let source = Object.hasOwn(sources,initial) ? initial : 'comments', hints = [], suggestedRegion = ''
  root.replaceChildren(el)
  el.innerHTML = '<div class="aq-top">' +
    '<section class="card aq-entry"><nav aria-label="线索来源"></nav><div class="aq-form"></div></section>' +
    '<aside class="card aq-assist">' +
      '<div class="aq-row"><strong>' + icon('sparkles') + '关键词助手</strong><span class="aq-mode"></span></div>' +
      '<label for="aq-prompt">描述你想找到的客户</label>' +
      '<textarea id="aq-prompt" rows="2" maxlength="600" placeholder="例如，想找成都需要定制包装的烘焙店和连锁咖啡店"></textarea>' +
      '<div class="aq-row">' + action('example', '填入示例', '', 'aq-link') +
        action('generate', '生成关键词', 'wand-sparkles', 'btn aq-generate') + '</div>' +
      '<div class="aq-hints" aria-live="polite"></div>' +
    '</aside></div>' +
    '<section class="card aq-preview" aria-label="线索预览"></section>'

  states[source].region = params.region || ''
  states[source].keyword = params.keyword || ''
  q('#aq-prompt').value = params.need || ''

  function entry() {
    const s = states[source]
    q('nav').innerHTML = Object.entries(sources).map(([key, [name, glyph]]) =>
      '<button type="button" class="aq-tab" data-source="' + key + '" aria-pressed="' + (key === source) + '">' +
      icon(glyph) + name + '</button>').join('')
    let fields = ''
    if (source === 'comments') {
      fields = '<div class="aq-row"><label for="aq-text">评论内容</label><span id="aq-count"></span></div>' +
        '<textarea id="aq-text" rows="4" maxlength="400000" placeholder="每行一条，支持「昵称：评论」或仅粘贴内容。&#10;例如，小林：请问定做 500 个包装盒多少钱？">' + esc(s.text) + '</textarea>' +
        '<div class="aq-row aq-fields"><input id="aq-keyword" aria-label="筛选关键词" placeholder="关键词选填，多个用逗号隔开，匹配任一" maxlength="200" value="' + esc(s.keyword) + '">' +
        action('run', '提取线索', 'scan-search', 'btn primary', s.busy) + '</div>'
    } else if (source === 'file') {
      fields = '<div class="aq-row"><label for="aq-file">客户表格</label><a class="aq-link" download href="/api/template">' +
        icon('arrow-down-to-line') + '下载模板</a></div>' +
        '<label class="aq-drop" for="aq-file"><input type="file" id="aq-file" accept=".csv,.xlsx">' +
        icon(s.file ? 'file-spreadsheet' : 'cloud-upload') + '<b>' +
        (s.file ? esc(s.file.name) : '拖入表格，或点击选择文件') + '</b><small>支持 CSV、XLSX，最多 5 MB、1,000 条</small></label>' +
        '<label>广告活动（可选）<input id="aq-campaign" maxlength="80" placeholder="如 春季推广，留空保留表格来源" value="'+esc(s.campaign)+'"'+(s.busy?' disabled':'')+'></label>' +
        '<div class="aq-row aq-fields"><small>首行填写表头，仅解析首张工作表</small>' +
        action('run', '解析表格', 'file-up', 'btn primary', s.busy || !s.file) + '</div>'
    } else {
      const ready = Boolean(config[source])
      fields = '<div class="aq-inputs"><label>地区<input id="aq-region" placeholder="城市、区县或行政区代码" maxlength="80" value="' + esc(s.region) + '"></label>' +
        '<label>搜索关键词<input id="aq-keyword" placeholder="' +
        ({amap: '如 汽车维修', company: '如 食品加工', social: '如 定制包装询价'})[source] +
        '" maxlength="' + (source === 'amap' ? '80' : '200') + '" value="' + esc(s.keyword) + '"></label></div>' +
        (ready ? '<p class="aq-guidance">' + ({
          amap: '按门店业务查询地点，电话以高德返回的公开信息为准。',
          company: '使用企业已授权的查询服务检索企业资料。',
          social: '仅检索已接入且获授权的社媒数据。',
        })[source] + '</p>' :
        '<div class="aq-setup">' + icon('settings-2') + '<div>' +
        ({amap: '尚未配置高德 Web 服务密钥。', company: '尚未连接授权企业查询接口。', social: '尚未连接授权社媒接口。'})[source] +
        '可先' + action('offline', source === 'social' ? '粘贴评论' : '导入本地表格', '', 'aq-link') + '。</div></div>') +
        '<div class="aq-row aq-fields">' +
        (ready ? '<small>每页最多 20 条</small>' : action('settings', '查看接入设置', '', 'aq-link')) +
        action('run', '搜索线索', 'search', 'btn primary', !ready || s.busy) + '</div>'
    }
    if(source==='amap') fields+='<div class="aq-row"><button type="button" class="aq-link" data-growth-list="map">查看已查商家</button><button type="button" class="aq-link" data-growth-list="all">收藏与目标名单</button></div><div class="stack" style="gap:8px" data-aq-history></div>'
    q('.aq-form').innerHTML = fields
    if(source==='amap') renderHistory()
    if (source === 'comments') countLines()
    if (source === 'file') {
      const drop = q('.aq-drop')
      drop.ondragover = event => { event.preventDefault(); drop.classList.add('aq-drag') }
      drop.ondragleave = () => drop.classList.remove('aq-drag')
      drop.ondrop = event => {
        event.preventDefault()
        drop.classList.remove('aq-drag')
        fileChosen(event.dataTransfer.files)
      }
    }
    if (s.busy) q('[data-do="run"]').textContent = '处理中…'
    icons()
  }

  function countLines() {
    q('#aq-count').textContent = states.comments.text.split(/\r?\n/).filter(x => x.trim()).length + ' / 1,000 条'
  }

  function fileChosen(files) {
    if (!files?.length) return
    if (files.length !== 1 || !/\.(xlsx|csv)$/i.test(files[0].name) || files[0].size > 5 * 1024 * 1024) {
      toast('请选择一份不超过 5 MB 的 CSV 或 XLSX 表格', 'error')
      return
    }
    states.file.file = files[0]
    entry()
  }

  function item(row, index, s) {
    const title = row.name || row.company || row.channel_id || row.phone || '未署名评论'
    const score = Math.min(100, Math.max(0, Number(row.score) || 0))
    const checked = s.checked.has(index), saved = s.saved.has(index)
    return '<tr class="' + (checked ? 'aq-pick' : '') + '">' +
      '<td><input type="checkbox" data-index="' + index + '" aria-label="选择第 ' + (index + 1) + ' 条"' +
      (checked ? ' checked' : '') + (saved || s.busy ? ' disabled' : '') + '></td>' +
      '<td><b>' + esc(title) + '</b>' +
        (row.candidate ? '<button type="button" class="aq-link" data-growth-id="'+Number(row.candidate)+'">详情与获客操作</button>' : '') +
        (row.name && row.company && row.name !== row.company ? '<small>' + esc(row.company) + '</small>' : '') + '</td>' +
      '<td>' + esc(row.phone || row.channel_id || '—') +
        (row.phone && row.channel_id ? '<small>' + esc(row.channel_id) + '</small>' : '') + '</td>' +
      '<td>' + esc(row.source) + (row.city ? '<small>' + esc(row.city) + '</small>' : '') + '</td>' +
      '<td>' + (row.note?.length > 60 ? '<details><summary>' + esc(row.note.slice(0, 50)) + '…</summary>' +
        '<p>' + esc(row.note) + '</p></details>' : esc(row.note || '—')) + '</td>' +
      '<td><span class="aq-score' + (score >= 70 ? ' aq-strong' : '') + '">' + score + ' 分</span>' +
      '<small>' + esc(row.reason) + '</small></td></tr>'
  }

  function pageIndexes(s) {
    const start = (s.page - 1) * pageSize
    return s.rows.slice(start, start + pageSize).map((_, i) => start + i)
  }

  function preview() {
    const s = states[source]
    const total = s.rows.length, start = (s.page - 1) * pageSize
    const indexes = pageIndexes(s)
    const receipt = s.receipt ? '<div class="aq-receipt">' + icon('badge-check') +
      '本次新增 ' + Number(s.receipt.added) + ' 条，跳过 ' + Number(s.receipt.skipped) + ' 条' +
      (s.receipt.reviews?.length ? '<button type="button" class="aq-link" data-growth-list="review">其中 '+s.receipt.reviews.length+' 条身份待核对</button>' : '') +
      action('leads', '查看线索', 'arrow-right', 'aq-link') + '</div>' : ''
    const title = '<div class="aq-head"><div><strong>线索预览</strong><span>' + total + ' 条</span></div>' +
      (total ? '<div class="aq-actions">' + destinations + action('all', '全选已加载', '', 'aq-link', s.busy || s.saved.size === total) +
        action('none', '取消勾选', '', 'aq-link', s.busy || !s.checked.size) +
        action('save', '入库所选（' + s.checked.size + '）', 'database', 'btn primary', s.busy || !s.checked.size) +
        '</div>' : '') + '</div>'
    const content = total ? '<div class="aq-scroll"><table><thead><tr>' +
      '<th><input type="checkbox" aria-label="勾选本页" id="aq-page"></th><th>联系人 / 企业</th><th>电话 / 账号</th><th>来源 / 城市</th><th>需求与备注</th><th>意向评分</th>' +
      '</tr></thead><tbody>' + indexes.map(i => item(s.rows[i], i, s)).join('') + '</tbody></table></div>' +
      '<div class="aq-foot"><small>仅保存线索，不会自动授权或联系客户。</small>' +
      '<div>' + (start + 1) + '–' + (start + indexes.length) + ' / ' + total +
      action('prev', '上一页', 'chevron-left', 'btn', s.busy || s.page === 1) +
      action('next', '下一页', 'chevron-right', 'btn aq-next', s.busy || (start + pageSize >= total && !s.more)) + '</div></div>' :
      '<div class="aq-empty"><div>' + icon(s.busy ? 'scan-search' : 'list-checks') + '</div>' +
      '<b>' + (s.busy ? '正在处理线索…' : s.searched ? '没有符合条件的线索' : '等待提取线索') + '</b>' +
      '<p>' + (s.busy ? '请稍候' : s.searched ? '试试其他关键词，或放宽筛选条件。' : '结果会显示在这里，核对信息后勾选入库。') + '</p></div>'
    q('.aq-preview').innerHTML = title + receipt + content
    if (total) {
      if (q('#aq-assign')) {q('#aq-assign').value=destination;q('#aq-assign').disabled=s.busy}
      const all = q('#aq-page')
      const selectable = indexes.filter(i => !s.saved.has(i))
      const n = selectable.filter(i => s.checked.has(i)).length
      all.disabled = !selectable.length || s.busy
      all.checked = n > 0 && n === selectable.length
      all.indeterminate = n > 0 && n < selectable.length
    }
    icons()
  }

  function switchTo(key) {
    source = key
    if(key==='amap') syncHistory()
    entry()
    preview()
  }

  async function run(append = false, save = false) {
    const key = source, s = states[key]
    if (s.busy || (save && !s.checked.size)) return
    if (!append && !save) {
      if (key === 'comments' && !s.text.trim()) return toast('请先粘贴评论内容', 'error')
      if (key === 'file' && !s.file) return toast('请先选择表格', 'error')
      if (!['comments', 'file'].includes(key) && !s.keyword.trim()) return toast('请输入搜索关键词', 'error')
      if (s.checked.size && !window.confirm('重新查询会清空当前来源的勾选，继续吗？')) return
    }
    s.busy = true
    entry()
    preview()
    try {
      if (save) {
        const picked = [...s.checked]
        const map = key === 'amap'
        s.receipt = await api(map ? '/growth/import' : '/leads/batch', {method:'POST', body: {...(map ? {items:picked.map(i=>({id:s.rows[i].candidate,version:s.rows[i].version}))} : {rows:picked.map(i => s.rows[i])}),...(destination==='pool'?{pool:true}:destination?{owner:Number(destination)}:{})}})
        picked.forEach(i => s.saved.add(i))
        s.checked.clear()
        toast('已处理 ' + picked.length + ' 条线索')
        return
      }
      let body, query
      if (key === 'file') {
        body = new FormData()
        body.append('file', s.file)
      } else {
        query = append ? {...s.query, page: s.query.page + 1} :
          {source: key, keyword: s.keyword.trim(), region: s.region.trim(), text: s.text, page: 1}
        body = {...query,save_results:key==='amap'}
      }
      const rows = await api(key === 'file' ? '/import' : key==='amap'?'/amap/search':'/search', {method:'POST', body})
      if (!Array.isArray(rows)) throw new Error('线索格式异常，请重试')
      if (key === 'file' && s.campaign?.trim()) {
        for (const row of rows) {
          row.source = ['广告投放', s.campaign.trim(), row.source !== '表格导入' ? row.source : ''].filter(Boolean).join(' · ')
          if (row.source.length > 300) throw new Error('广告活动与表格来源合计超过 300 字，请缩短后再解析')
        }
      }
      if (!append) {
        s.checked.clear()
        s.saved.clear()
        s.receipt = null
        s.page = 1
        s.rows = rows
      } else if (rows.length) {
        s.rows.push(...rows)
        s.page++
      } else toast('已加载全部结果')
      s.searched = true
      s.query = query
      s.more = !['comments', 'file'].includes(key) && rows.length === pageSize &&
        query.page < (key === 'amap' ? 10 : 50)
    } catch (error) {
      if (el.isConnected) toast(error.message, 'error')
    } finally {
      s.busy = false
      if (el.isConnected && key === source) {
        switchTo(key)
        if (append || save) q('.aq-preview').scrollIntoView({block:'start'})
      }
    }
  }

  async function generate() {
    const prompt = q('#aq-prompt').value.trim(), button = q('[data-do="generate"]')
    if (!prompt) return toast('请先描述目标客户', 'error')
    button.disabled = true
    button.textContent = '生成中…'
    try {
      const result = await api('/generate', {method:'POST', body: {kind:'keywords', prompt}})
      if (!el.isConnected) return
      if (result.blocked) {
        hints = []
        suggestedRegion = ''
        q('.aq-mode').textContent = '已拦截'
        q('.aq-hints').textContent = result.text
        return
      }
      const {words, region} = suggestions(result.text)
      hints = words
      suggestedRegion = region
      q('.aq-mode').textContent = result.mode === 'model' ? 'AI 模型' : '本地规则'
      q('.aq-hints').innerHTML = (words.length ? '<small>点击填入，可在搜索前修改</small><div>' +
        words.map((word, i) => action('hint-' + i, word, '', 'aq-chip')).join('') + '</div>' : '') +
        '<details' + (words.length ? '' : ' open') + '><summary>完整建议</summary><p>' + esc(result.text) + '</p></details>'
    } catch (error) {
      if (el.isConnected) toast(error.message, 'error')
    } finally {
      button.disabled = false
      button.innerHTML = icon('wand-sparkles') + '生成关键词'
      icons()
    }
  }

  el.oninput = event => {
    const field = {'aq-text':'text', 'aq-keyword':'keyword', 'aq-region':'region', 'aq-campaign':'campaign'}[event.target.id]
    if (!field) return
    states[source][field] = event.target.value
    if (field === 'text') countLines()
  }
  el.onkeydown = event => {
    if (event.key !== 'Enter' || event.isComposing || !(event.target instanceof HTMLInputElement)) return
    if (['aq-region', 'aq-keyword'].includes(event.target.id)) q('[data-do="run"]').click()
  }
  el.onchange = event => {
    const input = event.target, s = states[source]
    if (input.id === 'aq-assign') {destination=input.value;return}
    if (input.id === 'aq-file') return fileChosen(input.files)
    if (input.type !== 'checkbox') return
    const ids = input.id === 'aq-page' ? pageIndexes(s) : [Number(input.dataset.index)]
    for (const i of ids) {
      if (!s.saved.has(i)) input.checked ? s.checked.add(i) : s.checked.delete(i)
    }
    const scroll = q('.aq-scroll').scrollLeft
    preview()
    q('.aq-scroll').scrollLeft = scroll
    q(input.id ? '#aq-page' : '[data-index="' + ids[0] + '"]').focus({preventScroll:true})
  }
  el.onclick = event => {
    const button = event.target.closest('button')
    if (!button || button.disabled) return
    if (['company','social'].includes(button.dataset.source)) return go('prospect',{tab:button.dataset.source,need:q('#aq-prompt').value,region:states[source].region,keyword:states[source].keyword})
    if (button.dataset.source) return switchTo(button.dataset.source)
    if (!button.dataset.do) return
    const id = button.dataset.do, s = states[source]
    if (id?.startsWith('history-')) {
      const h=history.recent[Number(id.slice(8))]
      if (h&&!s.busy){s.keyword=h.keyword;s.region=h.region;entry();q('#aq-keyword').focus()}
      return
    }
    if (id === 'example') {
      q('#aq-prompt').value = '想找成都需要定制包装的烘焙店和连锁咖啡店'
      q('#aq-prompt').focus()
    } else if (id === 'generate') return generate()
    else if (id.startsWith('hint-')) {
      if (source === 'file') switchTo('comments')
      const current = states[source], word = hints[Number(id.slice(5))]
      if (source === 'comments') {
        current.keyword = [...new Set([...current.keyword.split(/[，,、\s]+/), word].filter(Boolean))].join('，').slice(0, 200)
      } else {
        current.keyword = word
        if (!current.region) current.region = suggestedRegion
      }
      entry()
      q('#aq-keyword').focus()
    } else if (id === 'settings' || id === 'leads') go(id,id==='settings'?{tab:'services'}:{ids:s.receipt?.ids || []})
    else if (id === 'offline') switchTo(source === 'social' ? 'comments' : 'file')
    else if (id === 'run') return run()
    else if (id === 'save') return run(false, true)
    else {
      if (id === 'prev') s.page--
      if (id === 'next') {
        if (s.page * pageSize >= s.rows.length) return run(true)
        s.page++
      }
      if (id === 'all') s.checked = new Set(s.rows.map((_, i) => i).filter(i => !s.saved.has(i)))
      if (id === 'none') s.checked.clear()
      preview()
      if (id === 'prev' || id === 'next') q('.aq-preview').scrollIntoView({block:'start'})
    }
  }
  root.addEventListener('growth-change', e=>{
    const s=states.amap
    s.rows.forEach((row,i)=>{
      if(row.candidate!==e.detail.id)return
      row.version=e.detail.version
      if(e.detail.imported){s.saved.add(i);s.checked.delete(i)}
    })
    if(source==='amap') preview()
  })
  switchTo(source)
}
