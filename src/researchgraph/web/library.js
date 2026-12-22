"use strict";

// Input is the library's most recent recommendation per arXiv identity.
function hotTerms(items) {
  const frequency = new Map();
  for (const p of items) {
    for (const term of new Set(p.keywords)) frequency.set(term,(frequency.get(term)||0)+1);
  }
  return [...frequency].sort((a,b)=>b[1]-a[1]||a[0].localeCompare(b[0]));
}

function relatedPapers(items, center) {
  const common = (a,b) => [...new Set(a.filter(x=>b.includes(x)))];
  return items.filter(p=>p.paper_id!==center.paper_id).map(p=>({
    paper:p,
    terms:common(center.keywords,p.keywords),
    topics:common(center.topics,p.topics)
  })).filter(edge=>edge.terms.length||edge.topics.length)
    .sort((a,b)=>b.terms.length-a.terms.length||b.topics.length-a.topics.length||
      b.paper.score-a.paper.score||a.paper.paper_id.localeCompare(b.paper.paper_id));
}

function readingList(items, demo) {
  // CSV quoting alone does not stop spreadsheet programs from evaluating formulas.
  function cell(value) {
    let text=String(value??"").replace(/[\u0000-\u001f\u007f]/g," ");
    if (/^[\s\u200b\ufeff]*[=+\-@＝＋－＠]/u.test(text)) text="'"+text;
    return '"'+text.replaceAll('"','""')+'"';
  }
  const rows=[["来源","论文编号","版本","论文标题","作者","收录日期 UTC","主题","关键词","得分","原文"]];
  for(const p of items) rows.push([
    demo?"虚构演示":"arXiv",p.paper_id,p.version_no?"v"+p.version_no:"",
    p.title,p.authors.join(", "),p.day,p.topics.join(" / "),p.keywords.join(" / "),
    p.score.toFixed(4),p.url||""
  ]);
  return "\uFEFF"+rows.map(row=>row.map(cell).join(",")).join("\r\n")+"\r\n";
}

function downloadList(items) {
  const csv=readingList(items,demo);
  const link=el("a");
  const url=URL.createObjectURL(new Blob([csv],{type:"text/csv;charset=utf-8"}));
  link.href=url;
  link.download="ResearchGraph-"+(demo?"demo-":"")+(page==="saved"?"saved":"papers")+".csv";
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(()=>URL.revokeObjectURL(url),30000);
}

function analysisNodes(p) {
  const nodes=[];
  if(p.abstract) {
    const box=el("details","abstract");
    box.open=true;
    box.append(el("summary",null,demo?"摘要示例 · 虚构":"论文摘要"),el("p",null,p.abstract));
    nodes.push(box);
  }
  if(p.claims.length) {
    nodes.push(el("h3",null,"AI 分析 · "+p.claims.length+" 条附引文"),
      el("p","hint","仅据原日报摘要分析展示。展开引文核对原句，推断仍需查阅论文。"));
    for(const claim of p.claims) {
      const box=el("div","claim"), citations=el("details");
      citations.append(el("summary",null,"查看引文 · "+claim.evidence.length));
      for(const ref of claim.evidence) {
        const quote=el("blockquote");
        if(ref.sentence) quote.append(el("b",null,"第 "+ref.sentence+" 句  "));
        quote.append(document.createTextNode(ref.quote));
        citations.append(quote);
      }
      box.append(el("b",null,claim.label),el("p",null,claim.text),citations);
      nodes.push(box);
    }
  } else {
    const state={disabled:"该批次未启用 AI 分析",not_requested:"该批次未请求 AI 分析",
      failed:"原日报的分析未完成",budget_exhausted:"原日报的分析预算已用尽",
      no_abstract:"该批次未获取摘要"};
    nodes.push(el("p","hint",state[p.analysis_state]||"原日报没有可展示的带引文分析"));
  }
  return nodes;
}

function researchGraph() {
  const terms=hotTerms(papers);
  $("hotspots").replaceChildren();
  if(!terms.length) $("hotspots").append(el("p","empty","暂无匹配的关键词。"));
  for(const [term,n] of terms.slice(0,12)) {
    const b=button("","term",()=>{
      page="all";
      exactTerm=term;
      $("progress").value="";
      $("search").value=term;
      $("topic").value="";
      index=0;
      render();
      $("count").scrollIntoView({block:"center"});
    });
    const bar=el("span","bar"), fill=el("span");
    fill.style.width=(100*n/terms[0][1])+"%";
    bar.append(fill);
    b.append(el("span",null,term),el("b",null,n+" 篇"),bar);
    $("hotspots").append(b);
  }
  const select=$("focus");
  if(!select.options.length) {
    for(const p of papers) select.add(new Option(p.title,p.paper_id));
  }
  select.disabled=!papers.length;
  select.onchange=drawNetwork;
  drawNetwork();
}

function drawNetwork() {
  const center=library.get($("focus").value), net=$("network"), list=$("neighbors");
  net.replaceChildren();
  list.replaceChildren();
  const edges=center?relatedPapers(papers,center):[];
  const shown=edges.slice(0,6);
  $("relationCount").textContent="展示 "+shown.length+" / "+edges.length+" 篇关联论文";
  net.hidden=!shown.length;
  if (!shown.length) {
    list.append(el("p","empty",center?"其余论文与这篇没有共同关键词或主题。":"还没有论文。"));
    return;
  }
  const diagram=svg("svg",{viewBox:"0 0 600 260",preserveAspectRatio:"none","aria-hidden":true});
  net.append(diagram);
  function node(p,name,x,y,cls) {
    const b=button("","node "+cls,()=>detail(p));
    b.title=p.title;
    b.setAttribute("aria-label","查看论文 "+p.title);
    b.style.left=x/6+"%";
    b.style.top=y/2.6+"%";
    b.append(el("b",null,name),el("span",null,p.title));
    net.append(b);
  }
  node(center,"中心论文",300,130,"central");
  shown.forEach(({paper:p,terms,topics},i)=>{
    const angle=2*Math.PI*i/shown.length;
    const x=300+207*Math.cos(angle),y=130+94*Math.sin(angle);
    diagram.append(svg("line",{x1:300,y1:130,x2:x,y2:y,
      stroke:terms.length?"#2e9d87":"#899cc1","stroke-width":1.6+Math.min(terms.length,3),
      "stroke-dasharray":terms.length?"none":"5 4"}));
    const num=String(i+1).padStart(2,"0");
    node(p,num,x,y,terms.length?"":"secondary");
    const box=el("div","neighbor"), body=el("div");
    const reason=[];
    if(terms.length) reason.push("关键词 · "+terms.join(" / "));
    if(topics.length) reason.push("主题 · "+topics.join(" / "));
    body.append(button(p.title,"paper",()=>detail(p)),el("p",null,reason.join("　")));
    const refocus=button("设为中心","recenter",()=>{
      $("focus").value=p.paper_id;
      drawNetwork();
      $("focus").focus();
    });
    box.append(el("b",null,num),body,refocus);
    list.append(box);
  });
  net.append(el("small","legend","实线为共享关键词，虚线为仅共享主题"));
}
