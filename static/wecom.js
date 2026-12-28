import {salesCard} from './sales_assist.js'
// One reply per explicit confirmation. Never queue or retry an uncertain write.
export function wecom(root,ctx){
  const {api,icon,icons,esc,fmt,toast,user,go}=ctx
  const admin=user.role==='admin'
  const el=s=>root.querySelector(s)
  let current=0, result, version, closed=false, posting=false, refreshCount=0, detailCount=0
  const drafts=new Map()
  const empty=(title,text)=>'<div class="empty-flow kf-empty"><span class="s-icon">'+icon('messages-square')+'</span><h3>'+title+'</h3><p>'+text+'</p></div>'
  const statuses={accepted:'已受理',uncertain:'待核实',failed:'发送失败',sending:'提交中'}
  const setup=admin?'<button class="btn sm" data-config>'+icon('settings-2')+'接入设置</button>':''
  root.innerHTML='<div class="stack kf-wrap"><div class="row between"><div class="row"><span data-status></span><span class="quiet">人工确认后回复 · 每 8 秒刷新</span></div>'+
    '<div class="row"><button class="btn sm" data-refresh>'+icon('refresh-cw')+'刷新</button>'+setup+'</div></div>'+
    '<div class="notice-box warning" hidden role="status" data-alert></div>'+
    (admin?'<section class="card pad stack" data-settings hidden><div class="row between"><h3>接入微信客服</h3><button class="flat" data-contacts>'+icon('contact-round')+'企微客户联系</button></div>'+
      '<ol class="kf-steps"><li>在企业微信管理后台选择可调用微信客服接口的自建应用，配置可信 IP，并指定通过 API 管理的客服账号。</li>'+
      '<li>将企业 ID、自建应用 Secret、回调 Token 和 EncodingAESKey 写入服务器配置，启用微信客服并重启。密钥只保存在服务端。</li>'+
      '<li>将回调地址配置为企业 HTTPS 域名下的 <code>/api/wecom/callback</code>，订阅微信客服消息事件，再用测试账号主动发起咨询。</li></ol>'+
      '<div class="row between"><span class="quiet kf-note" data-checks></span><button class="btn sm" data-discover>'+icon('link')+'验证并读取账号</button></div>'+
      '<div data-accounts></div></section>':'')+
    '<section class="card kf-grid"><aside><div class="kf-list-head"><div class="row between"><h3>微信会话</h3><span class="quiet" data-total></span></div>'+
    '<input type="search" placeholder="搜索客户、客服账号、消息" aria-label="搜索微信客服会话"></div>'+
    '<div class="kf-list" aria-label="微信客服会话"></div></aside><div class="kf-detail">'+empty('选择客户','查看微信咨询，结合客户档案核对后再回复。')+'</div></section></div>'
  const find=el('input[type=search]'), panel=el('.kf-detail'), list=el('.kf-list')
  const open=()=>!closed && root.isConnected
  const warn=msg=>{el('[data-alert]').textContent=msg;el('[data-alert]').hidden=!msg}
  const selected=()=>result?.items.find(x=>x.id===current)
  function renderList(){
    if(!result)return
    const needle=find.value.trim().toLowerCase()
    const items=result.items.filter(x=>[x.name,x.last,x.account].join(' ').toLowerCase().includes(needle))
    el('[data-total]').textContent=items.length+' 个会话'
    const y=list.scrollTop
    list.innerHTML=items.map(x=>'<button class="kf-item" data-id="'+Number(x.id)+'" aria-pressed="'+(x.id===current)+'" '+(posting?'disabled':'')+'>'+
      '<span class="row between"><strong class="ellipsis">'+esc(x.name)+'</strong><span class="quiet">'+esc(fmt(x.updated))+'</span></span>'+
      '<span class="muted ellipsis">'+esc(x.last)+'</span><span class="row between quiet">'+esc(x.account)+
      (x.unread?'<span class="tag">'+Number(x.unread)+' 条未读</span>':'')+'</span></button>').join('')||
      empty(needle?'没有匹配的会话':'暂无微信咨询',needle?'换个关键词试试。':result.enabled?'客户发送新消息后，会话将在这里出现。':'开通接入后即可在此接待客户。')
    list.scrollTop=y
    icons()
  }
  function renderSettings(first){
    const ok=result.enabled && result.worker
    el('[data-status]').innerHTML='<span class="tag '+(ok?'':'gray')+'">'+(ok?'已配置':result.enabled?'同步暂停':'未启用')+'</span>'
    if(!admin)return
    if(first&&!ok)el('[data-settings]').hidden=false
    el('[data-checks]').textContent=result.mismatch?'企业 ID 与本机数据不匹配，请恢复原企业配置。':
      result.missing.length?'待配置 '+result.missing.join('、'):!result.enabled?'请检查 WECOM_KF_ENABLED 和回调密钥格式。':
      !result.worker?'后台同步已关闭，请检查 FLOW_WORKER。':'授权须通过平台验证，首次同步可读取最近 3 天的消息。'
    el('[data-discover]').disabled=!result.enabled
    el('[data-accounts]').innerHTML=result.accounts.map(x=>'<div class="row between kf-account"><div><strong>'+esc(x.name)+
      '</strong><div class="quiet">'+esc(x.error||(x.pending?'等待同步':x.synced?'最近同步 '+fmt(x.synced):'尚未同步'))+'</div></div>'+
      '<button class="btn sm" data-sync="'+Number(x.id)+'" '+(ok?'':'disabled')+'>'+icon('refresh-cw')+'同步消息</button></div>').join('')
  }
  function reset(){
    current=0;version=null;detailCount++
    panel.innerHTML=empty('选择客户','查看微信咨询，结合客户档案核对后再回复。')
    icons()
  }
  async function refresh(){
    const ticket=++refreshCount
    try{
      const info=await api('/wecom')
      if(!open()||refreshCount!==ticket)return
      const first=!result
      result=info
      warn('')
      if(current&&!selected()&&!posting)reset()
      renderSettings(first);renderList()
      if(current&&!posting)await detail()
    }catch(e){if(open()&&refreshCount===ticket)warn(e.message)}
  }
  async function detail(){
    const ticket=++detailCount, id=current
    const info=await api('/wecom/threads/'+id)
    if(!open()||current!==id||ticket!==detailCount||posting||!selected())return
    const thread=selected()
    if(thread.unread){thread.unread=0;renderList()}
    const history=el('.kf-history')
    if(!history)return
    const key=JSON.stringify(info.messages)
    if(history._key!==key){
      const nearEnd=history.scrollHeight-history.scrollTop-history.clientHeight<100
      history.innerHTML=info.messages.map(m=>'<div class="kf-msg '+(m.role==='customer'?'':'kf-own')+'"><div class="quiet">'+
        esc(m.author)+' · '+esc(fmt(m.created))+'</div><p>'+esc(m.body)+'</p>'+
        (statuses[m.status]?'<small class="'+(['failed','uncertain'].includes(m.status)?'danger':'quiet')+'">'+statuses[m.status]+' · '+esc(m.detail)+'</small>':'')+'</div>').join('')
      if(nearEnd)history.scrollTop=history.scrollHeight
      history._key=key
      const card=el('[data-sales-card]')
      if(card){
        const memory=card.querySelector('[data-sales-memory]')?.checked
        salesCard(card,ctx,thread.lead).then(()=>{
          if(memory&&card.isConnected&&card.querySelector('[data-sales-memory]'))card.querySelector('[data-sales-memory]').checked=true
        })
      }
    }
    const nextVersion=info.messages.at(-1)?.id
    if(version!==nextVersion||info.blocked)el('[data-suggestion]').hidden=true
    version=nextVersion
    const editor=el('.kf-editor textarea')
    editor.disabled=!!info.blocked
    el('.kf-editor [type=submit]').disabled=!!info.blocked||!version
    const assist=el('[data-assist]')
    const ask=info.messages.findLast(m=>m.role==='customer')
    assist.disabled=!!info.blocked||!ask||!!assist.dataset.busy
    assist.onclick=async()=>{
      const n=version
      const box=el('[data-suggestion]')
      const original=assist.innerHTML
      assist.disabled=true;assist.dataset.busy='1';assist.textContent='生成中…'
      try{
        const include_memory=el('[data-sales-memory]')?.checked===true
        const result=await api('/generate',{method:'POST',body:{kind:'sales',prompt:ask.body,options:{lead_id:thread.lead,include_memory}}})
        if(!open()||current!==id||!box.isConnected||editor.disabled||n!==version)return
        if(result.blocked){
          box.hidden=true
          toast(result.text,'error')
          return
        }
        box.querySelector('p').textContent=result.text
        box.hidden=false
        box.querySelector('button').onclick=()=>{
          if(!editor.disabled&&n===version&&(!editor.value||confirm('用建议内容替换当前草稿？'))){
            editor.value=result.text;editor.oninput();editor.focus();box.hidden=true
          }
        }
      }catch(e){if(open())toast(e.message,'error')}
      finally{assist.innerHTML=original;delete assist.dataset.busy;assist.disabled=editor.disabled}
    }
    el('[data-state]').textContent=info.blocked||('本轮可提交 '+info.remaining+' 条，截止 '+fmt(info.until))
  }
  function select(id){
    if(posting)return
    current=id;version=null
    const row=selected()
    if(!row)return reset()
    renderList()
    panel.innerHTML='<header class="row between"><div><h3>'+esc(row.name)+'</h3><div class="quiet">'+esc(row.account)+'</div></div>'+
      '<button data-lead class="btn sm">'+icon('contact-round')+'查看档案</button></header>'+
      '<div><details class="jw-ib-facts"><summary>沟通摘要与 AI 销售员工</summary><div data-sales-card></div></details>'+
      '<div class="kf-history" role="log"></div></div>'+
      '<form class="kf-editor stack"><div class="row between"><div class="quiet" data-state>正在读取消息…</div>'+
      '<button type="button" class="btn sm" data-assist disabled>'+icon('sparkles')+'回复建议</button></div>'+
      '<div class="inset" data-suggestion hidden><p></p><div class="row between"><span class="quiet">仅供参考，核实后再发送</span>'+
      '<button type="button" class="s-link">放入草稿</button></div></div>'+
      '<textarea disabled rows="3" aria-label="人工回复微信客户" placeholder="仅回复本次咨询，不发送无关营销内容" maxlength="2048" required></textarea>'+
      '<div class="row between"><span class="quiet" data-bytes></span><button type="submit" class="btn primary" disabled>'+icon('send')+'确认回复</button></div></form>'
    const edit=el('.kf-editor textarea')
    edit.value=drafts.get(id)||''
    edit.oninput=()=>{
      drafts.set(id,edit.value)
      el('[data-bytes]').textContent=new TextEncoder().encode(edit.value.trim()).length+' / 2048 字节'
    }
    edit.oninput()
    el('[data-lead]').onclick=()=>go('leads',{id:row.lead})
    el('.kf-editor').onsubmit=async e=>{
      e.preventDefault()
      const text=edit.value.trim()
      if(!text||posting||edit.disabled||!version)return
      if(new TextEncoder().encode(text).length>2048)return toast('请将回复缩短至 2048 字节以内','error')
      if(!confirm('将通过「'+row.account+'」向「'+row.name+'」真实发送这条回复，确认继续？'))return
      posting=true;edit.disabled=true;el('.kf-editor [type=submit]').disabled=true;el('[data-assist]').disabled=true
      try{
        const r=await api('/wecom/threads/'+id+'/reply',{method:'POST',body:{text,version,confirm:true}})
        if(r.status!=='failed'){edit.value='';edit.oninput()}
        if(open())toast(r.detail,r.status==='accepted'?'':'error')
      }catch(err){if(open())toast(err.message+' 请先核对记录，再决定是否重试。','error')}
      finally{posting=false;if(open())refresh()}
    }
    icons()
    detail().catch(e=>{if(open())warn(e.message)})
  }
  async function request(button,path,body){
    button.disabled=true
    try{
      const r=await api('/wecom/'+path,{method:'POST',body})
      if(open()){toast(path==='sync'?'同步请求已排队':'发现 '+r.count+' 个客服账号');await refresh()}
    }catch(e){if(open())toast(e.message,'error')}
    finally{button.disabled=false}
  }
  if(admin){
    el('[data-config]').onclick=()=>{el('[data-settings]').hidden=!el('[data-settings]').hidden}
    el('[data-contacts]').onclick=()=>go('contacts')
    el('[data-discover]').onclick=e=>request(e.currentTarget,'discover',{})
    el('[data-accounts]').onclick=e=>{
      const button=e.target.closest('[data-sync]')
      if(button&&confirm('将从企业微信读取此账号可获取的咨询记录，首次同步可能包含最近 3 天的消息。确认继续？'))
        request(button,'sync',{id:Number(button.dataset.sync)})
    }
  }
  el('[data-refresh]').onclick=refresh
  list.onclick=e=>{const row=e.target.closest('[data-id]');if(row&&Number(row.dataset.id)!==current)select(Number(row.dataset.id))}
  find.oninput=renderList
  refresh()
  const timer=setInterval(()=>{if(open()&&!document.hidden&&!posting)refresh()},8000)
  return ()=>{closed=true;clearInterval(timer);drafts.clear()}
}
