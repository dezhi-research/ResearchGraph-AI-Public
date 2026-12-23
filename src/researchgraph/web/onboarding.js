"use strict";

const RG_DIRECTIONS = [
  {
    name:"AI for Climate and Energy",
    summary:"机器学习、气候科学、能源系统与碳排放的交叉方向。",
    keywords:["machine learning for climate","renewable energy forecasting","carbon emissions modeling"],
    recommended:10,
  },
  {
    name:"Computational Biology and Health",
    summary:"把计算方法用于基因组、医学影像与药物发现。",
    keywords:["single-cell genomics","medical image analysis","machine learning for drug discovery"],
    recommended:10,
  },
  {
    name:"Computational Social Science",
    summary:"用计算方法研究社会网络、信息传播与公共议题。",
    keywords:["computational social science","social network analysis","misinformation detection"],
    recommended:10,
  },
  {
    name:"Human-Centered Computing",
    summary:"关注人的体验：可访问性、学习技术与交互系统。",
    keywords:["human computer interaction","accessible computing","learning technologies"],
    recommended:10,
  },
  {
    name:"",
    summary:"完全自定义方向和英文检索词。",
    keywords:[],
    recommended:10,
    custom:true,
  },
];

let rgSample = null;
let rgSampleBusy = false;
let rgSampleRestore = null;
let rgSampleOpen = false;

function rgPublishedReportOutcome(batch,demo=false) {
  const count=Array.isArray(batch.items)?batch.items.length:0;
  if(demo) return {
    message:"这是虚构演示日报，推荐 "+count+" 篇。它只用于体验阅读和推荐理由，不是真实采集结果。",
    read:true,adjust:false,retry:false,settings:false,
  };
  if(batch.incomplete||batch.collection_status==="incomplete") return {
    message:"本次日报已生成，推荐 "+count+" 篇，但采集结果不完整，可能遗漏了论文；推荐 0 篇不能证明确实没有匹配论文。请先查看日报中的覆盖提示，再决定调整方向或稍后重新确认采集。",
    read:true,adjust:true,retry:true,settings:true,
  };
  if(batch.collection_status!=="complete") return {
    message:"本次日报已生成，推荐 "+count+" 篇，但采集完整性无法确认。请先读取日报中的提示，再决定是否调整方向或稍后重新确认采集。",
    read:true,adjust:true,retry:true,settings:true,
  };
  if(count===0) return {
    message:"本次日报已生成，推荐 0 篇。这表示这份已发布的日报没有推荐论文，不等于没有查询；可以打开日报查看完整性提示，或调整研究方向后再次确认采集。",
    read:true,adjust:true,retry:true,settings:true,
  };
  return {
    message:"本次日报已生成，推荐 "+count+" 篇。请查看推荐结果和完整性提示。",
    read:true,adjust:false,retry:false,settings:false,
  };
}

function rgSimpleEditable(research) {
  const topics=research?.topics||[];
  if(topics.length!==1) return false;
  const topic=topics[0];
  return !(topic.match_all||[]).length && Number(topic.weight)===1 && topic.role==="core";
}

function rgReadDirectionDraft(name,terms,count) {
  const seen=new Set(), keywords=[];
  for(const word of words(terms)) {
    const key=word.toLowerCase();
    if(!seen.has(key)) {seen.add(key);keywords.push(word);}
  }
  return {
    name:(typeof name==="string"?name:name.value).trim(),
    keywords,
    top_k:count.valueAsNumber,
  };
}

function rgDraftProblem(draft) {
  if(!draft.name) return {message:"请填写研究方向。",field:"name"};
  if(!draft.keywords.length)
    return {message:"请至少填写一个英文检索词，例如 machine learning for climate。",field:"terms"};
  if(draft.keywords.some(word=>
    word.length<2||word.length>80||!/^[A-Za-z0-9][A-Za-z0-9 ._+-]*$/.test(word)))
    return {message:"检索词请使用 2–80 个英文字符，每行一个。",field:"terms"};
  if(!Number.isInteger(draft.top_k)||draft.top_k<1||draft.top_k>100)
    return {message:"推荐篇数请填写 1–100 之间的整数。",field:"count"};
  return null;
}

