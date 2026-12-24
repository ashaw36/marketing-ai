// All writes use the shell's authenticated API. The server is the source of
// truth for both permissions and service configuration.
export function settings(root, ctx) {
  const {user, users, accounts, channels, org, agent, goal, config, model, api, toast, esc, icons, icon, field, jump} = ctx
  const admin = user.role === 'admin'
  const tabs = [
    ['general', '组织与助手'], ['team', '团队权限'], ['accounts', '渠道账号'],
    ['services', '服务配置'], ['profile', '个人安全'], ...(admin ? [['audit', '操作日志']] : [])
  ]
  const role = member => member.role === 'admin' ? '管理员' : '销售成员'
  const current = ctx.params?.tab
  let active = tabs.some(([key]) => key === current) ? current : 'general'
  let busy = false
  let changed = false
  const select = s => root.querySelector(s)
  const headline = (ic, label) => '<h3 class="row"><span class="s-icon">'+icon(ic)+'</span>'+label+'</h3>'
  const card = html => '<section class="card pad stack">'+html+'</section>'
  const tag = (label, css='') => '<span class="tag '+css+'">'+esc(label)+'</span>'
  const notice = (text, warning=false) => '<div class="notice-box'+(warning?' warning':'')+'">'+icon('info')+text+'</div>'
  const warning = '<p class="form-error" role="alert" hidden></p>'
  const submit = (ic,label) => warning+'<div class="row"><button type="submit" class="btn primary">'+icon(ic)+label+'</button></div>'
  const input = (name, max, hint='', value='', extra='') =>
    '<input required name="'+name+'" maxlength="'+max+'" placeholder="'+esc(hint)+'" value="'+esc(value)+'" '+extra+'>'
  const password = (label, name) => field(label, name, '<input type="password" required minlength="10" maxlength="128" name="'+
    name+'" placeholder="10–128 位字符" autocomplete="'+(name === 'old' ? 'current-password':'new-password')+'">')
  const passFields = password('新密码','password') + password('再次输入新密码','confirmation')
  const form = (id, content) => '<form class="stack" data-form="'+id+'">'+content+'</form>'
  const wrap = html => '<div class="stack long">'+html+'</div>'
  const format = timestamp => new Date(timestamp*1000).toLocaleString('zh-CN', {hour12:false})

  function readPass(data) {
    if (data.password !== data.confirmation) throw new Error('两次输入的新密码不一致。')
    if ([...data.password].length < 10 || data.password !== data.password.trim()) {
      throw new Error('密码至少 10 位，首尾请勿使用空格。')
    }
    if (data.old === data.password) throw new Error('请设置一个不同于原密码的新密码。')
    return data.password
  }
  async function refresh(tab=active) {
    if (root.isConnected) await ctx.refresh('settings', {tab})
  }
  async function run(button, task, errorArea) {
    if (busy) return
    busy = true
    button.disabled = true
    button.classList.add('wait')
    if (errorArea) errorArea.hidden = true
    try {
      await task()
    } catch (e) {
      if (errorArea && errorArea.isConnected) {
        errorArea.textContent = e.message
        errorArea.hidden = false
      } else toast(e.message, 'error')
    } finally {
      busy = false
      button.classList.remove('wait')
      button.disabled = false
    }
  }
  function bind(id, onSubmit) {
    const f = select('[data-form="'+id+'"]')
    if (!f) return
    f.oninput = () => { changed = true; f.querySelector('.form-error').hidden = true }
    f.onsubmit = e => {
      e.preventDefault()
      const data = Object.fromEntries(new FormData(f))
      run(f.querySelector('[type="submit"]'), async () => {
        if (Object.values(data).some(v => !v.trim())) throw new Error('请填写全部必填项。')
        await onSubmit(data)
      }, f.querySelector('.form-error'))
    }
  }
  async function saved(path, body, message, method='POST') {
    await api(path, {method, body})
    changed = false
    toast(message)
    await refresh()
  }

  function general() {
    const editor = admin ? form('org',
      field('企业或团队名称', 'org', input('org', 60, '企业简称', org, 'autocomplete="organization"'))+
      field('销售助手的角色与语气', 'agent', '<textarea name="agent" rows="4" maxlength="1200" required placeholder="例如，熟悉工业设备的资深顾问，耐心核对应用场景。">'+esc(agent)+'</textarea>')+
      field('沟通目标与交接条件','goal','<textarea name="goal" rows="4" maxlength="1200" required placeholder="例如，先确认产品规格与期望交期，遇到特殊报价请转交销售。">'+esc(goal)+'</textarea>')+
      submit('check', '保存设置')) :
      '<div><div class="subhead">企业或团队名称</div>'+esc(org)+'</div>'+
      '<div><div class="subhead">角色与语气</div><p class="copy-text">'+esc(agent)+'</p></div>'+
      '<div><div class="subhead">沟通目标</div><p class="copy-text">'+esc(goal)+'</p></div>'+
      notice('需要调整组织信息或助手指令时，请联系管理员。')
    return '<div class="workspace">'+card(headline('bot','组织与销售助手')+editor)+
      wrap(card(headline('book-open','回答依据')+'<p class="hint">把经过确认的产品介绍、报价和售后政策放入知识库。销售助手会结合检索到的资料起草回复，发送前请核对内容。</p>'+
        '<div class="row">'+jump('knowledge','查看知识库','arrow-up-right',null,'s-link')+'</div>')+
      card(headline('sparkles','当前生成方式')+'<div class="row">'+tag(model)+'</div>'+
        '<p class="hint">'+(config.model?'模型使用企业资料和助手指令生成对话草稿。资料不足时需要人工核实。':'当前使用本地检索与规则。启用模型后，角色和沟通目标将用于生成回复。')+'</p>'+
        '<button type="button" class="s-link" data-setting="services">查看服务配置 '+icon('chevron-right')+'</button>'))+'</div>'
  }

  function team() {
    const items = users.map(member => {
      const self = user.id === member.id
      const row = '<div class="row"><span class="avatar">'+esc([...member.name][0])+'</span>'+
        '<div class="summary long"><strong>'+esc(member.name)+'</strong>'+(self?' <span class="quiet">（我）</span>':'')+
        '<div class="quiet">'+role(member)+'</div></div>'+tag(member.active ? '启用中':'已停用', member.active ? '':'gray')+'</div>'
      const controls = !admin || self ? '' :
        '<div class="row right"><button class="flat" type="button" data-reset="'+member.id+'">'+icon('key-round')+'重置密码</button>'+
        '<button class="flat '+(member.active ? 'danger' : '')+'" data-toggle="'+member.id+'" type="button">'+(member.active ? '停用':'启用')+'</button></div>'
      return '<div class="inset stack thin">'+row+controls+'</div>'
    }).join('')
    const access = card(headline('shield-check','角色说明')+
      '<div><div class="subhead">管理员</div><p class="hint">管理企业资料、全部客户、成员和渠道账号，审核任务并查看操作日志。</p></div>'+
      '<div><div class="subhead">销售成员</div><p class="hint">处理本人负责的客户和任务，使用共享知识库及创作工具，提交渠道任务等待审核。</p></div>')
    const add = !admin ? '' : card(headline('user-round-plus','添加成员')+
      form('new-member', field('登录账号','name', input('name',32,'输入新成员的登录名','','autocomplete="off"'))+
        field('成员角色','role','<select name="role"><option value="sales">销售成员</option><option value="admin">管理员</option></select>')+
        password('初始密码','password')+password('确认初始密码','confirmation')+
        '<p class="hint">请单独告知成员初始密码，首次登录后可在「个人安全」修改。</p>'+submit('plus','添加成员')))
    return '<div class="workspace">'+card('<div class="row between">'+headline('users-round','团队成员')+
      tag(users.filter(u=>u.active).length+' / '+users.length+' 人启用','gray')+'</div>'+items)+
      wrap('<div data-member-tools>'+add+'</div>'+access)+'</div>'
  }

  function memberForm(id) {
    const member = users.find(m => m.id === id)
    if (!admin || !member || id === user.id || busy) return
    if (changed && !confirm('放弃当前未保存的修改，切换到密码重置？')) return
    changed = false
    const target = select('[data-member-tools]')
    target.innerHTML = card(headline('key-round','重置成员密码')+
      '<p class="long">账号 · <strong>'+esc(member.name)+'</strong></p>'+
      notice('修改后该成员当前的登录将失效，需使用新密码重新登录。', true)+
      form('reset-member',passFields+submit('check','确定重置'))+
      '<button class="btn" type="button" data-cancel-reset>取消</button>')
    select('[data-cancel-reset]').onclick = () => { if (!busy) draw('team') }
    bind('reset-member', data => saved('/users/'+id, {password:readPass(data)}, '成员密码已重置', 'PUT'))
    icons()
    target.querySelector('input').focus()
  }

  function accountPage() {
    const list = accounts.map(a =>
      '<div class="row inset"><span class="s-icon">'+icon('radio-tower')+'</span><div class="summary long">'+
      '<strong>'+esc(a.name)+'</strong><div class="quiet long">'+esc(a.remote_id)+'</div></div>'+tag(a.channel)+'</div>'
    ).join('') || '<div class="empty-flow"><span class="s-icon">'+icon('radio-tower')+'</span><strong>暂无渠道账号</strong>'+
      '<p>'+(admin ? '登记网关中的账号标识后，可在创建任务时选择该账号。':'请联系管理员登记可用的渠道账号。')+'</p></div>'
    const add = admin ? card(headline('circle-plus','登记渠道账号')+
      form('account',field('渠道','channel','<select name="channel" required>'+channels.map(c=>'<option>'+esc(c)+'</option>').join('')+'</select>')+
        field('显示名称','name',input('name',80,'例如，成都旗舰店'))+
        field('远端标识','remote_id',input('remote_id',160,'网关中的账号别名，如 store-01','','autocomplete="off"'))+
        '<p class="hint">同一渠道的标识不可重复。请勿输入密码、令牌或应用密钥。登记前请核准标识与账号对应关系。</p>'+
        submit('plus','登记账号'))) : ''
    return '<div class="workspace">'+card('<div class="row between">'+headline('layers','渠道账号')+tag(accounts.length+' 个账号','gray')+'</div>'+
      notice(config.gateway ? '已填写网关配置。登记账号后仍须由网关完成平台授权与实际投递。' :
        '尚未配置交付网关。可以先登记账号，提交审核后由管理员转为人工处理。', !config.gateway)+
      list+(accounts.length ? '<div class="row">'+jump('publish','安排发布','send')+jump('campaign','客户触达','messages-square')+'</div>':''))+
      wrap(add+card(headline('plug','接入渠道')+'<p class="hint">数字人、短信、外呼、发布和消息接收需要对应的外部服务及账号权限。交付网关会根据远端标识选择账号。</p>'+
        '<button type="button" class="s-link" data-setting="services">查看服务配置 '+icon('chevron-right')+'</button>'))+'</div>'
  }

  function services() {
    const items = [
      ['model','sparkles','语言模型','AI_BASE_URL · AI_MODEL · AI_API_KEY',
       '当前显示 '+model+'。可使用随附模型或兼容 OpenAI 的服务。配置远程服务后，生成请求会将输入及相关资料片段提交给该服务。'],
      ['kf','messages-square','微信客服','WECOM_CORP_ID · WECOM_KF_ENABLED · WECOM_KF_SECRET · WECOM_KF_TOKEN · WECOM_KF_AES_KEY','需要微信客服权限和可用的 HTTPS 回调地址。'],
      ['contacts','contact-round','企微客户联系','WECOM_CORP_ID · WECOM_CONTACT_SECRET','需要单独授予客户联系的读取权限，成员可见范围由企业配置。'],
      ['amap','map-pin','高德地图','AMAP_KEY','需要具备地点搜索权限的高德 Web 服务密钥和相应额度。'],
      ['company','building-2','企业查询','COMPANY_SEARCH_URL · COMPANY_SEARCH_TOKEN','连接企业授权的数据适配服务，按地区和关键词查询。'],
      ['social','messages-square','授权社媒','SOCIAL_SEARCH_URL · SOCIAL_SEARCH_TOKEN','连接已授权的社媒数据服务。未接入时可手动导入评论。'],
      ['gateway','send','交付网关','DELIVERY_URL · FLOW_WEBHOOK_SECRET','账号发布、客户触达及数字人任务共用网关。启用轮询后，已批准的任务到期提交。'],
      ['incoming','inbox','网关回执','FLOW_WEBHOOK_SECRET','回调路径为 /api/webhook。使用至少 32 字符的独立共享密钥，对状态、回复、通话记录和退订事件验签。']
    ]
    return wrap('<div class="row">'+jump('wecom','进入微信客服','messages-square')+(admin?jump('contacts','同步企微客户','contact-round')+jump('ops','运行与备份','activity'):'')+'</div><div class="row between"><p class="hint">配置状态取自工作台服务。平台授权、额度和实际可用性需另行验证。</p>'+
      '<button type="button" class="btn sm" data-reload>'+icon('refresh-cw')+'刷新状态</button></div>'+
      '<div class="grid2" style="align-items:stretch">'+items.map(([key,ic,label,vars,notes]) =>
        card('<div class="row between">'+headline(ic,label)+tag(config[key]?'已配置':key==='model'?'本地规则':'未配置', config[key]?'':'gray')+'</div>'+
          '<p class="hint long">'+esc(notes)+'</p>'+
          (admin ? '<div class="inset quiet path-text">'+esc(vars)+'</div>':''))
      ).join('')+'</div>'+notice(admin ? '在服务端项目目录的 .env 文件或进程环境中填写配置，重启后刷新本页。网关协议及回执示例见《渠道对接.md》。' :
        '如需开通服务，请联系本空间管理员。'))
  }

  function profile() {
    return '<div class="workspace">'+card(headline('lock-keyhole','修改个人密码')+
      form('password','<input type="hidden" name="username" value="'+esc(user.name)+'" autocomplete="username">'+
        password('当前密码','old')+passFields+
        notice('修改成功后，本账号的所有登录都会失效。请使用新密码重新登录。')+
        submit('check','修改密码')))+card(headline('contact-round','我的账号')+
      '<div class="row"><span class="avatar">'+esc([...user.name][0])+'</span><strong class="long">'+esc(user.name)+'</strong>'+tag(role(user))+'</div>'+
      '<p class="hint long">所属空间 · '+esc(org)+'</p>')+'</div>'
  }

  function audit() {
    return card('<div class="row between">'+headline('history','操作日志')+
      '<button type="button" class="btn sm" data-reload>'+icon('refresh-cw')+'刷新日志</button></div>'+
      '<p class="hint">最近 150 条记录，按发生时间倒序排列。时间按当前设备所在时区显示。</p>'+
      '<input type="search" aria-label="搜索操作日志" placeholder="搜索执行人、操作或对象">'+
      '<div data-events aria-live="polite" class="long">正在读取日志…</div>')
  }
  async function loadAudit() {
    if (!admin) return
    const out = select('[data-events]'), filter = select('input[type=search]')
    try {
      const records = await api('/audit')
      if (!out.isConnected) return
      function show() {
        const keyword = filter.value.toLowerCase().trim()
        const matches = records.filter(r => (r.actor+' '+r.action+' '+r.entity).toLowerCase().includes(keyword))
        out.innerHTML = matches.map(r => '<div class="t-row" style="flex-wrap:wrap"><div class="summary" style="min-width:130px">'+
          '<strong>'+esc(r.action)+'</strong><div class="quiet long">'+esc(r.actor)+' · '+esc(r.entity)+'</div></div>'+
          '<time class="quiet">'+esc(format(r.created))+'</time></div>').join('') ||
          '<p class="empty-flow">'+(records.length?'没有匹配的记录。':'暂无操作记录。')+'</p>'
      }
      filter.oninput = show
      show()
    } catch (e) {
      out.className = 'form-error'
      out.textContent = e.message
    }
  }

  function draw(tab) {
    if (busy) return
    active = tab
    changed = false
    const page = {general, team, accounts:accountPage, profile, services, audit}
    root.innerHTML = wrap('<nav class="tabs-flow" aria-label="空间设置">'+tabs.map(([id,label]) =>
      '<button type="button" data-setting="'+id+'" class="'+(tab === id ? 'on':'')+'" aria-pressed="'+(tab===id)+'">'+label+'</button>'
    ).join('')+'</nav>'+page[tab]())
    root.querySelectorAll('[data-setting]').forEach(button => button.onclick = () => {
      const next = button.dataset.setting
      if (busy || next === active || !tabs.some(([key])=>key === next)) return
      if (!changed || confirm('当前修改还未保存，确定切换页面？')) draw(next)
    })
    const reload = select('[data-reload]')
    if (reload) reload.onclick = () => run(reload, () => refresh())
    if (admin) {
      bind('org', data => saved('/settings', data, '组织和销售助手设置已更新','PUT'))
      bind('account', data => saved('/accounts', data, '渠道账号已登记'))
      bind('new-member', data => {
        const payload = {name:data.name.trim(), role:data.role, password:readPass(data)}
        if (data.role === 'admin' && !confirm('该成员将拥有全部客户、团队管理和渠道审批权限。确认创建管理员？')) return
        return saved('/users',payload,'团队成员已添加')
      })
      root.querySelectorAll('[data-reset]').forEach(button => button.onclick = () => memberForm(Number(button.dataset.reset)))
      root.querySelectorAll('[data-toggle]').forEach(button => button.onclick = () => {
        const m = users.find(member => member.id === Number(button.dataset.toggle))
        if (!m || m.id === user.id || busy) return
        const message = m.active ? '停用“'+m.name+'”将结束该成员的登录，并取消由其创建的待审核、排队或待人工处理的渠道任务。已分配的客户请另行交接。' :
          '重新启用“'+m.name+'”后，该成员可使用原有权限登录。'
        if (!confirm(message+(changed ? '\n未保存的输入将丢失。':'')+'\n确认继续？')) return
        run(button, () => saved('/users/'+m.id, {active:!m.active}, m.active?'成员已停用':'成员已启用','PUT'))
      })
      if (tab === 'audit') loadAudit()
    }
    bind('password', data => saved('/users/'+user.id, {old:data.old, password:readPass(data)}, '密码已修改，请重新登录。', 'PUT'))
    icons()
  }
  draw(active)
}
