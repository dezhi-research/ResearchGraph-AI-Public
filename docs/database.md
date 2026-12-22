# SQLite 数据模型与历史回放

[架构](architecture.md) · [接口](interfaces.md) · [验收](roadmap.md)　|　Stage 5 沿用 v3 七表，支持按批次恢复日报。

### 当前可验证的存储边界

- 复核修订版为 `0.1.0.dev2`，数据库版本 3。保留既有迁移，新增 `003_history.sql`。版本 1 或 2 的库升级前生成备份。旧版软件会拒绝在新版库上初始化，回退时使用升级前副本，不要降低 user_version。
- Repository 连接启用 recursive_triggers，让 REPLACE 的隐式删除也受触发器保护。初始化时用 `CREATE TRIGGER IF NOT EXISTS` 补齐 keep_paper，保护历史版本引用的论文身份。已有 v3 库也需用修订后的包执行一次 initialize()。此操作不改变版本号，不触发升级备份，也无法恢复之前被替换的数据。禁止删除论文主记录、快照、批次或主题，禁止改写论文身份与首次发现时间、重新开放采集及在关闭后添加主题。允许更新 last_seen_at、正常推进批次和追加分析状态。直接操作文件的外部客户端不在此约束保证范围内。仍应使用明确的冲突处理，避免 REPLACE。

- `SQLiteRepository(path).initialize()` 使用包内 `001_initial.sql` 建七张表、索引和外键，`002_freeze.sql` 添加不可变约束。文件名为递增编号加下划线与说明。每个完整 SQL 语句独立占一行或多行，不在同一行并列多条语句。
- 每次连接设置 foreign_keys，锁等待上限 5 秒。写事务用 BEGIN IMMEDIATE，失败回滚。迁移读取 user_version，跳过已完成脚本，拒绝新于本包的版本或编号缺口。首次建库不备份。升级已编号的旧库前，保留写锁并从独立读连接做 SQLite 备份，写入库旁带版本和 UTC 时间的 .sqlite3 文件。备份包含私人配置，按本地数据库管理。
- 同一事务执行所有待迁移 SQL 与版本更新，避免 executescript 隐式提交。业务值使用参数绑定，PRAGMA 版本号只能由本地整数序号生成。配置指纹为按键排序、紧凑 UTF-8 JSON 的 SHA-256 摘要，仅标识输入。
- 触发器防止直接更新旧版本、主题、批次输入或改绑已观察的快照。只允许 collecting 批次添加成员。后续分析可更新成员的分析状态。Repository 目前不提供历史删除或任意改写接口。它不防范对数据库文件有写权限的外部管理者。
- 时间采用带偏移的输入并归一到 UTC，写入批次时固定到微秒。阅读、收藏、忽略、引用与曝光应另存独立的带时间事件，通过论文、版本或批次键关联。当前没有事件表。

## 1. 从一条日报回到来源

```mermaid
erDiagram
    papers ||--|{ paper_versions : has
    collection_runs ||--o{ research_topics : freezes
    collection_runs ||--o{ run_papers : observes
    paper_versions ||--o{ run_papers : selected
    run_papers ||--o| paper_scores : scored
    paper_versions ||--o{ paper_analyses : supports
    paper_analyses o|--o{ run_papers : reused
```

每篇论文可以有多个版本快照，每次采集最多选中其中一份。`run_papers` 是需求中六张表之外唯一增加的表。没有它，无法记录尚未评分的候选、当时是否为新论文，以及实际采用的分析缓存。一次运行只冻结一套配置和一套排序，分析为可选补充。

## 2. 表与约束

PK 表示主键，FK 表示外键，UQ 表示唯一约束。除标 ? 的列外均要求非空。内部自增 ID 和计数用 INTEGER，时间用固定精度 UTC ISO 8601 TEXT，结构化数组或对象用校验后的 JSON TEXT。`run_id` 为客户端生成的 UUID 文本。空数组与未知标量分开，未知时间不能拿抓取时间填充。

