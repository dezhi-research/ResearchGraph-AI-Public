"use strict";

let session="";
async function api(op, values={}) {
  let response;
  try {
    response=await fetch("/api",{
      method:"POST", mode:"same-origin", credentials:"omit", cache:"no-store", redirect:"error",
      headers:{"Content-Type":"application/json","X-Session":session},
      body:JSON.stringify({op,...values})
    });
  } catch {
    const error=Error("工作台连接已中断，请刷新页面后确认任务状态。");
    error.code="connection";
    throw error;
  }
  const result=await response.json();
  if(!response.ok) {
    const error=Error(result.error||"操作未完成，请刷新后再试。");
    error.code=result.code||"unknown";
    throw error;
  }
  return result;
}

async function connectStudio() {
  const hash=location.hash.slice(1);
  if(hash) history.replaceState(null,"","/");
  try {
    session=hash||sessionStorage.getItem("rg.session");
    if(hash) sessionStorage.setItem("rg.session",hash);
  } catch {session=hash;}
  if(!session) throw Error();
  return api("state");
}

const progressLabels={unread:"未读",reading:"在读",read:"已读"};
const localReading=new Map();
function readingEntry(id) {
  if(!localReading.has(id)) {
    let entry;
    if(live) entry=data.reading[id];
    else {
      try {entry=JSON.parse(localStorage.getItem(storageKey+".note."+id));}
      catch {storageError();}
    }
    localReading.set(id,{status:"unread",note:"",saved:false,...entry});
  }
  return localReading.get(id);
}
function matchesProgress(p,value) {
  if(!value) return true;
  const entry=readingEntry(p.paper_id);
  return value==="notes"?Boolean(entry.note.trim()):entry.status===value;
}
async function storeReading(id, patch) {
  const value={...readingEntry(id),...patch};
  if(live) await api("reading",{id,value});
  else {
    try { localStorage.setItem(storageKey+".note."+id,JSON.stringify(value)); }
    catch { throw Error("浏览器不允许本地保存，请复制笔记后再关闭。"); }
  }
  localReading.set(id,value);
}
function readingEditor(p) {
  const entry=readingEntry(p.paper_id);
  const box=el("section","reading-box");
  const row=el("div","spread"), status=el("select"), note=el("textarea");
  status.setAttribute("aria-label","设置阅读状态");
  for(const [value,label] of Object.entries(progressLabels)) status.add(new Option(label,value));
  status.value=entry.status;
  note.value=entry.note;
  note.maxLength=8000;
  note.placeholder="记录方法、局限或下一步想法…";
  note.setAttribute("aria-label","个人笔记");
  const msg=el("small","",live?"仅保存在本机":"保存在当前浏览器");
  msg.setAttribute("role","status");
  const saveNote=button("保存笔记","outline",async()=>{
    saveNote.disabled=true;
    try {
      await storeReading(p.paper_id,{status:status.value,note:note.value});
      msg.textContent="已保存阅读进度和笔记";
      render();
    } catch(err) {msg.textContent=err.message;}
    finally {saveNote.disabled=false;}
  });
  const foot=el("div","spread");
  row.append(el("strong",null,"阅读与笔记"),status);
  foot.append(msg,saveNote);
  box.append(row,note,foot);
  return box;
}

