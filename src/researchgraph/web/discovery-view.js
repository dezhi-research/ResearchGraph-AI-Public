"use strict";

let evolutionOpen=false;
let discoveryAbstracts=false,discoveryFollowing=false,discoveryLimit=20;
let discoveryWatch=null,discoverySaving=false,discoveryAvailable=false;
const watchStore=key=>"researchgraph.watch."+key;

function loadDiscoveryWatch() {
  const values=live?data.watch:JSON.parse(localStorage.getItem(watchStore(data.key))||"[]");
  if(!Array.isArray(values)||values.length>100||
     values.some(t=>typeof t!=="string"||!t.trim()||t.length>80)) throw Error();
  return new Set(values);
}

async function toggleDiscovery(key,enabled) {
  if(discoverySaving) return;
  discoverySaving=true;
  try {
    if(live) {
      data.watch=(await api("watch",{term:key,enabled})).watch;
    } else {
      const next=loadDiscoveryWatch();
      if(enabled) next.add(key); else next.delete(key);
      if(next.size>100) throw Error();
      localStorage.setItem(watchStore(data.key),JSON.stringify([...next]));
    }
    discoveryWatch=loadDiscoveryWatch();
    if(page==="discover") renderDiscovery();
  } catch(err) {
    $("discovery-error").textContent=live?err.message:"关注未保存，请检查浏览器存储权限和 100 个词的上限。";
  } finally {discoverySaving=false;}
}

function discoveryCard(row,rank,result) {
  const card=el("article","panel discover-card"), head=el("div","discover-line");
  const label=el("div","discover-line");
  if(rank) label.append(el("span","discover-rank",String(rank).padStart(2,"0")));
  label.append(el("h3",null,row.key));
  if(row.signal) label.append(el("strong","discover-signal",(result.snapshot?"快照 · ":"")+row.signal));
  else if(row.known) label.append(el("span","discover-muted","已在主题或关键词中"));
  const watched=discoveryWatch.has(row.key);
  const toggle=button(watched?"取消关注":"＋ 关注","outline",()=>toggleDiscovery(row.key,!watched));
  toggle.setAttribute("aria-label",(watched?"取消关注 ":"关注 ")+row.key);
  toggle.disabled=!discoveryAvailable;
  head.append(label,toggle);
  const metrics=el("div","discover-line discover-stats");
  for(const [title,group] of [["本期",row.current],["上期",row.previous]]) {
    const text=group.length?group.length+" 篇":result.comparable?"0 篇":"暂无确认命中";
    metrics.append(el("span",null,title+(result.comparable?" ":"已见 ")+text));
  }
  if(result.comparable) {
    metrics.append(el("strong",null,"变化 "+trendSigned(row.delta)+" 篇"));
    if(row.current.length<5||row.previous.length<5) metrics.append(el("span","discover-muted","小样本"));
  }
  card.append(head,metrics);
  if(!row.current.length&&!row.previous.length) {
    card.append(el("p","discover-muted","当前范围内没有可展示的命中。"));
    return card;
  }
  const details=el("details"), summary=el("summary",null,"查看论文依据");
  details.append(summary);
  details.ontoggle=()=>{
    if(!details.open||details.childElementCount>1) return;
    for(const [name,group] of [["本期",row.current],["上期",row.previous]]) {
      for(const {paper,field,excerpt} of group) {
        const entry=el("div","discover-proof");
        entry.append(el("span","discover-muted",name+" · "+paper.day+" · "+paper.paper_id+
          (paper.version_no?" v"+paper.version_no:"")),button(paper.title,null,()=>detail(paper)),
          el("p",null,(field==="title"?"标题":"摘要")+" · "+excerpt));
        details.append(entry);
      }
    }
  };
  card.append(details);
  return card;
}

