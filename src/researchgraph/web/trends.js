"use strict";

// Personal recommendations only. These helpers never read private reading data.
const TREND_DAY_MS=86400000;
const TREND_SMALL_SAMPLE=5;
const TREND_CONFIG_UNKNOWN="report-v1 未记录推荐门槛、top_k、核心主题要求等配置，无法确认它们是否变化；本页不把推荐变化解释为整个学术界热度。";
const TREND_SCOPE_CHANGED="研究范围发生变化，数据不可直接比较。";

function trendEvidenceUsable(state) {
  return state==="valid"||state==="zero-recommendations";
}

function trendParseInstant(value) {
  if(typeof value!=="string") return NaN;
  const match=/^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,9}))?(Z|[+-]\d{2}:\d{2})$/
    .exec(value);
  if(!match) return NaN;
  const numbers=match.slice(1,7).map(Number),year=numbers[0],month=numbers[1],day=numbers[2];
  const hour=numbers[3],minute=numbers[4],second=numbers[5];
  if(year<100||month<1||month>12||day<1||hour>23||minute>59||second>59) return NaN;
  const leap=year%4===0&&(year%100!==0||year%400===0);
  const daysInMonth=[31,leap?29:28,31,30,31,30,31,31,30,31,30,31][month-1];
  if(day>daysInMonth) return NaN;
  const zone=match[8];
  if(zone!=="Z") {
    const offsetHours=Number(zone.slice(1,3)),offsetMinutes=Number(zone.slice(4,6));
    if(offsetHours>23||offsetMinutes>59) return NaN;
  }
  return Date.parse(value);
}

function trendDate(value) {
  const ms=trendParseInstant(value);
  return Number.isFinite(ms)?new Date(ms).toISOString().slice(0,10):null;
}

function trendDayAdd(day,amount) {
  return new Date(Date.parse(day+"T00:00:00Z")+amount*TREND_DAY_MS).toISOString().slice(0,10);
}

function trendInstantLabel(value) {
  const ms=trendParseInstant(value);
  return Number.isFinite(ms)?new Date(ms).toISOString().slice(0,16).replace("T"," ")+" UTC":"未知";
}

function trendWindowLengthText(window) {
  const seconds=window.days.flatMap(day=>day.batches).map(batch=>trendQueryWindowSeconds(batch.scope));
  if(!seconds.length||seconds.some(value=>value===null)) return "无法确认";
  const format=value=>value%86400===0?value/86400+" 天":
    value%3600===0?value/3600+" 小时":value+" 秒";
  return [...new Set(seconds)].sort((a,b)=>a-b).map(format).join(" / ");
}

function trendTimeText(window) {
  const value=trendTimeCalibration(window),format=seconds=>seconds%86400===0
    ?seconds/86400+" 天":seconds%3600===0?seconds/3600+" 小时":seconds+" 秒";
  if(value.status==="normal") return "正常滚动（窗口结束与采集开始一致）";
  if(value.status==="backfill") return "历史回补（窗口结束早于采集开始 "+format(value.offsets[0])+"）";
  if(value.status==="mixed") return "混合时间口径（窗口内偏移不一致）";
  return "无法确认";
}

function trendIssueDate(issue) {
  return issue&&typeof issue.date==="string"&&/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(issue.date)
    ?issue.date:null;
}

function trendKeyword(value) {
  return typeof value==="string"?value.normalize("NFKC").trim().replace(/\s+/g," ").toLowerCase():"";
}

function trendOrder(a,b) {
  return a<b?-1:a>b?1:0;
}

function trendRate(n1,n0) {
  return n0>0?(n1-n0)/n0*100:null;
}

function trendQueryWindowSeconds(scope) {
  if(!scope) return null;
  const start=trendParseInstant(scope.window_start),end=trendParseInstant(scope.window_end);
  return Number.isFinite(start)&&Number.isFinite(end)&&end>start?(end-start)/1000:null;
}

function trendTimeCalibration(window) {
  const reports=window.days.flatMap(day=>day.batches),offsets=[];
  let invalid=false;
  for(const batch of reports) {
    const scope=batch.scope||{},started=trendParseInstant(batch.time);
    const start=trendParseInstant(scope.window_start),end=trendParseInstant(scope.window_end);
    if(!Number.isFinite(started)||!Number.isFinite(start)||!Number.isFinite(end)||
      end<=start||end>started) {invalid=true;continue;}
    offsets.push(Math.round((started-end)/1000));
  }
  const values=[...new Set(offsets)].sort((a,b)=>a-b);
  let status="unknown";
  if(reports.length&&!invalid&&values.length===1) status=values[0]===0?"normal":"backfill";
  else if(!invalid&&values.length>1) status="mixed";
  return {status,offsets:values};
}