function rgAdvancedProfileForDraft(draft,fresh,current,quickDefaults) {
  const base=JSON.parse(JSON.stringify(fresh?quickDefaults:current));
  if(!base.research) base.research={};
  if(fresh) {
    base.research.topics=[{
      name:draft.name,keywords:[...draft.keywords],weight:1,role:"core",match_all:[],
    }];
  } else {
    const topic=base.research.topics[0];
    topic.name=draft.name;
    topic.keywords=[...draft.keywords];
  }
  base.research.top_k=draft.top_k;
  return base;
}

function rgOpenDirectionSetup(returnDraft=null) {
  if (!live) return;
  if (data.busy) {
    notice("已有任务正在运行，请等它结束后再调整方向。");
    return;
  }
  const fresh=Boolean(data.firstRun);
  if(!fresh&&!rgSimpleEditable(data.profile.research)) {
    notice("当前已有多个研究方向或复杂筛选设置，已打开完整研究设置，以免简化表单覆盖它们。");
    preferences();
    return;
  }
  const saved=fresh
    ? {
        name:RG_DIRECTIONS[0].name,
        keywords:RG_DIRECTIONS[0].keywords,
        top_k:RG_DIRECTIONS[0].recommended,
      }
    : {
        name:data.profile.research.topics[0].name,
        keywords:data.profile.research.topics[0].keywords,
        top_k:data.profile.research.top_k,
      };
  const initial=returnDraft||saved;
  let selected=fresh&&!returnDraft?RG_DIRECTIONS[0]:null;
  const sheet = el("div", "onboarding-sheet");
  sheet.append(el("p", "hint",
    fresh
      ?"先选一个示例方向，再改成你的方向。普通模式只设置研究方向、英文检索词和推荐篇数；"+
        "分类、权重、回溯窗口、阈值和模型仍可在完整研究设置中调整。"
      :"正在编辑已保存的研究方向。普通模式只修改这里明确改动的字段；"+
        "分类、权重、回溯窗口、阈值和模型保持在高级设置中。"));
  const examples = el("div", "direction-examples");
  const name = inputField("研究方向", initial.name);
  name.input.maxLength = 120;
  const termLabel = el("label", "field");
  termLabel.append(el("span", null, "英文检索词（每行一个，也可用逗号分隔）"));
  const terms = el("textarea");
  terms.setAttribute("aria-label", "英文检索词");
  terms.placeholder = "例如：machine learning for climate\nrenewable energy forecasting";
  terms.value = initial.keywords.join("\n");
  termLabel.append(terms);
  const count = inputField("推荐篇数", initial.top_k, "number", 1, 100);
  count.input.max = String(
    data.profile.research?.max_results > 0
      ? Math.min(100, data.profile.research.max_results)
      : 100
  );
  count.input.step = "1";
  count.field.append(el("small", null, "先看少量论文，之后随时可以改。"));
  const status = el("p", "form-status");
  status.setAttribute("role", "status");
  const choose = (item) => {
    selected = item;
    name.input.value = item.name;
    terms.value = item.keywords.join("\n");
    if (!item.custom) count.input.value = item.recommended;
    for (const card of examples.querySelectorAll(".direction-choice"))
      card.setAttribute("aria-pressed", String(card.dataset.direction === item.name));
  };
  if(fresh) {
    RG_DIRECTIONS.forEach((item,index)=>{
      const card=button("","direction-choice");
      card.type="button";
      card.dataset.direction=item.name;
      card.setAttribute("aria-pressed",String(selected===item));
      card.append(
        el("strong",null,item.custom?"自定义方向":item.name),
        el("small",null,item.summary)
      );
      card.onclick=()=>choose(item);
      examples.append(card);
    });
  }
  const save = button("保存方向并查看采集确认", "primary", async () => {
    const draft=rgReadDirectionDraft(name.input,terms,count.input);
    const problem=rgDraftProblem(draft);
    const focus={name:name.input,terms,count:count.input};
    if(problem) {status.textContent=problem.message;focus[problem.field].focus();return;}
    save.disabled = true;
    status.textContent = "正在保存研究方向…";
    try {
      const reply = await api("simple_profile", {
        ticket:data.ticket,
        name:draft.name,
        keywords:draft.keywords,
        top_k:draft.top_k,
      });
      data.ticket = reply.ticket;
      data.profile = reply.profile;
      data.firstRun = false;
      $("dialog").close();
      $("welcome").hidden = true;
      $("workspace").hidden = false;
      $("settings").hidden = $("run").hidden = false;
      switchPage("all");
      workspace("研究方向已保存。还没有发送任何请求，请先核对下面的采集范围。");
      confirmRun();
    } catch (err) {
      status.textContent = err.message;
    } finally {
      save.disabled = false;
    }
  });
  const advanced = button("打开完整高级设置", "outline", () => {
    const draft=rgReadDirectionDraft(name.input,terms,count.input);
    const problem=rgDraftProblem(draft);
    const focus={name:name.input,terms,count:count.input};
    if(problem) {status.textContent=problem.message;focus[problem.field].focus();return;}
    const baseProfile=rgAdvancedProfileForDraft(
      draft,fresh,data.profile,data.quickDefaults
    );
    $("dialog").close();
    preferences({baseProfile,returnDraft:draft,continueToConfirm:true});
  });
  const foot = el("div", "sheet-foot");
  foot.append(status, advanced, save);
  if(fresh) sheet.append(examples);
  sheet.append(name.field, termLabel, count.field, foot);
  modal("设置我的研究方向", sheet);
  name.input.focus();
}

