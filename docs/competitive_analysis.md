# 科研追踪与发现工具调研

**调研日 2026-12-20 · Stage 0**　[架构与定位](architecture.md) · [验收与路线图](roadmap.md)

一名研究生打开日报时，需要判断某篇论文是否值得读、与自己的哪个问题有关、有哪些说法需要回原文核查。已有工具能做个性化推送、引用图探索和带引用问答。ResearchGraph AI 值得优先验证的方向是**让这三个判断在同一次追踪中可复查**。即使关闭模型，也应能从一次运行找到当时的版本、命中词、排名和选择范围。

## 怎么读这份比较

- 通过 GitHub 搜索核对项目归属，读取默认分支 README、许可证正文或官方文档。下表项目名链接至可查的代码快照，日期链接至提交。活跃度取 GitHub 提交搜索按提交时间降序的可见样本（UTC），区分功能、维护和自动产物。样本不能证明某项目停止维护或服务在线率。
- 产品按官方帮助、发布记录、数据说明核对。只画出公开的处理过程，内部实现、未找到的主仓与未能核实的授权均留空说明。没有运行第三方代码、注册试用或执行推荐效果评测。优势、限制和取舍是面向本项目的判断。
- 同名不等于同一团队。下文同时保留两种 ArxivDigest、三个 PaperRadar 候选，不能从用户给出的名称唯一确定所指。许可只覆盖对应仓库或数据集，不能推及整项服务、模型、PDF 或依赖。

## 开源项目和同名候选