const TREND_ANALYSIS_KEYS=["complete","incomplete","disabled","not_requested","unknown"];

function trendAnalysisSummary(reports) {
  const counts={complete:0,incomplete:0,disabled:0,not_requested:0,unknown:0};
  let missing=0;
  for(const report of reports) {
    const value=report.analysis_counts;
    if(!value||!TREND_ANALYSIS_KEYS.every(key=>Number.isInteger(value[key])&&value[key]>=0)) {
      missing++;
      continue;
    }
    for(const key of TREND_ANALYSIS_KEYS) counts[key]+=value[key];
  }
  const active=TREND_ANALYSIS_KEYS.filter(key=>counts[key]>0);
  let status="none";
  if(!reports.length) status="no-reports";
  else if(missing) status="metadata-missing";
  else if(active.length>1) status="mixed";
  else if(active.length===1) status=active[0]==="complete"?"success":active[0];
  return {status,counts,reports:reports.length,missingReports:missing};
}

function trendKeywordEvidence(reports) {
  const counts={valid:0,missing:0,malformed:0,inconsistent:0,uncertain:0,unknown:0};
  let recommendations=0,itemsKnown=true;
  for(const report of reports) {
    if(!Array.isArray(report.items)) {itemsKnown=false;continue;}
    for(const item of report.items) {
      recommendations++;
      let state=item&&item.keyword_evidence;
      if(state==="valid"&&!Array.isArray(item.keywords)) state="malformed";
      if(Object.hasOwn(counts,state)) counts[state]++;
      else counts.unknown++;
    }
  }
  let state="valid";
  if(!reports.length) state="no-reports";
  else if(!itemsKnown) state="unknown";
  else if(!recommendations) state="zero-recommendations";
  else if(counts.malformed) state="malformed";
  else if(counts.inconsistent) state="inconsistent";
  else if(counts.missing) state="missing";
  else if(counts.uncertain) state="uncertain";
  else if(counts.unknown) state="unknown";
  return {state,counts,recommendations};
}

function trendWindow(batches,issues,start,end) {
  const length=1+(Date.parse(end)-Date.parse(start))/TREND_DAY_MS;
  const days=Array.from({length},(_,i)=>{
    const date=trendDayAdd(start,i);
    const at=batches.filter(b=>trendDate(b.time)===date);
    const dayIssues=issues.filter(issue=>trendIssueDate(issue)===date);
    let status="missing";
    if(at.some(b=>b.collection_status==="incomplete")) status="incomplete";
    else if(at.some(b=>b.collection_status!=="complete")||dayIssues.length) status="unknown";
    else if(at.length) status="complete";
    return {date,status,batches:at,issues:dayIssues.length};
  });
  const reports=days.flatMap(d=>d.batches);
  const analysis={complete:0,partial:0,not_requested:0,disabled:0,
    incomplete:0,unknown:0,not_applicable:0,"optional-mixed":0};
  for(const b of reports) if(Object.hasOwn(analysis,b.analysis_status)) analysis[b.analysis_status]++;
  // Only reports for the cutoff day can establish whether that day had ended
  // when their snapshot was generated. A delayed report for an older day must
  // not promote a same-day cutoff report to an ended-day observation.
  const cutoff=days.find(day=>day.date===end);
  const generated=(cutoff?cutoff.batches:[]).map(b=>trendParseInstant(b.generated_at));
  const snapshotAt=generated.length&&generated.every(Number.isFinite)?Math.max(...generated):null;
  const closed=snapshotAt===null?null:snapshotAt>=Date.parse(trendDayAdd(end,1)+"T00:00:00Z");
  const hasIssues=days.some(day=>day.issues);
  let dataState="complete";
  if(!days.every(day=>day.status==="complete")) {
    if(!reports.length) dataState=hasIssues?"damaged-empty":"missing";
    else if(hasIssues) dataState="damaged";
    else if(days.some(day=>day.status==="unknown")) dataState="unknown";
    else dataState="partial";
  }
  return {
    start,end,
    days,
    complete:days.every(d=>d.status==="complete"),
    missingDays:days.filter(d=>d.status==="missing").length,
    unknownDays:days.filter(d=>d.status==="unknown").length,
    incompleteDays:days.filter(d=>d.status==="incomplete").length,
    reportCount:days.reduce((n,d)=>n+d.batches.length,0),
    analysis,itemAnalysis:trendAnalysisSummary(reports),
    keywordEvidence:trendKeywordEvidence(reports),dataState,
    generatedAt:snapshotAt===null?null:new Date(snapshotAt).toISOString(),closed
  };
}

