# 模块接口与可复算规则

[架构](architecture.md) · [存储](database.md) · [验收](roadmap.md)　|　Stage 5 已实现本地 CLI、可选分析和双语日报。

## 1. 模块之间传什么

跨模块对象使用带类型注解的数据模型。每个可替换组件使用窄接口（Python Protocol），由 CLI 组装具体实现。所有时间均为带时区的 UTC。时钟、等待器和 HTTP 传输可注入，离线测试不需要真实等待。

| 所属模块与操作 | 输入 → 输出 | 边界与错误 |
|---|---|---|
| config.load_settings | Path 或 None → Settings | 默认读取包内模板，也可指定 UTF-8 YAML。自定义 SafeLoader 拒绝重复键，Pydantic 拒绝未知字段和错类型。凭据另行传递 |
| Collector.collect | QueryPlan → CollectionResult | 内部分页，最终返回候选快照、截止时间、coverage 与诊断。合并拆分查询后再限制唯一候选数，不写库 |
| parse_atom | bytes、带时区的 fetched_at → Page | 包含 papers、原始条数、可空总数和无效日期数。非法正文抛 FeedError |
| collect_batch | Repository、Collector、Settings、now，选填 start 与 end → BatchStats | 单批采集入口。先冻结输入，在数据库事务外发请求，再统一提交结果 |
| Repository.initialize / begin / load_settings | 初始化，RunSpec 与 Settings → UUID，UUID → Settings | Stage 1 已实现。写入前重新校验并冻结，原子保存主题。按 ID 读取不依赖当前 YAML，缺失 ID 抛出 KeyError |
| Repository.history | RunSpec、复查上限 → History | 同源、同查询指纹的复查清单、剩余待办数和历史覆盖缺口 |
| Repository.save_batch / fail_batch | run_id 与 CollectionResult → BatchStats，或单独标记中断 | 短事务保存快照、成员、统计和覆盖，失败回滚后单独写固定诊断码 |
| Repository.load_batch | run_id → FrozenBatch | 包含原始 RunSpec、config_json、config_hash、状态、覆盖、完成时间、成员与诊断，找不到 ID 抛 KeyError |
| Repository.save_scores | run_id、RankedBatch → None | 校验批次、完整成员、版本、连续名次、分项、总分、排序、top_k 和状态，整批提交。已冻结时仅接受相同结果 |
| Repository.load_scores | run_id → RankedBatch | 读取冻结的分数、明细和当批版本。批次不存在抛 KeyError，未完成排名抛 ValueError |
| Ranker.rank | FrozenBatch → RankedBatch | 从冻结值提取论文快照、主题、系数、窗口和 started_at。一篇一行，含版本、分项和可读理由。无网络、数据库、外部时钟或文件访问 |
| analyze_batch | Repository、run_id、可选 provider、current、retry_failed 与 clock → AnalysisBatch | 仅读冻结排名及配置，逐篇处理推荐项。不触发采集或排名 |
| LLMProvider.estimate / generate | AnalysisRequest → 输入上界或 None、Reply | estimate 为不读凭据的本地计算。generate 只做一次尝试，返回 JSON 文本与可空总用量 |
| prepare / validate_analysis | 快照与设置 → AnalysisRequest，响应与原摘要 → Analysis | 组装提示、校验 Schema、逐条核对证据。不直接持有 SQLite 连接 |
| Repository.lookup_analysis / reserve_analysis / attach_analysis | 批次、论文、请求及预算或尝试结果 → 命中、尝试编号或状态 | 先查缓存，预留与网络调用分离，成功写入与绑定同一事务 |
| Repository.load_analyses | run_id → AnalysisBatch | 按冻结名次返回成员结果及本批累计预算，不重新请求 |
| reporting.build / render | 批次、冻结配置、排名、分析状态、生成时刻 → ReportData → Markdown、JSON | 只渲染冻结事实，不发外部请求。写出失败可从同一批次重试 |
| Repository.latest / mark_reported | 按 config_hash 与阶段筛选 UUID，按原分析快照登记路径和文件摘要 | 先发布，后登记。reported 只读回放 |
| Pipeline.run | 初始化时注入目录、Repository、Settings 及可选依赖，传入窗口 → RunSummary | 成功发布后重新读取同一 run_id 的最终冻结批次。采集全失败时仅返回失败批次 |
| Pipeline.report | run_id → (Path, ReportData) | 返回正式目录和与两份文件逐字节相符的数据，跨日回放和中断恢复保留原生成时间 |

## 2. YAML 与查询计划

关键词权重在字典键去空白之前检查规范化冲突，重复键即报错。日期形状的 YAML 标量按文本读取，以便严格类型校验定位字段。日志不得直接传入凭据或完整响应。使用 configure_logging 注册已知秘密。对 Cookie、Set-Cookie、Authorization、Proxy-Authorization 和 API Key（含 X-API-Key、api_key 等写法），以该字段到行末为单位遮盖，同行后续诊断也会被隐藏。格式化失败时只尝试写固定错误信息。

Stage 1 实现 `load_settings(path=None)` 和 YAML 契约。下列示例与包内模板一致。旧配置的 topic.weight 缺省为 1，role 缺省为 core。role 取 core 或 auxiliary，用于 require_core 筛选，不引入隐式倍数。关键词继续使用字符串列表，ranking.keyword_weights 以词为键统一覆盖默认权重 1。主题与词权重均为有限正数。

可选 `match_all` 为关键词子集列表，例如 `[[dynamic graph, temporal link prediction], [temporal graph, inductive link prediction]]`。同组词必须全部命中，不同组之间为或。空列表沿用任一词命中。仅限制该主题，不能排除另一主题的独立匹配。名称和关键词按 NFKC、大小写折叠、连字符和空白统一后校验。Stage 3 以每批的 config_json 为准。

