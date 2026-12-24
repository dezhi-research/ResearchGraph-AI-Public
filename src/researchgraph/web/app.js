"use strict";
const $ = id => document.getElementById(id);
const seed = JSON.parse($("payload").textContent);
const live=Boolean(seed.studio);
const data=live ? await connectStudio() : seed;
const paths = {
  moon:"M20 15A9 9 0 0 1 9 4a9 9 0 1 0 11 11Z",
  sun:"M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M5 19l1-1M18 6l1-1M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0",
  sliders:"M3 7h5m4 0h9M3 17h10m4 0h4M8 5h4v4H8zM13 15h4v4h-4z",
  run:"M20 10a8 8 0 0 0-14-4L3 9m0-5v5h5m-4 5a8 8 0 0 0 14 4l3-3m0 5v-5h-5",
  graph:"M5 5h4v4H5zM16 3h4v4h-4zM10 16h4v4h-4zM9 7l7-2M7 9l5 7m6-9-6 9",
  download:"M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5",
  library:"M4 4v16M9 4v16M14 5l5 15M2 20h9",
  bookmark:"M6 4q0-1 1-1h10q1 0 1 1v17l-6-4-6 4z",
  calendar:"M4 5h16v16H4zM8 3v4m8-4v4M4 10h16M8 14h2m4 0h2m-8 3h2",
  help:"M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M9 9a3 3 0 1 1 4 3q-1 .5-1 2m0 3h.01",
  book:"M12 6Q8 3 2 5v14q6-2 10 1 4-3 10-1V5q-6-2-10 1v14",
  arrow:"M4 12h16m-6-6 6 6-6 6",
  layers:"m12 3 10 5-10 5L2 8zM2 12l10 5 10-5M2 16l10 5 10-5",
  tag:"M3 3h9l9 9-9 9-9-9zM8 8h.1",
  search:"M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0m-2 5 6 6",
  filter:"M3 6h18M6 12h12m-9 6h6",
  sort:"M7 20V4L3 8m4-4 4 4m6-4v16l-4-4m4 4 4-4",
  close:"m6 6 12 12M18 6 6 18",
  file:"M5 2h9l5 5v15H5zM14 2v6h5M8 12h8m-8 4h6",
};
function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}
function svg(tag, attrs) {
  const e = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key,value] of Object.entries(attrs)) e.setAttribute(key, value);
  return e;
}
function icon(name, size=18) {
  const node = svg("svg",{viewBox:"0 0 24 24",width:size,height:size,fill:"none",
    stroke:"currentColor","stroke-width":1.8,"stroke-linejoin":"round","stroke-linecap":"round","aria-hidden":true});
  node.append(svg("path",{d:paths[name]}));
  return node;
}
document.querySelectorAll("[data-icon]").forEach(e=>e.append(icon(e.dataset.icon)));
function button(label, cls, fn) {
  const b = el("button",cls,label);
  b.onclick = fn;
  return b;
}
function notice(msg) {
  $("notice").hidden = false;
  $("notice").textContent += msg+" ";
}
const {batches, demo} = data;
const publicHub=!live&&data.publicHub===true;
const observations=batches.filter(b=>!b.archive_day&&b.report_integrity!=="invalid"&&
  !b.ambiguous_intent&&!b.coverage_superseded);