function trendScope(batches,current,previous) {
  const collect=(window,field)=>{
    const values=window.days.flatMap(d=>d.batches).map(b=>{
      const value=b.scope&&b.scope[field];
      return typeof value==="string"&&value.trim()?value:null;
    });
    return {missing:values.some(v=>v===null),values:[...new Set(values.filter(Boolean))].sort(trendOrder)};
  };
  const compare=(field,label,optional=false)=>{
    const now=collect(current,field),before=collect(previous,field);
    if(optional&&now.missing&&before.missing&&!now.values.length&&!before.values.length)
      return {status:"not-recorded",field,label};
    if(now.missing||before.missing||!now.values.length||!before.values.length)
      return {status:"unknown",field,label};
    if(now.values.length>1||before.values.length>1) return {status:"mixed",field,label};
    if(now.values.length!==before.values.length||
      now.values.some((value,index)=>value!==before.values[index]))
      return {status:"changed",field,label};
    return {status:"same",field,label};
  };
  const query=compare("query_hash","研究范围"),source=compare("source","论文来源");
  const ranker=compare("ranker_version","排名器版本");
  const extension=compare("extension","栏目口径",true);
  const spans=(window)=>{
    const values=window.days.flatMap(d=>d.batches).map(b=>trendQueryWindowSeconds(b.scope));
    return {missing:values.some(value=>value===null),values:[...new Set(values.filter(value=>value!==null))].sort((a,b)=>a-b)};
  };
  const nowSpan=spans(current),beforeSpan=spans(previous);
  let lookback={status:"unknown",field:"query_window_seconds",label:"查询回溯长度"};
  if(!nowSpan.missing&&!beforeSpan.missing&&nowSpan.values.length&&beforeSpan.values.length) {
    if(nowSpan.values.length>1||beforeSpan.values.length>1) lookback.status="mixed";
    else if(nowSpan.values[0]===beforeSpan.values[0]) lookback.status="same";
    else lookback.status="changed";
  }
  const checks=[query,source,ranker,lookback,extension];
  const nowTime=trendTimeCalibration(current),beforeTime=trendTimeCalibration(previous);
  let time={status:"unknown",offsets:[]};
  if(nowTime.status!=="unknown"&&beforeTime.status!=="unknown") {
    if(nowTime.status==="mixed"||beforeTime.status==="mixed") time={status:"mixed",offsets:[]};
    else if(nowTime.status!==beforeTime.status||
      nowTime.offsets.length!==beforeTime.offsets.length||
      nowTime.offsets.some((value,index)=>value!==beforeTime.offsets[index]))
      time={status:"changed",offsets:[...new Set([...nowTime.offsets,...beforeTime.offsets])]};
    else time={status:nowTime.status,offsets:nowTime.offsets};
  }
  let status="matched",message="已记录的查询指纹、来源、查询窗口长度和排名器版本一致；未记录的配置见下方说明。";
  if(checks.some(check=>check.status==="mixed")||time.status==="mixed") {
    status="mixed";message="窗口内日报的查询范围、来源、栏目口径、查询回溯长度、时间锚点或排名器不一致，无法确认统一统计口径。";
  } else if(query.status==="changed"||source.status==="changed"||lookback.status==="changed") {
    status="changed";message=TREND_SCOPE_CHANGED;
  } else if(time.status==="changed") {
    status="changed";message="查询时间口径发生变化（正常滚动与历史回补不可混比），数据不可直接比较。";
  } else if(time.status==="backfill") {
    status="backfill";message="两期使用了历史回补时间窗口，不等同于相对采集开始时间的正常滚动查询，不作确定环比。";
  } else if(ranker.status==="changed") {
    status="ranking-changed";message="排名器版本不同，排名规则不一致，数据不可直接比较。";
  } else if(extension.status==="changed") {
    status="extension-changed";message="公开栏目的采集或推荐口径已变化，数据不可直接比较。";
  } else if(checks.some(check=>check.status==="unknown")||time.status==="unknown") {
    status="unknown";message="现有日报缺少查询范围、来源、栏目口径、查询回溯时间或排名器信息，或时间锚点无法确认，无法比较。";
  }
  return {status,message,query,source,ranker,extension,lookback,time,configurationKnown:false,configurationNote:TREND_CONFIG_UNKNOWN};
}

