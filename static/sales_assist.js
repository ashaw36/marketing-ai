// Shared by the staff inbox and customer panel. No customer data in local storage.
const tags = {need:'需求', budget:'预算', when:'时间', concern:'顾虑'}
export function insightText(summary) {
  return Object.entries(tags).filter(([id]) => summary.fields[id])
    .map(([id,label]) => label + ' · ' + summary.fields[id]).join('　')
}

export async function salesCard(root, ctx, leadId, refresh) {
  if (!root) return
  const {api,esc,toast,icon,icons} = ctx
  const url = '/sales/clients/' + Number(leadId)
  root.classList.add('jw-sales-card')
  root.textContent = '正在梳理客户消息…'
  // Prevent the parent CRM's delegated button handler from catching this card.
  root.onclick = event => event.stopPropagation()
  try {
    const card = await api(url)
    if (!root.isConnected) return
    root.innerHTML =
      '<div class="row between"><strong class="row">' + icon('scan-text') + '沟通摘要</strong>' +
      '<span class="quiet">近 30 天 · ' + Number(card.count) + ' 条客户原话</span></div>' +
      (card.count ? '<dl>' + Object.entries(tags).map(([id,label]) =>
        '<dt>' + label + '</dt><dd>' + esc(card.fields[id] || '未识别') + '</dd>').join('') + '</dl>' :
        '<p class="quiet">记录一条客户消息后，可从中提取需求、预算、时间和顾虑。</p>') +
      '<div class="jw-sales-next"><span>下一步 · ' + esc(card.suggestion) + '</span>' +
      (card.blocked ? '' : card.task ? '<small>已加入待办</small>' :
        '<button type="button" data-accept-plan class="btn sm">' + icon('calendar-plus') + '加入待办</button>') +
      '</div><div class="jw-sales-role"><label>回复智能体</label><select aria-label="选择回复智能体">' +
      '<option value="0">默认销售助手</option>' + card.agents.map(a =>
        '<option value="' + Number(a.id) + '"' + (a.id===card.selected?' selected':'') + '>' +
        esc(a.name + ' · ' + a.product) + '</option>').join('') +
      '</select></div>' +
      '<label class="jw-sales-memory"><input type="checkbox" data-sales-memory>生成回复时参考最近 5 条客户消息</label>' +
      '<small>摘要由本地规则提取，请复核原话。使用外部模型时，勾选的消息将随问题发给模型服务。待办仅提醒负责人。</small>'
    icons()
    const select = root.querySelector('select')
    select.onchange = async () => {
      const agent = Number(select.value)
      select.disabled = true
      try {
        await api(url,{method:'PUT',body:{agent,previous:card.selected}})
        card.selected = agent
        if (root.isConnected) toast('已切换，下一次生成回复时生效')
      } catch (e) {
        select.value = String(card.selected)
        if(root.isConnected) toast(e.message,'error')
      } finally { select.disabled = false }
    }
    const add = root.querySelector('[data-accept-plan]')
    if (add) add.onclick = async () => {
      add.disabled = true
      try {
        const result = await api(url+'/task',{method:'POST', body:{}})
        if (!root.isConnected) return
        add.textContent = '已加入待办'
        toast(result.created ? '已为负责人创建跟进任务' : '已有跟进建议待办')
        if (refresh) await refresh()
      } catch(e) {
        if(root.isConnected) toast(e.message,'error')
        add.disabled = false
      }
    }
  } catch(e) {
    if(root.isConnected) root.textContent = e.message
  }
}