function renderDiscovery() {
  const root=$("discover");
  root.replaceChildren();
  const error=el("p","trend-warning");
  error.id="discovery-error";
  error.setAttribute("role","status");
  try {
    discoveryWatch=loadDiscoveryWatch();
    discoveryAvailable=true;
  } catch {
    discoveryWatch=new Set();
    discoveryAvailable=false;
    error.textContent="关注列表无法读取，已暂停保存。请检查本地存储权限。";
  }
  const tabs=el("div","discover-line discover-controls");
  for(const [title,active] of [["新词排行",false],["热点演化",true]]) {
    const tab=button(title,evolutionOpen===active?"primary":"outline",()=>{
      evolutionOpen=active;
      renderDiscovery();
    });
    tab.setAttribute("aria-pressed",String(evolutionOpen===active));
    tabs.append(tab);
  }
  root.append(tabs);
  if(evolutionOpen) {
    root.append(error);
    return renderEvolution(root);
  }
  const result=discoverTerms(data,discoveryAbstracts,discoveryWatch);
  const intro=el("div","panel discover-intro");
  const top=el("div","discover-line");
  top.append(el("h2",null,"新兴研究热点"));
  const label=el("label","discover-line"), box=el("input");
  box.type="checkbox";
  box.checked=discoveryAbstracts;
  box.onchange=()=>{discoveryAbstracts=box.checked;discoveryLimit=20;renderDiscovery();};
  label.append(box,el("span",null,"同时分析摘要"));
  top.append(label);
  intro.append(top);
  root.append(intro,error);
  if(!result) {
    intro.append(el("p",null,"暂无可分析的日常采集记录，历史补采仅在论文库和日报中展示。"));
  } else {
    const {current,previous}=result.report;
    const periods=el("div","discover-periods");
    for(const [name,w,side] of [["本期",current,result.now],["上期",previous,result.before]]) {
      const period=el("div");
      period.append(el("strong",null,name+" · "+w.start+" 至 "+w.end),
        el("p",null,w.days.filter(d=>d.status==="complete").length+"/7 天完整 · "+
          (side.items.length?side.items.length+" 篇 · 摘要 "+side.abstracts+"/"+side.items.length:
            w.complete?"无推荐论文":"暂无可用论文")));
      periods.append(period);
    }
    intro.append(periods);
    if(result.reasons.length) intro.append(el("p","trend-warning",
      "仅列出已观测候选，不判断增长。"+result.reasons.join("。")));
    if(result.snapshot) intro.append(el("p","discover-muted","截止自然日尚未结束或无法确认，仅代表生成时的快照。"));
  }
  const rules=el("details");
  rules.append(el("summary",null,"这些词是怎么选出来的？"),
    el("p",null,"以最新日报的采集开始日为准，按 UTC 比较相邻两个 7 天。每期每个论文 ID 只取最后一次收录的版本，重复出现只算一篇。"),
    el("p",null,"从标题和可选摘要中提取英文二至三词短语、缩写和中文片段，排除两期已有的主题与关键词"+
      (live?"及当前研究设置中的同名词。":"。静态页面无法识别未命中的配置词。")+"两期命中论文都相同时，优先展示三词短语。分词可能有误，请查看原文。"),
    el("p",null,"本期至少 2 篇才上榜。至少 3 篇且上期为零标为「本期新见」；至少 3 篇、净增至少 2 篇且达到上期两倍标为「快速增长」。先列这两类，再按净增、本期篇数和词名排序。任一期不足 5 篇提示小样本。"),
    el("p",null,"仅反映个人推荐库的篇数变化，样本量和推荐门槛变化都可能影响结果，不能推断全领域热度。关注仅保存在"+
      (live?"本地工作台":"当前浏览器")+"，不改变采集设置。"));
  intro.append(rules);
  const rows=result?.rows||[];
  const candidates=rows.filter(row=>!row.known&&!row.redundant&&row.current.length>=2);
  const controls=el("div","discover-line discover-controls");
  for(const [text,mode] of [["候选排行 · "+candidates.length,false],["我的关注 · "+discoveryWatch.size,true]]) {
    const b=button(text,discoveryFollowing===mode?"primary":"outline",()=>{
      discoveryFollowing=mode;discoveryLimit=20;renderDiscovery();
    });
    b.setAttribute("aria-pressed",String(discoveryFollowing===mode));
    controls.append(b);
  }
  root.append(controls);
  const list=discoveryFollowing?(result?rows.filter(row=>discoveryWatch.has(row.key)):
    [...discoveryWatch].map(key=>({key,current:[],previous:[]}))):candidates;
  if(!list.length) root.append(el("p","panel discover-card",discoveryFollowing?
    "在候选排行中点击「＋ 关注」，即可在这里持续查看。":"暂未发现至少两篇论文共同提及的新词。可尝试分析摘要或积累更多日报。"));
  for(const [i,row] of list.slice(0,discoveryLimit).entries())
    root.append(discoveryCard(row,discoveryFollowing?0:i+1,result||{comparable:false}));
  if(list.length>discoveryLimit) root.append(button("再看 20 个","outline",()=>{discoveryLimit+=20;renderDiscovery();}));
}
