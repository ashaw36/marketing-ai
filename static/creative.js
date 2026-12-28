import {writing,sourceList,openDraft} from './work.js'
import {waitForJob} from './queue.js'
const cap=(value,max)=>String(value??'').slice(0,max)
const clean=value=>String(value??'').trim()
const nodes=(rows,id)=>rows.filter(x=>id===''||String(x.id)===String(id))
const field=(label,id,html)=>'<label class="field">'+label+(html||'<input id="'+id+'">')+'</label>'
async function copy(ctx,text){return ctx.clipboard?.writeText?ctx.clipboard.writeText(text):navigator.clipboard.writeText(text)}
export function writingPage(root,ctx){return writing(root,{...ctx,params:{...ctx.params,kind:ctx.params?.kind||'content'}})}
export function create(root,ctx){
 const loaded=ctx.params.loaded?.result||null
 const loadedText=String(loaded?.text||loaded?.result||'')
 const part=(name)=>{const m=loadedText.match(new RegExp('【'+name+'】\\s*([\\s\\S]*?)(?=【(?:标题|口播|分镜|发布文案)】|$)'));return m?m[1].trim():''}
 let busy=false,stage=loaded||ctx.params.script?'script':'brief',prompt=String(ctx.params.product||ctx.params.prompt||ctx.params.loaded?.prompt||''),title=String(ctx.params.title||part('标题')||''),script=String(ctx.params.script||part('口播')||loadedText),body=String(ctx.params.body??part('发布文案')),kind='content',timer,job=0,fit=360
 let sources=loaded?.sources||ctx.params.sources||[]
 const escape=ctx.esc
 root.innerHTML=`<div class="jw-creative stack">
  <section class="card pad stack"><div class="row between"><div><div class="eyebrow">CONTENT STUDIO · 从业务到发布成片</div><h2>AI 内容创作</h2><p class="hint">先讲清业务与目标，再确认脚本，最后制作成片与安排审核。</p></div><button class="btn" data-nav="planner">内容日历</button></div>
  <div class="jw-steps" role="list"><span data-step="brief" class="on">1 产品和目标</span><i>›</i><span data-step="script">2 脚本确认</span><i>›</i><span data-step="make">3 制作与审核</span></div>
  <div class="jw-grid"><form class="jw-brief card inset stack" id="jw-brief">
   <h3>你想向谁介绍什么？</h3>
   ${field('企业或产品信息','product','<textarea id="jw-product" rows="5" maxlength="5000" required placeholder="说明企业/产品、目标客户、优势与可核验事实">'+escape(prompt)+'</textarea>')}
   <div class="grid2">${field('目标客户','audience','<input id="jw-audience" maxlength="240" placeholder="例如 成都周边咖啡店主">')}${field('希望客户怎么做','action','<input id="jw-action" maxlength="240" placeholder="例如 私信预约试样">')}</div>
   <div class="grid2">${field('目标平台','platform','<select id="jw-platform"><option>抖音</option><option>小红书</option><option>视频号</option><option>快手</option></select>')}${field('内容类型','mode','<select id="jw-mode"><option value="offer">产品介绍</option><option value="education">知识分享</option><option value="story">企业故事</option><option value="faq">客户问答</option></select>')}</div>
   <div data-facts class="jw-facts"></div><p class="hint">AI 只整理你提供的事实。检查价格、承诺和客户授权，不能以平台热度或模型判断代替业务核实。</p>
   <div class="row"><button class="btn primary" type="submit">生成一版脚本建议</button><button type="button" class="btn" data-manual>直接写脚本</button><button type="button" class="flat" data-nav="writing">打开传统创作页</button></div>
  </form><aside class="card pad stack"><h3>已有素材</h3><div class="muted">给脚本做参考或下一步匹配镜头。素材默认留在本机，可在素材库补分类和标签。</div><div data-assets class="jw-pick"></div><button class="btn" data-nav="assets">整理素材库</button></aside></div>
  <section class="card pad stack" data-script></section></section><p class="quiet">制作或发布均需要人审核。系统不会自动向四个平台上传或公开内容。</p></div>`
 const $=s=>root.querySelector(s),all=s=>[...root.querySelectorAll(s)], selected=()=>all('[data-use]:checked').map(x=>Number(x.dataset.use))
 const platform=ctx.params.loaded?.options?.platform||ctx.params.platform
 if([...$('#jw-platform').options].some(option=>option.value===platform))$('#jw-platform').value=platform
 for(const b of all('[data-nav]'))b.onclick=()=>{
  const product=$('#jw-product').value
  if(b.dataset.nav==='writing'){
   const draft=title||script||body?{title,body:script+(body?'\n\n【发布文案】\n'+body:''),sources}:null
   return ctx.go('writing',{prompt:product,platform:$('#jw-platform').value,draft})
  }
  ctx.go(b.dataset.nav,{product,title,script,assets:selected()})
 }
 async function loadAssets(){
  try{let data=await ctx.api('/remix');let rows=data.assets.filter(x=>x.kind!=='audio').slice(0,12)
   $('[data-assets]').innerHTML=rows.length?rows.map(a=>'<label class="jw-asset"><input data-use="'+Number(a.id)+'" type="checkbox" '+(ctx.params.assets?.includes(a.id)?'checked':'')+'><span>'+ (a.kind==='image'?'图片':a.kind==='video'?'视频':'音频') +' · '+escape(a.name)+'<small>'+(a.analysis?.category||'待分类')+(a.analysis?.quality!=null?' · 质量 '+a.analysis.quality:' · 可分析场景与旁白')+'</small></span></label>').join(''):'<p class="hint">还没有媒体素材。先进入素材库上传你有权使用的图片或视频。</p>'
  }catch{$('[data-assets]').innerHTML='<p class="hint">素材列表暂不可用，可先继续写稿。</p>'}
 }
 function busyState(on){busy=on;const b=$('#jw-brief [type=submit]');b.disabled=on;b.textContent=on?'正在生成…':'生成一版脚本建议'}
 function output(){
  const s=$('[data-script]'); all('[data-step]').forEach(x=>x.classList.toggle('on',x.dataset.step===stage))
  if(stage==='brief'){s.innerHTML='';return}
  s.innerHTML='<div class="row between"><div><span class="eyebrow">'+(stage==='script'?'SCRIPT REVIEW':'PRODUCTION')+'</span><h3> '+(stage==='script'?'检查并编辑口播脚本':'脚本已确认，下一步制作成片')+'</h3></div><span class="tag">'+escape(clean($('#jw-platform').value))+'</span></div>'+field('内容标题','jw-title','<input id="jw-title" maxlength="100" value="'+escape(title)+'">')+field('完整脚本（可编辑）','jw-script','<textarea id="jw-script" rows="12" maxlength="6000">'+escape(script)+'</textarea>')+field('发布文案（可编辑）','jw-body','<textarea id="jw-body" rows="5" maxlength="20000">'+escape(body)+'</textarea>')+'<div class="row"><button class="btn primary" data-confirm>确认脚本</button><button class="btn" data-save>保存到文稿</button><button class="flat" data-back>返回调整需求</button></div><div class="row"><button class="btn" data-remix>根据本稿智能混剪</button><button class="btn" data-avatar>数字人口播</button><button class="btn" data-video>视频工作室</button><button class="btn" data-publish>发布排期</button></div>'+ (stage==='make'?'<p class="notice-box">脚本已确认。选混剪模式并预览素材，再单独提交渲染任务。任何平台发布都需要指定账号并通过人工审核。</p>':'')
  s.insertAdjacentHTML('beforeend',sourceList(sources,escape))
  $('#jw-title').oninput=e=>title=e.target.value;$('#jw-script').oninput=e=>script=e.target.value;$('#jw-body').oninput=e=>body=e.target.value
  $('[data-confirm]').onclick=()=>{if(!clean(title)||!clean(script))return ctx.toast('标题和脚本都需要填写','error');stage='make';output();root.scrollIntoView({block:'start'})}
  $('[data-save]').onclick=async()=>{try{await ctx.api('/drafts',{method:'POST',body:{kind:'content',title,body:script+'\n\n【发布文案】\n'+body}});ctx.toast('已保存至我的文稿')}catch(e){ctx.toast(e.message,'error')}}
  $('[data-back]').onclick=()=>{stage='brief';output()}
  $('[data-remix]').onclick=()=>ctx.go('remix',{title,script,assets:selected(),platform:$('#jw-platform').value})
  $('[data-avatar]').onclick=()=>ctx.go('avatars',{title,script})
  $('[data-video]').onclick=()=>ctx.go('video',{title,script})
  $('[data-publish]').onclick=()=>ctx.go('publish',{title,body,kind:'publish'})
 }
 output();loadAssets()
 $('#jw-brief').onsubmit=async e=>{
  e.preventDefault();if(busy)return
  prompt=clean($('#jw-product').value);if(prompt.length<8)return ctx.toast('请补充产品或企业信息','error')
  const audience=clean($('#jw-audience').value),action=clean($('#jw-action').value),platform=$('#jw-platform').value,mode=$('#jw-mode').value
  const kindName={offer:'产品特色',education:'知识分享',story:'真实企业故事',faq:'客户问题'}[mode]
  const promptFull=['内容类型：'+kindName,'企业或产品事实：'+prompt,audience&&'面向的客户：'+audience,action&&'行动引导：'+action,'目标平台：'+platform,'请使用普通话口语，写一个约30秒的视频标题、口播、镜头和平台文案。每项只写一句/段，标明需要企业素材的镜头。只使用已提供信息，没有提供的数据写待企业确认。不要虚构案例和效果。'].filter(Boolean).join('\n')
  busyState(true)
  try{
   const result=await ctx.api('/generations',{method:'POST',body:{kind:'content',prompt:promptFull,options:{platform,tone:'专业可信',duration:30}}})
   job=result.id;const done=await waitForJob(ctx.api,job)
   sources=done.sources||[]
   title=clean(done.title)||'企业内容创作';script=clean(done.script)||clean(done.spoken_script)||clean(done.text)||clean(done.copy)
   if(done.text&&!done.script){const match=done.text.match(/【口播】\s*([\s\S]*?)(?=\n【|$)/);if(match)script=clean(match[1]);const tm=done.text.match(/【标题】\s*([^\n]+)/);if(tm)title=clean(tm[1]);const pm=done.text.match(/【发布文案】\s*([\s\S]*?)(?=\n【|$)/);if(pm)body=clean(pm[1])}
   if(!script){script=clean(done.text||done.copy);body=script}
   else if(!body)body=script
   if(script.length>6000)script=script.slice(0,6000)
   stage='script';output();root.scrollIntoView({block:'start'});ctx.toast('草稿已生成，请先核对并修改事实。')
  }catch(err){ctx.toast(err.message,'error')}
  finally{busyState(false)}
 }
 $('[data-manual]').onclick=()=>{sources=[];title='';script='';body='';stage='script';output();$('#jw-title').focus()}
 return ()=>clearInterval(timer)
}
export async function assets(root,ctx){
 const m=await import('./remix.js')
 return m.assets(root,{...ctx,params:{...ctx.params,onlyAssets:true}})
}
export async function remix(root,ctx){return (await import('./remix.js')).remix(root,ctx)}
export async function works(root,ctx){
 const escape=ctx.esc
 let [video,project,draft]=await Promise.allSettled([ctx.api('/video'),ctx.api('/projects'),ctx.api('/drafts')])
 const rows=r=>r.status==='fulfilled'?r.value:[]
 const videos=rows(video),projects=rows(project).projects||[],drafts=rows(draft),accounts=ctx.accounts||[]
 root.innerHTML='<div class="stack jw-works"><section class="card pad stack"><div class="row between"><div><div class="eyebrow">WORK LIBRARY</div><h2>作品管理</h2><p class="hint">视频、脚本和待审核发布任务在这里集中打开。</p></div><button class="btn primary" data-nav="create">新建内容</button></div><div class="grid4"><div class="card pad"><b>成片</b><div class="big-number">'+videos.length+'</div></div><div class="card pad"><b>工程</b><div class="big-number">'+projects.length+'</div></div><div class="card pad"><b>文稿</b><div class="big-number">'+drafts.length+'</div></div><div class="card pad"><b>账号</b><div class="big-number">'+accounts.length+'</div></div></div><div class="jw-tabs"><button data-kind="videos" class="on">成片</button><button data-kind="projects">工程</button><button data-kind="drafts">文稿</button><button data-kind="channels">账号</button></div><div data-list></div></section><section class="card pad stack"><h3>发布到四个平台</h3><p class="hint">抖音有已适配的直连上传接口。视频号、小红书、快手由你已获授权的发布服务接入，或在相应平台人工发布。所有发布都要逐账号审核。</p><div class="row"><span class="tag">抖音</span><span class="tag gray">小红书</span><span class="tag gray">视频号</span><span class="tag gray">快手</span><button class="btn" data-nav="publishing">账号管理</button></div></section></div>'
 const list=root.querySelector('[data-list]'), filters=root.querySelectorAll('[data-kind]')
 let tab='videos'
 function draw(){for(const f of filters)f.classList.toggle('on',f.dataset.kind===tab)
  const content=tab==='videos'?videos:tab==='projects'?projects:tab==='drafts'?drafts:accounts
  if(tab==='videos')list.innerHTML=content.length?content.map(v=>'<article class="jw-row"><span class="tag '+(v.status==='done'?'':'gold')+'">'+escape(v.status)+'</span><b>'+escape(v.title||'未命名成片')+'</b><span class="quiet">#'+v.id+'</span>'+ (v.status==='done'?'<a class="btn sm" href="/api/video/'+v.id+'/file" target="_blank">预览 / 下载</a>':'<span>'+escape(v.error||'生成中')+'</span>')+'<button class="btn sm" data-mix="'+v.id+'">继续精修</button>'+ (v.status==='done'?'<button class="btn sm" data-send="'+v.id+'">提交审核</button>':'')+'</article>').join(''):'<div class="empty-flow">还没有成片。先使用内容创作。</div>'
  else if(tab==='projects')list.innerHTML=content.length?content.map(x=>'<article class="jw-row"><b>'+escape(x.title)+'</b><span class="quiet">版本 '+x.version+' · '+x.content.scenes.length+' 镜头</span><button class="btn sm" data-project="'+x.id+'">继续编辑</button><button class="btn sm" data-editmix="'+x.id+'">调整混剪</button></article>').join(''):'<div class="empty-flow">还没有保存的视频工程。</div>'
  else if(tab==='drafts')list.innerHTML=content.length?content.slice(0,60).map(x=>'<article class="jw-row"><b>'+escape(x.title)+'</b><span class="quiet">'+escape(x.kind)+' · '+ctx.fmt(x.created)+'</span><button class="btn sm" data-draft="'+x.id+'">继续创作</button></article>').join(''):'<div class="empty-flow">还没有文稿。</div>'
  else list.innerHTML=content.length?content.map(x=>'<article class="jw-row"><span class="tag">'+escape(x.channel)+'</span><b>'+escape(x.name)+'</b><span class="quiet">'+escape(x.remote_id||'')+'</span></article>').join(''):'<div class="empty-flow">请在空间设置中授权并登记账号。</div>'
  ctx.icons()
 }
 root.onclick=async e=>{const b=e.target.closest('[data-kind]');if(b){tab=b.dataset.kind;draw();return}
  const v=e.target.closest('[data-mix]');if(v){const item=videos.find(x=>x.id===Number(v.dataset.mix));if(item)ctx.go('remix',{title:item.title,script:item.script});return}
  const j=e.target.closest('[data-send]');if(j){let video=Number(j.dataset.send);ctx.go('publish',{kind:'publish',title:videos.find(x=>x.id===video)?.title||'',body:videos.find(x=>x.id===video)?.script||'',video_id:video});return}
  const p=e.target.closest('[data-project]');if(p){ctx.go('projects');return}
  const p2=e.target.closest('[data-editmix]');if(p2){let pr=projects.find(x=>x.id===Number(p2.dataset.editmix));ctx.go('remix',{project:pr});return}
  const d=e.target.closest('[data-draft]');if(d){const item=drafts.find(x=>x.id===Number(d.dataset.draft));if(item)openDraft(ctx.go,item);return}
 }
 for(const f of filters)f.onclick=()=>{tab=f.dataset.kind;draw()}
 for(const b of root.querySelectorAll('[data-nav]'))b.onclick=()=>ctx.go(b.dataset.nav)
 draw()
}
