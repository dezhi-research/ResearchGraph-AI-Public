// Offline checks for the first-touch demo and guided direction choices.
const assert=require("node:assert/strict");
const vm=require("node:vm");
const fs=require("node:fs");
const path=require("node:path");
const web=path.join(__dirname,"../src/researchgraph/web");
const onboarding=fs.readFileSync(path.join(web,"onboarding.js"),"utf8");
const demoIntro=fs.readFileSync(path.join(web,"demo-intro.js"),"utf8");
const studio=fs.readFileSync(path.join(web,"studio.js"),"utf8");
const css=fs.readFileSync(path.join(web,"studio.css"),"utf8");
const html=fs.readFileSync(path.join(web,"index.html"),"utf8");

for (const [name, source] of [["onboarding.js",onboarding],["demo-intro.js",demoIntro],["studio.js",studio]]) {
  new vm.Script(source,{filename:name});
  assert.doesNotMatch(source,/innerHTML|insertAdjacentHTML|document\.write|eval\(/);
}
const ctx=vm.createContext({});
vm.runInContext(onboarding,ctx);
const directions=JSON.parse(vm.runInContext("JSON.stringify(RG_DIRECTIONS)",ctx));
assert.equal(directions.length,5);
assert.equal(directions.filter(item=>item.custom).length,1);
assert.ok(directions.slice(0,4).every(item=>item.name&&item.keywords.length>=3));
const examples=JSON.stringify(directions);
assert.ok(!examples.includes("dynamic graph link prediction"));
assert.ok(!examples.includes("cs.LG"));
assert.ok(examples.includes("Climate")&&examples.includes("Biology"));
assert.ok(!onboarding.includes("localStorage")&&!onboarding.includes("sessionStorage"));
assert.ok(!onboarding.includes("fetch("));
assert.ok(onboarding.includes("api(\"sample\")")&&onboarding.includes("simple_profile"));
assert.ok(onboarding.includes("返回首次使用")&&onboarding.includes("查看推荐理由"));
assert.ok(onboarding.includes("打开完整高级设置"));
assert.ok(onboarding.includes("title.focus()")&&onboarding.includes("back.focus()"));
assert.ok(onboarding.includes("保存方向并查看采集确认"));
assert.ok(!/onclick=/.test(html)&&!html.includes("<div onclick"));
assert.ok(html.includes("查看今日示例日报")&&html.includes("查看推荐理由")&&html.includes("探索研究图谱"));
assert.ok(html.includes("无需模型或密钥")&&html.includes("当前浏览器"));
assert.ok(css.includes("@media(max-width:760px)")&&css.includes(".direction-choice"));
assert.ok(css.includes(".sample-grid")&&css.includes(".demo-intro-actions"));
assert.ok(studio.includes("AI 分析：关闭")&&studio.includes("阅读第一份日报"));
assert.ok(studio.includes("刷新查看状态")&&studio.includes("error.code"));
assert.ok(demoIntro.includes("setupDemoIntro")&&demoIntro.includes("demoIntroDate"));
assert.ok(demoIntro.includes("当前浏览器")&&demoIntro.includes("不联网"));

const outcome=vm.runInContext(
  "(batch,demo=false)=>rgPublishedReportOutcome(batch,demo)",ctx
);
const zero=outcome({items:[],incomplete:false,collection_status:"complete"});
assert.ok(zero.message.includes("已生成")&&zero.message.includes("推荐 0 篇"));
assert.ok(!zero.message.includes("没有调用模型")&&!zero.message.includes("没有发布"));
assert.equal(zero.read,true);assert.equal(zero.adjust,true);assert.equal(zero.retry,true);
const partial=outcome({items:[],incomplete:true,collection_status:"incomplete"});
assert.ok(partial.message.includes("不完整")&&partial.message.includes("不能证明确实没有匹配"));
assert.notEqual(partial.message,zero.message);
const unknown=outcome({items:[],incomplete:false,collection_status:"unknown"});
assert.ok(unknown.message.includes("完整性无法确认"));
assert.notEqual(unknown.message,partial.message);
const positive=outcome({items:[{paper_id:"demo"}],incomplete:false,collection_status:"complete"});
assert.ok(positive.message.includes("推荐 1 篇"));
assert.equal(positive.adjust,false);assert.equal(positive.retry,false);
const demoOutcome=outcome({items:[],incomplete:false,collection_status:"complete"},true);
assert.ok(demoOutcome.message.includes("虚构演示日报"));
console.log("Stage 13.1 onboarding, examples, responsive and keyboard hooks passed.");

// Exercise the onboarding state transitions with a tiny DOM, without a browser or network.
class MockElement {
  constructor(tag,cls="",text="") {
    this.tagName=tag;this.className=cls;this.textContent=text;this.children=[];this.dataset={};
    this.style={};this.hidden=false;this.disabled=false;
    this.classList={add(){},toggle(){},remove(){}};
  }
  get valueAsNumber(){return Number(this.value);}
  append(...nodes){for(const node of nodes) if(node!==undefined&&node!==null) this.children.push(node);}
  replaceChildren(...nodes){this.children=[];this.append(...nodes);}
  prepend(...nodes){this.children.unshift(...nodes.filter(node=>node!==undefined&&node!==null));}
  setAttribute(name,value){this[name]=value;}
  focus(){this.focused=true;}
  add(option){this.children.push(option);this.length=this.children.length;}
  querySelectorAll(selector){
    const match=selector.slice(1),found=[];
    const walk=node=>{
      if(node&&node.className===match) found.push(node);
      for(const child of node?.children||[]) if(child&&typeof child==="object") walk(child);
    };
    walk(this);return found;
  }
}
class MockOption {
  constructor(text,value){this.text=text;this.value=value;}
}
function walk(node,found=[]) {
  if(node&&typeof node==="object") {
    found.push(node);
    for(const child of node.children||[]) if(child&&typeof child==="object") walk(child,found);
  }
  return found;
}
function onboardingContext(api) {
  const ids=new Map();
  const notices=[];
  const get=id=>{if(!ids.has(id)) ids.set(id,new MockElement("div"));return ids.get(id);};
  get("dialog").close=()=>{};
  const heading=new MockElement("div","heading"),nav=new MockElement("nav");
  const ctx=vm.createContext({
    console,Option:MockOption,
    data:{
      firstRun:true,busy:false,demo:false,ticket:"ticket",
      profile:{research:{topics:[],max_results:100}},
      quickDefaults:{research:{topics:[],categories:[],lookback_days:7,max_results:100,
        top_k:20,min_score:0,require_core:false},model:"deepseek-flash",language:"zh-CN",papers:1},
    },
    live:true,batches:[],el:(...args)=>new MockElement(...args),
    button:(text,cls,onclick)=>{const node=new MockElement("button",cls,text);node.onclick=onclick;return node;},
    icon:()=>new MockElement("i"),$:get,api,notice:message=>{notices.push(message);},
    inputField:(label,value,type="text")=>{
      const field=new MockElement("label","field"),input=new MockElement("input");
      input.value=String(value);input.type=type;
      Object.defineProperty(input,"valueAsNumber",{get(){return Number(this.value);}});
      field.append(new MockElement("span","",label),input);
      return {field,input};
    },
    words:input=>input.value.split(/[,，\n]+/).map(word=>word.trim()).filter(Boolean),
    modal:()=>{},confirmRun(){},switchPage(){},workspace(){},preferences(){},detail(){},
    render(){},document:{title:"",querySelector:selector=>selector===".heading"?heading:nav},
  });
  vm.runInContext(onboarding,ctx);
  return {ctx,$:get,heading,nav,notices};
}

// Guided path: a template can be edited and saved, then only the existing confirmation opens.
const saveCalls=[];let confirmed=0;
const flow=onboardingContext(async (op,value)=>{
  saveCalls.push([op,value]);
  return {ticket:"next",firstRun:false,profile:{research:{topics:[{name:value.name,keywords:value.keywords}]}}};
});
let modalRoot=null;
flow.ctx.modal=(title,...children)=>{modalRoot=children;};
flow.ctx.confirmRun=()=>{confirmed++;};
vm.runInContext("rgOpenDirectionSetup()",flow.ctx);
const directionNodes=walk(modalRoot[0]);
const cards=directionNodes.filter(node=>node.className==="direction-choice");
assert.equal(cards.length,5);
cards[1].onclick();
const saveButton=directionNodes.find(node=>node.textContent==="保存方向并查看采集确认");
assert.ok(saveButton);
Promise.resolve(saveButton.onclick()).then(()=>{
  assert.equal(saveCalls.length,1);
  assert.equal(saveCalls[0][0],"simple_profile");
  assert.deepEqual(JSON.parse(JSON.stringify(saveCalls[0][1].keywords)),[
    "single-cell genomics","medical image analysis","machine learning for drug discovery",
  ]);
  assert.equal(saveCalls[0][1].top_k,10);
  assert.equal(confirmed,1);
  assert.equal(flow.ctx.data.firstRun,false);
  assert.equal(flow.$("settings").hidden,false);

  // Re-editing loads the saved single direction, never the climate starter.
  flow.ctx.data.profile={research:{
    topics:[{name:"Acoustics",keywords:["audio analysis"],weight:1,role:"core",match_all:[]}],
    categories:["cs.SD"],lookback_days:12,max_results:25,top_k:4,min_score:2.25,require_core:false,
  },model:"deepseek-flash",language:"zh-CN",papers:1};
  modalRoot=null;
  vm.runInContext("rgOpenDirectionSetup()",flow.ctx);
  let editNodes=walk(modalRoot[0]);
  assert.equal(editNodes.filter(node=>node.className==="direction-choice").length,0);
  assert.equal(editNodes.find(node=>node.tagName==="input"&&node.type!=="number").value,"Acoustics");
  assert.equal(editNodes.find(node=>node.tagName==="textarea").value,"audio analysis");
  assert.equal(editNodes.find(node=>node.tagName==="input"&&node.type==="number").value,"4");
  let editAdvanced=null;
  flow.ctx.preferences=options=>{editAdvanced=options;};
  const editTicket=flow.ctx.data.ticket;
  editNodes.find(node=>node.textContent==="打开完整高级设置").onclick();
  assert.ok(editAdvanced);
  assert.equal(editAdvanced.baseProfile.research.categories[0],"cs.SD");
  assert.equal(editAdvanced.baseProfile.research.lookback_days,12);
  assert.equal(editAdvanced.baseProfile.research.max_results,25);
  assert.equal(editAdvanced.baseProfile.research.top_k,4);
  assert.equal(editAdvanced.baseProfile.research.min_score,2.25);
  assert.deepEqual(JSON.parse(JSON.stringify(editAdvanced.returnDraft)),{
    name:"Acoustics",keywords:["audio analysis"],top_k:4,
  });
  assert.equal(flow.ctx.data.ticket,editTicket);
  assert.equal(saveCalls.length,1);

  // Multi-topic or match_all configurations go straight to full advanced settings.
  let routePrefs=0;
  flow.ctx.preferences=()=>{routePrefs++;};
  flow.ctx.data.profile.research.topics.push({
    name:"Robotics",keywords:["mobile robot"],weight:2,role:"auxiliary",match_all:[],
  });
  modalRoot=null;
  const ticketBeforeRoute=flow.ctx.data.ticket;
  vm.runInContext("rgOpenDirectionSetup()",flow.ctx);
  assert.equal(routePrefs,1);
  assert.equal(modalRoot,null);
  assert.equal(flow.ctx.data.ticket,ticketBeforeRoute);
  assert.ok(flow.notices.some(message=>message.includes("完整研究设置")));

  // The simple-form draft goes to advanced settings without saving or rotating ticket.
  let advancedModal=null,advancedOptions=null,customCalls=0;
  const advanced=onboardingContext(async()=>{customCalls++;throw Error("must not save");});
  advanced.ctx.modal=(title,...children)=>{advancedModal=children;};
  advanced.ctx.preferences=options=>{advancedOptions=options;};
  vm.runInContext("rgOpenDirectionSetup()",advanced.ctx);
  let advancedNodes=walk(advancedModal[0]);
  advancedNodes.find(node=>node.className==="direction-choice"&&node.dataset.direction==="").onclick();
  const nameInput=advancedNodes.find(node=>node.tagName==="input"&&node.type!=="number");
  const termInput=advancedNodes.find(node=>node.tagName==="textarea");
  const countInput=advancedNodes.find(node=>node.tagName==="input"&&node.type==="number");
  nameInput.value="Acoustics";termInput.value="";countInput.value="4";
  const advancedButton=advancedNodes.find(node=>node.textContent==="打开完整高级设置");
  advancedButton.onclick();
  assert.ok(advancedNodes.find(node=>node.className==="form-status").textContent.includes("至少填写"));
  assert.equal(nameInput.value,"Acoustics");
  assert.equal(termInput.value,"");
  assert.equal(advancedOptions,null);
  termInput.value="audio analysis";
  advancedButton.onclick();
  assert.ok(advancedOptions);
  assert.deepEqual(JSON.parse(JSON.stringify(advancedOptions.returnDraft)),{
    name:"Acoustics",keywords:["audio analysis"],top_k:4,
  });
  assert.deepEqual(JSON.parse(JSON.stringify(advancedOptions.baseProfile.research.topics)),[{
    name:"Acoustics",keywords:["audio analysis"],weight:1,role:"core",match_all:[],
  }]);
  assert.deepEqual(JSON.parse(JSON.stringify(advancedOptions.baseProfile.research.categories)),[]);
  assert.equal(advancedOptions.baseProfile.research.lookback_days,7);
  assert.equal(advancedOptions.baseProfile.research.max_results,100);
  assert.equal(advancedOptions.baseProfile.research.min_score,0);
  assert.equal(advancedOptions.baseProfile.research.require_core,false);
  assert.equal(advancedOptions.baseProfile.research.top_k,4);
  assert.equal(advancedOptions.baseProfile.model,"deepseek-flash");
  assert.equal(advancedOptions.continueToConfirm,true);
  assert.equal(advanced.ctx.data.ticket,"ticket");
  assert.equal(advanced.ctx.data.firstRun,true);
  assert.equal(customCalls,0);

  // Sample path: read-only data, isolated navigation, and a working return control.
  const sampleCalls=[];let rendered=0;
  const sample=onboardingContext(async op=>{
    sampleCalls.push(op);
    return {demo:true,batches:[
      {id:"b1",time:"2026-06-12T09:00:00+00:00",items:[{
        paper_id:"demo-1",title:"Demo paper",authors:["A","B"],score:12.3,reason:"示例理由",
        relevance:"虚构",keywords:["topic"],topics:["Topic"],abstract:"虚构摘要",
      }]},
      {id:"b2",time:"2026-06-11T09:00:00+00:00",items:[]},
    ]};
  });
  sample.ctx.render=()=>{rendered++;};
  return vm.runInContext("rgOpenSample()",sample.ctx).then(()=>{
    assert.deepEqual(sampleCalls,["sample"]);
    assert.equal(vm.runInContext("rgSampleOpen",sample.ctx),true);
    assert.equal(sample.nav.hidden,true);
    assert.equal(sample.$("settings").hidden,true);
    const sampleNodes=walk(sample.$("sampleView"));
    assert.ok(sampleNodes.some(node=>node.textContent==="示例理由"));
    const back=sampleNodes.find(node=>node.textContent==="返回首次使用");
    assert.ok(back);
    back.onclick();
    assert.equal(vm.runInContext("rgSampleOpen",sample.ctx),false);
    assert.equal(rendered,1);
    assert.deepEqual(sampleCalls,["sample"]);
    console.log("Stage 13.1 guided setup and isolated sample interaction passed.");
  });
}).catch(error=>{console.error(error);process.exit(1);});

function studioPreferenceContext() {
  const ids=new Map(),modals=[],apiCalls=[],renders=[];
  const get=id=>{if(!ids.has(id)) ids.set(id,new MockElement("div"));return ids.get(id);};
  get("dialog").close=()=>{};
  const draftProfile={
    research:{
      topics:[{name:"Acoustics",keywords:["audio analysis"],weight:1,role:"core",match_all:[]}],
      categories:[],lookback_days:7,max_results:100,top_k:4,min_score:0,require_core:false,
    },
    model:"deepseek-flash",language:"zh-CN",papers:1,
  };
  const ctx=vm.createContext({
    console,Option:MockOption,data:{
      firstRun:true,busy:false,demo:false,ticket:"ticket",profile:JSON.parse(JSON.stringify(draftProfile)),
      models:{"deepseek-flash":{provider:"deepseek",env:"TEST_KEY",ready:false}},
    },
    live:true,demo:false,page:"all",batches:[],el:(...args)=>new MockElement(...args),
    button:(text,cls,onclick)=>{const node=new MockElement("button",cls,text);node.onclick=onclick;return node;},
    icon:()=>new MockElement("i"),$:get,
    modal:(title,...children)=>{modals.push({title,children});},
    render:()=>{renders.push("render");},renderDiscovery:()=>{},
  });
  vm.runInContext(onboarding,ctx);
  vm.runInContext(studio,ctx);
  ctx.api=async(op,values)=>{
    apiCalls.push([op,values]);
    return {ticket:"next-ticket",profile:values.value,firstRun:false};
  };
  return {ctx,get,modals,apiCalls,renders,draftProfile};
}

// Browser click handlers receive an event, never an initial form draft.
const start=studioPreferenceContext();
start.ctx.document={documentElement:new MockElement("html"),querySelector:()=>new MockElement("span")};
start.ctx.data.firstRun=true;
vm.runInContext("initDesk()",start.ctx);
const startButton=start.get("startProfile");
startButton.onclick({type:"click",target:startButton,currentTarget:startButton});
assert.equal(start.modals.at(-1).title,"设置我的研究方向");
const startNodes=walk(start.modals.at(-1).children[0]);
assert.ok(startNodes.some(node=>node.tagName==="textarea"&&node.value.includes("machine learning for climate")));
assert.equal(start.apiCalls.length,0);

// Cancelling advanced settings returns to the exact simple-form draft; saving uses
// that draft, updates the ticket once, and the final confirmation shows its keywords.
const pref=studioPreferenceContext();
const draft={name:"Acoustics",keywords:["audio analysis"],top_k:4};
const base=pref.draftProfile;
const openAdvanced="preferences({baseProfile:data.profile,returnDraft:"+
  JSON.stringify(draft)+",continueToConfirm:true})";
vm.runInContext(openAdvanced,pref.ctx);
assert.equal(pref.modals.at(-1).title,"研究设置");
let prefNodes=walk(pref.modals.at(-1).children[0]);
const cancel=prefNodes.find(node=>node.textContent==="取消，返回简化设置");
assert.ok(cancel);
cancel.onclick();
assert.equal(pref.modals.at(-1).title,"设置我的研究方向");
prefNodes=walk(pref.modals.at(-1).children[0]);
assert.equal(prefNodes.find(node=>node.tagName==="input"&&node.type!=="number").value,"Acoustics");
assert.equal(prefNodes.find(node=>node.tagName==="textarea").value,"audio analysis");
assert.equal(String(prefNodes.find(node=>node.tagName==="input"&&node.type==="number").value),"4");
assert.deepEqual(pref.apiCalls,[]);
assert.equal(pref.ctx.data.ticket,"ticket");
assert.equal(pref.ctx.data.firstRun,true);

vm.runInContext(openAdvanced,pref.ctx);
let escapePrevented=false;
pref.get("dialog").oncancel({preventDefault(){escapePrevented=true;}});
assert.equal(escapePrevented,true);
assert.equal(pref.modals.at(-1).title,"设置我的研究方向");
const escapedNodes=walk(pref.modals.at(-1).children[0]);
assert.equal(escapedNodes.find(node=>node.tagName==="textarea").value,"audio analysis");
assert.deepEqual(pref.apiCalls,[]);
assert.equal(pref.ctx.data.ticket,"ticket");

vm.runInContext(openAdvanced,pref.ctx);
prefNodes=walk(pref.modals.at(-1).children[0]);
const submit=prefNodes.find(node=>node.textContent==="保存研究设置");
assert.ok(submit);
Promise.resolve(submit.onclick()).then(()=>{
  assert.equal(pref.apiCalls.length,1);
  assert.equal(pref.apiCalls[0][0],"profile");
  assert.deepEqual(JSON.parse(JSON.stringify(pref.apiCalls[0][1].value.research.topics[0].keywords)),["audio analysis"]);
  assert.equal(pref.apiCalls[0][1].value.research.top_k,4);
  assert.equal(pref.ctx.data.ticket,"next-ticket");
  assert.equal(pref.ctx.data.firstRun,false);
  const confirmation=pref.modals.at(-1);
  assert.equal(confirmation.title,"本次运行确认");
  const confirmationText=walk(confirmation.children[0])
    .map(node=>typeof node.textContent==="string"?node.textContent:"").join(" ");
  assert.ok(confirmationText.includes("audio analysis"));
  assert.ok(confirmationText.includes("AI 分析：关闭"));
  assert.equal(pref.apiCalls.filter(call=>call[0]==="run").length,0);
  // A failed run reports the failure once and offers refresh; it does not silently retry.
  const runCalls=[];
  const profileApi=pref.ctx.api;
  pref.ctx.api=async(op,values)=>{
    if(op==="run") {
      runCalls.push(values);
      const error=Error("这次采集没有完成，可能是网络或 arXiv 暂时不可用。");
      error.code="network";
      throw error;
    }
    return profileApi(op,values);
  };
  vm.runInContext("confirmRun()",pref.ctx);
  const runBox=pref.modals.at(-1);
  assert.equal(runBox.title,"本次运行确认");
  const go=walk(runBox.children[0]).find(node=>node.textContent==="确认联网，生成普通日报");
  assert.ok(go);
  return Promise.resolve(go.onclick()).then(()=>{
    assert.equal(runCalls.length,1);
    const workspaceNodes=walk(pref.get("workspace"));
    assert.ok(workspaceNodes.some(node=>node.textContent==="刷新查看状态"));
    assert.equal(pref.apiCalls.filter(call=>call[0]==="run").length,0);
    console.log("Stage 13.1 advanced-draft cancel, save, final-confirmation and no-auto-retry behavior passed.");
  });
}).catch(error=>{console.error(error);process.exit(1);});

// Exercise the preview's existing paper, trend and daily actions with a demo-only fixture.
{
  const ids=new Map(), destinations=[], papersOpened=[], focus=[];
  const make=(tag,cls,text)=>new MockElement(tag,cls,text);
  const get=id=>{
    if(!ids.has(id)) {
      const n=make("div","",id);
      n.hidden=true;
      n.focus=()=>focus.push(id);
      n.scrollIntoView=()=>{};
      ids.set(id,n);
    }
    return ids.get(id);
  };
  const paper={title:"Demo paper",reason:"Matches the public sample topic"};
  const reports=[
    {time:"2026-06-12T00:00:00Z",items:[paper],candidates:2,
      collection_status:"complete",incomplete:false},
    {time:"2026-06-11T00:00:00Z",items:[],candidates:0,
      collection_status:"complete",incomplete:false},
  ];
  const windowFor=(daysComplete)=>({days:Array.from({length:7},(_,index)=>({
    status:index<daysComplete?"complete":"missing",
  }))});
  const state=vm.createContext({
    demoHome:false,batches:reports,data:{issues:[]},$ : get,el:make,
    document:{querySelector:get},Option:MockOption,
    button:(label,cls,action)=>Object.assign(make("button",cls,label),{onclick:action}),
    switchPage:page=>destinations.push(page),detail:item=>papersOpened.push(item),
    trendComparison:()=>({
      asOf:"2026-06-12",current:windowFor(6),previous:windowFor(7),
      terms:[{key:"graph encoders",current:{count:3},previous:{count:1},comparable:false,delta:null}],
    }),
    trendCountText:value=>value+" 篇",
    trendSigned:()=>{throw Error("An incomplete window cannot claim a change");},
  });
  vm.runInContext(demoIntro,state);
  vm.runInContext("setupDemoIntro()",state);
  assert.equal(get("demoHomeNav").hidden,true);
  assert.equal(get("demoPapers").children.length,0);
  state.demoHome=true;
  vm.runInContext("setupDemoIntro()",state);
  assert.equal(get("demoHomeNav").hidden,false);
  assert.match(get("demoIntroDate").textContent,/2026-06-12 UTC/);
  assert.equal(get("demoPapers").children.length,1);
  get("demoPapers").children[0].children[0].onclick();
  assert.deepEqual(papersOpened,[paper]);
  assert.match(get("demoTrendCoverage").textContent,/6\/7 天.*7\/7 天/);
  assert.match(get("demoTrends").children[0].children[2].textContent,/暂不判断变化/);
  get("demoJumpTrends").onclick();
  assert.equal(focus.at(-1),"demoTrendsTitle");
  get("demoOpenTrends").onclick();
  assert.equal(destinations.at(-1),"graph");
  assert.equal(focus.at(-1),"trendTitle");
  assert.deepEqual(get("demoArchive").children.map(o=>o.value),["0","1"]);
  get("demoArchive").value="1";
  get("demoOpenArchive").onclick();
  assert.equal(get("edition").selectedIndex,1);
  assert.equal(destinations.at(-1),"daily");
  get("demoOpenDaily").onclick();
  assert.equal(get("edition").selectedIndex,0);
  state.data.publicHub=true;
  state.data.publicColumn={name:"图学习观察",source:"arXiv"};
  state.demoHome=true;
  vm.runInContext("setupDemoIntro()",state);
  assert.equal(get("hubBadge").textContent,"图学习观察");
  assert.match(get("hubScope").textContent,/数据来源：arXiv/);
  assert.match(get("hubScope").textContent,/公开采集、筛选后的推荐记录/);
  assert.match(get("demoIntroDate").textContent,/最新日报日期：2026-06-12 UTC/);
  assert.match(get("hubScope").textContent,/当前浏览器/);
  assert.match(get("demoTrendCoverage").textContent,/6\/7 天.*7\/7 天/);
  assert.match(get("demoArchiveCount").textContent,/共 2 份公开日报/);
  assert.equal(get("hubDailyLabel").textContent,"查看最新公开日报");
  assert.equal(get("demoPaperCount").textContent,"本期推荐 1 篇。");
  for(const [batch,label] of [
    [{items:[],candidates:0,collection_status:"complete",incomplete:false},"检索无匹配"],
    [{items:[],candidates:3,collection_status:"complete",incomplete:false},"有候选但无推荐"],
    [{items:[],candidates:0,collection_status:"incomplete",incomplete:true},"数据覆盖不足"],
    [{items:[],candidates:0,collection_status:"unknown",incomplete:false},"覆盖状态未确认"],
  ]) {
    const outcome=vm.runInContext("publicOutcome("+JSON.stringify(batch)+")",state);
    assert.equal(outcome.label,label);
    assert.ok(outcome.text.includes(label));
  }
  console.log("Offline hub landing, evidence, and dated archive passed.");
}
