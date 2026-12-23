// Execute the schedule-panel rendering logic without a browser.
const assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path"),vm=require("node:vm");

const ctx=vm.createContext({});
vm.runInContext(fs.readFileSync(path.join(__dirname,"../src/researchgraph/web/schedule.js"),"utf8"),ctx);
const row=(summary,label)=>summary.rows.find(item=>item[0]===label)[1];
const base={
  supported:true,state:"enabled",at:"09:00",next_run:"2026-12-23T09:00:00+08:00",
  next_known:true,journal:"ok",last:null,recent_failures:[],
};
assert.equal(ctx.scheduleShouldRender(true,false,base),true);
assert.equal(ctx.scheduleShouldRender(false,false,base),false);
assert.equal(ctx.scheduleShouldRender(true,true,base),false);
assert.equal(ctx.scheduleShouldRender(true,false,null),false);

let summary=ctx.scheduleSummary(base);
assert.equal(summary.state,"已启用");
assert.equal(row(summary,"计划时刻（本地）"),"09:00（本地时间）");
assert.equal(row(summary,"下次计划时间"),"2026-12-23T09:00:00+08:00");
assert.equal(row(summary,"上次执行结果"),"尚无本工具记录的定时执行");
assert.equal(JSON.stringify(summary.failures),JSON.stringify(["近期无失败记录"]));
assert.ok(summary.commands.some(text=>text.includes("--dry-run")));
assert.ok(summary.commands.some(text=>text.includes("--confirm")));

summary=ctx.scheduleSummary({...base,state:"disabled",next_run:null});
assert.equal(summary.state,"已停用");
assert.equal(row(summary,"下次计划时间"),"任务已停用");
summary=ctx.scheduleSummary({...base,state:"not_installed",at:null,next_run:null,journal:"missing"});
assert.equal(summary.state,"未安装");
assert.equal(row(summary,"计划时刻（本地）"),"尚未安装");
assert.equal(row(summary,"下次计划时间"),"尚未安装");
assert.ok(summary.failures[0].includes("尚无本地执行记录"));
for(const state of ["foreign","query_failed","unsupported","unknown","outdated","mismatch"]) {
  summary=ctx.scheduleSummary({...base,state,at:null,next_run:null});
  assert.notEqual(summary.state,"已启用");
  assert.equal(row(summary,"下次计划时间"),"无法确认");
}
assert.equal(ctx.scheduleSummary({...base,state:"query_failed"}).state,"无法查询系统任务计划程序");
assert.ok(ctx.scheduleSummary({...base,state:"outdated"}).guidance.includes("升级"));
assert.ok(ctx.scheduleSummary({...base,state:"mismatch"}).guidance.includes("人工核对"));

summary=ctx.scheduleSummary({...base,last:{
  started_at:"2026-12-22T01:00:00+00:00",finished_at:"2026-12-22T01:01:00+00:00",
  trigger:"unknown",result:"success",attempts:2,batch_id:null,recommended:0,error:null,
},recent_failures:[{at:"x",result:"failed",error:"remote_unavailable",attempt:1}]});
let last=row(summary,"上次执行结果");
assert.ok(last.includes("成功采集")&&last.includes("共 2 次尝试")&&last.includes("触发来源未知"));
assert.ok(last.includes("推荐 0 篇"));
assert.equal(JSON.stringify(summary.failures),
  JSON.stringify(["失败 · 第 1 次尝试 · arXiv 暂时不可用"]));

summary=ctx.scheduleSummary({...base,last:{
  started_at:"2026-12-22T01:00:00+00:00",finished_at:null,
  trigger:"unknown",result:"failed",attempts:3,batch_id:null,recommended:null,error:"network",
}});
last=row(summary,"上次执行结果");
assert.ok(last.includes("推荐数量未知")&&!last.includes("推荐 0 篇"));
assert.equal(row(summary,"上次失败原因"),"网络超时或连接失败");

summary=ctx.scheduleSummary({...base,journal:"corrupt",last:null,recent_failures:[]});
assert.ok(row(summary,"上次执行结果").includes("执行记录损坏"));
assert.ok(summary.failures[0].includes("损坏"));
console.log("Schedule panel states, retries, unknowns and privacy rules passed.");
