const $=s=>document.querySelector(s);
const icons={overview:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',market:'M5 3v3m0 9v4M3 6h4v9H3zM12 7v3m0 7v4m-2-11h4v7h-4zM19 2v3m0 7v5m-2-12h4v7h-4z',probability:'M3 19h18 M4 16C10 16 8 5 12 5S14 16 20 16M12 9v10',risk:'M12 2 3 6v6q1 6 9 10 8-4 9-10V6zM8 12l3 3 5-6',alerts:'M4 17h16l-2-3V9a6 6 0 1 0-12 0v5zM10 20q2 3 4 0',research:'M9 3h6M10 3v6L4 19q-1 2 2 2h12q3 0 2-2L14 9V3M8 14h8',knowledge:'M12 6Q8 3 2 5v14q6-2 10 1 4-3 10-1V5q-6-2-10 1v14',system:'M3 6h4m4 0h10M7 4h4v4H7zM3 17h10m4 0h4m-8-2h4v4h-4z',lock:'M5 10h14v11H5zM8 10V7a4 4 0 1 1 8 0v3M12 14v3',refresh:'M20 11a8 8 0 1 0-2 7M20 5v6h-6',menu:'M3 6h18M3 12h18M3 18h18'};
document.querySelectorAll('[data-icon]').forEach(el=>el.innerHTML='<svg viewBox="0 0 24 24"><path d="'+icons[el.dataset.icon]+'"/></svg>');
$('#menu').onclick=()=>$('#rail').classList.toggle('visible');
document.addEventListener('click',e=>{if(!e.target.closest('#menu,aside'))$('#rail').classList.remove('visible')});
document.addEventListener('keydown',e=>{if(e.key==='Escape')$('#rail').classList.remove('visible')});
document.querySelectorAll('[data-filter] select').forEach(s=>s.onchange=()=>s.form.submit());
const green='#36ceb1',red='#fc717c';
if($('#quotes')){
 const quotes=JSON.parse($('#quotes').textContent);
 document.querySelectorAll('.spark').forEach(el=>{
 const q=quotes[el.dataset.index],v=q.chart.slice(-30).map(b=>b[2]),lo=Math.min(...v),range=Math.max(...v)-lo||1;
 const pts=v.map((x,i)=>i*99/(v.length-1||1)+','+(33-29*(x-lo)/range)).join(' ');
 el.innerHTML='<svg viewBox="0 0 100 36" preserveAspectRatio="none"><polyline points="'+pts+'" fill="none" stroke="'+(q.change<0?red:green)+'" stroke-width="1.8" stroke-linejoin="round"/></svg>';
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
  addLine(target_price,'目标警戒 '+target_price,'#f1ba58','insideEndTop');
  addLine(high_24h,'24H高');
  addLine(low_24h,'24H低');
 }
 const dt=t=>new Date(t+28800000).toISOString().slice(5,16).replace('T',' ');
 const axis={type:'category',data:bars.map(b=>dt(b[0])),axisLine:{show:false},axisTick:{show:false},axisLabel:{show:false}};
 const ma=n=>bars.map((x,i)=>i<n-1?null:bars.slice(i-n+1,i+1).reduce((a,b)=>a+b[2],0)/n);
 chart.setOption({animation:false,grid:[{left:4,right:79,top:12,height:'64%'},{left:4,right:79,top:'76%',height:'14%'}],
  xAxis:[axis,{...axis,gridIndex:1,axisLabel:{show:true,color:'#8e9aaf',fontSize:10,hideOverlap:true,formatter:x=>x.slice(0,5)+' '+x.slice(6)}}],
  yAxis:[{scale:true,position:'right',splitNumber:5,axisLabel:{color:'#97a4ba',fontSize:11},splitLine:{lineStyle:{color:'#252d39',type:'dashed'}}},{gridIndex:1,show:false}],
  dataZoom:[{type:'inside',xAxisIndex:[0,1],start:Math.max(0,100-9000/bars.length),end:100,minValueSpan:8}],
  axisPointer:{link:[{xAxisIndex:'all'}]},tooltip:{trigger:'axis',confine:true,backgroundColor:'#10151ef6',borderColor:'#384454',textStyle:{color:'#f2f4fa'},formatter:p=>{
    const b=bars[p[0].dataIndex];return dt(b[0])+' 北京时间<br>开 '+b[1]+'　收 '+b[2]+'<br>高 '+b[4]+'　低 '+b[3]+'<br>量 '+b[5]}},
  series:[{type:'candlestick',data:bars.map(b=>b.slice(1,5)),itemStyle:{color:green,color0:red,borderColor:green,borderColor0:red},
   markLine:{symbol:['none','none'],silent:true,data:lines}},
  ...[7,25].map((n,i)=>({type:'line',data:ma(n),symbol:'none',lineStyle:{width:1.25,color:i?'#ac94f9':'#e7b458'}})),
  {type:'bar',xAxisIndex:1,yAxisIndex:1,data:bars.map(b=>({value:b[5],itemStyle:{color:(b[2]>=b[1]?green:red)+'88'}}))}]});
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
  chart.setOption({
   animation:false,color:['#f1ba58',green],
   legend:{textStyle:{color:'#c7d1df'}},
   tooltip:{trigger:'axis',confine:true,renderMode:'richText'},
   grid:{top:38,left:8,right:14,bottom:6,containLabel:true},
   xAxis:{type:'category',boundaryGap:false,data:Array.from({length:count},(_,i)=>i+1),
    axisLabel:{color:'#98a5b9'},axisTick:{show:false}},
   yAxis:{type:'value',scale:true,splitNumber:4,axisLabel:{color:'#98a5b9'},splitLine:{lineStyle:{color:'#252c38'}}},
   series:[{name:'先高后低',type:'line',data:high_first},{name:'先低后高',type:'line',data:low_first}]
  });
 }
 if(details)details.addEventListener('toggle',render);
 new ResizeObserver(render).observe(el);
 render();
});
if(document.body.dataset.live&&['overview','market','alerts'].includes(document.body.dataset.tab))setInterval(()=>{if(!document.hidden&&!document.activeElement.closest('form'))location.reload()},60000);
