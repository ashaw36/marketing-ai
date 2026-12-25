const kindName={image:'图片',video:'视频',audio:'音频'}
const categoryName={other:'其他',scene:'场景',person:'人物',product:'产品',brand:'品牌',reference:'参考',music:'音乐',voice:'旁白'}
const itemName={brand:'品牌信息',copy:'文案片段',reference:'参考内容',template:'模板'}
const modeName={semantic:'AI 语义混剪',product:'产品展示混剪',template:'模板混剪',beat:'音乐卡点混剪',presenter:'真人口播混剪',avatar:'已授权数字人视频混剪',custom:'自定义分镜混剪'}
const escText=(esc,v)=>esc(String(v??''))
const assetUrl=id=>'/api/projects/assets/'+Number(id)+'/file'

export async function assets(root,ctx){return mount(root,ctx,true)}
export async function remix(root,ctx){return mount(root,ctx,false)}

async function mount(root,ctx,onlyAssets){
 const {api,esc,icon,icons,toast,go,params={}}=ctx
 const $=s=>root.querySelector(s),all=s=>[...root.querySelectorAll(s)]
 let data,working=false,plans=[],notes=[],selected=new Set((params.assets||[]).map(Number)),view=onlyAssets?'library':'make',editItem=null
 try{data=await api('/remix')}catch(e){root.innerHTML='<section class="card empty-flow"><strong>素材库暂不可用</strong>'+esc(e.message)+'</section>';return}
 let media=data.assets||[],items=data.items||[]
 const available=()=>media.filter(a=>selected.has(Number(a.id))&&a.kind!=='audio')
 const preview=a=>a.kind==='image'?'<img loading="lazy" src="'+assetUrl(a.id)+'" alt="'+esc(a.name)+'">':a.kind==='video'?'<video preload="metadata" muted playsinline src="'+assetUrl(a.id)+'"></video>':'<div class="jw-audio-mark">'+icon('audio-lines')+'</div>'
 function itemForm(){
  const v=editItem||{kind:'brand',name:'',text:''}
  return '<form data-item-form class="card inset stack"><div class="row between"><h3>'+(editItem?'编辑文字素材':'新增文字素材')+'</h3>'+(editItem?'<button type="button" class="flat" data-item-new>新增</button>':'')+'</div><div class="grid2"><label class="field">类型<select name="kind">'+Object.entries(itemName).map(([k,n])=>'<option value="'+k+'" '+(v.kind===k?'selected':'')+'>'+n+'</option>').join('')+'</select></label><label class="field">名称<input name="name" maxlength="100" required value="'+esc(v.name)+'"></label></div><label class="field">内容<textarea name="text" rows="5" maxlength="6000" required>'+esc(v.text)+'</textarea></label><div class="row"><button class="btn primary" type="submit">保存文字素材</button>'+(editItem?'<button type="button" class="flat danger" data-item-delete="'+Number(v.id)+'">删除</button>':'')+'</div></form>'
 }
 function mediaLibrary(){
  const list=media.map(a=>{
   const info=a.analysis
   const tags=(info?.tags||[]).slice(0,5).map(t=>'<span class="tag gray">'+esc(t)+'</span>').join('')
   return '<article class="jw-media-card"><label class="jw-media-preview"><input type="checkbox" data-asset-check="'+Number(a.id)+'" '+(selected.has(Number(a.id))?'checked':'')+'><span>'+preview(a)+'</span></label><div class="jw-media-info"><div class="row between"><b>'+esc(a.name)+'</b><span class="tag">'+(kindName[a.kind]||'媒体')+'</span></div><div class="quiet">'+(info?'质量 '+Number(info.quality||0)+' / 100 · '+(categoryName[info.category]||'待分类'):'待分析 · '+(a.metadata?.duration?Number(a.metadata.duration).toFixed(1)+' 秒':'已登记'))+'</div><div class="row jw-tags">'+(tags||'<span class="quiet">暂无标签</span>')+'</div>'+(info?.notes?.length?'<p class="quiet">'+esc(info.notes.join(' · '))+'</p>':'')+'<div class="row"><button type="button" class="btn sm" data-analyze="'+Number(a.id)+'">'+(info?'重新分析':'分析素材')+'</button><button type="button" class="btn sm" data-tag="'+Number(a.id)+'">标签与分类</button><button type="button" class="flat danger" data-remove="'+Number(a.id)+'">移除</button></div></div></article>'
  }).join('')
  return '<div class="row between"><div><h3>媒体素材</h3><p class="hint">上传时确认有权使用。自动分析可提取切镜、画面质量、重复项和可用文字线索，仍需人工检查。</p></div><button class="btn" data-nav="projects">上传或整理素材</button></div><div class="jw-media-grid">'+(list||'<div class="empty-flow"><strong>还没有媒体素材</strong>先上传有权使用的图片、视频或音频，再回来分析和混剪。<button type="button" class="btn" data-nav="projects">去素材工程上传</button></div>')+'</div><section class="stack" style="margin-top:20px"><div class="row between"><div><h3>品牌、文案与参考资料</h3><p class="hint">为团队保存可复用的品牌事实、文案片段、已获授权的参考内容和模板。</p></div></div>'+itemForm()+'<div class="jw-item-grid">'+(items.map(i=>'<article class="card inset"><div class="row between"><span class="tag">'+(itemName[i.kind]||'文字')+'</span><button class="flat" data-item-edit="'+Number(i.id)+'">编辑</button></div><b>'+esc(i.name)+'</b><p class="copy-text">'+esc(i.text)+'</p></article>').join('')||'<p class="quiet">暂无文字素材。</p>')+'</div></section>'
 }
 function assetChooser(){
  const rows=media.filter(a=>a.kind!=='audio')
  return '<div class="jw-choice-grid">'+(rows.map(a=>'<label class="jw-choice"><input type="checkbox" data-asset-check="'+Number(a.id)+'" '+(selected.has(Number(a.id))?'checked':'')+'><span>'+preview(a)+'</span><span class="jw-choice-copy"><b>'+esc(a.name)+'</b><small>'+(a.analysis?'质量 '+Number(a.analysis.quality||0)+' · '+(categoryName[a.analysis.category]||'已分析'):'尚未分析，可先分析')+'</small></span></label>').join('')||'<div class="empty-flow"><strong>先添加企业素材</strong>图片和视频素材上传后会出现在这里。<button type="button" class="btn" data-nav="assets">打开智能素材库</button></div>')+'</div>'
 }
 function planCard(entry,n){
  const c=entry.content, shots=c.scenes||[]
  return '<article class="card pad stack jw-plan" data-plan="'+n+'"><div class="row between"><label class="field jw-plan-title">方案标题<input data-title maxlength="100" value="'+esc(entry.title)+'"></label><label class="row jw-include"><input type="checkbox" data-include checked>纳入本批</label></div><div class="row"><span class="tag">'+(modeName[c.mode]||'混剪')+'</span><span class="tag gray">'+shots.length+' 幕 · '+c.seconds+' 秒</span><span class="tag gray">'+(c.transition==='cut'?'硬切':c.transition==='fade'?'淡入淡出':'闪白')+'</span></div><div class="jw-scenes">'+shots.map((s,i)=>{const a=media.find(x=>Number(x.id)===Number(s.asset));return '<article class="jw-scene"><div class="jw-scene-preview">'+(a?preview(a):'<span>素材已移除</span>')+'</div><div class="jw-scene-detail"><div class="row between"><b>第 '+(i+1)+' 幕</b><span class="quiet">'+esc(s.reason||'素材匹配')+'</span></div><label class="field">字幕<textarea data-caption="'+i+'" rows="2" maxlength="500">'+esc(s.caption||'')+'</textarea></label><div class="row between"><label class="field jw-seconds">镜头时长（秒）<input data-seconds="'+i+'" type="number" min="1" max="180" value="'+Number(s.seconds||1)+'"></label><button type="button" class="btn sm" data-rematch="'+i+'">重新匹配本幕</button></div><p class="quiet">'+esc(a?.name||'素材不可用')+' · '+esc(a?.analysis?.category?categoryName[a.analysis.category]||a.analysis.category:'请预览确认')+'</p></div></article>'}).join('')+'</div><p class="quiet">成片总时长 <b data-total>'+Number(c.seconds||0)+'</b> 秒 · 修改字幕或时长不会触碰其他镜头。</p></article>'
 }
 function workspace(){
  const audio=media.filter(a=>a.kind==='audio'),videos=media.filter(a=>a.kind==='video')
  return '<div class="stack jw-remix"><section class="card pad stack"><div class="row between"><div><div class="eyebrow">REAL ASSET · 分镜可审 · 局部替换</div><h2>AI 智能混剪</h2><p class="hint">从企业已上传并获授权的素材中匹配镜头。确认脚本和方案后再生成视频。</p></div><button class="btn" data-nav="assets">管理素材</button></div><div class="notice-box">匹配依据为素材文件名、标签、OCR/语音转写和规则评分。复杂物体及产品细节请人工复核。数字人混剪沿用你上传的带声口播素材，不会新合成数字人。</div><div class="jw-remix-grid"><section class="card inset stack"><h3>1 选择素材与创作要求</h3><label class="field">视频标题<input data-title-input maxlength="100" value="'+esc(params.title||'产品短视频')+'"></label><label class="field">口播或分镜脚本<textarea data-script rows="8" maxlength="6000" placeholder="一段脚本可以生成多幕。例如每行一句，说明产品、场景、使用方式和咨询引导。">'+esc(params.script||'')+'</textarea></label><p class="hint">分镜字幕会按脚本切分，可以逐幕修改。只使用企业提供的信息。没有真实性依据的价格与效果须在发布前核实。</p>'+assetChooser()+'<div class="row"><button class="btn" data-analyze-selected>分析已选素材</button><label class="row hint"><input type="checkbox" data-ocr>包含图片文字识别</label><label class="row hint"><input type="checkbox" data-asr>包含语音转写</label></div></section><section class="card inset stack"><h3>2 设置混剪规则</h3><label class="field">混剪模式<select data-mode>'+Object.entries(modeName).map(([k,n])=>'<option value="'+k+'">'+n+'</option>').join('')+'</select></label><label class="field" data-template-wrap hidden>模板<select data-template><option value="story">场景 → 产品 → 品牌</option><option value="show">产品 → 场景 → 产品</option><option value="qa">真人 → 产品 → 真人</option></select></label><div class="grid2"><label class="field">单镜头时长（秒）<input data-shot type="number" min="1" max="15" value="3"></label><label class="field">生成方案数<input data-count type="number" min="1" max="8" value="1"></label></div><label class="field">素材重复上限<select data-repeat><option value="0">不设额外限制</option>'+[1,2,3,4].map(n=>'<option value="'+n+'">同一素材最多 '+n+' 次</option>').join('')+'</select></label><div class="grid2"><label class="field">转场<select data-transition><option value="cut">硬切</option><option value="fade">淡入淡出</option><option value="flash">闪白</option></select></label><label class="field">字幕样式<select data-subtitle><option value="box">底色字幕</option><option value="outline">描边</option><option value="accent">重点色</option><option value="none">不烧录字幕</option></select></label></div><label class="row hint"><input type="checkbox" data-original>保留已选视频素材中的原声</label>'+assetSelect('音乐卡点音轨',audio,'music')+assetSelect('普通旁白音轨',audio,'voice')+assetSelect('授权口播视频',videos,'anchor')+assetSelect('企业 Logo',media.filter(a=>a.kind==='image'),'logo')+assetSelect('片头素材',media.filter(a=>a.kind!=='audio'),'intro')+assetSelect('片尾素材',media.filter(a=>a.kind!=='audio'),'outro')+'<p class="hint">音乐卡点仅使用你选择的音频，根据音量变化靠近切点。系统不生成音乐。口播混剪会持续使用所选原声视频的音轨。</p><button class="btn primary" data-plan>生成并预览分镜</button></section></div></section><section class="stack" data-plan-results></section></div>'
 }
 function assetSelect(label,rows,key){return '<label class="field">'+label+'<select data-extra="'+key+'"><option value="">不使用</option>'+rows.map(a=>'<option value="'+Number(a.id)+'">'+esc(a.name)+'</option>').join('')+'</select></label>'}
 function paint(){
  root.innerHTML='<div class="stack jw-remix-page"><div class="tabs-flow"><button type="button" data-view="make" class="'+(view==='make'?'on':'')+'">混剪制作</button><button type="button" data-view="library" class="'+(view==='library'?'on':'')+'">素材管理</button></div>'+(view==='library'?'<section class="card pad stack">'+mediaLibrary()+'</section>':workspace())+'</div>'
  if(view==='make'){
   const select=$('[data-mode]'),wrap=$('[data-template-wrap]')
   select.onchange=()=>{wrap.hidden=select.value!=='template';icons()}
   $('[data-plan]').onclick=makePlan
   $('[data-analyze-selected]').onclick=analyzeSelected
   const result=$('[data-plan-results]')
   result.innerHTML=plans.length?'<div class="row between"><div><h3>3 检查并确认</h3><p class="hint">可以直接编辑字幕、调整时长，只重匹配不合适的镜头。勾选需要生成的方案。</p></div><button class="btn primary" data-export>确认并加入作品队列</button></div><div class="quiet">'+plans.length+' 个方案 · '+(notes.length?esc(notes.join(' · ')):'暂无提醒')+'</div>'+plans.map(planCard).join(''):''
   result.querySelector('[data-export]')?.addEventListener('click',exportPlans)
   result.oninput=e=>{const card=e.target.closest('[data-plan]');if(!card)return;const entry=plans[Number(card.dataset.plan)];if(e.target.matches('[data-title]'))entry.title=e.target.value;if(e.target.matches('[data-caption]'))entry.content.scenes[Number(e.target.dataset.caption)].caption=e.target.value;if(e.target.matches('[data-seconds]')){const i=Number(e.target.dataset.seconds),v=Math.max(1,Math.min(180,Number(e.target.value)||1));entry.content.scenes[i].seconds=v;entry.content.seconds=entry.content.scenes.reduce((n,s)=>n+Number(s.seconds),0);card.querySelector('[data-total]').textContent=entry.content.seconds}}
   result.onclick=async e=>{const b=e.target.closest('[data-rematch]');if(!b)return;const card=b.closest('[data-plan]'),entry=plans[Number(card.dataset.plan)],index=Number(b.dataset.rematch);b.disabled=true;try{const r=await api('/remix/rematch',{method:'POST',body:{plan:entry,index,assets:[...selected]}});entry.content.scenes[index]=r.scene;entry.content.seconds=entry.content.scenes.reduce((n,s)=>n+s.seconds,0);paint();toast('已替换这一幕，其他镜头保持不变')}catch(err){toast(err.message,'error')}finally{b.disabled=false}}
  }
  root.querySelectorAll('[data-asset-check]').forEach(b=>b.onchange=()=>{const id=Number(b.dataset.assetCheck);if(b.checked)selected.add(id);else selected.delete(id)})
  root.querySelectorAll('[data-view]').forEach(b=>b.onclick=()=>{view=b.dataset.view;paint()})
  root.querySelectorAll('[data-nav]').forEach(b=>b.onclick=()=>go(b.dataset.nav))
  root.querySelector('[data-item-new]')?.addEventListener('click',()=>{editItem=null;paint()})
  root.querySelector('[data-item-form]')?.addEventListener('submit',saveItem)
  root.querySelectorAll('[data-item-edit]').forEach(b=>b.onclick=()=>{editItem=items.find(i=>Number(i.id)===Number(b.dataset.itemEdit));paint()})
  root.querySelector('[data-item-delete]')?.addEventListener('click',deleteItem)
  root.querySelectorAll('[data-analyze]').forEach(b=>b.onclick=()=>analyze([Number(b.dataset.analyze)],false,false,b))
  root.querySelectorAll('[data-tag]').forEach(b=>b.onclick=()=>editAsset(Number(b.dataset.tag)))
  root.querySelectorAll('[data-remove]').forEach(b=>b.onclick=()=>removeAsset(Number(b.dataset.remove)))
  icons()
 }
 async function saveItem(e){e.preventDefault();const b=e.submitter;b.disabled=true;try{const form=Object.fromEntries(new FormData(e.currentTarget));if(editItem)form.id=editItem.id;const saved=await api('/remix/items',{method:'POST',body:form});const ix=items.findIndex(x=>x.id===saved.id);if(ix<0)items.unshift(saved);else items[ix]=saved;editItem=null;view='library';paint();toast('文字素材已保存')}catch(err){toast(err.message,'error')}finally{b.disabled=false}}
 async function deleteItem(e){const id=Number(e.currentTarget.dataset.itemDelete);if(!confirm('删除这条文字素材？'))return;try{await api('/remix/items/'+id,{method:'DELETE'});items=items.filter(x=>Number(x.id)!==id);editItem=null;paint();toast('已删除')}catch(err){toast(err.message,'error')}}
 async function analyze(ids,transcribe,ocr,button){if(working)return;const title=$('[data-title-input]')?.value||params.title||'',script=$('[data-script]')?.value||params.script||'';working=true;if(button)button.disabled=true;try{const r=await api('/remix/analyze',{method:'POST',body:{assets:ids,transcribe,ocr}});for(const a of r.assets){const i=media.findIndex(x=>x.id===a.id);if(i>=0)media[i]=a}params.title=title;params.script=script;paint();toast('素材分析完成，请人工预览确认')}catch(e){toast(e.message,'error')}finally{working=false;if(button?.isConnected)button.disabled=false}}
 async function analyzeSelected(){const ids=[...selected];if(!ids.length)return toast('先选择一项或多项媒体素材','error');await analyze(ids,$('[data-asr]').checked,$('[data-ocr]').checked,$('[data-analyze-selected]'))}
 async function editAsset(id){
  const a=media.find(x=>Number(x.id)===id)
  if(!a)return
  const dialog=document.createElement('dialog')
  dialog.className='jw-edit-dialog'
  dialog.innerHTML='<form class="stack"><div class="row between"><h3>素材标签与分类</h3><button type="button" class="flat" data-close>关闭</button></div><p class="hint">标签应描述素材中可核实的场景、人物或产品信息。</p><label class="field">分类<select name="category">'+Object.entries(categoryName).map(([k,v])=>'<option value="'+k+'" '+(a.analysis?.category===k?'selected':'')+'>'+v+'</option>').join('')+'</select></label><label class="field">标签（用逗号分隔）<input name="tags" maxlength="1000" value="'+esc((a.analysis?.tags||[]).join('，'))+'"></label><div class="row"><button class="btn primary" type="submit">保存标签</button></div></form>'
  root.append(dialog);dialog.showModal()
  dialog.querySelector('[data-close]').onclick=()=>dialog.close()
  dialog.onclose=()=>dialog.remove()
  dialog.querySelector('form').onsubmit=async e=>{
   e.preventDefault();const button=e.submitter;button.disabled=true
   const values=Object.fromEntries(new FormData(e.currentTarget))
   try{
    const result=await api('/remix/assets/'+id,{method:'POST',body:{tags:values.tags.split(/[，,]/).map(x=>x.trim()).filter(Boolean),category:values.category}})
    media=media.map(x=>Number(x.id)===id?result:x);dialog.close();paint();toast('标签已更新')
   }catch(err){toast(err.message,'error');button.disabled=false}
  }
 }
 async function removeAsset(id){const a=media.find(x=>Number(x.id)===id);if(!confirm('移除「'+(a?.name||'素材')+'」？若已有视频工程引用，系统会阻止删除。'))return;try{await api('/projects/assets/'+id,{method:'DELETE'});media=media.filter(x=>Number(x.id)!==id);selected.delete(id);paint();toast('素材已移除')}catch(e){toast(e.message,'error')}}
 async function makePlan(e){
  if(working)return
  const ids=[...selected]
  if(!ids.length)return toast('先选择至少一项图片或视频素材','error')
  const title=$('[data-title-input]').value.trim(),script=$('[data-script]').value.trim()
  if(!title||!script)return toast('请填写视频标题和口播或分镜脚本','error')
  const body={title,script,assets:ids,mode:$('[data-mode]').value,template:$('[data-template]').value,seconds:Number($('[data-shot]').value),count:Number($('[data-count]').value),repeat:Number($('[data-repeat]').value),transition:$('[data-transition]').value,subtitle:$('[data-subtitle]').value,original:$('[data-original]').checked}
  for(const s of all('[data-extra]'))if(s.value)body[s.dataset.extra]=Number(s.value)
  const button=e.currentTarget
  working=true;button.disabled=true
  try{
   const result=await api('/remix/plan',{method:'POST',body})
   plans=result.plans||[];notes=result.notes||[];paint()
   root.querySelector('[data-plan-results]')?.scrollIntoView({block:'start'})
   toast('分镜方案已生成，请逐幕核对')
  }catch(err){toast(err.message,'error')}
  finally{working=false;if(button.isConnected)button.disabled=false}
 }
 async function exportPlans(e){const chosen=[...root.querySelectorAll('.jw-plan')].filter(p=>p.querySelector('[data-include]')?.checked).map(p=>plans[Number(p.dataset.plan)]);if(!chosen.length)return toast('请勾选至少一个方案','error');if(!confirm('已检查所选方案、素材授权、字幕和时长？确认后会加入作品导出队列。'))return;e.currentTarget.disabled=true;try{const result=await api('/remix/exports',{method:'POST',body:{plans:chosen,confirmed:true}});toast('已加入 '+result.videos.length+' 条作品导出任务');go('works')}catch(err){toast(err.message,'error');e.currentTarget.disabled=false}}
 paint()
 return ()=>{working=false}
}
