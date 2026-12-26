"use strict";
const $ = id => document.getElementById(id);
const SERVICES = ["web","ns","mx"];
const LABEL = {web:"Web",ns:"NS",mx:"MX"};
const LONG = {web:"公式サイト",ns:"権威DNS",mx:"メール"};
const COLORS = {web:"#0d887e",ns:"#4d71bf",mx:"#ad6e25"};
const STATUS = {present:"あり",absent:"なし",unknown:"判定不能",not_applicable:"対象外",not_configured:"未設定"};
const CAT = {overall:"全体",national:"国立",public:"公立",private:"私立",unspecified:"その他"};
const SCOPE = {in_domain:["同一","#4d71bf"],mixed:["混在","#c39a48"],out_of_domain:["異なる","#269a8c"],unknown:["判定不能","#b1bbc6"]};
const EVENT = {
  ipv6_gained:"IPv6広告出現",ipv6_lost:"IPv6広告消失",ipv6_status_changed:"IPv6状態変化",
  scope_changed:"名前空間変化",scope_observation_changed:"区分観測変化",
  resolution_failed:"判定不能",resolution_recovered:"判定復旧",
  query_failed:"問い合わせ失敗",query_recovered:"問い合わせ復旧",query_error_changed:"エラー変化",
  dns_status_changed:"DNS応答変化",ns_changed:"NS変化",mx_changed:"MX変化",
  mx_mode_changed:"MX方式変化",address_changed:"アドレス変化",
  cname_changed:"CNAME変化",dname_changed:"DNAME変化",canonical_name_changed:"正規名変化",
  external_domains_changed:"外部ドメイン変化",entity_added:"観測対象追加",entity_removed:"観測対象除外",
  entity_metadata_changed:"大学情報変更",service_target_changed:"観測先変更",target_source_changed:"情報源変更"
};
const N = n => Number.isFinite(n) ? n.toLocaleString("ja-JP") : "—";
const pct = s => s && s.determinate ? 100*s.present/s.determinate : null;
const fpct = n => Number.isFinite(n)?n.toFixed(2)+"%":"—";
const dateFmt = new Intl.DateTimeFormat("ja-JP",{timeZone:"Asia/Tokyo",hour:"2-digit",minute:"2-digit",second:"2-digit",hourCycle:"h23"});
const fullFmt = new Intl.DateTimeFormat("ja-JP",{timeZone:"Asia/Tokyo",year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hourCycle:"h23"});
let model, eventDoc=null, eventFilter="notable", eventPage=0, universityPage=0, domainService="ns", updateRequest=0;
let openEntities=new Set();
let univRows=[];
function E(tag, cls, text) {
  const e=document.createElement(tag);
  if(cls)e.className=cls;
  if(text!==undefined && text!==null)e.textContent=String(text);
  return e;
}
function add(parent,...children){for(const child of children)if(child!==null&&child!==undefined)parent.append(child);return parent}
function span(text,cls){return E("span",cls,text)}
function bar(value,color){const b=E("span");b.style.width=Math.max(0,Math.min(100,value||0))+"%";b.style.background=color;return b}
function put(id,children){$(id).replaceChildren(...children)}
function statusPill(s){return add(E("span","status-pill "+s),E("i","status-dot "+s),span(STATUS[s]||s||"—"))}
function when(v){try{return fullFmt.format(new Date(v))+" JST"}catch{return v||"—"}}
function key(s){return String(s??"").normalize("NFKC").toLocaleLowerCase("ja")}
function empty(text){return E("div","empty",text)}
function button(text,fn,disabled=false){const b=E("button",null,text);b.type="button";b.disabled=disabled;b.addEventListener("click",fn);return b}
function paginate(id,count,page,size,onPage){
  const pages=Math.max(1,Math.ceil(count/size));
  put(id,[span(count?N(page*size+1)+"–"+N(Math.min(count,(page+1)*size))+" / "+N(count):"0 件"),
    button("‹ 前へ",()=>onPage(page-1),page<=0),button("次へ ›",()=>onPage(page+1),page>=pages-1)]);
}
function getJSON(url){return fetch(url,{cache:"no-store"}).then(r=>{if(!r.ok)throw new Error("HTTP "+r.status+" ("+url+")");return r.json()})}
function safeRepo(url){try{const u=new URL(url);return u.protocol==="https:"?u.href:null}catch{return null}}