| 表 | 键与关系 | 业务列与不变量 |
|---|---|---|
| `papers` | PK `paper_pk`，UQ `(source, paper_id)` | `first_seen_at, last_seen_at`。paper_id 为来源内无版本 ID，保留旧式斜杠。不按 DOI 或标题跨源合并 |
| `paper_versions` | PK `version_id`，FK `paper_pk → papers`，UQ `(paper_pk, snapshot_key)`，另设 UQ `(paper_pk, version_id)` 供复合 FK 使用 | `version_no?, content_hash, title?, authors_json, abstract?, published_at?, updated_at?, categories_json, doi?, paper_url?, pdf_url?, fetched_at`。version_no 若有必须为正整数，fetched_at 是首次见到这一快照的时间 |
| `collection_runs` | PK `run_id` | `source, started_at, finished_at?, window_start, window_end, query_hash, config_json, config_hash, app_version, status, coverage, ranker_version?, diagnostics_json, report_path?`。started_at 为固定评分时钟。配置不含凭据，诊断含页数、丢弃和截断原因 |
| `research_topics` | PK `(run_id, topic_key)`，FK `run_id → collection_runs` | `name, weight, role, keywords_json, match_all_json`。按批次保存主题、优先级与匹配组合，关键词权重从同一批次的 config_json 读取。topic_key 为规范化名称 |
| `run_papers` | PK `(run_id, paper_pk)`，FK `run_id → collection_runs`，复合 FK `(paper_pk, version_id) → paper_versions` | `version_id, observed_at, discovery_kind, matched_by_json, analysis_state, analysis_id?, reason_code?`。可空复合 FK `(version_id, analysis_id) → paper_analyses` 禁止串版本 |
| `paper_scores` | PK 及 FK `(run_id, paper_pk) → run_papers`，UQ `(run_id, position)` | `score_units, position, breakdown_json`。分数用万分之一分的整数表示，排名从 1 开始，明细保存主题、词、字段和分项 |
| `paper_analyses` | PK `analysis_id`，FK `version_id → paper_versions`，UQ `cache_key` 及 `(version_id, analysis_id)` | `provider, endpoint_id, model, language, prompt_version, schema_version, scope, result_json, usage_json?, created_at`。仅保存通过校验的结果，失败不占成功缓存键 |

- 检索索引建议为 `collection_runs(query_hash, coverage, started_at)`、`paper_versions(paper_pk, version_no, fetched_at)`、`run_papers(version_id)`。Top K 和缓存查找复用唯一索引。根据真实查询计划调整。
- `config_json` 保存可复跑的公开参数，主题表是其规范化检索视图。两者由一次校验结果在同一事务生成。`endpoint_id` 标识去除凭据的服务位置，禁止 URL 内嵌密钥。缓存键定义见[接口](interfaces.md)。
- 论文源时间有两个，published_at 对应 arXiv 首版，updated_at 对应本版本。系统时间另有首次抓到快照的 fetched_at 和本批见到它的 observed_at。未来做时间切分时必须先限制“当时已观测”，再选版本。数据库未观测到的旧版本不回填为已知。

## 3. 写入规则

1. 将来源标识拆为 `source + paper_id + version_no`。如 `2501.01234v2` 归入 `2501.01234`，`hep-th/9901001v3` 保留 `hep-th/9901001`。无版本号留空，无法识别 ID 的记录隔离并计数。
2. `content_hash` 对规范化内容做稳定摘要，排除时间戳、请求顺序和本地状态，保留作者顺序。分类按集合处理。来源和基础 ID 用作父键，`snapshot_key` 为版本号或 unknown 加该摘要。同版本内容更正留新快照，单列为 metadata_changed。仅时间变化不产生新快照，既有时间不会被覆盖。
3. 同批多页先按基础 ID 归组，保留见到的快照。选数字版本最高者，平手按 updated_at、observed_at、snapshot_key 降序，空值排后。只看到旧版时记录实际观察，不能把它当作新修订。不得从未来批次补入更高版本。
4. 已有记录按历史最高已知版本比较。首次见到基础 ID 为 new，即便首见就是 v3。更高已知版本为 revised。相同快照重复出现为 seen，低于历史最高的已知版为 older。无法确定版本先后但元数据有变化时为 metadata_changed。新增数只统计当批 new，分组互斥，报告另列修订数、已见数和候选总数。
5. 归组、写入论文及版本、冻结成员和更新覆盖状态在一个短事务中完成。用显式冲突处理避免替换删除历史行。失败回滚并在独立事务写脱敏诊断。排序整批提交，成功分析逐篇提交，网络等待不持锁。

### Stage 3.1 排名冻结

