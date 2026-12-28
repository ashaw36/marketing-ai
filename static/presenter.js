export async function presenter(root,{api,user,esc,toast,icons,icon,fmt,go,params={}}){
 if(user.role!=='admin'){
  root.innerHTML='<section class="notice-box">模板、声音库和数字人制作由管理员管理。可在下方导入获得授权的成片。</section>'
  return ()=>{}
 }
 const q=(s,base=root)=>base.querySelector(s)
 const all=(s,base=root)=>[...base.querySelectorAll(s)]
 const post=(path,body)=>api('/presenter'+path,{method:'POST',body})
 const requestId=()=>Array.from(crypto.getRandomValues(new Uint8Array(16)),x=>x.toString(16).padStart(2,'0')).join('')
 const button=(action,label,glyph='',classes='btn sm',id='')=>`<button type="button" class="${classes}" data-ps="${action}" data-id="${esc(id)}">${glyph?icon(glyph):''}${esc(label)}</button>`
 const option=(id,label)=>`<option value="${esc(id)}">${esc(label)}</option>`
 const field=(name,label,attrs='')=>`<label class="field">${label}<input name="${name}" ${attrs}></label>`
 const tags={face:'形象模板',reference:'声音参考',audio:'驱动录音',logo:'品牌标志',product:'产品素材',voice:'音色'}
 const tips={
  face:'使用本人或获授权的清晰单人视频、照片。正面看向镜头，保持光线稳定。离线包装需要含原声音轨的视频。',
  reference:'仅上传本人已授权的清晰干声。使用 10 至 20 秒、无配乐、无杂音的单人录音。',
  audio:'上传本次口播的完整录音。保留原声，用于驱动口型。请确保与文案逐字一致。',
  product:'选择产品图片或视频，包装时会在口播中段插入产品画面，保留讲解原声。请使用 40 MB 以内的文件。',
  logo:'推荐透明背景的 PNG 标志，四周留出安全边距。'
 }
 const mediaName={image:'图片',video:'视频',audio:'音频'}
 const modeName={render:'文案生成',drive:'录音驱动',pack:'本机包装'}
 const layoutLabels={insert:'产品中插',full:'全程出镜',intro:'开头出镜',outro:'结尾出镜',bookends:'首尾出镜',pip:'画中画',smart:'智能出镜',voice:'只用声音'}
 const modeHelp={
  render:'以授权音色朗读文案并驱动口型，支持一次提交 10 条。',
  drive:'用已有录音驱动口型，原声保留，一次制作一条。',
  pack:'保留原视频和原声，仅添加标题、字幕与品牌素材。不会生成新口型或配音。'
 }
 const statuses={queued:'排队中',submitting:'提交中',rendering:'生成中',packing:'包装中',verify:'待审核',approved:'审核通过',rejected:'审核未通过',failed:'制作失败',cancelled:'已取消',review:'待核实'}
 const ongoing=r=>['queued','submitting','rendering','packing'].includes(r.state)
 const statusClass=s=>['failed','rejected'].includes(s)?'red':['review','verify'].includes(s)?'gold':s==='cancelled'?'gray':''
 const fileUrl=id=>'/api/presenter/files/'+Number(id)
 const videoUrl=id=>'/api/video/'+Number(id)+'/file'
 const today=()=>new Date(Date.now()-new Date().getTimezoneOffset()*60000).toISOString().slice(0,10)
 const expireDate=r=>r.expires?new Date(r.expires*1000).toLocaleDateString('zh-CN'):'未登记'
 const active=r=>Boolean(r?.active&&Number(r.expires)*1000>Date.now())
 const duration=r=>r.metadata?.duration?Number(r.metadata.duration).toFixed(1)+' 秒':''
 const notes=r=>(r?.metadata?.warnings||[]).map(x=>esc(x)).join(' · ')
 const mediaHint=r=>[mediaName[r.media],duration(r),r.metadata?.width&&r.metadata?.height?`${r.metadata.width} × ${r.metadata.height}`:'',r.media==='video'?(r.metadata.audio?'含原声':'无音轨'):''].filter(Boolean).join(' · ')
 const wordCount=s=>Array.from(s).length
 const load=()=>api('/presenter')
 let data=await load()
 if(!root.isConnected)return ()=>{}
 let tab='create',mode=data.gpu?(data.provider==='selfhost'?'drive':'render'):'pack',index=0,filter='face',jobFilter='all'
 let busy=false,dead=false,timer,sequence=0,previewId,previewImages='',lastRequest,pendingId,dialogAction,productPreview=false
 const items=[{title:params.title||'',script:params.script||''}]
 const choices={face:'',voice:'',audio:'',product:'',logo:''}
 const asset=(kind,id=choices[kind])=>(kind==='voice'?data.voices:data.files).find(r=>r.id===+id)
 const available=kind=>(kind==='voice'?data.voices:data.files).filter(r=>active(r)&&(kind==='voice'||r.kind===kind)&&
  (kind!=='face'||mode!=='pack'||(r.media==='video'&&r.metadata.audio)))
 const tabs=[['create','制作口播','clapperboard'],['assets','形象与素材','image'],['voices','声音库','audio-lines'],['jobs','任务与审核','list-checks']]
 const slot=(kind,label,action='upload')=>`<div class="ps-slot" data-slot="${kind}"><div class="row between"><label for="ps-${kind}">${label}</label>${button(action,kind==='voice'?'新建':'上传','plus','s-link',kind)}</div><select id="ps-${kind}" name="${kind}"></select><div class="ps-selected"></div></div>`
 root.innerHTML=`<div class="ps-work stack">
 <div class="row between ps-nav"><div class="tabs-flow">${tabs.map(([k,label,glyph])=>button('tab',label,glyph,'',k)).join('')}</div>
 <div class="row">${button('check','检查连接','activity','s-link')}<span data-ps-provider class="tag"></span></div></div>
 <div role="status" data-ps-check class="notice-box" hidden></div>
 <div data-panel="create" class="ps-editor">
 <form class="stack" id="ps-form">
 <section class="card pad stack ps-source"><div class="row between"><h3>口播方式</h3><span class="quiet" data-ps-worker></span></div>
 <div class="ps-modes" role="group" aria-label="口播方式">${Object.entries(modeName).map(([key,label])=>button('mode',label,{render:'wand-sparkles',drive:'mic',pack:'film'}[key],'',key)).join('')}</div>
 <p class="hint" data-ps-mode-help></p>
 <label class="field" data-ps-layout hidden>数字人出镜方式<select name="layout">${Object.entries(layoutLabels).map(([k,label])=>option(k,label)).join('')}</select></label>
 <div class="grid2 ps-pickers">${slot('face','形象模板')}${slot('voice','发声音色','voice')}${slot('audio','驱动录音')}
 <div data-ps-original><label>声音</label><div class="ps-original">${icon('volume-2')}保留视频原声</div></div></div>
 <p class="quiet" data-ps-quality hidden></p></section>
 <section class="card pad stack ps-copy"><div class="row between"><h3>口播文案</h3><div class="row">${button('draft','AI 生成文案','sparkles','s-link')}<div class="row" data-ps-batch>${button('duplicate','复制本条','copy','s-link')}${button('more','新增文案','plus')}</div></div></div>
 <div class="row" data-ps-items></div>
 <label class="field"><span>视频标题</span><input name="title" required maxlength="100" placeholder="例如 新品上市，三分钟看懂核心功能"></label>
 <label class="field"><span class="row between">口播正文<span class="quiet" data-ps-count></span></span><textarea name="script" rows="5" required maxlength="800"></textarea></label>
 <div class="row between"><p class="quiet" data-ps-copy-tip></p>${button('remove','移除此条','trash-2','s-link danger')}</div></section>
 <details class="card pad ps-options"><summary>${icon('sliders-horizontal')} 画面与品牌 <span class="quiet" data-ps-settings></span></summary>
 <div class="stack"><div class="grid2">${slot('product','产品素材（可选）')}${slot('logo','品牌标志（可选）')}</div>
 <div class="grid2"><label class="field">画面比例<select name="ratio"><option value="9:16">竖屏 9:16</option><option value="16:9">横屏 16:9</option></select></label>
 <label class="field">成片清晰度<select name="resolution"><option value="720">720p 高清</option><option value="1080">1080p 全高清</option></select></label></div>
 <div class="row ps-switches"><label class="row"><input type="checkbox" name="headline" checked>封面标题</label><label class="row"><input type="checkbox" name="subtitles" checked>显示字幕</label><label class="row"><input type="color" name="accent" value="#14b88a">主题色</label></div>
 ${field('highlight','字幕关键词（可选）','maxlength="80" placeholder="多个关键词用逗号分隔"')}</div>
 </details>
 </form>
 <aside class="card pad stack ps-preview">
 <div class="row between"><h3>画面预览</h3><span class="quiet" data-ps-preview-info></span></div>
 <div class="ps-preview-wall"><div class="ps-frame">
 <div class="ps-scene"></div>
 <div class="ps-shade"></div>
 <div class="ps-overlay"></div><span class="ps-mark">AI 合成内容</span>
 <div class="ps-headline"></div><div class="ps-captions"></div>
 </div></div>
 <div class="row between"><span class="quiet" data-ps-preview-note>版式示意，实际效果以成片为准</span>${button('options','调整画面','sliders-horizontal','s-link')}</div>
 <div data-ps-cut hidden class="row between"><span class="quiet">产品画面在中段插入</span>${button('cut','查看产品画面','image','s-link')}</div>
 <div class="ps-order">
 <div class="stack thin ps-budget" hidden>
 <label class="field" data-ps-photo>照片生成清晰度<select name="photo_resolution" form="ps-form"><option value="480P">480P · ¥0.50 / 秒</option><option value="720P">720P · ¥0.90 / 秒</option></select></label>
 <div class="row between"><span class="quiet" data-ps-price></span>${button('estimate','估算费用','calculator','s-link')}</div>
 <p class="hint" data-ps-estimate role="status"></p><label class="field">每条费用上限（元）<input form="ps-form" name="budget" type="number" min="0.01" max="100000" step="0.01" value="0"></label><p class="quiet" data-ps-total></p><span class="quiet">预算只用于提交前的本地检查，实际扣费以服务商账单为准。</span></div>
 <label class="row hint"><input form="ps-form" name="confirmed" type="checkbox" required><span data-ps-terms></span></label>
 <button class="btn primary" form="ps-form" data-start type="submit"></button>
 <div class="quiet" data-ps-reason role="status"></div></div>
 </aside>
 </div>
 <section data-panel="assets" class="card pad stack" hidden></section>
 <section data-panel="voices" class="card pad stack" hidden></section>
 <section data-panel="jobs" class="card pad stack" hidden></section>
 <dialog class="ps-dialog"><header class="row between"><h3></h3>${button('close','关闭','x','s-link')}</header><form class="stack" id="ps-modal"></form></dialog>
 </div>`
 const form=q('#ps-form'),f=form.elements,dialog=q('.ps-dialog'),modal=q('#ps-modal')
 const pane=k=>q(`[data-panel="${k}"]`)
 const options=()=>({
  photo_resolution:f.photo_resolution.value,
  ratio:f.ratio.value,resolution:Number(f.resolution.value),headline:f.headline.checked,subtitles:f.subtitles.checked,layout:mode==='render'?(f.layout?.value||'insert'):'full',
  highlight:f.subtitles.checked?f.highlight.value.trim().replaceAll('，',','):'',accent:f.accent.value
 })
 const clearConsent=()=>{f.confirmed.checked=false;q('[data-ps-estimate]').textContent=''}
 const contexts={pack:'我已核对原视频、字幕和素材的用途授权。',render:'确认全部素材和声音已获授权，同意将制作所需资料发送至配置的合成服务，可能产生费用。',drive:'确认形象、录音和文案已获授权，同意将制作所需资料发送至配置的合成服务，可能产生费用。'}
 const scriptLimit=()=>mode==='render'?600:800
 const invalidItem=()=>items.findIndex(r=>!r.title.trim()||!r.script.trim()||wordCount(r.title)>100||wordCount(r.script)>scriptLimit())
 const voiceOnly=()=>mode==='render'&&f.layout?.value==='voice'
 const relevant=()=>voiceOnly()?['voice','product','logo']:['face',...(mode==='render'?['voice']:mode==='drive'?['audio']:[]),'product','logo']
 const commercial=()=>mode!=='pack'&&data.provider==='bailian'
 const cents=()=>/^\d+(?:\.\d{1,2})?$/.test(f.budget.value)?Math.round(Number(f.budget.value)*100):0
 function blocker(){
  if(mode==='render'&&data.provider==='selfhost')return '自建服务仅支持录音驱动。'
  if(mode!=='pack'&&!data.gpu)return '请在项目目录运行「配置数字人.cmd」，或切换到本机包装。'
  if(mode!=='pack'&&!data.worker)return '后台制作服务未启动，请联系管理员。'
  if(mode!=='render'&&items.length>1)return '此方式只支持一条文案，请切回文案生成。'
  if(!choices.face&&!voiceOnly())return mode==='pack'?'请上传或选择含原声的口播视频。':'请上传或选择形象模板。'
  if(mode==='render'&&options().layout!=='full'&&!choices.product)return '当前出镜方式需要授权产品素材，或改为全程出镜。'
  if(voiceOnly()&&!choices.product)return '只用声音时，请选择有权使用的产品画面。'
  if(mode==='render'&&!choices.voice)return '请从声音库选择有效音色。'
  if(mode==='drive'&&!choices.audio)return '请上传或选择驱动录音。'
  for(const k of relevant())if(choices[k]&&!available(k).some(x=>x.id===+choices[k]))return `请重新选择有效的${tags[k]}。`
  if(commercial()&&(!cents()||cents()>10000000))return '请填写每条费用上限，金额须大于 0 且最多两位小数。'
  const n=invalidItem()
  if(n>=0)return `请核对第 ${n+1} 条文案。标题 1 至 100 字，正文 1 至 ${scriptLimit()} 字。`
  return ''
 }
 function order(){
  q('.ps-budget').hidden=f.budget.disabled=!commercial()
  const photo=!voiceOnly()&&asset('face')?.media==='image'
  q('[data-ps-photo]').hidden=!photo
  q('[data-ps-price]').textContent=voiceOnly()?'只用声音 · 不收口型视频生成费':photo?'照片驱动 · 录音须短于 20 秒':'视频驱动 · ¥0.08 / 秒'
  q('[data-ps="estimate"]').disabled=busy||(!choices.face&&!voiceOnly())||(mode==='render'&&options().layout!=='full'&&!choices.product)||!(mode==='drive'?choices.audio:choices.voice)||invalidItem()>=0
  q('[data-ps-total]').textContent=items.length+' 条合计上限 ¥'+(cents()*items.length/100).toFixed(2)
  const reason=blocker(),start=q('[data-start]')
  start.disabled=busy||!!reason||!f.confirmed.checked
  start.textContent=busy?'正在处理…':mode==='pack'?'提交本机包装':`提交制作 · ${items.length} 条`
  q('[data-ps-reason]').textContent=reason||(!f.confirmed.checked?'请先核对并确认授权。':'完成后需预览并审核，才能转入发布。')
 }
 function frame(){
  const face=voiceOnly()?asset('product'):asset('face'),o=options(),scene=q('.ps-scene')
  const wrap=q('.ps-frame')
  wrap.classList.toggle('ps-horizontal',o.ratio==='16:9')
  wrap.classList.toggle('ps-has-face',!!face&&!voiceOnly())
  wrap.classList.toggle('ps-voice-only',voiceOnly())
  q('[data-ps-preview-note]').textContent=voiceOnly()?'仅使用已选授权音色，搭配产品实拍画面':'版式示意，实际效果以成片为准'
  wrap.style.setProperty('--accent',o.accent)
  const source=voiceOnly()?'product':'face'
  if(previewId!==source+choices[source]){
   previewId=source+choices[source]
   scene.innerHTML=!face?`<button type="button" data-ps="upload" data-id="${source}" class="ps-placeholder"><span>${icon('user-round-plus')}</span><b>上传${tags[source]}</b><small>${mode==='pack'?'选择含原声的视频':'使用清晰的照片或视频'}</small></button>`:
    face.media==='video'?`<video preload="metadata" muted playsinline src="${fileUrl(face.id)}#t=0.1"></video>`:
    `<img src="${fileUrl(face.id)}" alt="${esc(face.name)}">`
   icons()
  }
  const key=source+'-'+choices.product+'-'+choices.logo
  if(previewImages!==key){
   previewImages=key
   productPreview=false
   q('.ps-overlay').innerHTML=['product','logo'].map(k=>!choices[k]?'':asset(k)?.media==='video'?
    `<video class="ps-${k}" muted playsinline preload="metadata" src="${fileUrl(choices[k])}#t=0.1"></video>`:
    `<img class="ps-${k}" alt="${tags[k]}" src="${fileUrl(choices[k])}">`).join('')
  }
  q('[data-ps-cut]').hidden=voiceOnly()||!choices.product
  q('[data-ps="cut"]').textContent=productPreview?'查看口播画面':'查看产品画面'
  wrap.classList.toggle('ps-show-product',productPreview)
  const item=items[index]
  const clip=(s,n)=>wordCount(s)>n?Array.from(s).slice(0,n).join('')+'…':s
  const headline=q('.ps-headline')
  headline.hidden=!o.headline||!item.title.trim()||productPreview||!face
  headline.textContent=clip(item.title.trim(),24)
  const captions=q('.ps-captions'),sample=clip(item.script.trim().split(/[。！？\n]/)[0],19)
  captions.hidden=!o.subtitles||!sample
  captions.replaceChildren()
  const keys=o.highlight.split(',').map(s=>s.trim()).filter(Boolean)
  let rest=sample
  while(rest){
   const key=keys.find(s=>rest.startsWith(s))
   const text=key||Array.from(rest)[0]
   const span=document.createElement('span')
   if(key){
    const [r,g,b]=o.accent.slice(1).match(/../g).map(x=>parseInt(x,16))
    if(r*299+g*587+b*114<125000)span.style.background=o.accent
    else span.style.color=o.accent
   }
   span.textContent=text
   captions.append(span)
   rest=rest.slice(text.length)
  }
  q('[data-ps-preview-info]').textContent=`${o.ratio} · ${o.resolution}p${items.length>1?' · 第 '+(index+1)+' 条':''}`
  q('[data-ps-settings]').textContent=[o.ratio,o.resolution+'p',o.subtitles?'字幕':'无字幕',o.headline?'封面':''].filter(Boolean).join(' · ')
  f.highlight.disabled=!o.subtitles
  const n=wordCount(item.script)
  const count=q('[data-ps-count]')
  count.textContent=n+' / '+scriptLimit()+' 字'
  count.classList.toggle('danger',n>scriptLimit())
  order()
 }


 function selectSources(){
  for(const k of Object.keys(choices)){
   const select=f[k],slot=select.closest('[data-slot]'),rows=available(k)
   const required=k==='product'?mode==='render'&&options().layout!=='full':k!=='logo'
   const availableLabel=rows.length?`请选择${tags[k]}`:`暂无可用${tags[k]}`
   if(k==='product')slot.querySelector('label').textContent=required?'产品素材（当前方式需要）':'产品素材（可选）'
   select.innerHTML=option('',required?availableLabel:'不使用')+rows.map(r=>option(r.id,`${r.name} · #${r.id}`)).join('')
   if(!rows.some(x=>x.id===+choices[k]))choices[k]=''
   select.value=choices[k]
   const r=asset(k)
   const chosen=q('.ps-selected',slot)
   chosen.innerHTML=r?`${k!=='voice'?button('preview','预览','play','s-link',r.id):''}<span>${esc(k==='voice'?(r.kind==='personal'?'本人定制':'商用授权'):mediaHint(r))} · ${expireDate(r)} 到期</span>`:''
   slot.hidden=!relevant().includes(k)
  }
  const warnings=voiceOnly()?'':notes(asset('face'))
  q('[data-ps-quality]').innerHTML=warnings?`素材提示　${warnings}`:''
  q('[data-ps-quality]').hidden=!warnings
  q('[data-ps-original]').hidden=mode!=='pack'
  q('[data-ps-layout]').hidden=mode!=='render'
  q('[data-ps-layout] select').disabled=mode!=='render'
  icons()
  frame()
 }
 function sync(){
  const current=items[index]
  f.title.value=current.title
  f.script.value=current.script
  f.script.maxLength=scriptLimit()
  f.script.placeholder=mode==='render'?'输入要朗读的文案。数字、缩写和停顿请按口语习惯填写。':'请填入与原声一致的文稿，供字幕和审核使用。'
  q('[data-ps-copy-tip]').textContent=mode==='render'?`${items.length} / 10 条 · 共用形象、音色和画面设置`:'请核对文稿和原声，避免字幕错位。'
  const tabs=q('[data-ps-items]')
  tabs.hidden=items.length<=1
  tabs.innerHTML=items.map((_,i)=>button('item','第 '+(i+1)+' 条','',i===index?'btn sm primary':'btn sm',i)).join('')
  q('[data-ps="remove"]').hidden=items.length<=1
  q('[data-ps-batch]').hidden=mode!=='render'
  for(const b of all('[data-ps-batch] button'))b.disabled=items.length>=10
  frame()
 }
 function capability(){
  const provider=q('[data-ps-provider]')
  provider.textContent=data.gpu?(data.provider_name||'数字人服务')+' · 已配置':'数字人服务未配置'
  provider.className='tag '+(data.gpu?'':'gray')
  q('[data-ps-worker]').textContent=mode==='pack'?'本机处理':data.worker?'':'制作服务未启动'
  q('[data-ps="mode"][data-id="render"]').disabled=data.provider==='selfhost'
  const help=q('[data-ps-mode-help]')
  help.textContent=voiceOnly()?'以授权音色朗读文案，本机合成产品画面。每条音频需超过 2 秒且不超过 119 秒，超长文案请分段。':
   modeHelp[mode]+(commercial()?' 视频需长于 2 秒且不超过 119 秒，照片驱动录音需短于 20 秒。超长内容不会自动拆单。':'')+(!data.gpu?' 可在项目目录运行「配置数字人.cmd」配置已开通的百炼账号。':'')
  q('[data-ps-terms]').textContent=contexts[mode]+(commercial()?(data.storage==='private_oss'?' 使用企业私有 OSS 临时链接。':' 试用存储保留 48 小时。')+(mode==='render'?' 首次使用本人样本将创建云端音色，停用本地授权不会自动删除云端音色。':''):'')
  for(const el of all('[data-ps="mode"]'))el.setAttribute('aria-pressed',String(el.dataset.id===mode))
  order()
 }
 function changeMode(next){
  if(next!=='render'&&items.length>1)throw new Error('该方式只支持一条文案。请先移除多余的文案，已有内容已保留。')
  mode=next
  previewId=null
  clearConsent()
  capability()
  selectSources()
  sync()
 }
 function switchTab(next){
  tab=next
  for(const b of all('[data-ps="tab"]')){
   b.classList.toggle('on',b.dataset.id===tab)
   b.setAttribute('aria-pressed',String(b.dataset.id===tab))
  }
  for(const container of all('[data-panel]'))container.hidden=container.dataset.panel!==tab
  if(tab==='assets'||tab==='voices')library()
  if(tab==='jobs')jobs()
  if(tab==='create'){capability();selectSources()}
  icons()
 }
 function library(){
  const voices=tab==='voices',k=voices?'voice':filter
  const rows=voices?data.voices:data.files.filter(r=>r.kind===k)
  const title=voices?'声音库':tags[k]
  const add=voices?button('voice','新建音色','plus','btn primary sm'):button('upload','上传'+title,'upload','btn primary sm',k)
  const controls=voices?button('upload','上传本人参考','mic','btn sm','reference'):''
  const info=voices?'登记商用授权音色，或用本人授权的声音参考建立定制音色。已有录音可直接在制作页选择「录音驱动」。':tips[k]
  const list=rows.map(r=>{
   const valid=active(r),meta=voices?(r.kind==='personal'?'本人定制':'商用授权'):mediaHint(r)
   const ref=voices?r.reference:r.id
   const canUse=valid&&k!=='reference'
   return `<article class="ps-tile">
   <div class="row between"><span class="s-icon">${icon(voices?'audio-lines':r.media==='image'?'image':r.media==='video'?'film':'mic')}</span>
   <span class="tag ${valid?'':'gray'}">${valid?'有效':r.expires*1000<=Date.now()?'已到期':'已停用'}</span></div>
   <div><strong>${esc(r.name)}</strong><p class="quiet">${esc(meta)} · #${r.id}</p></div>
   <p class="hint">${expireDate(r)} 到期</p>${!voices&&notes(r)?`<p class="quiet">${notes(r)}</p>`:''}
   <div class="row">${canUse?button('use','用于制作','plus','btn sm',r.id):''}${ref&&valid?button('preview',voices?'参考录音':'预览','play','s-link',ref):''}
   ${button('proof','授权详情','','s-link',r.id)}</div></article>`
  }).join('')
  pane(tab).innerHTML=`<div class="row between"><h3>${title} · ${rows.length}</h3><div class="row">${controls}${add}</div></div>
   ${voices?'':`<div class="row ps-filters">${Object.keys(tips).map(name=>button('filter',tags[name],'','btn sm '+(name===k?'primary':''),name)).join('')}</div>`}
   <p class="hint">${esc(info)}</p>
   ${list?`<div class="ps-tiles">${list}</div>`:`<div class="empty-flow"><span class="s-icon">${icon(voices?'audio-lines':'folder-open')}</span><strong>还没有${title}</strong><p>${voices?'新建音色后，可在文案生成中选用。':'上传获授权的素材后，即可在制作页选择。'}</p></div>`}`
  icons()
 }
 function jobs(){
  const rows=data.jobs.filter(r=>jobFilter==='all'||(jobFilter==='running'&&ongoing(r))||(jobFilter==='attention'&&['verify','review','failed'].includes(r.state)))
  const entries=rows.map(r=>{
   const progress=Number.isFinite(r.progress)?Math.min(100,Math.max(0,r.progress)):null
   return `<article class="ps-job">
    <div class="row between"><strong>${esc(r.title)} <span class="quiet">#${r.id}</span></strong><span class="tag ${statusClass(r.state)}">${esc(statuses[r.state]||r.state)}</span></div>
    <div class="hint">${esc(modeName[r.mode])} · ${esc(asset('face',r.face)?.name||'模板 #'+r.face)} ${r.voice?'· '+esc(asset('voice',r.voice)?.name||'音色 #'+r.voice):''} · ${fmt(r.created)}</div>
    ${ongoing(r)?`<div class="row"><progress aria-label="制作进度" max="100" ${progress==null?'':`value="${progress}"`}></progress><span class="quiet">${progress==null?'等待进度回执':progress+'%'}</span></div>`:''}
    ${r.mode!=='pack'?`<p class="quiet">${r.budget?'预计 ¥'+(r.estimate/100).toFixed(2)+' · 本地预算 ¥'+(r.budget/100).toFixed(2)+' · ':''}平台任务编号 ${esc(r.remote||'暂无回执')}</p>`:''}
    ${r.state==='review'?'<p class="notice-box warning">请在服务商控制台核对订单、成片和实际扣费。系统不会自动重发。</p>':''}
    ${r.retried?'<span class="hint">已重新提交，请查看新任务。</span>':!r.active?'<span class="hint danger">授权已失效，请核实后再安排发布。</span>':''}
    ${r.message?`<p class="hint">${esc(r.message)}</p>`:''}
    ${r.decision?`<p class="hint">核验说明　${esc(r.decision)}</p>`:''}
    <div class="row">
     ${r.video?button('watch',r.state==='verify'?'预览并审核':'查看成片','play','btn sm',r.id):''}
     ${r.active&&r.state==='approved'&&r.video?button('publish','前往发布','send','btn sm primary',r.id):''}
     ${r.state==='review'&&r.remote&&r.active&&data.worker&&data.gpu?button('recheck','查回原任务','refresh-cw','btn sm',r.id):''}
     ${r.state==='failed'&&r.active?button('retry','重新制作','rotate-ccw','btn sm',r.id):''}
     ${['queued','rendering','packing'].includes(r.state)?button('cancel','取消任务','','s-link danger',r.id):''}
     ${button('script','任务详情','','s-link',r.id)}
    </div></article>`
  }).join('')
  pane('jobs').innerHTML=`<div class="row between"><h3>制作任务 · ${rows.length}</h3>${button('refresh','刷新','refresh-cw','s-link')}</div>
   <div class="row">${[['all','全部'],['running','制作中'],['attention','需要处理']].map(([k,name])=>button('jobs',name,'','btn sm '+(jobFilter===k?'primary':''),k)).join('')}</div>
   ${entries?`<div>${entries}</div>`:`<div class="empty-flow"><span class="s-icon">${icon('clapperboard')}</span><strong>${data.jobs.length?'没有匹配的任务':'暂时没有制作任务'}</strong>${button('tab','前往制作','arrow-right','s-link','create')}</div>`}`
  icons()
 }
 function queue(){
  clearTimeout(timer)
  if(!dead&&data.jobs.some(ongoing))timer=setTimeout(()=>{
   if(dead)return
   if(document.hidden||busy||dialog.open)return queue()
   refresh().catch(e=>{if(!dead)toast(e.message,'error');queue()})
  },5000)
 }
 async function refresh(){
  const req=++sequence
  const result=await load()
  if(dead||req!==sequence)return
  data=result
  if(tab==='jobs')jobs()
  if(tab==='assets'||tab==='voices')library()
  if(tab==='create'){capability();selectSources()}
  queue()
 }


 function open(title,html,onSubmit){
  q('h3',dialog).textContent=title
  modal.innerHTML=html
  dialogAction=onSubmit
  if(!dialog.open)dialog.showModal()
  icons()
 }
 const submit=(label,value='',disabled=false)=>`<button class="btn primary" type="submit" value="${esc(value)}" ${disabled?'disabled':''}>${label}</button>`
 const authBlock=label=>`<div class="grid2">${field('proof','授权依据','required maxlength="500" placeholder="凭证编号及许可范围"')}
 ${field('expires','有效期至',`type="date" min="${today()}" max="2099-12-31" required`)}</div>
 <p class="quiet">按本机时区当天结束计算。请勿上传身份证件或填写密钥。</p>
 <label class="row hint"><input name="authorized" type="checkbox" required><span>${label}</span></label>`
 const stamp=str=>Math.floor(Date.parse(str+'T23:59:59')/1000)
 const checkId=(r,key)=>Number(r.id||r[key])
 function upload(kind){
  const audio=['audio','reference'].includes(kind)
  const accept=audio?'.wav,.mp3,.m4a':['face','product'].includes(kind)?'.mp4,.mov,.webm,.jpg,.jpeg,.png,.webp':'.png,.jpg,.jpeg,.webp'
  const limit=['logo','product'].includes(kind)?40:100
  open('上传'+tags[kind],`<p class="hint">${esc(tips[kind])}</p>
   <label class="field ps-file">${icon('upload')}选择文件 · 最大 ${limit} MB<input type="file" required name="file" accept="${accept}"></label>
   ${field('name',tags[kind]+'名称','maxlength="80" required placeholder="便于选用的名称"')}
   ${authBlock(kind==='reference'?'我确认这是本人的声音，已授权用于音色定制及本次营销。':'我确认有权使用该素材，并已取得用于制作与营销的授权。')}
   ${submit('保存'+tags[kind])}`,async formData=>{
    const file=formData.get('file')
    if(!file?.size||file.size>limit*1024**2)throw new Error('请选择不超过 '+limit+' MB 的非空文件。')
    formData.set('kind',kind)
    formData.set('authorized','true')
    formData.set('expires',String(stamp(formData.get('expires'))))
    const result=await post('/files',formData)
    await refresh()
    if(dead)return
    const id=checkId(result,'file')
    const accepted=available(kind).some(r=>r.id===id)
    if(kind!=='reference'&&accepted)choices[kind]=String(id)
    clearConsent()
    if(tab==='create')selectSources()
    if(tab==='assets'){filter=kind;library()}
    if(kind==='reference'&&tab==='voices'){
     toast('本人声音参考已保存，请继续登记音色。')
     voice(id)
     return false
    }
    toast(!accepted&&kind==='face'&&mode==='pack'?'已存入形象库。本机包装需使用含音轨的视频。':'素材已保存。')
   })
  modal.elements.file.onchange=()=>{
   const name=modal.elements.name
   const file=modal.elements.file.files[0]
   if(file&&!name.value.trim())name.value=file.name.replace(/\.[^.]+$/,'').slice(0,80)
  }
 }
 function voice(ref){
  const presets=data.presets||[],refs=available('reference')
  open('登记授权音色',`<div class="ps-modes ps-two">
   <label><input type="radio" name="kind" value="commercial" ${ref?'':'checked'}>商用授权音色</label>
   <label><input type="radio" name="kind" value="personal" ${ref?'checked':''}>本人定制音色</label></div>
   ${field('name','音色名称','required maxlength="80" placeholder="如 品牌讲解"')}
   <p data-voice-type class="hint"></p>
   <div data-presets class="stack thin"><label class="field">服务商预设<select name="preset">${option('','填写外部音色编号')}${presets.map(x=>option(x.id,x.name)).join('')}</select></label></div>
   <div data-refs class="stack thin"><label class="field">本人声音参考<select name="reference">${option('','使用已授权的外部音色编号')}${refs.map(x=>option(x.id,x.name+' · '+duration(x))).join('')}</select></label>
   <p class="quiet">选择本人 10 至 20 秒的清晰录音，或填写已定制的音色编号。声音参考可在「声音库」上传。</p></div>
   ${field('voice_id','外部音色编号','maxlength="128" placeholder="按服务商控制台填写"')}
   ${authBlock('已核对音色来源和商用授权。本人定制仅使用自己的录音。')}
   ${submit('保存音色')}`,async fd=>{
    const b=Object.fromEntries(fd)
    const isPersonal=b.kind==='personal'
    const reference=isPersonal&&b.reference?Number(b.reference):null
    const voice_id=reference?'':(!isPersonal&&b.preset?b.preset:b.voice_id?.trim()||'')
    const result=await post('/voices',{name:b.name,kind:b.kind,voice_id,reference,prompt:'',proof:b.proof,expires:stamp(b.expires),authorized:true})
    choices.voice=String(checkId(result,'voice'))
    clearConsent()
    await refresh()
    toast('音色已登记，可用于文案生成。')
   })
  const m=modal.elements
  if(ref)m.reference.value=String(ref)
  const update=()=>{
   const personal=m.kind.value==='personal'
   q('[data-voice-type]',modal).textContent=personal?'个人音色编号须适用于 cosyvoice-v3.5-flash。':'商用音色须适用于 qwen3-tts-flash，请先确认服务商许可。'
   q('[data-presets]',modal).hidden=personal||!presets.length
   q('[data-refs]',modal).hidden=!personal
   const hasValue=Boolean(personal?m.reference.value:m.preset.value)
   m.voice_id.closest('label').hidden=m.voice_id.disabled=hasValue
   m.voice_id.required=!hasValue
  }
  for(const el of all('[name=kind],[name=preset],[name=reference]',modal))el.onchange=update
  m.preset.onchange=()=>{
   update()
   if(m.preset.value&&!m.name.value)m.name.value=m.preset.selectedOptions[0].textContent.slice(0,80)
  }
  update()
 }
 function preview(id){
  const r=asset('face',id)
  if(!r||!active(r))throw new Error('素材不可用，请刷新后再试。')
  const src=fileUrl(id)
  const media=r.media==='audio'?`<audio src="${src}" controls></audio>`:r.media==='image'?`<img src="${src}" alt="${esc(r.name)}">`:`<video src="${src}" controls playsinline></video>`
  open(r.name,`${media}<p class="hint">${esc(mediaHint(r))} · ${expireDate(r)} 到期</p>${notes(r)?`<p class="notice-box">${notes(r)}</p>`:''}`)
 }
 function proof(id){
  const isVoice=tab==='voices',r=asset(isVoice?'voice':'face',id)
  if(!r)return
  open(r.name,`<p class="hint">${esc(tags[isVoice?'voice':r.kind])} · ${expireDate(r)} 到期</p>
   ${isVoice?`<p>${r.reference?'声音参考 #'+Number(r.reference)+(r.voice_id?' · 音色编号 '+esc(r.voice_id):''):'音色编号 '+esc(r.voice_id)}</p>`:''}
   <div class="copy-text inset">${esc(r.proof)}</div>
   ${active(r)?'<p class="hint">撤销后不能用于新制作。已提交的外部任务和已发布内容需另行联系服务商处理。</p><button type="submit" class="btn danger">撤销授权</button>':''}`,async()=>{
    if(!confirm('确定撤销该授权？操作无法撤销。'))return false
    await post('/revoke',{kind:isVoice?'voice':'file',id:r.id})
    clearConsent()
    await refresh()
    toast('授权已撤销。')
   })
 }
 function watch(job){
  const verify=job.state==='verify'&&job.run
  open(job.title,`<video controls playsinline src="${videoUrl(job.video)}"></video>
   <div class="row between"><span class="tag">${esc(modeName[job.mode])}</span><a class="s-link" download href="${videoUrl(job.video)}">${icon('download')}下载成片</a></div>
   <div class="copy-text inset">${esc(job.script)}</div>
   ${verify?`<p class="hint">请完整观看，核对形象和声音授权、文案、口型、字幕及合成内容标识。审核通过后可转入发布页。</p>
   ${field('memo','核验说明','required maxlength="500" placeholder="记录核对结果及依据"')}
   <div class="row"><button class="btn" type="submit" value="reject">未通过</button>${submit('审核通过','approve',!job.active)}</div>`:''}`,
   verify?async(fd,action)=>{
    await api('/avatars/runs/'+job.run+'/verify',{method:'POST',body:{approve:action==='approve',memo:fd.get('memo')}})
    await refresh()
    toast('已保存审核结果。')
   }:null)
 }
 function payload(){
  return {face:voiceOnly()?null:Number(choices.face),mode,voice:mode==='render'?Number(choices.voice):null,audio:mode==='drive'?Number(choices.audio):null,
          product:Number(choices.product)||null,logo:Number(choices.logo)||null,items:items.map(x=>({title:x.title.trim(),script:x.script.trim()})),options:options()}
 }
 async function estimate(){
  const before=JSON.stringify(payload())
  const result=await post('/estimate',payload())
  if(dead||before!==JSON.stringify(payload()))return
  q('[data-ps-estimate]').textContent=`${result.count} 条 · 约 ${result.seconds} 秒 · 预计 ¥${(result.total_fen/100).toFixed(2)}。${(result.notes||[]).join(' ')}`
 }
 async function create(){
  const reason=blocker()
  if(reason||!f.confirmed.checked)throw new Error(reason||'请先确认用途和授权。')
  const body={...payload(),confirmed:true,...(commercial()?{budget:cents()}:{})}
  if(mode!=='pack'&&!confirm(`将 ${items.length} 条文案及所需素材提交至${data.provider_name||'数字人服务'}？${commercial()?`本地预算共 ¥${(items.length*cents()/100).toFixed(2)}，最终按平台账单扣费。`:''}`))return
  const snapshot=JSON.stringify(body)
  if(snapshot!==lastRequest){pendingId=requestId();lastRequest=snapshot}
  const result=await post('/jobs',{...body,client_id:pendingId})
  if(dead)return
  lastRequest=null
  clearConsent()
  toast(`已提交 ${result.ids.length} 条制作任务。`)
  jobFilter='all'
  await refresh()
  switchTab('jobs')
  root.scrollIntoView({block:'start'})
 }


 async function operate(task,control=null){
  if(dead||busy)return
  ++sequence
  busy=true
  if(control)control.disabled=true
  const locked=all('button[type=submit]:not(:disabled)',modal)
  for(const el of locked){el.disabled=true;el.classList.add('wait')}
  form.inert=true
  order()
  try{await task()}catch(e){if(!dead)toast(e.message||'操作失败，请刷新重试。','error')}
  finally{
   busy=false
   if(control&&control.isConnected)control.disabled=false
   for(const el of locked){el.disabled=false;el.classList.remove('wait')}
   form.inert=false
   if(!dead)capability()
  }
 }
 function use(id){
  const kind=tab==='voices'?'voice':filter
  const r=asset(kind,id)
  if(kind==='audio')changeMode('drive')
  if(kind==='voice'){
   if(data.provider==='selfhost')throw new Error('自建服务仅支持上传完整驱动录音。')
   changeMode('render')
  }
  if(kind==='face'&&mode==='pack'&&(r.media!=='video'||!r.metadata.audio))changeMode(data.provider==='selfhost'?'drive':'render')
  choices[kind]=String(id)
  clearConsent()
  switchTab('create')
  if(['product','logo'].includes(kind))q('.ps-options').open=true
  toast(`已选用${tags[kind]}。`)
 }
 function retry(job){
  const external=job.mode!=='pack'
  open('重新制作',`<p>重新提交《${esc(job.title)}》</p>
  <p class="hint">${external?'请先核实平台原任务及扣费。重新提交可能再次收费。':'使用原素材、文稿和包装参数重新制作。'}</p>
  <label class="row hint"><input type="checkbox" required>已确认原任务失败并核对授权和费用</label>${submit('确认重新制作')}`,async()=>{
   await post('/jobs/'+job.id+'/retry',{client_id:requestId(),confirmed:true})
   jobFilter='all'
   await refresh()
   toast('已重新提交。')
  })
 }
 async function act(button){
  const action=button.dataset.ps,id=button.dataset.id,job=data.jobs.find(x=>x.id===+id)
  switch(action){
   case 'cut':productPreview=!productPreview;return frame()
   case 'tab':return switchTab(id)
   case 'mode':return changeMode(id)
   case 'filter':filter=id;return library()
   case 'upload':return upload(id)
   case 'voice':return voice()
   case 'proof':return proof(id)
   case 'use':return use(id)
   case 'preview':return preview(id)
   case 'watch':return watch(job)
   case 'jobs':jobFilter=id;return jobs()
   case 'publish':return go('publish',{title:job.title,body:job.script,video_id:job.video})
   case 'recheck':
    await post('/jobs/'+job.id+'/recheck',{})
    await refresh()
    toast('正在查回原任务，没有重新下单。')
    return
   case 'retry':return retry(job)
   case 'script':return open(job.title,`<div class="row between"><span>任务 #${job.id} · ${esc(modeName[job.mode])}</span><span class="tag">${esc(statuses[job.state])}</span></div>
    ${job.mode!=='pack'?`<div class="hint">平台任务编号　${esc(job.remote||'暂无回执')}<br>${job.budget?'估算费用 ¥'+(job.estimate/100).toFixed(2)+' · 本地预算 ¥'+(job.budget/100).toFixed(2)+'<br>实际扣费以平台账单为准。':''}</div>`:''}
    ${job.message?`<p class="hint">${esc(job.message)}</p>`:''}<div class="copy-text inset">${esc(job.script)}</div>`)
   case 'close':return dialog.close()
   case 'cancel':
    if(!confirm('确认取消此任务？外部提交后只能停止本地接收，供应商可能继续制作并收费。'))return
    await post('/jobs/'+job.id+'/cancel',{})
    await refresh()
    toast('已提交取消请求。')
    return
   case 'refresh':return refresh()
   case 'check':{
    const box=q('[data-ps-check]')
    box.hidden=false
    box.textContent='正在检查数字人服务连接…'
    try{
     const r=await api('/presenter/check')
     box.textContent=r.message
     box.classList.toggle('warning',!r.ready)
    }catch(e){box.textContent=e.message;box.classList.add('warning')}
    return
   }
   case 'estimate':return estimate()
   case 'draft':
    return open('按产品资料生成口播文案',`<p class="hint">本机文案规则可用。配置大模型时会按服务配置处理下面的产品信息。生成后可人工改写。此步骤不生成音频、口型或视频。</p>${field('brief','产品信息和创作要求','required maxlength="3000" placeholder="介绍产品、目标客户、卖点和期望时长"}')}${submit('生成并填入草稿')}`,async fd=>{
      const answer=await api('/generate',{method:'POST',body:{kind:'content',prompt:fd.get('brief').trim(),options:{platform:'视频号'}}})
      if(answer.blocked)throw new Error(answer.text)
      const part=name=>{const match=answer.text.match(new RegExp('【'+name+'】\\s*([\\s\\S]*?)(?=【(?:标题|口播|分镜|发布文案)】|$)'));return match?match[1].trim():''}
      const title=part('标题').slice(0,100),script=part('口播')
      if(!title||!script||script.length>600)throw new Error('没有取得符合口播要求的文案。请重试或精简产品说明。')
      items[index]={title,script}
      clearConsent()
      await refresh()
      sync()
      toast('已生成文案草稿。请核对再估价和提交。')
    })
   case 'options':
    q('.ps-options').open=true
    q('.ps-options').scrollIntoView({block:'nearest'})
    return
   case 'item':index=+id;return sync()
   case 'more':
   case 'duplicate':
    if(items.length>=10||mode!=='render')return
    items.push(action==='more'?{title:'',script:''}:{...items[index]})
    index=items.length-1
    clearConsent()
    return sync()
   case 'remove':
    if(items.length<=1||!confirm('移除当前这条文案？'))return
    items.splice(index,1)
    index=Math.min(index,items.length-1)
    clearConsent()
    return sync()
  }
 }
 q('.ps-work').onclick=e=>{
  const b=e.target.closest('[data-ps]')
  if(!b||b.disabled||busy)return
  e.preventDefault()
  operate(()=>act(b),b)
 }
 form.onsubmit=e=>{e.preventDefault();operate(create)}
 modal.onsubmit=e=>{
  e.preventDefault()
  if(!dialogAction)return
  const data=new FormData(modal),action=e.submitter?.value
  operate(async()=>{
   const close=await dialogAction(data,action)
   if(close!==false)dialog.close()
  })
 }
 dialog.oncancel=e=>{if(busy)e.preventDefault()}
 dialog.onclose=()=>{dialogAction=null;modal.replaceChildren()}
 const input=e=>{
  const el=e.target
  if(el.form!==form||busy)return
  if(el.name==='confirmed'){order();return}
  if(el.name!=='budget')clearConsent()
  else f.confirmed.checked=false
  if(el.name==='layout'){selectSources();sync();capability();return}
  if(Object.hasOwn(choices,el.name)){
   choices[el.name]=el.value
   selectSources()
  }else{
   items[index]={title:f.title.value,script:f.script.value}
   frame()
  }
 }
 q('.ps-work').addEventListener('input',input)
 sync()
 switchTab('create')
 queue()
 return ()=>{
  dead=true
  clearTimeout(timer)
  dialog.close()
  modal.replaceChildren()
  all('video,audio').forEach(v=>v.pause())
 }

}
