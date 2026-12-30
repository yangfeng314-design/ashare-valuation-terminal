const DATA_URL = "./data/002028.json";
const INDEX_DATA_URL = "./data/sw-indices.json";
const STOCKS_MANIFEST_URL = "./data/stocks/manifest.json";
const NS = "http://www.w3.org/2000/svg";
const configs = {
  pe_ttm: {
    label: "PE-TTM",
    unit: "倍",
    keys: { baostock: "pe_ttm_baostock", eastmoney: "pe_ttm_eastmoney" },
    defaultSource: "baostock",
    note: "滚动市盈率（TTM）。BaoStock覆盖2016年以来；东方财富辅助序列从2018年开始。"
  },
  pe_static: {
    label: "静态 PE",
    unit: "倍",
    keys: { eastmoney: "pe_static_eastmoney" },
    defaultSource: "eastmoney",
    note: "东方财富 PE_LAR，按最近年度报告口径的静态市盈率。2018年以前暂无该来源数据。"
  },
  pb: {
    label: "PB-MRQ",
    unit: "倍",
    keys: { baostock: "pb_mrq_baostock", eastmoney: "pb_mrq_eastmoney" },
    defaultSource: "baostock",
    note: "市净率（MRQ）。BaoStock与东方财富在部分历史时段存在系统性差异，请通过来源选择查看，不拼接两条序列。"
  }
};
const sourceNames = { baostock: "BaoStock", eastmoney: "东方财富数据中心" };
let dataset = null;
let indexDataset = null;
let stockManifest = null;
let activeSecurityCode = "002028";
let selectedIndex = null;
let indexMetric = "pe";
let indexRangeYears = 10;
let metric = "pe_ttm";
let source = "baostock";
let rangeYears = 10;
let startOverride = null;
let endOverride = null;
let visibleRecords = [];
let deferredInstall = null;

const $ = (id) => document.getElementById(id);
const num = (v) => v == null || v === "" ? null : (Number.isFinite(Number(v)) ? Number(v) : null);
const format = (v) => v == null ? "—" : Number(v).toFixed(2) + "倍";
const dateObj = (s) => new Date(s + "T00:00:00Z");
function hasTenYearCoverage(start, end, explicit) {
  if (explicit !== undefined) return explicit === true;
  if (!start || !end) return false;
  const threshold = dateObj(end);
  threshold.setUTCFullYear(threshold.getUTCFullYear() - 10);
  return dateObj(start) <= threshold;
}
const iso = (d) => d.toISOString().slice(0,10);

function metricValue(row, m = metric, s = source) {
  const key = configs[m].keys[s];
  return key ? num(row[key]) : null;
}
function median(values) {
  if (!values.length) return null;
  const a = [...values].sort((x,y)=>x-y);
  const mid = Math.floor(a.length/2);
  return a.length % 2 ? a[mid] : (a[mid-1]+a[mid])/2;
}
function stats(rows, m, s) {
  const valid = rows.map(r=>metricValue(r,m,s)).filter(v=>v != null && v > 0);
  if (!valid.length) return {valid:[],min:null,med:null,max:null,percentile:null,last:null};
  const last = valid[valid.length-1];
  return { valid, min:Math.min(...valid), med:median(valid), max:Math.max(...valid), percentile:null, last };
}
function trailingTenYearPercentile(allRows, asOfDate, value, valueGetter) {
  if (value == null || !asOfDate) return { percentile:null, count:0, start:null, end:asOfDate||null };
  const startDate = dateObj(asOfDate);
  startDate.setUTCFullYear(startDate.getUTCFullYear()-10);
  const start = iso(startDate);
  const valid = allRows
    .filter(row=>row.date>=start && row.date<=asOfDate)
    .map(valueGetter)
    .filter(v=>v!=null && v>0);
  return {
    percentile: valid.length ? valid.filter(v=>v<=value).length/valid.length*100 : null,
    count:valid.length, start, end:asOfDate
  };
}
function getRange() {
  const all = dataset.records;
  const lastDate = endOverride || all[all.length-1].date;
  const firstDate = startOverride || iso(new Date(dateObj(lastDate).getTime()-rangeYears*365.25*86400000));
  return {start:firstDate,end:lastDate};
}
function rowsInRange() {
  const r = getRange();
  return dataset.records.filter(x=>x.date>=r.start && x.date<=r.end);
}
function currentRows() { return dataset.records; }