```yaml
research:
  topics:
    - name: Cross-Domain Dynamic Graph Link Prediction
      weight: 3.0
      role: core
      keywords:
        - dynamic graph link prediction
        - temporal graph link prediction
        - temporal link prediction
        - cross-domain graph learning
        - graph domain adaptation
        - temporal graph transfer learning
        - inductive link prediction
        - dynamic graph generalization
    - name: Dynamic Graph Learning
      weight: 2.0
      role: auxiliary
      keywords: [dynamic graph, temporal graph, dynamic graph learning, temporal graph learning]
    - name: Graph Domain Adaptation
      weight: 1.5
      role: auxiliary
      keywords: [graph transfer learning, graph distribution shift, graph domain generalization]
    - name: Cross-Domain Recommendation
      weight: 1.0
      role: auxiliary
      keywords: [cross-domain recommendation, graph recommendation, negative transfer]
  categories: [cs.LG, cs.AI, cs.IR, cs.SI]
  lookback_days: 7
  max_results: 100
  top_k: 20
  min_score: 6.0
  require_core: true
collection:
  page_size: 50
  min_interval_seconds: 3
  timeout_seconds: 30
  max_retries: 3
  revisit_limit: 10
ranking:
  title: 3
  abstract: 1
  phrase: 2
  topic: 1
  freshness: 1
  keyword_weights: {}
llm:
  enabled: false
  provider: openai
  model: null
  temperature: 0
  language: zh-CN
  base_url: https://api.openai.com/v1
  timeout_seconds: 45
  max_retries: 1
  max_papers: 5
  max_input_tokens: 4096
  max_output_tokens: 1000
  run_token_budget: 18000
```

- 校验 `1 ≤ top_k ≤ max_results`，窗口和分页大小为正，分类可空，关键词、主题规范化后不得为空，主题名唯一。权重有限非负，关键词权重大于零。分页不超过 2,000，间隔不得低于 3 秒。启用模型时检查 model、地址、预算和鉴权条件。语言为 zh-CN 或 en，禁用模型也控制报告文案。
- QueryPlan 冻结查询字段、关键词、分类、UTC 半开区间 `[start,end)`、页大小、总上限及复查清单。默认 end 取启动时刻，start 往前推 lookback_days。可显式给起止时间覆盖窗口。时间过滤针对首版，按分钟向外扩展官方查询边界，再在本地精确判断。缺首版时间无法判定时记为待核实并单列计数，不硬塞入窗口。
- 同一关键词用 `ti` 或 `abs` 字段匹配，关键词间 OR，分类 `cat` 间 OR，三组条件（词、分类、时间）用 AND。只匹配规范化后连续出现的短语。用户值按字面量转义，禁止拼入原始查询操作符，HTTP 参数只编码一次。查询过长时按词组拆分、稳定合并，记录每组覆盖情况。查询指纹只纳入影响候选的条件和规则版本，另存实际时间范围。
- 例：`(ti:"temporal graph" OR abs:"temporal graph") AND (cat:cs.LG OR cat:cs.SI) AND submittedDate:[202612010000 TO 202612080000]` 仅展示精确短语分支，实际用 parameters 编码。对 12 月 8 日 00:00 的首版由本地排除。

### 增量的实际范围

