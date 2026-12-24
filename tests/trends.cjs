// Pure local recommendation trends. No browser, packages or network required.
const assert=require("node:assert/strict");
const vm=require("node:vm");
const fs=require("node:fs");
const path=require("node:path");
const ctx=vm.createContext({});
vm.runInContext(fs.readFileSync(path.join(__dirname,"../src/researchgraph/web/trends.js"),"utf8"),ctx);

const days=Array.from({length:14},(_,i)=>"2026-06-"+String(i+1).padStart(2,"0"));
function paper(id,terms=[],version=1,title=id,keyword_evidence="valid") {
  return {paper_id:id,keywords:Array.isArray(terms)?terms:[terms],version_no:version,title,
    keyword_evidence};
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
  return {
    id:"report-"+day+(extra.suffix||""),time:extra.time||day+"T12:00:00Z",items,
    generated_at:extra.generated_at===undefined
      ?new Date(Date.parse(day+"T00:00:00Z")+86400000+3600000).toISOString()
      :extra.generated_at,
    collection_status:extra.collection_status||"complete",
    analysis_status:status,analysis_counts:extra.analysis_counts===undefined?counts:extra.analysis_counts,
    scope:{query_hash:extra.query_hash===undefined?"scope-a":extra.query_hash,
      source:"arxiv",ranker_version:extra.ranker_version===undefined?"keyword-v3":extra.ranker_version,
      window_start:extra.window_start===undefined
        ?new Date(end-(extra.lookback_days??7)*86400000).toISOString():extra.window_start,
      window_end:extra.window_end===undefined?new Date(end).toISOString():extra.window_end}
  };
}
function complete(extra=[],omitted=[]) {
  return [...days.filter(day=>!omitted.includes(day)).map(day=>edition(day)),...extra];
}
function find(report,term) {
  return report.terms.find(entry=>entry.key===term);
}

assert.equal(ctx.trendDate("2026-06-14T23:59:59Z"),"2026-06-14");
assert.equal(ctx.trendDate("2026-06-14T23:30:00-02:00"),"2026-06-15");
assert.equal(ctx.trendRate(0,10),-100);
assert.equal(ctx.trendRate(8,10),-20);
assert.equal(ctx.trendRate(0,0),null);

const boundary=complete([
  edition("2026-05-31",[paper("old","outside")]),
  edition("2026-06-01",[paper("first","opening")],{time:"2026-06-01T00:00:00Z"}),
  edition("2026-06-07",[paper("last","closing")],{time:"2026-06-07T23:59:59Z"}),
  edition("2026-06-08",[paper("first-current","opening-current")],{time:"2026-06-08T00:00:00Z"}),
  edition("2026-06-14",[paper("last-current","closing-current")],{time:"2026-06-14T23:59:59Z"})
]);
const boundaries=ctx.trendComparison(boundary);
assert.equal(boundaries.asOf,"2026-06-14");
assert.equal(boundaries.current.start,"2026-06-08");
assert.equal(boundaries.current.end,"2026-06-14");
assert.equal(boundaries.previous.start,"2026-06-01");
assert.equal(boundaries.previous.end,"2026-06-07");
assert.equal(boundaries.current.days.length,7);
assert.equal(boundaries.previous.days.length,7);
assert.equal(boundaries.current.closed,true);
assert.equal(boundaries.current.analysis.disabled,9);
assert.equal(boundaries.previous.analysis.disabled,9);
assert.equal(find(boundaries,"opening").previous.count,1);
assert.equal(find(boundaries,"opening").current.count,0);
assert.equal(find(boundaries,"closing").previous.count,1);
assert.equal(find(boundaries,"opening-current").current.count,1);
assert.equal(find(boundaries,"closing-current").current.count,1);
assert.equal(find(boundaries,"outside"),undefined);

const repeated=ctx.trendComparison(complete([
  edition("2026-06-08",[paper("across-days","same"),paper("v","versatile",1)]),
  edition("2026-06-09",[paper("v","versatile",2),paper("across-days","same")]),
  edition("2026-06-10",[paper("same-day","union")],{suffix:"-b"}),
  edition("2026-06-10",[paper("same-day","union"),paper("other","union")],{suffix:"-c"})
]));
assert.equal(find(repeated,"same").current.count,1);
assert.equal(find(repeated,"versatile").current.count,1);
assert.equal(find(repeated,"union").current.count,2);
assert.equal(find(repeated,"union").current.papers.length,2);