function setMetric(next) {
  metric = next;
  const preferred = activeSecurityCode === "002028" ? "baostock" : "eastmoney";
  source = configs[metric].keys[preferred] ? preferred : configs[metric].defaultSource;
  document.querySelectorAll("[data-metric]").forEach(el=>el.classList.toggle("active",el.dataset.metric===metric));
  renderSourceOptions();
  render();
}
function renderSourceOptions() {
  const select = $("sourceSelect");
  const keys = Object.keys(configs[metric].keys).filter(k =>
    dataset.records.some(row => num(row[configs[metric].keys[k]]) != null)
  );
  if (!keys.length) keys.push(...Object.keys(configs[metric].keys));
  if (!keys.includes(source)) source = keys[0];
  select.innerHTML = "";
  keys.forEach(k=>{
    const opt=document.createElement("option");
    opt.value=k; opt.textContent=sourceNames[k]; select.appendChild(opt);
  });
  select.value=source;
  select.disabled=keys.length===1;
}
function drawChart(rows, values) {
  const svg=$("valuationChart");
  svg.replaceChildren();
  svg.removeAttribute("hidden");
  svg.style.display = "block";
  svg.style.visibility = "visible";
  svg.style.width = "100%";
  svg.style.height = "100%";
  svg.setAttribute("viewBox", "0 0 1000 360");
  const W=1000,H=360,L=72,R=20,T=18,B=42;
  const valid=rows.map((r,i)=>({r,v:values[i],i})).filter(x=>x.v!=null && x.v>0);
  if (!valid.length) {
    $("chartLoading").hidden=false; $("chartLoading").textContent="所选区间暂无有效数据";
    svg.style.display="none"; svg.hidden=true; return;
  }
  $("chartLoading").hidden=true; svg.hidden=false; svg.style.display="block";
  let min=Math.min(...valid.map(x=>x.v)), max=Math.max(...valid.map(x=>x.v));
  if (min===max) { min*=.9; max*=1.1; }
  const pad=(max-min)*.12; min=Math.max(0,min-pad); max+=pad;
  const x=(i)=>L+(rows.length<=1?0:i/(rows.length-1))*(W-L-R);
  const y=(v)=>T+(max-v)/(max-min)*(H-T-B);
  const add=(tag,attrs,text)=>{
    const el=document.createElementNS(NS,tag);
    Object.entries(attrs||{}).forEach(([k,v])=>el.setAttribute(k,v));
    if(text!=null) el.textContent=text;
    svg.appendChild(el); return el;
  };
  for(let k=0;k<=4;k++){
    const val=min+(max-min)*k/4, yy=y(val);
    add("line",{x1:L,y1:yy,x2:W-R,y2:yy,class:"svg-grid"});
    add("text",{x:L-12,y:yy+4,"text-anchor":"end",class:"svg-axis"},val.toFixed(1));
  }
  const tickCount=5;
  for(let k=0;k<tickCount;k++){
    const idx=Math.round(k*(rows.length-1)/(tickCount-1));
    if(rows[idx]) add("text",{x:x(idx),y:H-12,"text-anchor":"middle",class:"svg-axis"},rows[idx].date.slice(0,7));
  }
  let segments=[], current=[];
  rows.forEach((row,i)=>{
    const v=values[i];
    if(v==null || v<=0){ if(current.length) segments.push(current); current=[]; return; }
    current.push([x(i),y(v)]);
  });
  if(current.length) segments.push(current);
  segments.forEach(seg=>{
    const d=seg.map((p,i)=>(i?"L":"M")+p[0].toFixed(2)+","+p[1].toFixed(2)).join(" ");
    add("path",{d,class:"svg-line"});
  });
  const last=valid[valid.length-1];
  add("circle",{cx:x(last.i),cy:y(last.v),r:5,class:"svg-point"});
  const overlay=add("rect",{x:L,y:T,width:W-L-R,height:H-T-B,fill:"transparent"});
  overlay.style.cursor="crosshair";
  overlay.addEventListener("mousemove",(event)=>{
    const rect=svg.getBoundingClientRect();
    const localX=(event.clientX-rect.left)/rect.width*W;
    const ratio=Math.max(0,Math.min(1,(localX-L)/(W-L-R)));
    const idx=Math.round(ratio*(rows.length-1));
    let best=null, dist=Infinity;
    for(let j=Math.max(0,idx-15);j<Math.min(rows.length,idx+16);j++){
      if(values[j]==null) continue;
      const d=Math.abs(j-idx);
      if(d<dist){dist=d;best=j;}
    }
    if(best==null) return;
    const pointX=event.clientX-rect.left;
    const tip=$("chartTooltip");
    tip.hidden=false;
    tip.style.left=Math.min(Math.max(8,pointX+12),rect.width-140)+"px";
    tip.style.top="18px";
    tip.textContent=rows[best].date+" · "+format(values[best]);
  });
  overlay.addEventListener("mouseleave",()=>{$("chartTooltip").hidden=true;});
}