const library = new Map();
for (const batch of batches) {
  for (const p of batch.items) {
    p.day = batch.time.slice(0,10);
    if (!library.has(p.paper_id)) library.set(p.paper_id,p);
  }
}
const papers = [...library.values()];
const topics = [...new Set(papers.flatMap(p=>p.topics))];
const storageKey = "researchgraph.saved."+data.key;
let saved = new Set(), persistent = true;
function storageError() {
  if (persistent) notice("浏览器无法保存收藏，当前更改仅在本次打开期间有效。");
  persistent = false;
}
try {
  const value = live ? papers.filter(p=>data.reading[p.paper_id]?.saved).map(p=>p.paper_id)
    : JSON.parse(localStorage.getItem(storageKey) || "[]");
  if (!Array.isArray(value)) throw Error();
  saved = new Set(value.filter(id=>typeof id==="string"));
} catch {storageError();}
if (data.skipped) notice("已跳过 "+data.skipped+" 份无效或无法读取的日报。");
if (batches.some(b=>b.incomplete)) notice("部分日报不完整，请在科研日报中查看具体提示。");
$("mode").textContent = demo ? "虚构演示" : live ? "本地工作台" : publicHub ? "公开日报" : "本地快照";
$("mode").classList.toggle("demo",demo);
$("total").textContent = papers.length;
$("subjects").textContent = topics.length;
$("editions").textContent = batches.length;
for (const topic of topics) $("topic").add(new Option(topic,topic));
for (const b of batches) {
  $("edition").add(new Option((b.archive_day?"补采 "+b.archive_day+" · ":"")+b.time.slice(0,16).replace("T"," ")+" UTC  ·  "+b.id.slice(0,8),b.id));
}
function trend() {
  if (!observations.length) { $("range").textContent="暂无日常采集"; return; }
  const end = Date.parse(observations[0].time.slice(0,10));
  const days = Array.from({length:7},(_,i)=>new Date(end-(6-i)*86400000).toISOString().slice(0,10));
  const counts = days.map(day=>{
    const hits = observations.filter(b=>b.time.startsWith(day));
    return hits.length ? new Set(hits.flatMap(b=>b.items.map(p=>p.paper_id))).size : null;
  });
  $("range").textContent = "按日去重 · UTC";
  const chart = svg("svg",{viewBox:"0 0 420 78",preserveAspectRatio:"none",role:"img",
    "aria-label":days.map((d,i)=>d+" "+(counts[i]??"无日报")).join("，")});
  const grad = svg("linearGradient",{id:"fade",x1:0,x2:0,y1:0,y2:1});
  grad.append(svg("stop",{offset:0,"stop-color":"#40bd9d","stop-opacity":.32}),
    svg("stop",{offset:1,"stop-color":"#40bd9d","stop-opacity":.02}));
  chart.append(grad);
  for (const y of [24,47,70]) chart.append(svg("path",{d:"M18 "+y+"h384",stroke:"#e1e9e7","stroke-dasharray":"4 4"}));
  const labels = el("div","labels");
  let prev = null;
  counts.forEach((n,i)=>{
    const x=18+i*64, y=70-48*n/Math.max(1,...counts);
    const label=el("span",null,days[i].slice(5).replace("-","/"));
    labels.append(label);
    if (n!==null && prev) {
      const line="M"+prev.x+" "+prev.y+"L"+x+" "+y;
      chart.append(svg("path",{d:line+"V70H"+prev.x+"Z",fill:"url(#fade)"}),
        svg("path",{d:line,stroke:"#078674","stroke-width":2.4,fill:"none"}));
    }
    prev = n===null ? null : {x,y};
  });
  counts.forEach((n,i)=>{
    const x=18+i*64, y=70-48*n/Math.max(1,...counts);
    if(n!==null) chart.append(svg("circle",{cx:x,cy:y,r:3.6,fill:"white",stroke:"#078674","stroke-width":2}));
    const text=svg("text",{x,y:y-9,"text-anchor":"middle",fill:n===null?"#94a6a4":"#087462","font-size":12,"font-weight":600});
    text.textContent = n??"–";
    chart.append(text);
  });
  $("chart").append(chart,labels);
}
function showHistory() {
  const root=$("historyStatus");
  const asOf=demo&&batches.length?trendDate(batches[0].time):new Date().toISOString().slice(0,10);
  const {days,latest,archived,other}=historyCoverage(batches,data.issues||[],asOf);
  const count=n=>days.slice(0,n).filter(d=>d.state==="complete").length;
  const status=days[0].state==="uncertain"?"今日数据需核对":
    latest===asOf?"今日已采集":latest?"最近日常采集 "+latest:"暂无日常采集";
  const title=el("div","spread");
  title.append(el("strong",null,"采集记录 · "+(demo?"虚构演示":status)),
    el("span",null,"截至 "+asOf+" UTC"));
  const meters=el("div","history-meters");
  for(const n of [14,60]) {
    const item=el("div"),meter=el("progress");
    meter.max=n;meter.value=count(n);
    meter.setAttribute("aria-label","近 "+n+" 天采集完整天数");
    item.append(el("span",null,"近 "+n+" 天 · 完整 "+count(n)+"/"+n+" 天"),meter);
    meters.append(item);
  }
  const info=el("details");
  info.append(el("summary",null,"查看缺口与补采记录 · 历史补采 "+archived+" 份"),
    el("p",null,"按本地日报计算，包含当天。只统计正常滚动采集，不能据此确认定时任务已开启、自然日已结束或两期可比。"));
  for(const [type,label] of [["missing","无日报"],["uncertain","采集不全或口径不明"]]) {
    const list=days.filter(d=>d.state===type).map(d=>d.date);
    info.append(el("p",null,label+" · "+(list.join("、")||"无")));
  }
  if(other) info.append(el("p",null,"其他时间范围或元数据不足的日报 "+other+" 份。"));
  for(const batch of batches.filter(b=>b.archive_day)) {
    info.append(button("投稿日 "+batch.archive_day+" · "+batch.items.length+" 篇推荐 · "+
      (batch.collection_status==="complete"?"完整":"覆盖不足"),"outline",()=>{
      $("edition").value=batch.id;switchPage("daily");
    }));
  }
  root.append(title,meters);
  if(latest&&days[0].state==="uncertain")
    root.append(el("p",null,"最近日常采集 "+latest+" · 请检查采集覆盖和日报文件。"));
  root.append(info);
  if(scheduleShouldRender(live,demo,data.schedule)) {
    const summary=scheduleSummary(data.schedule),box=el("div","schedule-status");
    box.append(el("strong",null,"每日自动采集 · "+summary.state));
    for(const [label,value] of summary.rows) box.append(el("p",null,label+"："+value));
    const failures=el("ul");
    for(const reason of summary.failures) failures.append(el("li",null,reason));
    box.append(el("p",null,"近期失败原因："),failures,el("p",null,summary.guidance),
      el("pre",null,summary.commands.join("\n")),el("p",null,summary.note));
    root.append(box);
  }
}
showHistory();
trend();
evolutionOpen=!live&&seed.view==="evolution";
const demoHome=!live&&(Boolean(seed.demoIntro)||publicHub)&&batches.length>0;
let page=demoHome?"home":evolutionOpen?"discover":!live&&["graph","discover"].includes(seed.view)?seed.view:"all", index=0, exactTerm="";
const size=10;
function modal(title,...children) {
  $("dialogTitle").textContent = title;
  $("details").replaceChildren(...children);
  $("close").onclick=()=>$("dialog").close();
  $("dialog").oncancel=null;
  $("dialog").showModal();
  $("dialog").scrollTop=0;
}
$("close").onclick=()=>$("dialog").close();
$("help").onclick=()=>modal("使用说明",
  el("h2",null,"本地论文库"),
  el("p",null,"按最新收录批次合并相同 arXiv 编号。搜索涵盖标题、作者、主题、评分理由和已载入的摘要。导出清单包含当前筛选的所有页。趋势按每天的推荐论文去重，短横线表示当天没有日报。"),
  el("h3",null,"更新数据"),
  el("p",null,"在你的项目配置所在目录运行以下命令，再打开生成的页面。虚构演示不会混入真实数据。"),
  el("code",null,live?"researchgraph studio --open":"researchgraph dashboard --open"),
  el("p",null,live?"在研究设置中管理方向与模型。确认采集后才会发送检索请求。每次运行默认关闭模型分析。":"若有配套数据库，可添加 --with-abstracts。研究图谱按共同关键词数、共同主题数和得分选出最多 6 篇关联论文。点击热点词即可筛选。"),
  el("h3",null,"研究图谱"),
  el("p",null,"选择中心论文或从论文详情进入。可按相似内容或同名作者浏览，点击署名、主题和关键词查找其他论文。图谱 JSON 包含全库标题、署名、研究主题和匹配词，分享前请检查隐私。"),
  el("h3",null,"收藏与隐私"),
  el("p",null,live?"笔记、收藏与偏好保存在项目 data 目录。请勿分享工作台链接。只有确认采集或点击外部链接才会联网。":"收藏仅保存于当前浏览器和文件位置。移动文件、清除浏览数据或使用隐私窗口可能丢失收藏。网页包含本地研究内容，请勿公开上传。点击论文详情中的原文链接才会访问 arXiv。"));
