// Render editable scene assets offline. Nothing leaves the browser before submission.
const themes={green:['#082d2b','#107567','#bdf894'],blue:['#11244b','#285ab7','#99ddff'],orange:['#481d33','#aa4825','#ffdd84'],dark:['#0f1722','#304757','#e3f87d']}
function chunks(text){
 const groups=[]
 for(let t of text.split(/[。！？!?；;\n]+/u).map(s=>s.trim()).filter(Boolean)){
  const chars=Array.from(t)
  while(chars.length>22){
   let end=chars.slice(0,23).findLastIndex(x=>'，,、：'.includes(x))
   if(end<7)end=Math.min(22,Math.ceil(chars.length/Math.ceil(chars.length/22)))
   groups.push(chars.splice(0,end).join(''))
   if('，,、：'.includes(chars[0]))chars.shift()
  }
  if(chars.length)groups.push(chars.join(''))
 }
 return groups.filter(Boolean)
}
export async function posters(script,style,org){
 const parts=chunks(script)
 if(!parts.length ||parts.length>12)throw Error('请填入简短口播，图卡模式最多 12 幕。长文案可分段制作。')
 const [dark,medium,light]=themes[style]||themes.green
 return Promise.all(parts.map(async (text,index)=>{
  const cv=document.createElement('canvas')
  cv.width=1080;cv.height=1920
  const g=cv.getContext('2d')
  g.scale(1.5,1.5)
  let grad=g.createRadialGradient(index%2?95:550,530,2,350,600,770)
  grad.addColorStop(0,medium);grad.addColorStop(.95,dark)
  g.fillStyle=grad;g.fillRect(0,0,720,1280)
  g.save()
  g.translate(index%2?649:525,615)
  g.rotate(index*.66+.23)
  for(let i=0;i<96;i++){
   g.rotate(.012)
   g.strokeStyle=light;g.globalAlpha=.26+i/380
   g.lineWidth=.8
   g.beginPath()
   g.ellipse(98+i,38,270-i*.9,354-i*.52,.006*i,0,Math.PI*2)
   g.stroke()
  }
  g.restore()
  grad=g.createLinearGradient(0,0,720,0);grad.addColorStop(0,dark+'bf');grad.addColorStop(.98,dark+'03')
  g.fillStyle=grad;g.fillRect(0,0,720,1280)
  g.fillStyle=light;g.font='bold 25px "Microsoft YaHei"'
  g.fillText(String(index+1).padStart(2,'0')+'   /   '+String(parts.length).padStart(2,'0'),56,422)
  g.fillRect(57,445,54,4)
  let lines=[],line=''
  const len=Array.from(text).length
  const count=len<=8?1:len<=16?2:3
  const n=Math.ceil(len/count),size=Math.min(84,Math.floor(580/Math.max(6,n)))
  for(const char of text){if(Array.from(line).length>=n){lines.push(line);line=''}line+=char}
  lines.push(line)
  g.font='bold '+size+'px "Microsoft YaHei"'
  lines.forEach((s,i)=>{g.fillStyle=i===lines.length-1?light:'white';g.fillText(s,50,560+i*(size+18),616)})
  g.font='24px "Microsoft YaHei"';g.fillStyle='white';g.fillText(org||' ',56,896,590)
  g.fillStyle='#ffffff33';g.fillRect(56,921,608,3)
  g.fillStyle=light;g.fillRect(56,921,(index+1)*608/parts.length,3)
  const blob=await new Promise(resolve=>cv.toBlob(resolve,'image/jpeg',.94))
  return new File([blob],'图卡-'+(index+1)+'.jpg',{type:'image/jpeg'})
 }))
}