const gap=ctx.trendComparison(complete([],["2026-06-10"]));
assert.equal(gap.current.days.find(d=>d.date==="2026-06-10").status,"missing");
assert.equal(gap.current.missingDays,1);
assert.equal(gap.current.complete,false);

const emptyCurrent=ctx.trendComparison(complete([
  edition("2026-06-07",[paper("gone","sentinel")])
]));
const fallen=find(emptyCurrent,"sentinel");
assert.equal(fallen.previous.count,1);
assert.equal(fallen.current.count,0);
assert.equal(emptyCurrent.current.complete,true);
assert.equal(fallen.comparable,true);
assert.equal(fallen.delta,-1);
assert.equal(fallen.ratePercent,-100);
assert.equal(fallen.small,true);

const aiOnly=ctx.trendComparison(complete([
  edition("2026-06-07",[paper("ai-prev","ai-gap")]),
  edition("2026-06-08",[paper("ai-now","ai-gap")],{analysis_status:"incomplete"})
]));
assert.equal(aiOnly.current.complete,true);
assert.equal(aiOnly.current.analysis.incomplete,1);
assert.equal(find(aiOnly,"ai-gap").comparable,true);

const partial=ctx.trendComparison(complete([
  edition("2026-06-07",[paper("partial-prev","partial")]),
  edition("2026-06-08",[paper("partial-now","partial")],{collection_status:"incomplete"})
]));
assert.equal(partial.current.complete,false);
assert.equal(partial.current.incompleteDays,1);
assert.equal(find(partial,"partial").comparable,false);
assert.equal(find(partial,"partial").delta,null);
assert.equal(find(partial,"partial").ratePercent,null);
assert.equal(find(partial,"partial").rateReason,"not-comparable");

const zeroPrevious=ctx.trendComparison(complete([
  ...Array.from({length:4},(_,i)=>edition("2026-06-08",[paper("new-"+i,"new-only")],{suffix:"-"+i}))
]));
const opened=find(zeroPrevious,"new-only");
assert.equal(opened.previous.count,0);
assert.equal(opened.current.count,4);
assert.equal(opened.delta,4);
assert.equal(opened.ratePercent,null);
assert.equal(opened.rateReason,"zero-previous");
assert.equal(opened.small,true);
const zeroBoth=ctx.trendComparison(complete());
assert.equal(zeroBoth.terms.length,0);
assert.equal(zeroBoth.current.complete,true);
assert.equal(zeroBoth.previous.complete,true);
assert.equal(ctx.trendRate(0,0),null);

const small=ctx.trendComparison(complete([
  ...Array.from({length:5},(_,i)=>edition("2026-06-07",[paper("small-prev-"+i,"small")],{suffix:"-"+i})),
  ...Array.from({length:4},(_,i)=>edition("2026-06-08",[paper("small-now-"+i,"small")],{suffix:"-"+i}))
]));
assert.equal(find(small,"small").small,true);
assert.equal(find(small,"small").ratePercent,-20);
const enough=ctx.trendComparison(complete([
  ...Array.from({length:5},(_,i)=>edition("2026-06-07",[paper("enough-prev-"+i,"enough")],{suffix:"-"+i})),
  ...Array.from({length:5},(_,i)=>edition("2026-06-08",[paper("enough-now-"+i,"enough")],{suffix:"-"+i}))
]));
assert.equal(find(enough,"enough").small,false);

const changed=complete([edition("2026-06-08",[paper("scope-now","scope")])]).map(batch=>
  batch.time.slice(0,10)>="2026-06-08"
    ?{...batch,scope:{...batch.scope,query_hash:"scope-b"}}:batch);
const changedReport=ctx.trendComparison(changed);
assert.equal(changedReport.scope.status,"changed");
assert.equal(changedReport.scope.message,"研究范围发生变化，数据不可直接比较。");
assert.equal(find(changedReport,"scope").comparable,false);
assert.equal(find(changedReport,"scope").ratePercent,null);

const changedMidWindow=ctx.trendComparison([
  ...complete([edition("2026-06-09",[],{query_hash:"scope-b",suffix:"-changed"})])
]);
assert.equal(changedMidWindow.scope.status,"mixed");
assert.equal(changedMidWindow.scope.message,"窗口内日报的查询范围、来源、栏目口径、查询回溯长度、时间锚点或排名器不一致，无法确认统一统计口径。");
const bothMixed=ctx.trendComparison(complete([
  edition("2026-06-03",[],{query_hash:"scope-b",suffix:"-mixed-prev"}),
  edition("2026-06-08",[],{query_hash:"scope-b",suffix:"-mixed-current"})
]));
assert.equal(bothMixed.scope.status,"mixed");

