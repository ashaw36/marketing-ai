// Shared by the staff inbox and customer panel. No customer data in local storage.
const tags = {need:'需求', quantity:'数量', budget:'预算', when:'时间', city:'城市', company:'企业名称', usage:'用途', concern:'顾虑'}
export function insightText(summary) {
  const known = Object.entries(tags).filter(([id]) => summary.fields[id])
    .map(([id,label]) => label + ' · ' + summary.fields[id])
  if(summary.missing?.length) known.push('待了解 · '+summary.missing.join('、'))
  return known.join('　')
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
      (card.count ? '<dl>' + Object.entries(tags).filter(([id])=>card.fields[id]).map(([id,label]) =>
        '<dt>' + label + '</dt><dd>' + esc(card.fields[id] || '未识别') + '</dd>').join('') + '</dl>' :
        '<p class="quiet">记录一条客户消息后，可从中提取需求、预算、时间和顾虑。</p>') +
      (card.missing?.length?'<span class="hint">待了解 · '+esc(card.missing.join('、'))+'</span>':'')+
      '<div class="jw-sales-next"><span>下一步 · ' + esc(card.suggestion) + '</span>' +
      (card.blocked ? '' : card.task ? '<small>已加入待办</small>' :
        '<button type="button" data-accept-plan class="btn sm">' + icon('calendar-plus') + '加入待办</button>') +
      '</div><div class="jw-sales-role"><label>回复员工</label><select aria-label="选择回复员工">' +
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
        if (root.isConnected) {
          const remember = root.querySelector('[data-sales-memory]').checked
          await salesCard(root,ctx,leadId,refresh)
          const memory = root.querySelector('[data-sales-memory]')
          if (memory) memory.checked = remember
          toast('已切换，下一次生成回复时生效')
        }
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
  const visibility = a => a.docs.filter(id => state.byId.get(id)?.site_available).length
  const selectAgent = id => {
    if (writing || (editing && !confirm('放弃未保存的员工修改？'))) return
    editing = false
    render(id)
  }
  async function load(id) {
    try {
      const [data, {libraries}] = await Promise.all([api('/sales/agents'), api('/documents/libraries')])
      if (!root.isConnected) return
      const counts = new Map()
      data.docs.forEach(d => counts.set(d.library, (counts.get(d.library) || 0) + 1))
      const names = new Map(libraries.map(l => [l.id, l.name]))
      names.set('other', '其他资料')
      state = {...data, counts, names, byId:new Map(data.docs.map(d => [d.id,d]))}
      editing = false
      render(id ?? (state.site || state.agents[0]?.id || 0))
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
    const a = chosen || {name:'',product:'',persona:'',goal:'',docs:[],fields:state.defaults,keywords:[],threshold:0}
    const deployed = state.agents.find(profile=>profile.id===state.site)
    const missing = a.docs.filter(i => !state.byId.has(i))
    const canRemove = chosen && !chosen.assigned && state.site!==id
    root.innerHTML = '<div class="jw-sales-layout"><aside class="stack"><section class="card pad stack">' +
      '<div class="row between"><h3>AI 销售员工</h3><button class="btn sm" data-new>' + icon('plus') + '新建</button></div>' +
      '<div class="jw-sales-list">' + (state.agents.map(profile =>
        '<button type="button" aria-pressed="' + (profile.id===id) + '" data-profile="'+Number(profile.id)+'">' +
        '<strong>'+esc(profile.name)+'</strong><span>'+esc(profile.role)+' · '+esc(profile.product)+'</span>' +
        '<small>'+Number(profile.assigned)+' 位客户 · '+visibility(profile)+' 份公开资料 · '+
        (profile.live?'官网已选用':profile.tested?'已模拟':visibility(profile)?'待测试':'仅内部草稿')+
        '</small></button>').join('') || '<p class="hint">为不同产品设定回复目标，保存后可在客户详情中选用。</p>') +
      '</div></section><section class="card pad stack"><h3 class="row">' + icon('globe') + '官网接待范围</h3>' +
      (deployed?'<strong class="long">'+esc(deployed.name)+'</strong>'+
        (!deployed.live?'<div class="notice-box warning">自动答复已暂停。请核对公开资料，重新测试并启用。期间新问题转人工。</div>':'')+
        '<button class="btn sm" data-default>改用全部公开客服资料</button>':'<span>默认使用全部有效的「公开客服」资料</span>')+
      '<p class="hint">选择员工后，官网只引用该员工勾选的有效公开客服原文。接待总开关和欢迎语在「接待与接入」中设置。</p>'+
      '<button class="s-link" data-setup>接待与接入 '+icon('arrow-right')+'</button></section></aside>' +
      '<div class="stack jw-sales-main"><form class="card pad stack"><div class="row between"><h3 class="row">'+icon('bot')+(chosen?'编辑销售员工':'创建销售员工')+
      '</h3><span class="quiet" data-edited></span>'+(chosen?'<button type="button" class="s-link" data-jump>模拟客户咨询 '+icon('arrow-down')+'</button>':'')+'</div>' +
      '<div class="grid2"><label class="field">销售岗位<select name="role">'+state.roles.map(role=>'<option'+(a.role===role?' selected':'')+'>'+esc(role)+'</option>').join('')+'</select></label>'+
      '<label class="field">员工名称<input name="name" required maxlength="60" value="'+esc(a.name)+'" placeholder="门店试饮顾问"></label></div>' +
      '<label class="field">负责产品或服务<input name="product" required maxlength="100" value="'+esc(a.product)+'" placeholder="到店试饮"></label>'+
      '<label class="field">角色与语气<textarea name="persona" required rows="3" maxlength="800" placeholder="熟悉门店服务的顾问，语气亲切，回答简短。">'+esc(a.persona)+'</textarea></label>'+
      '<label class="field">沟通目标<textarea name="goal" required rows="3" maxlength="800" placeholder="了解预约人数和计划到店日期，提醒由门店确认余位。">'+esc(a.goal)+'</textarea></label>'+
      '<strong>希望了解的客户信息</strong><div class="jw-sales-fields">'+Object.entries(state.fields).map(([key,label])=>
        '<label><input type="checkbox" name="fields" value="'+esc(key)+'"'+(a.fields.includes(key)?' checked':'')+'>'+esc(label)+'</label>').join('')+'</div>'+
      '<label class="pick"><input name="ask_missing" type="checkbox"'+(a.ask_missing?' checked':'')+'>官网回答后逐项追问，每次最多一项，客户可跳过</label>'+
      '<div class="row between"><strong>可用资料</strong><button type="button" class="s-link" data-docs>'+icon('book-open')+'维护知识库</button></div>'+
      (missing.length?'<div class="notice-box warning">有 '+missing.length+' 份资料已过期或不再适用于销售，保存时将解除绑定。</div>':'')+
      (state.docs.length?'<div class="grid2" data-doc-filters><label class="field">按知识库筛选<select data-library>'+
        '<option value="">全部可用资料（'+state.docs.length+'）</option>'+
        [...state.names].filter(([key])=>state.counts.has(key)).map(([key,title])=>
          '<option value="'+esc(key)+'">'+esc(title)+'（'+state.counts.get(key)+'）</option>').join('')+
        '</select></label><label class="field">查找资料<input type="search" placeholder="输入资料标题" data-doc-search></label></div>'+
        '<div class="quiet" data-doc-count aria-live="polite"></div>':'')+
      '<div class="jw-sales-docs">'+(state.docs.map(doc =>
        '<label><input type="checkbox" name="doc" value="'+Number(doc.id)+'"'+(a.docs.includes(doc.id)?' checked':'')+'><span>'+
        '<small class="quiet">'+esc(state.names.get(doc.library)||doc.category)+'</small><br>'+esc(doc.title)+
        '</span><span class="tag '+(doc.site_available?'':'gray')+'">'+(doc.site_available?'公开客服':'仅草稿')+'</span></label>'
      ).join('') || '<p class="hint">请先在企业知识库添加销售可用的资料，例如产品说明或常见问题。</p>')+'</div>'+
      '<p class="hint">草稿仅参考当前使用者有权查看的已选资料，须人工确认。官网只引用「公开客服」原文。问题或答复命中禁止回答规则时，官网和模拟咨询会转人工。</p>'+
      '<strong>转人工规则</strong><div class="grid2"><label class="field">触发词（用逗号分隔）<input name="keywords" maxlength="650" placeholder="批量采购，合同，开票" value="'+esc(a.keywords.join('，'))+'"></label>'+
      '<label class="field">意向达到多少分转人工（0 表示关闭）<input type="number" min="0" max="100" step="1" name="threshold" required value="'+Number(a.threshold)+'"></label></div>'+
      '<p class="hint">访客要求人工、投诉、退订或找不到明确公开答复时，始终交由人工处理。</p>'+
      (a.live?'<div class="notice-box warning">此员工已用于官网。保存后自动答复将暂停，复测并确认启用后恢复。</div>':'')+
      '<div class="row"><button type="submit" class="btn primary">'+icon('save')+'保存员工</button>'+
      (canRemove?'<button type="button" class="s-link danger push" data-remove>删除员工</button>':
        chosen?'<span class="quiet">解除客户与官网绑定后可删除</span>':'')+'</div></form>'+
      '<section class="card pad stack jw-sales-trial" aria-label="模拟客户咨询"><div class="row between"><h3 class="row">'+icon('messages-square')+'模拟客户咨询</h3>'+
      (chosen?'<button type="button" class="s-link" data-reset>重新开始</button>':'')+'</div>'+
      (chosen?'<p class="hint">与官网共用答复规则。每次最多 8 轮，不会建立客户、创建待办或向外发送。请使用虚构信息。</p>'+
        (!visibility(a)?'<div class="notice-box warning">暂无可引用的公开客服资料。仍可在客户档案及微信客服中选用此员工生成内部草稿。</div>':'')+
        '<div class="jw-sales-chat" role="log" aria-live="polite"></div>'+
        '<form class="row" data-trial><input aria-label="模拟客户问题" required maxlength="1000" placeholder="例如，门店几点营业？"><button type="submit" class="btn">'+icon('send')+'模拟发送</button></form>'+
        '<div class="hint" data-report></div><div class="row between"><span class="quiet" data-test-state></span>'+
        '<button class="btn primary" type="button" data-use>启用到官网</button></div>':'<p class="hint">保存员工后，在这里模拟客户咨询，核对答复和转人工规则。</p>')+
      '</section></div></div>'
    icons()
    const form = find('form')
    if (state.docs.length) {
      const filters = find('[data-doc-filters]')
      const library = find('[data-library]'), search = find('[data-doc-search]')
      const rows = [...form.querySelectorAll('[name=doc]')]
      const updateDocs = () => {
        const query = search.value.trim().toLowerCase()
        let visible = 0, selected = 0, site = 0
        for (const input of rows) {
          const doc = state.byId.get(Number(input.value))
          const shown = (!library.value || doc.library===library.value) && doc.title.toLowerCase().includes(query)
          input.parentElement.style.display = shown?'':'none'
          if (shown) visible++
          if (input.checked) {
            selected++
            if (doc.site_available) site++
          }
        }
        find('[data-doc-count]').textContent = (visible?'显示 '+visible+' 份':'未找到匹配资料')+
          ' · 已选 '+selected+' 份，其中 '+site+' 份可用于官网'
      }
      filters.oninput = event => {
        event.stopPropagation()
        updateDocs()
      }
      search.onkeydown = event => { if (event.key==='Enter') event.preventDefault() }
      find('.jw-sales-docs').onchange = updateDocs
      updateDocs()
    }
    form.oninput = () => {
      editing=true
      find('[data-edited]').textContent='修改未保存'
      if(chosen){
        find('[data-test-state]').textContent='保存修改后可重新测试'
        find('[data-use]').disabled = true
        find('[data-trial] button').disabled = true
      }
    }
    find('[data-new]').onclick = () => selectAgent(0)
    root.querySelectorAll('[data-profile]').forEach(b=>{b.onclick=()=>selectAgent(Number(b.dataset.profile))})
    find('[data-docs]').onclick = () => {
      if (!writing && (!editing || confirm('离开后将放弃未保存的员工修改。继续？'))) ctx.go('knowledge')
    }
    find('[data-setup]').onclick = () => ctx.showSettings()
    function apply(button,agent) {
      if(editing)return toast('请先保存员工修改。','error')
      const prompt = agent?'已检查模拟回复，确认将「'+a.name+'」用于官网接待？':'将解除员工绑定，使用全部有效的公开客服资料。确认已核对公开范围？'
      if(!confirm(prompt+'\n会清除访客的当前话题，已转人工的会话仍由人工接待。接待总开关保持不变。'))return
      save(button, async () => {
        await api('/sales/site',{method:'PUT',body:{agent,version:a.version,confirmed:true}})
        if(root.isConnected){toast('已更新官网接待范围，请核对接待总开关');await load(id)}
      })
    }
    if(deployed)find('[data-default]').onclick = e=>apply(e.currentTarget,0)
    if(chosen){
      find('[data-jump]').onclick = () => find('[data-trial] input').focus()
      find('[data-use]').onclick = e=>apply(e.currentTarget,id)
      setupTrial(a)
    }
    form.onsubmit = event => {
      event.preventDefault()
      const data = new FormData(form)
      const body = {name:data.get('name'),product:data.get('product'),persona:data.get('persona'),goal:data.get('goal'),
        docs:data.getAll('doc').map(Number),version:a.version,role:data.get('role'),fields:data.getAll('fields'),
        ask_missing:data.has('ask_missing'),threshold:Number(data.get('threshold')),
        keywords:data.get('keywords').split(/[,，、;\n；]/).map(s=>s.trim()).filter(Boolean)}
      if (!body.docs.length) return toast('请至少选择一份可用资料','error')
      if (a.live&&!confirm('保存后，官网自动答复将暂停，直到复测并确认启用。确认保存？'))return
      save(find('[type=submit]'), async () => {
        const result = await api('/sales/agents'+(chosen?'/'+Number(id):''),{method:chosen?'PUT':'POST',body})
        if (root.isConnected) {toast('销售员工已保存');await load(result.id);find('[data-trial] input')?.focus()}
      })
    }
    if (canRemove) find('[data-remove]').onclick = event => save(event.currentTarget, async () => {
      if (!confirm('删除「'+chosen.name+'」？已绑定的文档会保留。')) return
      await api('/sales/agents/'+Number(id),{method:'DELETE'})
      if(root.isConnected){toast('销售员工已删除');await load()}
    })
  }
  function setupTrial(a) {
    const form=find('[data-trial]'), chat=find('.jw-sales-chat'), report=find('[data-report]')
    const input=form.querySelector('input'), submit=form.querySelector('button')
    let questions=[]
    const update = () => {
      find('[data-test-state]').textContent=editing?'保存修改后可重新测试':a.live?'已用于官网接待':
        a.tested?'已有公开答复，请核对后启用':'请先模拟一次能命中公开资料的咨询'
      find('[data-use]').disabled=editing||!a.tested||a.live
    }
    update()
    find('[data-reset]').onclick=()=>{
      if(writing)return
      questions=[]
      chat.replaceChildren()
      report.textContent=input.value=''
      input.disabled=submit.disabled=editing
      input.focus()
    }
    form.onsubmit=event=>{
      event.preventDefault()
      const question=input.value.trim()
      if(!question||editing||writing||input.disabled)return
      const next=questions.concat(question)
      save(submit,async()=>{
        const reply=await api('/sales/agents/'+a.id+'/simulate',{method:'POST',body:{questions:next,version:a.version}})
        if(!root.isConnected)return
        questions=next
        chat.innerHTML=questions.map((q,index)=>'<p class="jw-sales-visitor">'+esc(q)+'</p><p>'+esc(reply.answers[index])+'</p>').join('')
        chat.scrollTop=chat.scrollHeight
        const s=reply.insight
        const end=!!reply.handoff||next.length===8
        report.textContent=(reply.handoff?'转人工 · '+reply.handoff+'。':'')+
          '意向 '+Number(s.score)+' 分 · '+s.reason+'。'+insightText(s)+'　下一步 · '+s.suggestion+
          (end?'。本次测试结束，可点击「重新开始」。':'')
        input.value=''
        input.disabled=end
        if(!end)input.focus()
        a.tested=reply.tested
        update()
      }).finally(()=>{submit.disabled=editing||input.disabled})
    }
  }
  root.textContent='正在读取销售员工…'
  load()
}