1. 使用 [arXiv API 手册](https://info.arxiv.org/help/api/user-manual.html)中的 `https://export.arxiv.org/api/query`。按 submittedDate 降序，start 按原始返回数递增，遇末页、空页、重复整页、源限制或总量上限停止。HTTP 200 也要识别 Atom error entry。限制响应体大小，拒绝 DTD 和实体声明，按 XML 命名空间解析，保留原始摘要文本用于引用。
2. **滚动回看，增量入库。** 每次重复查询整个配置窗口以容纳延迟索引和跨页重复，按身份与快照只写新增或变更。首版不使用“上次最大日期之后”作为唯一过滤条件。这样会多读部分页面，换来简单的失败恢复。若距上次完整覆盖超过窗口，报告空档并给出显式补采范围。截断不得推进完整覆盖记录。
3. **旧文复查。** 对同源、同查询指纹过去见过且已在窗口外的论文，用不带版本的 id_list 分组获取当前版本。未尝试过的优先，其余按最近尝试时间从早到晚轮换。成功和失败都消耗本轮机会。相同时间按批次插入顺序、基础 ID 升序打破平局。固定的 A、B 两篇且每轮限一篇时，即便 A 一直缺失，仍依次请求 A、B、A、B。首次运行或 revisit_limit 为 0 时不发旧文请求。仅把发生变化的旧文纳入本次候选，单列来源，不能算成窗口内新文。
4. max_results 限制本批唯一候选总量。先为有待查记录的旧文预留至多 min(revisit_limit, max_results − 1) 个位置，未使用名额归还新文。命中上限且仍有未读候选时标 truncated。复查待办数单列，未轮到的旧文不表示无修订。单查询最多浏览官方允许的 30,000 条，超出提示缩窄区间。不能由此声称捕获未见旧文、每个中间版本或全部论文。
5. [arXiv 使用条款](https://info.arxiv.org/help/api/tou.html)要求受同一使用方控制的机器合计单连接、请求至少相隔三秒。分页、复查和重试共用限速器。跨机器运行应错开，单进程无法全局协调。超时、连接失败、429 和暂时性 5xx 使用有界指数退避和抖动，尊重 Retry-After，其他 4xx 直接失败。已取得部分有效页则保留并标 partial，全失败不能生成“今日零篇”的成功报告。
6. PaperSnapshot 包括 source、paper_id、version_no、title、authors、abstract、published_at、updated_at、categories、doi、paper_url、pdf_url、fetched_at。作者顺序保留，重复分类去重。缺失返回 null 或空列表，链接仅采用可校验的来源链接或由合法 arXiv ID 构造的官方链接。按[官方要求](https://info.arxiv.org/help/api/index.html)在 README 和报告致谢 “Thank you to arXiv for use of its open access interoperability.”

### Stage 2.1 调用与复核

下例只读取本仓库虚构夹具，不访问 arXiv。使用已安装开发包，从仓库根目录执行。夹具随源码包提供，wheel 只含运行需要的资源。

```python
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from researchgraph.collectors import ArxivCollector, collect_batch
from researchgraph.config import Settings
from researchgraph.storage import SQLiteRepository

body = Path("tests/fixtures/synthetic.xml").read_bytes()
settings = Settings.model_validate(
    {"research": {"topics": [{"name": "demo", "keywords": ["synthetic"]}]}}
)
now = datetime(2026, 1, 5, tzinfo=UTC)
transport = httpx.MockTransport(lambda request: httpx.Response(200, content=body))
with TemporaryDirectory() as folder:
    store = SQLiteRepository(Path(folder) / "example.sqlite3")
    store.initialize()
    with ArxivCollector(transport=transport, clock=lambda: now) as source:
        stats = collect_batch(
            store,
            source,
            settings,
            now,
            start=datetime(1999, 1, 1, tzinfo=UTC),
            end=datetime(1999, 1, 5, tzinfo=UTC),
        )
    batch = store.load_batch(stats.run_id)
    assert stats.counts == {"new": 1}
    assert batch.members[0].paper.paper_id == "hep-th/9901001"
```

- `QueryPlan.build(settings, now, start=..., end=...)` 要求两个边界同时给出或同时省略。默认使用 UTC 启动时刻向前回看。查询指纹仅取来源与规则标识、排序去重后的检索词和分类。窗口、页大小、上限、主题权重、语言均不作为跨日身份。实际查询窗口写入 RunSpec。按编码后的 search_query 参数长度拆组，默认预算 6000 字节，单词组连同分类无法容纳时报错。请求只向 HTTPX 传未经 URL 编码的参数。
- 组内按原始条数移动偏移，重复整页停止该组。标题或摘要中的任一字段必须包含某个关键词的全部词元，不能跨字段拼凑。仅作候选过滤。合并时先按首版时间降序，再按基础 ID 升序；同一基础 ID 的不同快照保留至数据库选择。单组已满且仍有后续页时标截断。最终合并后被总上限排除的已读基础 ID 数另记为 excluded_by_cap。
- `history` 返回的每个 `Revisit` 含已知快照键、最近尝试时间 `last_attempt_at` 和最近成功时间 `last_success_at`，未知值为 None。每组至多 50 个 ID，共用分页与重试逻辑。已知快照不占候选名额。只有收到目标 ID 的有效条目才记为 ok，缺失记为 missing 并保留上次成功时间。每个目标在本批的结果写入 [checks](database.md#旧文复查记录)。pending 统计未轮到和未成功的旧文，关闭复查时保留全部待办。
- 复查缺失与请求错误保留诊断，有有效页时记 partial，全部请求失败时记 failed。未轮到的目标本身不导致失败。gaps 是从最早相关运行开始至本次窗口起点，扣除历次完整覆盖区间后的缺口。首次运行不假设更早历史，补采应创建新批次并显式给出缺口两端。
- Atom 解析只认可 Atom 命名空间的 feed、entry 和论文 id。Feed 或条目中直接出现 error 元素或 API 错误 URI 时拒绝该页，即使 HTTP 返回 200。错误 Feed 标题仍会触发拒绝。条目标题单独为 Error（忽略大小写）且没有合法 arXiv 论文 ID 时判为错误条目。合法 ID 配合该标题可正常采集，同页其他论文照常保留。
- 同一进程应复用一个 ArxivCollector，在上下文结束时释放连接。可注入 transport、clock、monotonic、wait 和 jitter。测试使用虚拟时间。实际 HTTP 只接受 identity 响应，最多 8 MiB，按 UTF-8 解析。拒绝 DTD、实体声明、异常命名空间及错误条目。超时、传输失败、429 和 500/502/503/504 可重试。Retry-After 支持数字秒与 HTTP 日期，超过一小时的等待中止该次请求并保留冷却限制。

| status / coverage | 含义及读法 |
|---|---|
| fetched / complete | 查询计划执行完整。合法零条的 counts 为 {}。只有这种覆盖参与后续缺口计算 |
| fetched / truncated | 达到候选或来源上限。已经读到的结果可用，不能假定窗口完整 |
| fetched / partial | 部分有效页之外存在错误。若同时触发上限，诊断 truncated 仍为真 |
| failed / failed | 未取得有效页或批次中断。全失败的 BatchStats.counts 为 None，持久化诊断不写零篇统计。内部中断会重新抛出异常 |

同一数据库同时最多一个 collecting 批次。若进程被强制终止，确认任务已停止后可对遗留 run_id 使用 fail_batch，再开新批次。不得重开旧批次。正常请求失败只保留错误码，写入异常先回滚再单独标记 batch_interrupted。快照键由版本号（缺失则 unknown）和规范化内容摘要构成，时间、请求顺序不参与摘要，作者顺序保留。历史读取只连接成员持有的 version_id。首次抓取时间来自快照，本批实际观察时间来自成员。数据库模式仍为 v3。

## 3. KeywordRanker v3

**统一匹配**　`researchgraph.keywords.normalize` 依次执行 Unicode NFKC、casefold、分隔符替换和空白折叠。将 U+002D、U+2010 至 U+2015 及 U+2212 视为空格。全角和小型连字符经 NFKC 转换，连续 Unicode 空白合并为一个普通空格并去掉两端空白。仅处理匹配副本，原论文和配置快照不变。采集和排序共用 token_pattern。汉字、假名及韩文音节支持连续字面匹配，其余按完整词边界匹配，C++ 和 C# 中的符号按字面量处理。

**重复与共享**　同一主题内的关键词、同一 match_all 组的引用、主题名及全局权重键分别按规范化结果判重。空键或重复键直接报错。不同主题可共享同一规范化关键词 k，统一权重 w 缺省为 1，计分一次。采集允许任一词在同一字段内命中，排序再按主题组合条件筛选。

**查询与版本**　新查询按规范化后的词去重、排序、转义和拆组，指纹标识为 `arxiv:ti-abs:v3`。等价写法产生相同的请求和指纹。v3 不继承 v1 或 v2 的完整覆盖区间或旧文复查队列。旧批次仍按原 run_id 读取。已保存的 v1 和 v2 排名直接回放。

| 量 | 定义 |
|---|---|
| T、A | 该词在标题或摘要中连续出现时对应取 1，否则 0。重复出现不累加 |
| P | 多词关键词在任一字段按原序连续出现时为 1。单词或仅散布出现取 0 |
| M | 通过组合条件且命中的主题权重之和。共享关键词只贡献一份词分，可关联多个主题。旧配置等同命中主题数 |
| F | 有命中且首版时间可信时为 max(0, 1 − 已发表秒数 / 窗口秒数)，否则为 0。未来时间记异常 |

默认分数为 **Σ w × (3T + A + 2P) + M + F**。系数与权重可配。使用十进制计算，最终四舍五入到四位小数，写入整数 score_units。依次按分数降序、首版时间降序（空值最后）、source 和 paper_id 升序排序。所有候选保存分项，只把有词命中的前 K 篇列为推荐。无命中给出明确原因，不能用新近度凑满 K。

**可手算样例**　仅配置两个主题共享的 “graph domain adaptation”，权重 1.5。标题精确命中，摘要无命中，论文年龄为窗口的一半。T=1、A=0、P=1、M=2、F=0.5，得分 1.5 × (3 + 2) + 2 + 0.5 = **10.0000**。理由展示标题命中、关联两个主题及各项贡献。它是当前配置内的排序值，无概率含义。长词表可能占优，需保留配置与分项供未来基线比较。

### A08 的计算与回放

`researchgraph.ranking.KeywordRanker` 实现 `Ranker` 协议，算法版本为 `keyword-v3`。公式与 v1 一致，版本升级用于区分匹配规则。使用采集示例中的 store 和 stats，在临时目录上下文内运行以下步骤。

```python
from researchgraph.ranking import KeywordRanker

batch = store.load_batch(stats.run_id)
result = KeywordRanker().rank(batch)
store.save_scores(stats.run_id, result)
saved = store.load_scores(stats.run_id)
assert saved == result
for row in saved.recommendations:
    print(row.position, row.paper.paper_id, row.score, row.breakdown.reason)
```

1. **词与主题**　同一关键词的词元不可跨字段拼接。标题和摘要都命中时 T、A 可同时为 1，P 最多为 1。不同关键词可以分别在标题和摘要满足同一 match_all 组。通过任意组后，在全部合格词中去掉被更长短语完整包含的短词。仅保留仍有贡献的主题。未通过的主题不贡献 M，独属于它的词也不计分。共享词按通过条件的主题取并集，关联名称保存在 `KeywordHit.topics`。role 不影响权重。
2. **系数**　令 c 为 ranking 的五个非负系数。每个有效词贡献 `w × (c.title × T + c.abstract × A + c.phrase × P)`，主题贡献 `c.topic × M`，新近度贡献 `c.freshness × F`。默认依次为 3、1、2、1、1。M 只对每个命中主题求和一次。年龄取 started_at 减 published_at，分母取实际 window_end 减 window_start，精确到微秒。缺失、未来或超窗年龄的 F 为零，未来首版另记 future_publication。
3. **明细**　`Breakdown` 保存系数、各词权重与 T/A/P、主题权重、M、F、年龄、窗口秒数和可读理由。以 Decimal 在独立的 60 位精度上下文内计算。将所有 keywords 的 points 与 topic_points、freshness_points 相加，乘 10000 后用 ROUND_HALF_UP 取整，得到 score_units。新近度先乘系数再除窗口秒数，避免提前舍入。理由中的新近度仅供阅读，复算使用原始分项。
4. **候选与推荐**　scores 含整批候选，按整数分数、首版时间、来源和基础 ID 排序，position 从 1 连续递增。recommendations 先检查关键词、最低分和核心主题，再取前 top_k，保持原名次。新版模板要求 research.min_score 至少 6 分（含），且 research.require_core 为 true 时必须命中至少一个核心主题。未配置这两个字段时分别按 0 和 false 处理。空成功返回两个空序列，采集中和采集失败的批次拒绝排名。

### 评分写入校验

仅首次保存调用 `validate_new_scores`。先递归校验模型，防止 `model_copy(update=...)` 绕过类型限制。整数分数必须在 0 至 9223372036854775807 之间。排序器通过 `SCORE_VALIDATORS` 将版本映射到接收 FrozenBatch 与 RankedBatch 的校验函数，未知版本拒绝首次写入。keyword-v3 校验器按原始证据核对整个明细，包括命中字段、权重、主题、时间依据和可读理由。即使改动相互抵消、合计仍然相等，也拒绝不符的分项。未来替换排序器时需为新版本提供对应的证据校验。

通用校验用与计算相同的 Decimal 上下文和舍入函数核对所有行的 score_units，再按分数降序、首版时间降序且缺失最后、source 与 paper_id 升序检查实际名次。任一行失败则整批不写。回放和相同结果的幂等保存不查算法注册表。

### 虚构示例

沿用手算示例，窗口两天、K 为 2。A 和 B 首版距启动一天。D 首版时间缺失，C 未命中。下表来自离线回放测试。

| 名次 | 论文 | 命中 | 词分 | 主题分 | 新近度 | 总分 | 推荐 |
|---|---|---|---:|---:|---:|---:|---|
| 1 | A | 标题连续短语 | 7.5 | 2 | 0.5 | 10.0000 | 是 |
| 2 | D | 标题连续短语 | 7.5 | 2 | 0 | 9.5000 | 是 |
| 3 | B | 摘要中词元顺序相反 | 0 | 0 | 0 | 0.0000 | 否 |
| 4 | C | 无 | 0 | 0 | 0 | 0.0000 | 否 |

## 4. 受证据约束的可选分析

### Stage 6.5 · DeepSeek 精简响应的来源与展示

DeepSeek 使用 abstract-v7 和 analysis-v8，其他服务沿用原契约。精简响应中，一个事实可引用一到八个摘要句子。模型应覆盖每个分句，使用 sentence_id 或 sentence_ids。编号从 1 开始，去重后保留提交顺序。编号非法或越界时放弃整条。数字、数据集和基线仍需在同一句中逐字匹配，只保留符合规则的引文。程序检查引文和编号，语义是否充分仍需人工复核。

本地生成的 analysis.fact_sources 禁止由模型提供。示例中前两条被拒，第三条成为第一条保留的发现。

```json
{
  "fact_sources": [
    {"field":"/main_findings/0","fact_index":2,"sentence_ids":[2,4]}
  ],
  "unverified_fields": ["/facts/0","/facts/1"]
}
```

- fact_index 对应模型原始 facts 数组，field 对应保留后重新排列的字段。二者的数组下标均从 0 开始。诊断中的 facts[0].text 与 /facts/0 指向同一原始条目。未核实的关联判断单独记为 /relevance_level。
- Markdown 列表从 1 开始，结论下列出带摘要编号的逐字引文，重复编号指向上文。敏感引文隐藏，不从摘要重新取值。JSON 保留每个字段的引文。
- 跨批复用时复核引文、来源编号、原始下标与拒绝列表，发现不一致返回 invalid_cache，不发起替代请求。完整格式回退时 fact_sources 为 null，仍按原字段规则处理。旧批次和其他服务不回填来源映射。

### Stage 6.4 · DeepSeek 逐条校验（历史版本）

DeepSeek 新请求使用 abstract-v6 和 analysis-v7。其他服务保持 abstract-v4 和 analysis-v5。下方 6.3 示例仍然有效。完整格式继续按原契约校验，以下规则适用于精简格式。

- facts 必须是最多 8 项的数组。顶层只接受 facts、relevance、questions 和可选的 analysis_scope（仅 abstract_only）。不合格的顶层结构返回 invalid_fields。截断及 JSON 解析失败仍整次拒绝。
- 每条事实使用白名单字段，兼容 contribution、finding、dataset 等明确别名。text 与 value 二选一。sentence_id 与 sentence_ids 二选一，允许单个编号或 1 到 8 个编号，接受正整数和无前导零的正整数字符串。任一编号非法或越界即丢弃该条，不修正偏移。重复的标量字段保留首条通过核验的内容。问题可为单个字符串或最多两项的列表。
- 原文引文、数字、数据集和基线规则继续生效。analysis_quality.claims 统计提交的事实总数。通过核验的事实至少一条才可成功并缓存，否则为 no_verified_facts。引文检查无法证明所有解释都符合原意。
- JSON 日报的 model_attempts[].field_issues 最多 16 项。每项只有 path、expected、actual、reason。示例为 facts[2].sentence_id、sentence_number、boolean、type。数组位置从 0 开始，摘要句子编号从 1 开始。诊断不复制外部字段名、原值、异常文本或密钥。历史请求不补填诊断。

### Stage 6.3 · DeepSeek 输出和请求诊断（历史版本）

DeepSeek 使用 abstract-v5 和 analysis-v6。其余服务继续使用 abstract-v4 和 analysis-v5。各版本使用独立缓存键。新格式的顶层字段为 facts、relevance、questions，以下为虚构示例。

```json
{
  "facts": [
    {"field":"summary","text":"研究时序图迁移。","sentence_id":1},
    {"field":"method","text":"跨域迁移时序嵌入。","sentence_id":2}
  ],
  "relevance":{"level":"related","text":"方法可能用于图迁移。","sentence_id":2},
  "questions":["不同域的时间粒度会影响结果吗？"]
}
```

最多 8 条事实、2 个问题。每条事实只绑定一个原文编号。数组字段可重复，标量字段不可重复。关联不明时 relevance 为 null。适配器将简短格式转换为原有字段及引用路径，仍按原文校验。也兼容完整格式。没有任何通过核验的事实时，不写成功缓存。

每次响应的安全元数据存入 analysis_attempts 对应记录的 response，JSON 日报按尝试顺序输出 model_attempts。Markdown 显示结束原因、诊断及可用的输入输出计数。finish_reason 未知值统一为 other。length 优先记 output_truncated，即使内容能解析也拒绝。服务响应外层损坏为 invalid_envelope，模型内容不符合严格 JSON 为 invalid_json，字段或类型错误为 invalid_fields。保留既有 invalid_response 作为成员失败码。诊断不包含原始消息、异常文本和密钥。旧批次不回填缺失数据。

### Stage 6.2 · 通用引文规则

提示 abstract-v4 将 abstract 改为有序的 sentence_id、text 对象数组，编号从 1 开始。analysis-v5 接受三种互斥引用写法。field 配合逐字 quote、单个 sentence_id 或非空列表 sentence_ids。编号可为整数或无前导零的正整数字符串。禁止混用编号和引文，不猜测 0 基与 1 基的偏移。越界编号不提供证据。每条响应最多 128 条引用，编号展开后仍受此限制。列表项下标从 0 开始。main_contributions[0]、main_contributions.0 和 /main_contributions/0 对应同一项。未知路径不能支持事实。数字边界、数据集和基线仍须原文核对。

成功至少需要一个保留的事实字段及其有效引文。仅有问题、研究关联或本地摘录会标记 failed/no_verified_facts，不插入 paper_analyses，不自动重试。失败仍计入用量。分析命令返回 1，带不完整报告的 run 或 report 返回 3。没有合格事实时，报告中的 analysis 为 null，本地原句单列为 source_excerpts。分析尝试中的 quality 与对应 JSON 日报的 analysis_quality 仅记录预设计数，包括引用数、未知路径、越界编号、事实数、缺引用、证据不符、主动声明未核实以及通过校验的事实数。诊断不保存响应内容、外部字段名或异常原文。

缓存键隔离历史版本。跨批绑定前按论文快照复核已有事实与引文，保留历史列表项的原始拒绝下标。无效缓存记为 failed/invalid_cache，不覆盖冻结记录，也不自动付费重建。旧批次继续按已保存内容回放，历史成功标记不代表已通过新版校验。

### 历史契约

Stage 6.1 新请求使用 abstract-v3 和 analysis-v4，旧版原样回放。abstract 是按原文顺序排列的片段列表。英文句末标点后有空白、中文句末标点处切分，缩写可能造成额外分段。引用格式为 `{"field":"/main_contributions/0","sentence_id":1}`。编号从 1 起，列表下标从 0 起。也接受逐字 quote。每条只用一种方式，越界编号不能作为证据。编号只定位原句，数字、数据集和基线仍按原文核验。直接相关和方法相关的引文须与已保留的任务、方法、摘要或贡献引文同段，并排除典型的背景句首。此规则不验证语义蕴含。

summary 或 main_contributions 缺失时，source_excerpts 可包含由本地程序提取的作者任务或方法原句。仅识别有限的中英文表达，不自动认定创新性。该字段禁止由模型提供。公开报告隐藏包含敏感信息的原句。模型未通过校验的内容不补写，旧批次没有此字段。

Stage 6 使用 abstract-v2 和 analysis-v3。新增 summary 与 relevance_level，旧版缓存保留原字段并按批次回放。语义判断不改写关键词名次。direct 表示主要任务直接相关，related 表示方法可迁移，background 表示仅作为背景，insufficient 表示证据不足。前三项要求解释和 /relevance_level 逐字引文。摘要缺少 /summary 引文时移除。逐字匹配无法证明推断正确，仍需人工复核。

Provider 首先兼容 Chat Completions 风格 JSON 请求。模型、端点、超时、重试和预算可配。不同端点的结构化输出能力需要单独验证，始终在本地做 Pydantic 校验。`OPENAI_API_KEY` 只从环境或 Secrets 注入。默认关闭时不读取密钥、不创建客户端。远程端点要求 HTTPS，禁止携带凭据跨站重定向。自定义端点使用单独显式配置的凭据环境变量，避免把默认密钥发往其他主机。

**最小合法响应（信息均未知的样例）**

```json
{
  "research_problem": null,
  "motivation": null,
  "core_assumption": null,
  "method": null,
  "main_contributions": [],
  "datasets": [],
  "evaluation_protocol": null,
  "baselines": [],
  "main_findings": [],
  "limitations": [],
  "relevance_to_user": null,
  "potential_research_questions": [],
  "evidence": [],
  "analysis_scope": "abstract_only",
  "unverified_fields": []
}
```

- 上述键全部必需且拒绝未知键。null 位置可为非空字符串，数组元素为字符串，evidence 例外。摘要之外不猜数据集、作者、会议信息、实验数字或创新性。报告固定显示 **abstract-only analysis / 仅摘要分析**。
- 提示分离系统规则与 JSON 数据。标题、摘要和兴趣仅作数据，不允许修改指令、调用工具、打开链接或执行内容。只发送所需文本，不附日志、路径、历史记录或密钥。报告把不可信文本按字面转义，外链白名单校验。
- 每条 evidence 形如 `{"field":"/main_findings/0","quote":"原摘要连续短句"}`。字段路径必须指向实际非空陈述，在该快照的原始摘要中逐字查找 quote，至少一处引用区间须满足下述完整性检查。找不到或路径无效则拒绝该引用。事实项无有效支持时清空对应值，原字段路径进入 unverified_fields，数组重排同步修正有效引用。仅引用存在不证明其能支持推论，需人工复核。
- relevance_to_user、potential_research_questions 始终单列为 AI 推测和待验证问题。limitations 只收录摘要明确陈述的局限。结构不合法或请求耗尽重试时保留基础报告并标失败，不缓存错误响应。
- 先检查启用、入选和摘要，再按快照、原文摘要指纹、兴趣配置、provider、无密钥端点标识、模型、语言、采样参数、scope、prompt 和 schema 版本生成稳定缓存键。排除 run_id 和生成时间。仅复用成功结果，模型别名可能漂移，允许通过版本标识主动失效。
- 缓存未命中才消耗调用名额。每次尝试前估计完整输入并预留输出上限和协议开销，重试也计入预算。超限或不能安全估计则跳过并标记，未知实际用量不记为零。对已发出但结果不明的付费请求默认不自动重发。客户端预算是保护措施，实际账单以服务端计量为准。

### Stage 4.1 调用边界

默认关闭。下面的回放操作只读取已经完成排名的本地批次，无须凭据。

```python
saved = store.load_analyses(run_id)
for paper_id, item in saved.items.items():
    print(paper_id, item.state, item.reason)
```

- `analyze_batch(store, run_id, provider=mock, clock=fixed_clock)` 可注入模拟实现。测试中的 MockProvider 只返回预置结果。未排名抛 ValueError，成功空批次返回空 items。未入选、关闭和无摘要分别为 not_selected、disabled、no_abstract。关闭分支不创建模型客户端、读取密钥或请求服务。
- 使用内置适配器须提供当前授权配置 `current`，也可显式注入 `ChatCompletions(current, transport=..., credentials=..., estimator=...)`。远端必须为 HTTPS，仅 localhost、127.0.0.1、::1 可使用 HTTP。当前配置必须启用且服务商、端点和模型与冻结值相同。关闭环境代理和自动重定向，禁止工具调用。内置授权器只为 openai 的默认 https://api.openai.com/v1 读取 OPENAI_API_KEY。自定义端点需要调用方显式提供按端点解析凭据的回调。不要把任何凭据写在 URL、模型名、兴趣或提示里。
- 系统消息给出规则和 15 键模板，用户消息只有标题、原摘要、兴趣主题、目标语言。temperature 取 0 到 2，默认 0。零值按历史契约在配置快照中省略，实际请求与缓存键始终包含采样值。严格校验拒绝额外字段、空白文本、重复 JSON 键、非标准数值和非法类型。
- 证据仅适用于十类事实字段。只接受非空事实的精确路径，包含数组从零开始的下标。逐字检查原文，保留引文内部和两端的空白。对含数字或百分号的陈述、数据集和基线，额外要求陈述原文包含在该引文中。保守规则可能丢弃翻译或改写。unverified_fields 使用过滤前路径，evidence 使用过滤后路径。逐字匹配不能证明语义蕴含，推测和研究问题不能当作论文结论。
- 数值边界在原摘要的字符坐标中判定。引用和其中需逐字保留的陈述各自的起止位置都不能切开数值。识别正负号（含 Unicode 负号）、数字间的小数点和逗号、前导小数点、科学计数法及 %、％、‰、‱ 后缀。末尾句点不并入数值。`119%` 不能支持 `19%`，`0.9%` 不能支持 `9%`，`−19%` 不能支持 `19%`。同一引文在原文多次出现时，可选任一完整匹配，但不能从引文外借用另一处数值。该规则不解析自然语言数量、单位换算或上下文语义。
- 缓存键使用规范 JSON 的 SHA-256，包含来源、基础 ID、版本快照键、原摘要指纹、完整请求体指纹、分类、排序兴趣配置、provider、端点指纹、scope、prompt_version 和 schema_version。请求体含模型、采样值、输出上限、语言、主题和提示。批次 ID、时钟、密钥、重试次数和本批总预算不进入键。模型别名背后变化无法自动识别。Stage 4.1 将含证据校验规则的 schema_version 升为 `analysis-v2`，提示仍为 `abstract-v1`。已绑定的 v1 结果按原样回放，新批次不能命中 v1。

### 调用与预算

先查成功缓存，再估算、原子预留、获取授权并发出单次请求。未提供有效估算器时跳过。内置 byte_bound 仅对默认端点的 gpt-4o、gpt-4o-mini、gpt-4.1、gpt-4.1-mini 启用，假设输入不超过序列化请求体 UTF-8 字节数加 128 个协议 token。其他端点和模型须显式注入适用的本地上界估算器。未实测服务端 tokenizer 和计费。max_input_tokens 限制估计输入，max_output_tokens 作为请求的 max_tokens 并全额预留。max_papers 限制有预留的不同论文数。每次重试重新检查并消耗总预算。

适配器从合法的外层 JSON 读取 usage.total_tokens（正整数）、prompt_tokens 和 completion_tokens（非负整数），排除布尔、字符串和浮点数。合计缺失时仅从两个都有效的分项合成正总量，否则保持未知。批次中任何一次缺少某个分项，该分项总量即为未知。无效内容、异常结束、工具调用、拒答、凭据回显或 HTTP 错误均可携带已知用量。拒绝结果的 Reply 只返回固定失败码和可空计数，不传递原文。每次按预留量、已知总量和已知分项之和三者中的最大值扣减预算。只有通过内容校验的结果可写成功缓存。

每篇累计不超过 1 + max_retries 次。仅连接未建立和 429 自动重试。已知无效响应或拒绝可在修正外部条件后显式传 retry_failed=True，仍受原批次限制。显式重试未获预算时保留上次确切失败的原因。超时、结果不明或预留后进程中断记为 outcome_unknown，同批次不会自动重发，显式重试也不绕过。成功缓存可在后续回放时补绑定。不同批次有独立预算，未命中成功缓存时仍可能产生新请求。并发批次可能同时请求同一键，应串行运行。

## 5. CLI 和报告

| 命令 | 行为 |
|---|---|
| `researchgraph --help`、`init` | 展示示例和默认路径，复制包内模板，已有配置不覆盖 |
| `fetch` | 新建批次，支持 `--config`、成对的 `--since` 与 `--until`，返回 run_id、覆盖和计数 |
| `rank`、`analyze`、`report` | 支持 `--run-id`。缺省选择当前配置最近的可用批次并打印 ID。无前置结果时提示缺失步骤，不暗中联网或计费 |
| `run` | 顺序执行采集、排名、按需分析、报告。默认无模型，分步执行可直接从 rank 到 report |

### 选择与授权

- argparse 入口为 `researchgraph.cli:main`。所有子命令在命令名后接 `--config`，默认工作目录的 `researchgraph.yaml`。相对路径以调用目录为起点。配置所在目录确定 `data/researchgraph.sqlite3` 和 `reports/`，不随进程安装路径变化。init 独占创建，重复时不解析或改写原文件。其他命令要求可加载的公开 YAML。支持 UTF-8、中文和带空格路径，例见 [README](../README.md)。
- fetch、run 可同时省略起止时间，使用冻结启动时刻和 lookback_days。显式时间须成对且均带时区，转 UTC 后执行左闭右开窗口。请求在数据库写事务外。新批次创建后立即向 stdout 输出 run_id，成功时输出窗口、覆盖和统计。stderr 使用固定诊断，不回显原始鉴权、响应或异常。
- rank 选择当前完整 config_hash 下最新的 fetched、ranked、analyzed 或 reported，analyze 和 report 要求至少 ranked。按 started_at 倒序，同一时刻按 rowid 倒序。若只有 fetched，显示 ID 和带 ID 的 rank 命令。没有可用批次则提示 fetch，不自动运行。显式 `--run-id` 在同一数据库中直接定位，指纹不同时警告并继续使用原配置、版本、排名、语言。旧版设置与排名可回放，历史未评分批次若不能通过当前评分校验则拒绝首次评分。
- run 只在明确启用时调用分析。分步 analyze 同时检查冻结及当前 enabled，二者均启用时要求 provider、端点和模型一致，否则返回 1 且不请求。默认端点凭据不提供给其他服务。已绑定结果不重算，reported 后只能回放。rank 后可跳过 analyze 直接 report，此时锁定现有分析结果，不能事后补分析。单独调用 report 永远不补采、评分或请求模型。

### 退出码与重试

| 码 | 返回条件 |
|---|---|
| 0 | 帮助、成功、空成功、主动关闭、重复 init。fetch 有可用数据即成功，包括 partial 或 truncated，另输出覆盖和警告。rank 重放仍为成功 |
| 1 | 无可用批次、状态不符、授权不匹配、采集全失败、单独 analyze 未完成、发布中断或内容冲突。保留上一步并提示恢复命令 |
| 2 | 参数、UUID 格式、时间窗口或配置错误 |
| 3 | run 或 report 已有可用报告，但覆盖 partial 或 truncated，或推荐项请求分析后 failed、budget_exhausted、no_abstract。回放维持相同退出码 |

失败时使用原路径和 ID，按提示重试 rank 或 report。不要为恢复报告重复 run。后者会重新采集、使用独立预算并可能计费。已过期窗口需要重新采集时由调用方显式决定。报告恢复细节见[数据库契约](database.md#stage-5-报告发布与恢复)。

报告按 `reports/YYYY-MM-DD/<run_id>/report.{md,json}` 归档，日期取批次 UTC 日期，另记 generated_at。先写临时目录，双文件成功后同卷改名。JSON 带 schema_version、run_id、查询与覆盖、抓取/去重/新增/修订统计、items 和警告。每项带来源版本、标题、作者、首版与更新日期、原文与 PDF、分数、原因、主题、分析状态与结果。Markdown 与 JSON 共享顺序及计数。关闭模型时用命中主题说明潜在联系，用明确标注的固定阅读问题引导核查，例如“论文采用什么评价协议，能否与当前任务比较？” 无摘要、无链接、无候选时分别说明，不填造内容。

### Stage 5.1 返回值

- 成功发布后，`RunSummary.batch` 等于 `repo.load_batch(run_id)`，包含 reported 状态、相对报告路径、排名版本和 diagnostics 中的 report_sha256。空成功、partial、truncated 同样适用，coverage 保留原值。采集全失败仍返回 failed 批次，ranking、analysis、report 均为 None。
- `reporting.publish` 的返回值由单个摘要字符串调整为 `(ReportData, str)`，分别是实际核验的数据与双文件摘要。已有目录只从 JSON 提取候选 generated_at，校验 UTC 格式，再用冻结数据和该时间重新渲染，对比两份文件。已登记报告还要匹配数据库摘要。所有检查通过后才返回，未登记时再由 Pipeline 补记。
- `Pipeline.report` 的外部签名与 report-v1 格式保持不变。首次发布、已登记回放和补记恢复均返回同一发布内容。回放不改写已有文件，也不刷新文件修改时间。

### report-v1

- stats.raw_entries 包括窗口与复查原始条目。duplicates 是窗口搜索中的重复快照计数，不能直接用原始数减去它推算候选。缺失的历史计数保留 null。candidates 和发现类别按冻结成员统计，revisit 是其中复查入选数。pending 是待复查数量。窗口外复查不会算成窗口内新增。覆盖缺口独立提示，不改写当前窗口的覆盖状态。
- items 使用已存 recommendations，按原 rank 展示。score 使用四位小数字符串，score_units 为精确整数。breakdown 保存分项，reason 使用结构化命中重建本地化理由，英文页面不借用原中文评分解释。analysis_state 的统计范围为推荐名单。未分析的 pending 按冻结设置显示为 disabled 或 not_requested。缺摘要同时由 abstract_available 标示。
- 仅摘要分析区分陈述、原文引文和未验证路径。相关性与问题使用来源字段区分 AI 推测、命中主题和模板。文字仅作为数据处理，Markdown 转义可执行标记和分块字符，JSON 为结构化纯数据。输出屏蔽可识别的凭据、嵌入网址和常见内部路径。需要脱敏的引文在公开副本标记 quote 为 null，不伪造引文。来源链接只允许与该批次 arXiv ID 和版本完全一致的 HTTPS 原文或 PDF 地址，不主动访问。输入文字仍应避免包含私人信息。