const ranker=ctx.trendComparison(complete([
  edition("2026-06-08",[paper("rank-now","rank")])
]).map(batch=>batch.time.slice(0,10)>="2026-06-08"
  ?{...batch,scope:{...batch.scope,ranker_version:"keyword-v4"}}:batch));
assert.equal(ranker.scope.status,"ranking-changed");
assert.equal(find(ranker,"rank").ratePercent,null);

const withExtension=(batch,value)=>({...batch,items:[paper("extension-term","shared-topic")],
  scope:{...batch.scope,extension:value}});
const extensionChanged=ctx.trendComparison(complete().map(batch=>
  withExtension(batch,batch.time.slice(0,10)>="2026-06-08"?"graph-learning-v2":"graph-learning-v1")));
assert.equal(extensionChanged.scope.status,"extension-changed");
assert.match(extensionChanged.scope.message,/采集或推荐口径/);
assert.equal(find(extensionChanged,"shared-topic").comparable,false);
assert.equal(find(extensionChanged,"shared-topic").ratePercent,null);
const extensionSame=ctx.trendComparison(complete().map(batch=>
  withExtension(batch,"graph-learning-v1")));
assert.equal(extensionSame.scope.status,"matched");
assert.equal(extensionSame.scope.extension.status,"same");
assert.equal(find(extensionSame,"shared-topic").comparable,true);
const extensionMixed=ctx.trendComparison(complete().map(batch=>
  withExtension(batch,["2026-06-08","2026-06-09"].includes(batch.time.slice(0,10))
    ?"graph-learning-v2":"graph-learning-v1")));
assert.equal(extensionMixed.scope.status,"mixed");
assert.match(extensionMixed.scope.message,/栏目口径/);
const extensionMissing=ctx.trendComparison(complete().map(batch=>
  withExtension(batch,batch.time.slice(0,10)>="2026-06-08"?"graph-learning-v1":null)));
assert.equal(extensionMissing.scope.status,"unknown");
assert.equal(find(extensionMissing,"shared-topic").ratePercent,null);

const unknownScope=ctx.trendComparison(complete([
  edition("2026-06-08",[paper("legacy-now","legacy")],{query_hash:null,ranker_version:null})
]));
assert.equal(unknownScope.scope.status,"unknown");
assert.equal(find(unknownScope,"legacy").ratePercent,null);

const matched=ctx.trendComparison(complete([
  ...Array.from({length:5},(_,i)=>edition("2026-06-07",[paper("th-prev-"+i,"threshold")],{suffix:"-"+i})),
  ...Array.from({length:5},(_,i)=>edition("2026-06-08",[paper("th-now-"+i,"threshold")],{suffix:"-"+i}))
]));
assert.equal(matched.scope.status,"matched");
assert.equal(matched.scope.configurationKnown,false);
assert.match(matched.scope.configurationNote,/未记录推荐门槛、top_k/);
assert.equal(find(matched,"threshold").ratePercent,0);

const damaged=ctx.trendComparison(complete(),[{date:"2026-06-08",code:"report_invalid"}]);
assert.equal(damaged.current.days.find(d=>d.date==="2026-06-08").status,"unknown");
assert.equal(damaged.current.complete,false);
assert.equal(damaged.current.unknownDays,1);
const outsideDamage=ctx.trendComparison(complete(),[{date:"2026-05-01",code:"report_invalid"}]);
assert.equal(outsideDamage.current.complete,true);
assert.equal(outsideDamage.previous.complete,true);

assert.equal(ctx.trendComparison([]),null);
assert.equal(ctx.trendComparison([{time:"invalid"}]),null);

const openDay=ctx.trendComparison(complete().map(batch=>batch.time.slice(0,10)==="2026-06-14"
  ?{...batch,generated_at:"2026-06-14T12:00:00Z"}:batch));
assert.equal(openDay.current.closed,false);
const unknownDay=ctx.trendComparison(complete().map(batch=>batch.time.slice(0,10)==="2026-06-14"
  ?{...batch,generated_at:null}:batch));
