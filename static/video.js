import {posters} from './posters.js'
// Stable, local-only draft previews. A finished render always comes from /api/video.
const MB = 1024 ** 2
const THEMES = {blue: ['蔚蓝', '#5194ff'], green: ['青绿', '#38d5a1'], orange: ['暖橙', '#ff9250'], dark: ['荧光黄', '#e3f87d']}
const STATUS = {waiting: '排队中', running: '合成中', done: '已完成', failed: '失败'}
const icon = name => `<i data-vs-icon="${name}" aria-hidden="true"></i>`
const esc = value => String(value ?? '').replace(/[&<>"']/g, ch => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
}[ch]))
const fileURL = id => `/api/video/${Number(id)}/file`
const fileSize = bytes => bytes > MB ? `${(bytes / MB).toFixed(1)} MB` : `${Math.ceil(bytes / 1024)} KB`
const durationLabel = seconds => [Math.floor(seconds/60), Math.floor(seconds%60)].map(n => String(n).padStart(2,'0')).join(':')
const showDate = ts => new Date(Number(ts) * 1000).toLocaleString('zh-CN', {month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit'})
const sceneAccept = '.png,.jpg,.jpeg,.webp,.mp4,.mov,.webm'
const audioAccept = '.wav,.mp3,.m4a,.aac,.ogg,.flac'
const mediaFile = (file, isVideo = false) => ({file, isVideo, url: URL.createObjectURL(file)})
const PLAY = icon('play')
const PAUSE = icon('pause')

function audioPicker(kind, label) {
  return `<div class="vs-audio-picker" data-picker="${kind}">
    <input class="vs-hidden" type="file" aria-label="${label}" name="${kind}" accept="${audioAccept}">
    <button type="button" class="vs-light" data-action="pick-${kind}">
      ${icon(kind === 'music' ? 'music' : 'mic')} <span>${label}</span>${icon('plus')}
    </button>
    <div class="vs-audio-loaded" hidden>
      <div><strong></strong><button type="button" class="vs-icon" data-action="drop-${kind}" title="移除${label}" aria-label="移除${label}">${icon('x')}</button></div>
      <audio preload="metadata" controls></audio>
    </div>
  </div>`
}

function template() {
  return `<form class="vs-work card" autocomplete="off">
    <section class="vs-part">
      <header class="vs-header"><h3>${icon('layers')}场景素材</h3><span data-count>0 / 12</span></header>
      <input class="vs-hidden" type="file" name="sources" multiple accept="${sceneAccept}" aria-label="场景素材">
      <button class="vs-drop" type="button" data-action="pick-sources">
        <span>${icon('image-plus')}</span>
        <span><b>选择图片或视频</b><em>，或拖放至此</em>
        <small>JPG、PNG、WebP、MP4、MOV、WebM</small></span>
      </button>
      <div class="vs-scenes" hidden></div>
      <button type="button" class="s-link" data-action="posters">${icon('wand-sparkles')}没有素材？用下方口播生成品牌图卡</button>
      <div class="vs-hint vs-total"><span>单文件 ≤ 40 MB，合计 ≤ 100 MB</span><span data-size></span></div>
    </section>
    <section class="vs-part">
      <header class="vs-header"><h3>${icon('captions')}标题与字幕</h3><span>选填</span></header>
      <label class="vs-field"><span>画面标题 <small data-title-meter></small></span>
        <input name="title" maxlength="500" placeholder="一句话介绍你的产品或卖点">
      </label>
      <label class="vs-field"><span>口播文案 <small data-script-meter></small></span>
        <textarea name="script" maxlength="6000" rows="4" placeholder="输入口播内容，自动分句生成字幕。也可以直接使用创作中心的文案。"></textarea>
      </label>
      <div class="vs-hint" data-estimate>字幕按篇幅分配时间，画面标题最多显示三行。</div>
    </section>
    <section class="vs-part vs-options">
      <header class="vs-header"><h3>${icon('sliders-horizontal')}画面与声音</h3></header>
      <div class="vs-controls">
        <label class="vs-field"><span>成片时长</span><span class="vs-duration">
          <input name="seconds" type="number" value="15" min="5" max="180" step="1" required><span>秒</span>
        </span></label>
        <fieldset class="vs-themes"><legend>标题点缀色</legend>
          <div>${Object.entries(THEMES).map(([value, [label, color]]) => `<label title="${label}" style="--vs-color:${color}">
            <input type="radio" name="style" value="${value}" aria-label="${label}" ${value === 'blue' ? 'checked' : ''}>
            <span></span></label>`).join('')}
          </div>
        </fieldset>
      </div>
      <fieldset class="vs-voice"><legend>旁白</legend>
        <div>${[['mute','不配音'], ['tts','中文合成'], ['voice','上传旁白']].map(([value,label]) =>
          `<label><input type="radio" name="mode" value="${value}" ${value === 'mute' ? 'checked' : ''}><span>${label}</span></label>`).join('')}
        </div>
      </fieldset>
      <label class="vs-rate" hidden><span>语速 <b>0</b></span>
        <input name="rate" type="range" min="-10" max="10" step="1" value="0">
        <small>使用 Windows 本机中文语音，合成完成后可试听。</small>
      </label>
      ${audioPicker('voice', '上传配音文件')}
      ${audioPicker('music', '添加背景音乐')}
      <p class="vs-hint">素材原声将静音。支持 WAV、MP3、M4A 等音频，背景音乐自动循环，超出成片时长的声音将截断。</p>
      <button type="submit" class="btn primary vs-render">${icon('clapperboard')}<span>合成视频</span></button>
      <button type="button" class="s-link" data-action="project">${icon('layers')}转到视频工程，逐幕编辑与批量导出</button>
    </section>
  </form>
  <div class="vs-right">
    <section class="vs-monitor card">
      <header class="vs-header"><h3 data-monitor-label>画面预览</h3><span class="vs-resolution">9:16 · 720P</span>
        <button type="button" class="vs-link" data-action="draft" hidden>${icon('rotate-ccw')}返回草稿</button>
      </header>
      <div data-draft>
        <div class="vs-phone">
          <svg class="vs-sample" viewBox="0 0 360 640" role="img" aria-label="山水示意图">
            <defs>
              <linearGradient id="vs-sky" x1="0" x2="0.22" y1="0" y2="1"><stop stop-color="#8ab7cc"/><stop offset=".52" stop-color="#e5efe6"/><stop offset=".76" stop-color="#fbe7c9"/><stop offset="1" stop-color="#e0c996"/></linearGradient>
              <linearGradient id="vs-ridge" x2=".18" y2="1"><stop stop-color="#326c70"/><stop offset="1" stop-color="#8eb7ac"/></linearGradient>
              <linearGradient id="vs-hill" x2="0" y2="1"><stop stop-color="#215258"/><stop offset="1" stop-color="#102f38"/></linearGradient>
            </defs>
            <path fill="url(#vs-sky)" d="M0 0h360v640H0z"/>
            <circle fill="#fff9df" cx="251" cy="232" r="40"/>
            <path fill="#a8c1bc" d="M0 303L48 286L67 292L126 250L168 274L201 288L225 302L295 267L312 270L360 252V640H0Z"/>
            <path fill="#83a9a4" d="M0 341Q60 276 98 297L173 314L215 337L288 307L360 294V640H0Z"/>
            <path fill="url(#vs-ridge)" d="M360 309Q327 312 308 332L274 338L252 351L203 355L119 383L57 407L0 416V640H360Z"/>
            <path fill="#397879" d="M0 284L29 311L56 319Q83 348 104 352L146 370L187 411L360 468V640H0Z"/>
            <path fill="#2b6166" d="M360 364L333 391L286 395L273 405L210 428L168 450L90 493L0 524V640H360Z"/>
            <path fill="url(#vs-hill)" d="M0 338L20 365L39 378L77 419L113 433L148 458L188 469L237 495L288 509L330 543L360 550V640H0Z"/>
            <path fill="none" stroke="#496568" stroke-width="1.3" stroke-linecap="round" d="M90 204q5 -2 10 2q3 -6 9 -5m-35 19q4 -2 7 1q3 -4 7 -4m30 -25q6 -3 10 1q4 -6 8 -5"/>
          </svg>
          <div data-layer></div>
          <div class="vs-shade"></div>
          <div class="vs-heading" dir="auto"></div>
          <div class="vs-sub" dir="auto"></div>
          <span class="vs-mark">AI 辅助制作</span>
        </div>
        <div class="vs-transport">
          <button type="button" data-action="play" class="vs-play" aria-label="播放草稿">${PLAY}</button>
          <input name="seek" aria-label="预览时间" type="range" min="0" max="15" step=".01" value="0">
          <span data-time>00:00 / 00:15</span>
        </div>
        <p class="vs-hint" data-preview-hint>示意画面，选择素材后可预览分镜。</p>
      </div>
      <div data-result hidden>
        <video controls playsinline preload="metadata" class="vs-finished"></video>
        <strong data-result-title></strong>
        <div class="vs-buttons"><a class="btn" data-download download>${icon('download')}下载</a>
          <button type="button" class="btn primary" data-action="schedule">${icon('calendar-plus')}排期发布</button>
        </div>
      </div>
    </section>
    <section class="vs-recent card">
      <header class="vs-header"><h3>最近成片</h3>
        <button type="button" class="vs-icon" data-action="refresh" aria-label="刷新成片记录" title="刷新成片记录">${icon('refresh-cw')}</button>
      </header>
      <div data-history aria-live="polite"><p class="vs-hint">读取中…</p></div>
    </section>
  </div>`
}

function captionPlan(text) {
  // The server lays out final glyphs with the installed CJK font. Preview approximates by em.
  const pages = []
  let pending = []
  for (const sentence of text.trim().split(/(?<=[。？！；!?;])|[\r\n]+/u)) {
    const lines = []
    let line = '', width = 0
    for (const ch of sentence.trim()) {
      const w = ch.charCodeAt(0) > 255 ? 1 : .57
      if (width + w > 14.7) { lines.push(line); line = ''; width = 0 }
      line += ch
      width += w
    }
    if (line) lines.push(line)
    if (pending.length && lines.length + pending.length > 2) {
      pages.push(pending.join('\n'))
      pending = []
    }
    pending.push(...lines)
    while (pending.length >= 2) pages.push(pending.splice(0, 2).join('\n'))
  }
  if (pending.length) pages.push(pending.join('\n'))
  let total = 0
  const plan = pages.map(line => ({line, until: total += Math.max(line.replace('\n','').length, 6)}))
  return fraction => plan.find(frame => frame.until >= total * fraction)?.line || ''
}

export function mountVideo(root, {title = '', script = '', api, toast, go, org}) {
  const view = document.createElement('div')
  view.className = 'vs-studio'
  view.innerHTML = template()
  root.replaceChildren(view)
  const $ = selector => view.querySelector(selector)
  const form = $('form'), fields = form.elements
  const drop = $('.vs-drop'), grid = $('.vs-scenes'), layer = $('[data-layer]')
  const stage = $('.vs-phone'), seek = $('input[name="seek"]')
  const history = $('[data-history]'), finished = $('.vs-finished')
  const scenes = [], tracks = {music:null, voice:null}
  let inactive = false, playing = false, playFrom = 0, raf = 0, selected = null, moment = 0
  let showing = null, captionAt = () => '', dragging = null, dirty = 0
  let rows = [], queued = null, posting = false, polling = false, pollAgain = false, timer = 0
  const duration = () => Math.min(180, Math.max(5, Number(fields.seconds.value) || 15))
  const mode = () => fields.mode.value
  const track = kind => $('[data-picker="' + kind + '"]')
  const live = new AbortController()
  const listen = (element, event, fn) => element.addEventListener(event, fn, {signal:live.signal})
  const fail = message => toast(message, 'error')
  const icons = () => {
    window.lucide?.createIcons({nameAttr:'data-vs-icon'})
    view.querySelectorAll('svg[data-vs-icon]').forEach(el => el.removeAttribute('data-vs-icon'))
  }
  fields.namedItem('title').value = title == null ? '' : String(title)
  fields.script.value = script == null ? '' : String(script)
  const size = () => scenes.reduce((sum, item) => sum + item.file.size, 0)
    + (tracks.music?.file.size || 0) + (mode() === 'voice' ? tracks.voice?.file.size || 0 : 0)

  function edit() {
    dirty++
    if (selected) showDraft()
  }
  function updateFields() {
    const words = fields.script.value, text = fields.namedItem('title').value
    const tts = mode() === 'tts'
    const estimate = Math.ceil(words.trim().length / (4.2 * Math.pow(1.1, Number(fields.rate.value))))
    const recorded = track('voice').querySelector('audio').duration
    const short = (tts && estimate > duration()) || (mode() === 'voice' && recorded > duration())
    const hint = $('[data-estimate]')
    hint.textContent = short ? `${tts ? '预计配音约 ' + estimate : '旁白约 ' + Math.ceil(recorded)} 秒，建议延长视频或精简内容。`
      : '字幕按篇幅分配时间，画面标题最多显示三行。'
    hint.classList.toggle('vs-warn', !!short)
    $('[data-title-meter]').textContent = text.length + ' / 500'
    $('[data-script-meter]').textContent = words.length + ' / 6000'
    $('[data-count]').textContent = scenes.length + ' / 12'
    $('[data-size]').textContent = size() ? '已选 ' + fileSize(size()) : ''
    $('.vs-rate').hidden = !tts
    $('.vs-rate b').textContent = Number(fields.rate.value) > 0 ? '+' + fields.rate.value : fields.rate.value
    track('voice').hidden = mode() !== 'voice'
    const headline = $('.vs-heading')
    headline.textContent = text.trim()
    headline.hidden = !text.trim()
    stage.style.setProperty('--vs-tint', THEMES[fields.style.value][1])
    headline.style.fontSize = `${Math.max(4.7, Math.min(7.9, 233 / Math.max(text.length, 1)))}cqw`
    captionAt = captionPlan(words)
    seek.max = String(duration())
    $('[data-preview-hint]').textContent = scenes.length
      ? `共 ${scenes.length} 个分镜 · 每段约 ${(duration()/scenes.length).toFixed(1)} 秒 · 以成片为准`
      : '示意画面，选择素材后可预览分镜。'
    $('[data-action="play"]').disabled = !scenes.length
    seek.disabled = !scenes.length
    moveTo(moment, true)
  }

  function drawScenes() {
    grid.hidden = !scenes.length
    drop.classList.toggle('vs-compact', scenes.length > 0)
    grid.innerHTML = scenes.map((item, i) =>
      `<div class="vs-scene" data-index="${i}" draggable="true">
        <button type="button" data-action="scene" title="${esc(item.file.name)}">
          ${item.isVideo ? `<video preload="metadata" src="${item.url}" muted playsinline></video>`
            : `<img src="${item.url}" alt="" draggable="false">`}
          <span>${String(i + 1).padStart(2,'0')}</span><small>${esc(item.file.name)}</small>
        </button>
        <div>
          <button class="vs-icon" type="button" data-action="left" aria-label="向前移动第 ${i+1} 个分镜" ${i===0 ? 'disabled' : ''}>${icon('chevron-left')}</button>
          <button class="vs-icon" type="button" data-action="right" aria-label="向后移动第 ${i+1} 个分镜" ${i===scenes.length-1 ? 'disabled' : ''}>${icon('chevron-right')}</button>
          <button class="vs-icon" type="button" data-action="remove" aria-label="删除第 ${i+1} 个分镜">${icon('trash-2')}</button>
        </div>
      </div>`).join('')
    icons()
  }

  function setAudio(kind, item) {
    pause()
    const wrapper = track(kind)
    const player = wrapper.querySelector('audio')
    if (tracks[kind]) URL.revokeObjectURL(tracks[kind].url)
    tracks[kind] = item
    wrapper.querySelector('.vs-light').hidden = !!item
    wrapper.querySelector('.vs-audio-loaded').hidden = !item
    wrapper.querySelector('strong').textContent = item?.file.name || ''
    if (item) player.src = item.url
    else { player.removeAttribute('src'); player.load() }
    edit()
    updateFields()
  }

  function addFiles(kind, list) {
    if (!list.length) return
    const isScene = kind === 'sources'
    const allowed = isScene ? sceneAccept : audioAccept
    if (isScene && scenes.length + list.length > 12) return fail('每条视频最多 12 个分镜，请减少素材。')
    for (const f of list) {
      const ext = f.name.slice(f.name.lastIndexOf('.')).toLowerCase()
      if (!allowed.split(',').includes(ext)) return fail('不支持该格式，请选择 ' + allowed.replaceAll('.', ''))
      if (!f.size || f.size > 40*MB) return fail('单个文件须大于 0 且不超过 40 MB。')
    }
    if (size() + list.reduce((n,f) => n + f.size, 0) - (tracks[kind]?.file.size || 0) > 100*MB) {
      return fail('图片、视频和音频加起来不能超过 100 MB。')
    }
    if (!isScene) return setAudio(kind, mediaFile(list[0]))
    edit()
    pause()
    const start = scenes.length
    list.forEach(f => scenes.push(mediaFile(f, /\.(mp4|mov|webm)$/i.test(f.name))))
    drawScenes()
    moment = duration() * start / scenes.length
    updateFields()
  }

  function reorder(from, to) {
    if (!Number.isInteger(from) || !scenes[from] || (to != null && !scenes[to])) return
    edit()
    pause()
    const [file] = scenes.splice(from, 1)
    if (to == null) URL.revokeObjectURL(file.url)
    else scenes.splice(to, 0, file)
    drawScenes()
    const destination = Math.min(to ?? from, scenes.length-1)
    moment = scenes.length ? duration() * destination / scenes.length : 0
    updateFields()
    grid.children[destination]?.querySelector('button')?.focus({preventScroll:true})
  }

  function cue(el, position, force) {
    if (!el) return
    if (force && Number.isFinite(el.duration) && el.duration > 0) {
      el.currentTime = el.loop ? position % el.duration : Math.min(position, el.duration)
    }
    if (playing && el.paused && !el.ended) el.play().catch(() => {})
  }

  function moveTo(target, force = false) {
    const limit = duration()
    moment = Math.min(limit, Math.max(0, target))
    seek.value = String(moment)
    $('[data-time]').textContent = durationLabel(moment) + ' / ' + durationLabel(limit)
    const progress = moment / limit
    const idx = Math.min(scenes.length - 1, Math.floor(progress * scenes.length + 1e-7))
    const item = scenes[idx]
    const localTime = (progress * scenes.length - Math.max(0,idx)) * limit / Math.max(1,scenes.length)
    if (showing !== item || force) {
      grid.querySelector('.vs-active')?.classList.remove('vs-active')
      grid.children[idx]?.classList.add('vs-active')
    }
    if (showing !== item) {
      layer.querySelector('video')?.pause()
      layer.replaceChildren()
      showing = item
      stage.classList.toggle('vs-has-media', !!item)
      if (item) {
        const element = document.createElement(item.isVideo ? 'video' : 'img')
        if (item.isVideo) {
          element.muted = element.loop = element.playsInline = true
          element.addEventListener('loadedmetadata', () => {
            if (inactive || showing !== item) return
            const offset = moment - scenes.indexOf(item) * duration() / scenes.length
            cue(element, Math.max(0,offset), true)
          }, {once:true})
        } else element.alt = ''
        element.addEventListener('error', () => {
          if (inactive || showing !== item) return
          $('[data-preview-hint]').textContent = '当前浏览器无法预览此文件，请使用 JPG 或 H.264 视频。'
        }, {once:true})
        element.src = item.url
        layer.append(element)
      }
    }
    if (item?.isVideo) cue(layer.firstChild, Math.max(0, localTime), force)
    else if (item) layer.firstChild.style.transform = `scale(${1 + .045 * localTime * scenes.length / limit})`
    const subtitle = $('.vs-sub')
    const sentence = captionAt(progress)
    if (subtitle.textContent !== sentence) subtitle.textContent = sentence
    subtitle.hidden = !sentence
    if (tracks.music) cue(track('music').querySelector('audio'), moment, force)
    if (mode() === 'voice' && tracks.voice) cue(track('voice').querySelector('audio'), moment, force)
  }
  function tick(now) {
    if (!playing || inactive) return
    moveTo((now-playFrom) / 1000)
    if (moment >= duration()) pause()
    else raf = requestAnimationFrame(tick)
  }
  function playButton() {
    const button = $('[data-action="play"]')
    button.innerHTML = playing ? PAUSE : PLAY
    button.setAttribute('aria-label',playing ? '暂停预览' : '播放草稿')
    icons()
  }
  function pause() {
    const wasPlaying = playing
    playing = false
    cancelAnimationFrame(raf)
    layer.querySelector('video')?.pause()
    form.querySelectorAll('audio').forEach(el => el.pause())
    if (wasPlaying && !inactive) playButton()
  }
  function play() {
    if (playing) return pause()
    if (!scenes.length) return
    if (moment >= duration()) moment = 0
    playFrom = performance.now() - moment*1000
    playing = true
    playButton()
    moveTo(moment, true)
    raf = requestAnimationFrame(tick)
  }

  function showDraft() {
    selected = null
    finished.pause()
    finished.removeAttribute('src')
    finished.load()
    $('[data-monitor-label]').textContent = '画面预览'
    $('[data-result]').hidden = $('[data-action="draft"]').hidden = true
    $('[data-draft]').hidden = $('.vs-resolution').hidden = false
    drawHistory()
  }
  function showResult(row, scroll = false) {
    if (row?.status !== 'done') return
    pause()
    selected = row
    $('[data-monitor-label]').textContent = '成片预览'
    $('[data-draft]').hidden = $('.vs-resolution').hidden = true
    $('[data-result]').hidden = $('[data-action="draft"]').hidden = false
    finished.src = fileURL(row.id)
    $('[data-result-title]').textContent = row.title || '未命名视频'
    $('[data-download]').href = fileURL(row.id)
    $('[data-download]').download = '营销视频-' + row.id + '.mp4'
    drawHistory()
    if (scroll) $('.vs-monitor').scrollIntoView({block:'nearest'})
  }
  function drawHistory() {
    history.innerHTML = rows.length ? rows.map(row => {
      const done = row.status === 'done'
      return `<div class="vs-row ${selected?.id === row.id ? 'vs-picked' : ''}">
        <button type="button" data-action="watch" data-id="${row.id}" ${done ? '' : 'disabled'}>
          <span class="vs-badge vs-${row.status}">${icon(done ? 'play' : row.status === 'failed' ? 'triangle-alert' : 'clock')}</span>
          <span><b>${esc(row.title || '未命名视频')}</b><small>${showDate(row.created)} · ${STATUS[row.status]}</small></span>
        </button>
        ${done ? `<a href="${fileURL(row.id)}" download="营销视频-${row.id}.mp4" class="vs-icon" title="下载视频" aria-label="下载视频">${icon('download')}</a>
        <button type="button" data-action="schedule" data-id="${row.id}" class="vs-icon" title="排期发布" aria-label="排期发布">${icon('calendar-plus')}</button>` : ''}
        ${row.status === 'failed' ? `<div class="vs-error">${esc(row.error || '合成失败，请检查素材后重新提交。')}</div>` : ''}
      </div>`
    }).join('') : `<div class="vs-empty">${icon('film')}合成后的视频将保存在这里</div>`
    icons()
  }
  async function refresh() {
    if (inactive) return
    clearTimeout(timer)
    if (polling) { pollAgain = true; return }
    polling = true
    let next = 0
    try {
      const result = await api('/video')
      if (inactive) return
      rows = result.filter(row => Number.isSafeInteger(row?.id) && row.id > 0 && Object.hasOwn(STATUS, row.status))
        .sort((a,b) => b.created - a.created || b.id - a.id)
      const mine = queued && rows.find(row => row.id === queued.id)
      if (mine && (mine.status === 'done' || mine.status === 'failed')) {
        if (mine.status === 'done') {
          if (queued.revision === dirty && !selected) showResult(mine)
          toast('视频已合成，可以下载或排期发布。')
        } else fail(mine.error || '视频合成失败')
        queued = null
      }
      drawHistory()
      if (rows.some(row => ['waiting','running'].includes(row.status)) || queued) next = 3000
    } catch (e) {
      if (inactive) return
      if (!rows.length) history.innerHTML = '<p class="vs-error">暂时无法读取记录，请点击右上角刷新。</p>'
      if (!queued) fail(e.message || '读取视频记录失败')
      if (queued || rows.some(row => ['waiting','running'].includes(row.status))) next = 9000
    } finally {
      polling = false
      if (!inactive && !document.hidden && (pollAgain || next)) {
        timer = setTimeout(refresh, pollAgain ? 0 : next)
      }
      pollAgain = false
    }
  }
  async function submit(event) {
    event.preventDefault()
    if (posting) return
    if (!scenes.length) { drop.focus(); return fail('请先选择图片或视频。') }
    if (mode() === 'tts' && !fields.script.value.trim()) { fields.script.focus(); return fail('请填写需要合成的口播文案。') }
    if (mode() === 'voice' && !tracks.voice) return fail('请上传旁白音频。')
    if (size() > 100*MB) return fail('文件总大小超过 100 MB，请减少素材。')
    if (fields.script.value.length > 6000 || fields.namedItem('title').value.length > 500) return fail('标题须在 500 字以内，口播须在 6000 字以内。')
    const payload = new FormData()
    scenes.forEach(item => payload.append('sources', item.file))
    for (const name of ['title','script','style','seconds','rate']) payload.append(name, fields.namedItem(name).value.trim())
    payload.append('tts', mode() === 'tts' ? '1' : '0')
    if (tracks.music) payload.append('music', tracks.music.file)
    if (mode() === 'voice') payload.append('voice', tracks.voice.file)
    const revision = dirty
    const action = $('.vs-render')
    if (selected) showDraft()
    pause()
    action.disabled = posting = true
    action.querySelector('span').textContent = '正在上传…'
    try {
      const {id} = await api('/video', {method:'POST', body:payload})
      if (inactive) return
      queued = {id, revision}
      toast('已加入视频合成队列。')
      refresh()
    } catch (e) {
      if (!inactive) fail(e.message || '无法提交合成任务，请重试。')
    } finally {
      posting = action.disabled = false
      action.querySelector('span').textContent = '合成视频'
    }
  }

  listen(form, 'submit', submit)
  listen(form, 'input', e => {
    if (e.target.type === 'file') return
    pause()
    edit()
    updateFields()
  })
  listen(form, 'change', e => {
    if (e.target.type !== 'file') return
    addFiles(e.target.name, Array.from(e.target.files))
    e.target.value = ''
  })
  listen(seek, 'input', () => {
    moveTo(Number(seek.value), true)
    playFrom = performance.now() - moment * 1000
  })
  listen(view, 'click', event => {
    const button = event.target.closest('[data-action]')
    if (!button || button.disabled) return
    const {action, id} = button.dataset
    const index = Number(button.closest('[data-index]')?.dataset.index)
    const row = id ? rows.find(row => row.id === Number(id)) : selected
    if (action.startsWith('pick-')) fields.namedItem(action.slice(5)).click()
    else if (action === 'project') {
      const voice = mode() === 'voice' && tracks.voice?.file
      const music = tracks.music?.file
      if ([music,voice].some(f=>f && /\.flac$/i.test(f.name))) return fail('工程暂不支持 FLAC，请换用 WAV、MP3 或 M4A。')
      if (!scenes.length) {
        if (fields.script.value.trim()||fields.namedItem('title').value.trim()) return fail('请先添加素材或生成图卡，才能将草稿带入工程。')
        return go('projects')
      }
      if (fields.script.value.length>500*scenes.length || fields.namedItem('title').value.length>100) {
        return fail('工程标题最多 100 字，字幕每幕最多 500 字。请精简文案或添加分镜。')
      }
      go('projects',{bundle:{files:scenes.map(s=>s.file),title:fields.namedItem('title').value,
        script:fields.script.value,seconds:Math.round(duration()),style:fields.style.value,voice,music}})
    }
    else if (action.startsWith('drop-')) setAudio(action.slice(5), null)
    else if (action === 'posters') {
      if (!fields.script.value.trim()) {fields.script.focus();return fail('先输入口播文案，再生成图卡。')}
      button.disabled=true
      posters(fields.script.value, fields.style.value, org).then(files=>{
        if (!inactive) addFiles('sources',files)
      }).catch(err=>fail(err.message)).finally(()=>button.disabled=false)
    }
    else if (action === 'left') reorder(index, index-1)
    else if (action === 'right') reorder(index, index+1)
    else if (action === 'remove') reorder(index, null)
    else if (action === 'scene') {
      if (selected) showDraft()
      pause()
      moveTo(index * duration() / scenes.length, true)
    } else if (action === 'play') play()
    else if (action === 'draft') showDraft()
    else if (action === 'watch') showResult(row, true)
    else if (action === 'schedule' && row?.status === 'done') go('publish', {video_id:row.id, body:row.script, title:row.title})
    else if (action === 'refresh') refresh()
  })
  listen(drop, 'dragover', e => {
    e.preventDefault()
    if (dragging == null) drop.classList.add('vs-over')
  })
  listen(drop, 'dragleave', () => drop.classList.remove('vs-over'))
  listen(drop, 'drop', e => {
    e.preventDefault()
    drop.classList.remove('vs-over')
    if (dragging == null) addFiles('sources', Array.from(e.dataTransfer.files))
  })
  listen(grid, 'dragstart', e => {
    const child = e.target.closest('[data-index]')
    if (!child) return
    dragging = Number(child.dataset.index)
    e.dataTransfer.setData('text/plain', String(dragging))
    e.dataTransfer.effectAllowed = 'move'
  })
  listen(grid, 'dragover', e => e.preventDefault())
  listen(grid, 'drop', e => {
    e.preventDefault()
    if (dragging == null) addFiles('sources', Array.from(e.dataTransfer.files))
    else reorder(dragging, Number(e.target.closest('[data-index]')?.dataset.index))
    dragging = null
  })
  listen(grid, 'dragend', () => { dragging = null })
  listen(track('voice').querySelector('audio'), 'loadedmetadata', updateFields)
  const music = track('music').querySelector('audio')
  music.loop = true
  music.volume = .28
  listen(document, 'visibilitychange', () => {
    if (document.hidden) { pause(); finished.pause(); clearTimeout(timer) }
    else refresh()
  })
  function unmount() {
    if (inactive) return
    inactive = true
    live.abort()
    clearTimeout(timer)
    observer.disconnect()
    pause()
    finished.pause()
    for (const item of [...scenes, tracks.voice, tracks.music]) if (item) URL.revokeObjectURL(item.url)
  }
  const observer = new MutationObserver(() => {
    if (!view.isConnected || !root.contains(view)) unmount()
  })
  observer.observe(document.documentElement, {childList:true, subtree:true})
  updateFields()
  icons()
  refresh()
  return unmount
}