function renderCards() {
  const mappings=[
    ["pe_ttm","cardPeTtm","cardPePct","baostock"],
    ["pe_static","cardPeStatic","cardPeStaticPct","eastmoney"],
    ["pb","cardPb","cardPbPct","baostock"]
  ];
  const preferred = activeSecurityCode === "002028" ? "baostock" : "eastmoney";
  mappings.forEach(([m,valueId,pctId,defaultSource])=>{
    const all=dataset.records;
    const s = configs[m].keys[preferred] ? preferred : defaultSource;
    const latestRow=[...all].reverse().find(row=>{const v=metricValue(row,m,s);return v!=null&&v>0;});
    const latestValue=latestRow?metricValue(latestRow,m,s):null;
    const percentile=trailingTenYearPercentile(
      all, latestRow?.date, latestValue, row=>metricValue(row,m,s)
    ).percentile;
    $(valueId).textContent=format(latestValue);
    $(pctId).textContent=percentile==null?"暂无分位":percentile.toFixed(1)+"%";
  });
}
function render() {
  const cfg=configs[metric], rows=rowsInRange(), values=rows.map(r=>metricValue(r));
  const st=stats(rows,metric,source);
  const asOfRow=[...rows].reverse().find(row=>{const v=metricValue(row,metric,source);return v!=null&&v>0;});
  const percentileWindow=trailingTenYearPercentile(
    dataset.records, asOfRow?.date, st.last,
    row=>metricValue(row,metric,source)
  );
  st.percentile=percentileWindow.percentile;
  $("chartMetricLabel").textContent=cfg.label;
  $("chartCurrent").textContent=format(st.last);
  $("chartSource").textContent=sourceNames[source];
  $("chartPercentile").textContent=st.percentile==null?"暂无":st.percentile.toFixed(1)+"%";
  $("statMin").textContent=st.min==null?"—":format(st.min);
  $("statMedian").textContent=st.med==null?"—":format(st.med);
  $("statMax").textContent=st.max==null?"—":format(st.max);
  $("statCount").textContent=st.valid.length.toLocaleString("zh-CN");
  $("legendText").textContent=sourceNames[source]+" · "+cfg.label;
  $("methodText").textContent=cfg.note;
  const sourceRows=dataset.records.filter(r=>{const v=metricValue(r,metric,source);return v!=null&&v>0;});
  const sourceStart=sourceRows[0]?.date||null, sourceEnd=sourceRows[sourceRows.length-1]?.date||null;
  const sourceSpan=sourceStart&&sourceEnd?(hasTenYearCoverage(sourceStart,sourceEnd)?"历史跨度满10年":"历史跨度不足10年"):"暂无有效历史";
  $("methodMeta").textContent="当前图表区间有效样本 "+st.valid.length+" · "+sourceNames[source]+"该指标实际数据日期 "+(sourceStart||"—")+" 至 "+(sourceEnd||"—")+"（"+sourceSpan+"）· 截至 "+(percentileWindow.end||"—")+" 的近10年分位，样本 "+percentileWindow.count+" · 仅按该来源可用正值计算 · 缺失值不填充";
  drawChart(rows,values);
  const r=getRange();
  $("startDate").value=r.start; $("endDate").value=r.end;
}
function renderSourceNotes() {
  const r=dataset.records;
  const security=dataset.security||{};
  const code=security.code||activeSecurityCode;
  const name=security.name||"";
  $("latestDate").textContent=r[r.length-1].date;
  const range=dataset.date_range||{start:r[0]?.date,end:r[r.length-1]?.date};
  const tenYear=hasTenYearCoverage(range.start,range.end,dataset.data_quality?.full_10y_coverage);
  $("dataStatus").textContent=(name?name+"（"+code+"）· ":"")+r.length.toLocaleString("zh-CN")+"条日频记录 · "+range.start+"至"+range.end+" · "+(tenYear?"覆盖满10年":"历史不足10年");
  if ($("stockSymbol")) $("stockSymbol").textContent=code;
  if ($("stockName")) $("stockName").textContent=name||code;
  if ($("stockExchange")) $("stockExchange").textContent=security.board||security.exchange||"历史估值数据";
}
function wire() {
  document.querySelectorAll(".metric-card,.tab").forEach(el=>el.addEventListener("click",()=>setMetric(el.dataset.metric)));
  document.querySelectorAll("[data-range]").forEach(el=>el.addEventListener("click",()=>{
    rangeYears=Number(el.dataset.range); startOverride=null; endOverride=null;
    document.querySelectorAll("[data-range]").forEach(x=>x.classList.toggle("active",x===el));
    render();
  }));
  $("sourceSelect").addEventListener("change",e=>{source=e.target.value;render();});
  $("applyDates").addEventListener("click",()=>{
    const s=$("startDate").value,e=$("endDate").value;
    if(!s||!e||s>e){$("methodText").textContent="日期区间无效，请检查开始日期和结束日期。";return;}
    startOverride=s;endOverride=e;
    document.querySelectorAll("[data-range]").forEach(x=>x.classList.remove("active"));
    render();
  });
  $("resetDates").addEventListener("click",()=>{
    startOverride=null;endOverride=null;rangeYears=10;
    document.querySelectorAll("[data-range]").forEach(x=>x.classList.toggle("active",x.dataset.range==="10"));
    render();
  });
  $("searchForm").addEventListener("submit",async e=>{
    e.preventDefault();
    const query=$("stockSearch").value.trim();
    const normalized=query.toUpperCase();
    const item = normalized==="002028" || query==="思源电气"
      ? {code:"002028",name:"思源电气"}
      : stockManifest?.securities?.find(x=>x.code===query || x.name===query);
    if (!item) {
      $("searchHint").textContent=/^\d{6}$/.test(query) && /^[489]/.test(query)
        ? "北交所历史估值数据源尚未验证，暂不展示估算值。"
        : "未找到已接入的股票历史估值数据；尚未覆盖的股票不会用估算值代替。";
      return;
    }
    const submit=$("searchForm").querySelector('button[type="submit"]');
    submit.disabled=true;
    $("searchHint").textContent="正在加载 "+item.name+"（"+item.code+"）历史数据…";
    try {
      let next;
      if (item.code==="002028") {
        const response=await fetch(DATA_URL,{cache:"no-cache"});
        if(!response.ok) throw new Error("个股数据文件加载失败");
        next=await response.json();
      } else {
        if(!("DecompressionStream" in window)) throw new Error("当前浏览器不支持压缩数据解码，请升级浏览器。");
        const response=await fetch("./data/stocks/"+item.code+".json.gz",{cache:"no-cache"});
        if(!response.ok) throw new Error("该股票历史估值数据尚未发布。");
        const stream=response.body.pipeThrough(new DecompressionStream("gzip"));
        next=await new Response(stream).json();
      }
      dataset=next;
      activeSecurityCode=item.code;
      metric="pe_ttm";
      source=(item.code==="002028" && configs[metric].keys.baostock)?"baostock":"eastmoney";
      rangeYears=10;startOverride=null;endOverride=null;
      document.querySelectorAll("[data-metric]").forEach(el=>el.classList.toggle("active",el.dataset.metric===metric));
      document.querySelectorAll("[data-range]").forEach(el=>el.classList.toggle("active",el.dataset.range==="10"));
      renderSourceOptions();renderCards();renderSourceNotes();render();
      const range=dataset.date_range||{start:dataset.records[0]?.date,end:dataset.records[dataset.records.length-1]?.date};
      const tenYear=hasTenYearCoverage(range.start,range.end,dataset.data_quality?.full_10y_coverage);
      $("searchHint").textContent="已加载 "+(dataset.security?.name||item.name)+"（"+item.code+"）；历史覆盖 "+range.start+" 至 "+range.end+"（"+(tenYear?"满10年":"不足10年")+"）；分位仅按可用正值样本计算。";
    } catch(err) {
      $("searchHint").textContent=err.message||"数据加载失败，请稍后重试。";
    } finally {
      submit.disabled=false;
    }
  });
}

