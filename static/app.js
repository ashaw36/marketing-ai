import {mountAcquire} from './acquire.js'
import {mountVideo} from './video.js'
import {addFeatures,renderFeature} from './features.js'
import {extendPages,menu,creative} from './creative_nav.js'
import {queue} from './queue.js'
import {wecom} from './wecom.js'
import {inbox} from './inbox.js'
import {mountKnowledge} from './knowledge.js'
import {mountLeads,mountTasks} from './crm.js'
import {settings} from './settings.js'
import {distribution} from './distribution.js'
import {writing,library} from './work.js'
const $=s=>document.querySelector(s)
const shell=$('#app')
let state={},dispose,active
const nav=[
 ['概览',['home','工作台','layout-dashboard','查看团队进度，安排今天的营销工作']],
 ['内容营销',['create','AI 内容创作','feather','生成短视频脚本、原创选题和品牌问答'],['video','视频工作室','clapperboard','用图片、视频和口播制作竖屏成片'],['queue','生成任务','list-checks','查看后台进度，重新尝试中断的创作'],['library','我的文稿','files','管理自己保存的文案与工作记录'],['publish','矩阵发布','send','选择渠道、安排时间，跟踪发布回执']],
 ['客户与销售',['acquire','精准获客','scan-search','查找目标商家，整理咨询评论和客户表格'],['leads','客户管理','contact-round','管理线索、客户沟通和销售跟进'],['inbox','在线客服','headset','接待官网访客，在需要时转给销售人员'],['wecom','微信客服','messages-square','接待微信咨询，核对客户身份和回复状态'],['tasks','销售任务','list-checks','安排下一次跟进并跟踪完成情况'],['campaign','私域与外呼','messages-square','面向已授权客户安排沟通、短信和外呼']],
 ['企业服务',['knowledge','企业知识库','book-open-text','维护团队资料，通过引用核对回答'],['hr','招聘助手','user-round-search','整理岗位需求、简历证据与面试提纲'],['legal','合同助手','scale','定位合同风险，准备协商和复核材料']],
 ['管理',['ops','运行与备份','activity','检查队列、运行告警与数据备份'],['contacts','企微客户联系','contact-round','同步已授权企业成员的外部联系人'],['settings','空间设置','settings-2','管理成员、销售助手和外部服务']]
]
addFeatures(nav)
const pages=Object.fromEntries(nav.flatMap(([group,...items])=>items.map(([id,name,icon,desc,since])=>[id,{id,name,icon,desc,since,group}])))
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))
const icon=n=>'<i aria-hidden="true" data-lucide="'+n+'"></i>'
const icons=()=>window.lucide.createIcons()
const fmt=unix=>new Date(unix*1000).toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false})
const word='<div class="wordmark"><img src="/static/mark.svg" alt="">见微 <b>AI</b></div>'
const field=(label,name,html)=>'<label class="field">'+label+(html||'<input name="'+name+'" required>')+'</label>'
function toast(m,kind=''){
 const box=document.createElement('div');box.className='notice '+kind;box.textContent=m
 const dialog=[...document.querySelectorAll('dialog[open]')].at(-1)
 if(dialog){box.style.cssText='position:sticky;bottom:10px;margin:8px auto;z-index:50;pointer-events:none';dialog.append(box)}
 else $('#notices').append(box);setTimeout(()=>box.remove(),kind==='error'?6000:3400)
}
async function api(path,{method='GET',body,signal}={}){
 const init={method,headers:{'X-Flow':'1'},signal,cache:'no-store'}
 if(method!=='GET'){
  if(body instanceof FormData)init.body=body
  else{init.headers['Content-Type']='application/json';init.body=JSON.stringify(body??{})}
 }
 let r
 try{r=await fetch('/api'+path,init)}catch(e){throw new Error('无法连接工作台，请检查本地服务是否正在运行')}
 const res=await r.json().catch(()=>({detail:'服务返回异常，请稍后重试'}))
 if(r.status===401&&path!=='/login'&&state.user){state.user=null;location.reload()}
 if(!r.ok)throw new Error(res.detail||'操作失败')
 return res
}
function landscape(compact=false){
 let lines=''
 const h=compact?220:790
 for(let j=0;j<86;j++){
  let s=j/85,d=''
  for(let i=0;i<=86;i++){
   const x=i*9,y=(compact?121:595)+(s-.5)*(compact?125:230)+Math.sin(x/125+s*2.3)*(compact?44:72)+Math.sin(x/64-s*1.9)*(compact?22:36)+Math.sin(x/239+s*6)*(compact?20:68)
   d+=(i?' L':'M')+x+' '+y.toFixed(1)
  }
  lines+='<path d="'+d+'" stroke="url(#wave)" stroke-width="'+(.55+s*.8)+'" opacity="'+(.19+.66*Math.sin(3*s))+'"/>'
 }
 return '<svg class="landscape" viewBox="0 0 750 '+h+'" preserveAspectRatio="none" fill="none" aria-hidden="true"><defs><linearGradient id="wave"><stop stop-color="#69bdac"/><stop offset=".42" stop-color="#6ad8bc"/><stop offset="1" stop-color="#d8ff76"/></linearGradient><radialGradient id="glow"><stop stop-color="#7ae794" stop-opacity=".22"/><stop offset="1" stop-color="#3be29d" stop-opacity="0"/></radialGradient></defs><ellipse cx="590" cy="'+(h*.57)+'" rx="430" ry="'+(h*.75)+'" fill="url(#glow)"/>'+lines+'</svg>'
}
function auth(){
 const setup=state.setup
 shell.innerHTML='<div class="access"><section class="access-left">'+landscape()+word+'<div class="intro"><h1>让每一次咨询，<br>都有下一步。</h1><p>从一条内容、一个意向，到一次有准备的跟进。</p></div></section><section class="access-right"><div class="access-form">'+word+
 '<h2>'+(setup?(state.preview?'创建独立验收空间':'创建你的营销空间'):(state.preview?'登录验收空间':'欢迎回来'))+'</h2><p class="muted" style="margin-top:9px">'+(setup?'首个账号将成为管理员，稍后可添加团队成员。':esc(state.org)+' · 登录工作台')+'</p><form class="stack">'+
 (setup?field('企业或团队名称','org','<input name="org" autocomplete="organization" maxlength="60" required placeholder="输入企业简称">'):'')+
 field(setup?'管理员账号':'账号','name','<input name="name" maxlength="32" autocomplete="username" required placeholder="输入账号名称">')+
 field('密码','password','<input type="password" name="password" autocomplete="'+(setup?'new-password':'current-password')+'" minlength="10" maxlength="128" required placeholder="'+(setup?'至少 10 位，请妥善保管':'输入密码')+'">')+
 (state.require_code?field('初始化码','code'):'')+
 '<div class="form-error" hidden></div><button class="btn primary">'+(setup?'创建并进入工作台':'进入工作台')+icon('arrow-right')+'</button></form><div class="access-foot">'+icon('shield-check')+'数据保存在本服务，外部渠道需单独接入</div></div></section></div>'
 icons()
 $('.access form').onsubmit=async e=>{
  e.preventDefault();let f=e.currentTarget,el=f.querySelector('button'),msg=f.querySelector('.form-error')
  el.disabled=true
  try{await api(setup?'/setup':'/login',{method:'POST',body:Object.fromEntries(new FormData(f))});await start()}
  catch(err){msg.hidden=false;msg.textContent=err.message;el.disabled=false}
 }
}
extendPages(pages)
function navItem(id){
 if(!pages[id])return ''
 if((pages[id]?.since||0)>(state.release||2))return ''
 if(['contacts','ops','services'].includes(id)&&state.user.role!=='admin')return ''
 const item=pages[id]
 return '<button class="nav-item" data-jump="'+id+'">'+icon(item.icon)+item.name+'</button>'
}
function drawShell(){
 document.body.classList.remove('show-nav')
 const catalogue=menu(pages,navItem,icon,esc,state.user)
 shell.innerHTML='<aside class="shell-nav"><div class="side-brand">'+word+'</div><div class="org row" style="flex-wrap:nowrap">'+icon('building-2')+'<span title="'+esc(state.org)+'">'+esc(state.org)+'</span></div><nav>' +catalogue.html+
 '</nav><div class="profile"><div class="person"><div class="avatar">'+esc([...state.user.name][0])+'</div><div style="min-width:0"><strong>'+esc(state.user.name)+'</strong><div class="muted">'+(state.user.role==='admin'?'管理员':'销售成员')+'</div></div><button class="flat push" id="exit" title="退出登录" aria-label="退出登录">'+icon('log-out')+'</button></div></div></aside>'+
 '<button class="dimmer" aria-label="关闭导航"></button><main class="app-main"><header class="topbar"><button class="flat menu-toggle" aria-label="打开导航">'+icon('menu')+'</button><div class="crumb"></div><div class="model-pill push"><span class="dot"></span>'+esc((state.preview?'验收环境 · ':'')+state.model)+'</div><button class="flat" data-jump="tasks" title="销售任务">'+icon('calendar-check-2')+'<span class="hide-m">任务</span></button></header><div class="main-wrap"><div class="heading"></div><div id="page"></div></div></main>'
 $('#exit').onclick=async()=>{await api('/logout',{method:'POST'});location.replace('/')}
 $('.menu-toggle').onclick=()=>document.body.classList.add('show-nav')
 $('.dimmer').onclick=()=>document.body.classList.remove('show-nav')
 shell.onclick=e=>{const el=e.target.closest('[data-jump]');if(el)go(el.dataset.jump,el.dataset.arg?JSON.parse(el.dataset.arg):{})}
 catalogue.mount(shell.querySelector('.shell-nav nav'))
icons()
}
function jump(page,label,ic,arg,cls='btn'){
 return '<button class="'+cls+'" data-jump="'+page+'" data-arg="'+esc(JSON.stringify(arg||{}))+'">'+(ic?icon(ic):'')+label+'</button>'
}
const btn=(id,text)=>jump(id,text+' '+icon('chevron-right'),null,null,'s-link')
function view(page,params={}){
 if(dispose instanceof Function)dispose()
 dispose=null;active=page
 const info=pages[page]
 document.body.classList.remove('show-nav')
 document.title=info.name+' · 见微'
 document.querySelectorAll('.nav-item').forEach(n=>n.classList.toggle('on',n.dataset.jump===page))
 document.querySelector('.shell-nav nav')?.__jwSelect?.(page)
 $('.crumb').innerHTML='<span>'+info.group+'</span><i>/</i><strong>'+info.name+'</strong>'
 const today=new Date()
 $('.heading').innerHTML='<div><h1>'+info.name+'</h1><p>'+info.desc+'</p></div>'+(page==='home'?'<div class="row hint">'+icon('calendar-days')+today.toLocaleDateString('zh-CN',{year:'numeric',month:'long',day:'numeric',weekday:'long'})+'</div>':'')
 const root=document.createElement('div')
 $('#page').replaceChildren(root)
 root.innerHTML='<div class="initial">加载中…</div>'
 window.scrollTo(0,0)
 const handler={home,queue,library,publish:distribution,campaign:distribution,settings,inbox,wecom,ops:async(root,ctx)=>(await import('./ops.js')).ops(root,ctx),contacts:async(root,ctx)=>(await import('./contacts.js')).contacts(root,ctx),video:mountVideo,acquire:mountAcquire,knowledge:mountKnowledge,hr:mountKnowledge,legal:mountKnowledge,leads:mountLeads,tasks:mountTasks,create:creative,remix:creative,assets:creative,works:creative,planner:creative,benchmark:creative,writing:async(root,ctx)=>(await import('./creative.js')).writingPage(root,ctx)}[page]||renderFeature
 const options={...state,mode:page,params,api,go,toast,title:params.title,script:params.script,refresh,icon,esc,icons,fmt,jump,field}
 root.addEventListener('click',async e=>{
  const b=e.target.closest('[data-growth-id],[data-growth-lead],[data-growth-list],[data-growth-batch]')
  if(!b||b.disabled)return
  e.preventDefault()
  b.disabled=true
  try{const growth=await import('./growth.js');if(root.isConnected)await growth.openGrowth(root,b.dataset,options)}
  catch(err){toast(err.message,'error')}
  finally{b.disabled=false}
 },true)
 const showErr=e=>{if(root.isConnected){root.innerHTML='<div class="card empty-flow">'+esc(e.message)+jump(page,'重新加载','refresh-cw')+'</div>';icons()}}
 try{
  let result=handler(root,options)
  if(result instanceof Function)dispose=result
  if(result?.then)result.then(cleanup=>{if(typeof cleanup==='function'){if(root.isConnected)dispose=cleanup;else cleanup()}icons()}).catch(showErr)
  if(page==='home'){
   const timer=setInterval(()=>{if(root.isConnected&&!document.hidden)home(root).then(icons).catch(()=>{})},60000)
   dispose=()=>clearInterval(timer)
  }
  icons()
 }catch(e){console.error(e);showErr(e)}
}
function go(page,params={}){
 if(!pages[page])page='home'
 if(location.hash!=='#'+page)history.pushState({},'', '#'+page)
 view(page,params)
}
async function refresh(p=active,params={}){
 state=await api('/session')
 if(!state.user)return auth()
 drawShell();go(p,params)
}
async function start(){await refresh(location.hash.slice(1)||'home')}
window.addEventListener('popstate',()=>{if(state.user)view(pages[location.hash.slice(1)]?location.hash.slice(1):'home')})
window.addEventListener('keydown',e=>{if(e.key==='Escape')document.body.classList.remove('show-nav')})
async function home(root){
 const r=await api('/overview')
 const h=new Date().getHours()
 const greeting=h<6?'夜深了':h<12?'早上好':h<18?'下午好':'晚上好'
 const copy=r.total?'今天有 '+r.todo+' 项任务待完成，'+r.hot+' 条高意向线索值得关注。':'从一段产品介绍开始，写脚本、做视频，或导入第一批客户。'
 const kpis=[['客户线索',r.total,'近 7 天新增 '+r.chart.reduce((a,b)=>a+b,0),'users-round','','leads'],['高意向客户',r.hot,'意向分 70 分及以上','flame','sun','leads',{high:true}],['待办任务',r.todo,'查看跟进安排','calendar-clock','purple','tasks'],['我的内容',r.drafts+r.videos,r.drafts+' 份文稿 · '+r.videos+' 条成片','files','cyan','library']]
 const max=Math.max(4,Math.ceil(Math.max(...r.chart)/4)*4)
 const chart=r.chart.map((v,i)=>{
  const d=new Date();d.setDate(d.getDate()+i-6)
  return '<div class="bar"><b>'+(v||'')+'</b><em style="height:'+v/max*76+'%"></em><span>'+(i===6?'今天':(d.getMonth()+1)+'/'+d.getDate())+'</span></div>'
 }).join('')
 const intro=[['knowledge','建立企业知识库','录入产品、报价和常见问题','book-open-text',r.docs],['create','完成第一份文稿','从产品描述生成一条短视频脚本','feather',r.drafts],['acquire','导入第一批线索','粘贴客户评论或上传现有表格','scan-search',r.total]]
 root.innerHTML='<div class="stack"><section class="hero">'+landscape(true)+'<h2>'+greeting+'，'+esc(state.user.name)+'</h2><p>'+copy+'</p><div class="quick">'+jump('create','创作内容','sparkles')+jump('acquire','查找线索','scan-search')+jump('leads','新增客户','user-round-plus',{create:true})+jump('tasks','安排跟进','calendar-plus',{create:true})+'</div></section>'+
 (state.preview?'<section class="card pad stack"><div class="row between"><h3>v'+esc(state.version)+' 集中验收</h3><span class="tag">独立数据 · 外部投递已关闭</span></div><p class="hint">建议先在一句话找客户里载入示例，再到客户运营检查跟进计划。这里使用本地规则，正式业务请打开 8765 端口。</p><div class="row">'+['prospect','projects','publishing','nurture','avatars','documents','services','geo'].filter(id=>id!=='services'||state.user.role==='admin').map(id=>btn(id,pages[id].name)).join('')+'</div></section>':'')+
 '<section class="grid4 tiles">'+kpis.map(([label,n,small,ic,style,page,p])=>'<button style="text-align:left" class="card kpi" data-jump="'+page+'" data-arg="'+esc(JSON.stringify(p||{}))+'"><label style="cursor:pointer">'+label+'</label><span class="s-icon '+style+'">'+icon(ic)+'</span><div class="big-number">'+n+'</div><div class="hint">'+small+'</div></button>').join('')+'</section>'+
 '<section class="workspace" style="align-items:stretch"><div class="card pad stack"><div class="row between"><h3>线索趋势</h3><div class="row muted"><span class="dot"></span>近 7 天新增</div></div><div class="chart">'+[0,1,2,3,4].map(i=>'<i class="muted" style="bottom:'+(22+33*i)+'px"><span>'+i*max/4+'</span></i>').join('')+chart+'</div><div class="growth-cycle">'+state.stages.map((s,i)=>'<div class="quiet">'+s+'<b>'+r.stages[i]+'</b></div>').join(icon('chevron-right'))+'</div></div>'+
 '<div class="card pad"><div class="row between" style="margin-bottom:12px"><h3>'+(r.tasks.length?'近期跟进':'工作清单')+'</h3>'+btn('tasks','全部任务')+'</div>'+
 (r.tasks.length?r.tasks.slice(0,4).map(t=>'<button class="quick-task" data-jump="'+(t.lead?'leads':'tasks')+'" data-arg="'+esc(JSON.stringify({id:t.lead}))+'"><span class="todo-circle"></span><div class="summary"><strong>'+esc(t.title)+'</strong><p class="quiet '+(t.due*1000<Date.now()?'danger':'')+'">'+fmt(t.due)+'</p></div>'+icon('chevron-right')+'</button>').join(''):
 intro.map(([p,t,s,ic,done])=>'<button class="quick-task" data-jump="'+p+'"><div class="s-icon">'+icon(done?'check-check':ic)+'</div><div class="summary"><strong>'+t+'</strong><p class="quiet">'+(done?'已完成':s)+'</p></div>'+icon('chevron-right')+'</button>').join(''))+
 '<div class="row between inset" style="margin-top:13px"><span class="hint">'+r.pending+' 项渠道任务待审核</span>'+btn('publish','发布队列')+'</div></div></section>'+
 '<section class="card pad"><div class="row between"><h3>官网接待 <span class="quiet">近 7 天</span></h3>'+btn('inbox','查看会话')+'</div><div class="grid4" style="margin-top:14px">'+
 [['新建会话',r.chats.n],['已人工回复',r.chats.handled],['5 分钟内人工首回',r.chats.fast],['人工回复率',r.chats.n?Math.round(100*r.chats.handled/r.chats.n)+'%':'—']].map(([n,v])=>'<div><div class="quiet">'+n+'</div><h2 style="margin-top:4px">'+v+'</h2></div>').join('')+'</div></section>'+
 '<section class="card pad"><div class="row between"><h3>近期客户</h3>'+btn('leads','客户管理')+'</div>'+
 (r.recent.map(t=>'<button class="t-row" data-jump="leads" data-arg="'+esc(JSON.stringify({id:t.id}))+'"><div class="summary"><strong>'+esc(t.company||t.name||t.channel_id||t.note.slice(0,20)||t.phone)+'</strong></div><span class="quiet hide-m">'+esc(t.source)+'</span><span class="tag gray">'+t.stage+'</span><span class="tag '+(t.score>=70?'gold':'')+'">'+t.score+' 分</span><span class="quiet hide-m">'+fmt(t.updated)+'</span></button>').join('')||'<div class="empty-flow">有了第一条线索后，这里会显示最近跟进的客户。'+jump('acquire','导入客户','upload')+'</div>')+'</section></div>'
}
start().catch(e=>{shell.innerHTML='<div class="initial">'+esc(e.message)+'<br><a href="/">重新加载</a></div>'})