function renderOverview(){
  const c=model.current, group=c.stats.overall,q=c.quality;
  $("observation-date").textContent=c.date.replaceAll("-",".");
  $("observation-time").textContent=dateFmt.format(new Date(c.observed_at))+" JST";
  const quality=[];
  function item(label,value,cls){return add(E("span",cls),span(label+" "),E("strong",null,value))}
  quality.push(item("観測対象",N(group.entities)+" 大学"));
  if(Number.isFinite(q.unique_queries))quality.push(item("一意問い合わせ",N(q.unique_queries)));
  if(Number.isFinite(q.query_error_rate))quality.push(item("正常・否定応答率",fpct(100*(1-q.query_error_rate)),q.query_error_rate>0.05?"q-warn":"q-good"));
  if(Number.isFinite(q.duration_seconds))quality.push(item("所要時間",Math.floor(q.duration_seconds/60)+"分"+Math.round(q.duration_seconds%60)+"秒"));
  put("quality-line",quality);
  put("metrics",SERVICES.map(s=>{
    const v=group[s],r=pct(v),box=E("article","metric");box.style.setProperty("--service",COLORS[s]);
    const heading=add(E("div","metric-head"),E("b",null,LABEL[s]),E("small",null,LONG[s]));
    const value=E("div","metric-value");add(value,document.createTextNode(r===null?"—":r.toFixed(2)),r===null?null:span("%"));
    const track=E("div","track");for(const [k,col] of [["present",COLORS[s]],["absent","#b9c4cf"],["unknown","#db9d42"],["not_applicable","#e0e5ea"],["not_configured","#edf0f3"]])add(track,bar(100*v[k]/group.entities,col));
    track.setAttribute("aria-label","全対象中の状態分布");
    const foot=E("div","metric-foot");
    for(const [k,t] of [["absent","なし"],["unknown","判定不能"],["not_applicable","対象外"],["not_configured","未設定"]]){
      if(k==="absent"||v[k])add(foot,add(E("span"),span(t+" "),E("b",null,N(v[k]))));
    }
    return add(box,heading,value,E("div","metric-denom",N(v.present)+" / "+N(v.determinate)+" 校（判定可能）"),track,foot);
  }));
  const table=E("div","cat-grid");
  add(table,E("div","cat-head","設置区分"),...SERVICES.map(s=>E("div","cat-head",LABEL[s])));
  for(const cat of ["national","public","private",...Object.keys(c.stats).filter(x=>!["overall","national","public","private"].includes(x))]){
    const g=c.stats[cat];if(!g)continue;
    add(table,add(E("div","cat-label",CAT[cat]||cat),E("small",null,N(g.entities)+" 校")));
    for(const s of SERVICES){
      const v=g[s], r=pct(v), val=add(E("div","cat-value"),span(fpct(r)),E("small",null,N(v.present)+"/"+N(v.determinate)));
      add(table,add(E("div"),val,add(E("div","cat-track"),bar(r,COLORS[s]))));
    }
  }
  put("categories",[table]);
  put("scope",["ns","mx"].map(s=>{
    const v=group[s], counts=v.positive_scope, row=E("div","scope-row");
    const track=E("div","scope-track"),legend=E("div","scope-legend");
    for(const [k,[name,color]] of Object.entries(SCOPE)){
      const n=counts[k]||0;
      if(k==="unknown"&&!n)continue;
      const part=bar(v.present?100*n/v.present:0,color);
      part.title=name+" "+N(n)+"校";add(track,part);
      const dot=E("i");dot.style.background=color;
      add(legend,add(E("span"),dot,span(name+" "),E("b",null,N(n))));
    }
    return add(row,add(E("div","scope-label"),E("b",null,LABEL[s]),span(N(v.present)+" 校")),track,legend);
  }));
  $("method-date").textContent=when(c.observed_at);
  $("method-hash").textContent=c.snapshot_sha256;
  const repo=safeRepo(model.repository_url);if(repo){$("repo-link").href=repo;$("method-repo").href=repo}
}

