"use strict";

const evolutionState={span:7,source:"keywords",merge:true,key:"",label:"",filter:"",limit:12};

function evolutionPaper(hit) {
  const p=hit.paper;
  const entry=el("div","discover-proof");
  entry.append(el("span","discover-muted",hit.date+" · "+p.paper_id+(p.version_no?" v"+p.version_no:"")),
    button(p.title,null,()=>detail({...p,day:hit.date})),el("p",null,hit.field+" · "+hit.snippet));
  return entry;
}

function evolutionChart(box,result,row) {
  const {days,span}=result;
  const chart=el("div","ev-chart"),readout=el("div","ev-readout");
  const max=Math.max(1,...row.days);
  const controls=[],selector=el("select","outline ev-date");
  selector.setAttribute("aria-label","按日期查看命中论文");
  selector.append(el("option",null,"按日期查看论文"));
  selector.onchange=()=>{
    if(selector.selectedIndex>0) choose(selector.selectedIndex-1);
    else {
      readout.replaceChildren();
      for(const b of controls) b.setAttribute("aria-pressed","false");
    }
  };
  function choose(i) {
    for(const [n,b] of controls.entries()) b.setAttribute("aria-pressed",String(n===i));
    selector.selectedIndex=i+1;
    const hits=row.daily.get(i);
    readout.replaceChildren(el("strong",null,controls[i].title));
    if(hits) for(const hit of hits.values()) readout.append(evolutionPaper(hit));
  }
  for(const [i,d] of days.entries()) {
    const count=row.days[i],b=button("",i<span?"ev-old":"ev-now",()=>choose(i));
    b.title=d.date+" · "+(count===null?"数据不足":(d.complete?"":"已确认 ")+count+" 篇"+
      (d.complete?"":"（数据不全）"));
    selector.append(el("option",null,b.title));
    b.setAttribute("aria-label",b.title);
    b.setAttribute("aria-pressed","false");
    const image=svg("svg",{viewBox:"0 0 10 100",preserveAspectRatio:"none","aria-hidden":true});
    const h=count?Math.max(4,90*count/max):3;
    if(!d.complete) image.append(svg("rect",{x:1,y:4,width:8,height:96,class:"ev-gap"}));
    if(count!==null) image.append(svg("rect",{x:0,y:100-h,width:10,height:h,fill:"currentColor"}));
    b.append(image);
    chart.append(b);
    controls.push(b);
  }
  const axis=el("div","ev-axis");
  for(const w of [result.period.previous,result.period.current])
    axis.append(el("span",null,w.start.slice(5)+" — "+w.end.slice(5)));
  box.append(el("h3",null,"每日命中 · 最高 "+Math.max(...row.days)+" 篇"),chart,axis,
    el("p","discover-muted","灰蓝为上期，绿色为本期，虚线框表示数据不全。点击日期查看论文。同一论文可跨日出现，期内按 ID 去重。"),
    selector,readout);
}

function evolutionDetail(box,result,row) {
  box.replaceChildren();
  const heading=el("div","ev-heading");
  heading.append(el("h2",null,row.label),el("strong","discover-signal",
    (result.snapshot&&result.comparable?"快照 · ":"")+row.phase));
  box.append(heading);
  if(row.forms.length>1) box.append(el("p","discover-muted","已归并 "+row.forms.join(" / ")));
  const metrics=el("div","ev-metrics");
  for(const [label,n] of [["上期",row.before],["本期",row.now],["净增",row.delta]]) {
    const metric=el("div");
    metric.append(el("span",null,label+"（篇）"),el("strong",null,n===null?"—":label==="净增"?
      trendSigned(n):result.comparable?String(n):n?"≥"+n:"—"));
    metrics.append(metric);
  }
  box.append(metrics);
  if(result.comparable&&Math.min(row.before,row.now)<5)
    box.append(el("p","discover-muted","小样本 · 至少一期不足 5 篇，建议先核对论文。"));
  evolutionChart(box,result,row);
  const lead=evolutionLead(row);
  if(lead) {
    const opportunity=el("div","ev-lead");
    opportunity.append(el("strong",null,"潜在研究机会 · 待验证"),el("p",null,lead.question));
    for(const hit of lead.hits)
      opportunity.append(button(hit.paper.title,null,()=>detail({...hit.paper,day:hit.date})));
    box.append(opportunity);
  }
  for(const [label,hits] of [["本期",row.current],["上期",row.previous]]) {
    const group=el("details");
    group.append(el("summary",null,label+"论文依据 · "+(hits.size?hits.size+" 篇":
      result.comparable?"0 篇":"暂无确认命中")));
    group.ontoggle=()=>{
      if(group.open&&group.childElementCount===1)
        for(const h of hits.values()) group.append(evolutionPaper(h));
    };
    box.append(group);
  }
}

