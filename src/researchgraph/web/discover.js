"use strict";

// Candidate generation is intentionally independent of scores, AI output and reading history.
const discoveryStops=new Set(("a an the in on of for by to at as from using via with or and but over under beyond "+
  "into between across through out about towards toward is are be was were been being it its our this that these "+
  "those their which where how can could may such than more also we they present introduce demonstrate show propose "+
  "proposed use used new novel based existing different paper work study approach method methods results experiments "+
  "achieve achieves significant significantly performance effective improve improves better compared previous recent "+
  "state-of-the-art provide provides has have had do does not both while without within").split(" "));

function discoveryKey(value) {
  return trendKeyword(value).replace(/[‐‑–—]/g,"-");
}

function discoveryTerms(text,emit,includeCompounds=false) {
  if(typeof text!=="string") return;
  const input=text.normalize("NFKC").replace(/[‐‑–—]/g,"-");
  // Offsets refer to the displayed normalized source. Never join across punctuation.
  const tokens=input.matchAll(/[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*|\p{Script=Han}+/gu);
  let run=[],end=0;
  for(const {0:raw,index} of tokens) {
    if(!/^\s*$/.test(input.slice(end,index))) run=[];
    end=index+raw.length;
    if(/^\p{Script=Han}/u.test(raw)) {
      run=[];
      const parts=raw.split(/(?:基于|用于|面向|提出|采用|通过|本文|研究|分析|方法|的|与|和|在|了|及)/u);
      let pos=index;
      for(const part of parts) {
        if(!part) continue;
        pos=input.indexOf(part,pos);
        if(part.length>=3&&part.length<=12) emit(part,input,pos,pos+part.length);
        pos+=part.length;
      }
      continue;
    }
    const word=raw.toLowerCase();
    if(word.length<2||word.length>32||discoveryStops.has(word)) {run=[];continue;}
    if(includeCompounds&&word.includes("-")) emit(word,input,index,end);
    if(/^(?=.*[A-Z].*[A-Z])[A-Za-z0-9-]{2,14}$/.test(raw)&&
        !/^[A-Z][a-z]+(?:-[A-Z][a-z]+)+$/.test(raw)) emit(word,input,index,end);
    run.push({word,index});
    if(run.length>3) run.shift();
    for(let size=2;size<=run.length;size++) {
      const term=run.slice(-size).map(t=>t.word).join(" ");
      if(term.length<=80) emit(term,input,run.at(-size).index,end);
    }
  }
}

function discoveryWindow(window,excluded) {
  const papers=new Map();
  const reports=window.days.flatMap(d=>d.batches).sort((a,b)=>
    trendParseInstant(b.time)-trendParseInstant(a.time)||trendOrder(String(b.id),String(a.id)));
  for(const batch of reports) for(const p of batch.items||[]) {
    for(const term of [...(p.keywords||[]),...(p.topics||[])]) excluded.add(discoveryKey(term));
    if(p.paper_id&&!papers.has(p.paper_id)) papers.set(p.paper_id,p);
  }
  const items=[...papers.values()];
  return {items,abstracts:items.filter(p=>p.abstract?.trim()).length};
}

function discoverTerms(data,abstracts=false,watch=new Set()) {
  const report=trendComparison(data.batches,data.issues);
  if(!report) return null;
  const {current,previous,scope}=report, excluded=new Set();
  const research=data.profile?.research;
  for(const t of research?.topics||[]) {
    for(const key of [t.name,...t.keywords]) excluded.add(discoveryKey(key));
  }
  const now=discoveryWindow(current,excluded),before=discoveryWindow(previous,excluded);
  const reasons=[];
  if(!current.complete||!previous.complete) reasons.push("两期日报未完整覆盖或存在采集异常");
  if(scope.status!=="matched") reasons.push(scope.message);
  if(![current,previous].every(w=>trendEvidenceUsable(w.keywordEvidence.state)))
    reasons.push("推荐关键词证据不足");
  if(!now.items.length||!before.items.length) reasons.push("至少一期没有可供对照的论文");
  if([now,before].some(w=>w.items.some(p=>!p.title?.trim()))) reasons.push("标题缺失");
  if(abstracts&&[now,before].some(w=>w.abstracts<w.items.length)) reasons.push("摘要覆盖不全");
  const comparable=!reasons.length;
  const snapshot=current.closed!==true||previous.closed!==true;

  // Retain only counts in the first pass. Build excerpts only for repeated or watched terms.
  function scan(side,visit) {
    for(const paper of side.items) {
      const seen=new Set();
      for(const field of abstracts?["title","abstract"]:["title"]) {
        discoveryTerms(paper[field],(key,input,start,end)=>{
          if(seen.has(key)||excluded.has(key)&&!watch.has(key)) return;
          seen.add(key);
          visit(key,paper,field,input,start,end);
        });
      }
    }
  }
  const counts=new Map();
  scan(now,key=>counts.set(key,(counts.get(key)||0)+1));
  const terms=new Map();
  for(const key of new Set([...watch,...counts.keys()])) {
    if((counts.get(key)||0)>=2||watch.has(key))
      terms.set(key,{key,current:[],previous:[],known:excluded.has(key)});
  }
  for(const [name,side] of [["current",now],["previous",before]]) {
    scan(side,(key,paper,field,input,start,end)=>{
      if(!terms.has(key)) return;
      const excerpt=(start>36?"…":"")+input.slice(Math.max(0,start-36),end+48)+(end+48<input.length?"…":"");
      terms.get(key)[name].push({paper,field,excerpt});
    });
  }
  // Every matching trigram also emitted both bigrams. Equal counts in both
  // windows therefore imply identical paper sets. Keep watched aliases visible.
  for(const row of terms.values()) {
    const words=row.key.split(" ");
    if(words.length!==3||row.known||row.current.length<2) continue;
    for(const key of [words.slice(0,2).join(" "),words.slice(1).join(" ")]) {
      const short=terms.get(key);
      if(short&&short.current.length===row.current.length&&short.previous.length===row.previous.length)
        short.redundant=true;
    }
  }
  const rows=[...terms.values()].filter(row=>!row.redundant||watch.has(row.key));
  for(const row of rows) {
    const a=row.current.length,b=row.previous.length;
    row.delta=comparable?a-b:null;
    row.signal=null;
    if(comparable&&!row.known&&a>=3) {
      if(!b) row.signal="本期新见";
      else if(a-b>=2&&a>=2*b) row.signal="快速增长";
    }
  }
  rows.sort((a,b)=>Number(!!b.signal)-Number(!!a.signal)||
    (b.delta??0)-(a.delta??0)||b.current.length-a.current.length||trendOrder(a.key,b.key));
  return {report,now,before,rows,comparable,snapshot,reasons};
}
