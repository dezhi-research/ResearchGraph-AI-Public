"use strict";

// Only regular plurals of the listed head nouns are folded. No synonym inference.
const evolutionHeads=new Set(("network model graph encoder decoder transformer embedding "+
  "agent benchmark representation dataset feature method system algorithm").split(" "));

function evolutionKey(term,merge) {
  const key=discoveryKey(term);
  if(!merge||!/^[a-z0-9]+(?:[ -][a-z0-9]+)*$/.test(key)) return key;
  const parts=key.split(/[ -]/),last=parts.at(-1);
  if(last.endsWith("s")&&evolutionHeads.has(last.slice(0,-1)))
    parts[parts.length-1]=last.slice(0,-1);
  return parts.join(" ");
}

function evolutionPhase(now,before) {
  if(now>=3&&before===0) return "萌芽";
  if(now>=3&&now-before>=2&&now>=1.5*before) return "增长";
  if(before>=3&&before-now>=2&&now<=0.5*before) return "衰退";
  if(Math.min(now,before)>=3&&Math.abs(now-before)<=before*0.2) return "稳定";
  return "观察中";
}

function evolutionSeries(data,{span=7,source="keywords",merge=true}={}) {
  if(!["keywords","title","abstract"].includes(source)) throw RangeError("Unknown source");
  const period=trendPeriods(data.batches,data.issues,span);
  if(!period) return null;
  const {current,previous,scope}=period;
  const days=[...previous.days,...current.days].map(day=>{
    const papers=day.batches.flatMap(b=>b.items||[]);
    const fields=source==="keywords"?trendEvidenceUsable(trendKeywordEvidence(day.batches).state):
      papers.every(p=>p.title?.trim()&&(source!=="abstract"||p.abstract?.trim()));
    const complete=day.status==="complete"&&fields&&papers.every(p=>p.paper_id);
    return {date:day.date,complete,batches:day.batches,observations:papers.length};
  });
  const reasons=[];
  if(!current.complete||!previous.complete) reasons.push("日报缺失、损坏或采集不完整");
  if(days.some(d=>!d.complete&&d.batches.length)) reasons.push("部分日期的采集或所选字段证据不完整");
  if(scope.status!=="matched") reasons.push(scope.message);
  if(![days.slice(0,span),days.slice(span)].every(part=>part.some(d=>d.observations)))
    reasons.push("至少一期没有可对照的论文");
  const comparable=!reasons.length;
  const snapshot=current.closed!==true||previous.closed!==true;

  // Traverse newest first. A paper can support multiple terms, but each term
  // counts its ID just once per day and once per window, even across aliases.
  function visit(callback) {
    for(let i=days.length-1;i>=0;i--) {
      const batches=[...days[i].batches].sort((a,b)=>trendParseInstant(b.time)-trendParseInstant(a.time)||
        trendOrder(String(b.id),String(a.id)));
      for(const batch of batches) for(const paper of batch.items||[]) {
        if(!paper.paper_id) continue;
        const emit=(raw,field,input,start,end)=>{
          const form=discoveryKey(raw),key=evolutionKey(form,merge);
          if(key) callback(key,form,paper,i,field,input,start,end);
        };
        if(source==="keywords") {
          for(const term of paper.keywords||[]) emit(term,"关键词");
        } else {
          const scan=(text,field)=>discoveryTerms(text,(raw,input,start,end)=>
            emit(raw,field,input,start,end),true);
          scan(paper.title,"标题");
          if(source==="abstract") scan(paper.abstract,"摘要");
        }
      }
    }
  }
  // Do not retain excerpts or timelines for every one-off abstract phrase.
  const eligible=new Set(),first=new Map();
  if(source!=="keywords") {
    visit((key,form,paper)=>{
      if(eligible.has(key)) return;
      if(!first.has(key)) first.set(key,paper.paper_id);
      else if(first.get(key)!==paper.paper_id) eligible.add(key);
    });
    first.clear();
  }
  const groups=new Map();
  visit((key,form,paper,i,field,input,start,end)=>{
    if(source!=="keywords"&&!eligible.has(key)) return;
    if(!groups.has(key)) groups.set(key,{key,forms:new Set(),daily:new Map(),
      current:new Map(),previous:new Map()});
    const group=groups.get(key);
    group.forms.add(form);
    if(!group.daily.has(i)) group.daily.set(i,new Map());
    const daily=group.daily.get(i),id=paper.paper_id;
    if(daily.has(id)) return;
    const snippet=input?(start>34?"…":"")+input.slice(Math.max(0,start-34),end+44)+
      (end+44<input.length?"…":""):form;
    const hit={paper,field,form,snippet,date:days[i].date};
    daily.set(id,hit);
    const side=i<span?group.previous:group.current;
    if(!side.has(id)) side.set(id,hit);
  });
  const rows=[];
  for(const group of groups.values()) {
    const now=group.current.size,before=group.previous.size;
    if(source!=="keywords"&&Math.max(now,before)<2) continue;
    const forms=[...group.forms].sort(trendOrder);
    const phase=comparable?evolutionPhase(now,before):"证据不足";
    rows.push({...group,forms,label:forms.includes(group.key)?group.key:forms[0],
      now,before,phase,delta:comparable?now-before:null,
      days:days.map((d,i)=>group.daily.get(i)?.size??(d.complete?0:null))});
  }
  const order=["增长","萌芽","稳定","衰退","观察中","证据不足"];
  rows.sort((a,b)=>order.indexOf(a.phase)-order.indexOf(b.phase)||
    (b.delta??0)-(a.delta??0)||b.now-a.now||b.before-a.before||trendOrder(a.key,b.key));
  return {period,days,rows,comparable,snapshot,reasons,span,source,merge};
}

function evolutionLead(row) {
  if(row.phase!=="增长"&&row.phase!=="萌芽") return null;
  const fresh=[...row.current.values()].filter(h=>!row.previous.has(h.paper.paper_id));
  const topics=new Map();
  for(const hit of fresh) for(const topic of new Set(hit.paper.topics||[])) {
    const name=topic.trim();
    if(!name||evolutionKey(name,true)===row.key) continue;
    topics.set(name,(topics.get(name)||0)+1);
  }
  const best=[...topics].sort((a,b)=>b[1]-a[1]||trendOrder(a[0],b[0]))[0];
  const related=best&&best[1]>=2;
  const hits=related?fresh.filter(h=>h.paper.topics.includes(best[0])):fresh;
  const question=related?"新增命中中有 "+best[1]+" 篇也归入「"+best[0]+"」。在这个方向，"+
    row.label+" 的效果能否在相同数据集和基线上复现？":
    "有 "+fresh.length+" 篇本期命中论文未在上期命中。比较它们的任务与评价指标，"+
    row.label+" 在哪些场景下值得做对照实验？";
  return {question,hits:hits.slice(0,2)};
}
