# ResearchGraph AI · V0.1 架构提案

**当前实现**　开发版本 `0.1.0.dev21`。工作台由 `local_server.py` 提供本机网页，`studio.py` 管理工作台偏好和每次运行的确认，复用 Pipeline。`studio.sqlite3` 与论文库分离，原数据库结构未改变。静态网页仍可独立生成。本地阅读界面由 `dashboard.py` 和包内静态资源生成。它从已发布的 report.json 提取展示字段，不触发采集和模型调用。仅当指定 `--with-abstracts` 时，`insights.py` 以只读连接按冻结批次关联摘要。CLI 在本地编排采集、排名、可选分析和双格式报告。Pipeline 成功发布后返回最终冻结批次和经过双文件核验的报告数据。离线测试使用模拟 HTTP。真实采集、模型样本和 GitHub Actions 的验证范围见[发布验收](release.md)。后文保留各阶段设计背景。

[竞品调研](competitive_analysis.md) · [数据模型](database.md) · [接口与算法](interfaces.md) · [路线图、风险和验收](roadmap.md) · [开发日志](development_log.md)

## Stage 1 实现范围

开发版本 `0.1.0.dev2`。入口和本地操作示例见 [README](../README.md)。包内 `default.yaml` 与仓库样例有一致性测试。`schemas.py` 定义不可变的 RunSpec、PaperSnapshot 和 Observation，分别表示采集窗口、论文版本和批次观察。`config.py` 校验公开参数，`log.py` 仅配置 researchgraph 日志器，在参数插值和异常格式化后掩码常见凭据以及调用方显式注册的秘密。不要记录完整请求头、配置原文或未知格式的秘密。`storage` 是 SQL 和事务的唯一归属。

按原计划保留本地持久库与 Actions 临时库的差异。临时库无法保证跨日去重。现有工作流见[发布验收](release.md)。测试默认由 pytest-socket 禁用套接字，构建和安装依赖可能访问软件包源。

## 1. 产品与用户任务

长期定位是基于大语言模型与时序知识图谱的科研情报系统。首版为单个研究者提供本地、按主题追踪的 arXiv 阅读清单。核心产物是一份可回查的日报。研究者能从任一推荐项找到**这次看到了哪个版本、什么规则选中了它、哪些陈述有摘要支持**。不需要账号、向量服务或模型密钥即可完成基本流程。

| 用户任务 | 最小输入 | 必须得到的结果 |
|---|---|---|
| 初次关注一个领域 | YAML 主题、关键词、可选分类 | 候选与筛选范围、Top K 和原因，换领域无需改代码 |
| 明天再次运行 | 同一配置和本地库 | 区分首次发现、已见、修订。截断或失败显式提示，重复执行安全 |
| 复查上周的阅读清单 | 批次 ID | 按当时的候选、版本和规则读取，后来的 v2 不得替换 v1 |
| 决定是否精读 | 标题、作者、链接、可选分析 | 说明匹配主题，分列作者陈述、待核实信息和建议问题 |
| 开源协作与复现 | 固定样本、固定时钟、配置快照 | Windows 和 Linux 可离线验证主流程，无密钥、无外部请求 |

以跨域动态图链接预测为例，一篇只命中 “temporal graph” 的论文可能与建模方法相关。推荐理由只能说命中该短语。除非摘要给出依据，不能断言论文验证了跨域迁移。该例提示我们把**检索命中、模型推断、论文陈述**分别记录。

## 2. 版本范围

| V0.1 必做 | 留待后续 |
|---|---|
| arXiv 官方 API、分页、限速、重试、滚动窗口、版本去重、SQLite | V0.2 多源接入、标识映射、Zotero、官方代码发现 |
| YAML 多主题、可解释关键词与时间评分、Top K | V0.2 向量召回、收藏与负反馈、个性化、Web 与推送 |
| 可选 OpenAI 兼容接口，仅摘要、逐项引用检查、分析缓存 | V0.3 全文证据定位、实体关系、时序异构图与可视化 |
| 中文或英文 Markdown 和 JSON、CLI、离线测试与 Actions | V1.0 交互动态图、跨域时序链接预测、实验基线、消融与评估 |

不下载 PDF，不把模型生成的“研究空白”记作事实，不构建图数据库、在线服务或多智能体系统。英文与中文指界面文案、理由、问题和可选分析的目标语言，论文标题、作者和引文保持原文。首版不承诺全量文献覆盖或推荐准确率。

## 3. 运行架构

一个 Python 包、一个进程、一条同步流水线。图中实线表示调用或读写，虚线是仅在满足条件时发生的调用。

```mermaid
flowchart TD
    User["研究者"] --> CLI["argparse CLI"]
    YAML["YAML + 环境变量"] --> Config["安全加载与配置校验"]
    Config --> CLI
    CLI --> Pipeline["Pipeline · 批次与错误处理"]
    Pipeline --> Collector["Collector · 分页与标准化"]
    Collector --> API["arXiv Atom API"]
    Pipeline --> Store["Repository · 事务和批次快照"]
    Store --> DB[("SQLite")]
    Pipeline --> Ranker["Ranker · 分项评分"]
    Pipeline -.-> Analyzer["Analyzer · 预算、证据与结构校验"]
    Analyzer -.-> Provider["LLM Provider · 仅缓存未命中"]
    Provider -.-> Model["OpenAI 兼容端点"]
    Pipeline --> Report["ReportData · 统一报告模型"]
    Report --> MD["Markdown"]
    Report --> JSON["JSON"]
```