1. `load_batch(run_id)` 在读事务中取出该批次的版本、配置、时钟及 ranker_version。调用方在事务外评分。算法只读取冻结快照，绝不查询最新论文版本。
2. `save_scores(run_id, result)` 首次保存时先在写锁外核对冻结成员和[分项、总分与排序](interfaces.md#评分写入校验)。检查通过后在 BEGIN IMMEDIATE 内重读状态，重新核对批次与每行的 run_id、top_k、来源、基础 ID、完整论文快照和连续名次。成员必须恰好覆盖一次，同一版本号下更正过的内容也不能混用。只有 fetched 且 coverage 为 complete、partial 或 truncated 的批次可以首次写入。空成功批次允许零行，失败与采集中批次均拒绝。
3. `paper_scores` 为每个候选保留一行，包括未进入前 K 和零命中候选。通过不可变的 `run_papers(run_id, paper_pk)` 解析原版 version_id。score_units 为整数，breakdown_json 内的 Decimal 使用十进制字符串，包含系数、词和主题贡献、时间依据及理由。插入全体分数后将 ranker_version 和 ranked 状态写入同一批次，保留采集覆盖和诊断。任何异常回滚整批，仍可从 fetched 重试。
4. `load_scores` 在同一读事务中按 position 重建结果，按冻结 top_k 筛选推荐，不访问当前 YAML 或重新评分。已 ranked 时，Repository 将相同结果视作只读重试，拒绝不同结果。此写入保护由 Repository 实现，不限制外部程序直接改动数据库文件。沿用 v3 原有迁移和触发器。

### Stage 4.1 分析与恢复

沿用原有表、分析状态和复合外键，无需迁移。分析使用 SQLite 的 JSON 函数核对原排名中有关键词命中的前 K 项。保存前按原始 version_id、快照、摘要和冻结配置重建请求身份，拒绝跨版本或未入选绑定。

1. lookup_analysis 命中时绑定成功记录，状态 cached。reserve_analysis 在 BEGIN IMMEDIATE 内再次查缓存并检查累计预算。每次尝试在 collection_runs.diagnostics_json 的 analysis_attempts 下按基础 ID 追加一项，含缓存键、预留量 reserved、可空用量 actual 和固定原因码。预留和成员的 failed / outcome_unknown 一同提交，随后释放写锁。仅保留调度所需数据，不存原始响应、错误文本或凭据。
2. 每次按 max(reserved, actual) 累计已占预算，未知实际用量时使用预留值，成功后不返还差额。AnalysisBatch.attempts 包含已预留但可能未发出的尝试。actual_tokens 仅在全部尝试用量已知时求和，未知为 None，未尝试为 0。重启继续读取同一份记录。不同批次有独立预算。
3. attach_analysis 核对尝试编号、成员和请求身份。有可信用量时先在单独短事务中记录 actual，保留 outcome_unknown。随后在逐篇事务内校验并保存结果、绑定成员、更新尝试原因。结果事务回滚不撤销已提交的用量，若在用量提交前中断则只能保留预留和未知用量。失败不新增缓存，成功记录的 usage_json 仅对应成功那次请求。唯一键冲突保留先提交的成功记录，必须匹配同一版本。disabled、not_selected、no_abstract 和 budget_exhausted 不绑定分析。只有 success 和 cached 可关联 analysis_id。
4. 全部成员脱离 pending 后批次从 ranked 进入 analyzed，表示本次处理结束，允许存在失败或跳过项。空成功批次同样可完成。中断后按 run_id 继续，已成功项不覆盖，结果不明的请求不重发。读取和幂等保存排名同时支持 ranked 与 analyzed，keyword-v1/v2 均按历史分项回放。详见[分析接口](interfaces.md#4-受证据约束的可选分析)。
5. 证据校验升级仅改变新分析的 schema_version 和缓存键。历史成员按 analysis_id 与 version_id 读取原有 analysis-v1 结果，不重校、不回填。新批次按 analysis-v2 查找，允许同一快照分别保留两版成功记录。SQLite 仍为 v3。

### Stage 5 报告发布与恢复

1. 只对 ranked 或 analyzed 执行首次发布。reported 允许 load_batch、load_scores、load_analyses 及相同分数的幂等保存。此时 CLI 的 rank 与 analyze 只读，分析预留、绑定、跳过操作不能改写该批。未请求分析的成员可以保留 pending，展示状态由冻结设置决定。
2. CLI 在配置目录的 `data/publication.lock` 持有进程级排他锁，覆盖分析或报告操作，竞争者立即失败并可稍后重试。Windows 使用 msvcrt，POSIX 使用 flock。文件可以保留，句柄关闭后释放锁。约束范围为合作使用 Pipeline 的本机进程，外部 SQL、直接调用底层分析接口及网络共享盘不在保证内。
3. 读取冻结快照并在 SQLite 写事务外生成 UTF-8 文件。在目标日期目录下的临时子目录先写 Markdown，再写 JSON，逐字节复核后改名为批次 ID。写入异常清理本次临时目录，正式路径不出现单个文件。进程强杀可能留下隐藏的临时目录，重试不读取它。未承诺断电后的磁盘持久性。
4. 改名后 mark_reported 才开启 BEGIN IMMEDIATE，核对原分析快照一致且批次允许推进，一次更新 status、相对配置目录的 report_path 和 diagnostics_json.report_sha256。摘要按 Markdown 字节、一个零字节、JSON 字节拼接计算。旧迁移、表、触发器均不变。
5. 若改名成功但事务失败，数据库仍是上一完成状态。目录已存在时禁止再发起分析。执行 `researchgraph report --run-id <UUID>`，保留原 generated_at，按冻结值重建并比对两个文件，再补记数据库。reported 重试还要匹配已存路径和摘要。文件缺失、损坏、意外文件、链接重定向、外来批次或内容变化均报错，禁止覆盖。恢复已登记文件应使用原备份。重试需要兼容 report-v1 的相同渲染规则。

### 历史版本兼容

- 旧配置通过 `app_version` 区分。读取 dev1 至 dev5 的 config_json 时仍用当时的键校验规则，保留原始关键词、权重、config_hash 和查询指纹。开启新批次或创建查询计划必须通过现行校验。旧配置存在规范化冲突时，应在新配置中明确保留哪个权重，另开批次。
- 新查询使用 `arxiv:ti-abs:v3`，旧指纹的覆盖和复查记录不会当作新规则下的历史。数据库已有论文和版本身份不变。新排序使用 `keyword-v3`，旧排名读取原始 score_units、breakdown_json 和当批论文。旧规则可能产生的异常权重或得分不会被自动更正。
- 首次写入前校验失败时不写分数。写事务内失败时回滚整批。已 ranked 的结果只做相等性比较，不调用当前算法。SQLite 仍为 v3，不修改脚本、触发器或已有批次。

### 旧文复查记录

沿用 `collection_runs.diagnostics_json`。每批仅为选中的基础 ID 写入 `checks[paper_id]`，时间为带时区的 ISO 8601 字符串。无需迁移或改写历史批次。

| 字段 | 语义 |
|---|---|
| `status` | 收到目标条目为 ok，包括快照未变化。未取到为 missing，保留 revisit_unavailable 和请求组错误原因 |
| `at`、`last_attempt_at` | 同一本轮检查时间。命中取该页抓取时间，未取到则取该组检查结束时间。保留 at 供旧读者使用 |
| `last_success_at` | 本次命中则更新，失败保留此前最近成功时间，从未成功为 null |

`history` 只重放同源、同查询指纹且在本次启动时已可见的批次。旧格式只有 at、status，同样可按全部尝试和仅 ok 的时间分别取最大值。时间相同时用 collection_runs 的 rowid 区分先后，再按基础 ID 排序。失败批次也参与轮换，只有 complete 区间抵扣缺口。pending 等于未入选数加本批未取到的目标数。检查时间不参与论文快照标识，也不修改旧批次成员或成功时间。

### 最小回放样例（虚构记录）

| 批次返回 | papers 累计 | paper_versions 累计 | 本次成员 | 新增 / 修订 | 复查要点 |
|---|---:|---:|---|---|---|
| R1 为 A v1、重复 A v1 和 B v1 | 2 | 2 | A v1、B v1 | 2 / 0 | 重复不占两个名次 |
| R2 为 A v2 和 B v1 | 2 | 3 | A v2、B v1 | 0 / 1 | A 的分析不可沿用 v1 |
| R3 重放 R2 | 2 | 3 | A v2、B v1 | 0 / 0 | 条件相同可复用成功缓存 |
| R4 迟到的 A v1 | 2 | 3 | A v1 | 0 / 0 | 标 older，历史最高仍是 v2 |

R1 的成员、排名和引用在 R4 后保持不变。分数可能随批次时钟变化，固定时钟才能比较相等。首次发现以当前数据库为边界，清库或新 runner 无从判断跨库首次发现。

## 4. 生命周期与演进

- `status` 依次为 collecting → fetched → ranked → analyzed（可跳过）→ reported。采集未形成可用批次为 failed，后续步骤出错保留上一个完成状态及错误码，可按 run_id 继续。报告完成后冻结，需新配置时另开批次。单一写入者，禁止同时启动两个采集任务。
- `coverage` 独立为 pending、complete、truncated、partial 或 failed。仅完整采集可当作覆盖记录。complete 仅代表该次查询计划正常读到末页，无法保证来源索引无遗漏。空结果也要保留成功批次。`analysis_state` 区分 pending、disabled、not_selected、no_abstract、cached、success、budget_exhausted、failed，仅 cached/success 绑定结果。
- 每个连接启用外键、配置有限 busy_timeout。串行写入、参数绑定、显式提交或回滚。编号迁移和 `PRAGMA user_version` 配套，升级前备份，拒绝直接打开更新版本的库。测试迁移重跑和外键检查。大规模历史回放将来再按需拆分主题和索引。
- 替换 PostgreSQL 时在 Repository 内调整占位符、事务、时间与 JSON 类型。未来图存储消费只读快照，以来源键和观察时间做映射。模型生成的问题不能直接变为事实边。
