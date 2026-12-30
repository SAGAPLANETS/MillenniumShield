const $=s=>document.querySelector(s);
const icons={overview:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',market:'M5 3v3m0 9v4M3 6h4v9H3zM12 7v3m0 7v4m-2-11h4v7h-4zM19 2v3m0 7v5m-2-12h4v7h-4z',probability:'M3 19h18 M4 16C10 16 8 5 12 5S14 16 20 16M12 9v10',risk:'M12 2 3 6v6q1 6 9 10 8-4 9-10V6zM8 12l3 3 5-6',alerts:'M4 17h16l-2-3V9a6 6 0 1 0-12 0v5zM10 20q2 3 4 0',research:'M9 3h6M10 3v6L4 19q-1 2 2 2h12q3 0 2-2L14 9V3M8 14h8',knowledge:'M12 6Q8 3 2 5v14q6-2 10 1 4-3 10-1V5q-6-2-10 1v14',system:'M3 6h4m4 0h10M7 4h4v4H7zM3 17h10m4 0h4m-8-2h4v4h-4z',lock:'M5 10h14v11H5zM8 10V7a4 4 0 1 1 8 0v3M12 14v3',refresh:'M20 11a8 8 0 1 0-2 7M20 5v6h-6',menu:'M3 6h18M3 12h18M3 18h18'};
function svgElement(name,attrs){
 const node=document.createElementNS('http://www.w3.org/2000/svg',name);
 for(const [attr,value] of Object.entries(attrs)) node.setAttribute(attr,value);
 return node;
}
document.querySelectorAll('[data-icon]').forEach(el=>{
 const svg=svgElement('svg',{viewBox:'0 0 24 24'});
 svg.append(svgElement('path',{d:icons[el.dataset.icon]}));
 el.replaceChildren(svg);
});
if($('#menu')) $('#menu').onclick=()=>$('#rail').classList.toggle('visible');
document.addEventListener('click',e=>{if(!e.target.closest('#menu,aside'))$('#rail')?.classList.remove('visible')});
document.addEventListener('keydown',e=>{if(e.key==='Escape')$('#rail')?.classList.remove('visible')});
document.querySelectorAll('[data-filter] select').forEach(s=>s.onchange=()=>s.form.submit());
const root=document.documentElement;
const chartText=root.lang==='zh-Hant' ? {
 target:'目標警戒價',high24:'24H 高點',low24:'24H 低點',
 open:'開盤',close:'收盤',high:'最高',low:'最低',volume:'成交量',
 highFirst:'先高後低',lowFirst:'先低後高'
} : root.lang==='ja' ? {
 target:'アラート価格',high24:'24時間高値',low24:'24時間安値',
 open:'始値',close:'終値',high:'高値',low:'安値',volume:'出来高',
 highFirst:'高値先行',lowFirst:'安値先行'
} : root.lang==='en' ? {
 target:'Alert price',high24:'24h high',low24:'24h low',
 open:'Open',close:'Close',high:'High',low:'Low',volume:'Volume',
 highFirst:'High first',lowFirst:'Low first'
} : {
 target:'目标警戒',high24:'24H高',low24:'24H低',
 open:'开',close:'收',high:'高',low:'低',volume:'量',
 highFirst:'先高后低',lowFirst:'先低后高'
};
const toggles=document.querySelectorAll('#theme-toggle,[data-theme-toggle]');
const charts=[];
function applyTheme(theme){
 root.dataset.theme=theme;
 toggles.forEach(button=>button.setAttribute('aria-pressed',String(theme==='light')));
 charts.forEach(refresh=>refresh());
}
let initial='dark';
try{if(localStorage.getItem('ms_theme')==='light') initial='light'}catch{}
applyTheme(initial);
toggles.forEach(button=>button.addEventListener('click',()=>{
 applyTheme(root.dataset.theme==='dark'?'light':'dark');
 try{localStorage.setItem('ms_theme',root.dataset.theme)}catch{}
}));

function themedChart(chart,options){
 function refresh(){
  const style=getComputedStyle(root);
  const color=name=>style.getPropertyValue('--'+name).trim();
  const text=color('text'), muted=color('muted'), line=color('line'), panel=color('panel');
  options.textStyle={color:text};
  if(options.legend) options.legend.textStyle={color:text};
  Object.assign(options.tooltip,{backgroundColor:panel,borderColor:line,textStyle:{color:text}});
  for(const axis of [options.xAxis,options.yAxis].flat()){
   if(axis.axisLabel) axis.axisLabel.color=muted;
   axis.axisLine={...axis.axisLine,lineStyle:{color:line}};
   if(axis.splitLine?.lineStyle) axis.splitLine.lineStyle.color=line;
  }
  for(const mark of options.series[0].markLine?.data||[]){
   mark.label.backgroundColor=panel;
   mark.label.color=mark.lineStyle.color=mark.lineStyle.opacity===1?color('gold'):muted;
  }
  options.color=[color('gold'),color('green')];
  chart.setOption(options);
  // Preserve the user's zoom window on subsequent palette updates.
  delete options.dataZoom;
 }
 charts.push(refresh);
 refresh();
}
const green='#10b981',red='#ef4444';
if($('#quotes')){
 const quotes=JSON.parse($('#quotes').textContent);
 document.querySelectorAll('.spark').forEach(el=>{
 const q=quotes[el.dataset.index],v=q.chart.slice(-30).map(b=>b[2]),lo=Math.min(...v),range=Math.max(...v)-lo||1;
 const pts=v.map((x,i)=>i*99/(v.length-1||1)+','+(33-29*(x-lo)/range)).join(' ');
 const svg=svgElement('svg',{viewBox:'0 0 100 36',preserveAspectRatio:'none'});
 svg.append(svgElement('polyline',{points:pts,fill:'none',stroke:q.change<0?red:green,'stroke-width':1.8,'stroke-linejoin':'round'}));
 el.replaceChildren(svg);
 });
}
if($('#chart')){
 const bars=JSON.parse($('#chart').textContent),chart=echarts.init($('#priceChart'));
 const lines=[];
 if($('#overlays')){
  const {target_price,high_24h,low_24h}=JSON.parse($('#overlays').textContent);
  const addLine=(yAxis,formatter,color='#7d8ba2',position='insideStartTop')=>{
   if(Number.isFinite(yAxis)&&yAxis>0)lines.push({
    yAxis,lineStyle:{color,type:'dashed',opacity:color==='#7d8ba2' ? .55 : 1},
    label:{formatter,color,position,fontSize:11,backgroundColor:'#131923db',padding:2}
   });
  };
  addLine(target_price,chartText.target+' '+target_price,'#f1ba58','insideEndTop');
  addLine(high_24h,chartText.high24);
  addLine(low_24h,chartText.low24);
 }
 // Keep UTC keys unique through the repeated hour when daylight saving ends.
 const timestamps=bars.map(b=>String(b[0]));
 const labels=new Map();
 function updateLabels(){
  for(const key of timestamps) labels.set(key,MarketTime.format(Number(key),'short'));
 }
 updateLabels();
 const axis={type:'category',data:timestamps,axisLine:{show:false},axisTick:{show:false},axisLabel:{show:false},
  axisPointer:{label:{formatter:p=>labels.get(String(p.value)) || ''}}};
 const ma=n=>bars.map((x,i)=>i<n-1?null:bars.slice(i-n+1,i+1).reduce((a,b)=>a+b[2],0)/n);
 themedChart(chart,{animation:false,grid:[{left:4,right:79,top:12,height:'64%'},{left:4,right:79,top:'76%',height:'14%'}],
  xAxis:[axis,{...axis,gridIndex:1,axisLabel:{show:true,color:'#8e9aaf',fontSize:10,hideOverlap:true,formatter:x=>labels.get(x)}}],
  yAxis:[{scale:true,position:'right',splitNumber:5,axisLabel:{color:'#97a4ba',fontSize:11},splitLine:{lineStyle:{color:'#252d39',type:'dashed'}}},{gridIndex:1,show:false}],
  dataZoom:[{type:'inside',xAxisIndex:[0,1],start:Math.max(0,100-9000/bars.length),end:100,minValueSpan:8}],
  axisPointer:{link:[{xAxisIndex:'all'}]},tooltip:{trigger:'axis',confine:true,backgroundColor:'#10151ef6',borderColor:'#384454',textStyle:{color:'#f2f4fa'},formatter:p=>{
    const b=bars[p[0].dataIndex],t=chartText;
    return MarketTime.format(b[0],'tooltip')+'<br>'+t.open+' '+b[1]+'　'+t.close+' '+b[2]+
     '<br>'+t.high+' '+b[4]+'　'+t.low+' '+b[3]+'<br>'+t.volume+' '+b[5]}},
  series:[{type:'candlestick',data:bars.map(b=>b.slice(1,5)),itemStyle:{color:green,color0:red,borderColor:green,borderColor0:red},
   markLine:{symbol:['none','none'],silent:true,data:lines}},
  ...[7,25].map((n,i)=>({type:'line',data:ma(n),symbol:'none',lineStyle:{width:1.25,color:i?'#ac94f9':'#e7b458'}})),
  {type:'bar',xAxisIndex:1,yAxisIndex:1,data:bars.map(b=>({value:b[5],itemStyle:{color:(b[2]>=b[1]?green:red)+'88'}}))}]});
 document.addEventListener('ms:timezonechange',()=>{
  updateLabels();
  chart.dispatchAction({type:'hideTip'});
  chart.setOption({xAxis:[{}, {axisLabel:{formatter:x=>labels.get(x)}}]});
 });
 new ResizeObserver(()=>chart.resize()).observe($('#priceChart'));
}
document.querySelectorAll('.job-chart[data-job-chart]').forEach(el=>{
 const details=el.closest('details');
 let chart;
 function render(){
  if((details&&!details.open)||!el.clientWidth)return;
  if(chart){chart.resize();return}
  const node=document.getElementById(el.dataset.jobChart);
  if(!node)return;
  const data=JSON.parse(node.textContent);
  const high_first=Array.isArray(data.high_first)?data.high_first:[];
  const low_first=Array.isArray(data.low_first)?data.low_first:[];
  const count=Math.max(high_first.length,low_first.length);
  if(!count){el.style.display='none';return}
  chart=echarts.init(el);
  themedChart(chart,{
   animation:false,color:['#f1ba58',green],
   legend:{textStyle:{color:'#c7d1df'}},
   tooltip:{trigger:'axis',confine:true,renderMode:'richText'},
   grid:{top:38,left:8,right:14,bottom:6,containLabel:true},
   xAxis:{type:'category',boundaryGap:false,data:Array.from({length:count},(_,i)=>i+1),
    axisLabel:{color:'#98a5b9'},axisTick:{show:false}},
   yAxis:{type:'value',scale:true,splitNumber:4,axisLabel:{color:'#98a5b9'},splitLine:{lineStyle:{color:'#252c38'}}},
   series:[{name:chartText.highFirst,type:'line',data:high_first},{name:chartText.lowFirst,type:'line',data:low_first}]
  });
 }
 if(details)details.addEventListener('toggle',render);
 new ResizeObserver(render).observe(el);
 render();
});
if(document.body.dataset.live&&['overview','market','alerts'].includes(document.body.dataset.tab))setInterval(()=>{if(!document.hidden&&!document.activeElement.closest('form'))location.reload()},60000);

const sandbox=$('#grid-sandbox');
if(sandbox){
 const price=Number(sandbox.dataset.price);
 const status=$('#sandbox-status'), bar=$('#sandbox-bar'), metrics=$('#sandbox-metrics');
 const input=name=>sandbox.querySelector('[name="'+name+'"]');
 const labels={
  zh:['区间内','承压','危险','强平缓冲','距最近边界','名义价值','暂无价格','请检查参数'],
  'zh-Hant':['區間內','承壓','危險','強制平倉緩衝','距最近邊界','名目價值','暫無價格','請檢查參數'],
  ja:['レンジ内','要警戒','危険','清算までの余裕率','最も近いレンジ境界まで','想定元本','価格データがありません','入力値を確認してください'],
  en:['In range','Under pressure','Danger','Liquidation buffer','Distance to nearest bound','Notional value','No price available','Check your inputs']
 }[root.lang] || [];
 const marker=document.createElement('span');
 bar.append(marker);
 const fmt=value=>Number(value.toPrecision(8));
 if(price>0){
  input('lower').value=fmt(price*.9);
  input('upper').value=fmt(price*1.1);
  input('leverage').value=3;
  input('margin').value=1000;
 }
 function renderSandbox(){
  const short=input('direction').value==='short';
  const [lo,hi,lev,margin,ref]=['lower','upper','leverage','margin','liquidation'].map(k=>input(k).valueAsNumber);
  const neutral=input('direction').value==='neutral';
  const estimate=price*(1+(short?1:-1)/lev);
  const liq=input('liquidation').value===''?estimate:ref;
  input('liquidation').placeholder=neutral&&lev>=1
    ?fmt(estimate)+' / '+fmt(price*(1+1/lev))
    :Number.isFinite(estimate)&&estimate>=0?String(fmt(estimate)):'—';
  metrics.replaceChildren();
  marker.hidden=true;
  const buffer=(neutral?Math.abs(liq-price):(liq-price)*(short?1:-1))*100/price;
  const distance=Math.min(Math.abs(price-lo),Math.abs(price-hi))*100/price;
  if(!(price>0&&lo>0&&hi>lo&&lev>=1&&margin>0&&liq>=0)||
     ![buffer,distance,margin*lev].every(Number.isFinite)||input('liquidation').validity.badInput){
   status.textContent=labels[price>0?7:6];
   sandbox.dataset.level='invalid';
   return;
  }
  const level=buffer<=5?2:buffer<=10||price<lo||price>hi||distance<=2?1:0;
  sandbox.dataset.level=['safe','warning','danger'][level];
  status.textContent=labels[level];
  marker.hidden=false;
  marker.style.left=Math.max(0,Math.min(1,(price-lo)/(hi-lo)))*100+'%';
  [buffer.toFixed(2)+'%',distance.toFixed(2)+'%',(margin*lev).toFixed(2)+' USDT'].forEach((value,i)=>{
   const cell=document.createElement('div'), label=document.createElement('small'), number=document.createElement('strong');
   label.textContent=labels[i+3];
   number.textContent=value;
   cell.append(label,number);
   metrics.append(cell);
  });
 }
 status.setAttribute('aria-live','polite');
 sandbox.addEventListener('input',renderSandbox);
 sandbox.addEventListener('change',renderSandbox);
 renderSandbox();
 const drafts=$('#grid-drafts'), form=$('#stress-form');
 if(drafts){
  const tabs=drafts.querySelectorAll('[data-period]');
  tabs.forEach(tab=>tab.addEventListener('click',()=>{
   tabs.forEach(other=>other.setAttribute('aria-pressed',String(tab===other)));
   drafts.querySelectorAll('[data-draft-panel]').forEach(panel=>{
    panel.hidden=panel.dataset.draftPanel!==tab.dataset.period;
   });
  }));
  const feedback=$('#draft-status'), results=$('#stress-results');
  let pending;
  function invalidate(){
   pending?.abort();
   if(pending) results.replaceChildren();
   feedback.textContent='';
  }
  form?.addEventListener('input',event=>{
   if(event.target.name==='margin') input('margin').value=event.target.value;
   invalidate();
  });
  sandbox.addEventListener('input',invalidate);
  drafts.querySelectorAll('[data-fill-sandbox]').forEach(button=>button.addEventListener('click',async()=>{
   invalidate();
   const draft=button.dataset;
   for(const k of ['direction','lower','upper','leverage']) input(k).value=draft[k];
   input('liquidation').value='';
   renderSandbox();
   const values={side:draft.direction.toUpperCase()+'_GRID',price,lower:draft.lower,
    upper:draft.upper,grids:draft.grids,lev:draft.leverage,margin:input('margin').value};
   for(const [key,value] of Object.entries(values)) form.elements.namedItem(key).value=value;
   feedback.textContent=feedback.dataset.pending;
   results.replaceChildren();
   if(!form.reportValidity()){
    feedback.textContent=feedback.dataset.error;
    return;
   }
   sandbox.scrollIntoView({block:'nearest'});
   const controller=new AbortController();
   pending=controller;
   // Reuse the authenticated, read-only stress calculation. Never show an older response.
   try{
    const query=new URLSearchParams(new FormData(form));
    query.set('lang',root.lang);
    const response=await fetch(location.pathname+'?'+query,{signal:controller.signal,mode:'same-origin',redirect:'error'});
    if(!response.ok) throw new Error();
    const doc=new DOMParser().parseFromString(await response.text(),'text/html');
    const section=doc.querySelector('#stress-results > section');
    if(!section) throw new Error();
    if(controller.signal.aborted) return;
    results.replaceChildren(document.importNode(section,true));
    feedback.textContent=feedback.dataset.done;
   }catch{
    if(!controller.signal.aborted) feedback.textContent=feedback.dataset.error;
   }
  }));
 }
}
