const names={content:'短视频脚本',benchmark:'对标分析',geo:'GEO 问答',campaign:'私域策划'}
const status={waiting:'排队中',running:'生成中',failed:'失败',cancelled:'已取消',done:'已完成'}
export function queue(root,{api,esc,go,icons,jump,fmt,toast}){
 let timer,locked=false
 root.innerHTML='<div class="stack"><section class="card pad stack"><div class="row between"><h2>我的生成任务</h2><div class="row">'+jump('writing','新建文稿','plus',{fresh:true})+jump('create','一键成片','clapperboard',{},'btn primary')+'</div></div>'+
 '<p class="hint">创作任务在后台继续运行，可以刷新或关闭页面。已结束任务保留 7 天，重要内容请存入文稿库。此处显示最近 100 条。</p>'+
 '<div data-jobs aria-live="polite"></div></section></div>'
 const list=root.querySelector('[data-jobs]')
 const action=(id,k,t,cls='btn sm')=>'<button class="'+cls+'" data-gid="'+id+'" data-action="'+k+'">'+t+'</button>'
 async function paint(){
   clearTimeout(timer)
   try{
     const rows=await api('/generations')
     if(!root.isConnected||locked)return
     list.innerHTML=rows.map(r=>{
       const live=['waiting','running'].includes(r.status)
       const buttons=(r.status==='done'?action(r.id,'open','查看文稿','btn primary sm'):live?action(r.id,'cancel','取消生成'):action(r.id,'retry','重新生成'))+
        (!live?action(r.id,'delete','删除','flat danger'):'')
       return '<article class="inset stack"><div class="row between"><div class="row"><span class="tag '+(r.status==='done'?'':live?'gold':'gray')+'">'+status[r.status]+'</span><strong>'+names[r.kind]+'</strong><span class="quiet">'+fmt(r.created)+'</span></div><div class="row">'+buttons+'</div></div><p style="overflow-wrap:anywhere">'+esc(r.summary)+'</p>'+(r.error?'<p class="danger">'+esc(r.error)+'</p>':'')+'</article>'
     }).join('')||'<div class="empty-flow">还没有生成任务。提交一次 AI 内容创作后，就可以在这里跟踪进度。</div>'
     icons()
     if(rows.some(r=>['running','waiting'].includes(r.status)))timer=setTimeout(paint,2500)
   }catch(e){if(root.isConnected){list.textContent=e.message;timer=setTimeout(paint,6000)}}
 }
 list.onclick=async e=>{
   const b=e.target.closest('[data-gid]')
   if(!b||locked)return
   const {gid,action}=b.dataset
   if(action==='delete'&&!confirm('删除这条生成记录和结果？已另存的文稿会保留。'))return
   if(action==='retry'&&!confirm('将重新提交原始内容，远程推理可能产生费用。继续吗？'))return
   locked=true;b.disabled=true
   try{
     if(action==='open'){
       const task=await api('/generations/'+gid)
       const editor=task.kind==='content'&&task.options?.editor!=='writing'?'create':'writing'
       if(root.isConnected)go(editor,{kind:task.kind,loaded:task})
       return
     }
     await api('/generations/'+gid+'/'+action,{method:'POST'})
     toast(action==='cancel'?'已取消，远程服务可能仍有费用':action==='retry'?'已重新排队':'已删除')
   }catch(err){toast(err.message,'error')}
   finally{locked=false;if(root.isConnected)paint()}
 }
 paint()
 return ()=>clearTimeout(timer)
}

export async function waitForJob(api,id){
 for(;;){
   const row=await api('/generations/'+id)
   if(row.status==='done')return row.result
   if(row.status==='cancelled')throw new Error('任务已取消')
   if(row.status==='failed')throw new Error(row.error||'生成失败')
   await new Promise(resolve=>setTimeout(resolve,1100))
 }
}
