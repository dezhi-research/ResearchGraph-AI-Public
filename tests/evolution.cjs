// Offline coverage, lifecycle, grouping, paper provenance and missing-day tests.
const assert=require("node:assert/strict");
const vm=require("node:vm"),fs=require("node:fs"),path=require("node:path");
const ctx=vm.createContext({});
for(const name of ["trends","discover","evolution","evolution-view"]) {
  const js=fs.readFileSync(path.join(__dirname,"../src/researchgraph/web",name+".js"),"utf8");
  assert.doesNotMatch(js,/innerHTML|insertAdjacentHTML|document\.write|eval\(|fetch\(/);
  vm.runInContext(js,ctx);
}
const run=ctx.evolutionSeries,day=86400000,iso=x=>new Date(x).toISOString();
function paper(id,keywords=["Graph Encoders"],v=1) {
  return {paper_id:id,version_no:v,title:"Graph Encoders",abstract:"基于图结构蒸馏的研究",
    topics:["transfer learning"],keywords,keyword_evidence:"valid"};
}
function sample() {
  const batches=Array.from({length:60},(_,i)=>{
    const end=Date.UTC(2026,0,1,9)+i*day;
    return {id:String(i),time:iso(end),generated_at:iso(end+day),collection_status:"complete",
      scope:{source:"arxiv",query_hash:"A",ranker_version:"keyword-v3",
        window_start:iso(end-7*day),window_end:iso(end)},items:[]};
  });
  batches[0].items=[paper("original")];
  batches[46].items=[paper("1")];
  batches[53].items=[paper("2"),paper("3")];
  batches[59].items=[paper("2",["graph-encoder","Graph Encoders"],2),paper("4",["Graph-Encoder"])];
  return {batches};
}
assert.equal(run({batches:[]}),null);
assert.throws(()=>run(sample(),{span:5}));
assert.throws(()=>run(sample(),{source:"notes"}));
for(const [a,b,phase] of [[3,0,"萌芽"],[2,0,"观察中"],[3,1,"增长"],[6,4,"增长"],
  [4,3,"观察中"],[3,3,"稳定"],[4,5,"稳定"],[6,5,"稳定"],[0,3,"衰退"],[3,6,"衰退"],
  [0,2,"观察中"],[4,7,"观察中"],[6,9,"观察中"]])
  assert.equal(ctx.evolutionPhase(a,b),phase);
assert.equal(ctx.evolutionKey("Graph‑Encoders",true),"graph encoder");
assert.equal(ctx.evolutionKey("Graph-Encoders",false),"graph-encoders");
assert.notEqual(ctx.evolutionKey("analysis",true),ctx.evolutionKey("analysi",true));
assert.notEqual(ctx.evolutionKey("GNN",true),ctx.evolutionKey("graph neural network",true));
const week=run(sample()),r=week.rows[0];
assert.equal(week.days.length,14);
assert.equal(week.period.previous.start,iso(Date.UTC(2026,0,1)+46*day).slice(0,10));
assert.equal(week.period.previous.end,ctx.trendDayAdd(week.period.current.start,-1));
assert.equal(r.now,3);assert.equal(r.before,1);
assert.equal(r.forms.length,2);
assert.equal(r.phase,"增长");
assert.equal(r.days[7],2);assert.equal(r.days[13],2);assert.equal(r.days[8],0);
assert.equal(r.current.get("2").paper.version_no,2);
assert.equal(r.daily.get(7).get("2").paper.version_no,1);
assert.equal(r.daily.get(13).size,2);
assert.match(ctx.evolutionLead(r).question,/transfer learning/);
assert.equal(ctx.evolutionLead(r).hits.length,2);
assert.equal(run(sample(),{merge:false}).rows.length,2);
const month=run(sample(),{span:30});
assert.equal(month.days.length,60);
assert.equal(month.period.previous.start,"2026-01-01");
assert.equal(month.period.current.start,"2026-01-31");
assert.equal(month.rows[0].now,4);
assert.equal(month.rows[0].before,1);
const reordered=sample();
reordered.batches.reverse();
assert.deepEqual(run(reordered).rows[0].days,r.days);
for(const mutate of [
  d=>d.batches[46].scope.query_hash="changed",
  d=>d.batches[58].scope.window_start="2026-01-01T00:00:00Z",
  d=>d.batches[48].collection_status="incomplete",
  d=>d.batches[53].items[0].keyword_evidence="malformed",
  d=>d.issues=[{date:d.batches[56].time.slice(0,10),code:"report_invalid"}],
  d=>d.batches[46].items=[],
  d=>d.batches.splice(56,1),
]) {
  const d=sample();mutate(d);
  const result=run(d),row=result.rows[0];
  assert.equal(result.comparable,false);
  assert.equal(row.delta,null);
  assert.equal(row.phase,"证据不足");
  assert.equal(ctx.evolutionLead(row),null);
}
const partial=sample();
partial.batches.splice(0,46);
assert.ok(run(partial).comparable);
const insufficient=run(partial,{span:30});
assert.equal(insufficient.rows[0].days[0],null);
assert.equal(insufficient.rows[0].days[47],0);
assert.equal(insufficient.rows[0].delta,null);
const changing=sample();
changing.batches[59].generated_at=changing.batches[59].time;
assert.ok(run(changing).snapshot);
changing.batches[59].items[0].title="Graph-Encoder";
delete changing.batches[53].items[0].abstract;
assert.equal(run(changing,{source:"title"}).rows[0].now,3);
const text=run(changing,{source:"abstract"});
assert.equal(text.comparable,false);
assert.equal(text.rows.find(t=>t.key==="图结构蒸馏").days[7],1);
assert.equal(text.days[7].complete,false);
assert.equal(run(changing).comparable,true);
const tiny=sample();
tiny.batches[46].items=[paper("x",["other"])];
assert.equal(run(tiny).rows[0].phase,"萌芽");
assert.equal(run(tiny).rows.find(t=>t.key==="other").phase,"观察中");
const archive=sample();
for(const b of archive.batches) b.rolling=true;
const past={...archive.batches.at(-1),archive_day:"2025-12-03",rolling:false,
  time:"2026-03-04T06:00:00Z",items:[paper("other",["Archive only"])]};
archive.batches.unshift(past);
assert.equal(run(archive).period.asOf,week.period.asOf);
assert.equal(run(archive).rows.length,week.rows.length);
assert.equal(run({batches:[past]}),null);
const coverage=ctx.historyCoverage(archive.batches,[],"2026-03-04");
assert.equal(coverage.archived,1);
assert.equal(coverage.days[0].state,"missing");
assert.equal(coverage.latest,week.period.asOf);
assert.equal(ctx.historyCoverage(archive.batches,[{date:coverage.latest}],coverage.latest).days[0].state,"uncertain");
const superseded=sample().batches.map(b=>({...b,rolling:true}));
const oldPartial={...superseded[59],id:"old-partial",
  time:iso(Date.UTC(2026,0,1,9)+59*day-60000),collection_status:"partial",
  coverage_superseded:true};
superseded.push(oldPartial);
assert.equal(ctx.historyCoverage(superseded,[],"2026-03-01").days[0].state,"complete");
assert.equal(ctx.historyCoverage(superseded.map(b=>({...b,coverage_superseded:false})),[],"2026-03-01")
  .days[0].state,"uncertain");
const afterRetry=ctx.trendComparison(superseded,[]);
assert.equal(afterRetry.terms[0].comparable,true);
assert.equal(ctx.trendComparison(superseded.map(b=>({...b,coverage_superseded:false})),[])
  .terms[0].comparable,false);
assert.equal(ctx.trendPeriods([{...superseded[59],rolling:true,ambiguous_intent:true}]),null);
assert.equal(ctx.trendKeywordWarning([{...superseded[59],coverage_superseded:true,
  items:[{keyword_evidence:"missing"}]}],[]),"");
const mixed=sample();
const ordinary=run(mixed);
const legacyMidnight={...mixed.batches[59],id:"legacy-midnight",rolling:false,
  ambiguous_intent:true,time:"2026-03-02T00:00:00.000Z",generated_at:"2026-03-02T01:00:00.000Z",
  items:[paper("legacy",["Legacy only"])]};
const withLegacy=run({batches:[...mixed.batches,legacyMidnight]});
assert.equal(withLegacy.period.asOf,ordinary.period.asOf);
assert.deepEqual(withLegacy.rows,ordinary.rows);
console.log("Evolution windows, lifecycle boundaries, aliases, dates and evidence passed.");