function detail(p) {
  const nodes=[el("h2",null,p.title),el("p",null,p.authors.join(", ")),
    el("p",null,p.paper_id+(p.version_no?" v"+p.version_no:"")+" · "+p.day+" 收录"),
    el("h3",null,"入选理由"),
    el("p",null,"推荐得分  "+p.score.toFixed(4)),el("p",null,p.reason)];
  const explore=button("在图谱中查看最新收录版本","outline open-graph",()=>refocusGraph(p.paper_id));
  explore.prepend(icon("graph"));
  if (p.url) {
    const a=el("a",null,"在 arXiv 阅读原文 ↗");
    a.href=p.url; a.target="_blank"; a.rel="noreferrer noopener";
    nodes.push(a);
  }
  nodes.push(explore);
  if (p.relevance) nodes.push(el("h3",null,"主题关联"), el("p",null,p.relevance));
  nodes.push(readingEditor(p),...analysisNodes(p));
  if (p.questions.length) nodes.push(el("h3",null,"阅读问题"),...p.questions.map(q=>el("p",null,q)));
  modal("论文详情",...nodes);
}
async function save(p,b) {
  const id = p.paper_id;
  if(live) {
    b.disabled=true;
    try { await storeReading(id,{saved:!saved.has(id)}); }
    catch (err) {notice(err.message);return;}
    finally {b.disabled=false;}
  }
  if (saved.has(id)) saved.delete(id); else saved.add(id);
  if (!live && persistent) {
    try {localStorage.setItem(storageKey,JSON.stringify([...saved]));} catch {storageError();}
  }
  if (page==="saved") render();
  else {setSave(b,p);updateCount();}
}
function setSave(b,p) {
  const on=saved.has(p.paper_id);
  b.setAttribute("aria-pressed",String(on));
  b.title=on?"取消收藏":"添加收藏";
  b.setAttribute("aria-label",b.title+" "+p.title);
}
function updateCount() {
  $("savedCount").textContent=papers.filter(p=>saved.has(p.paper_id)).length;
}
function row(p) {
  const r=el("article","row");
  const tile=el("div","tile tone"+(topics.indexOf(p.topics[0])%4));
  tile.append(icon("file",27));
  const info=el("div","info"), meta=el("div","meta"), tags=el("div","tags");
  const authors = p.authors.slice(0,3).join(", ")+(p.authors.length>3?" 等":"");
  for(const part of [authors,p.day+" 收录",demo?"虚构样例":"arXiv "+p.paper_id]) {
    if(part) meta.append(el("span",null,part));
  }
  for(const t of p.topics) tags.append(el("span","tag",t));
  const entry=readingEntry(p.paper_id);
  if(entry.status!=="unread") tags.append(el("span","tag active-status",entry.status==="read"?"已读":"在读"));
  if(entry.note) tags.append(el("span","tag notes-tag","有笔记"));
  if(p.claims.length) tags.append(el("span","tag ai","AI 引文 · "+p.claims.length+" 条"));
  if(p.abstract) tags.append(el("span","tag local","含摘要"));
  info.append(button(p.title,"paper",()=>detail(p)),meta,tags);
  const score=el("div","score",p.score.toFixed(2));
  score.append(el("small",null,"相关度"));
  const star=button("","square save",()=>save(p,star));
  star.append(icon("bookmark",21));
  setSave(star,p);
  r.append(tile,info,score,star);
  return r;
}
function daily() {
  const batch = batches[$("edition").selectedIndex];
  $("edition").disabled=!batch;
  if (!batch) return $("brief").replaceChildren(el("div","empty","还没有可预览的日报。"));
  const head=el("div","briefHead");
  head.append(el("h2",null,batch.time.slice(0,10)+" · 科研日报"),
    el("p",null,"候选 "+batch.candidates+" 篇  ·  推荐 "+batch.items.length+" 篇  ·  "+(batch.incomplete?"结果不完整":"结果完整")),
    el("p",null,"批次 "+batch.id));
  if(publicHub) {
    const outcome=publicOutcome(batch);
    head.append(el("p",outcome.type==="selected"?"hint":"warning",outcome.text));
  }
  if(batch.archive_day) head.append(el("p",null,"历史补采 · UTC 投稿日 "+batch.archive_day+"，不计入日常趋势。"));
  for(const w of batch.warnings) head.append(el("div","warning",w));
  $("brief").replaceChildren(head,...batch.items.map(row));
  if(!batch.items.length) $("brief").append(el("div","empty","本批次无推荐论文。"));
}
function clearFilters() {
  exactTerm="";
  $("progress").value="";
  $("topic").value=""; $("search").value=""; index=0; render();
}
function render() {
  updateCount();
  const titles={home:"科研日报与热点",all:"论文库",saved:"我的收藏",daily:"科研日报",graph:"研究图谱",discover:"新词发现"};
  $("title").textContent=titles[page];
  document.title=(page==="home"&&demo?"虚构示例 · ":"")+titles[page]+" · ResearchGraph AI";
  $("demoIntro").hidden=page!=="home";
  $("pageHeading").hidden=page==="home";
  for(const b of document.querySelectorAll("[data-page]")) {
    if (b.dataset.page===page) b.setAttribute("aria-current","page");
    else b.removeAttribute("aria-current");
  }
  const welcome=live&&!batches.length&&data.firstRun&&page==="all";
  $("welcome").hidden=!welcome;
  $("historyStatus").hidden=page!=="all"||welcome;
  $("overview").hidden=page!=="all" || !batches.length;
  $("discover").hidden=page!=="discover";
  $("graph").hidden=page!=="graph";
  $("library").hidden=welcome||(page!=="all"&&page!=="saved");
  $("daily").hidden=page!=="daily";
  $("latest").hidden=live||page==="daily"||!batches.length;
  $("subtitle").textContent=page==="daily"?"按批次查看推荐清单，时间以 UTC 为准。":
    page==="saved"?(live?"收藏保存在本地工作台中。":"收藏保存在这个浏览器中。"):
    batches.length?"最近收录于 "+batches[0].time.slice(0,10)+"  ·  相同论文仅展示最近一次推荐":
    "当前目录暂无日报。";
  if(welcome||page==="home") return;
  if(page==="daily") return daily();
  if(page==="discover") {
    $("subtitle").textContent="跟踪推荐库中的研究方向，发现新词并核对相关论文。";
    return renderDiscovery();
  }
  if(page==="graph") {
    $("subtitle").textContent="浏览个人推荐库的论文关系与关键词变化；不代表整个学术界的研究热度。连线不代表引用关系。";
    return researchGraph();
  }
  const q=$("search").value.trim().toLowerCase(), topic=$("topic").value;
  const progress=$("progress").value;
  const result=papers.filter(p=>matchesProgress(p,progress)&&(page==="all"||saved.has(p.paper_id))&&(!topic||p.topics.includes(topic))&&
    (exactTerm?p.keywords.includes(exactTerm):
    [p.title,p.paper_id,p.reason,p.abstract,readingEntry(p.paper_id).note,...p.authors,...p.topics,...p.keywords]
      .join(" ").toLowerCase().includes(q)));
  if($("order").value==="score") result.sort((a,b)=>b.score-a.score);
  if($("order").value==="title") result.sort((a,b)=>a.title.localeCompare(b.title));
  $("count").textContent=(q||topic||progress?"筛选结果":page==="saved"?"已收藏":"全部论文")+" · "+result.length;
  $("clear").hidden=!(q||topic||progress);
  $("export").disabled=!result.length;
  $("export").title="导出全部 "+result.length+" 篇筛选结果为 CSV";
  $("export").onclick=()=>downloadList(result);
  const pages=Math.ceil(result.length/size);
  index=Math.max(0,Math.min(index,pages-1));
  $("rows").replaceChildren(...result.slice(index*size,(index+1)*size).map(row));
  if (!result.length) {
    const empty=el("div","empty");
    empty.append(el("p",null,q||topic||progress?"没有找到符合条件的论文。":page==="saved"?
      "点击论文右侧的书签即可收藏。":batches.length?"现有日报暂无推荐论文。":
      live?"先在「研究设置」选好研究方向，再点「采集与日报」获取论文。":
      "请在已有日报的项目目录重新生成页面，或使用 researchgraph dashboard --demo --open 体验虚构示例。"));
    if(q||topic||progress) empty.append(button("清除筛选",null,clearFilters));
    else if(page==="saved") empty.append(button("浏览论文库",null,()=>switchPage("all")));
    $("rows").append(empty);
  }
  $("pages").replaceChildren();
  if(pages>1) {
    const move=step=>{index+=step;render();$("count").scrollIntoView({block:"start"});};
    const prev=button("上一页",null,()=>move(-1)), next=button("下一页",null,()=>move(1));
    prev.disabled=index===0;next.disabled=index===pages-1;
    $("pages").append(prev,el("span",null,(index+1)+" / "+pages),next);
  }
}
function switchPage(view) {
  page=view;
  clearFilters();
}
for (const b of document.querySelectorAll("[data-page]")) b.onclick=()=>{
  switchPage(b.dataset.page);
  if(b.dataset.page==="home") focusDemoHeading("demoIntroTitle");
};
$("latest").onclick=()=>{$("edition").selectedIndex=0;switchPage("daily");};
$("edition").onchange=daily;
$("clear").onclick=clearFilters;
$("search").oninput=()=>{exactTerm="";index=0;render();};
$("progress").onchange=$("topic").onchange=$("order").onchange=()=>{index=0;render();};
setupDemoIntro();
initDesk();
render();
