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
- **研究图谱**按命中关键词统计本地去重论文数，列出前 12 个词。点击热点词即可精确筛选。选择中心论文，可查看最多 6 篇关联论文，优先展示共同关键词多、共同主题多、得分高的结果。连线仅表示共享关键词或主题，与学术引用无关。结果受检索词和推荐门槛影响。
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