function historySubset(){
  const r=$("history-range").value,last=Date.parse(model.current.date+"T00:00:00Z");
  return model.history.filter(h=>r==="all"||Date.parse(h.date+"T00:00:00Z")>=last-(Number(r)-1)*864e5);
}
function renderHistory(){
  const data=historySubset(), cat=$("history-category").value;
  $("history-count").textContent=N(data.length)+" 観測日";
  const excluded=Object.values(model.history_excluded||{}).reduce((a,b)=>a+b,0);
  $("trend-note").textContent=(data.length===1?"初回観測。観測日が増えると時系列が表示されます。":"欠測日は補間せず、連続する観測日のみ線で結びます。")+(excluded?" 観測プロファイル等が異なる "+N(excluded)+" 件の履歴を除外しました。":"");
  put("trend-table",[...data].reverse().map(h=>{
    const g=h.stats[cat];return add(E("tr"),E("td",null,h.date),...SERVICES.map(s=>E("td",null,g?fpct(pct(g[s]))+" ("+N(g[s].present)+"/"+N(g[s].determinate)+")":"—")),E("td",null,g?N(g.entities):"—"));
  }));
  drawChart();
}
function drawChart(){
  if(!model)return;
  const canvas=$("trend-chart"),rect=canvas.getBoundingClientRect();if(!rect.width||!rect.height)return;
  const dpr=Math.min(window.devicePixelRatio||1,3);
  canvas.width=Math.round(rect.width*dpr);canvas.height=Math.round(rect.height*dpr);
  const ctx=canvas.getContext("2d");ctx.scale(dpr,dpr);
  const w=rect.width,h=rect.height,margin={l:43,r:21,t:13,b:30},pw=w-margin.l-margin.r,ph=h-margin.t-margin.b;
  if(pw<=0||ph<=0)return;
  const points=historySubset(),cat=$("history-category").value,dates=points.map(p=>Date.parse(p.date+"T00:00:00Z"));
  const lo=dates[0],hi=dates.at(-1),x=t=>lo===hi?margin.l+pw*.5:margin.l+pw*(t-lo)/(hi-lo);
  const y=v=>margin.t+ph*(1-v/100);
  ctx.font="11px system-ui, sans-serif";ctx.fillStyle="#647586";ctx.textAlign="right";ctx.textBaseline="middle";ctx.lineWidth=1;
  for(const tick of [0,25,50,75,100]){ctx.strokeStyle="#e5eaf0";ctx.beginPath();ctx.moveTo(margin.l,y(tick));ctx.lineTo(w-margin.r,y(tick));ctx.stroke();ctx.fillText(tick+"%",margin.l-7,y(tick))}
  if(!points.length)return;
  const ticks=points.length<5?points.map((_,i)=>i):[...new Set([0,Math.round((points.length-1)/3),Math.round(2*(points.length-1)/3),points.length-1])];
  ctx.textAlign="center";ctx.textBaseline="top";
  for(const i of ticks){const pos=Math.max(margin.l+4,Math.min(w-margin.r-9,x(dates[i])));ctx.fillText(points[i].date.slice(5).replace("-","/"),pos,h-margin.b+10)}
  for(const s of SERVICES){
    ctx.strokeStyle=COLORS[s];ctx.fillStyle=COLORS[s];ctx.lineWidth=2.6;let prev=null;
    points.forEach((p,i)=>{
      const v=pct(p.stats[cat]?.[s]);if(v===null){prev=null;return}
      const at=[x(dates[i]),y(v)];
      if(prev&&dates[i]-prev[2]<=864e5){ctx.beginPath();ctx.moveTo(prev[0],prev[1]);ctx.lineTo(at[0],at[1]);ctx.stroke()}
      ctx.beginPath();ctx.arc(at[0],at[1],points.length>100?2:3.3,0,2*Math.PI);ctx.fill();
      prev=[...at,dates[i]];
      if(points.length===1){ctx.textAlign="left";ctx.textBaseline="middle";ctx.fillText(fpct(v),Math.min(at[0]+8,w-57),at[1]-7)}
    });
  }
}

