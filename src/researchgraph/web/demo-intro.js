"use strict";

function focusDemoHeading(id) {
  const title=$(id);
  title.focus({preventScroll:true});
  title.scrollIntoView({block:"start"});
}

function publicOutcome(batch) {
  const count=Array.isArray(batch.items)?batch.items.length:0;
  const candidates=Number.isFinite(batch.candidates)?batch.candidates:null;
  if(batch.incomplete===true||batch.collection_status==="incomplete")
    return {type:"coverage",label:"数据覆盖不足",
      text:"数据覆盖不足，结果可能不完整。"+(count?" 已推荐 "+count+" 篇。":"")};
  if(batch.collection_status==="unknown")
    return {type:"unknown",label:"覆盖状态未确认",
      text:"覆盖状态未确认，无法判断本期是否真正检索无匹配。"};
  if(candidates===0)
    return {type:"no-match",label:"检索无匹配",text:"检索无匹配，本期推荐 0 篇。"};
  if(count===0)
    return {type:"no-recommendation",label:"有候选但无推荐",
      text:"有候选但无推荐，本期推荐 0 篇。"};
  return {type:"selected",label:"有推荐",text:"本期推荐 "+count+" 篇。"};
}

function setupDemoIntro() {
  if(!demoHome) return;
  const latest=batches[0];
  const published=data.publicHub===true;
  if(published) {
    const column=data.publicColumn||{};
    const name=typeof column.name==="string"&&column.name?column.name:"公开 arXiv 日报";
    const source=typeof column.source==="string"&&column.source?column.source:"arXiv";
    $("hubBadge").textContent=name;
    $("hubScope").textContent="公开栏目《"+name+"》的数据来源："+source+"。当前页面只包含公开采集、筛选后的推荐记录；收藏与笔记保存在当前浏览器。";
    $("hubDailyLabel").textContent="查看最新公开日报";
    $("trendLibraryLabel").textContent="公开推荐库";
    $("trendScopeLabel").textContent="只统计公开日报中已经入选推荐的论文，不代表整个学术界的研究热度。同一窗口内，同一关键词对应的同一基础论文 ID 只计一次。";
    $("demoArchive").setAttribute("aria-label","选择公开日报日期");
  }
  $("demoHomeNav").hidden=false;
  $("demoIntroDate").textContent=
    (published?"最新日报日期：":"示例日期：")+latest.time.slice(0,10)+" UTC"+(published?"":"（虚构数据）");

  function openDaily(index) {
    $("edition").selectedIndex=index;
    switchPage("daily");
    focusDemoHeading("title");
  }
  for(const [buttonId,titleId] of [
    ["demoJumpPapers","demoPapersTitle"],
    ["demoJumpTrends","demoTrendsTitle"],
    ["demoJumpArchive","demoArchiveTitle"]
  ]) $(buttonId).onclick=()=>focusDemoHeading(titleId);

  const outcome=published?publicOutcome(latest):null;
  $("demoPaperCount").textContent=published?outcome.text:"本期推荐 "+latest.items.length+" 篇。";
  const picks=latest.items.slice(0,3).map(paper=>{
    const item=el("li","demo-item");
    const actions=el("div","demo-intro-actions");
    actions.append(button("查看入选理由","outline",()=>detail(paper)));
    item.append(
      button(paper.title,"paper",()=>detail(paper)),
      actions,
      el("p",null,paper.reason||"本条示例暂未提供推荐理由。")
    );
    return item;
  });
  $("demoPapers").replaceChildren(...picks);
  if(!picks.length) $("demoPapers").append(
    el("li","demo-item",published?outcome.label:"本期没有推荐论文。"));
  $("demoOpenDaily").onclick=()=>openDaily(0);
  $("demoOpenReason").disabled=!latest.items.length;
  $("demoOpenReason").onclick=()=>{if(latest.items.length) detail(latest.items[0]);};

  if(published) $("hubTrendScope").textContent="比较相邻两个七日窗口，只统计公开日报的推荐记录。";
  const trend=trendComparison(batches,data.issues||[]);
  const terms=(trend?.terms||[]).filter(term=>term.current.count>0).slice(0,3);
  const counts=window=>window.days.filter(day=>day.status==="complete").length+"/"+window.days.length+" 天";
  $("demoTrendCoverage").textContent=trend
    ?"统计截至 "+trend.asOf+" UTC · 完整覆盖："+counts(trend.current)+"（本期），"+counts(trend.previous)+"（上期）"
    :"还没有可比较的日报。";
  $("demoTrends").replaceChildren(...terms.map(term=>{
    const item=el("li","demo-item");
    const count=side=>trendCountText(side.count,side.state,side.keywordState);
    item.append(
      el("strong",null,term.key),
      el("p",null,"本期 "+count(term.current)+" · 上期 "+count(term.previous))
    );
    if(!term.comparable) item.append(el("small",null,"覆盖或统计口径不足，暂不判断变化。"));
    else item.append(el("small",null,(term.dayEnded?"篇数变化 ":"快照篇数变化 ")+trendSigned(term.delta)));
    return item;
  }));
  if(!terms.length) $("demoTrends").append(el("li","demo-item","暂无可展示的本期关键词。"));
  $("demoOpenTrends").onclick=()=>{
    switchPage("graph");
    focusDemoHeading("trendTitle");
  };
  $("demoOpenGraph").onclick=()=>{
    switchPage("graph");
    focusDemoHeading("title");
  };

  const archive=$("demoArchive");
  $("demoArchiveCount").textContent="共 "+batches.length+" 份"+(published?"公开":"示例")+"日报，按 UTC 日期浏览。";
  batches.forEach((batch,index)=>{
    archive.add(new Option(batch.time.slice(0,10)+" · 推荐 "+batch.items.length+" 篇",String(index)));
  });
  $("demoOpenArchive").onclick=()=>openDaily(Number(archive.value));

  document.querySelector("footer span:last-child").textContent=published
    ?"公开快照 · 收藏只在当前浏览器":"虚构示例 · 不读取本机资料 · 收藏只在当前浏览器";
  if(published) {
    $("help").onclick=()=>modal("使用说明",
      el("h2",null,"公开科研日报"),
      el("p",null,"本页使用公开 arXiv 日报导出。热点只反映本库推荐；覆盖不足时保留观察值，不给出确定变化。"),
      el("p",null,"打开论文原文会前往 arXiv。收藏和笔记只在当前浏览器保存。"));
    return;
  }
  $("help").onclick=()=>modal(
    "使用说明",
    el("h2",null,"这是虚构示例"),
    el("p",null,"论文、作者、日期和推荐理由均为虚构。"),
    el("p",null,"单文件页面不联网，不读取本机报告、配置、数据库或密钥。"),
    el("p",null,"收藏、阅读状态和笔记只保存在当前浏览器和此文件位置。浏览器不允许本地存储时仍可浏览，但下次打开可能不会保留。")
  );
}