assert.equal(unknownDay.current.closed,null);
const delayedOld=ctx.trendComparison(complete().map(batch=>{
  const day=batch.time.slice(0,10);
  if(day==="2026-06-14") return {...batch,generated_at:"2026-06-14T12:00:00Z"};
  if(day==="2026-06-08") return {...batch,generated_at:"2026-06-16T12:00:00Z"};
  return batch;
}));
assert.equal(delayedOld.current.closed,false);
const priorDelayed=ctx.trendComparison(complete().map(batch=>{
  const day=batch.time.slice(0,10);
  if(day==="2026-06-07") return {...batch,generated_at:"2026-06-07T12:00:00Z"};
  if(day==="2026-06-01") return {...batch,generated_at:"2026-06-20T12:00:00Z"};
  return batch;
}));
assert.equal(priorDelayed.previous.closed,false);

const longerLookback=ctx.trendComparison(complete([
  edition("2026-06-07",[paper("lookback-old","lookback")]),
  edition("2026-06-08",Array.from({length:7},(_,i)=>paper("lookback-new-"+i,"lookback")),
    {suffix:"-growth"})
]).map(batch=>batch.time.slice(0,10)>="2026-06-08"
  ?{...batch,scope:{...batch.scope,
    window_start:new Date(Date.parse(batch.scope.window_end)-30*86400000).toISOString()}}:batch));
assert.equal(longerLookback.scope.status,"changed");
assert.equal(longerLookback.scope.message,"研究范围发生变化，数据不可直接比较。");
assert.equal(find(longerLookback,"lookback").ratePercent,null);

const mixedLookback=ctx.trendComparison(complete().map((batch,index)=>
  index===7||index===13
    ?{...batch,scope:{...batch.scope,
      window_start:new Date(Date.parse(batch.scope.window_end)-30*86400000).toISOString()}}:batch));
assert.equal(mixedLookback.scope.status,"mixed");
assert.match(mixedLookback.scope.message,/窗口内.*查询回溯长度.*不一致/);

const missingWindow=ctx.trendComparison(complete().map(batch=>batch.time.slice(0,10)>="2026-06-08"
  ?{...batch,scope:{...batch.scope,window_start:null,window_end:null}}:batch));
assert.equal(missingWindow.scope.status,"unknown");

// A missing period and a covered period with no hits are different observations.
const onlyOneDay=ctx.trendComparison([edition("2026-06-14",[paper("only-paper","only-term")])]);
assert.equal(onlyOneDay.current.dataState,"partial");
assert.equal(onlyOneDay.previous.dataState,"missing");
assert.equal(find(onlyOneDay,"only-term").previous.state,"missing");
assert.equal(ctx.trendCountText(0,"complete"),"0 篇");
assert.equal(ctx.trendCountText(1,"partial"),"已观测 1 篇");
assert.equal(ctx.trendCountText(0,"missing"),"暂无数据");
assert.match(ctx.trendCountText(1,"damaged"),/质量异常/);
assert.match(ctx.trendCountText(1,"unknown"),/无法确认/);
const countedZero=ctx.trendComparison(complete([
  edition("2026-06-08",[paper("zero-now","zero-check")])
]));
assert.equal(countedZero.previous.dataState,"complete");
assert.equal(find(countedZero,"zero-check").previous.count,0);
assert.equal(ctx.trendCountText(find(countedZero,"zero-check").previous.count,"complete"),"0 篇");
const damagedWindow=ctx.trendComparison(complete(),[{date:"2026-06-09",code:"report_invalid"}]);
assert.equal(damagedWindow.current.dataState,"damaged");
const unknownWindow=ctx.trendComparison(complete().map(batch=>batch.time.slice(0,10)>="2026-06-08"
  ?{...batch,collection_status:"unknown"}:batch));
assert.equal(unknownWindow.current.dataState,"unknown");

// AI completeness is aggregated from real item outcomes, never from empty editions.
const successfulOneDay=ctx.trendComparison(complete().map(batch=>{
  if(batch.time.slice(0,10)==="2026-06-08")
    return edition("2026-06-08",[paper("ai-ok","ai-success")],{analysis_status:"complete"});
  return {...batch,analysis_status:"not_applicable",analysis_counts:{complete:0,not_requested:0,
    disabled:0,incomplete:0,unknown:0}};
}));
assert.equal(successfulOneDay.current.itemAnalysis.status,"success");
assert.equal(successfulOneDay.current.itemAnalysis.counts.complete,1);
const optionalMixed=ctx.trendComparison([edition("2026-06-14",
  [paper("a","a"),paper("b","b")],{analysis_status:"optional-mixed",
    analysis_counts:{complete:0,not_requested:1,disabled:1,incomplete:0,unknown:0}})]);