function trendPapers(window) {
  const byTerm=new Map();
  const ordered=[...window.days.flatMap(d=>d.batches)]
    .sort((a,b)=>String(b.time).localeCompare(String(a.time))||
      String(b.id).localeCompare(String(a.id)));
  for(const batch of ordered) for(const item of batch.items||[]) {
    const id=item&&typeof item.paper_id==="string"?item.paper_id:null;
    if(!id||!Array.isArray(item.keywords)) continue;
    for(const raw of item.keywords) {
      const term=trendKeyword(raw);
      if(!term) continue;
      if(!byTerm.has(term)) byTerm.set(term,new Map());
      const papers=byTerm.get(term);
      if(!papers.has(id)) papers.set(id,{
        paperId:id,title:typeof item.title==="string"?item.title:id,
        versionNo:item.version_no??null,day:trendDate(batch.time),batchId:batch.id,paper:item
      });
    }
  }
  return byTerm;
}

function historyCoverage(batches,issues,asOf) {
  const rolling=batches.filter(b=>b.rolling&&b.report_integrity!=="invalid"&&
    !b.coverage_superseded&&trendDate(b.time));
  const archived=batches.filter(b=>b.archive_day);
  const other=batches.filter(b=>!b.rolling&&!b.archive_day);
  const bad=new Set([...issues.map(trendIssueDate),...other.map(b=>trendDate(b.time))]);
  const days=Array.from({length:60},(_,i)=>{
    const date=trendDayAdd(asOf,-i);
    const reports=rolling.filter(b=>trendDate(b.time)===date);
    const state=bad.has(date)||reports.some(b=>b.collection_status!=="complete")?"uncertain":
      reports.length?"complete":"missing";
    return {date,state};
  });
  const latest=rolling.map(b=>trendDate(b.time)).sort(trendOrder).at(-1);
  return {days,latest,archived:archived.length,other:other.length};
}

function trendPeriods(batches,issues=[],span=7) {
  if(span!==7&&span!==30) throw RangeError("Expected 7 or 30 days");
  const dated=(Array.isArray(batches)?batches:[]).filter(b=>b&&!b.archive_day&&
    b.report_integrity!=="invalid"&&!b.ambiguous_intent&&!b.coverage_superseded&&
    trendDate(b.time));
  if(!dated.length) return null;
  const asOf=dated.map(b=>trendDate(b.time)).sort(trendOrder).at(-1);
  const cleanIssues=(Array.isArray(issues)?issues:[]).filter(issue=>trendIssueDate(issue));
  const current=trendWindow(dated,cleanIssues,trendDayAdd(asOf,1-span),asOf);
  const previous=trendWindow(dated,cleanIssues,trendDayAdd(asOf,1-2*span),trendDayAdd(asOf,-span));
  const scope=trendScope(dated,current,previous);
  return {asOf,current,previous,scope};
}

function trendComparison(batches,issues=[]) {
  const periods=trendPeriods(batches,issues);
  if(!periods) return null;
  const {asOf,current,previous,scope}=periods;
  const now=trendPapers(current),before=trendPapers(previous);
  const matched=current.complete&&previous.complete&&scope.status==="matched"&&
    trendEvidenceUsable(current.keywordEvidence.state)&&
    trendEvidenceUsable(previous.keywordEvidence.state);
  const terms=[...new Set([...now.keys(),...before.keys()])].map(key=>{
    const a=now.get(key)||new Map(),b=before.get(key)||new Map();
    const n1=a.size,n0=b.size,delta=matched?n1-n0:null;
  return {
      key,
      current:{count:n1,papers:[...a.values()],state:current.dataState,
        keywordState:current.keywordEvidence.state,recommendations:current.keywordEvidence.recommendations},
      previous:{count:n0,papers:[...b.values()],state:previous.dataState,
        keywordState:previous.keywordEvidence.state,recommendations:previous.keywordEvidence.recommendations},
      delta,
      ratePercent:matched?trendRate(n1,n0):null,
      rateReason:!matched?"not-comparable":n0===0?"zero-previous":null,
      small:n1<TREND_SMALL_SAMPLE||n0<TREND_SMALL_SAMPLE,
      comparable:matched,
      dayEnded:matched&&current.closed===true&&previous.closed===true
    };
  }).sort((a,b)=>b.current.count-a.current.count||b.previous.count-a.previous.count||
    Math.abs(b.delta??0)-Math.abs(a.delta??0)||trendOrder(a.key,b.key));
  return {asOf,current,previous,scope,terms};
}

