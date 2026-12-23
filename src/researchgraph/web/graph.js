"use strict";

// One paper per arXiv ID, in newest recommendation order. Never copy a raw paper into an export.
const facets = [
  ["author","authors","署名"], ["topic","topics","主题"], ["keyword","keywords","关键词"]
];

function graphData(items, fictional) {
  const nodes=new Map(), edges=[];
  for(const p of items) {
    const source="paper:"+p.paper_id;
    if(nodes.has(source)) continue;
    nodes.set(source,{id:source,type:"paper",label:p.title,version:p.version_no??null,day:p.day});
    for(const [type,field] of facets) {
      for(const label of new Set(p[field])) {
        if(!label) continue;
        const target=type+":"+label;
        if(!nodes.has(target)) nodes.set(target,{id:target,type,label});
        edges.push({source,target,type});
      }
    }
  }
  return {schema:"researchgraph/1",demo:fictional,nodes:[...nodes.values()],edges};
}

// A missing report is not a measured zero. Multiple runs of the same paper count once per term/day.
function termWeek(history,issues=[]) {
  if(!history.length) return [];
  const end=Date.parse(history[0].time.slice(0,10));
  const days=Array.from({length:7},(_,i)=>({
    date:new Date(end-(6-i)*86400000).toISOString().slice(0,10),
    observed:false, partial:false, evidenceIssue:false, terms:new Map()
  }));
  for(const batch of history) {
    const day=days.find(d=>d.date===batch.time.slice(0,10));
    if(!day) continue;
    day.observed=true;
    if(batch.collection_status?batch.collection_status!=="complete":batch.incomplete) day.partial=true;
    if(!trendEvidenceUsable(trendKeywordEvidence([batch]).state)) day.evidenceIssue=true;
    for(const p of batch.items) for(const term of p.keywords) {
      if(!day.terms.has(term)) day.terms.set(term,new Set());
      day.terms.get(term).add(p.paper_id);
    }
  }
  for(const issue of issues) {
    const day=days.find(entry=>entry.date===issue.date);
    if(day) day.partial=true;
  }
  return days;
}

function trendHotspotValue(day,term) {
  if(!day.observed) return null;
  const count=day.terms.get(term)?.size||0;
  return day.evidenceIssue&&count===0?null:count;
}

function authorMatches(items,center) {
  const names=new Set(center.authors);
  return items.filter(p=>p.paper_id!==center.paper_id).map(p=>({
    paper:p,authors:[...new Set(p.authors.filter(name=>names.has(name)))]
  })).filter(e=>e.authors.length)
    .sort((a,b)=>b.authors.length-a.authors.length||b.paper.score-a.paper.score||
      a.paper.paper_id.localeCompare(b.paper.paper_id));
}

function exportGraph() {
  const blob=new Blob([JSON.stringify(graphData(papers,demo),null,2)],{type:"application/json"});
  const link=el("a");
  link.href=URL.createObjectURL(blob);
  link.download="ResearchGraph-"+(demo?"demo-":"")+"graph.json";
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(()=>URL.revokeObjectURL(link.href),30000);
}

function hotspots() {
  const issues=typeof data!=="undefined"&&Array.isArray(data.issues)?data.issues:[];
  const quality=trendKeywordWarning(batches,issues),qualityBox=$("hotspotQuality");
  if(qualityBox) { qualityBox.hidden=!quality; qualityBox.textContent=quality; }
  const regular=batches.filter(b=>!b.archive_day&&b.report_integrity!=="invalid"&&
    !b.ambiguous_intent&&!b.coverage_superseded);
  const active=regular.length===batches.length?papers:
    [...new Map(regular.flatMap(b=>b.items).reverse().map(p=>[p.paper_id,p])).values()];
  const terms=hotTerms(active), days=termWeek(regular,issues), box=$("hotspots");
  box.replaceChildren();
  if(!days.length||!terms.length) return box.append(el("p","empty","暂无匹配的关键词。"));
  $("weekLabel").textContent=days[0].date+" 至 "+days[6].date.slice(5)+" · UTC";
  for(const [term,n] of terms.slice(0,12)) {
    const b=button("","term",()=>{
      page="all";
      exactTerm=term;
      $("progress").value=$("topic").value="";
      $("search").value=term;
      index=0;
      render();
      $("count").scrollIntoView({block:"center"});
    });
    const series=el("span","series");
    const values=days.map(d=>trendHotspotValue(d,term));
    const max=Math.max(1,...values);
    days.forEach((d,i)=>{
      const count=values[i], uncertain=d.observed&&d.evidenceIssue&&count===null;
      const label=count===null?(uncertain?"?":"–"):String(count)+(d.partial||d.evidenceIssue?"*":"");
      const cell=el("span",null,label);
      cell.title=d.date+" · "+(count===null
        ?(uncertain?"关键词证据不完整，不能确认零命中":"无日报")
        :count+" 篇"+(d.evidenceIssue?"（仅已确认命中，关键词证据可能不完整）":d.partial?"（不完整）":""));
      cell.setAttribute("aria-label",cell.title);
      const bar=el("i");
      bar.style.height=(17*count/max)+"px";
      cell.append(bar);
      series.append(cell);
    });
    b.append(el("span",null,term),el("b",null,n+" 篇"),series);
    box.append(b);
  }
}