assert.equal(optionalMixed.current.itemAnalysis.status,"mixed");
assert.equal(optionalMixed.current.itemAnalysis.counts.not_requested,1);
assert.equal(optionalMixed.current.itemAnalysis.counts.disabled,1);
const noItems=ctx.trendComparison(complete());
assert.equal(noItems.current.itemAnalysis.status,"none");
const metadataMissing=ctx.trendComparison([edition("2026-06-14",[paper("a","a")],
  {analysis_status:"complete",analysis_counts:null})]);
assert.equal(metadataMissing.current.itemAnalysis.status,"metadata-missing");
for(const [status,counts,expected] of [
  ["incomplete",{complete:0,not_requested:0,disabled:0,incomplete:2,unknown:0},"incomplete"],
  ["disabled",{complete:0,not_requested:0,disabled:2,incomplete:0,unknown:0},"disabled"],
  ["not_requested",{complete:0,not_requested:2,disabled:0,incomplete:0,unknown:0},"not_requested"],
  ["unknown",{complete:0,not_requested:0,disabled:0,incomplete:0,unknown:2},"unknown"],
  ["complete",{complete:2,not_requested:0,disabled:0,incomplete:0,unknown:0},"success"]
]) {
  const state=ctx.trendComparison([edition("2026-06-14",[paper("x","x")],
    {analysis_status:status,analysis_counts:counts})]);
  assert.equal(state.current.itemAnalysis.status,expected);
}

// Missing or malformed keyword records must not turn into a measured zero.
const missingEvidence=ctx.trendComparison(complete([
  ...Array.from({length:7},(_,i)=>edition("2026-06-0"+(i+1),
    [paper("missing-prev-"+i,"evidence")],{suffix:"-p"+i})),
  ...Array.from({length:7},(_,i)=>edition("2026-06-"+String(i+8).padStart(2,"0"),
    [{paper_id:"missing-now-"+i,title:"missing-now-"+i,version_no:1,keywords:[],
      keyword_evidence:"missing"}],{suffix:"-n"+i}))
]));
assert.equal(missingEvidence.current.keywordEvidence.state,"missing");
assert.equal(find(missingEvidence,"evidence").ratePercent,null);
assert.equal(find(missingEvidence,"evidence").comparable,false);

const malformedEvidence=ctx.trendComparison(complete([
  edition("2026-06-07",[paper("malformed-prev","damaged")]),
  edition("2026-06-08",[paper("malformed-now","damaged",1,"damaged","malformed")])
]));
assert.equal(malformedEvidence.current.keywordEvidence.state,"malformed");
assert.equal(find(malformedEvidence,"damaged").current.count,1);
assert.equal(find(malformedEvidence,"damaged").ratePercent,null);
const unknownEvidence=ctx.trendComparison([edition("2026-06-14",
  [paper("unknown-evidence","legacy",1,"legacy","unknown")])]);
assert.equal(unknownEvidence.current.keywordEvidence.state,"unknown");
assert.match(ctx.trendCountText(0,"complete","unknown"),/无法确认/);

const realNoHit=ctx.trendComparison(complete([
  ...Array.from({length:7},(_,i)=>edition("2026-06-0"+(i+1),
    [paper("zero-prev-"+i,"zero-hit")],{suffix:"-p"+i})),
  ...Array.from({length:7},(_,i)=>edition("2026-06-"+String(i+8).padStart(2,"0"),
    [paper("zero-now-"+i,[],"p"+i)],{suffix:"-n"+i}))
]));
assert.equal(realNoHit.current.keywordEvidence.state,"valid");
assert.equal(find(realNoHit,"zero-hit").ratePercent,-100);
assert.equal(ctx.trendCountText(0,"complete","valid"),"0 篇（已确认无命中）");
const noRecommendations=ctx.trendComparison(complete());
assert.equal(noRecommendations.current.keywordEvidence.state,"zero-recommendations");

const destroyed=ctx.trendComparison([edition("2026-06-14",[paper("kept","kept")])],days
  .filter(day=>day>="2026-06-01"&&day<="2026-06-07")
  .map(day=>({date:day,code:"report_invalid"})));
assert.equal(destroyed.previous.dataState,"damaged-empty");
assert.equal(destroyed.previous.keywordEvidence.state,"no-reports");
assert.equal(ctx.trendCountText(0,"damaged-empty","no-reports"),"数据损坏或不可读，无法统计");

