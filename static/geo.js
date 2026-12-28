// The journal stores human observations. Saving a post never publishes anything.
export async function geo(root,{api,esc,fmt,toast,go,icons}){
 const $=selector=>root.querySelector(selector)
 const read=path=>api('/geo'+path)
 const save=(path,body,method='POST')=>api('/geo'+path,{method,body})
 const btn=(action,title,css='btn')=>`<button type="button" data-geo="${action}" class="${css}">${title}</button>`
 const remove=(type,id)=>btn('delete/'+type+'/'+id,'删除','flat danger')
 const rate=(value,total)=>total?(100*value/total).toFixed(1)+'%':'—'
 const option=(value,label,selected)=>`<option value="${esc(value)}" ${String(value)===String(selected)?'selected':''}>${esc(label)}</option>`
 const link=target=>`<a href="${esc(target)}" target="_blank" rel="noopener noreferrer">${esc(target)}</a>`
 const field=(title,name,attrs='')=>`<label class="field">${title}<input name="${name}" ${attrs}></label>`
 const values=selector=>Object.fromEntries(new FormData($(selector)))
 const tip='仅统计手动录入或导入的问答样本。样本中的提及和引用不能代表平台排名。'
 let index,id,report,filters={},page=1,questionID=0,busy=false
 root.className='geo-view stack'

 async function start(wanted){
  index=await read('')
  id=wanted??index.brands[0]?.id??0
  filters={};page=1;questionID=0
  if(id)return load()
  root.innerHTML=`<div class="split"><form id="brand-form" class="card pad stack"><h2>新建品牌追踪</h2>
   ${field('品牌名称','name','maxlength="64" required placeholder="如，晨露咖啡"')}
   ${field('常用别名','aliases','placeholder="多个名称用逗号分隔"')}
   ${field('官网域名','domains','placeholder="如 example.com，多个用逗号分隔"')}
   ${field('竞品品牌','competitors','placeholder="填写需要比对的品牌名称，用逗号分隔"')}
   <div class="row">${btn('create','开始追踪','btn primary')}${index.brands.length?btn('cancel','返回'):''}</div></form>
   <section class="card pad stack"><h3>如何记录变化</h3>
    <div class="inset"><strong>1 · 保留固定问题</strong><p class="hint">将客户实际会问的问题归入主题，后续可一键带到 GEO 问答创作页。</p></div>
    <div class="inset"><strong>2 · 保存回答原文</strong><p class="hint">记录平台、日期、答案和来源链接。登记已发布文章后，可核对具体文章的引用。</p></div>
    <div class="inset"><strong>3 · 对比两个时期</strong><p class="hint">选择相同问题和平台，看提及率与官网引用率的变化。${tip}</p></div>
   </section></div>`
 }
 function metric(title,get,disabled=false){
  const {current:c,previous:p}=report.summary
  const value=get(c),prior=get(p)
  const change=c.count&&p.count&&!disabled?100*(value/c.count-prior/p.count):null
  const delta=change===null?'暂无可比数据':(change>0?'+':'')+change.toFixed(1)+' 个百分点'
  return `<div class="card pad stack thin"><h3>${esc(title)}</h3>
   <div class="row between"><b class="geo-rate">${disabled?'—':rate(value,c.count)}</b><span class="hint">${disabled?'请配置域名':value+' / '+c.count+' 条'}</span></div>
   <div class="geo-bar"><i style="width:${c.count?100*value/c.count:0}%"></i></div>
   <div class="row between hint">上期 ${disabled?'—':rate(prior,p.count)}<span class="tag gray">${delta}</span></div></div>`
 }
 function questions(){
  const {questions:qs}=report
  const day=field('日期','day','type="date" required value="'+index.today+'" max="'+index.today+'"')
  return `<section class="card pad stack"><div class="row between"><h3>问题库 · ${qs.length}</h3>
   ${qs.length?btn('add-more','＋ 录入问题','flat'):''}</div>
   <form id="geo-questions" class="stack thin" ${qs.length?'hidden':''}>
   ${field('主题','topic','maxlength="64" placeholder="如，设备选购"')}
   <label class="field">目标客户可能会问<textarea name="text" required placeholder="每行一个问题，同一品牌自动去重"></textarea></label>
   <div>${btn('questions','添加问题','btn primary')}</div></form>
   ${qs.length?`<label class="field">为哪个问题登记内容<select id="geo-question">${qs.map(r=>option(r.id,r.topic+' · '+r.question,questionID)).join('')}</select></label>
   <div class="row">${btn('write','创作 GEO 问答')}${btn('drop-q','删除问题','flat danger')}</div>
   <div class="tabs-flow">${['回答样本','批量导入','发布登记'].map((title,n)=>btn('tab'+n,title,n?'':'on')).join('')}</div>
   <form id="geo-tab0" class="stack thin">
    <div class="grid2">${day}${field('问答平台','engine','maxlength="64" required placeholder="搜索平台或模型名"')}</div>
    <label class="field">回答原文<textarea required rows="4" name="answer" maxlength="16000" placeholder="粘贴有权留存的实际回答"></textarea></label>
    ${field('回答引用的页面','citations','placeholder="完整网址，多个用空格分隔"')}
    ${field('公开样本链接','source','type="url" placeholder="可选，请勿粘贴私密分享地址"')}
    <div>${btn('record','记录样本','btn primary')}</div>
   </form>
   <form id="geo-tab1" class="stack thin" hidden>
    <p class="hint">当前问题的 UTF-8 CSV，每批最多 200 行。表头包括日期、平台、回答原文、引用链接、样本链接。多条引用用空格分隔。</p>
    <input type="file" id="geo-file" accept=".csv" aria-label="选择问答样本表">
    <div class="row">${btn('import','导入样本','btn primary')}${btn('template','下载空模板','flat')}</div>
   </form>
   <form id="geo-tab2" class="stack thin" hidden>
    <p class="hint">用于登记已发布内容，保存不会向外部平台发送请求。</p>
    <div class="grid2">${day}${field('发布渠道','platform','required maxlength="64"')}</div>
    ${field('文章标题','title','required maxlength="180"')}
    ${field('公开作品网址','url','type="url" required placeholder="https://"')}
    <div>${btn('post','保存发布记录','btn primary')}</div>
   </form>`:''}
  </section>`
 }
 function journal(){
  const {details,total,posts}=report
  return `<div class="stack"><section class="card pad stack"><h3>两期样本 · ${total}</h3>
  ${details.map(r=>`<details class="geo-entry"><summary><span class="row"><b>${esc(r.engine)}</b>
   <span class="hint">${r.period==='current'?'本期':'上期'} · ${r.day}</span>${r.mentions.length?'<span class="tag">品牌提及</span>':''}
   ${r.owned.length?'<span class="tag gold">官网引用</span>':''}</span>
   <span class="geo-preview">${esc(r.answer.slice(0,100))}</span></summary>
   <div class="stack thin inset"><strong>${esc(r.text)}</strong><div class="copy-text">${esc(r.answer)}</div>
   <p class="hint">匹配名称 · ${esc([...r.mentions,...r.competitors].join('、')||'无')}</p>
   ${r.citations.map(t=>`<p>${r.owned.includes(t)?'官网':'引用'} · ${link(t)}</p>`).join('')}
   ${r.source?'样本 · '+link(r.source):''}<div class="row between hint">记录人 · ${esc(r.author)}${remove('observations',r.id)}</div></div></details>`).join('')||'<p class="hint">此范围暂时没有样本。登记实际问答后，可在此核对原文。</p>'}
   ${total>20?`<div class="row right">${page>1?btn('prev','上一页'):''} 第 ${page} 页 ${page*20<total?btn('next','下一页'):''}</div>`:''}
   </section><section class="card pad stack"><h3>发布记录 · ${posts.length}</h3>
   <p class="hint">显示所选问题的历次发布。引用数只统计本期样本中发布当日及之后完全匹配该网址的记录。</p>
   ${posts.map(r=>`<div class="geo-entry"><strong>${esc(r.title)}</strong><p class="hint">${esc(r.text)}</p>
    <p>${link(r.url)}</p><div class="row between hint">${r.day} · ${esc(r.platform)} · 引用 ${r.matches} 次 ${remove('posts',r.id)}</div></div>`).join('')}
   </section></div>`
 }
 async function load(){
  const path='/brands/'+id+'?'+new URLSearchParams({...filters,page})
  report=await read(path)
  const {brand:b,dates:d,engines,questions:qs,summary:s}=report
  if(!qs.some(q=>q.id===questionID))questionID=qs[0]?.id||0
  root.innerHTML=`<section class="card pad stack">
   <div class="row between"><select id="geo-switch" aria-label="切换品牌">${index.brands.map(r=>option(r.id,r.name+' · '+r.creator,id)).join('')}</select>
   <div class="row">${btn('new','＋ 新建追踪') } ${remove('brands',id)}</div></div>
   <div class="hint">别名 · ${esc(b.aliases.join('、')||'无')}　官网 · ${esc(b.domains.join('、')||'未设置')}　竞品 · ${esc(b.competitors.join('、')||'无')}</div>
   <form id="geo-filters" class="grid4">
    ${field('起始日期','start','type="date" required value="'+d.start+'" max="'+index.today+'"')}
    ${field('结束日期','end','type="date" required value="'+d.end+'" max="'+index.today+'"')}
    <label class="field">问答平台<select name="engine"><option value="">全部平台</option>${engines.map(e=>option(e,e,filters.engine)).join('')}</select></label>
    <label class="field">统计问题<select name="qid"><option value="0">全部问题</option>${qs.map(q=>option(q.id,q.question,filters.qid)).join('')}</select></label>
   </form>
   <div class="row">${btn('filter','更新对比','btn primary')}<a class="btn" href="/api/geo${esc(path)}&amp;export=true" download>导出报告</a>
    <span class="hint">本期 ${s.current.count} 条 · 上期 ${d.previous} 至 ${d.previous_end} 共 ${s.previous.count} 条</span></div><p class="hint">${tip}</p>
   </section>
   <div class="geo-metrics">${metric(b.name+' · 提及率',r=>r.mentions)}${metric('官网引用率',r=>r.citations,!b.domains.length)}
   ${b.competitors.map(name=>metric(name+' · 提及率',r=>r.competitors[name])).join('')}</div>
   <div class="grid2">${questions()}${journal()}</div>`
  icons()
 }
 async function action(a,el){
  if(a==='new')return start(0)
  if(a==='cancel')return start()
  if(a==='switch')return start(Number(el.value))
  if(a==='create')return start((await save('/brands',values('#brand-form'))).id)
  if(a==='add-more'){$('#geo-questions').hidden=!$('#geo-questions').hidden;return}
  if(a==='questions'){
   const r=await save('/brands/'+id+'/questions',values('#geo-questions'))
   toast('新增 '+r.added+' 个问题');questionID=0;return load()
  }
  if(a==='filter'){filters=values('#geo-filters');page=1;return load()}
  if(a==='next'||a==='prev'){page+=a==='next'?1:-1;return load()}
  if(a==='drop-q')a='delete/questions/'+questionID
  if(a.startsWith('delete/')){
   if(!confirm('删除这条记录？删除品牌或问题时会一并清除其下的样本与发布记录。'))return
   await save(a.slice(6),{},'DELETE')
   if(a.includes('brands'))return start()
   filters={};page=1;return load()
  }
  if(a.startsWith('tab')){
   for(let n=0;n<3;n++){
    $('#geo-tab'+n).hidden=a!=='tab'+n
    $('[data-geo="tab'+n+'"]').classList.toggle('on',a==='tab'+n)
   }
   return
  }
  if(a==='template'){
   const anchor=document.createElement('a')
   anchor.download='品牌问答样本.csv'
   anchor.href=URL.createObjectURL(new Blob(['\ufeff日期,平台,回答原文,引用链接,样本链接\r\n'],{type:'text/csv'}))
   anchor.click();setTimeout(()=>URL.revokeObjectURL(anchor.href),2000);return
  }
  const path='/questions/'+questionID
  if(a==='write'){
   const q=report.questions.find(x=>x.id===questionID)
   return go('writing',{kind:'geo',platform:'企业官网',prompt:report.brand.name+' · '+q.topic+'\n'+q.question})
  }
  if(a==='post'){
   await save(path+'/posts',values('#geo-tab2'));toast('已保存发布记录')
  }else{
   let body
   if(a==='import'){
    const f=$('#geo-file').files[0]
    if(!f||f.size>900000)throw new Error('请选择不超过 900 KB 的 UTF-8 CSV 文件')
    body={csv:await f.text()}
   }else body=values('#geo-tab0')
   const r=await save(path+'/observations',body)
   toast('已记录 '+r.added+' 条，跳过重复 '+r.skipped+' 条。统计以所选日期范围为准。')
  }
  page=1;return load()
 }
 async function run(a,el){
  if(busy||el.form&&!el.form.reportValidity())return
  busy=true;el.disabled=true
  try{await action(a,el)}catch(e){toast(e.message,'error')}finally{busy=false;el.disabled=false}
 }
 root.onclick=e=>{const el=e.target.closest('[data-geo]');if(el)run(el.dataset.geo,el)}
 root.onsubmit=e=>e.preventDefault()
 root.onchange=e=>{
  if(e.target.id==='geo-switch')run('switch',e.target)
  if(e.target.id==='geo-question')questionID=Number(e.target.value)
 }
 await start()
}