function trendSigned(value,digits=0) {
  if(value===null||!Number.isFinite(value)) return "—";
  const rounded=Number(value.toFixed(digits));
  return (rounded>0?"+":"")+rounded.toFixed(digits);
}

function trendEvidenceNote(state) {
  if(state==="malformed") return "关键词明细损坏，可能遗漏";
  if(state==="inconsistent") return "keyword-v3 推荐项无关键词，证据异常";
  if(state==="missing") return "关键词明细缺失，可能遗漏";
  if(state==="uncertain") return "历史排名器零关键词证据无法确认";
  if(state==="unknown") return "历史关键词元数据不足，可能遗漏";
  return "";
}

function trendCountText(count,state,keywordState) {
  if(state==="damaged-empty") return "数据损坏或不可读，无法统计";
  if(state==="missing") return "暂无数据";
  const note=trendEvidenceNote(keywordState);
  if(note) {
    if(state==="complete"&&count===0) return "无法确认（"+note+"）";
    return (state==="complete"?"已确认 ":"已观测 ")+count+" 篇（"+note+"）";
  }
  if(state==="complete"&&keywordState==="zero-recommendations") return "0 篇（无推荐论文）";
  if(state==="complete"&&keywordState==="valid")
    return count===0?"0 篇（已确认无命中）":count+" 篇";
  if(state==="complete") return count+" 篇";
  if(state==="damaged") return "已观测 "+count+" 篇（数据质量异常）";
  if(state==="unknown") return "已观测 "+count+" 篇（无法确认）";
  return "已观测 "+count+" 篇";
}

function trendKeywordEvidenceText(window) {
  const value=window.keywordEvidence, c=value.counts;
  if(value.state==="no-reports") return "无有效日报";
  if(value.state==="zero-recommendations") return "有效日报无推荐论文（真实零推荐）";
  if(value.state==="valid") return "逐项关键词明细完整";
  if(value.state==="malformed") return c.malformed+" 项关键词结构损坏；已确认命中保留，但数量可能不完整";
  if(value.state==="inconsistent") return c.inconsistent+
    " 项 keyword-v3 推荐项的关键词数组为空；与已推荐语义冲突，不能确认命中数量";
  if(value.state==="missing") return c.missing+" 项缺少关键词明细；已确认命中保留，但数量可能不完整";
  if(value.state==="uncertain") return c.uncertain+
    " 项历史排名器零关键词推荐无法确认；保留已确认命中，不能据此判断零命中";
  return c.unknown+" 项关键词证据无法确认；不能当作零命中";
}

function trendKeywordWarning(batches,issues=[]) {
  let bad=0;
  for(const batch of Array.isArray(batches)?batches:[]) {
    if(batch.coverage_superseded||batch.ambiguous_intent||
      batch.report_integrity==="invalid") continue;
    for(const item of Array.isArray(batch.items)?batch.items:[])
      if(!trendEvidenceUsable(item.keyword_evidence)) bad++;
  }
  const dateIssues=(Array.isArray(issues)?issues:[]).filter(issue=>trendIssueDate(issue));
  if(!bad&&!dateIssues.length) return "";
  const parts=[];
  if(bad) parts.push(bad+" 篇推荐论文的关键词明细缺失、损坏或无法确认");
  const unavailable=[...new Set(dateIssues.filter(issue=>issue.code==="day_unavailable")
    .map(issue=>issue.date))].sort(trendOrder);
  const corrupt=dateIssues.filter(issue=>issue.code!=="day_unavailable");
  if(corrupt.length) parts.push(corrupt.length+" 份日报损坏或不可读（无法确认缺失了哪些推荐；UTC 日期："+
    [...new Set(corrupt.map(issue=>issue.date))].sort(trendOrder).join("、")+"）");
  if(unavailable.length) parts.push(unavailable.length+" 个日期目录无法读取（无法确认缺失了哪些推荐；UTC 日期："+
    unavailable.join("、")+"）");
  return "数据质量风险："+parts.join("；")+"。旧热点图与新趋势中的关键词计数可能不完整，不能当作确定的零或增长结论。";
}

