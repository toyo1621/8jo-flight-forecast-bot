(() => {
'use strict';
const payload=document.getElementById('ferry-data')
const data=payload?JSON.parse(payload.textContent):null
const app=document.getElementById('ferry-app')
const $=id=>app.querySelector('#'+id), all=q=>[...app.querySelectorAll(q)]
const {trips}=data||{}
const palette={mint:'#6de4d0',hot:'#ff9f88',gold:'#ffce83',dim:'#a5bdcc',blue:'#70c3ff'}
const dateOf=t=>new Date(t+'T00:00:00Z')
const dow=t=>'日月火水木金土'[dateOf(t).getUTCDay()]
const md=t=>`${+t.slice(5,7)}/${+t.slice(-2)}（${dow(t)}）`
const num=(x,n=2,suffix='')=>x==null?'—':x.toFixed(n)+suffix
const dir=x=>x==null?'—':(['北','北北東','北東','東北東','東','東南東','南東','南南東','南','南南西','南西','西南西','西','西北西','北西','北北西'][Math.round(x/22.5)%16]+' '+Math.round(x)+'°')
let trip=0,point=9,metric='ec_hs'
const pressed=(btn,yes)=>btn.setAttribute('aria-pressed',String(yes))
const spec={
 ec_hs:[['ec_hs','有義波高（m）・ECMWF','mint']],ec_t:[['ec_t','波周期（秒）・ECMWF','blue']],
 parts:[['ww','風浪（m）','gold'],['sw','うねり（m）・Météo-France','blue']],u:[['u','表層流速（m/s）','mint']]
}
const key=rows=>'<div class="key">'+rows.map(([k,n,c])=>`<span style="--ink:${palette[c]||c}">${n}</span>`).join('')+'</div>'
function chart(){
 if(!trips[trip].route.length)return
 const t=trips[trip], full=metric==='ec_hs'||metric==='ec_t'
 const p=full?t.route:t.route.filter(z=>!z.north),series=spec[metric]
 if(!p.some(z=>z.hr===point))point=9
 const index=p.findIndex(z=>z.hr===point)
 all('#metric button').forEach(b=>pressed(b,b.dataset.m===metric))
 const el=$('graph'), w=Math.max(el.clientWidth,240),stack=full&&w<505, h=w<430?160:177, bottom=h-(stack?23:12)
 const vals=series.flatMap(([k])=>p.map(x=>x[k])).filter(v=>v!=null)
 const small=w<430, inc=metric==='u'?.4:metric==='ec_t'?3:1
 const top=Math.max(inc*3,Math.ceil((Math.max(0,...vals)+inc*.26)/inc)*inc)
 const gap=w*.96/p.length,x=j=>w*.04+gap*(j+.5),y=v=>bottom-(bottom-24)*v/top
 let out=`<svg viewBox="0 0 ${w} ${h}" role="img" aria-label="${series.map(z=>z[1]).join('、')}。${p.map(a=>a.island+'沖'+a.hr+'時 '+series.map(z=>num(a[z[0]])).join('、')).join('。')}"><defs><linearGradient id="fill" x2="0" y2="1"><stop stop-color="${palette[series[0][2]]}" stop-opacity=".28"/><stop offset="1" stop-color="${palette[series[0][2]]}" stop-opacity=".01"/></linearGradient></defs>`
 for(let v=0;v<=top+.001;v+=inc){
  out+=`<path d="M${w*.065} ${y(v)}H${w}" stroke="#254151" stroke-dasharray="3 4"/><text x="0" y="${y(v)+4}" fill="#89a8b9" font-size="10">${+v.toFixed(1)}</text>`
 }
 const turn=x(full?4:2)+gap/2
 out+=`<path fill="#305069" opacity=".23" d="M${turn} 15H${w}V${bottom}H${turn}Z"/><path d="M${turn} 15V${bottom}" stroke="#7799a8" stroke-dasharray="2 3"/>`
 out+=`<path d="M${x(index)} 17V${bottom}" stroke="#95cecd" stroke-opacity=".5" stroke-dasharray="4 3"/>`
 series.forEach(([k,n,c],idx)=>{
  const a=p.map((z,i)=>[x(i),y(z[k]),z[k],i]).filter(z=>z[2]!=null)
  if(!a.length)return
  const path='M'+a.map(([u,v])=>u+' '+v).join('L')
  if(series.length===1)out+=`<path d="${path}V${bottom}H${a[0][0]}Z" fill="url(#fill)"/>`
  out+=`<path d="${path}" stroke="${palette[c]}" fill="none" stroke-linejoin="round" stroke-width="2.5"/>`
  for(const [u,v,value,i] of a){
   const close=metric==='parts'&&Math.abs(y(p[i].ww)-y(p[i].sw))<30
   let ty=v-11
   if(close&&(idx===0?value<p[i].sw:value<=p[i].ww))ty=v+17
   if(ty>h-2)ty=h-2
   out+=`<circle cx="${u}" cy="${v}" r="${index===i?5:3.7}" fill="${palette[c]}" stroke="#0d2231" stroke-width="2"/>`
   if(!stack||i===index)out+=`<text text-anchor="middle" x="${u}" y="${ty}" font-size="${small?11:13}" font-weight="650" stroke="#0d2231" stroke-width="3" paint-order="stroke" fill="${palette[c]}">${num(value)}</text>`
  }
 })
 p.forEach((z,i)=>{
  if(stack)out+=`<text text-anchor="middle" x="${x(i)}" y="${h-5}" font-size="10" fill="${i===index?palette.mint:palette.dim}">${z.hr}時</text>`
  out+=`<rect data-hour="${z.hr}" x="${x(i)-gap/2}" y="0" width="${gap}" height="${h}" fill="transparent" cursor="pointer"/>`
 })
 el.innerHTML=key([...series,['','復路','#456984']])+out+'</svg>'+(!vals.length?'<div class="empty">この日程の予報は未取得です</div>':'')
 all('#graph rect').forEach(b=>b.onclick=()=>focusPoint(+b.dataset.hour))
 const buttons=$('locations')
 const layout=[trip,metric,stack].join('/')
 if(buttons.dataset.layout!==layout){
  buttons.dataset.layout=layout
  buttons.style.gridTemplateColumns=`repeat(${stack?5:p.length},minmax(0,1fr))`
  buttons.classList.toggle('stack',stack)
  buttons.innerHTML=p.map(z=>`<button data-hour="${z.hr}" aria-label="${z.island}沖 ${z.hr}時 ${z.hr===9?'到着':z.leg}">${z.island}<small>${z.hr}時 ${z.hr===9?'到着':z.leg}</small>${stack?'<b>'+num(z[metric])+'</b>':''}</button>`).join('')
  all('#locations button').forEach(b=>b.onclick=()=>focusPoint(+b.dataset.hour))
 }
 all('#locations button').forEach(b=>pressed(b,point===+b.dataset.hour))
 const unit=metric==='ec_t'?'秒':'m'
 const maxFor=leg=>num(Math.max(...p.filter(z=>z.leg===leg).map(z=>z[metric])))
 $('chartNote').textContent=full?`往路最大 ${maxFor('往路')} ${unit}　／　復路最大 ${maxFor('復路')} ${unit}　・　地点を選ぶと詳細を表示します。`:
 '三宅島・御蔵島・八丈島の往復5地点を表示しています。'+(vals.length<p.length*series.length?'値のない地点は予報の提供範囲外です。':'')
 detail()
}
function focusPoint(hour){point=hour;chart()}

function detail(){
 const t=trips[trip],i=t.route.findIndex(z=>z.hr===point),p=t.route[i],paired=t.route[8-i]
 const row=(a,b,c='')=>`<div class="line"><span>${a}</span><b>${b}${c?'<small>'+c+'</small>':''}</b></div>`
 const triplet=(a,h,T,d)=>row(a,num(h,2,' m'),h>0?num(T,1,'秒')+'　'+dir(d):'')
 const rise=i===4||paired.ww==null||p.ww==null?null:(paired.ww-p.ww)*(i<4?1:-1)
 const change=i===4?null:i<4?paired.change:p.change
 const top=`<div class="pointTitle"><h2>${p.island}沖</h2><span>${+t.arr.slice(5,7)}/${+t.arr.slice(-2)}　${p.hr}時 ${i===4?'到着':p.leg}</span></div><div class="readout"><b>${num(p.ec_hs)}<small>m</small></b><span>周期 ${num(p.ec_t,2)} 秒</span></div>`+
 row('波の来る方向',dir(p.ec_d))+(i===4?row('八丈島の海面気圧',num(t.hachijo_msl_hpa,1,' hPa')):row('波高の変化',(change>0?'+':'')+num(change,2,' m'),'復路 − 往路'))
 if(p.north){
  $('detail').innerHTML=top+row(paired.leg+'の波高',num(paired.ec_hs,2,' m'),paired.hr+'時')+
   '<div class="note">東方沖の通過時刻を推定した参考値です。大島・新島の波高はスコアの計算に使いません。</div>'
  return
 }
 $('detail').innerHTML=top+triplet('風浪',p.ww,p.wt,p.wd)+triplet('うねり',p.sw,p.st,p.sd)+row('表層流速',num(p.u,2,' m/s'),p.u&&p.ud!=null?'→ '+dir(p.ud):'')+row('推定波力',num(p.flux,1,' kW/m'))+
 (i===4?'':row('風浪の変化',(rise>0?'+':'')+num(rise,2,' m'),'復路 − 往路'))+
 `<div class="note">${p.hs==null?'「—」は提供範囲外です。':'波高はECMWF、風浪とうねりはMétéo-Franceの予報です。流向は海流が進む方向です。'}</div>`
}
const dialog=$('ferry-dialog')
function openDetail(i,port='hachijo',overview=false){
 const stop=port!=='hachijo'
 trip=i
 point={miyake:5,mikura:6,hachijo:9}[port]
 metric='ec_hs'
 const t=trips[trip]
 $('dialog-caption').textContent=md(t.arr)+' '+(stop?$('island-'+port).dataset.name+'寄港':'八丈島着　3400便')
 const proof=i<3?$('proof-'+(stop?port+'-':'')+i).content:
  overview?$('island-'+port).querySelectorAll('.week-day')[i-3]?.querySelector('.ferry-proof'):null
 $('dialog-title').textContent=proof?(stop?'寄港の目安と根拠':'運航目安の根拠'):'地点別の海況'
 const slot=$('dialog-proof')
 slot.replaceChildren()
 slot.hidden=!proof
 if(proof)slot.append(proof.cloneNode(true))
 const banner=$('chart-alerts')
 banner.replaceChildren()
 if(i>=3&&!stop&&!proof){
  const notice=app.querySelector(`[data-proof="${i}"] .sea-notices`)
  if(notice)banner.append(notice.cloneNode(true))
 }
 $('sea-section').hidden=!t.route.length
 dialog.showModal()
 dialog.scrollTop=0
 chart()
}
if(dialog){
 dialog.querySelector('.dialog-close').onclick=()=>dialog.close()
 dialog.addEventListener('click',e=>{
  if(e.target!==dialog)return
  const r=dialog.getBoundingClientRect()
  if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)dialog.close()
 })
 all('[data-overview-show]').forEach(b=>b.onclick=()=>openDetail(+b.dataset.overviewShow,b.dataset.target,true))
 all('[data-stop-show]').forEach(b=>b.onclick=()=>openDetail(+b.dataset.stopShow,b.dataset.port))
 all('[data-show]').forEach(b=>b.onclick=()=>openDetail(+b.dataset.show))
 all('#metric button').forEach(b=>b.onclick=()=>{metric=b.dataset.m;chart()})
}
// Keep one canonical URL. A legacy date link always opens the Hachijo detail.
const picker=$('island-switch')
const choices=all('#island-switch button')
function selectIsland(slug){
 if(!picker)return
 if(!choices.some(b=>b.dataset.island===slug))slug='hachijo'
 choices.forEach(b=>pressed(b,b.dataset.island===slug))
 all('[data-visible-island]').forEach(el=>el.hidden=!el.dataset.visibleIsland.split(' ').includes(slug))
}
if(picker){
 selectIsland('hachijo')
 for(const b of choices)b.onclick=()=>{
  selectIsland(b.dataset.island)
  if(location.hash)history.replaceState(null,'',location.pathname+location.search)
 }
 for(const link of all('[data-island-link]'))link.onclick=()=>{
  const tab=choices.find(b=>b.dataset.island===link.dataset.islandLink)
  tab?.click()
  tab?.focus()
 }
 picker.hidden=false
}
function route(){
 if(dialog?.open)dialog.close()
 const found=all('details.week-day, details.sea-guide, #mechanism, .ferry-today>details, article.forecast-tile').find(d=>'#'+d.id===location.hash)
 if(location.hash)selectIsland('hachijo')
 if(found){
  if(found.matches('details'))found.open=true
  found.scrollIntoView()
 }
}
function dateLabels(){
 const now=Date.now()
 const today=new Date(now+9*3600000).toISOString().slice(0,10)
 // A detail dialog clones a template, which is outside the live DOM.
 // Expire both copies even when a page stays open through a status change.
 for(const root of [app,...all('template').map(t=>t.content)]){
  for(const el of root.querySelectorAll('[data-yaene-arrival]')){
   el.hidden=el.dataset.yaeneArrival<=today
  }
  for(const el of root.querySelectorAll('[data-odpt-until]')){
   if(now < Number(el.dataset.odptUntil)*1000)continue
   if(el.matches('.ferry-release, .ferry-review'))el.hidden=true
   else if(el.matches('.arrival-news')){
    el.className='arrival-news arrival-pending'
    el.textContent='運航状況は公式でご確認ください'
   }
   else if(el.matches('.call-state,.port-cancel,.overview-state')){
    el.classList.remove('arrived','uncertain','cancelled','port-cancel','arrival-nil')
    el.removeAttribute('title')
    el.textContent='公式で確認'
   }
   else el.textContent='運航状況は公式でご確認ください'
   el.closest('.forecast-tile--cancelled')?.classList.remove('forecast-tile--cancelled')
   el.removeAttribute('data-odpt-until')
  }
 }
 all('[data-call-saved]').forEach(el=>el.hidden=el.dataset.callSaved!==today)
 all('[data-overview-today]').forEach(el=>el.hidden=el.dataset.overviewToday!==today)
 all('[data-overview-date]').forEach(el=>el.hidden=el.dataset.overviewDate<today)
 all('[data-call-date]').forEach(el=>el.hidden=el.dataset.callDate<today)
 const notice=$('arrival-notice')
 if(notice)notice.hidden=today!==notice.dataset.arrival
 if(!data)return
 const minutes=(Date.now()-Date.parse(data.fetched_at))/60000
 $('stale').hidden=minutes<=120
 all('[data-tonight]').forEach(el=>el.hidden=el.dataset.tonight<=today)
 all('[data-relative]').forEach(el=>{
  const diff=Math.round((dateOf(el.dataset.relative)-dateOf(today))/86400000)
  el.textContent=el.hasAttribute('data-arrival-label')?
   ['本日着','明日着'][diff]||'':['今日','明日','明後日','3日後'][diff]||''
  el.hidden=!el.textContent
 })
}
app.addEventListener('click',event=>{
 if(!event.target.closest('a[href="#study"]'))return
 if(dialog?.open)dialog.close()
 $('study').open=true
})
dateLabels()
route()
// Align the first refresh with the minute boundary, including JST midnight.
window.setTimeout(()=>{dateLabels();window.setInterval(dateLabels,60000)},60000-Date.now()%60000)
window.addEventListener('pageshow',dateLabels)
window.addEventListener('hashchange',route)
document.addEventListener('visibilitychange',dateLabels)
if(dialog)new ResizeObserver(()=>{if(dialog.open)chart()}).observe($('graph').parentElement)
})()
