// No browser, packages or network required.
const assert=require("node:assert/strict");
const vm=require("node:vm");
const fs=require("node:fs");
const path=require("node:path");
const ctx=vm.createContext({});
for(const file of ["library.js","trends.js","graph.js","canvas.js"]) {
  vm.runInContext(fs.readFileSync(path.join(__dirname,"../src/researchgraph/web",file),"utf8"),ctx);
}
const make=(paper_id,authors,topics,keywords,score)=>({
  paper_id,authors,topics,keywords,score,title:paper_id,version_no:2,day:"2026-01-02",
  note:"PRIVATE",abstract:"PRIVATE",claims:["PRIVATE"],saved:true,analysis:"PRIVATE"
});
const a=make("A",["one","one","two"],["one"],["one","one","a"],5);
const b=make("B",["two","one"],["b"],["a"],1);
const c=make("C",["one"],["one"],["c"],9);
const d=make("D",["two"],[],[],9);
const items=[a,b,d,c];
const graph=ctx.graphData([...items,{...a,title:"stale"}],true);
assert.equal(graph.demo,true);
assert.equal(graph.nodes.filter(n=>n.type==="paper").length,4);
assert.equal(graph.nodes.filter(n=>n.label==="one").length,3);
assert.equal(graph.edges.length,13);
assert.equal(new Set(graph.edges.map(e=>JSON.stringify(e))).size,graph.edges.length);
const ids=new Set(graph.nodes.map(n=>n.id));
assert.ok(graph.edges.every(e=>ids.has(e.source)&&ids.has(e.target)));
assert.doesNotMatch(JSON.stringify(graph),/stale|PRIVATE|saved|abstract|claims|note/);
assert.equal(ctx.graphData([],false).nodes.length,0);
assert.equal(ctx.authorMatches(items,a).map(e=>e.paper.paper_id).join(),"B,C,D");
assert.equal(ctx.authorMatches(items,a)[0].authors.length,2);
assert.equal(ctx.relatedPapers(items,a).map(e=>e.paper.paper_id).join(),"B,C");
assert.equal(ctx.authorMatches([a],a).length,0);
const report=(time,items,incomplete=false)=>({time:time+"T01:00:00Z",items,incomplete});
const week=ctx.termWeek([report("2026-01-02",[a,b]),report("2026-01-02",[a],true),
  report("2025-12-31",[]),report("2025-12-27",[a]),report("2025-12-26",[d])]);
assert.equal(week.length,7);
assert.equal(week[0].date,"2025-12-27");
assert.equal(week[4].observed,true);
assert.equal(week[4].terms.size,0);
assert.equal(week[5].observed,false);
assert.equal(week[6].terms.get("one").size,1);
assert.equal(week[6].terms.get("a").size,2);
assert.equal(week[6].partial,true);
assert.equal(ctx.termWeek([]).length,0);
const uncertainDay=ctx.termWeek([{time:"2026-01-02T01:00:00Z",incomplete:false,
  items:[{...a,keyword_evidence:"missing"}]}]);
assert.equal(uncertainDay[6].evidenceIssue,true);
assert.equal(uncertainDay[6].terms.get("one").size,1);
assert.equal(ctx.trendHotspotValue(uncertainDay[6],"one"),1);
assert.equal(ctx.trendHotspotValue(uncertainDay[6],"absent"),null);
const confirmedDay=ctx.termWeek([{time:"2026-01-02T01:00:00Z",incomplete:false,
  items:[{...a,keyword_evidence:"valid"}]}]);
assert.equal(confirmedDay[6].evidenceIssue,false);
assert.equal(ctx.trendHotspotValue(confirmedDay[6],"absent"),0);
const many=make("large",Array.from({length:500},(_,i)=>"Author "+i),[],[],1);
assert.equal(ctx.graphData([many],false).edges.length,500);
// Exercise the view handlers with a minimal offline DOM. Geometry is checked in logical pixels.
class Element {
  constructor(tag,cls,text) {
    this.tag=tag;
    this.className=cls;
    this.textContent=text;
    this.style={};
    this.children=[];
    this.options=[];
    this.clientWidth=760;
    this.clientHeight=448;
    this.classList={toggle(){}};
  }
  add(option) {this.options.push(option);this.value??=option.value;}
  append(...nodes) {this.children.push(...nodes);}
  replaceChildren(...nodes) {this.children=nodes;}
  contains(child) {return child===this||this.children.includes(child);}
  setAttribute(name,value) {this[name]=value;}
  setPointerCapture() {}
  addEventListener(name,fn) {this[name]=fn;}
  focus() {}
}
const el=(...args)=>new Element(...args);
const dom=new Map();
const get=id=>{
  if(!dom.has(id)) dom.set(id,el("div"));
  return dom.get(id);
};
let selected,heading;
Object.assign(ctx,{
  $:get,el,svg:(tag,attrs)=>Object.assign(el(tag),attrs),
  button:(text,cls,onclick)=>Object.assign(el("button",cls,text),{onclick}),
  ResizeObserver:class {observe(){} disconnect(){}},
  Option:class {constructor(title,value){this.value=value;}},
  demo:true,papers:items,library:new Map(items.map(p=>[p.paper_id,p])),page:"graph",
  batches:[report("2026-01-02",items)],detail:p=>{selected=p;},modal:title=>{heading=title;}
});
ctx.researchGraph();
assert.equal(get("neighbors").children.length,2);
assert.match(get("hotspotQuality").textContent,/数据质量风险/);
const host=get("network"), plane=()=>host.children[0];
const center=()=>plane().children.find(b=>b.className?.includes("central"));
center().onclick();
assert.equal(selected,a);
plane().children.find(b=>b.className==="vertex author").onclick();
assert.match(heading,/署名/);
get("zoomIn").onclick();
assert.equal(get("zoomLevel").textContent,"125%");
const event={isPrimary:true,button:0,pointerId:1,target:center(),clientX:100,clientY:200};
const before=center().style.left;
const paths=()=>plane().children[0].children.map(line=>line.d).join();
const original=paths();
host.onpointerdown(event);
host.onpointermove({...event,clientX:130});
host.onpointerup(event);
assert.notEqual(center().style.left,before);
assert.notEqual(paths(),original);
let blocked=false;
plane().click({detail:1,stopPropagation(){blocked=true;},preventDefault(){}});
assert.ok(blocked);
get("resetGraph").onclick();
assert.equal(get("zoomLevel").textContent,"100%");
assert.equal(paths(),original);
get("relationMode").value="author";
get("relationMode").onchange();
assert.equal(get("neighbors").children.length,3);
get("neighbors").children[0].children[2].onclick();
assert.equal(get("focus").value,"B");
ctx.papers=[many];
ctx.library=new Map([["large",many]]);
get("focus").value="large";
ctx.drawNetwork();
assert.equal(get("moreAuthors").hidden,false);
get("moreAuthors").onclick();
assert.match(get("moreAuthors").textContent,/2\/72/);
assert.equal(plane().children.length,9);
ctx.papers=[];
ctx.library.clear();
ctx.researchGraph();
assert.equal(get("canvasWrap").hidden,true);
assert.equal(get("exportGraph").disabled,true);
console.log("Graph data, privacy, trends, drag, zoom, focus and label paging passed.");