function indexRows() {
  if(!selectedIndex) return [];
  const end=selectedIndex.records[selectedIndex.records.length-1]?.date;
  if(!end) return [];
  const start=iso(new Date(dateObj(end).getTime()-indexRangeYears*365.25*86400000));
  return selectedIndex.records.filter(r=>r.date>=start && r.date<=end);
}
function drawIndexChart(rows, key) {
  const svg=$("indexChart"); svg.replaceChildren();
  const valid=rows.map((r,i)=>({v:num(r[key]),i})).filter(x=>x.v!=null && x.v>0);
  if(!valid.length){svg.hidden=true;$("indexChartLoading").hidden=false;$("indexChartLoading").textContent="所选区间没有有效估值数据";return;}
  $("indexChartLoading").hidden=true;svg.hidden=false;
  const W=1000,H=360,L=72,R=20,T=18,B=42;
  let min=Math.min(...valid.map(x=>x.v)),max=Math.max(...valid.map(x=>x.v));
  if(min===max){min*=.9;max*=1.1;} const pad=(max-min)*.12;min=Math.max(0,min-pad);max+=pad;
  const x=i=>L+(rows.length<=1?0:i/(rows.length-1))*(W-L-R);
  const y=v=>T+(max-v)/(max-min)*(H-T-B);
  const add=(tag,attrs,txt)=>{const el=document.createElementNS(NS,tag);Object.entries(attrs).forEach(([k,v])=>el.setAttribute(k,v));if(txt!=null)el.textContent=txt;svg.appendChild(el);return el;};
  for(let k=0;k<=4;k++){const v=min+(max-min)*k/4,yy=y(v);add("line",{x1:L,y1:yy,x2:W-R,y2:yy,class:"svg-grid"});add("text",{x:L-12,y:yy+4,"text-anchor":"end",class:"svg-axis"},v.toFixed(1));}
  for(let k=0;k<5;k++){const i=Math.round(k*(rows.length-1)/4);if(rows[i])add("text",{x:x(i),y:H-12,"text-anchor":"middle",class:"svg-axis"},rows[i].date.slice(0,7));}
  let segment=[];
  const flush=()=>{if(segment.length){add("path",{d:segment.map((p,i)=>(i?"L":"M")+p[0].toFixed(2)+","+p[1].toFixed(2)).join(" "),class:"svg-line"});segment=[];}};
  rows.forEach((r,i)=>{const v=num(r[key]);if(v==null||v<=0){flush();return;}segment.push([x(i),y(v)]);});flush();
  const last=valid[valid.length-1];add("circle",{cx:x(last.i),cy:y(last.v),r:5,class:"svg-point"});
}
function renderIndexPanel(){
  if(!selectedIndex)return;
  const rows=indexRows(), key=indexMetric, valid=rows.map(r=>num(r[key])).filter(v=>v!=null&&v>0);
  const latest=[...rows].reverse().find(r=>num(r[key])!=null&&num(r[key])>0);
  const current=latest?num(latest[key]):null;
  const percentileWindow=trailingTenYearPercentile(
    selectedIndex.records, latest?.date, current, row=>num(row[key])
  );
  const pct=percentileWindow.percentile;
  $("indexMetricLabel").textContent=indexMetric.toUpperCase();
  $("indexCurrent").textContent=current==null?"—":current.toFixed(2)+"倍";
  $("indexPercentile").textContent=pct==null?"暂无":pct.toFixed(1)+"%";
  $("indexLegend").textContent=selectedIndex.name+" · "+indexMetric.toUpperCase();
  $("indexMeta").textContent="指数代码 "+selectedIndex.code+" · "+selectedIndex.quality.rows.toLocaleString("zh-CN")+" 条记录 · PE有效 "+selectedIndex.quality.valid_pe+" · PB有效 "+selectedIndex.quality.valid_pb+" · 图表区间样本 "+valid.length+" · 截至 "+(percentileWindow.end||"—")+" 的近10年分位样本 "+percentileWindow.count+" · "+selectedIndex.date_range.start+" 至 "+selectedIndex.date_range.end+" · 数据源：申万市场表征 · 缺失值不填充";
  drawIndexChart(rows,key);
}
function initIndexPanel(){
  const select=$("indexSelect");
  indexDataset.indices.forEach(item=>{const o=document.createElement("option");o.value=item.code;o.textContent=item.name+"（"+item.code+"）";select.appendChild(o);});
  selectedIndex=indexDataset.indices.find(x=>x.code==="801003")||indexDataset.indices[0];
  select.value=selectedIndex.code;
  select.addEventListener("change",()=>{selectedIndex=indexDataset.indices.find(x=>x.code===select.value);renderIndexPanel();});
  document.querySelectorAll("[data-index-metric]").forEach(el=>el.addEventListener("click",()=>{indexMetric=el.dataset.indexMetric;document.querySelectorAll("[data-index-metric]").forEach(x=>x.classList.toggle("active",x===el));renderIndexPanel();}));
  document.querySelectorAll("[data-index-range]").forEach(el=>el.addEventListener("click",()=>{indexRangeYears=Number(el.dataset.indexRange);document.querySelectorAll("[data-index-range]").forEach(x=>x.classList.toggle("active",x===el));renderIndexPanel();}));
  $("indexSource").textContent="申万指数估值";
  $("indexMeta").textContent="数据更新于 "+(indexDataset.source_status_date||"—");
  renderIndexPanel();
}