async function rgOpenSample() {
  if (!live || rgSampleBusy) return;
  rgSampleBusy = true;
  $("startSample").disabled = true;
  try {
    rgSample = await api("sample");
    rgShowSample(rgSample);
  } catch (err) {
    notice("无法载入虚构示例：" + err.message);
  } finally {
    rgSampleBusy = false;
    if ($("startSample")) $("startSample").disabled = data.busy;
  }
}

function rgShowSample(state) {
  if (!state.batches?.length) {
    notice("虚构示例暂时不可用，请返回后改用研究方向开始。");
    return;
  }
  rgSampleRestore = {
    heading:$("heading")?.hidden ?? document.querySelector(".heading").hidden,
    notice:$("notice").hidden,
  };
  rgSampleOpen = true;
  document.querySelector(".heading").hidden = true;
  for (const id of ["workspace","welcome","overview","historyStatus","library","daily","discover","graph","settings","run","latest"])
    $(id).hidden = true;
  document.querySelector("header nav").hidden = true;
  $("notice").hidden = true;
  $("theme").disabled = true;
  $("mode").textContent = "虚构示例 · 不写入";
  $("mode").classList.add("demo");
  const root = $("sampleView");
  root.hidden = false;
  root.replaceChildren();
  const sorted = [...state.batches].sort((a, b) => b.time.localeCompare(a.time));
  let batch = sorted[0];
  const top = el("div", "sample-top");
  const back = button("返回首次使用", "outline", rgCloseSample);
  back.prepend(icon("arrow"));
  back.style.flexDirection = "row-reverse";
  top.append(el("span", "tag", "虚构示例 · 与真实资料隔离"), back);
  const date = el("label", "field");
  date.append(el("span", null, "选择示例日报日期"));
  const edition = el("select");
  edition.setAttribute("aria-label", "选择虚构示例日报");
  for (const item of sorted)
    edition.add(new Option(item.time.slice(0, 10) + " · " + item.items.length + " 篇虚构论文", item.id));
  date.append(edition);
  root.append(
    top,
    el("h2", null, "虚构示例日报"),
    el("p", null,
      "全部论文、作者、日期和推荐理由都是虚构内容。这里不读取真实设置、笔记或业务数据，也不会保存笔记、收藏或模型操作。"),
    date
  );
  const grid = el("div", "sample-grid");
  const list = el("div");
  const listHeading = el("h3", null, "这一天的示例推荐");
  const cards = el("div", "sample-list");
  list.append(listHeading, cards);
  const reason = el("section", "sample-reason");
  reason.setAttribute("aria-live", "polite");
  grid.append(list, reason);
  root.append(grid);
  const graph = el("section", "sample-graph");
  root.append(graph);
  const renderReason = (paper) => {
    reason.replaceChildren();
    const title = el("h3", null, paper.title);
    title.tabIndex = -1;
    const list = el("dl");
    list.append(
      el("dt", null, "推荐得分"), el("dd", null, Number(paper.score).toFixed(2)),
      el("dt", null, "示例日期"), el("dd", null, batch.time.slice(0, 10)),
      el("dt", null, "研究主题"), el("dd", null, paper.topics.join("、")),
      el("dt", null, "推荐理由"), el("dd", null, paper.reason),
      el("dt", null, "阅读提示"), el("dd", null, paper.relevance)
    );
    const keywords = el("div", "sample-keywords");
    for (const word of paper.keywords || []) keywords.append(el("span", "tag", word));
    reason.append(title, list, keywords, el("p", null, paper.abstract || ""));
    title.focus();
  };
  const renderBatch = () => {
    listHeading.textContent = batch.time.slice(0, 10) + " · 示例推荐 " + batch.items.length + " 篇";
    cards.replaceChildren();
    if (!batch.items.length) {
      cards.append(el("p", "sample-empty", "这份示例日报没有推荐论文。可以切换日期查看其他虚构示例。"));
      reason.replaceChildren(el("p", null, "这份示例日报没有可解释的推荐论文。"));
    } else {
      for (const paper of batch.items) {
        const card = el("article", "sample-paper");
        card.append(
          el("strong", null, paper.title),
          el("small", null, paper.authors.join(", ") + " · 得分 " + Number(paper.score).toFixed(2)),
          el("small", null, paper.reason)
        );
        const show = button("查看推荐理由", "outline", () => renderReason(paper));
        show.setAttribute("aria-label", "查看推荐理由：" + paper.title);
        card.append(show);
        cards.append(card);
      }
      renderReason(batch.items[0]);
    }
    graph.replaceChildren();
    graph.append(
      el("h3", null, "探索示例研究图谱"),
      el("p", null,
        "下面只根据这份虚构日报里的共享关键词与主题，列出论文之间的示例关联。它不是引用关系，也不代表真实学术界的热度。")
    );
    const graphList = el("ul");
    for (const paper of batch.items.slice(0, 8)) {
      const related = batch.items
        .filter(other => other !== paper)
        .map(other => {
          const shared = [...new Set((paper.keywords || []).filter(word => (other.keywords || []).includes(word)))]
            .concat((paper.topics || []).filter(topic => (other.topics || []).includes(topic)));
          return {other, shared};
        })
        .filter(item => item.shared.length)
        .slice(0, 3);
      const item = el("li");
      item.append(el("strong", null, paper.title));
      item.append(el("span", null,
        related.length ? " → " + related.map(value => value.other.title + "（" + value.shared.join("、") + "）").join("；")
          : " · 这份示例中没有共享关键词的直接关联"));
      graphList.append(item);
    }
    graph.append(graphList);
  };
  edition.onchange = () => {
    batch = sorted[edition.selectedIndex];
    renderBatch();
  };
  renderBatch();
  back.focus();
}

function rgCloseSample() {
  if (!rgSampleOpen) return;
  rgSampleOpen = false;
  const root = $("sampleView");
  root.hidden = true;
  root.replaceChildren();
  document.querySelector(".heading").hidden = false;
  document.querySelector("header nav").hidden = false;
  $("notice").hidden = rgSampleRestore?.notice ?? true;
  $("theme").disabled = false;
  $("mode").textContent = data.demo ? "虚构演示" : "本地工作台";
  $("mode").classList.toggle("demo", Boolean(data.demo));
  $("settings").hidden = data.firstRun;
  $("run").hidden = data.firstRun;
  if (data.firstRun) {
    $("workspace").hidden = true;
  } else {
    $("settings").hidden = $("run").hidden = false;
    workspace("");
  }
  render();
  if (data.firstRun && $("startSample")) $("startSample").focus();
  else if ($("settings")) $("settings").focus();
}