function tabSetup(id,attr,fn){
  $(id).addEventListener("click",e=>{
    const b=e.target.closest("button");if(!b||!b.dataset[attr])return;
    for(const node of $(id).querySelectorAll("button"))node.setAttribute("aria-pressed",node===b?"true":"false");
    fn(b.dataset[attr]);
  });
}
function prepareUpdates(){
  const options=model.history.filter(h=>h.events_file).reverse();
  put("updates-date",options.map(h=>{
    const opt=E("option",null,h.date);opt.value=h.date;return opt;
  }));
  if(!options.length){$("updates-date").disabled=true;put("event-list",[empty("公開可能な更新情報がありません。")]);return}
  loadEvents(options[0].date);
}
async function loadEvents(date){
  const request=++updateRequest,h=model.history.find(x=>x.date===date);
  eventDoc=null;eventPage=0;
  put("event-list",[empty("差分データを読み込んでいます…")]);put("event-pagination",[]);put("event-metrics",[]);put("changes-meta",[]);
  try{
    if(!h||!/^updates\/\d{4}-\d{2}-\d{2}-[0-9a-f]{16}\.json$/.test(h.events_file))throw new Error("無効な更新データパス");
    const doc=await getJSON("data/"+h.events_file);if(request!==updateRequest)return;
    if(doc.schema_version!==1||doc.snapshot_sha256!==h.snapshot_sha256||doc.observed_at!==h.observed_at||!Array.isArray(doc.events))throw new Error("観測と更新ファイルが一致しません");
    eventDoc=doc;
    $("changes-meta").textContent=doc.baseline?"初回観測のベースライン（前回と同じ観測）。":when(doc.previous_observed_at)+" → "+when(doc.observed_at);
    if(doc.warnings?.length)$("changes-meta").append(E("p","note","比較警告: "+doc.warnings.join(", ")));
    const counts=doc.summary.entities_by_type||{};
    const metrics=[["IPv6広告出現",counts.ipv6_gained||0,"positive"],["IPv6広告消失",counts.ipv6_lost||0,"negative"],["外部ドメイン変化",counts.external_domains_changed||0,""],["変化のあった大学",doc.summary.changed_entities,""]];
    put("event-metrics",metrics.map(([title,n,cls])=>add(E("div","event-metric"),span(title),E("b",cls,N(n)),span("校"))));
    renderEvents();
  }catch(e){if(request===updateRequest)put("event-list",[empty("更新情報を読み込めませんでした。 "+e.message)])}
}
function formatValue(v){
  if(v===null||v===undefined)return "—";
  if(typeof v==="string")return v;
  if(Array.isArray(v))return v.length?v.map(formatValue).join(", "):"∅";
  if(typeof v==="object"){
    if("preference" in v&&"target" in v)return v.preference+" "+v.target;
    if("owner" in v&&"target" in v)return v.owner+" → "+v.target;
    return JSON.stringify(v);
  }
  return String(v);
}
function renderEvents(){
  if(!eventDoc)return;
  const search=key($("event-search").value);
  const matching=eventDoc.events.filter(e=>{
    const group=eventFilter==="all"||eventFilter==="notable"?eventFilter==="all"||["ipv6","configuration","inventory"].includes(e.group)||["resolution_failed","resolution_recovered"].includes(e.type):e.group===eventFilter;
    return group&&(!search||key([e.name,e.entity_id,e.type,EVENT[e.type],e.service,e.qname,formatValue(e.before),formatValue(e.after)].join(" ")).includes(search));
  });
  const rank={ipv6:0,inventory:1,configuration:2,observation:3,address:4};
  matching.sort((a,b)=>(rank[a.group]??5)-(rank[b.group]??5)||a.name.localeCompare(b.name,"ja")||a.type.localeCompare(b.type));
  const size=15;eventPage=Math.min(eventPage,Math.max(0,Math.ceil(matching.length/size)-1));
  const events=matching.slice(eventPage*size,(eventPage+1)*size);
  put("event-list",events.length?events.map(e=>{
    const row=E("div","event");
    const label=E("span","event-badge "+e.type+" "+e.group,EVENT[e.type]||e.type);
    const details=E("div","event-detail");
    if(e.qname)add(details,span(e.qname+" "+(e.rrtype||"")+" · "));
    if(e.added||e.removed){
      if(e.removed?.length)add(details,E("del",null,"− "+formatValue(e.removed)),document.createTextNode(" "));
      if(e.added?.length)add(details,E("ins",null,"+ "+formatValue(e.added)));
    }else add(details,span(formatValue(e.before)),document.createTextNode(" → "),span(formatValue(e.after)));
    const title=add(E("div","event-title"),E("strong",null,e.name),span(CAT[e.category]||e.category||""),span(e.entity_id));
    return add(row,add(E("div"),label),add(E("div"),title,details),E("div","event-service",e.service?LABEL[e.service]:"対象情報"));
  }):[empty(eventDoc.baseline?"初回観測のため、差分はありません。":matching.length===0&&eventDoc.events.length?"条件に一致するイベントがありません。":"前回観測からの変化はありません。")]);
  paginate("event-pagination",matching.length,eventPage,size,p=>{eventPage=p;renderEvents()});
}
function renderDomains(){
  const data=model.external_domains[domainService]||[];
  if(!data.length){put("domains-table",[empty("外部ドメインは観測されませんでした。")]);return}
  const grid=E("div","domain-grid");const max=data[0].entities||1;
  add(grid,E("div","head","外部ドメイン"),E("div","head","観測数"),E("div","head number","大学数"),E("div","head number","IPv6あり"));
  for(const d of data.slice(0,12)){
    add(grid,E("div","domain-name",d.domain),add(E("div","bar"),bar(100*d.entities/max,"#269a8c")),E("div","number",N(d.entities)),E("div","number positive",N(d.present_entities)));
  }
  put("domains-table",[grid]);
}
function formatQuery(q){
  if(!q)return "—";
  return q.records.length?q.records.join(", "):q.status;
}
function hostDetails(a,service){
  const h=E("div","host");
  const title=a.target||a.fqdn;
  if(title)add(h,E("strong","mono",title),document.createTextNode(" "),statusPill(a.status));
  if(service==="mx")add(h,E("p",null,"優先度 "+a.preference+(a.implicit?" · implicit":"")));
  if(a.relation)add(h,E("p",null,"名前空間: "+a.relation));
  add(h,add(E("p",null,"A: "),E("span","mono",formatQuery(a.a))),add(E("p",null,"AAAA: "),E("span","mono",formatQuery(a.aaaa))));
  for(const [label,q] of [["A",a.a],["AAAA",a.aaaa]])if(q?.chain?.length)add(h,add(E("p",null,label+" CNAME: "),E("span","mono",q.chain.map(c=>c.owner+" → "+c.target).join(" / "))));
  if(a.external_domains?.length)add(h,E("p",null,"外部: "+a.external_domains.join(", ")));
  return h;
}
function details(r){
  const grid=E("div","detail-grid");
  for(const s of SERVICES){
    const v=r[s], panel=E("div","detail-service");add(panel,E("h4",null,LABEL[s]),statusPill(v.status));
    if(s==="web"){
      if(v.fqdn)add(panel,hostDetails(v,s));
    }else{
      if(v.domain)add(panel,E("p","mono",v.domain));
      add(panel,E("p",null,"方式: "+(v.mode||"—")+" · DNS: "+(v.query_status||"—")));
      if(v.coverage)add(panel,E("p",null,"IPv6あり "+v.coverage.present+" / "+v.coverage.targets+" ターゲット"));
      for(const a of v.hosts)add(panel,hostDetails(a,s));
    }
    add(grid,panel);
  }
  const td=E("td");td.colSpan=5;add(td,E("p","mono",r.id),grid);
  return add(E("tr","detail-row"),td);
}
function renderUniversities(){
  const category=$("university-category").value, service=$("university-service").value,status=$("university-status").value,search=key($("university-search").value);
  univRows=model.entities.filter(r=>(category==="all"||r.category===category)&&(status==="all"||(service==="any"?SERVICES.some(s=>r[s].status===status):r[service].status===status))&&(!search||r.searchText.includes(search)));
  const size=25;universityPage=Math.min(universityPage,Math.max(0,Math.ceil(univRows.length/size)-1));
  $("university-count").textContent=N(univRows.length)+" / "+N(model.entities.length)+" 校";
  const content=[];
  for(const r of univRows.slice(universityPage*size,(universityPage+1)*size)){
    const tr=E("tr"),cell=E("td"),btn=E("button","univ-name");
    btn.type="button";btn.setAttribute("aria-expanded",openEntities.has(r.id)?"true":"false");
    add(btn,span(openEntities.has(r.id)?"▾":"▸","caret"),document.createTextNode(r.name));
    btn.addEventListener("click",()=>{if(openEntities.has(r.id))openEntities.delete(r.id);else openEntities.add(r.id);renderUniversities();const restored=[...$("university-table").querySelectorAll("button")].find(x=>x.dataset.id===r.id);restored?.focus({preventScroll:true})});
    btn.dataset.id=r.id;add(cell,btn,E("span","fqdn",r.web.fqdn||r.id));
    add(tr,cell,E("td",null,CAT[r.category]||r.category));
    for(const s of SERVICES){const td=add(E("td"),statusPill(r[s].status));if(s!=="web"&&r[s].status==="present")add(td,E("span","scope-mini",r[s].scope));add(tr,td)}
    content.push(tr);if(openEntities.has(r.id))content.push(details(r));
  }
  if(!content.length){const td=add(E("td"),empty("条件に一致する大学がありません。"));td.colSpan=5;content.push(add(E("tr"),td))}
  put("university-table",content);
  paginate("university-pagination",univRows.length,universityPage,size,p=>{universityPage=p;openEntities.clear();renderUniversities()});
}
function csvCell(s){
  s=String(s??"");if(/^[=+\-@\t\r]/.test(s))s="'"+s;
  return '"'+s.replaceAll('"','""')+'"';
}
function downloadCSV(){
  const rows=[["entity_id","name","category","web_fqdn","web_status","ns_domain","ns_status","ns_scope","mx_domain","mx_status","mx_scope"]];
  for(const r of univRows)rows.push([r.id,r.name,r.category,r.web.fqdn,r.web.status,r.ns.domain,r.ns.status,r.ns.scope,r.mx.domain,r.mx.status,r.mx.scope]);
  const blob=new Blob(["\uFEFF"+rows.map(r=>r.map(csvCell).join(",")).join("\r\n")],{type:"text/csv;charset=utf-8"});
  const url=URL.createObjectURL(blob),a=E("a");a.href=url;a.download="6o-universities-"+model.current.date+".csv";document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
}
async function init(){
  try{
    model=await getJSON("data/dashboard.json");
    if(model.schema_version!==1||!model.current?.stats?.overall||!Array.isArray(model.entities)||!Array.isArray(model.history))throw new Error("未対応のデータ形式");
    for(const r of model.entities)r.searchText=key([r.id,r.name,r.category,r.web.fqdn,r.ns.domain,r.mx.domain,...SERVICES.flatMap(s=>r[s].external_domains||[]),...["ns","mx"].flatMap(s=>r[s].hosts.map(h=>h.target))].join(" "));
    $("load-state").hidden=true;$("dashboard").hidden=false;
    renderOverview();renderHistory();prepareUpdates();renderDomains();renderUniversities();
    for(const id of ["history-category","history-range"])$(id).addEventListener("change",renderHistory);
    new ResizeObserver(drawChart).observe($("trend-chart"));
    $("updates-date").addEventListener("change",e=>loadEvents(e.target.value));
    tabSetup("event-tabs","filter",v=>{eventFilter=v;eventPage=0;renderEvents()});
    $("event-search").addEventListener("input",()=>{eventPage=0;renderEvents()});
    tabSetup("domain-tabs","service",v=>{domainService=v;renderDomains()});
    for(const id of ["university-search","university-category","university-service","university-status"])$(id).addEventListener(id==="university-search"?"input":"change",()=>{universityPage=0;openEntities.clear();renderUniversities()});
    $("download-csv").addEventListener("click",downloadCSV);
  }catch(e){
    $("dashboard").hidden=true;$("load-state").hidden=false;$("load-state").classList.add("error");
    $("load-state").textContent="観測データを読み込めませんでした。公開用データを build_dashboard.py で生成し、HTTP サーバから開いてください。 ("+e.message+")";
    console.error(e);
  }
}
init();
