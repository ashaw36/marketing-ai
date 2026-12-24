export async function ops(root,{api,esc,icons,fmt,toast,jump,user,go}){
 if(user.role!=='admin'){root.textContent='仅管理员可查看运行情况。';return}
 const x=await api('/ops'), g=x.generation
 const tiles=[['待生成',g.waiting,'queue'],['生成中',g.running,'queue'],['待核实投递',x.unconfirmed,'publish'],['跟进逾期',x.overdue,'tasks']]
 root.innerHTML='<div class="stack"><section class="grid4 tiles">'+tiles.map(([k,v])=>'<div class="card kpi"><span>'+k+'</span><div class="big-number">'+v+'</div></div>').join('')+'</section>'+
 '<div class="split"><section class="card stack pad"><div class="row between"><h2>运行状态</h2>'+jump('ops','刷新','refresh-cw',{},'btn sm')+'</div>'+
 '<p>工作台 v'+esc(x.version)+' · 数据库可读 · 数据盘可用 '+(x.free/1024).toFixed(1)+' GB</p>'+
 '<p>语言模型配置　'+esc(x.model)+'</p><p>渠道后台　'+(x.worker?'允许执行':'暂停执行')+'</p>'+
 (x.alerts.map(m=>'<p class="inset danger">'+esc(m)+'</p>').join('')||'<div class="inset">当前没有队列或磁盘告警。</div>')+
 '<div class="row">'+jump('publish','投递记录','send')+jump('wecom','微信客服','messages-square')+'</div></section>'+
 '<section class="card stack pad"><h2>数据备份</h2><h3>'+(x.enabled?'已启用每日校验备份':'未开启自动备份')+'</h3>'+
 '<p>'+(x.backup?'上次成功　'+fmt(x.backup):'此工作台还没有记录成功的自动或手动在线备份。')+'</p>'+
 '<p class="hint">'+(x.enabled?'备份包含业务数据库和已完成视频，保存在服务器指定目录。旧备份不会自动删除，请定期检查空间并演练恢复。':'在服务端设置 FLOW_BACKUP_DIR 指向独立、受保护的绝对路径，再重启服务。也可以使用备份工具手动操作。')+'</p>'+
 '<button id="ops-backup" class="btn primary" '+(!x.enabled||x.busy?'disabled':'')+'>'+(x.busy?'正在备份':'立即备份并校验')+'</button></section></div></div>'
 icons()
 root.querySelector('#ops-backup').onclick=async e=>{
  const button=e.currentTarget
  button.disabled=true;button.textContent='校验中…'
  try{
   const res=await api('/ops/backup',{method:'POST'})
   toast('备份完成 '+res.name)
   if(root.isConnected)go('ops')
  }catch(err){toast(err.message,'error');button.disabled=false;button.textContent='重试备份'}
 }
}
