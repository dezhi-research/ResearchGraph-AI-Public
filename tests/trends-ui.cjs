// Render the recommendation comparisons with a small offline DOM, not a browser.
const assert=require("node:assert/strict");
const vm=require("node:vm");
const fs=require("node:fs");
const path=require("node:path");
const source=fs.readFileSync(path.join(__dirname,"../src/researchgraph/web/trends.js"),"utf8");
assert.doesNotMatch(source,/innerHTML|insertAdjacentHTML|document\.write|eval\(/);
const ctx=vm.createContext({});
vm.runInContext(source,ctx);

const created=[],dom=new Map();
class Element {
  constructor(tag,cls="",text) {
    this.tag=tag;this.className=cls;this.textContent=text||"";this.children=[];
    created.push(this);
  }
  append(...nodes) {for(const node of nodes) if(node!==undefined&&node!==null) this.children.push(node);}
  replaceChildren(...nodes) {this.children=[];this.append(...nodes);}
  setAttribute(name,value) {this[name]=value;}
}
const el=(...args)=>new Element(...args);
const get=id=>{
  if(!dom.has(id)) dom.set(id,new Element("div"));
  return dom.get(id);
};
let opened;
Object.assign(ctx,{el,$:get,button:(text,cls,onclick)=>Object.assign(el("button",cls,text),{onclick}),
  detail:paper=>{opened=paper;}});
function allText(node) {
  return (node.textContent||"")+" "+node.children.map(allText).join(" ");
}
function allNodes(node,out=[]) {
  out.push(node);
  for(const child of node.children) if(child instanceof Element) allNodes(child,out);
  return out;
}
function edition(day,items=[],extra={}) {
  const status=extra.analysis_status||"disabled";
  const counts={complete:0,not_requested:0,disabled:0,incomplete:0,unknown:0};
  if(status==="disabled") counts.disabled=items.length;
  else if(status==="not_requested") counts.not_requested=items.length;
  else if(status==="incomplete") counts.incomplete=items.length;
  else if(status==="complete") counts.complete=items.length;
  else if(status==="unknown") counts.unknown=items.length;
  const end=Date.parse(day+"T12:00:00Z");
  return {id:"report-"+day,time:day+"T12:00:00Z",items,
    generated_at:extra.generated_at===undefined
      ?new Date(Date.parse(day+"T00:00:00Z")+86400000+3600000).toISOString():extra.generated_at,
    collection_status:extra.collection_status||"complete",
    analysis_status:status,analysis_counts:extra.analysis_counts===undefined?counts:extra.analysis_counts,
    scope:{query_hash:extra.query_hash===undefined?"scope-a":extra.query_hash,
      source:"arxiv",ranker_version:"keyword-v3",
      window_start:extra.window_start===undefined
        ?new Date(end-(extra.lookback_days??7)*86400000).toISOString():extra.window_start,
      window_end:extra.window_end===undefined?new Date(end).toISOString():extra.window_end}};
}
const days=Array.from({length:14},(_,i)=>"2026-06-"+String(i+1).padStart(2,"0"));
const baseline=days.map(day=>edition(day));
const fakeTerm="<script>alert('keyword')</script>";
const fakeTitle="<img src=x onerror=alert(1)>";
const reports=baseline.map((b,i)=>i===7?edition(b.time.slice(0,10),[
  {paper_id:"unsafe <id>",version_no:2,title:fakeTitle,keywords:[fakeTerm,"<b>strong</b>"],
    keyword_evidence:"valid"}
],{analysis_status:"incomplete"}):b);
const report=ctx.renderTermTrends(reports,[]);
assert.equal(report.asOf,"2026-06-14");
const cards=allNodes(get("trendList")).filter(node=>node.className==="trend-term");
assert.equal(cards.length,2);
const text=allText(get("trendMeta"))+allText(get("trendNotices"))+allText(get("trendList"));
assert.match(text,/统计截至 2026-06-14/);
assert.match(text,/本期 UTC：2026-06-08 至 2026-06-14/);
assert.match(text,/上期 UTC：2026-06-01 至 2026-06-07/);
assert.match(text,/小样本/);
assert.match(text,/UTC 自然日已结束/);
assert.match(text,/上期为 0/);
assert.match(text,/查询回溯窗口长度：本期 7 天；上期 7 天/);
assert.match(text,/未记录推荐门槛、top_k/);
assert.match(text,/未完成项/);
assert.ok(text.includes(fakeTerm)&&text.includes(fakeTitle));
assert.ok(!created.some(node=>["script","img"].includes(node.tag)));
const support=allNodes(get("trendList")).find(node=>node.className==="trend-paper");
assert.ok(support&&support.onclick);
support.onclick();
assert.equal(opened.title,fakeTitle);

const changed=reports.map(batch=>batch.time.slice(0,10)>="2026-06-08"
  ?{...batch,scope:{...batch.scope,query_hash:"scope-b"}}:batch);
ctx.renderTermTrends(changed,[]);
assert.ok(allText(get("trendNotices")).includes("研究范围发生变化，数据不可直接比较"));

const backfilled=baseline.map((batch,index)=>{
  if(index<7) return batch;
  const end=Date.parse(batch.scope.window_end)-100*86400000;
  return {...batch,scope:{...batch.scope,window_start:new Date(end-7*86400000).toISOString(),
    window_end:new Date(end).toISOString()}};
});
ctx.renderTermTrends(backfilled,[]);
assert.ok(allText(get("trendNotices")).includes("查询时间口径发生变化"));
assert.ok(allText(get("trendNotices")).includes("查询时间口径：本期 历史回补"));

const unknownAnchor=baseline.map((batch,index)=>{
  if(index===6) return edition(batch.time.slice(0,10),[
    {paper_id:"anchor-prev",version_no:1,title:"Anchor previous",keywords:["anchor"],
      keyword_evidence:"valid"}]);
  if(index>=7) {
    const end=Date.parse(batch.scope.window_end)+86400000;
    const items=index===7?[{paper_id:"anchor-now",version_no:1,title:"Anchor now",
      keywords:["anchor"],keyword_evidence:"valid"}]:[];
    return edition(batch.time.slice(0,10),items,{window_start:new Date(end-7*86400000).toISOString(),
      window_end:new Date(end).toISOString()});
  }
  return batch;
});
ctx.renderTermTrends(unknownAnchor,[]);
assert.ok(allText(get("trendNotices")).includes("查询时间口径：本期 无法确认"));
assert.ok(allText(get("trendList")).includes("数据不足"));
assert.ok(!allText(get("trendList")).includes("-100.0%"));

ctx.renderTermTrends(baseline.map(batch=>batch.time.slice(0,10)==="2026-06-14"
  ?{...batch,generated_at:"2026-06-14T12:00:00Z"}:batch),[]);
assert.ok(allText(get("trendNotices")).includes("当前已观测数据"));
assert.ok(allText(get("trendNotices")).includes("不是完整自然日的最终结果"));
ctx.renderTermTrends(baseline.map(batch=>batch.time.slice(0,10)==="2026-06-14"
  ?{...batch,generated_at:null}:batch),[]);
assert.ok(allText(get("trendNotices")).includes("无法确认统计截止日"));

ctx.renderTermTrends(baseline,[{date:"2026-06-09",code:"report_invalid"}]);
assert.ok(allText(get("trendNotices")).includes("数据质量风险"));
assert.ok(allText(get("trendNotices")).includes("2026-06-09"));
assert.ok(allText(get("trendNotices")).includes("无法确认缺失了哪些推荐"));

ctx.renderTermTrends([edition("2026-06-14",[
  {paper_id:"only-id",version_no:1,title:"Only paper",keywords:["only-term"],
    keyword_evidence:"valid"}
])],[]);
const oneDayText=allText(get("trendList"));
assert.ok(oneDayText.includes("暂无数据"));
assert.ok(!/上期 0/.test(oneDayText));
assert.ok(oneDayText.includes("已观测 1 篇"));
assert.ok(oneDayText.includes("上期：暂无数据"));

const aiSuccess=baseline.map((batch,index)=>index===7
  ?edition(batch.time.slice(0,10),[
    {paper_id:"ai-paper",version_no:1,title:"AI paper",keywords:["ai-term"],
      keyword_evidence:"valid"}
  ],{analysis_status:"complete"})
  :{...batch,analysis_status:"not_applicable",analysis_counts:{
    complete:0,not_requested:0,disabled:0,incomplete:0,unknown:0}});
ctx.renderTermTrends(aiSuccess,[]);
const successText=allText(get("trendNotices"));
assert.match(successText,/本期 分析成功/);
assert.match(successText,/上期 无推荐项/);

ctx.renderTermTrends(baseline.map((batch,index)=>index===7
  ?edition(batch.time.slice(0,10),[
    {paper_id:"closed-paper",version_no:1,title:"Closed",keywords:[],keyword_evidence:"valid"},
    {paper_id:"unasked-paper",version_no:1,title:"Unasked",keywords:[],keyword_evidence:"valid"}
  ],{analysis_status:"optional-mixed",analysis_counts:{
    complete:0,not_requested:1,disabled:1,incomplete:0,unknown:0}}):batch),[]);
const optionalText=allText(get("trendNotices"));
assert.ok(optionalText.includes("混合状态"));
assert.ok(optionalText.includes("明确关闭")&&optionalText.includes("明确未请求"));

ctx.renderTermTrends(baseline,[]);
assert.ok(allText(get("trendNotices")).includes("无推荐项"));

ctx.renderTermTrends(baseline.map((batch,index)=>index===7
  ?edition(batch.time.slice(0,10),[
    {paper_id:"legacy-ai",version_no:1,title:"Legacy",keywords:[],keyword_evidence:"valid"}
  ],{analysis_status:"complete",analysis_counts:null}):batch),[]);
assert.ok(allText(get("trendNotices")).includes("历史元数据不足"));

const missingEvidenceUi=baseline.map((batch,index)=>{
  const day=batch.time.slice(0,10);
  if(day==="2026-06-07")
    return edition(day,[{paper_id:"prev-hit",version_no:1,title:"Previous hit",
      keywords:["evidence-term"],keyword_evidence:"valid"}]);
  if(index>=7)
    return edition(day,[{paper_id:"missing-"+index,version_no:1,title:"Missing breakdown",
      keywords:[],keyword_evidence:"missing"}]);
  return batch;
});
ctx.renderTermTrends(missingEvidenceUi,[]);
const missingText=allText(get("trendNotices"))+" "+allText(get("trendList"));
assert.ok(missingText.includes("关键词明细缺失"));
assert.ok(missingText.includes("无法确认（关键词明细缺失"));
assert.ok(!missingText.includes("-100.0%"));
assert.ok(missingText.includes("数据质量风险"));

const v3EmptyUi=baseline.map((batch,index)=>{
  const day=batch.time.slice(0,10);
  if(day==="2026-06-07")
    return edition(day,[{paper_id:"v3-prev",version_no:1,title:"Previous v3 hit",
      keywords:["v3-empty"],keyword_evidence:"valid"}]);
  if(index>=7)
    return edition(day,[{paper_id:"v3-missing-"+index,version_no:1,title:"Recommended but empty",
      keywords:[],keyword_evidence:"inconsistent"}]);
  return batch;
});
ctx.renderTermTrends(v3EmptyUi,[]);
const v3EmptyText=allText(get("trendNotices"))+" "+allText(get("trendList"));
assert.ok(v3EmptyText.includes("keyword-v3 推荐项无关键词，证据异常"));
assert.ok(v3EmptyText.includes("不能确认命中数量"));
assert.ok(!v3EmptyText.includes("-100.0%"));

ctx.renderTermTrends([edition("2026-06-14",[
  {paper_id:"kept-paper",version_no:1,title:"Kept",keywords:["kept-term"],
    keyword_evidence:"valid"}
])],["2026-06-01","2026-06-02","2026-06-03","2026-06-04","2026-06-05","2026-06-06","2026-06-07"]
  .map(date=>({date,code:"report_invalid"})));
const damagedText=allText(get("trendNotices"))+" "+allText(get("trendList"));
assert.ok(damagedText.includes("数据损坏或不可读，无法统计"));
assert.ok(!damagedText.includes("已观测 0 篇"));
assert.ok(allText(get("trendNotices")).includes("7 份日报损坏或不可读"));
assert.ok(allText(get("trendList")).includes("上期：数据损坏或不可读，无法统计"));
assert.ok(ctx.trendKeywordWarning([], [{date:"2026-06-09",code:"day_unavailable"}])
  .includes("日期目录无法读取"));

ctx.renderTermTrends(baseline.map(batch=>{
  const day=batch.time.slice(0,10);
  if(day==="2026-06-14") return {...batch,generated_at:"2026-06-14T12:00:00Z"};
  if(day==="2026-06-08") return {...batch,generated_at:"2026-06-16T12:00:00Z"};
  return batch;
}),[]);
assert.ok(allText(get("trendNotices")).includes("尚未结束"));
assert.ok(!allText(get("trendNotices")).includes("该本机快照内的最终统计"));

ctx.renderTermTrends([],[]);
assert.ok(allText(get("trendMeta")).includes("暂无历史日报"));
assert.equal(get("trendList").children.length,0);

const pathPrefix=path.join(__dirname,"..","src","researchgraph","web");
const css=fs.readFileSync(path.join(pathPrefix,"graph.css"),"utf8");
assert.match(css,/\.dark \.trend-term/);
assert.match(css,/@media\(max-width:650px\)[\s\S]*\.trend-metrics \{ grid-template-columns:repeat\(2/);
assert.match(css,/grid-template-columns:repeat\(auto-fit,minmax\(min\(100%,390px\),1fr\)\)/);
const html=fs.readFileSync(path.join(pathPrefix,"index.html"),"utf8");
assert.match(html,/只统计本机日报中已经入选推荐的论文，不代表整个学术界的研究热度/);
assert.match(html,/id="recommendationTrends"/);
console.log("Trend rendering, scope and quality notices, safe text and responsive rules passed.");