| 项目与许可核查 | 数据、处理过程和排序 | 可观察的维护信号 | 优势、代价与取舍 |
|---|---|---|---|
| [GPT Paper Assistant](https://github.com/tatsu-lab/gpt_paper_assistant/tree/5fbf2459ef6b95ea0da0baf5ec6a4083f15bcc5d) · [Apache-2.0](https://github.com/tatsu-lab/gpt_paper_assistant/blob/5fbf2459ef6b95ea0da0baf5ec6a4083f15bcc5d/LICENSE) | arXiv RSS 分类 → 标题初筛、作者匹配（可用 Semantic Scholar 辅助）、GPT-4 判断 → Actions 生成 Pages 或 Slack 消息 | [2024-03-26](https://github.com/tatsu-lab/gpt_paper_assistant/commit/5fbf2459ef6b95ea0da0baf5ec6a4083f15bcc5d) 限流修复，样本较早 | 标题过滤省调用，可能遗漏摘要中才出现的方法。保留廉价初筛，同时输出摘要命中原因。 |
| [AutoLLM/ArxivDigest](https://github.com/AutoLLM/ArxivDigest/tree/0eadab73b5f89e211dbcdb7daa0d4eed824aa7e6) · [MIT](https://github.com/AutoLLM/ArxivDigest/blob/0eadab73b5f89e211dbcdb7daa0d4eed824aa7e6/LICENSE) | YAML 配置分类和自然语言兴趣 → GPT 按摘要给 1–10 级相关性 → HTML，可由 Actions 发邮件 | [2023-07-13](https://github.com/AutoLLM/ArxivDigest/commit/0eadab73b5f89e211dbcdb7daa0d4eed824aa7e6) 邮件配置文档，样本较早 | 自然语言门槛低，模型或提示变动会影响可比性。先固定可复算排序，分析独立开关。 |
| [iai-group/arXivDigest](https://github.com/iai-group/arXivDigest/tree/306f0d982fcc4fafd0c2e55975e0d8eb7660d2e2) · [MIT](https://github.com/iai-group/arXivDigest/blob/306f0d982fcc4fafd0c2e55975e0d8eb7660d2e2/LICENSE) · [服务说明](https://arxivdigest.org/about/) | arXiv 新文、兴趣档案和收藏反馈 → REST 中介连接第三方推荐系统 → React 前端和邮件。实验可更换算法 | [2025-12-13](https://github.com/iai-group/arXivDigest/commit/306f0d982fcc4fafd0c2e55975e0d8eb7660d2e2) 脚本修复合并 | 适合真实用户反馈研究，须处理档案共享和实验治理。借鉴可替换接口，本期本地单用户。 |
| [TideDra/zotero-arxiv-daily](https://github.com/TideDra/zotero-arxiv-daily/tree/808e6a05e9db02ab946744a331a2ee3f922e4d12) · [AGPL-3.0](https://github.com/TideDra/zotero-arxiv-daily/blob/808e6a05e9db02ab946744a331a2ee3f922e4d12/LICENSE) | Zotero 库和新文摘要向量 → 按入库新近度加权求相似度均值 → 邮件，可选 LLM 解读，支持 Actions | [2026-09-28](https://github.com/TideDra/zotero-arxiv-daily/commit/1752039ad2ec41a97ea8f5e65b0838e995b8c461) 检索修复，[2026-12-01](https://github.com/TideDra/zotero-arxiv-daily/commit/808e6a05e9db02ab946744a331a2ee3f922e4d12) 为保活 | 能利用已有书库，冷启动缺少兴趣信号。先用显式主题，未来把反馈与主题分开。 |
| [paperseek/paperradar](https://github.com/paperseek/paperradar/tree/2431b3ea91e886e2f832200040d97d5c728a6085) · [AGPL-3.0](https://github.com/paperseek/paperradar/blob/2431b3ea91e886e2f832200040d97d5c728a6085/LICENSE)，README 标明 only | 主题订阅 → OpenAlex、Crossref、arXiv、RSS → 主题、书库相似、新近度与元数据预筛 → 可选 LLM、Web、通知 | [2026-06-27](https://github.com/paperseek/paperradar/commit/2431b3ea91e886e2f832200040d97d5c728a6085) 模板配置向导，README 自标原型 | 与本项目重叠最大，支持无模型检索。集成多、变量多。V0.1 集中验证版本追溯、分数分解和证据校验。 |
| [liufeng2317/PaperRadar](https://github.com/liufeng2317/PaperRadar/tree/e017ef2c5f3d5326fc721e7d3722a7eb15a0d0de) · 根目录 LICENSE 与 LICENSE.md 均未取到，授权未确认 | arXiv 与 EarthArXiv → 可选 PDF、MinerU、双语摘要 → 关键词趋势和静态 Pages。未核实个人排序公式 | [2026-05-30](https://github.com/liufeng2317/PaperRadar/commit/e017ef2c5f3d5326fc721e7d3722a7eb15a0d0de) 历史展示，此前含自动日报 | 公开浏览方便，趋势热度不能直接代表个人兴趣。借鉴日期归档，默认报告留在本地。 |
| [KabirBakhshaei/paperradar-agent](https://github.com/KabirBakhshaei/paperradar-agent/tree/53078f4106c841b004a187d7e800c9d2b5a9bc8b) · README 标 MIT，但根目录 LICENSE 返回 404，未核实授权 | arXiv 等来源 → 关键词与本地模型打分、摘要 → Markdown、Discord 或 Slack，支持 Ollama、vLLM | [2026-04-20](https://github.com/KabirBakhshaei/paperradar-agent/commit/53078f4106c841b004a187d7e800c9d2b5a9bc8b) 仅取到一条初始提交 | 本地模型有助于控制外传，需推理资源。基础路径完全跳过推理。 |
| [PaperQA](https://github.com/Future-House/paper-qa/tree/c692d0dfeac4a0296599f7fe21a253a58b7ac12a) · [Apache-2.0](https://github.com/Future-House/paper-qa/blob/c692d0dfeac4a0296599f7fe21a253a58b7ac12a/LICENSE) | 文献 PDF 和元数据 → 解析、索引、向量检索、重排、上下文摘要 → 带引用问答。排序对象是问题相关片段 | [2026-10-26](https://github.com/Future-House/paper-qa/commit/c692d0dfeac4a0296599f7fe21a253a58b7ac12a) 发布流程更新，另有证据摘要维护 | 提供回查路径，全文索引增加成本。先绑定摘要原句与版本，明确证据上限。 |

## 科研产品与数据基础设施

### ResearchRabbit

[数据库说明](https://learn.researchrabbit.ai/en/articles/12454605-the-researchrabbit-database)列出 Semantic Scholar、OpenAlex、Crossref 等来源。[排序帮助](https://learn.researchrabbit.ai/en/articles/12454660-how-researchrabbit-builds-and-ranks-your-map)说明以种子论文扩展引用邻域，邻域中引用数量及引用者影响力参与排名，可分开查看引用和参考文献。[2026-11-05 发布记录](https://www.researchrabbit.ai/releases/major-release-2026-11-05)说明更换种子会重建网络。可核实[服务条款入口](https://www.researchrabbit.ai/terms-of-service)，未核实完整产品的官方开源仓库或代码许可。

适合沿种子找奠基工作，新文可能尚无引文。未来可将“近期相关”和“引文影响”作为独立排序视角，保留种子集合及查询时点。

### Connected Papers

[官方算法说明](https://www.connectedpapers.com/about)指出其连接 Semantic Scholar 论文语料，从种子出发，用共被引和文献耦合衡量相似度，以力导向布局显示邻近论文。共被引指后续文献同时引用两篇论文，文献耦合指两篇论文共享参考文献。可见[产品方案页](https://www.connectedpapers.com/pricing)，未核实近期版本日期、主产品官方代码库或代码许可证。算法页提到的 ODC-BY 指向上游语料。

这种方法能找到彼此没有直接引用的邻居，但图上距离本身无法支持“改进了某方法”的结论。未来应分开存相似、引用和有原句支持的方法关系。

### Semantic Scholar

[Research Feeds](https://webflow.semanticscholar.org/faq/what-are-research-feeds)从个人文件夹学习兴趣，使用对比学习论文向量，将收藏和“不相关”反馈用于推荐。[候选范围](https://webflow.semanticscholar.org/faq/research-feeds-sources)说明来自其语料库最近三个月的作品。另有学术图谱数据服务，[发布接口](https://api.semanticscholar.org/datasets/v1/release/latest)本次返回 `2026-12-15`（动态地址）。[API 协议](https://api.semanticscholar.org/license/)与各数据集 README 分开适用，例如该次 abstracts 集合标注 ODC-BY。未核实整个站点或 Feeds 的官方开源实现与许可，数据发布日期不代表推荐模型更新。

强项是持续学习反馈，独立复现实验还需知道当时候选集。V0.1 先保留候选和打分输入，未来收藏与忽略事件要有发生时间，不能把未读当负例。

### OpenAlex

[构建说明](https://help.openalex.org/data/how-its-built/)与[实体合并说明](https://help.openalex.org/data/works/matching/)描述从 Crossref、DataCite、PubMed、机构仓储等整合记录。[搜索说明](https://help.openalex.org/api/searching/)中作品相关性结合文本与有上限的引文加成，属于检索排序，未据此推断个人兴趣推荐。[ourresearch/openalex-elastic-api](https://github.com/ourresearch/openalex-elastic-api/tree/ff76b7d1ac86d1a400412cc454493b7d51ce9b85) 为 Elasticsearch API 部分，[MIT](https://github.com/ourresearch/openalex-elastic-api/blob/ff76b7d1ac86d1a400412cc454493b7d51ce9b85/LICENSE)，有 [2026-12-20](https://github.com/ourresearch/openalex-elastic-api/commit/ff76b7d1ac86d1a400412cc454493b7d51ce9b85) 提交。[开放政策](https://openalex.org/transparency)说明目录数据采用 CC0，不能外推至论文全文。

优势是跨源标识和关联查询。合并策略和数据修订会改变后来看到的记录。未来接入时保留源 ID 和观察时间，另建实体映射，避免按相似标题直接覆盖历史。

## 对本项目的具体影响

| 哪个问题尚需解决 | V0.1 可交付的证据 | 怎样检验 |
|---|---|---|
| 昨天和今天都出现，算几篇？ | 同源基础 ID、版本快照、批次成员与首次观察时间 | 重放同一页，再输入 v2，检查新增与修订分开计数 |
| 为什么推荐给我？ | 命中字段、主题、权重、时间锚点与排序规则版本 | 固定输入手算分数，换主题后可解释变化 |
| 论文真的声称了这一点吗？ | 原文短引、字段指针、推测标签、缺失值 | 模拟虚构引文，检查拒绝或降级，人工复核语义 |
| 能否用于时序研究？ | 同一时间边界内实际可见的候选与配置 | 后到版本不能改写旧报告。没有曝光和反馈时不声称已可评估推荐准确率 |

这些是设计目标，尚无对照实验。未发现开源授权的项目仅比较公开行为。所有模块独立实现，引用来源不等于引入其代码或继承其许可。