const backfillSource=complete([
  ...Array.from({length:7},(_,i)=>edition("2026-06-0"+(i+1),
    [paper("backfill-prev-"+i,"backfill")],{suffix:"-p"+i})),
  ...Array.from({length:7},(_,i)=>edition("2026-06-"+String(i+8).padStart(2,"0"),
    [paper("backfill-now-"+i,"backfill")],{suffix:"-n"+i}))
]);
const shiftedBack=backfillSource.map(batch=>{
  if(batch.time.slice(0,10)<"2026-06-08") return batch;
  const end=Date.parse(batch.scope.window_end)-100*86400000;
  return {...batch,scope:{...batch.scope,window_start:new Date(end-7*86400000).toISOString(),
    window_end:new Date(end).toISOString()}};
});
const backfill=ctx.trendComparison(shiftedBack);
assert.equal(backfill.scope.time.status,"changed");
assert.equal(backfill.scope.status,"changed");
assert.equal(find(backfill,"backfill").ratePercent,null);
const sameOffsetBack=ctx.trendComparison(backfillSource.map(batch=>{
  const end=Date.parse(batch.scope.window_end)-100*86400000;
  return {...batch,scope:{...batch.scope,window_start:new Date(end-7*86400000).toISOString(),
    window_end:new Date(end).toISOString()}};
}));
assert.equal(sameOffsetBack.scope.time.status,"backfill");
assert.equal(sameOffsetBack.scope.status,"backfill");
assert.equal(find(sameOffsetBack,"backfill").ratePercent,null);
const mixedTime=ctx.trendComparison(complete().map((batch,index)=>index===7
  ?{...batch,scope:{...batch.scope,window_end:"2026-02-28T10:00:00Z",
    window_start:"2026-02-21T10:00:00Z"}}:batch));
assert.equal(mixedTime.scope.time.status,"mixed");
assert.equal(mixedTime.scope.status,"mixed");
const invalidTime=ctx.trendComparison(complete().map(batch=>batch.time.slice(0,10)==="2026-06-08"
  ?{...batch,scope:{...batch.scope,window_start:"not-a-date"}}:batch));
assert.equal(invalidTime.scope.time.status,"unknown");
const reversedTime=ctx.trendComparison(complete().map(batch=>batch.time.slice(0,10)==="2026-06-08"
  ?{...batch,scope:{...batch.scope,window_start:"2026-06-10T12:00:00Z"}}:batch));
assert.equal(reversedTime.scope.time.status,"unknown");

const timeUnknownSource=complete([
  edition("2026-06-07",[paper("time-prev","time-anchor")]),
  edition("2026-06-08",[paper("time-now","time-anchor")],{suffix:"-time"})
]);
const futureEnd=ctx.trendComparison(timeUnknownSource.map(batch=>{
  if(batch.time.slice(0,10)<"2026-06-08") return batch;
  const end=Date.parse(batch.scope.window_end)+86400000;
  return {...batch,scope:{...batch.scope,window_start:new Date(end-7*86400000).toISOString(),
    window_end:new Date(end).toISOString()}};
}));
assert.equal(futureEnd.scope.time.status,"unknown");
assert.equal(futureEnd.scope.status,"unknown");
assert.equal(find(futureEnd,"time-anchor").comparable,false);
assert.equal(find(futureEnd,"time-anchor").delta,null);
assert.equal(find(futureEnd,"time-anchor").ratePercent,null);
const missingEnd=ctx.trendComparison(timeUnknownSource.map(batch=>batch.time.slice(0,10)>="2026-06-08"
  ?{...batch,scope:{...batch.scope,window_end:null}}:batch));
assert.equal(missingEnd.scope.time.status,"unknown");
assert.equal(missingEnd.scope.status,"unknown");
assert.equal(find(missingEnd,"time-anchor").ratePercent,null);
assert.equal(ctx.trendDate("2026-02-29T10:00:00Z"),null);
const impossibleDate=ctx.trendComparison(timeUnknownSource.map(batch=>batch.time.slice(0,10)>="2026-06-08"
  ?{...batch,scope:{...batch.scope,window_start:"2026-02-29T10:00:00Z"}}:batch));
assert.equal(impossibleDate.scope.time.status,"unknown");
assert.equal(impossibleDate.scope.status,"unknown");
assert.equal(find(impossibleDate,"time-anchor").delta,null);
assert.equal(find(impossibleDate,"time-anchor").ratePercent,null);
console.log("Trend windows, UTC, deduplication, coverage, scope and arithmetic passed.");