function researchGraph() {
  hotspots();
  renderTermTrends(batches,typeof data!=="undefined"&&Array.isArray(data.issues)?data.issues:[]);
  const select=$("focus");
  if(!select.options.length) for(const p of papers) select.add(new Option(p.title,p.paper_id));
  select.disabled=$("relationMode").disabled=$("exportGraph").disabled=!papers.length;
  select.onchange=$("relationMode").onchange=drawNetwork;
  $("exportGraph").onclick=exportGraph;
  drawNetwork();
}

function refocusGraph(id) {
  if($("dialog").open) $("dialog").close();
  if(page!=="graph") switchPage("graph");
  $("focus").value=id;
  drawNetwork();
  $("focus").focus();
}

function facetDetail(node,offset=0) {
  const [,field,name]=facets.find(([type])=>type===node.type);
  const matches=papers.filter(p=>p[field].includes(node.label));
  const body=el("div","facet-list");
  for(const p of matches.slice(offset,offset+10)) {
    body.append(button(p.title,"paper",()=>refocusGraph(p.paper_id)));
  }
  const prev=button("上一页","outline",()=>facetDetail(node,offset-10));
  const next=button("下一页","outline",()=>facetDetail(node,offset+10));
  prev.disabled=!offset;
  next.disabled=offset+10>=matches.length;
  const nav=el("div","spread");
  if(matches.length>10) nav.append(prev,el("small",null,(1+offset/10)+" / "+Math.ceil(matches.length/10)),next);
  modal(name+" · "+matches.length+" 篇",el("h2",null,node.label),
    el("p","hint",(field==="authors"?"同名作者可能是不同的人。":"")+"选择一篇论文设为中心。"),body,nav);
}

function drawNetwork() {
  const center=library.get($("focus").value), list=$("neighbors");
  list.replaceChildren();
  $("canvasWrap").hidden=!center;
  const byName=$("relationMode").value==="author";
  const edges=!center?[]:byName?authorMatches(papers,center):relatedPapers(papers,center);
  const shown=edges.slice(0,6);
  $("relationCount").textContent="展示 "+shown.length+" / "+edges.length+" 篇";
  $("method").textContent=byName?"按共同署名数、推荐得分排序。同名作者可能是不同的人。":
    "按共同关键词数、共同主题数、推荐得分排序。最多展示 6 篇。";
  if(!center) return list.append(el("p","empty","还没有论文。"));
  const items=[center,...shown.map(e=>e.paper)];
  const graph=graphData(items,demo);
  const counts=new Map();
  for(const e of graph.edges) counts.set(e.target,(counts.get(e.target)||0)+1);
  const groups=facets.map(([type])=>graph.nodes.filter(n=>n.type===type)
    .sort((a,b)=>counts.get(b.id)-counts.get(a.id)));
  const [authors,subjects,terms]=groups;
  const tags=[...subjects,...terms].sort((a,b)=>counts.get(b.id)-counts.get(a.id));
  // Keep the most shared labels visible and allow paging through every high-author-count paper.
  let a=0,t=0;
  function redraw() {
    const visible=[...authors.slice(a,a+7),...tags.slice(t,t+7)];
    const positions=graph.nodes.filter(n=>n.type==="paper");
    positions.forEach((n,i)=>{n.rank=i;});
    const ordered=positions.slice(1);
    ordered.splice(Math.floor(ordered.length/2),0,positions[0]);
    drawCanvas(ordered,visible,graph.edges,center.paper_id);
    for(const [id,arr,start,label] of [["moreAuthors",authors,a,"署名"],["moreTags",tags,t,"主题与关键词"]]) {
      const b=$(id);
      b.hidden=arr.length<=7;
      b.textContent=label+" "+(1+start/7)+"/"+Math.ceil(arr.length/7)+" ›";
    }
  }
  $("moreAuthors").onclick=()=>{a=a+7>=authors.length?0:a+7;redraw();};
  $("moreTags").onclick=()=>{t=t+7>=tags.length?0:t+7;redraw();};
  redraw();
  if(!shown.length) list.append(el("p","empty",byName?"没有其他论文包含相同署名。":"没有其他论文命中相同的关键词或主题。"));
  shown.forEach(({paper:p,terms,topics,authors},i)=>{
    const box=el("div","neighbor"), body=el("div");
    const reasons=[];
    if(authors?.length) reasons.push("署名 · "+authors.join(" / "));
    if(terms?.length) reasons.push("关键词 · "+terms.join(" / "));
    if(topics?.length) reasons.push("主题 · "+topics.join(" / "));
    body.append(button(p.title,"paper",()=>detail(p)),el("p",null,reasons.join("　")));
    box.append(el("b",null,String(i+1).padStart(2,"0")),body,
      button("设为中心","recenter",()=>refocusGraph(p.paper_id)));
    list.append(box);
  });
}
