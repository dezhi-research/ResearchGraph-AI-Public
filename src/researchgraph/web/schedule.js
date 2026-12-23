"use strict";

const SCHEDULE_STATE_LABELS={
  enabled:"已启用",
  disabled:"已停用",
  not_installed:"未安装",
  foreign:"同名任务不属于此配置",
  query_failed:"无法查询系统任务计划程序",
  unsupported:"此平台不支持 Windows 计划任务",
  outdated:"旧版启动参数，需重新安装升级",
  mismatch:"任务动作与归属校验不一致，未修改",
  unknown:"无法确认任务状态",
};
const SCHEDULE_RESULT_LABELS={
  success:"成功采集",
  reused:"复用完整批次",
  partial:"部分完成",
  conflict:"冲突",
  failed:"失败",
  not_run:"未运行",
  interrupted:"进程中断",
  running:"运行中",
};
const SCHEDULE_TRIGGER_LABELS={
  unknown:"触发来源未知",
  scheduled:"正常计划触发",
  missed:"错过计划后补执行",
  retry:"失败重试",
  manual:"手动运行",
};
const SCHEDULE_ERROR_LABELS={
  rate_limited:"arXiv 请求频率受限",
  network:"网络超时或连接失败",
  remote_unavailable:"arXiv 暂时不可用",
  collection_incomplete:"采集覆盖不完整",
  truncated:"达到采集上限，结果被截断",
  source_data:"返回数据异常",
  collection_busy:"另一本地采集正在运行",
  report_integrity:"本地日报完整性冲突",
  configuration:"配置或查询无效",
  local_io:"本地读写失败",
  internal:"内部错误",
  interrupted:"进程中断",
};
const SCHEDULE_COMMANDS=[
  "终端预演：researchgraph schedule install --at HH:MM --dry-run",
  "明确启用：researchgraph schedule install --at HH:MM --confirm",
  "查看状态：researchgraph schedule status",
  "停用：researchgraph schedule disable --confirm",
  "启用：researchgraph schedule enable --confirm",
  "移除：researchgraph schedule remove --confirm",
];

function scheduleShouldRender(live,demo,schedule) {
  return Boolean(live&&!demo&&schedule);
}

function scheduleSummary(schedule) {
  const state=schedule.state in SCHEDULE_STATE_LABELS?
    SCHEDULE_STATE_LABELS[schedule.state]:"无法确认任务状态";
  const at=typeof schedule.at==="string"&&/^([01]\d|2[0-3]):[0-5]\d$/.test(schedule.at)?
    schedule.at+"（本地时间）":
    schedule.state==="not_installed"?"尚未安装":"无法确认";
  let next="无法确认";
  if(schedule.state==="enabled") next=schedule.next_run||"无法确认（系统未返回下次运行时间）";
  else if(schedule.state==="disabled") next="任务已停用";
  else if(schedule.state==="not_installed") next="尚未安装";
  const last=schedule.last;
  let lastText, lastReason="";
  if(last) {
    lastText=(SCHEDULE_RESULT_LABELS[last.result]||"无法确认")+
      " · 共 "+(Number.isInteger(last.attempts)?last.attempts:"未知")+" 次尝试 · "+
      (SCHEDULE_TRIGGER_LABELS[last.trigger]||"触发来源未知");
    if(last.recommended===null||last.recommended===undefined) lastText+=" · 推荐数量未知";
    else lastText+=" · 推荐 "+last.recommended+" 篇";
    if(last.error) lastReason=SCHEDULE_ERROR_LABELS[last.error]||"原因无法确认";
  } else if(schedule.journal==="corrupt") {
    lastText="本地执行记录损坏，无法确认上次结果";
  } else {
    lastText="尚无本工具记录的定时执行";
  }
  let failures;
  if(schedule.journal==="corrupt") failures=["本地执行记录损坏，无法读取近期失败原因"];
  else if(!Array.isArray(schedule.recent_failures)||!schedule.recent_failures.length)
    failures=[schedule.journal==="missing"?
      "尚无本地执行记录，无法确认近期失败":"近期无失败记录"];
  else failures=schedule.recent_failures.map(item=>
    (SCHEDULE_RESULT_LABELS[item.result]||"无法确认")+
    (Number.isInteger(item.attempt)?" · 第 "+item.attempt+" 次尝试":"")+
    " · "+(SCHEDULE_ERROR_LABELS[item.error]||"原因无法确认"));
  return {
    state,
    rows:[
      ["计划时刻（本地）",at],
      ["下次计划时间",next],
      ["上次执行结果",lastText],
      ["上次失败原因",lastReason||"无"],
    ],
    failures,
    commands:SCHEDULE_COMMANDS.slice(),
    guidance:"应用内只展示状态，不会注册或启动系统任务。请在配置所在项目的终端先预演，再明确启用；自定义配置追加 --config。"+
      (schedule.state==="outdated"?" 旧任务请重新执行带 --confirm 的安装以安全升级。":
        schedule.state==="mismatch"?" 请在系统任务计划程序中人工核对，不要直接覆盖或删除。":""),
    note:"计划使用 Windows 本地时间，采集和去重使用 UTC。登录、睡眠、关机或错过触发时间会影响实际运行，错过后最多补执行一次当前滚动采集。",
  };
}
