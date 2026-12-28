// Stable page ids keep old bookmarks and cross-module actions working.
const groups=[
 ['内容创作','sparkles',['create','remix','avatars','writing','video','projects']],
 ['策划与素材','calendar-days',['planner','benchmark','assets','knowledge','documents','geo']],
 ['作品与发布','send',['works','publish','publishing','library','queue']],
 ['获客与销售','users-round',['prospect','acquire','leads','tasks','nurture','campaign']],
 ['客户接待','messages-square',['inbox','wecom','contacts']],
 ['企业服务','briefcase-business',['hr','legal','services']],
 ['系统管理','settings-2',['settings','ops']]
]
export function extendPages(pages){
 for(const [id,name,icon,desc] of [
  ['create','一键智能成片','sparkles','选素材，告诉 AI 想说什么，确认分镜后自动剪辑。'],
  ['remix','AI 智能混剪','shuffle','组合真实画面，批量生成不同版本，逐镜调整。'],
  ['assets','智能素材库','folder-open','统一管理可复用的媒体、品牌、文案与模板。'],
  ['works','作品管理','gallery-horizontal-end','查看成片、修改镜头，安排四个平台的账号与发布。'],
  ['planner','营销策划与日历','calendar-days','从业务目标到 30 天选题、制作和发布安排。'],
  ['benchmark','爆款与对标分析','scan-search','从获授权的作品和账号样本提炼思路，制作自己的原创内容。'],
  ['writing','脚本与文案','feather','生成短视频脚本、营销问答和私域活动文稿。']
 ])pages[id]={id,name,icon,desc,since:8}
 Object.assign(pages.prospect,{name:'一句话找客户',desc:'制定获客方案，按行业找企业，跟踪关键词、社媒评论、对标账号、指定视频、粉丝和自有账号咨询。'})
 Object.assign(pages.acquire,{name:'地图与线索导入',desc:'查找附近商家，整理评论、Excel 表格与广告线索。'})
 Object.assign(pages.leads,{name:'统一线索池',desc:'客户管理与公海分配，查看意向评分、跟进记录和联系授权。'})
 Object.assign(pages.inbox,{name:'AI 销售与客服',desc:'配置销售员工和知识库，模拟客户咨询，处理官网对话与转人工。'})
 for(const [group,,ids] of groups)for(const id of ids)pages[id].group=group
}
export function menu(pages,navItem,icon,esc,user){
 const pref='jw.menu.'+user.id
 let pinned=[]
 try{pinned=JSON.parse(localStorage.getItem(pref)||'[]').filter(id=>pages[id]&&navItem(id)).slice(0,5)}catch{}
 const sections=groups.map(([group,ic,ids],i)=>{
  const children=ids.map(id=>navItem(id)).join('')
  return children?'<details data-group="'+i+'" class="jw-group" '+(i===0?'open':'')+'><summary>'+icon(ic)+'<span>'+group+'</span>'+icon('chevron-down')+'</summary><div>'+children+'</div></details>':''
 }).join('')
 const html=navItem('home')+'<div class="jw-find">'+icon('search')+'<input aria-label="搜索功能" placeholder="查找功能…" autocomplete="off"></div><div class="jw-shortcuts"></div><div class="jw-groups">'+sections+'</div><p class="quiet jw-miss" hidden>没有找到相关功能</p>'
 function mount(el){
  const input=el.querySelector('.jw-find input'),short=el.querySelector('.jw-shortcuts')
  const sets=[...el.querySelectorAll('.jw-group')]
  let previous=[]
  function draw(){
   short.innerHTML=pinned.length?'<div class="quiet">常用</div>'+pinned.map(id=>'<button class="jw-pin" data-jump="'+id+'">'+icon(pages[id].icon)+esc(pages[id].name)+'</button>').join(''):''
   el.querySelectorAll('.jw-star').forEach(b=>{
    const selected=pinned.includes(b.dataset.pin)
    b.setAttribute('aria-pressed',String(selected))
    b.title=(selected?'从常用移除':'固定到常用')+' · '+pages[b.dataset.pin].name
    b.setAttribute('aria-label',b.title)
   })
  }
  for(const d of sets){
   for(const b of d.querySelectorAll('.nav-item')){
    const wrap=document.createElement('div')
    wrap.className='jw-nav-line'
    b.before(wrap);wrap.append(b)
    wrap.insertAdjacentHTML('beforeend','<button type="button" class="jw-star" data-pin="'+b.dataset.jump+'">'+icon('star')+'</button>')
   }
   d.addEventListener('toggle',()=>{
    if(d.open&&!input.value.trim())for(const other of sets)if(other!==d)other.open=false
   })
  }
  el.addEventListener('click',e=>{
   const b=e.target.closest('[data-pin]')
   if(!b)return
   const id=b.dataset.pin
   pinned=pinned.includes(id)?pinned.filter(i=>i!==id):[id,...pinned].slice(0,5)
   try{localStorage.setItem(pref,JSON.stringify(pinned))}catch{}
   draw();window.lucide.createIcons()
  })
  function search(){
   const term=input.value.trim().toLowerCase()
   if(term&&!previous.length)previous=sets.map(d=>d.open)
   short.hidden=!!term
   let hits=0
   sets.forEach((d,i)=>{
    let n=0
    for(const line of d.querySelectorAll('.jw-nav-line')){
     const page=pages[line.querySelector('.nav-item').dataset.jump]
     line.hidden=!!term&&!(page.name+page.group+page.desc).toLowerCase().includes(term)
     if(!line.hidden)n++
    }
    hits+=n;d.hidden=n===0;d.open=term?n>0:!!previous[i]
   })
   el.querySelector('.jw-miss').hidden=!!hits
   if(!term)previous=[]
  }
  input.oninput=search
  input.onkeydown=e=>{if(e.key==='Enter'&&input.value.trim())el.querySelector('.jw-nav-line:not([hidden]) .nav-item')?.click()}
  draw()
  const select=page=>{
   if(input.value){input.value='';search()}
   const current=el.querySelector('.nav-item[data-jump="'+page+'"]')?.closest('details')
   if(current)for(const d of sets)d.open=d===current
   for(const b of el.querySelectorAll('.jw-pin'))b.classList.toggle('on',b.dataset.jump===page)
  }
  el.__jwSelect=select
  select('home')
 }
 return {html,mount}
}
export async function creative(root,ctx){
 const id=ctx.mode
 if(['planner','benchmark'].includes(id)){
  if(!document.querySelector('[data-planner-style]')){
   const l=document.createElement('link')
   l.rel='stylesheet';l.href='/static/planner.css';l.dataset.plannerStyle='1';document.head.append(l)
  }
  const mod=await import('./planner.js')
  if(root.isConnected)return mod[id](root,ctx)
 }else{
  const mod=await import('./creative.js')
  if(root.isConnected)return mod[id](root,ctx)
 }
}
