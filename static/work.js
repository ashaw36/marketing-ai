import {waitForJob} from './queue.js'
const labels={content:'短视频脚本',benchmark:'对标分析',geo:'GEO 问答',campaign:'私域策划',knowledge:'知识问答',hr:'招聘助手',legal:'合同助手',sales:'销售回复',call:'通话小结',keywords:'拓客关键词'}
const configs={
 content:['产品与拍摄需求','例如：我们是成都的咖啡烘焙工厂，支持小批量定制。想拍 30 秒的工厂参观短片，邀请独立咖啡店主来试样。','生成脚本','clapperboard','结合产品信息和知识库，生成标题、口播、分镜与发布文案。'],
 benchmark:['原视频文案、画面描述或账号内容','粘贴可使用的内容，描述账号定位、目标客群和你的产品优势。可附原视频链接，系统不会自动读取外站视频。','分析与策划','scan-line','分析开头、论据和行动引导，为自己的品牌重新规划选题。'],
 geo:['目标客户会问什么？','例如：成都的咖啡店如何选择小批量烘焙供应商？需要确认哪些交付条件？','生成问答','search','结合知识库撰写可核验的品牌问答，标注还需要补充的事实。'],
 campaign:['客户群体、沟通目标与权益','例如：已同意接收新品信息、一个月内试饮过的客户。询问试用反馈，邀请有兴趣的客户预约第二次试样。','策划活动','messages-square','生成客户分组、首条消息、跟进条件和停止联系规则。']
}
function section(s,heading){
 const match=s.match(new RegExp('【'+heading+'】\\s*([\\s\\S]*?)(?=【(?:标题|口播|分镜|发布文案)】|$)'))
 return match?match[1].trim():''
}
function heading(text){return (section(text,'标题')||text.trim().split('\n')[0]||'未命名文稿').slice(0,100)}
function videoParts(text){
 // Saved one-click scripts have a publishing section but may lack the spoken heading.
 return {script:section(text,'口播')||text.split('【发布文案】')[0].trim(),body:section(text,'发布文案')}
}
export function openDraft(go,item){
 if(Object.hasOwn(configs,item.kind))return go('writing',{kind:item.kind,draft:item})
 return go('library',{id:item.id})
}
function send(kind,text,title,go){
 if(!text.trim())return
 if(kind==='campaign')go('campaign',{title,body:text})
 else go('publish',{title,body:section(text,'发布文案')||text})
}
function saveFile(title,text){
 const url=URL.createObjectURL(new Blob(['\uFEFF',text],{type:'text/plain;charset=utf-8'})),a=document.createElement('a')
 a.href=url;a.download=title.slice(0,60).replace(/[\\/:*?"<>|]/g,'-')+'.txt';a.click();setTimeout(()=>URL.revokeObjectURL(url),2000)
}
export function sourceList(sources,esc){
 if(!sources?.length)return ''
 return '<details class="inset"><summary>参考资料 · '+sources.length+'</summary>'+sources.map(s=>
  '<p class="hint"><strong>'+esc(s.title)+'</strong> '+esc(s.snippet)+'</p>').join('')+'</details>'
}
const jobs=new Map()
export function writing(root,ctx){
 const {params,api,icons,icon,go,esc,toast,field,model}=ctx
 const kind=Object.hasOwn(configs,params.kind)?params.kind:'content'
 const [label,hint,verb,pic,description]=configs[kind]
 const blank={prompt:'',platform:'视频号',tone:'专业可信',result:'',title:'',sources:[]}
 if(params.loaded?.result){
  const t=params.loaded
  jobs.set(kind,{...blank,prompt:t.prompt,...t.options,result:t.result.text,model:t.result.model,sources:t.result.sources,title:heading(t.result.text)})
 }else if(params.draft||params.prompt||params.fresh){
  const draft=params.draft||{}
  jobs.set(kind,{...blank,prompt:String(params.prompt||'').slice(0,10000),platform:params.platform||blank.platform,
    title:draft.title||'',result:draft.body||'',model:'手动编辑',sources:draft.sources||[]})
 }else if(!jobs.has(kind)){
  jobs.set(kind,blank)
 }
 const job=jobs.get(kind)
 let timer
 const options=(items,v)=>items.map(t=>'<option '+(t===v?'selected':'')+'>'+t+'</option>').join('')
 root.innerHTML='<div class="stack"><div class="tabs-flow">'+Object.keys(configs).map(k=>'<button class="'+(k===kind?'on':'')+'" data-k="'+k+'">'+labels[k]+(jobs.get(k)?.busy?' · 生成中':'')+'</button>').join('')+'</div><div class="split"><form class="card pad stack"><div class="chead"><div class="s-icon">'+icon(pic)+'</div><h2>'+labels[kind]+'</h2></div><div class="hint">'+description+'</div>'+
 field(label,'prompt','<textarea name="prompt" rows="8" required maxlength="10000" placeholder="'+esc(hint)+'">'+esc(job.prompt)+'</textarea>')+
 '<div class="grid2">'+field('目标平台','platform','<select name="platform">'+options(['视频号','抖音','小红书','快手','企业微信','微信','短信','企业官网','通用'],job.platform)+'</select>')+
 field('表达风格','tone','<select name="tone">'+options(['专业可信','轻松自然','简短直接','故事叙述','知识科普'],job.tone)+'</select>')+'</div>'+
  (kind==='benchmark'?'':'<p class="quiet">仅引用使用场景为「公开营销」或「公开客服」的有效资料。</p>')+
  '<div class="row between"><button class="btn primary" type="submit">'+icon('sparkles')+verb+'</button><button type="button" class="s-link" data-jump="queue">查看生成任务 '+icon('arrow-right')+'</button></div><div class="row between"><span class="quiet">'+esc(model)+'</span><button type="button" class="s-link" data-jump="knowledge">管理知识库 '+icon('chevron-right')+'</button></div></form><section class="card pad stack studio-result"></section></div></div>'
 const form=root.querySelector('form'),result=root.querySelector('.studio-result')
 const btn=form.querySelector('[type=submit]')
 function draw(){
  if(!root.isConnected)return
  clearInterval(timer)
  btn.disabled=!!job.busy
  for(let n of form.querySelectorAll('textarea,select'))n.disabled=!!job.busy
  if(job.busy){
   result.innerHTML='<div class="empty-flow"><div class="s-icon">'+icon('sparkles')+'</div><strong class="wait">正在生成 '+labels[kind]+'</strong><p>可关闭页面，稍后在「生成任务」查看或取消。<br>本机推理可能需要几分钟。</p><span class="quiet"></span></div>'
   const count=()=>{result.querySelector('.quiet').textContent='已等待 '+Math.round((Date.now()-job.time)/1000)+' 秒'}
   count();timer=setInterval(count,1000);icons();return
  }
  if(!job.result&&!job.title&&!job.editing){
   result.innerHTML='<div class="row between"><h3>生成结果</h3><span class="tag gray">可编辑</span></div><div class="empty-flow"><div class="s-icon">'+icon('file-pen-line')+'</div><strong>从你的真实业务出发</strong><p>填入'+label+'，生成第一稿。<br>也可以直接写稿，继续制作或排期。</p><button class="btn" type="button">手动写稿</button></div>'
   result.querySelector('button').onclick=()=>{job.editing=true;job.model='手动编辑';draw();result.querySelector('textarea').focus()}
   icons();return
  }
  result.innerHTML='<div class="row between"><h3>编辑文稿</h3><span class="tag">'+esc(job.model)+'</span></div>'+
  '<input aria-label="文稿标题" class="draft-title" maxlength="100" value="'+esc(job.title)+'" placeholder="文稿标题">'+
  '<textarea aria-label="文稿正文" class="writing" maxlength="40000">'+esc(job.result)+'</textarea>'+
  sourceList(job.sources,esc)+
  '<p class="quiet">请检查事实、报价和使用权。保存到文稿库后可跨会话使用。</p><div class="row"><button class="btn primary" data-op="save">'+icon('save')+'保存文稿</button>'+
  (['content','benchmark'].includes(kind)?'<button class="btn" data-op="video">'+icon('video')+'制作视频</button>':'')+
  (ctx.release>=8&&['content','benchmark'].includes(kind)?'<button class="btn" data-op="compose">'+icon('clapperboard')+'智能成片</button>':'')+
  (ctx.release>=7&&ctx.user.role==='admin'&&['content','benchmark'].includes(kind)?'<button class="btn" data-op="presenter">'+icon('user-round')+'数字人口播</button>':'')+
  '<button class="btn" data-op="send">'+icon('send')+(kind==='campaign'?'创建触达':'发布排期')+'</button><button class="flat" data-op="txt">导出 TXT</button></div>'
  result.querySelector('textarea').oninput=e=>{job.result=e.target.value}
  result.querySelector('input').oninput=e=>{job.title=e.target.value}
  icons()
 }
 job.draw=draw
 root.querySelectorAll('[data-k]').forEach(b=>b.onclick=()=>go('writing',{kind:b.dataset.k}))
 form.oninput=()=>Object.assign(job,Object.fromEntries(new FormData(form)))
 form.onsubmit=async e=>{
  e.preventDefault();if(job.busy)return
  Object.assign(job,Object.fromEntries(new FormData(form)))
  if(!job.prompt.trim())return toast('请填写内容','error')
  if(job.result.trim()&&!confirm('生成新稿后将替换当前编辑内容，是否继续？'))return
  job.time=Date.now();job.busy=true;draw()
  try{
   const options={platform:job.platform,tone:job.tone}
   if(kind==='content')options.editor='writing'
   const {id}=await api('/generations',{method:'POST',body:{kind,prompt:job.prompt,options}})
   const r=await waitForJob(api,id)
   Object.assign(job,{result:r.text,model:r.model,sources:r.sources,title:heading(r.text)})
   toast(labels[kind]+'已生成，请核对内容')
  }catch(err){toast(err.message,'error')}
  finally{job.busy=false;job.draw?.()}
 }
 result.onclick=async e=>{
  const b=e.target.closest('[data-op]');if(!b)return
  const text=job.result.trim(),title=job.title?.trim()||heading(text)
  if(!text)return toast('正文不能为空','error')
  if(b.dataset.op==='save'){
   b.disabled=true
   try{await api('/drafts',{method:'POST',body:{kind,title,body:text}});toast('已保存至我的文稿')}
   catch(err){toast(err.message,'error')}finally{b.disabled=false}
  }else if(b.dataset.op==='compose')go('create',{title,...videoParts(text),prompt:job.prompt,platform:job.platform,sources:job.sources})
  else if(b.dataset.op==='send')send(kind,text,title,go)
  else if(b.dataset.op==='presenter')go('avatars',{title,script:videoParts(text).script})
  else if(b.dataset.op==='video')go('video',{title,script:videoParts(text).script})
  else saveFile(title,text)
 }
 draw()
 return ()=>{clearInterval(timer);if(job.draw===draw)job.draw=null}
}
export async function library(root,{release,user,api,icons,icon,go,esc,toast,fmt,jump,params}){
 const items=await api('/drafts')
 let selected=items.find(x=>x.id===params?.id)||items[0],filter=''
 function paint(){
  const filtered=items.filter(x=>(x.title+x.body+(labels[x.kind]||'')).toLowerCase().includes(filter.toLowerCase()))
  if(!filtered.includes(selected))selected=filtered[0]
  root.innerHTML='<div class="split"><section class="card pad stack"><div class="row between"><h3>已保存 · '+items.length+'</h3>'+jump('writing','新建文稿','plus',{fresh:true},'s-link')+'</div><input type="search" value="'+esc(filter)+'" placeholder="搜索文稿标题或正文" aria-label="搜索文稿"><div style="max-height:65vh;overflow:auto">'+(filtered.map(x=>'<button class="t-row" data-id="'+x.id+'" style="padding:12px 7px;'+(selected===x?'background:#eff7f2;border-radius:8px':'')+'"><div class="summary"><div class="ellipsis"><strong>'+esc(x.title)+'</strong></div><span class="quiet">'+esc(labels[x.kind]||'文稿')+' · '+fmt(x.created)+'</span></div>'+icon('chevron-right')+'</button>').join('')||'<div class="empty-flow">暂无符合条件的文稿</div>')+'</div></section>'+
  (selected?'<section class="card pad stack"><div class="row between"><span class="tag">'+esc(labels[selected.kind])+'</span><button class="flat danger" data-act="delete">'+icon('trash-2')+'删除</button></div><input maxlength="100" aria-label="文稿标题" id="dt" value="'+esc(selected.title)+'"><textarea class="writing" maxlength="40000">'+esc(selected.body)+'</textarea><div class="row">'+
  (Object.hasOwn(configs,selected.kind)?'<button class="btn" data-act="write">继续创作</button>':'')+
  '<button class="btn primary" data-act="save">另存新稿</button><button class="btn" data-act="txt">导出 TXT</button>'+
  (['hr','legal','call'].includes(selected.kind)?'':(release>=8?'<button class="btn" data-act="compose">智能成片</button>':'')+(release>=7&&user.role==='admin'?'<button class="btn" data-act="presenter">数字人口播</button>':'')+'<button class="btn" data-act="video">制作视频</button><button class="btn" data-act="send">'+(selected.kind==='campaign'?'创建触达':'发布排期')+'</button>')+'</div></section>':'<div class="card empty-flow">'+icon('files')+'<strong>保存后随时继续</strong>这里仅展示你的个人文稿。'+jump('writing','创建内容','sparkles',{fresh:true})+'</div>')+'</div>'
  const search=root.querySelector('input')
  search.oninput=()=>{filter=search.value;paint();let next=root.querySelector('input');next.focus();next.setSelectionRange(filter.length,filter.length)}
  icons()
 }
 root.onclick=async e=>{
  const b=e.target.closest('button')
  if(!b)return
  if(b.dataset.id){selected=items.find(x=>x.id===Number(b.dataset.id));paint();return}
  if(!b.dataset.act)return
  const txt=root.querySelector('textarea').value,title=root.querySelector('#dt').value
  try{
   switch(b.dataset.act){
    case 'txt':return saveFile(title,txt)
    case 'write':return openDraft(go,{...selected,title,body:txt})
    case 'compose':return go('create',{title,...videoParts(txt)})
    case 'presenter':return go('avatars',{title,script:videoParts(txt).script})
    case 'video':return go('video',{title,script:videoParts(txt).script})
    case 'send':return send(selected.kind,txt,title,go)
    case 'save':b.disabled=true;await api('/drafts',{method:'POST',body:{kind:selected.kind,title,body:txt}});toast('已保存新稿');return go('library')
    case 'delete':if(confirm('确认删除这份文稿？')){await api('/drafts/'+selected.id,{method:'DELETE'});items.splice(items.indexOf(selected),1);paint();toast('已删除')}
   }
  }catch(err){toast(err.message,'error');b.disabled=false}
 }
 paint()
}

