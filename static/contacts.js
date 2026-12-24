export async function contacts(root,{api,user,esc,fmt,icons,icon,jump,toast}){
 if(user.role!=='admin'){
   root.innerHTML='<section class="card pad">企业管理员可同步客户联系。'+jump('leads','查看我的客户','users-round')+'</section>'
   return
 }
 let cursor='',staff='',locked=false
 const info=await api('/contacts')
 const q=s=>root.querySelector(s)
 root.innerHTML='<div class="split"><section class="card stack pad">'+
 '<div class="row between"><h2>同步外部联系人</h2><span class="tag '+(info.enabled?'':'gray')+'">'+(info.enabled?'已配置，待验证':'待接入')+'</span></div>'+
 '<p class="hint">读取指定成员可见的企业微信客户。只导入姓名、企业及平台身份。已有认证身份会关联或跳过，姓名相似不会自动合并。</p>'+
 '<form class="stack"><label class="field">成员 UserID<input required maxlength="160" autocomplete="off" placeholder="企业微信通讯录中的成员账号"></label>'+
 '<div class="row"><button class="btn primary" '+(info.enabled?'':'disabled')+'>'+icon('refresh-cw')+'同步首批客户</button>'+jump('wecom','微信客服','messages-square',{},'btn')+'</div></form>'+
 '<div aria-live="polite" class="inset hint"></div>'+
 '<p class="quiet">每批最多 50 条。新客户按分配设置入库，联系授权默认待确认。同步不会加好友或发送消息。</p></section>'+
 '<section class="card pad stack"><div class="row between"><h3>最近导入</h3>'+jump('leads','客户管理','chevron-right',{},'s-link')+'</div><div data-list></div></section></div>'
 const status=q('[aria-live]'),btn=q('form button'),input=q('input')
 status.textContent=info.enabled?'已检测到客户联系配置。首次同步会核实凭据和接口权限。':'请在服务端设置 WECOM_CORP_ID 及 WECOM_CONTACT_SECRET，确认客户联系的可见范围和可信 IP 后重启工作台。微信客服与客户联系需要分别授权。'
 function show(rows){
  q('[data-list]').innerHTML=rows.map(r=>'<button class="t-row" data-jump="leads" data-arg="'+esc(JSON.stringify({id:r.id}))+'"><span class="summary"><strong>'+esc(r.name||r.company)+'</strong><p class="quiet">成员 '+esc(r.staff)+' · '+fmt(r.updated)+'</p></span>'+icon('chevron-right')+'</button>').join('')||'<div class="empty-flow">暂无同步记录</div>'
  icons()
 }
 show(info.recent)
 input.oninput=()=>{cursor='';btn.textContent='同步首批客户'}
 q('form').onsubmit=async e=>{
   e.preventDefault()
   if(locked||!info.enabled)return
   staff=input.value.trim()
   if(!staff||!confirm('确认把成员 '+staff+' 的本批外部联系人导入工作台？'))return
   btn.disabled=input.disabled=locked=true
   status.textContent='正在同步客户资料…'
   try{
     const r=await api('/contacts/sync',{method:'POST',body:{staff,cursor}})
     cursor=r.cursor
     status.textContent='新增 '+r.added+' 位，关联 '+r.linked+' 位，跳过重复或冲突 '+r.skipped+' 位。'+(cursor?'还有下一批。':'本次同步结束。')
     btn.textContent=cursor?'同步下一批':'重新同步'
     show((await api('/contacts')).recent)
   }catch(err){status.textContent=err.message;toast(err.message,'error')}
   finally{btn.disabled=input.disabled=locked=false}
 }
}
