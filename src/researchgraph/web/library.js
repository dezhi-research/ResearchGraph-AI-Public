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