async function init() {
  try {
    const manifestResponse=await fetch(STOCKS_MANIFEST_URL,{cache:"no-cache"});
    if(manifestResponse.ok){
      stockManifest=await manifestResponse.json();
      const listedCount=stockManifest.security_count||stockManifest.securities?.length||0;
      $("searchHint").textContent="已接入"+listedCount.toLocaleString("zh-CN")+"只沪深A股（含科创板、创业板）；北交所暂未接入。历史起始日因股票而异，10年覆盖以个股实际数据为准。";
      const datalist=$("stockSuggestions");
      stockManifest.securities.forEach(item=>{
        const option=document.createElement("option");
        option.value=item.code;
        option.label=item.name+" · "+item.board;
        datalist.appendChild(option);
      });
    }
  } catch(err) { console.warn("股票目录暂不可用",err); }
  try {
    const res=await fetch(DATA_URL,{cache:"no-cache"});
    if(!res.ok) throw new Error("个股数据文件加载失败");
    dataset=await res.json();
    renderSourceOptions(); wire(); renderCards(); renderSourceNotes(); render();
  } catch(err) {
    $("chartLoading").textContent="个股数据暂时无法加载，请稍后重试。";
    $("dataStatus").textContent="个股数据加载失败";
    console.error(err);
  }
  try {
    const res=await fetch(INDEX_DATA_URL,{cache:"no-cache"});
    if(!res.ok) throw new Error("申万指数数据文件加载失败");
    indexDataset=await res.json();
    initIndexPanel();
  } catch(err) {
    $("indexChartLoading").textContent="申万指数数据暂不可用；个股估值功能不受影响。";
    $("indexMeta").textContent="指数数据加载失败："+err.message;
    console.error(err);
  }
}
window.addEventListener("beforeinstallprompt",e=>{
  e.preventDefault(); deferredInstall=e; $("installButton").hidden=false;
});
$("installButton").addEventListener("click",async()=>{
  if(!deferredInstall) return;
  deferredInstall.prompt(); await deferredInstall.userChoice;
  deferredInstall=null; $("installButton").hidden=true;
});
if("serviceWorker" in navigator) window.addEventListener("load",()=>navigator.serviceWorker.register("./sw.js").catch(()=>{}));
init();