// No network or browser dependency. Exercise the same scripts shipped in the wheel.
const assert=require("node:assert/strict");
const vm=require("node:vm");
const fs=require("node:fs");
const path=require("node:path");
const ctx=vm.createContext({});
for(const name of ["trends","discover","discovery-view"]) {
  const source=fs.readFileSync(path.join(__dirname,"../src/researchgraph/web",name+".js"),"utf8");
  assert.doesNotMatch(source,/innerHTML|insertAdjacentHTML|document\.write|eval\(/);
  vm.runInContext(source,ctx);
}
const iso=t=>new Date(t).toISOString(),day=86400000;
function item(id,title,abstract="Other text.") {
  return {paper_id:id,title,abstract,topics:["Neural Fields"],keywords:["graph learning"],
    version_no:1,keyword_evidence:"valid",day:"2026-06-14"};
}
function sample() {
  const batches=Array.from({length:14},(_,i)=>{
    const t=Date.UTC(2026,5,i+1,9);
    return {id:String(i),time:iso(t),generated_at:iso(t+day),items:[],collection_status:"complete",
      scope:{query_hash:"query",source:"arxiv",ranker_version:"keyword-v3",
        window_start:iso(t-7*day),window_end:iso(t)}};
  });
  batches[1].items=[item("X","Memory Replay")];
  batches[7].items=[item("A","Superseded Phrase"),item("B","Spectral Routing. Memory Replay.")];
  batches[13].items=[
    {...item("A","Memory Replay: Spectral Routing. Spectral Routing.","Spectral Routing. 基于图结构蒸馏的研究。"),version_no:2},
    item("C","Memory Replay. Spectral Routing.","图结构蒸馏"),
    item("D","Memory Replay. Superseded Phrase.")];
  return {batches,key:"project"};
}
const run=ctx.discoverTerms, find=(result,key)=>result.rows.find(t=>t.key===key);
const good=run(sample());
assert.equal(good.comparable,true);
assert.equal(good.snapshot,false);
assert.equal(good.now.items.length,4);
assert.equal(good.rows.length,2);
assert.equal(good.rows[0].key,"memory replay");
assert.equal(good.rows[0].signal,"快速增长");
assert.equal(good.rows[0].delta,3);
assert.equal(good.rows[1].signal,"本期新见");
assert.equal(good.rows[1].current.length,3);
assert.equal(good.rows[1].current[0].paper.version_no,2);
assert.equal(find(good,"图结构蒸馏"),undefined);
const extended=run(sample(),true);
assert.equal(find(extended,"spectral routing").current.length,3);
assert.equal(find(extended,"图结构蒸馏").current[0].field,"abstract");
assert.equal(find(extended,"图结构蒸馏").signal,null);
assert.equal(run({batches:[]}),null);
const terms=[];
ctx.discoveryTerms("ＬＬＭ for Graph–Based Methods, neural fields. We propose a model.",k=>terms.push(k));
assert.ok(terms.includes("llm")&&terms.includes("neural fields"));
assert.ok(!terms.includes("fields we")&&!terms.includes("llm graph-based"));
const configured=sample();
configured.profile={research:{topics:[{name:"memory replay",keywords:["Ｓpectral  Routing"]}]}};
assert.equal(run(configured).rows.length,0);
const watched=run(configured,false,new Set(["memory replay","missing term"]));
assert.equal(find(watched,"memory replay").known,true);
assert.equal(find(watched,"memory replay").signal,null);
assert.equal(find(watched,"missing term").current.length,0);
const overlapping=sample();
overlapping.batches[13].items.push(item("N","Large Language Models"),item("M","Large Language Models"));
assert.ok(find(run(overlapping),"large language models"));
assert.equal(find(run(overlapping),"language models"),undefined);
assert.ok(find(run(overlapping,false,new Set(["language models"])),"language models").redundant);
overlapping.batches[1].items.push(item("Z","Language Models"));
assert.equal(find(run(overlapping),"language models").previous.length,1);
const historical=sample();
historical.batches[1].items[0].keywords=["Memory Replay"];
historical.batches[1].items[0].topics=["Spectral Routing"];
assert.equal(run(historical).rows.length,0);
for(const mutate of [
  d=>d.issues=[{date:"2026-06-03",code:"report_invalid"}],
  d=>d.batches.shift(),
  d=>d.batches.splice(0,7),
  d=>d.batches[1].items=[],
  d=>d.batches[3].collection_status="incomplete",
  d=>d.batches[0].scope.query_hash="changed",
  d=>d.batches[0].scope.window_start="2026-05-23T09:00:00Z",
  d=>d.batches[1].items[0].keyword_evidence="missing",
  d=>d.batches[1].items[0].title="",
]) {
  const d=sample();
  mutate(d);
  const r=run(d);
  assert.equal(r.comparable,false);
  assert.ok(r.rows.length&&r.rows.every(t=>t.delta===null&&t.signal===null));
}
const missing=sample();
delete missing.batches[1].items[0].abstract;
assert.equal(run(missing,true).comparable,false);
assert.equal(run(missing).comparable,true);
missing.batches[13].generated_at=missing.batches[13].time;
assert.equal(run(missing).snapshot,true);

class Element {
  constructor(tag,cls,text) {Object.assign(this,{tag,cls,text,children:[]});}
  append(...nodes) {this.children.push(...nodes);}
  replaceChildren(...nodes) {this.children=nodes;}
  setAttribute(key,value) {this[key]=value;}
  get childElementCount() {return this.children.length;}
}
const el=(...args)=>new Element(...args);
const root=el("section"), values=new Map();
const flatten=n=>[n,...n.children.flatMap(flatten)];
const get=text=>flatten(root).find(n=>n.text===text);
let opened;
Object.assign(ctx,{page:"discover",data:sample(),live:false,el,
  $:id=>id==="discover"?root:flatten(root).find(n=>n.id===id),
  detail:p=>{opened=p;},button:(t,c,onclick)=>Object.assign(el("button",c,t),{onclick}),
  localStorage:{getItem:k=>values.get(k),setItem:(k,v)=>values.set(k,v)}});
(async()=>{
  ctx.renderDiscovery();
  const details=flatten(root).find(n=>n.ontoggle);
  details.open=true;details.ontoggle();
  details.children[1].children[1].onclick();
  assert.equal(opened.version_no,2);
  await get("＋ 关注").onclick();
  assert.equal(values.get("researchgraph.watch.project"),'["memory replay"]');
  get("我的关注 · 1").onclick();
  assert.ok(get("memory replay")&&!get("spectral routing"));
  ctx.data.batches=[];
  ctx.renderDiscovery();
  await get("取消关注").onclick();
  assert.equal(values.get("researchgraph.watch.project"),"[]");
  ctx.live=true;ctx.data=sample();ctx.data.watch=[];
  ctx.api=async(op,args)=>{
    assert.equal(op,"watch");assert.equal(args.term,"memory replay");assert.equal(args.enabled,true);
    return {watch:[args.term]};
  };
  ctx.renderDiscovery();
  get("候选排行 · 2").onclick();
  await get("＋ 关注").onclick();
  assert.ok(get("我的关注 · 1"));
  ctx.api=async()=>{throw Error("offline");};
  await get("取消关注").onclick();
  assert.equal(ctx.$("discovery-error").textContent,"offline");
  assert.ok(get("我的关注 · 1"));
})().catch(err=>{console.error(err);process.exitCode=1;});