function renderTermTrends(batches,issues=[]) {
  const report=trendComparison(batches,issues),meta=$("trendMeta"),notices=$("trendNotices"),list=$("trendList");
  for(const node of [meta,notices,list]) node.replaceChildren();
  if(!report) {
    meta.append(el("p","trend-muted","暂无历史日报可供比较，历史补采不会填补当时的推荐记录。"));
    return report;
  }
  meta.append(
    el("strong",null,"统计截至 "+report.asOf+"（最新有效日报所在 UTC 日）"),
    el("p",null,"本期 UTC："+report.current.start+" 至 "+report.current.end+
      " · 上期 UTC："+report.previous.start+" 至 "+report.previous.end+
      "。按日报开始时间归日，含首尾自然日；此处窗口不随浏览器日期改变。")
  );
  if(report.current.reportCount) {
    const generated=report.current.generatedAt;
    const prefix="统计截止日日报生成："+trendInstantLabel(generated)+"。";
    if(report.current.closed===true)
      notices.append(el("p","trend-muted",prefix+"统计截止日的 UTC 自然日已结束；以下仅反映该日报快照，不保证此后没有延迟入库或补采。"));
    else if(report.current.closed===false)
      notices.append(el("p","trend-warning",prefix+"统计截止日的 UTC 自然日尚未结束；本期是当前已观测数据，不是完整自然日的最终结果。"));
    else
      notices.append(el("p","trend-warning",prefix+"无法确认统计截止日的 UTC 自然日是否已结束，本期不能描述为完整自然日最终结果。"));
  }
  const describe=window=>{
    const complete=window.days.filter(d=>d.status==="complete").length;
    return "有日报 "+window.reportCount+" 份 · 完整 "+complete+" 天 · 不完整 "+window.incompleteDays+
      " 天 · 未知 "+window.unknownDays+" 天 · 缺失 "+window.missingDays+" 天";
  };
  notices.append(el("p","trend-muted","采集覆盖（日报声明）：本期 "+describe(report.current)+
    "；上期："+describe(report.previous)+"。"));
  notices.append(el("p",trendEvidenceUsable(report.current.keywordEvidence.state)&&
    trendEvidenceUsable(report.previous.keywordEvidence.state)?"trend-muted":"trend-warning",
    "关键词证据：本期 "+trendKeywordEvidenceText(report.current)+"；上期 "+
    trendKeywordEvidenceText(report.previous)+"。"));
  const ai=window=>{
    const a=window.itemAnalysis,c=a.counts;
    const names={complete:"成功",incomplete:"失败或未完成",disabled:"明确关闭",
      not_requested:"明确未请求",unknown:"未知状态"};
    if(a.status==="no-reports") return "无日报，未知";
    if(a.status==="metadata-missing") return "历史元数据不足（"+a.missingReports+" 份日报缺少逐项状态）";
    if(a.status==="none") return "无推荐项（各有效日报均无推荐项）";
    if(a.status==="success") return "分析成功（"+c.complete+" 项）";
    if(a.status==="incomplete") return "有未完成项或失败（"+c.incomplete+" 项）";
    if(a.status==="disabled") return "明确关闭（"+c.disabled+" 项）";
    if(a.status==="not_requested") return "明确未请求（"+c.not_requested+" 项）";
    if(a.status==="unknown") return "状态未知（"+c.unknown+" 项）";
    if(a.status==="mixed") return "混合状态（"+TREND_ANALYSIS_KEYS.filter(key=>c[key]>0)
      .map(key=>names[key]+" "+c[key]+" 项").join("、")+"）";
    return "无法判定";
  };
  notices.append(el("p","trend-muted","AI 分析完整性（独立于词命中）：本期 "+ai(report.current)+
    "；上期 "+ai(report.previous)+"。"));
  notices.append(el("p",report.scope.status==="matched"?"trend-consistent":"trend-warning",
    report.scope.message));
  notices.append(el("p","trend-muted","查询回溯窗口长度：本期 "+
    trendWindowLengthText(report.current)+"；上期 "+trendWindowLengthText(report.previous)+"。"));
  notices.append(el("p","trend-muted","查询时间口径：本期 "+trendTimeText(report.current)+
    "；上期 "+trendTimeText(report.previous)+"。"));
  notices.append(el("p","trend-muted",report.scope.configurationNote));
  const sharedWarning=trendKeywordWarning(batches,issues);
  if(sharedWarning) notices.append(el("p","trend-warning",sharedWarning));
  if(!report.terms.length) {
    const anyComplete=report.current.complete||report.previous.complete;
    const evidence=[report.current.keywordEvidence.state,report.previous.keywordEvidence.state];
    list.append(el("p","empty",evidence.some(state=>!trendEvidenceUsable(state))
      ?"关键词明细缺失、损坏或无法确认；不能据此判断关键词命中为零。"
      :anyComplete
        ?"现有完整日报中没有推荐关键词；缺失或覆盖不完整的窗口不能当作零。"
        :"日报覆盖不足，无法判断是否存在推荐关键词。"));
    return report;
  }
  for(const term of report.terms) {
    const card=el("article","trend-term"),head=el("div","trend-term-head");
    head.append(el("h3",null,term.key),el("span","trend-badge "+(term.comparable?"ok":"warn"),
      term.comparable?(term.dayEnded?"覆盖/范围一致":"覆盖/范围一致，非日终"):"数据不足"));
    const metrics=el("div","trend-metrics");
    const metric=(label,value,cls="")=>{
      const cell=el("div","trend-metric "+cls);
      cell.append(el("small",null,label),el("b",null,String(value)));
      metrics.append(cell);
    };
    metric(report.current.closed===true?"本期":"本期已观测",
      trendCountText(term.current.count,term.current.state,term.current.keywordState));
    metric("上期",trendCountText(term.previous.count,term.previous.state,term.previous.keywordState));
    metric("绝对变化",trendSigned(term.delta),"trend-change");
    metric("环比",term.ratePercent===null?"—":trendSigned(term.ratePercent,1)+"%","trend-change");
    card.append(head,metrics);
    if(term.rateReason==="zero-previous")
      card.append(el("p","trend-note","上期为 0，不能计算环比增长率；这里只报告本期观察值。"));
    else if(term.rateReason==="not-comparable")
      card.append(el("p","trend-note","覆盖、研究范围或排名口径不足，不输出确定的增长结论。"));
    if(term.small) card.append(el("p","trend-note","小样本：任一期少于 "+TREND_SMALL_SAMPLE+
      " 篇，统计不稳定，仅作描述，不代表显著趋势。"));
    const support=el("details","trend-support");
    support.append(el("summary",null,"支持论文 · 本期 "+
      trendCountText(term.current.count,term.current.state,term.current.keywordState)+" · 上期 "+
      trendCountText(term.previous.count,term.previous.state,term.previous.keywordState)));
    const group=(label,side)=>{
      let heading=label;
      const keywordBad=!trendEvidenceUsable(side.keywordState);
      if(side.state==="damaged-empty") heading+="：数据损坏或不可读，无法统计";
      else if(side.state==="missing") heading+="：暂无数据";
      else if(keywordBad) heading+="（"+trendEvidenceNote(side.keywordState)+
        "，仅列已确认命中）"+(side.papers.length?"":"：暂无已确认命中");
      else if(side.state==="complete") heading+=side.papers.length?"":
        side.keywordState==="zero-recommendations"?"：无推荐论文":"：无";
      else if(side.state==="damaged") heading+="（数据质量异常，仅列已确认论文）"+
        (side.papers.length?"":"：暂无已确认命中");
      else if(side.state==="unknown") heading+="（历史元数据不足，仅列已确认论文）"+
        (side.papers.length?"":"：暂无已确认命中");
      else heading+="（覆盖不完整，仅列已观测论文）"+(side.papers.length?"":"：暂无已观测命中");
      support.append(el("p","trend-muted",heading),
        ...side.papers.map(p=>button(p.title+" · "+p.paperId+(p.versionNo?" v"+p.versionNo:"")+
          (p.day?" · "+p.day:""),"trend-paper",()=>detail(p.paper))));
    };
    group("本期",term.current);
    group("上期",term.previous);
    card.append(support);
    list.append(card);
  }
  return report;
}