export function salesAgents(root, ctx) {
  const {api,esc,toast,icon,icons,user} = ctx
  if (user.role !== 'admin') return
  let state, chosen, editing = false, writing = false
  const find = selector => root.querySelector(selector)
  const fail = e => { if (root.isConnected) toast(e.message, 'error') }
  const visibility = a => a.docs.filter(id => state.docs.some(d => d.id===id && d.category==='公开客服')).length
  const selectAgent = id => {
    if (writing || (editing && !confirm('放弃未保存的智能体修改？'))) return
    editing = false
    render(id)
  }
  async function load(id) {
    try {
      const data = await api('/sales/agents')
      if (!root.isConnected) return
      state = data
      editing = false
      render(id ?? state.agents[0]?.id ?? 0)
    } catch(e) {
      if (!root.isConnected) return
      root.innerHTML = '<div class="card pad"><p class="hint">'+esc(e.message)+'</p><button class="btn sm">重新加载</button></div>'
      find('button').onclick = () => load()
    }
  }
  async function save(button, action) {
    if (writing) return
    writing = true
    button.disabled = true
    button.classList.add('wait')
    try { await action() }
    catch(e) { fail(e) }
    finally {
      button.disabled = writing = false
      button.classList.remove('wait')
    }
  }
  function render(id) {
    chosen = state.agents.find(a=>a.id===id)
    const a = chosen || {name:'',product:'',persona:'',goal:'',docs:[]}
    const missing = a.docs.filter(i => !state.docs.some(d=>d.id===i))
    const canRemove = chosen && !chosen.assigned && state.site!==id
    root.innerHTML = '<div class="jw-sales-layout"><aside class="stack"><section class="card pad stack">' +
      '<div class="row between"><h3>销售智能体</h3><button class="btn sm" data-new>' + icon('plus') + '新建</button></div>' +
      '<div class="jw-sales-list">' + (state.agents.map(profile =>
        '<button type="button" aria-pressed="' + (profile.id===id) + '" data-profile="'+Number(profile.id)+'">' +
        '<strong>'+esc(profile.name)+'</strong><span>'+esc(profile.product)+'</span>' +
        '<small>'+Number(profile.assigned)+' 位客户 · '+visibility(profile)+' 份公开客服资料'+(profile.id===state.site?' · 官网接待':'')+
        '</small></button>').join('') || '<p class="hint">为不同产品设定回复目标，保存后可在客户详情中选用。</p>') +
      '</div></section><section class="card pad stack"><h3 class="row">' + icon('globe') + '官网接待范围</h3>' +
      '<label class="field">生效中的知识范围<select data-site><option value="0">全部「公开客服」资料</option>' +
      state.agents.map(profile => '<option value="'+Number(profile.id)+'"'+(profile.id===state.site?' selected':'')+
        (!visibility(profile)?' disabled':'')+'>'+esc(profile.name)+(!visibility(profile)?'（缺少公开资料）':'')+'</option>').join('') +
      '</select></label><p class="hint">官网只摘录所选范围内的「公开客服」原文。更改范围后，对所有访客的新问题生效，并为新访客绑定相应的销售智能体。</p>' +
      '<button class="btn" data-site-save>应用接待范围</button></section></aside>' +
      '<form class="card pad stack"><div class="row between"><h3 class="row">'+icon('bot')+(chosen?'编辑智能体':'创建智能体')+
      '</h3><span class="quiet" data-edited></span></div>' +
      '<div class="grid2"><label class="field">智能体名称<input name="name" required maxlength="60" value="'+esc(a.name)+'" placeholder="门店试饮顾问"></label>' +
      '<label class="field">负责产品或服务<input name="product" required maxlength="100" value="'+esc(a.product)+'" placeholder="到店试饮"></label></div>'+
      '<label class="field">角色与语气<textarea name="persona" required rows="3" maxlength="800" placeholder="熟悉门店服务的顾问，语气亲切，回答简短。">'+esc(a.persona)+'</textarea></label>'+
      '<label class="field">沟通目标<textarea name="goal" required rows="3" maxlength="800" placeholder="了解预约人数和计划到店日期，提醒由门店确认余位。">'+esc(a.goal)+'</textarea></label>'+
      '<div class="row between"><strong>可用资料</strong><button type="button" class="s-link" data-docs>'+icon('book-open')+'维护知识库</button></div>'+
      (missing.length?'<div class="notice-box warning">有 '+missing.length+' 份资料已移出销售可用分类，保存时将解除绑定。</div>':'')+
      '<div class="jw-sales-docs">'+(state.docs.map(doc =>
        '<label><input type="checkbox" name="doc" value="'+Number(doc.id)+'"'+(a.docs.includes(doc.id)?' checked':'')+'><span>'+esc(doc.title)+
        '</span><span class="tag '+(doc.category==='公开客服'?'':'gray')+'">'+esc(doc.category)+'</span></label>'
      ).join('') || '<p class="hint">请先在知识库添加产品、服务、常见问题、话术、公开营销或公开客服资料。</p>')+'</div>'+
      '<p class="hint">在客户档案中选择智能体后，回复建议仅检索勾选的资料。人设和目标用于销售模型草稿，不向官网访客展示。</p>'+
      '<div class="row"><button type="submit" class="btn primary">'+icon('save')+'保存智能体</button>'+
      (canRemove?'<button type="button" class="s-link danger push" data-remove>删除智能体</button>':
        chosen?'<span class="quiet">解除客户与官网绑定后可删除</span>':'')+'</div></form></div>'
    icons()
    const form = find('form')
    form.oninput = () => { editing=true; find('[data-edited]').textContent='修改未保存' }
    find('[data-new]').onclick = () => selectAgent(0)
    root.querySelectorAll('[data-profile]').forEach(b=>{b.onclick=()=>selectAgent(Number(b.dataset.profile))})
    find('[data-docs]').onclick = () => {
      if (!writing && (!editing || confirm('离开后将放弃未保存的智能体修改。继续？'))) ctx.go('knowledge')
    }
    find('[data-site-save]').onclick = event => save(event.currentTarget, async () => {
      const agent = Number(find('[data-site]').value)
      if (editing) throw new Error('请先保存智能体修改。')
      if (!confirm('确认已核对官网将使用的公开客服资料？应用后会清除访客当前的话题记忆。')) return
      await api('/sales/site',{method:'PUT',body:{agent}})
      if (root.isConnected) {toast('官网接待范围已生效');await load(id)}
    })
    form.onsubmit = event => {
      event.preventDefault()
      const data = new FormData(form)
      const body = {name:data.get('name'),product:data.get('product'),persona:data.get('persona'),goal:data.get('goal'),
        docs:data.getAll('doc').map(Number),version:a.version}
      if (!body.docs.length) return toast('请至少选择一份可用资料','error')
      save(find('[type=submit]'), async () => {
        const result = await api('/sales/agents'+(chosen?'/'+Number(id):''),{method:chosen?'PUT':'POST',body})
        if (root.isConnected) {toast('销售智能体已保存');await load(result.id)}
      })
    }
    if (canRemove) find('[data-remove]').onclick = event => save(event.currentTarget, async () => {
      if (!confirm('删除「'+chosen.name+'」？已绑定的文档会保留。')) return
      await api('/sales/agents/'+Number(id),{method:'DELETE'})
      if(root.isConnected){toast('智能体已删除');await load()}
    })
  }
  root.textContent='正在读取销售智能体…'
  load()
}
