const CHANNELS = ['抖音','小红书','视频号','快手']
const MODES = {semantic:'AI 语义混剪',product:'产品展示',template:'模板混剪',beat:'音乐卡点',presenter:'真人口播视频混剪',avatar:'已有数字人口播视频混剪',custom:'自定义分镜'}
const STATUS = {planned:'待编辑',failed:'制作失败',rendering:'合成中',review:'待预览审核',approved:'已确认成片',queued:'已进入发布审核',cancelled:'已删除'}
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))
const when = value => value ? new Date(Number(value) * 1000).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'}) : '尚未排期'
const dayName = value => { try { return new Date(value+'T12:00:00').toLocaleDateString('zh-CN',{month:'long',day:'numeric',weekday:'short'}) } catch { return value || '' } }
const localDateTime = (timestamp, day) => { const d=timestamp?new Date(Number(timestamp)*1000):new Date((day||new Date().toISOString().slice(0,10))+'T18:00:00');d.setMinutes(d.getMinutes()-d.getTimezoneOffset());return d.toISOString().slice(0,16) }
const htmlIcon = (ctx, name) => ctx.icon?.(name) || ''

async function load(ctx) {
  const [data, accountData, library, refs] = await Promise.all([
    ctx.api('/planner'), ctx.api('/planner/accounts'), ctx.api('/remix'), ctx.api('/planner/references')
  ])
  return {plans:data.plans || [], videos:data.videos || [], accounts:accountData.accounts || [], assets:library.assets || [], refs:refs || []}
}

function shell(root, ctx, page) {
  const benchmark = page === 'benchmark'
  root.className = 'pl-root'
  root.innerHTML = `<div class="pl-tabs" role="tablist" aria-label="内容规划工具">
    <button type="button" class="${benchmark?'':'on'}" data-page="planner">${htmlIcon(ctx,'calendar-days')}内容日历</button>
    <button type="button" class="${benchmark?'on':''}" data-page="benchmark">${htmlIcon(ctx,'scan-search')}对标分析</button>
  </div><div class="pl-body"><div class="pl-loading">正在读取企业内容计划…</div></div>`
  root.querySelectorAll('[data-page]').forEach(button => button.onclick = () => ctx.go(button.dataset.page))
}

function planForm(data, ctx, preselect) {
  const benchmark = Number(preselect?.benchmark || 0)
  const today = (()=>{const d=new Date();d.setMinutes(d.getMinutes()-d.getTimezoneOffset());return d.toISOString().slice(0,10)})()
  return `<section class="card pad stack pl-create">
    <div class="row between"><div><h2>从企业资料生成 30 天选题</h2><p class="hint">先写产品事实与客户，再生成可编辑的日历。视频和发布都需要人工确认。</p></div><span class="tag">30 天</span></div>
    <form data-form="plan" class="pl-form">
      <label class="field">企业名称<input name="company" maxlength="60" value="${esc(ctx.org || '')}" placeholder="例如：杭州青木家居" required></label>
      <label class="field">产品或服务<input name="product" maxlength="80" placeholder="例如：全屋定制" required></label>
      <label class="field">目标客户<input name="audience" maxlength="100" placeholder="例如：准备装修的新婚家庭"></label>
      <label class="field">本月营销目标<input name="goal" maxlength="160" value="引导有需求的客户主动咨询"></label>
      <label class="field pl-wide">产品事实、服务范围与可证明的信息<textarea name="facts" maxlength="1600" rows="3" placeholder="填写真实价格区间、材料、流程、服务边界或可公开案例。没有写的内容不会作为已核实事实。"></textarea></label>
      <label class="field">咨询引导<input name="action" maxlength="100" value="欢迎留言告诉我们你的情况"></label>
      <label class="field">开始日期<input name="start_date" type="date" value="${today}" required></label>
      <label class="field">参考分析<select name="benchmark"><option value="">不使用对标样本</option>${data.refs.map(r=>`<option value="${r.id}" ${benchmark===r.id?'selected':''}>${esc(r.name || '未命名样本')} · ${esc(r.kind==='account'?'账号':'作品')} · ${when(r.created)}</option>`).join('')}</select></label>
      <label class="pl-check pl-wide"><input type="checkbox" name="ai" value="yes">使用已配置的 AI 文案模型优化策略和 30 条选题（可能产生模型费用）</label>
      <p class="hint pl-wide">不启用模型时用内置规则生成。内容可以编辑，发布前请核对事实和平台要求。</p>
      <button class="btn primary pl-wide" type="submit">${htmlIcon(ctx,'sparkles')}生成 30 天计划</button>
    </form>
  </section>`
}

