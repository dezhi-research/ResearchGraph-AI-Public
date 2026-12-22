![ResearchGraph AI — From arXiv to a ranked daily reading list](docs/assets/cover.svg)

[![Offline checks](https://github.com/dezhi-research/ResearchGraph-AI-Public/actions/workflows/ci.yml/badge.svg)](https://github.com/dezhi-research/ResearchGraph-AI-Public/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776ab)](pyproject.toml)
[![MIT](https://img.shields.io/badge/License-MIT-07836c)](LICENSE)

# ResearchGraph AI · 科研日报

[English](README.md) · **简体中文** · [中文日报](examples/zh-CN/brief.md) · [JSON 样例](examples/zh-CN/brief.json) · [贡献指南](CONTRIBUTING.md)

每天打开一份按研究方向排序的 arXiv 论文清单。你可以查看每篇论文命中了哪些短语、各项加了多少分，还可以用本地 SQLite 记录版本变化，重放某一天的报告。**默认关闭模型，无需 API 密钥。**

## 一篇论文为什么入选？

下面是离线示例的实际结果。4 条虚构记录中，3 条符合检索条件，2 条通过了核心主题和最低分筛选。

| 虚构论文 | 得分 | 原因 |
|---|---:|---|
| Temporal link prediction across cities | **13.8452** | 标题短语 5 分，摘要短语 3 分，主题 5 分，时效 0.8452 分 |
| Graph domain adaptation for road networks | **8.8452** | 标题短语 5 分，主题 3 分，时效 0.8452 分 |
| Mapping a dynamic graph | 未入选 | 只命中辅助主题 |
| Forecasting water demand | 未入选 | 没有命中检索词 |

分数只衡量关键词相关性。论文质量需要读者自行判断。[查看评分规则](docs/interfaces.md#3-keywordranker-v3)

## 先在 VS Code 里试一次

已下载源码可直接打开项目根目录。也可以在终端执行以下两行。

```sh
git clone https://github.com/dezhi-research/ResearchGraph-AI-Public.git
cd ResearchGraph-AI-Public
```

安装需要 Python 3.11 或以上版本，首次安装可能联网下载依赖。以下为 Windows PowerShell 命令。

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\python.exe scripts/demo.py .verify/sample-cn --language zh-CN
```

在 VS Code 打开 `.verify/sample-cn/brief.md`，按 `Ctrl+Shift+V` 预览。旁边的 `brief.json` 可供程序读取。演示使用临时数据库，不读取私人配置，不联网。重跑时换一个新目录名即可。Linux 用户可以使用[英文版安装命令](README.md#try-it-offline)，在演示命令末尾加 `--language zh-CN`。

## 启动科研工作台

安装完成后，在 Windows 文件资源管理器中双击项目根目录的 [start-studio.cmd](start-studio.cmd)。使用时保留终端窗口，结束时在终端按 `Ctrl+C`。也可以在 VS Code 的 PowerShell 终端选择以下一条命令。

```powershell
# 真实工作台。打开页面不会采集或调用模型
.\.venv\Scripts\researchgraph.exe studio --open

# 演示工作台。仅显示虚构论文，禁用联网采集与模型请求
.\.venv\Scripts\researchgraph.exe studio --demo --open

# 接入已有项目的日报和数据库
.\.venv\Scripts\researchgraph.exe studio --config .verify/demo/researchgraph.yaml --open
```

1. 在「研究设置」增删方向，设置核心与辅助主题、关键词、分类、权重、回溯天数、推荐阈值和语言。关键词按行或逗号分隔。首次读取已有 YAML 或默认模板，之后使用保存在工作台中的偏好，不改写 YAML。自定义组合或权重引用的关键词仍须保留。
2. 点击「采集与日报」核对关键词、分类和时间窗口。确认后向 arXiv 请求数据，完成排序和双格式日报。每次默认关闭模型，即使 CLI 的 YAML 允许分析。运行中不要重复提交。若断开连接，先刷新查看实际结果。
3. 如需 AI，请在启动前配置所选服务商对应的 `DEEPSEEK_API_KEY` 或 `OPENAI_API_KEY` 进程环境变量，重启工作台后在本次确认框主动勾选。只使用已支持的官方接口。论文标题、摘要、研究兴趣和语言会发送给提供商，可能产生费用。每批最多 1 至 5 篇，默认 1 篇。每篇输入预算 8192、输出上限 1500 tokens，模型不自动重试。预算估算不保证实际费用。请勿在页面、YAML 或笔记中输入密钥。
4. 点击论文标题，选择「未读」「在读」「已读」，写下个人笔记并保存。可搜索笔记、按进度筛选、收藏论文。右上角月亮按钮切换深色模式。

服务只监听 `127.0.0.1`。不带 `--open` 时终端会打印专用链接，请勿分享。工作台从已有日报读取推荐记录，若本地配套数据库可用则匹配摘要。偏好、笔记、收藏、主题模式保存在 `data/studio.sqlite3`，演示模式使用独立的 `data/studio-demo.sqlite3`。下方静态网页没有采集入口，收藏与笔记仅保存在当前浏览器中，和工作台互相独立。

## 打开本地论文库

在 VS Code 终端运行以下命令，先用 7 天虚构日报体验。无需配置密钥或启动服务器。

```powershell
.\.venv\Scripts\researchgraph.exe dashboard --demo --open
```

使用下文的真实项目生成日报后，执行以下命令。已有其他项目时，替换配置文件路径即可。

```powershell
.\.venv\Scripts\researchgraph.exe dashboard --config .verify/demo/researchgraph.yaml --open
```

1. 在「论文库」输入标题、作者、关键词或编号，按主题筛选，点击论文名查看得分、推荐理由与阅读问题。
2. 点击右侧书签添加收藏。「我的收藏」只保存在当前浏览器和文件位置。清除浏览数据、更换浏览器或移动文件可能丢失收藏。
3. 在「科研日报」切换批次，查看当时的推荐清单。论文库按 arXiv 编号取最近一次推荐，趋势按 UTC 每天去重，以最新批次日期为截止日。横线表示没有日报，0 表示有日报但没有推荐。
4. 新增日报后重新执行命令更新页面。省略 `--open` 可仅生成文件。演示文件为 `reports/demo.html`，真实快照为配置目录下的 `reports/library.html`。

## 看摘要、核对引文和导出清单

默认仅从日报读取数据。若想在详情中查看原摘要，使用与日报配套的本地数据库。以下命令只读已有记录，不会采集论文、调用模型或修改数据库。

```powershell
.\.venv\Scripts\researchgraph.exe dashboard --config .verify/demo/researchgraph.yaml --with-abstracts --open
```

- **论文摘要**按批次、arXiv 编号、版本号和标题匹配。数据库缺失时可去掉 `--with-abstracts`。不匹配的记录不会显示摘要。虚构演示和本地数据库不能同时使用。
- **AI 分析**仅展示原日报中带可见引文的结论。点击「查看引文」核对原句。旧记录可能没有句号编号，引文缺失或已隐藏的结论不会展示。引文存在不能证明推断成立。
- **研究图谱**可从顶部导航或论文详情进入。选择中心论文后，图中间显示论文，两侧显示作者署名、主题和关键词。点击节点查看详情，点击关联论文的「设为中心」继续探索。可拖动节点或空白处、缩放和复位。两侧标签每页最多 7 个，点击页码循环切换。
- **相似论文**按共同关键词数、共同主题数、推荐得分依次排序。「同名作者」按相同署名数、得分排序。每种视图最多展示 6 篇关联论文。署名完全一致也可能属于不同的人。连线仅表示收录数据中的署名、主题或关键词匹配，不代表引用。
- **研究热点**按全库最近一次推荐的去重论文数列出前 12 个词，点击可精确筛选。小图以最新日报为终点，按 UTC 日分别统计该词命中的不同论文编号。无日报显示短横线，部分日报不完整标星。结果受采集范围影响，仅说明本库的推荐情况。
- **导出全库图谱**生成含 `schema`、`demo`、`nodes` 和 `edges` 的 JSON。包含全库去重论文的标题、编号、版本、收录日期及对应署名、主题和关键词，不含笔记、收藏、摘要或 AI 内容。研究兴趣可能由此暴露，分享前请检查。
- **导出清单**把当前筛选结果的全部分页保存为 UTF-8 CSV。可在「我的收藏」中仅导出收藏。CSV 包含题名、作者、来源、编号、版本、收录日期、主题、关键词、得分和原文链接，不含摘要与模型输出。

网页不重新验证原始双文件的一致性。退出码 3 表示跳过了部分无效或不可读的日报目录。HTML 和导出的 CSV 包含研究内容，请勿公开上传。点击原文链接会访问 arXiv。

## 1. 初始化真实项目

完成上面的安装后，按系统选择一条命令。

```powershell
.\.venv\Scripts\researchgraph.exe init --config ".verify/demo/researchgraph.yaml"
```

```bash
.venv/bin/researchgraph init --config .verify/demo/researchgraph.yaml
```

打开 `.verify/demo/researchgraph.yaml`，编辑 `research.topics`。初次试用可保留默认值。至少一个主题标为 core。默认要求核心词命中且分数达到 6，可能得到零推荐。检查 `llm.enabled` 为 false。重复执行 init 不会覆盖原配置。

也可以参考[天文学主题示例](README.md#track-your-own-topic)替换研究方向。修改配置不会改变已经生成的日报。

## 2. 生成和查看日报

以下命令会联网。只执行与你的系统对应的一行。

```powershell
.\.venv\Scripts\researchgraph.exe run --config ".verify/demo/researchgraph.yaml"
```

```bash
.venv/bin/researchgraph run --config .verify/demo/researchgraph.yaml
```

在 VS Code 中打开 `.verify/demo/reports/<UTC 日期>/<run_id>/report.md`，按 Ctrl+Shift+V 预览。旁边的 report.json 可用于程序读取。先看覆盖状态，再看候选数和推荐数。退出码 3 表示已生成报告，但采集或分析有缺口。退出码 1 表示操作失败，2 表示参数或配置错误。

使用同一配置目录保留 SQLite 历史。再次 run 会创建新批次，已见论文仍可能出现在榜单中。只想重放已有报告时，用 `report --config .verify/demo/researchgraph.yaml --run-id <批次 UUID>` 替换上面的 run 及其参数。重放不会请求模型，也不会覆盖已被修改的文件。

## 3. 可选的单篇分析

参阅 [DeepSeek 配置示例](README.md#optional-deepseek-analysis)。在本机安全设置进程环境变量 DEEPSEEK_API_KEY。不要把密钥写入 YAML、提交到仓库或发到聊天里。启用后，标题、摘要、研究兴趣和语言会发送给模型服务商，可能产生费用。每次新建批次都可能新增费用。

摘要引文会在相应结论下按原句编号列出。引文能逐字匹配，不保证模型的每个推断都成立。科研使用前仍请查阅论文原文。

## 4. 开发与验收

[贡献指南](CONTRIBUTING.md) 列出禁网测试、构建与独立安装检查。[发布验收说明](docs/release.md) 介绍如何复现两轮公开样本、鉴别临时库新增及检查工作流。


## 使用范围与许可

定时采集默认关闭。GitHub Actions 的日报使用临时数据库，无法保留跨日历史。长期跟踪请使用同一个本地配置目录。代码采用 [MIT 许可证](LICENSE)，论文及第三方内容遵循各自的使用条款。[安全反馈](SECURITY.md) · [更新记录](CHANGELOG.md)

感谢 arXiv 提供开放访问互操作服务。
