const $=s=>document.querySelector(s)
let token='',stamp='',busy=false,timer
try{token=sessionStorage.getItem('visit')||''}catch{}
function bubble(name,text,who){
 const div=document.createElement('div'),small=document.createElement('small')
 small.textContent=name
 div.className='bubble'+(who==='visitor'?' you':'')
 div.append(small,document.createTextNode(text))
 $('#history').append(div)
}
async function load(post){
 if(busy)return
 busy=true
 const send=$('button[type="submit"]')
 try{
  send.disabled=true
  $('#handoff').disabled=true
  const res=await fetch('/api/chat',{method:post?'POST':'GET',headers:{'X-Flow':'1','X-Visitor':token,'Content-Type':'application/json'},body:post?JSON.stringify(post):undefined})
  const body=await res.json()
  if(!res.ok){
   if(res.status===401){token='';try{sessionStorage.removeItem('visit')}catch{}}
   throw new Error(body.detail||'请稍后再试')
  }
  if(body.org)$('#company').textContent=body.org
  if(body.enabled===false){
   $('form').hidden=true;$('#history').textContent='企业尚未开放在线咨询。';$('#state').textContent='暂未开放';stamp='';return
  }
  if(post){token=body.token;try{sessionStorage.setItem('visit',token)}catch{}$('#text').value='';$('#register').checked=false}
  $('#problem').textContent=''
  $('form').hidden=false
  $('#consent').hidden=!!token
  $('#grant').required=!token
  $('#handoff').hidden=body.takeover
  $('#state').textContent=body.takeover?'人工服务 · 留言后请保留此页面':'智能客服 · 依据公开资料自动答复'
  const next=JSON.stringify(body.messages||[])
  if(next!==stamp){
   const welcome=body.welcome||$('#history').firstElementChild?.lastChild?.textContent
   $('#history').replaceChildren()
   bubble('智能客服',welcome||'您好！')
   for(let row of body.messages||[])bubble(({staff:'工作人员',visitor:'我',ai:'智能客服'})[row.role],row.text,row.role)
   stamp=next;$('#history').scrollTop=$('#history').scrollHeight
  }
 }catch(err){$('#problem').textContent=err.message;$('#state').textContent='连接异常，请稍后重试'}
 finally{busy=false;send.disabled=false;$('#handoff').disabled=false}
}
$('form').onsubmit=e=>{e.preventDefault();load({name:$('#name').value,consent:$('#grant').checked,text:$('#text').value,register_contact:$('#register').checked})}
$('#handoff').onclick=()=>{$('#text').value='转人工';$('form').requestSubmit()}
load()
timer=setInterval(()=>{if(!document.hidden&&token)load()},5000)