function summaryCards(plan) {
  const days = plan.days || []
  const count = status => days.filter(d=>d.work===status).length
  return `<div class="pl-stats"><div><b>${days.length}</b><span>条选题</span></div><div><b>${count('planned') + count('failed')}</b><span>待制作</span></div><div><b>${count('rendering')}</b><span>合成中</span></div><div><b>${count('review')}</b><span>待审核</span></div><div><b>${count('queued')}</b><span>已提审</span></div></div>`
}

function statusTag(day) {
  const style = day.work==='failed'?' red':day.work==='review'?' gold':day.work==='approved'?' gold':day.work==='queued'?' gray':''
  return `<span class="tag${style}">${esc(STATUS[day.work] || day.work)}</span>`
}

function assetsPicker(assets) {
  const usable = assets.filter(a=>['image','video'].includes(a.kind))
  if (!usable.length) return `<div class="pl-empty">素材库还没有图片或视频。请先到“AI 智能混剪”或视频工作室上传有权使用的素材。</div>`
  return usable.slice(0,120).map(a=>`<label class="pl-asset"><input type="checkbox" name="asset" value="${a.id}"><span><b>${esc(a.name)}</b><small>${esc(a.kind==='video'?'视频':'图片')} · ${a.analysis?.quality ? `质量 ${a.analysis.quality}/100` : '尚未分析'}${a.analysis?.duplicate_of ? ' · 疑似重复' : ''}</small></span></label>`).join('')
}