function renderEvolution(root) {
  const s=evolutionState;
  const result=evolutionSeries(data,s);
  const head=el("div","panel discover-intro");
  const title=el("div","ev-heading"),ranges=el("div","discover-line");
  function change(values) {
    Object.assign(s,{filter:"",limit:12},values);
    renderDiscovery();
  }
  for(const span of [7,30]) {
    const b=button(span+" 天",s.span===span?"primary":"outline",()=>change({span}));
    b.setAttribute("aria-pressed",String(s.span===span));
    ranges.append(b);
  }
  title.append(el("h2",null,"研究热点演化"),ranges);
  const tools=el("div","ev-tools"),source=el("select","outline");
  source.setAttribute("aria-label","分析来源");
  for(const [key,text] of [["keywords","日报关键词"],["title","论文标题"],["abstract","标题与摘要"]]) {
    const option=el("option",null,text);
    option.value=key;
    source.append(option);
  }
  source.value=s.source;
  source.onchange=()=>change({source:source.value,key:""});
  const merge=el("label","discover-line"),box=el("input");
  box.type="checkbox";
  box.checked=s.merge;
  box.onchange=()=>change({merge:box.checked,key:evolutionKey(s.label,box.checked)});
  merge.append(box,el("span",null,"归并近似词"));
  tools.append(source,merge);
  head.append(title,tools);
  root.append(head);
  if(!result) {
    head.append(el("p",null,"暂无可分析的日常采集记录，历史补采不参与热点演化。"));
    return;
  }
  const windows=el("div","discover-periods");
  for(const [label,w,offset] of [["上期",result.period.previous,0],["本期",result.period.current,s.span]]) {
    const div=el("div");
    const coverage=result.days.slice(offset,offset+s.span).filter(d=>d.complete).length;
    div.append(el("strong",null,label+" · "+w.start+" 至 "+w.end),
      el("p",null,coverage+"/"+s.span+" 天数据完整"));
    windows.append(div);
  }
  head.append(windows);
  if(!result.comparable) head.append(el("p","trend-warning","仅列已确认命中，暂停分期、净增和研究机会推荐。"+
    result.reasons.join("。")+"。破折号表示无法确认。"));
  if(result.snapshot) head.append(el("p","discover-muted","截止日尚未结束或无法确认，结果仅代表日报生成时的快照。"));
  const rules=el("details");
  rules.append(el("summary",null,"如何判定阶段与研究机会？"),
    el("p",null,"按最新采集日向前比较两个相邻的 UTC 周期。按论文 ID 去重，每期保留最后一次命中的版本。标题和摘要用新词规则取词并保留连字符复合词，任一期至少命中两篇才列出。这里统计所有命中版本，可能与只看最新版本的新词排行不同。"),
    el("p",null,"萌芽：上期零篇，本期至少 3 篇。增长：本期至少 3 篇、增加至少 2 篇且增幅至少 50%。衰退：上期至少 3 篇、减少至少 2 篇且降幅至少 50%。稳定：两期均至少 3 篇且变化不超过上期的 20%。其余为观察中。"),
    el("p",null,"归并仅处理英文连字符与空格、部分常见术语末尾的规则复数。关闭可核对原词。增长或萌芽时，从新增命中论文的共同主题或任务提出待验证问题。"),
    el("p",null,"篇数受推荐量、阈值和研究设置影响。日报未记录全部配置，个人推荐库中的变化不能代表全领域趋势。"));
  head.append(rules);
  if(!result.rows.length) {
    root.append(el("p","panel discover-card","暂无符合条件的词。可切换分析来源或积累更多日报。"));
    return;
  }
  const layout=el("div","ev-layout"),side=el("div","panel ev-side"),content=el("div","panel ev-detail");
  const filter=el("select","outline");
  filter.setAttribute("aria-label","筛选阶段");
  const phases=[...new Set(result.rows.map(r=>r.phase))];
  for(const phase of ["",...phases]) {
    const n=phase?result.rows.filter(r=>r.phase===phase).length:result.rows.length;
    const o=el("option",null,(phase||"全部阶段")+" · "+n);
    o.value=phase;filter.append(o);
  }
  if(!phases.includes(s.filter)) s.filter="";
  filter.value=s.filter;
  filter.onchange=()=>change({filter:filter.value,key:""});
  side.append(filter);
  const rows=result.rows.filter(r=>!s.filter||r.phase===s.filter);
  const match=rows.find(r=>r.key===s.key);
  const selected=match||rows[0];
  if(s.key&&!match) head.append(el("p","trend-warning",
    "当前范围内没有符合条件的「"+s.label+"」，已切换到「"+selected.label+"」。"));
  s.key=selected.key;
  const buttons=[];
  function focusRow(row) {
    s.key=row.key;
    s.label=row.label;
    for(const [b,key] of buttons) b.setAttribute("aria-pressed",String(key===s.key));
    evolutionDetail(content,result,row);
  }
  const list=el("div","ev-list");
  function addRows(from,to) {
    for(const row of rows.slice(from,to)) {
      const b=button("","ev-row",()=>focusRow(row));
      b.append(el("strong",null,row.label),el("span",null,row.phase+
        (row.delta===null?"":" · "+trendSigned(row.delta))));
      b.setAttribute("aria-pressed",String(row.key===s.key));
      list.append(b);
      buttons.push([b,row.key]);
    }
  }
  s.limit=Math.max(s.limit,rows.indexOf(selected)+1);
  addRows(0,s.limit);
  side.append(list);
  const more=button("显示更多","outline",()=>{
    addRows(s.limit,s.limit+12);
    s.limit+=12;
    more.hidden=s.limit>=rows.length;
  });
  more.hidden=s.limit>=rows.length;
  side.append(more);
  content.setAttribute("aria-live","polite");
  layout.append(side,content);
  root.append(layout);
  focusRow(selected);
  const chosen=buttons[rows.indexOf(selected)][0];
  if(chosen.offsetTop+chosen.offsetHeight>list.clientHeight)
    list.scrollTop=chosen.offsetTop;
}
