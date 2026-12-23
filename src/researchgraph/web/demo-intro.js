"use strict";

function setupDemoIntro() {
  if (!seed.demoIntro || !batches.length) return;
  const intro = $("demoIntro");
  const latest = batches[0];
  intro.hidden = false;
  document.title = "虚构示例 · ResearchGraph AI";
  $("demoIntroDate").textContent =
    "示例日期：" + latest.time.slice(0, 10) + "（虚构数据，不是实时日期）";
  function reveal(view) {
    switchPage(view);
    document.querySelector(".heading").scrollIntoView({ block: "start" });
  }
  $("demoOpenDaily").onclick = () => {
    $("edition").selectedIndex = 0;
    reveal("daily");
  };
  $("demoOpenReason").onclick = () => {
    if (latest.items.length) detail(latest.items[0]);
    else modal("虚构示例", el("p", null, "这份示例日报暂时没有可查看的推荐论文。"));
  };
  $("demoOpenGraph").onclick = () => reveal("graph");
  document.querySelector("footer span:last-child").textContent =
    "虚构示例 · 不读取本机资料 · 收藏只在当前浏览器";
  $("help").onclick = () =>
    modal(
      "使用说明",
      el("h2", null, "这是虚构示例"),
      el(
        "p",
        null,
        "论文、作者、日期和推荐理由均为虚构，用来演示从日报到推荐理由、再到研究图谱的阅读流程。"
      ),
      el(
        "p",
        null,
        "这个单文件页面不联网，也不读取本机报告、配置、数据库或密钥；没有采集、系统任务或模型入口。"
      ),
      el(
        "p",
        null,
        "收藏、阅读状态和笔记只保存在当前浏览器和此文件位置。浏览器不允许本地存储时仍可浏览，但下次打开可能不会保留。"
      )
    );
}