function dayRow(day, plan, accounts, ctx) {
  const canMake = ['planned','failed'].includes(day.work) && day.script
  const vid = day.video_record
  const deliveryList = day.deliveries?.length ? `<div class="pl-deliveries">${day.deliveries.map(d=>`<div><span>${esc(d.channel)} · ${esc(d.name)}</span><span class="tag ${d.status==='completed'?'':'gray'}">${esc(d.status)}</span><small>${when(d.due)}</small></div>`).join('')}</div>` : ''
  return `<article class="pl-day card" data-day="${day.id}">
    <div class="pl-day-head"><label class="pl-select-day" title="选择待制作选题"><input type="checkbox" name="render-day" value="${day.id}" ${canMake?'':'disabled'}><span>第 ${day.day} 天</span></label><div class="pl-day-title"><strong>${esc(day.topic)}</strong><small>${dayName(day.calendar_date)} · ${esc(day.category)}</small></div>${statusTag(day)}</div>
    ${day.error?`<p class="pl-error">${esc(day.error)}</p>`:''}
    ${vid?.status==='done'?`<div class="pl-video"><video controls playsinline preload="metadata" src="/api/video/${vid.id}/file"></video><div><b>${esc(vid.title || day.topic)}</b><small>预览成片，核对口播、画面、字幕与素材授权后再确认。</small>${day.work==='review'?`<button type="button" class="btn primary sm" data-action="approve" data-id="${day.id}" data-video="${vid.id}">${htmlIcon(ctx,'shield-check')}确认成片并进入发布设置</button>`:''}</div></div>`:''}
    ${day.work==='rendering'&&vid?`<div class="pl-progress">视频 #${vid.id} 正在合成。页面会自动刷新制作状态。</div>`:''}
    ${day.work==='approved'?`<section class="pl-publish"><b>成片已人工确认，可提交到发布审核队列</b><div class="pl-account-list">${accounts.map(a=>`<label><input type="checkbox" name="publish-account-${day.id}" value="${a.id}" ${a.id===day.account?'checked':''}><span>${esc(a.channel)} · ${esc(a.name)}</span><small>${esc(a.route)}</small></label>`).join('') || '<span class="hint">尚无已接入账号，可先到矩阵发布管理账号。</span>'}</div><div class="pl-publish-actions"><label class="field">安排时间<input type="datetime-local" data-due-for="${day.id}" value="${localDateTime(day.due,day.calendar_date)}"></label><button type="button" class="btn" data-action="publish" data-id="${day.id}">${htmlIcon(ctx,'send')}提交所选账号的人工发布审核</button></div><small>这一步只建立待审核任务，不会向平台自动发布。不同平台的实际发布能力需单独接入与验证。</small></section>`:''}
    ${deliveryList}
    ${['planned','failed'].includes(day.work)?`<details class="pl-edit"><summary>编辑选题、口播和发布文案</summary><div class="pl-edit-body"><label class="field">选题<input data-topic="${day.id}" maxlength="180" value="${esc(day.topic)}"></label><div class="row"><label class="field">脚本生成方式<select data-script-mode="${day.id}"><option value="rules">本地规则草稿</option><option value="model">已配置的 AI 文案模型</option></select></label><button type="button" class="btn" data-action="script" data-id="${day.id}">${htmlIcon(ctx,'wand-sparkles')}生成/重写脚本</button></div><label class="field">口播文案<textarea data-script="${day.id}" maxlength="1200" rows="5">${esc(day.script)}</textarea></label><label class="field">发布文案<textarea data-post="${day.id}" maxlength="1500" rows="3">${esc(day.post)}</textarea></label><div class="pl-schedule-fields"><label class="field">计划发布账号<select data-account="${day.id}"><option value="">发布前再选择</option>${accounts.map(a=>`<option value="${a.id}" ${a.id===day.account?'selected':''}>${esc(a.channel)} · ${esc(a.name)}</option>`).join('')}</select></label><label class="field">计划发布时间<input type="datetime-local" data-due="${day.id}" value="${localDateTime(day.due,day.calendar_date)}"></label></div><div class="row between"><small>事实会从计划填写内容中引用，生成结果仍需核实。</small><button type="button" class="btn primary sm" data-action="save" data-id="${day.id}">保存选题和文案</button></div></div></details>`:''}
  </article>`
}

function planPanel(data, ctx, selected, notice='', creating=false) {
  const plans = data.plans
  const plan = plans.find(p=>p.id===selected) || plans[0]
  if (creating) return `<div class="pl-create-wrap"><button type="button" class="s-link" data-action="cancel-create">${htmlIcon(ctx,'arrow-left')}返回已有计划</button>${planForm(data,ctx,ctx.params)}</div>`
  if (!plan) return `<div class="pl-grid">${planForm(data,ctx,ctx.params)}<section class="card pad stack"><h3>分析对标内容</h3><p class="hint">粘贴获授权的作品文字或公开样本，整理账号定位、内容主题和咨询问题。</p><button class="btn" data-page="benchmark">${htmlIcon(ctx,'scan-search')}前往对标分析</button><p class="pl-caution">上传和解析的作品需由企业获得使用权。对标分析只提炼思路，不复制他人的文案、影像或声音。</p></section></div>`
  return `<div class="pl-plan-layout"><aside class="pl-plan-list card"><div class="pl-list-head"><h3>内容计划</h3><button class="btn sm" data-action="new">新建计划</button></div>${plans.map(p=>`<button type="button" data-plan="${p.id}" class="pl-plan-choice ${p.id===plan.id?'on':''}"><b>${esc(p.product)}</b><span>${esc(p.company)} · ${p.days?.length || 0} 天</span><small>${dayName(p.start_date)}</small></button>`).join('')}</aside>
    <section class="pl-plan-main">${notice?`<div class="notice-box">${esc(notice)}</div>`:''}<section class="card pad stack"><div class="row between"><div><h2>${esc(plan.company)} · ${esc(plan.product)}</h2><p class="hint">面向${esc(plan.audience)} · ${esc(plan.goal)}</p></div><button type="button" class="btn" data-page="benchmark">${htmlIcon(ctx,'scan-search')}添加对标参考</button></div><div class="pl-facts"><b>已登记的企业信息</b><p>${esc(plan.facts || '暂无详细产品事实。生成前建议补充服务范围、价格与证明材料。')}</p></div>
      <details class="pl-strategy" open><summary>账号定位与 30 天运营方案 <span>${esc(plan.planner_model || '本地规则')}</span></summary><div class="pl-strategy-grid">${(plan.strategy||[]).map(([title,body])=>`<article><b>${esc(title)}</b><p>${esc(body)}</p></article>`).join('') || '<div class="pl-empty">该旧计划没有保存策略卡片。新建计划可生成完整定位建议。</div>'}</div><p class="pl-advice">${esc(plan.advice || '按已填写资料规划，缺少依据的价格及宣传承诺请人工补充。')}</p>${plan.topics_generated?'<span class="tag">30 条选题已由 AI 优化</span>':''}</details>
      ${summaryCards(plan)}
      <div class="pl-batch"><div><b>智能成片队列</b><p class="hint">勾选已完成脚本的选题和本人获授权的素材，每次最多 10 条。保留入选镜头的原声。只有图片或无音轨镜头时，可添加背景音乐，否则成片静音。</p></div><div class="pl-render-tools"><label class="field">混剪方式<select name="render-mode">${Object.entries(MODES).map(([v,n])=>`<option value="${v}">${n}</option>`).join('')}</select></label><label class="field">背景音乐<select name="render-music"><option value="">不添加</option>${data.assets.filter(a=>a.kind==='audio').map(a=>`<option value="${a.id}">${esc(a.name)}${a.analysis?.beats?.length?' · 已识别节奏':''}</option>`).join('')}</select></label><button type="button" class="btn primary" data-action="render">${htmlIcon(ctx,'clapperboard')}生成所选视频</button></div><details class="pl-assets"><summary>选择混剪素材（${data.assets.filter(a=>['image','video'].includes(a.kind)).length} 个图片/视频）</summary><p class="hint">勾选素材会用于每条视频。素材必须属于当前登录账号。系统不会自动获取平台原视频。</p><div class="pl-asset-list">${assetsPicker(data.assets)}</div></details><div class="pl-caution">上传素材和配乐必须有使用权。选择“音乐卡点”时请使用企业已上传且获授权的音乐，不能仅凭系统分析确认版权。真人与数字人口播混剪只使用已有且获授权的带音视频素材，不会在这里生成新形象或音色。</div></div>
      <div class="pl-day-list">${plan.days.map(day=>dayRow(day,plan,data.accounts,ctx)).join('')}</div>
      <details class="pl-history"><summary>最近生成的作品（${data.videos.length}）</summary>${data.videos.length?data.videos.slice(0,30).map(v=>`<div class="pl-history-row"><span><b>${esc(v.title)}</b><small>${when(v.created)}</small></span><span class="tag ${v.status==='done'?'':'gray'}">${esc(({waiting:'排队中',running:'合成中',done:'已完成',failed:'失败'})[v.status] || v.status)}</span>${v.status==='done'?`<a class="btn sm" href="/api/video/${v.id}/file" target="_blank" rel="noopener">预览/下载</a>`:''}</div>`).join(''):'<div class="pl-empty">暂无视频作品。</div>'}<div class="row"><button class="btn sm" data-page="works">打开作品管理</button></div></details>
    </section></section></div>`
}

function benchmarkForm(data, ctx, chosenPlan) {
  const videos = data.assets.filter(a=>a.kind==='video')
  return `<div class="pl-grid"><section class="card pad stack"><div><h2>分析获授权的作品或账号样本</h2><p class="hint">输入公开简介、口播、评论和作品样本后，系统只总结你提供的证据，并给出原创选题方向。</p></div>
    <form data-form="reference" class="pl-form"><label class="field">分析对象<select name="kind"><option value="video">单条作品</option><option value="account">账号</option></select></label><label class="field">账号或作品名称<input name="name" maxlength="120" placeholder="例如：某家居品牌账号"></label><label class="field pl-wide">要结合仿创的自家产品或服务<input name="product" maxlength="80" placeholder="例如：橡木餐桌" required></label>
    <label class="field pl-wide">HTTPS 分享链接（选填）<input name="url" type="url" maxlength="1500" placeholder="支持抖音、小红书、视频号、快手的分享页"></label>
    <label class="pl-check pl-wide"><input type="checkbox" name="authorized" value="yes" required>我有权使用并分析此资料，不会把分析结果当作原作者授权</label>
    <label class="pl-check pl-wide"><input type="checkbox" name="read_online" value="yes">读取分享页公开标题和简介。平台可能要求登录或阻止读取，失败时请粘贴文字样本</label>
    <label class="field pl-wide">账号简介或作品信息<textarea name="bio" rows="3" maxlength="1000" placeholder="粘贴简介、发布频率或已知业务定位"></textarea></label>
    <label class="field pl-wide">口播文字<textarea name="text" rows="5" maxlength="10000" placeholder="粘贴获授权的口播文字。系统可据此拆解开场、展开和行动引导"></textarea></label>
    <label class="field pl-wide">评论样本<textarea name="comments" rows="3" maxlength="5000" placeholder="每行一条，先移除手机号、地址等个人信息"></textarea></label>
    <label class="field pl-wide">作品样本，每行按“标题 | 秒数 | 日期 | 互动量 | 出镜方式”填写<textarea name="samples" rows="4" maxlength="22000" placeholder="怎样挑一张耐用的餐桌 | 32 | 2026-05-08 | 120 | 真人出镜"></textarea></label>
    <label class="field pl-wide">授权视频素材（选填，分析镜头和口播）<select name="asset"><option value="">不上传视频</option>${videos.map(a=>`<option value="${a.id}">${esc(a.name)}</option>`).join('')}</select></label>
    <label class="field pl-wide">关联到内容计划<select name="plan"><option value="">暂不关联</option>${data.plans.map(p=>`<option value="${p.id}" ${p.id===chosenPlan?'selected':''}>${esc(p.company)} · ${esc(p.product)}</option>`).join('')}</select></label>
    <button class="btn primary pl-wide" type="submit">${htmlIcon(ctx,'scan-search')}分析并保存证据摘要</button></form>
    <p class="pl-caution">链接只读取允许的平台 HTTPS 分享页公开元数据，不尝试登录、抓取隐藏脚本或绕过限制。账号规模、粉丝画像和热度结论需要有对应样本才会显示。外部授权解析器为可选配置。</p></section>
    <aside class="card pad stack"><h3>已有分析</h3><div class="pl-reference-list">${data.refs.length ? data.refs.map(r=>`<button type="button" class="pl-reference" data-ref="${r.id}"><b>${esc(r.name || '未命名样本')}</b><span>${r.kind==='account'?'账号分析':'作品仿创参考'} · ${when(r.created)}</span><small>${esc((r.evidence||[]).join('、') || '没有附带证据')}</small></button>`).join('') : '<div class="pl-empty">还没有分析记录。可以先粘贴公开信息和获授权样本。</div>'}</div></aside></div><div data-report class="pl-report" hidden></div>`
}

function renderReport(root, result, ctx) {
  const target = root.querySelector('[data-report]')
  if (!target) return
  target.hidden = false
  target.dataset.reference = result.id || ''
  target.innerHTML = `<section class="card pad stack"><div class="row between"><div><h2>证据摘要 · ${esc(result.name || (result.kind==='account'?'账号':'作品'))}</h2><p class="hint">依据：${esc((result.evidence||[]).join('、') || '未附加样本')}</p></div>${result.kind==='account'?`<button type="button" class="btn primary" data-action="use-reference" data-id="${result.id}">${htmlIcon(ctx,'calendar-plus')}据此生成原创内容日历</button>`:''}</div><div class="pl-report-grid">${(result.report||[]).map(([k,v])=>`<article><b>${esc(k)}</b><p>${esc(v)}</p></article>`).join('')}</div>${result.text?`<details><summary>已分析口播文字</summary><p class="copy-text">${esc(result.text)}</p></details>`:''}<p class="pl-caution">这是对已提供证据的归纳。没有样本的指标会明确标记为未知。仿创只借鉴结构和选题角度，不能复制他人的作品内容。</p></section>`
  ctx.icons?.()
}

async function mount(root, ctx, page) {
  shell(root,ctx,page)
  const body = root.querySelector('.pl-body')
  let data = await load(ctx)
  if (ctx.user?.role && ctx.user.role!=='admin') {
    body.innerHTML='<div class="card pad stack"><h2>内容计划由管理员维护</h2><p class="hint">请管理员创建企业内容日历、审核作品并管理矩阵账号。团队成员目前可以在脚本与文案页面查看自己的创作记录。</p></div>'
    return ()=>{}
  }
  let selected = data.plans[0]?.id || 0
  let creating = page==='planner' && Boolean(ctx.params?.benchmark)
  let inactive = false, timer = 0
  const refresh = async (msg='') => {
    data = await load(ctx)
    if (!root.isConnected || inactive) return
    selected = data.plans.some(p=>p.id===selected) ? selected : data.plans[0]?.id || 0
    if (page==='planner') body.innerHTML = planPanel(data,ctx,selected,msg,creating)
    else body.innerHTML = benchmarkForm(data,ctx,Number(ctx.params?.plan||selected||0))
    ctx.icons?.()
  }
  await refresh()
  root.addEventListener('click', async event => {
    const pageButton = event.target.closest('[data-page]')
    if (pageButton) { ctx.go(pageButton.dataset.page); return }
    const planButton = event.target.closest('[data-plan]')
    if (planButton) { selected=Number(planButton.dataset.plan); await refresh(); return }
    const button = event.target.closest('[data-action]')
    if (!button) {
      const refButton=event.target.closest('[data-ref]')
      if(refButton){ const r=data.refs.find(x=>x.id===Number(refButton.dataset.ref)); if(r) renderReport(root,r,ctx) }
      return
    }
    const id=Number(button.dataset.id), action=button.dataset.action
    button.disabled=true
    try {
      if (action==='new') { creating=true; await refresh(); return }
      if (action==='cancel-create') { creating=false; await refresh(); return }
      const day=()=>data.plans.flatMap(p=>p.days||[]).find(d=>d.id===id)
      if (action==='save') {
        const item=day(); if(!item) return
        const dueValue=body.querySelector(`[data-due="${id}"]`).value
        const due=dueValue?Math.floor(new Date(dueValue).getTime()/1000):null
        await ctx.api(`/planner/${id}/save`,{method:'POST',body:{topic:body.querySelector(`[data-topic="${id}"]`).value,script:body.querySelector(`[data-script="${id}"]`).value,post:body.querySelector(`[data-post="${id}"]`).value,account:body.querySelector(`[data-account="${id}"]`).value||null,due}})
        await refresh('已保存。')
      } else if (action==='script') {
        const mode=body.querySelector(`[data-script-mode="${id}"]`).value
        const out=await ctx.api(`/planner/${id}/script`,{method:'POST',body:{mode}})
        await refresh(out.model==='本地规则'?'已生成可编辑的本地规则草稿。':'AI 脚本已生成，请核对每项事实。')
      } else if (action==='render') {
        const days=[...body.querySelectorAll('input[name="render-day"]:checked')].map(x=>Number(x.value))
        const assets=[...body.querySelectorAll('input[name="asset"]:checked')].map(x=>Number(x.value))
        if(!days.length) throw new Error('请勾选至少一条已完成脚本的选题。')
        if(days.length>10) throw new Error('每批最多生成 10 条。')
        if(!assets.length) throw new Error('请先选本人上传且获授权的图片或视频素材。')
        const mode=body.querySelector('[name="render-mode"]').value
        const music=body.querySelector('[name="render-music"]').value
        if(mode==='beat'&&!music) throw new Error('音乐卡点需要选择有使用权且已识别节奏的音频素材。')
        await ctx.api('/planner/render',{method:'POST',body:{items:days.map(day=>({day})),assets:Object.fromEntries(days.map(i=>[String(i),assets])),modes:Object.fromEntries(days.map(i=>[String(i),mode])),music:music||null,confirmed:true}})
        await refresh('已提交混剪队列。视频完成后会出现在待预览审核中，不会自动发布。')
      } else if (action==='approve') {
        if(!window.confirm('请确认已完整预览成片，并核对口播事实与所有素材的使用授权。确认后才可提交发布审核。')) return
        await ctx.api(`/planner/${id}/approve`,{method:'POST',body:{video:Number(button.dataset.video),confirmed:true}})
        await refresh('已确认成片。选择平台账号并提审后仍需人工审核。')
      } else if (action==='publish') {
        const accounts=[...body.querySelectorAll(`input[name="publish-account-${id}"]:checked`)].map(x=>Number(x.value))
        if(!accounts.length) throw new Error('请先选择一个或多个已接入账号。')
        if(!window.confirm('将所选成片加入矩阵发布人工审核队列。此操作不会直接向平台发布。继续吗？')) return
        const dueInput=body.querySelector(`[data-due-for="${id}"]`).value
        const due=dueInput ? Math.floor(new Date(dueInput).getTime()/1000) : Math.floor(Date.now()/1000)
        await ctx.api('/planner/publish',{method:'POST',body:{items:accounts.map(account=>({day:id,account,due})),confirmed:true}})
        await refresh('已创建待审核发布任务。请在“矩阵发布”查看账号接入和审核状态。')
      } else if (action==='use-reference') {
        ctx.go('planner',{benchmark:id})
      }
    } catch (error) { ctx.toast(error.message,'error') }
    finally { if(button.isConnected) button.disabled=false }
  })
  root.addEventListener('submit', async event => {
    const form=event.target.closest('[data-form]')
    if(!form) return
    event.preventDefault()
    const submit=form.querySelector('button[type="submit"]'); submit.disabled=true
    try {
      const fields=Object.fromEntries(new FormData(form))
      if(form.dataset.form==='plan'){
        const out=await ctx.api('/planner',{method:'POST',body:{...fields,ai:form.elements.ai.checked}})
        selected=out.plan.id
        creating=false
        await refresh(out.advice ? `策略来源：${out.model}。${out.advice}` : '已建立内容计划。')
      } else {
        const out=await ctx.api('/planner/references',{method:'POST',body:{...fields,authorized:form.elements.authorized.checked,read_online:form.elements.read_online.checked,plan:fields.plan||null,asset:fields.asset||null}})
        const merged={...out,id:out.id,created:Math.floor(Date.now()/1000)}
        await refresh('分析已保存。请根据实际素材核对总结。')
        renderReport(root,merged,ctx)
      }
    } catch(error) { ctx.toast(error.message,'error') }
    finally { if(submit.isConnected) submit.disabled=false }
  })
  timer=setInterval(async()=>{
    if(inactive || document.hidden || !root.isConnected || page!=='planner') return
    if(data.plans.some(p=>p.days?.some(d=>d.work==='rendering'))){ try { await refresh() } catch {} }
  },4500)
  return ()=>{inactive=true;clearInterval(timer)}
}

export function planner(root,ctx) { return mount(root,ctx,'planner') }
export function benchmark(root,ctx) { return mount(root,ctx,'benchmark') }