function inputField(label,value,type="text",min=0,max=10000) {
  const field=el("label","field"), input=el("input");
  input.type=type;
  input.value=value;
  if(type==="number") {input.min=min;input.max=max;}
  field.append(el("span",null,label),input);
  return {field,input};
}
function choice(label,value,options) {
  const field=el("label","field"), input=el("select");
  for(const [key,text] of options) input.add(new Option(text,key));
  input.value=value;
  field.append(el("span",null,label),input);
  return {field,input};
}
function words(input) {
  return input.value.split(/[,，\n]+/).map(s=>s.trim()).filter(Boolean);
}
function preferences(options={}) {
  const pref=options?.baseProfile||data.profile, r=pref.research;
  const returnDraft=options?.returnDraft||null;
  const continueToConfirm=Boolean(options?.continueToConfirm);
  const editor=el("div","settings-sheet"), cards=el("div","topic-cards");
  const list=new Map();
  function addTopic(t={name:"",keywords:[],weight:1,role:"core",match_all:[]}) {
    const card=el("div","topic-edit");
    const name=inputField("方向名称",t.name), role=choice("类型",t.role,[["core","核心"],["auxiliary","辅助"]]);
    const weight=inputField("权重",t.weight,"number",0.01,100);
    weight.input.step="any";
    const terms=el("textarea");
    terms.placeholder="每行一个关键词，也可用逗号分隔";
    terms.setAttribute("aria-label","方向关键词");
    terms.value=t.keywords.join("\n");
    const remove=button("移除此方向","remove",()=>{card.remove();list.delete(card);});
    const group=el("div","form-grid");
    group.append(name.field,role.field,weight.field);
    card.append(group,el("small",null,"关键词"),terms,remove);
    list.set(card,()=>({...t,name:name.input.value,role:role.input.value,
      weight:weight.input.valueAsNumber, keywords:words(terms)}));
    cards.append(card);
  }
  r.topics.forEach(addTopic);
  const categories=inputField("arXiv 分类（逗号分隔）",r.categories.join(", "));
  const days=inputField("回溯天数",r.lookback_days,"number",1,3650);
  const max=inputField("采集上限",r.max_results,"number",1,10000);
  const top=inputField("推荐篇数",r.top_k,"number",1,10000);
  const threshold=inputField("最低得分",r.min_score,"number");
  threshold.input.step="any";
  const core=choice("必须命中核心方向",String(r.require_core),[["true","是"],["false","否"]]);
  const language=choice("日报语言",pref.language,[["zh-CN","简体中文"],["en","English"]]);
  const model=choice("服务商及模型",pref.model,Object.entries(data.models).map(([id,m])=>[id,m.provider+" · "+id]));
  const limit=inputField("AI 分析上限（篇）",pref.papers,"number",1,5);
  const hint=el("p","hint");
  model.input.onchange=()=>{
    const m=data.models[model.input.value];
    hint.textContent=demo?"演示模式不会读取密钥或发出请求。":
      (m.ready?"已检测到 ":"启动前请在本机设置 ")+m.env+"。密钥只从进程环境读取，普通日报不调用模型。";
  };
  model.input.onchange();
  const grid=el("div","form-grid"),models=el("div","form-grid model-grid");
  grid.append(days.field,max.field,top.field,threshold.field,core.field,language.field);
  models.append(model.field,limit.field);
  const result=el("p","form-status");
  result.setAttribute("role","status");
  const submit=button("保存研究设置","primary",async()=>{
    const value={research:{topics:[...list.values()].map(fn=>fn()),categories:words(categories.input),
      lookback_days:days.input.valueAsNumber,max_results:max.input.valueAsNumber,
      top_k:top.input.valueAsNumber,min_score:threshold.input.valueAsNumber,
      require_core:core.input.value==="true"},model:model.input.value,language:language.input.value,
      papers:limit.input.valueAsNumber};
    const topics=value.research.topics;
    if(!topics.length||topics.some(t=>!t.name.trim()||!t.keywords.length||!(t.weight>0))) {
      result.textContent="请为每个方向填写名称、关键词和正权重。";return;
    }
    if(value.research.top_k>value.research.max_results) {
      result.textContent="推荐篇数不能超过采集上限。";return;
    }
    if(value.research.require_core&&!topics.some(t=>t.role==="core")) {
      result.textContent="请至少设置一个核心方向。";return;
    }
    submit.disabled=true;
    try {
      const reply=await api("profile",{value,ticket:data.ticket});
      data.ticket=reply.ticket;
      data.profile=reply.profile||value;
      data.firstRun=false;
      if(page==="discover") renderDiscovery();
      $("dialog").close();
      $("settings").hidden=$("run").hidden=false;
      workspace(continueToConfirm
        ?"研究方向已保存。还没有发送任何请求，请先核对下面的采集范围。"
        :"研究设置已保存，下一次采集生效。");
      render();
      if(continueToConfirm) confirmRun();
    } catch(err) {result.textContent=err.message;}
    finally {submit.disabled=false;}
  });
  const foot=el("div","sheet-foot");
  function backToDraft() {
    $("dialog").close();
    rgOpenDirectionSetup(returnDraft);
  }
  if(returnDraft) foot.append(button("取消，返回简化设置","outline",backToDraft));
  foot.append(result,submit);
  if(returnDraft) editor.append(el("p","hint",
    "这里是从上一步带入的草稿，尚未保存。可以补齐高级设置；取消会回到原草稿，不会改动设置或发出请求。"));
  editor.append(el("p","hint","设置仅用于本地工作台，不改写 YAML。所有论文和笔记继续保留。"),
    el("h3",null,"研究方向"),cards,button("＋ 新增方向","outline",()=>addTopic()),
    el("h3",null,"检索与排序"),categories.field,grid,el("h3",null,"可选模型"),models,hint,foot);
  modal("研究设置",editor);
  if(returnDraft) {
    $("close").onclick=backToDraft;
    $("dialog").oncancel=event=>{
      event.preventDefault();
      backToDraft();
    };
  }
}
function workspace(message="") {
  const banner=$("workspace");
  const r=data.profile.research;
  banner.hidden=false;
  const preview=el("div","profile-preview");
  preview.append(icon("layers"),el("span",null,r.topics.map(t=>t.name).join(" · ")));
  banner.replaceChildren(preview,el("span",null,"近 "+r.lookback_days+" 天 · 最多推荐 "+r.top_k+" 篇"));
  if(message) {
    const info=el("div","feedback",message);
    info.setAttribute("role","status");
    banner.append(info);
  }
}
function confirmRun() {
  const pref=data.profile, r=pref.research, m=data.models[pref.model];
  const box=el("div","run-options");
  box.append(el("h2",null,"采集 arXiv 并生成日报"),
    el("p",null,"将向 arXiv 发送以下关键词、分类和时间窗口。每次执行会创建新批次。"),
    el("p","query-summary",r.topics.map(t=>t.keywords.join(" · ")).join(" / ")),
    el("p",null,(r.categories.join(", ")||"全部分类")+" · 近 "+r.lookback_days+" 天 · 上限 "+r.max_results+" 篇"));
  const confirm=el("input");
  confirm.type="checkbox";
  confirm.disabled=!m.ready||demo;
  const modelLine=el("label","opt-in");
  modelLine.append(confirm,el("strong",null,"同时生成 AI 分析 · "+pref.model));
  const hint=el("p","hint","另向 "+m.provider+" 官方接口发送标题、摘要、研究兴趣和语言。最多 "+pref.papers+
    " 篇，每篇输入预算 8,192、输出上限 1,500 tokens，不自动重试。可能产生费用。");
  const aiState=el("p","feedback");
  aiState.setAttribute("role","status");
  const showAi=()=>{
    aiState.textContent=confirm.checked
      ?"AI 分析：已选择开启。只有继续确认后，才会向 "+m.provider+" 发送标题、摘要、研究兴趣和语言。"
      :"AI 分析：关闭。本次只向 arXiv 发送检索请求，不调用模型。";
  };
  showAi();
  const go=button("确认联网，生成普通日报","primary",async()=>{
    const ai=confirm.checked;
    const firstBatch=!batches.length;
    $("dialog").close();
    $("settings").disabled=$("run").disabled=true;
    workspace("正在采集与生成日报… 请勿重复提交。");
    try {
      const response=await api("run",{ticket:data.ticket,confirm:ai?"arxiv+model":"arxiv"});
      try {
        sessionStorage.setItem("rg.latest",response.id);
        sessionStorage.setItem("rg.latestFirst",firstBatch?"1":"0");
      } catch {}
      location.reload();
    } catch(err) {
      workspace(err.message+" 请刷新查看任务状态，再决定是否重试。");
      const actions=el("div","recovery-actions");
      actions.append(button("刷新查看状态","primary",()=>location.reload()));
      $("workspace").append(actions);
    }
  });
  confirm.onchange=()=>{
    showAi();
    go.textContent=confirm.checked?"确认发送并生成 AI 日报（可能付费）":"确认联网，生成普通日报";
  };
  go.disabled=demo;
  box.append(modelLine,hint,aiState);
  if(!m.ready) box.append(el("p","feedback",demo?"演示模式禁用联网采集和模型调用。":"未检测到 "+m.env+"，仍可生成普通日报。"));
  box.append(go);
  modal("本次运行确认",box);
}
function initDesk() {
  const theme=$("theme");
  function apply(on) {
    document.documentElement.classList.toggle("dark",on);
    theme.replaceChildren(icon(on?"sun":"moon",20));
    theme.title=on?"切换为浅色模式":"切换为深色模式";
    theme.setAttribute("aria-label",theme.title);
  }
  let dark=Boolean(data.dark);
  if(!live) {try {dark=localStorage.getItem(storageKey+".dark")==="1";} catch {}}
  apply(dark);
  theme.onclick=async()=>{
    const next=!document.documentElement.classList.contains("dark");
    apply(next);
    try {
      if(live) await api("theme",{dark:next});
      else localStorage.setItem(storageKey+".dark",next?"1":"0");
    } catch {notice("本次主题更改未能保存。");}
  };
  if(!live) return;
  document.querySelector("footer span:last-child").textContent=demo?"演示工作台 · 仅使用虚构数据":"本地工作台 · 仅确认后联网";
  $("settings").onclick=()=>preferences();
  $("startProfile").onclick=()=>rgOpenDirectionSetup();
  $("startSample").onclick=rgOpenSample;
  $("startProfile").disabled=data.busy;
  $("startSample").disabled=data.busy;
  $("run").onclick=confirmRun;
  $("settings").hidden=$("run").hidden=Boolean(data.firstRun);
  $("settings").disabled=$("run").disabled=data.busy;
  if(data.firstRun) $("workspace").hidden=true;
  else workspace(data.busy?"有任务正在运行，稍后刷新查看。":demo?"演示工作台 · 仅使用虚构论文，联网采集已关闭。":"");
  try {
    const id=sessionStorage.getItem("rg.latest");
    const latest=id?batches.find(b=>b.id===id):null;
    if(latest) {
      const first=sessionStorage.getItem("rg.latestFirst")==="1";
      sessionStorage.removeItem("rg.latest");
      sessionStorage.removeItem("rg.latestFirst");
      $("edition").value=id;
      const outcome=rgPublishedReportOutcome(latest,Boolean(data.demo));
      workspace(outcome.message);
      const actions=el("div","recovery-actions");
      if(outcome.read) actions.append(
        button(first?"阅读第一份日报":"查看本次日报","primary",()=>{
          $("edition").value=id;
          switchPage("daily");
        })
      );
      if(outcome.adjust) actions.append(button("调整研究方向","outline",()=>rgOpenDirectionSetup()));
      if(outcome.retry) actions.append(button("重新查看确认","outline",confirmRun));
      if(outcome.settings) actions.append(button("打开完整研究设置","outline",()=>preferences()));
      $("workspace").append(actions);
    }
  } catch {}
}