1. CLI 解析命令、加载公开配置，再按需读取环境凭据。Pipeline 固定 UTC 参照时间、查询范围和配置版本，生成 run_id。
2. Collector 只返回规范化记录与采集诊断。Pipeline 经 Repository 落库并冻结本批次的成员。网络等待期间不占数据库写锁。
3. 调用方先通过 Repository 读取 FrozenBatch，交给纯计算 Ranker。在写事务外完成评分后，由 save_scores 在一个事务中冻结所有分项、名次和算法版本。load_scores 只回放原结果。后续分析只消费有命中的前 K 篇。
4. analyze_batch 先查成功缓存，再通过 Repository 在短事务中预留预算。LLMProvider 在写锁外仅发起一次尝试。已知用量独立记账，即使内容被拒绝也计入批次预算。校验成功的响应和批次成员原子绑定。
5. Pipeline.report 读取冻结成员、分数和已绑定的分析。reporting.build 根据冻结语言生成 ReportData，两个渲染器共享顺序、参考链接、统计和警告。先发布完整目录，后写数据库，按批次重试时复核字节。分析与报告使用本地文件锁互斥，生成文件时不持有 SQLite 写锁。
6. 以后添加来源需实现 Collector 并定义对应的报告链接白名单。新 Ranker 仍需返回可追踪的版本和解释。未来图谱从版本快照及带时间的证据导入，无需让采集器操作图数据库。

**为什么要保存批次成员？** 只有论文表时，今天重跑“上周的查询”会读到今天的版本，而且无法区分当时未被选中和从未采集到的候选。显式成员表保留了这个区别。它也不能证明用户真正看过该论文，未来仍需独立的曝光和反馈事件。

## 4. 关键选型和代价

| 决策 | 选择理由 | 备选与代价 |
|---|---|---|
| A1 · Python 3.11+、pyproject.toml、src 布局、setuptools | 首选 3.12 独立虚拟环境，保留 3.11 兼容目标。测试 wheel 能暴露遗漏的资源 | 多版本需要 CI，未来接入 PyTorch、PyG 前重新验证对应依赖组合 |
| A2 · Pydantic v2、PyYAML safe_load | 在配置、网络数据和模型响应边界校验，给出字段级错误 | dataclass 加手写检查依赖少，但嵌套校验重复。代价是额外依赖与需明确的严格类型策略 |
| A3 · 同步 HTTPX、标准库 XML 解析 | 两类 API 共用超时与 MockTransport 测试方式，便于单连接限速和观察分页 | 专用 SDK 减少协议代码，但重试和模型兼容差异更难控制。自行维护 Atom 命名空间、响应大小与安全限制 |
| A4 · sqlite3、显式 SQL、Repository | 本地单用户无需服务，可直接检查事务、唯一键和迁移 | ORM 或 PostgreSQL 更适合复杂查询与并发，当前会增加部署成本。SQLite 需要串行写入 |
| A5 · 确定性排序在先，LLM 可选 | 每个分数都能重算，模型失败不妨碍阅读。仅向选中端点发送必要的摘要与兴趣 | 纯语义召回可能找回同义表述，当前会漏召。模型缓存需要版本管理 |
| A6 · argparse、标准库 logging | 六个子命令共用参数和编排层，无额外运行依赖。结果走 stdout，固定诊断和恢复命令走 stderr | 维护帮助文本和退出码映射，禁止回显未受信参数或异常原文 |
| A7 · Pytest、Ruff、GitHub Actions | 固定夹具和虚拟时钟可验证错误分支，检查格式与 lint，日常任务复用 CLI | 本地定时器能保留私有数据，需用户维护机器。托管 runner 状态短暂，见[运行策略](roadmap.md) |

公开版本使用 [MIT 许可证](../LICENSE)。各模块独立实现。阶段内仅引入当期实际使用的依赖。

## 5. 推荐目录

以下为开发完成后的布局建议。文件随功能出现，单一实现先保持一个模块。

```text
ResearchGraph-AI/
├── .github/workflows/{ci,daily_update}.yml
├── configs/default.yaml               # 仓库示例，与包内模板做一致性测试
├── src/researchgraph/
│   ├── __init__.py
│   ├── cli.py                         # 参数、输出、退出码和依赖组装
│   ├── config.py / default.yaml       # 包内模板为 init 的唯一来源
│   ├── log.py / schemas.py            # 日志脱敏、跨模块类型
│   ├── pipeline.py                    # 编排、时钟、批次选择
│   ├── collectors/{base,arxiv}.py
│   ├── ranking/{base,keyword}.py
│   ├── analysis/{__init__,contracts,evidence,providers}.py
│   ├── storage/{repository,sqlite,batches,scores,analyses}.py
│   ├── storage/migrations/            # 编号 SQL，随包分发
│   └── reporting/{__init__,models,labels,render}.py
├── tests/{fixtures,integration}/      # 单元和流程测试另放 tests 根目录
├── docs/                              # 设计、日志，后续补新手指南
├── examples/                          # 显式标注的示例报告
├── pyproject.toml / .gitignore / .env.example
└── README.md / README.zh-CN.md / CONTRIBUTING.md / CHANGELOG.md / LICENSE
```

用户运行目录与包安装位置分离。`init` 默认在当前工作目录生成 `researchgraph.yaml`，运行数据放在配置文件旁的 `data/researchgraph.sqlite3` 和 `reports/`。路径使用 pathlib，UTF-8 写入。数据库、日志、密钥、私人配置和实际报告都不纳入版本控制。
