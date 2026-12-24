const features=[
 [2,'acquire','prospect','商机与话术','scan-search','从检索计划到客户入库，沉淀团队销售经验',3],
 [1,'video','projects','视频工程','clapperboard','管理素材、分析对标内容，编辑和批量导出分镜',4],
 [1,'publish','publishing','发布账号','radio','绑定开放平台授权，核对账号与作品状态',4],
 [2,'campaign','nurture','客户运营','chart-column','安排分群跟进与通话，核对渠道成本和成交效果',5],
 [1,'projects','avatars','数字人口播','user-round','用真人视频或照片制作口播，添加字幕与品牌画面',6],
 [1,'publishing','geo','品牌追踪','chart-line','追踪问题、发布记录和回答中的品牌提及',6],
 [3,'knowledge','documents','资料管理','folders','管理资料可见范围、有效期、版本和知识缺口',6],
 [3,'legal','services','招聘与法务','briefcase-business','跟进候选人，留存合同依据与复核意见',6],
]
export function addFeatures(nav){
 for(const [group,after,...item] of features){
  const list=nav[group]
  list.splice(list.findIndex(x=>x[0]===after)+1,0,item)
 }
}
export async function renderFeature(root,ctx){
 const id=ctx.mode
 const f=features.find(x=>x[2]===id)
 if(!f || (ctx.release||2)<f.at(-1)){root.textContent='当前服务未启用此功能';return}
 if(!document.querySelector('link[data-feature="'+id+'"]')){
  const link=document.createElement('link')
  link.rel='stylesheet';link.href='/static/'+id+'.css';link.dataset.feature=id;document.head.append(link)
 }
 const page=await import('./'+id+'.js')
 if(root.isConnected)return page[id](root,ctx)
}
