# 完整找词闭环技术方案

状态：`implementation-ready`  
目标 Goal：`reddit-opportunity-radar-discovery-goal`  
实现责任：找词-DEBUG  
设计与验收责任：当前设计线程

## 1. 目标与完成定义

“完整执行找词”不是一次搜索，也不是把候选 CSV 送进现有评分流程。MVP 必须能从受控渠道计划开始，经过发现、候选归一化、人工页面复核、关键词簇生成、市场指标验证，最终由机器可计算的 Gate 给出可验收结果。

完整闭环如下：

```text
sources.json
  -> DiscoveryPlan
  -> channel adapters
  -> RawDiscoveryLedger
  -> normalized/deduplicated candidates
  -> waiting_for_page_review
  -> PageReviewReceipt
  -> KeywordClusters
  -> waiting_for_market_gate_rules
  -> MarketGateRulesReceipt
  -> waiting_for_market_evidence
  -> MarketEvidenceReceipt
  -> computed MarketGate
  -> DiscoveryAcceptanceReceipt
```

MVP 允许“自动执行 + 人工 receipt”的混合路径。缺少 OAuth、付费 SEO provider 或人工页面复核时，流程必须进入明确的 `waiting` 状态，不得伪造数据，也不得把“没有执行”记为成功。

## 2. 当前实现与缺口

当前已经具备：

- `collection-plan`：从高优先级 subreddit 和主题词生成手工搜索提示。
- `import-candidates` / `run-mvp --adapter manual`：读取 CSV/JSON 候选。
- `reddit-api-search` 与 `run-mvp --adapter reddit-oauth-search`：使用已获批 bearer token 执行单个 subreddit + query 搜索。
- 候选归一化、Reddit URL canonicalization、去重、排除词、来源字段、评分、机会聚类、人工决策与 MVP acceptance。
- `sources.json` 中已有 25 个 subreddit、16 条固定 queries、主题词、排除词和 `manual_links` 槽位。

完整闭环仍缺少：

| 缺口 | 当前事实 | MVP 要求 |
| --- | --- | --- |
| 配置消费 | `collection-plan` 未统一消费固定 `queries` 和 `manual_links` | 所有启用渠道均编译为带 `query_id` 的不可变计划 |
| 批量执行 | OAuth 只接收一个 subreddit + query；没有统一 runner | 按 plan 执行受支持 adapter，并逐 query 记账 |
| 渠道覆盖 | 只有 manual 与 Reddit OAuth adapter | 至少保留 manual、Reddit OAuth 和公共搜索 receipt 三条受控路径 |
| 原始台账 | 没有“渠道→原始搜索词→候选→结果”的 ledger | 原始结果与规范化候选均能反查 plan/query/source record |
| 人工复核 | 依赖直接编辑候选字段 | 生成待复核包，只消费受控 `PageReviewReceipt` |
| 关键词簇 | 现有聚类面向机会卡，不是独立找词产物 | 从已复核痛点证据生成可追溯关键词簇 |
| 市场证据 | 只检查指标字段是否存在 | 校验 provider/国家/设备/时间/货币，并由结构化阈值计算结果 |
| 阈值 | `pass_threshold` 是自然语言，`status=passed` 由外部预填 | CLI 自行计算 Gate；外部 status 只能作为声明并检查一致性 |
| 续跑 | 没有阶段 checkpoint | 每次运行从已验收 manifest/receipt 继续，避免重抓和静默替换 |
| 渠道 Skill | 仓库没有渠道或候选获取 Skill | 代码稳定后补操作 Skill；Skill 不承载业务规则真相 |
| 端到端验收 | 现有测试止于候选 pipeline / 机会验收 | 增加离线 fixture 全链路、waiting/continue、失败闭合与授权实跑验收 |

## 3. 边界与非目标

MVP 包含：

- Reddit 固定查询、指定 subreddit、manual URL/CSV/JSON、公共 Web Search 结果 receipt。
- Reddit OAuth 在明确授权且 token 可用时执行。
- 页面访问性和内容相关性的人工复核。
- 从证据生成关键词簇。
- search volume、KD、CPC 与人工 SERP 商业意图证据。
- 完整 provenance、manifest、digest 与 acceptance receipt。

MVP 不包含：

- 绕过 Reddit/API/provider 条款的抓取。
- 自动登录、自动破解反爬、任意 URL 抓取或任意 shell/argv 执行。
- 自动代替人判断页面语义、SERP 商业意图或最终立项。
- YouTube、TikTok、Bilibili、Amazon、App Store 等新增渠道的首版实现。
- 定时任务和无人值守常驻采集；它们属于 P2，不能作为闭环成立的前提。

## 4. 深模块与接口

### 4.1 `DiscoveryPlanModule`

唯一职责是把配置和本次运行参数编译成不可变 `DiscoveryPlan`。它消费 `subreddits`、固定 `queries`、`manual_links`、排除词、启用渠道与 locale，不发网络请求。

每个 `QuerySpec` 至少包含：

```json
{
  "query_id": "q_<stable_digest>",
  "channel": "reddit-oauth-search",
  "query": "manual spreadsheet workflow",
  "subreddit": "bookkeeping",
  "country": "US",
  "locale": "en-US",
  "sort": "relevance",
  "timeframe": "year",
  "limit": 10,
  "authorization": "reddit_bearer_token"
}
```

同一配置和参数必须生成相同 `query_id`；`batch_id`、生成时间和计划 digest 位于 plan 顶层。

### 4.2 `DiscoveryRunnerModule`

它是编排入口，只依赖窄接口：

```text
DiscoverySourceAdapter.discover(query_spec, context) -> AdapterResult
```

`AdapterResult` 必须表达 `completed | waiting | failed`，并携带逐 query 计数、错误码和原始记录。异常不得吞掉，不得把空结果自动解释为成功。

`QuerySpec.query` 保留配置中的原始搜索式作为 provenance。Reddit OAuth adapter 可确定性移除 `site:reddit.com/r/<subreddit>` 限定，形成仅用于 API 调用的 `adapter_query`；raw ledger 必须同时记录两者，不能用改写后的词覆盖原始搜索词。

Reddit OAuth QuerySpec 的 `subreddit`、`sort`、`timeframe` 必须使用 allowlist/格式校验，`limit` 必须在 Reddit adapter 的有效范围 `1..25`；不得依赖底层静默截断。每条 query receipt 同时记录原始词、adapter query、sort、timeframe、requested/effective limit、authorization、是否实际执行及结果计数。

MVP adapter：

| Adapter | 输入 | 行为 | 作用及搭配 |
| --- | --- | --- | --- |
| `manual-import` | 受控 CSV/JSON 或 `manual_links` | 只读导入；不联网 | 兜底渠道；与任何自动渠道合并后统一去重 |
| `reddit-oauth-search` | 固定 subreddit + query | 仅在 token 已授权时调用 Reddit Data API | 批量发现；结果必须再进入页面人工复核 |
| `public-web-search-receipt` | 计划模板 + 人工/外部工具导出的 receipt | CLI 不自行搜索互联网，只校验并导入结果 | 补足 Reddit 站内搜索盲区；与 seed/query 派生和人工页面复核搭配 |

后续 adapter（P1）包括 Reddit RSS 和具体 SEO provider。增加新 adapter 不得修改计划、候选、review、market Gate 的核心规则。

公共搜索在 MVP 中是受控 receipt 渠道，不是 CLI 内置的网页搜索器。`discover run` 对该渠道只生成 waiting 状态和 `public-web-search-template.json`；模板列出 batch、plan、上一阶段 manifest digest 以及必须执行的计划内 query_id。外部操作者或工具完成搜索后提交：

```json
{
  "schema_version": "public_web_search_receipt_v1",
  "batch_id": "batch_...",
  "plan_digest": "sha256:...",
  "prior_stage_manifest_digest": "sha256:...",
  "provider": "manual-browser-or-approved-tool",
  "actor": {"actor_type": "human", "actor_id": "local-owner"},
  "observed_at": "2026-08-31T12:00:00+08:00",
  "queries": [
    {
      "query_id": "q_...",
      "results": [
        {
          "source_record_id": "provider-result-1",
          "title": "result title",
          "url": "https://www.reddit.com/r/example/comments/...",
          "subreddit": "example"
        }
      ]
    }
  ]
}
```

receipt 必须恰好覆盖本次仍待执行的 public Web QuerySpec，每个 query_id 只出现一次；query 文本、channel、sort/timeframe 等执行契约从已验收 plan 派生，不信任 receipt 重述。额外或重复 query、重复 source_record_id、非 Reddit canonical result URL、URL 与 subreddit 不一致、空 provider/actor/timestamp、batch/plan/prior-stage digest 不一致均整批拒绝。单个 query 的空 `results` 合法并由 CLI 计算为 `completed_empty`；receipt 不得自报 completed/accepted。导入后 review/access 仍强制重置为 `pending/unknown`，统一复用 canonicalize、exclude、dedupe，并保留与旧候选的全部 `discovery_refs[]`。

每个 query 的 `results` 数量不得超过对应 QuerySpec 的 `limit`；边界由 CLI 验证，receipt 不得用 `effective_limit` 或自报计数扩大计划范围。通过验证的原始 receipt bytes 必须作为固定名称 `public-web-search-receipt.json` 与新阶段 projection 在同一个 staging transaction 中保存，manifest 同时记录 path、MIME、size 和 SHA-256，使后续验收可以从发布目录独立重算；只把 provider/actor 摘要写入 manifest 不构成 receipt provenance。

### 4.3 `CandidateIntakeModule`

复用现有 normalize/canonicalize/dedupe/exclude 能力，但把以下字段提升为闭环必填：

```text
candidate_id
batch_id
query_id
channel
source
source_record_id
original_query
canonical_url
collected_at
review_status
access_status
```

`provenance_complete` 始终由字段计算，不信任序列化布尔值。跨渠道相同 canonical URL 只保留一条候选，但保留全部 `discovery_refs[]`，避免去重时丢失渠道和查询贡献。

运行时 manual CSV/JSON 若未携带 plan 内 query id，runner 必须根据受控 canonical context（channel、original query/discovery method、subreddit）生成稳定 `q_<sha256>`；外部自报 query id 只有与计算值一致时才可接纳。discovery 阶段不得信任输入自报的 `reviewed/accessible`，统一重置为 `pending/unknown`，后续只能由 `PageReviewReceipt` 改变。

### 4.4 `PageReviewModule`

runner 完成发现后必须停止在 `waiting_for_page_review`，生成 `page-review-template.json`。人工或受控 UI 只能提交 `PageReviewReceipt`：

```json
{
  "schema_version": "page_review_receipt_v1",
  "batch_id": "batch_...",
  "plan_digest": "sha256:...",
  "reviewer": {"actor_type": "human", "actor_id": "local-owner"},
  "reviewed_at": "2026-08-31T12:00:00+08:00",
  "items": [
    {
      "candidate_id": "cand_...",
      "access_status": "accessible",
      "review_status": "reviewed",
      "summary": "short evidence summary",
      "relevance": "relevant"
    }
  ]
}
```

receipt 必须覆盖本阶段声明的候选集合；额外 candidate、batch/digest 不一致、缺 reviewer/timestamp、summary 超限均拒绝。人工复核不保持常驻进程。

进入 page review 前，候选必须具有由 canonical Reddit URL 确定性计算的 `candidate_id`；同一 canonical URL 在同一或不同渠道中保持同一 id，batch 仍由 receipt 单独绑定。page-review receipt 必须恰好覆盖当前候选集合，每个 candidate_id 一次。字段关系固定为：`accessible + reviewed + relevant|irrelevant`，或 `unavailable|restricted + unavailable + unknown`；summary 为非空短证据。receipt 不得改写 title、URL、query/channel lineage。通过验证的原始 receipt bytes 与更新后的候选 projection 在同一 staging transaction 中保存。

只有旧阶段的未完成义务恰好为 `page_review` 时才能消费 page-review receipt；仍有 source credentials、source receipt、manual input 或 query expansion 时不得用提前复核跨过发现 Gate。若复核后没有任何 `accessible + reviewed + relevant` 候选，进入 `waiting_for_expand_query_plan`；否则生成受 manifest 管理的 `keyword-cluster-template.json` 并进入 `waiting_for_keyword_cluster_receipt`。

page-review 新阶段必须是可独立迁移和重验的完整 evidence projection：保留被消费的 `page-review-template.json`、原始 `page-review-receipt.json`，以及存在时的 `public-web-search-receipt.json`，并为每个本地文件记录可重算 descriptor。已消费模板的 binding 移入 prior-stage lineage，不得继续作为当前 stage 的 active binding；当前顶层只保留仍待消费的 keyword-cluster template binding。任何带当前相对 path 的 input artifact 都必须在本阶段目录真实存在，不能留下指向缺失文件的 descriptor。

### 4.5 `KeywordClusterModule`

仅使用 `reviewed + accessible + relevant` 的证据生成 `KeywordCluster[]`。Python CLI 不解释自然语言含义，也不自行猜测 primary keyword、intent 或 pain statement；人工、工作台或受控 Skill 读取 `keyword-cluster-template.json` 后提交 `KeywordClusterReceipt`，CLI 只执行 schema、引用、归组和 provenance Gate。建议器可以使用 LLM，但其输出只是受控 receipt，不能越过证据集合或自报通过。

每个 cluster 至少包含：

```text
cluster_id, primary_keyword, variants[], intent, pain_statement,
candidate_ids[], query_ids[], channels[], locale, generated_at
```

`candidate_ids` 少于 1、证据不存在或 locale 混用时拒绝产出。

`KeywordClusterReceipt` 必须绑定 batch、plan 和 prior-stage manifest digest，并为每个 cluster 提供 `primary_keyword`、`variants[]`、受控 intent、`pain_statement` 与 candidate_ids。每个 candidate_id 必须来自模板中的 relevant evidence；计划外 candidate、空 cluster、跨 locale、重复 primary keyword、无证据 variant 或未被任何 cluster 引用的 relevant candidate 均失败。CLI 可对大小写、空白和站点限定做确定性规范化，但不得新增同义词或改变用户含义。

MVP receipt 结构如下；`keyword_evidence` 显式声明每个词由哪些候选支持，使 CLI 不需要从标题或摘要推断语义：

```json
{
  "schema_version": "keyword_cluster_receipt_v1",
  "batch_id": "batch_...",
  "plan_digest": "sha256:...",
  "prior_stage_manifest_digest": "sha256:...",
  "author": {"actor_type": "skill", "actor_id": "candidate-keyword-cluster"},
  "generated_at": "2026-08-31T12:00:00+08:00",
  "clusters": [
    {
      "primary_keyword": "client document reminder software",
      "variants": ["document reminder app"],
      "intent": "commercial",
      "pain_statement": "Teams repeatedly chase clients for missing documents.",
      "candidate_ids": ["cand_..."],
      "keyword_evidence": [
        {"keyword": "client document reminder software", "candidate_ids": ["cand_..."]},
        {"keyword": "document reminder app", "candidate_ids": ["cand_..."]}
      ]
    }
  ]
}
```

`keyword_evidence` 必须恰好覆盖 primary keyword 与全部 variants；每项 candidate_ids 是 cluster candidate_ids 的非空子集，且一个 cluster 内全部 keyword evidence 的 candidate_ids 并集必须恰好等于 cluster candidate_ids，不能用未支持任何关键词的“挂名候选”满足覆盖 Gate。全部 relevant candidates 至少被一个 cluster 引用，跨 cluster 重用允许但必须在每个 cluster 内显式进入某个 keyword evidence。CLI 对 keyword 只做 Unicode trim、内部空白折叠与 casefold 去重；`cluster_id = kwc_<sha256(country + NUL + locale + NUL + normalized primary keyword)>` 由 CLI 计算，receipt 不能自报覆盖。intent 使用固定 allowlist `informational|commercial|transactional|navigational|local|mixed`。

成功后原子发布并保留完整证据链：raw、reviewed candidates、public/page/keyword templates 与 receipts（存在者）、`keyword-clusters.json` 和首份 `market-evidence-template.json`；进入 `waiting_for_market_gate_rules`。这份初始市场模板只列 cluster id、exact keywords、country/locale 和待填写 metric slots，不包含 rules，也不自行生成 search volume、KD、CPC 或 SERP 结论。

### 4.6 `MarketEvidenceModule` 与 `MarketGateModule`

市场证据通过 adapter/receipt 导入，不写死特定付费 provider。每项 metric 必须绑定 `cluster_id + exact keyword + country + device + observed_at + provider`；CPC 额外需要 currency。SERP 商业意图保持人工 receipt。

阈值必须先于市场数据独立登记，不能和 evidence 在同一份事后 receipt 中自报“已预登记”。keyword cluster 阶段首先等待 `MarketGateRulesReceipt`；该 receipt 绑定 batch、plan、prior-stage manifest、author 与 timezone-aware `registered_at`，并保存业务模型和结构化规则。CLI 验证后原子保存原始 receipt、计算 `rules_digest`，重新发布仍为空指标的 market-evidence template；只有这个带 rules digest 的模板才能进入市场数据采集。

`MarketGateRulesReceipt` 只允许以下精确字段：`schema_version=market_gate_rules_receipt_v1`、`batch_id`、`plan_digest`、`prior_stage_manifest_digest`、`author={actor_type,actor_id}`、timezone-aware `registered_at`、非空且不超过 300 字符的 `business_model`，以及 `rules`。receipt 不得自报 `rules_digest`、`status` 或 `pass`；原始 JSON 的顶层、`author` 和 `rules` 任一对象含重复 key 也必须整批拒绝，不得依赖解析器的 last-value-wins 行为。CLI 对 canonical rules JSON 计算 `rules_digest=sha256:...`，并将原始 `market-gate-rules-receipt.json`、新的 active market template binding 与所有旧 evidence 一起原子发布。该阶段状态是 `stage=market_gate_rules`、`state=waiting_for_market_evidence`，不产生任何 passed/failed 结论。

因初始市场模板与登记规则后的模板逻辑名称相同但 bytes 不同，发布时必须将被消费的旧模板另存为固定的阶段归档名（例如 `market-evidence-template.keyword-stage.json`），并让 `prior_stage.artifacts` 指向该真实文件；新的 `market-evidence-template.json` 只由当前 active binding 寻址。当前目录中新旧模板的 path、size 和 SHA-256 都必须可独立重算，不得让历史 descriptor 指向已被覆盖的同名文件。

CLI trust boundary：receipt 的 `actor`/`reviewer`/`author` 字段是 provenance 声明，不是 CLI 对真实主体的认证。CLI 只校验字段类型、绑定关系和证据完整性；主体真实性由受控 Skill、Workbench `DecisionReceipt` 或调用方负责。不得引入伪安全的硬编码身份校验，也不得把声明字段解释为用户已授权。真实批次应准确记录实际使用的 Skill actor，但这不改变上述边界。

自然语言 `pass_threshold` 被替换为结构化规则：

```json
{
  "min_search_volume": 100,
  "max_kd": 45,
  "min_cpc": 0.5,
  "cpc_currency": "USD",
  "required_serp_intents": ["commercial", "transactional"],
  "metric_freshness_days": 30,
  "keyword_scope": "all_exact",
  "logic": "all"
}
```

Gate 逐规则计算，输出 `checks[]` 和最终 `passed | failed`。输入中的自报 `status` 不参与判定；如存在且与计算结果不一致，验证直接失败。

MVP rule receipt 只允许：search volume 为非负整数阈值，KD 为 `0..100`，CPC 为非负数并绑定三字母 currency，freshness 为 `1..365` 天，SERP intents 使用受控 allowlist，`keyword_scope=all_exact`、`logic=all`。规则值由 author 决定，Python CLI 不从自然语言或项目评分推断数值。后续每项 market evidence 的 `observed_at` 必须不早于 `registered_at`。

P0-4b 的 `MarketEvidenceReceipt` 是完整证据 receipt，不是可部分补写的 patch。顶层只允许：`schema_version=market_evidence_receipt_v1`、`batch_id`、`plan_digest`、`prior_stage_manifest_digest`、`rules_digest`、`author={actor_type,actor_id}` 和 `items[]`。`items[]` 必须恰好覆盖模板中每个 `cluster_id + exact_keyword`，每组合一次，无额外、缺失或重复项。原始 JSON 的任一 object 含重复 key、NaN 或 Infinity 都整批拒绝。

在消费 market receipt 前，P0-4b 必须重跑前序阶段的语义 Gate，不能只校验当前顶层 descriptor。尤其，只要存在 `public-web-search-receipt.json`，就必须重验 receipt 的 batch/plan/prior digest、provider/actor/observed_at、查询精确覆盖、QuerySpec limit、source record 与 raw/candidate lineage，并与历史 manifest 的 receipt summary 一致。攻击者即使同时替换 public receipt、顶层 descriptor、market template binding 和当前 manifest digest，也必须因历史语义不一致而失败且不发布 output。

每个 item 只允许 `cluster_id`、`exact_keyword`、`search_volume`、`keyword_difficulty`、`cpc` 和 `serp`：

- `search_volume={value,provider,country,device,observed_at}`：`value` 为非负整数。
- `keyword_difficulty={value,provider,country,device,observed_at}`：`value` 为 `0..100` 的有限数。
- `cpc={value,currency,provider,country,device,observed_at}`：`value` 为非负有限数，`currency` 必须与预登记规则一致。
- `serp={intent,provider,country,locale,device,observed_at,reviewer,ads_visible,commercial_result_count,result_summary,counterevidence}`：`intent` 使用既有 allowlist，`reviewer={actor_type,actor_id}`，`ads_visible` 为 boolean，`commercial_result_count` 为非负整数，摘要与反证文本均为非空短文本。Python 不从这些文本推断 intent。

`provider`、actor 和 reviewer 字段必须非空且受长度限制；`country/locale` 必须等于模板；`device` 只允许 `all|desktop|mobile`。CLI 在导入时生成 timezone-aware `evaluated_at`；所有 `observed_at` 必须在 `registered_at..evaluated_at` 内，且不超过 `metric_freshness_days`。时效性必须用绝对时间计算，不依赖字符串时区或 receipt 自报“新鲜”。

CLI 针对每个 exact keyword 计算 search volume `>= min`、KD `<= max`、CPC `>= min`且货币一致、SERP intent 属于 required allowlist，以及四类证据的时效性 checks。`keyword_scope=all_exact` 与 `logic=all` 表示任一 exact keyword 的任一 check 失败时总 Gate 失败。`market-gate.json` 固定记录 `rules_digest`、market evidence receipt digest、`evaluated_at`、稳定 `checks[]` 和 CLI 计算的 `outcome=passed|failed`；receipt 不得出现 `status/pass/outcome/checks/evaluated_at`。

导入成功后原子保存原始 `market-evidence-receipt.json` 和 `market-gate.json`。被消费的带规则模板必须另存为 `market-evidence-template.rules-stage.json`，历史 descriptor 指向真实归档，顶层不再保留已消费的 active template binding。新阶段为 `stage=market_gate`、`state=ready_for_acceptance`、`waiting_for=discovery_acceptance`、`required_next_steps=[discovery_acceptance]`；Gate 的 failed 是有效业务结果，不是 schema 失败。

### 4.7 `DiscoveryAcceptanceModule`

只有全部阶段 manifest、digest、schema、batch、plan、receipt 与 Gate 一致时才签发 `DiscoveryAcceptanceReceipt`。Gate passed 映射为最终 `accepted`，Gate failed 映射为最终 `rejected`；两者都是“闭环执行完成”的可验收业务结果。schema/digest/证据链错误才是技术失败。进程 exit code 为 0 仍不是完成证明。

P0-5 的 `discover accept` 必须是独立只读验收器，不能直接抄写 market-stage manifest 中的 outcome。它从发布目录重读原始 market receipt、market Gate、rules receipt、public/page/keyword receipts、raw/candidates/clusters 和两份市场模板归档，重算每个本地 artifact 的 size/SHA-256、所有 manifest/projection digest、exact keyword 覆盖、规则 digest 与 Gate checks。Gate 必须使用已发布 `market-gate.json.evaluated_at` 重算并与原文 bytes 精确一致，不重跑任何网络请求。

`DiscoveryAcceptanceReceipt` 至少固定记录：`schema_version=discovery_acceptance_v1`、`batch_id`、`plan_digest`、`source_config_digest`、`market_stage_manifest_digest`、`rules_digest`、`market_evidence_receipt_digest`、`market_gate_digest`、`market_gate_evaluated_at`、CLI 生成的 timezone-aware `issued_at`、`outcome=accepted|rejected`、稳定 `checks_digest`、当前完整 artifact descriptor projection 的 `evidence_artifacts_digest`，以及每个必需 receipt/artifact 的名称与 digest 索引。它不复制自然语言评分，也不将 exit code 当成证据。

验收文件必须先在同目录 staging 写入并重读验证，再原子发布到精确 `--output` 文件；已存在目标、任一父级/目标 symlink、绝对或 `..` 越界引用、重复 JSON key、未知 artifact、历史 summary/descriptor 矛盾、重签后的 receipt/Gate/manifest 不一致均必须非 0 且不留下 output。在注入相同 `issued_at` 的测试中，同一已验收 market stage 必须生成完全相同的 acceptance bytes。

## 5. CLI 外部接口

CLI 采用一个顶层 `discover` 命令隐藏内部模块：

```text
python3.11 -m src.reddit_radar.cli discover plan ...
python3.11 -m src.reddit_radar.cli discover run ...
python3.11 -m src.reddit_radar.cli discover continue ...
python3.11 -m src.reddit_radar.cli discover accept ...
```

### `discover plan`

- 输入：`--sources`、`--batch-id`、`--channels`、`--country`、`--locale`、`--output-dir`。
- 输出：`plan.json`、`manifest.json`。
- Gate：未知渠道、同一发布位置或同一历史根内的重复 batch、空计划、无效配置、任意路径越界均非 0；MVP 不扫描其他任意目录来推断全机唯一性。

### `discover run`

- 输入：`--plan`、`--output-dir`，以及固定的 typed provider options。
- 不接受任意 command、argv 或 URL。
- 输出：`raw-discovery.jsonl`、`candidates.json`、`stage-manifest.json`。
- 缺授权或需要人工输入时返回结构化 waiting receipt；waiting 不是失败，也不是完成。

### `discover continue`

- 输入：`--run-dir`、`--receipt-kind page-review|public-web-search|keyword-cluster|market-gate-rules|market-evidence`、`--receipt`、`--output-dir`。
- 只消费上一阶段 manifest 明确允许的 receipt。
- `--run-dir` 始终只读；续跑把完整的新阶段 projection 发布到新的 `--output-dir`，不得就地覆盖或补写旧阶段。
- 阶段输出先写 staging，经 schema/digest/Gate 验收后原子发布；外部修改旧阶段文件必须失败。
- public Web continue 重新验收旧 `raw-discovery.jsonl`、`candidates.json`、`stage-manifest.json` 的 size/digest/schema/batch/plan 关系，合并 receipt 记录后发布新的完整 raw/candidates/manifest，并保留 prior-stage lineage。
- continue 必须从已验收的 credentials、逐渠道状态、逐 query receipt、raw/candidate counts 重新计算全部 obligations；不得直接继承或从可自由改写的旧 `required_next_steps` 猜测。尤其 `credentials.status=missing` 时，OAuth channel/query receipt 必须保持未执行并且新阶段必须继续包含 `source_credentials`。credentials、channel、query receipt、counts、pending_channels、required_next_steps、state/waiting_for 任一关系矛盾都在发布前失败。

### `discover accept`

- 输入：`--run-dir`、`--output`。
- 只读重验所有 artifacts，不重跑网络请求。
- 证据链完整时输出 `discovery-acceptance.json`；Gate passed 输出 `accepted`，Gate failed 输出 `rejected`。缺证据、schema/digest 失配或 Gate 无法重算才返回非 0。

## 6. 状态机与退出语义

```text
planned
  -> discovering
  -> waiting_for_source_receipt | waiting_for_page_review
  -> waiting_for_keyword_cluster_receipt
  -> clustering
  -> waiting_for_market_gate_rules
  -> waiting_for_market_evidence
  -> validating_market
  -> accepted | rejected | failed | cancelled
```

- `waiting`：本次进程安全退出，manifest 中给出 `waiting_for`、允许的 receipt kind 和下一条固定命令。
- `required_next_steps` 从全部未完成义务推导：已有候选需要 `page_review`，缺 manual 输入或有未解析 manual 记录需要 `manual_input`，未实现/未执行渠道需要 `source_receipt`，缺 provider 凭据需要 `source_credentials`，已执行查询但全部为空需要 `expand_query_plan`；页面复核通过后需要 `keyword_cluster_receipt`。可同时存在多项；发现阶段单值顶层 `waiting_for` 按 `source_credentials > source_receipt > manual_input > expand_query_plan > page_review` 选择，页面复核完成后才允许进入 keyword cluster receipt Gate，不能隐藏其他义务。
- `failed`：配置、授权调用、schema、digest 或内部错误；不得留下可被误认的已发布下一阶段产物。
- `rejected`：流程完整，但市场 Gate 不达标；这是有效业务结果。
- `accepted`：所有证据与 Gate 通过。
- `cancelled`：保留已验收 checkpoint，临时输出隔离，不接纳 late output。

## 7. Artifact 与 provenance

```text
data/discovery/<batch-id>/
  plan/plan.json
  plan/manifest.json
  collection/raw-discovery.jsonl
  collection/candidates.json
  collection/stage-manifest.json
  review/page-review-template.json
  review/page-review-receipt.json
  review/reviewed-candidates.json
  clusters/keyword-clusters.json
  market/market-evidence-template.json
  market/market-gate-rules-receipt.json
  market/market-evidence-receipt.json
  market/market-gate.json
  acceptance/discovery-acceptance.json
```

manifest 至少记录 schema version、batch id、stage、plan digest、已物化 input artifact digests、output artifact digests/sizes、adapter versions、counts、state、waiting_for、started_at/finished_at。计划阶段尚未物化的 `sources.json` 只能记录为明确命名的语义 `source_config_digest`，不得伪装成 run-dir 内 artifact；后续阶段的真实 artifact 路径全部为 run-dir 相对路径，禁止 `..`、绝对路径和符号链接越界。

## 8. P0 / P1 / P2 推进顺序

LoopX fine-grained 模式一次只放行一个当前实现 Todo；下列是路线图，不代表并行施工授权。

### P0：闭环主路径

1. 计划契约：实现 `discover plan`，统一消费固定 queries、subreddits、manual_links 与渠道配置。
2. 发现契约按 fine-grained checkpoint 顺序实现：
   - P0-2a：`discover run` 的离线 manual-import 纵向切片；允许由 typed `--manual-input` 提供 CSV/JSON，并让没有预置 `manual_links` 的 manual-only plan 进入明确的 `waiting_for_manual_input`，而不是空计划失败。
   - P0-2b：Reddit OAuth adapter；逐 QuerySpec 执行、限流、授权 waiting/failure、raw ledger 与 provenance。
   - P0-2c：public Web Search receipt 模板与受控导入；CLI 本身不搜索互联网。
   - 三个切片最终统一生成 raw ledger、候选和阶段 manifest；任一未实现渠道都不得被静默跳过。
3. 人工复核与关键词簇：先实现 page-review waiting/continue 与 receipt 校验，再由人工/Skill 提交 keyword-cluster receipt；CLI 不自行解释含义。
4. 市场 Gate 按细粒度顺序实现：
   - P0-4a：先导入 `MarketGateRulesReceipt`，锁定结构化阈值并生成带 `rules_digest` 但指标全空的市场证据模板。
   - P0-4b：再导入 `MarketEvidenceReceipt`，评估完整性、时效性、货币和 SERP 意图，由 CLI 按预登记规则计算 Gate。
5. 端到端验收：实现 `discover accept`、离线 fixture、失败闭合和授权实跑验收脚本。

### P1：渠道完善与可操作性

1. Reddit RSS adapter；公共页面仍须遵守访问策略和速率限制。
2. 具体 SEO provider adapter；密钥只来自环境/凭据层，不进入 artifact。
3. 候选数据获取 Skill、各渠道 Skill 和人工 receipt Skill；Skill 只编排固定 CLI。
4. 跨批次查询覆盖率、渠道贡献率和关键词 lineage 报告。

### P2：工作台和自动化

1. 在 Workbench contract 冻结后接入插件 Adapter 与声明式 views。
2. 按策略增加定时运行、恢复、通知和历史投影。
3. 评估 YouTube/TikTok/Bilibili/Amazon/App Store 等新 adapter。

## 9. 验收 Gate

### 合同测试

- 相同输入产生相同 `query_id`、candidate canonical URL 和 cluster id。
- 未知字段可按 schema policy 处理，缺必填字段必失败。
- batch/digest/schema/path 任一不一致均失败闭合。
- 去重后仍保留所有 discovery refs。

### Adapter 测试

- 每个 adapter 都有 completed、waiting、failed、empty 四类 fixture。
- OAuth 单测不访问网络；live test 必须显式 opt-in 且不记录 token。
- public Web receipt 不能提交计划外 query/result。

### 状态与续跑测试

- `run -> waiting -> restart -> continue -> next waiting/completed` 可重现。
- waiting 期间旧阶段文件被改动，continue 必须拒绝。
- 非当前 stage receipt、重复 receipt、late output、cancel 后输出均拒绝。

### 市场 Gate 测试

- search volume、KD、CPC、SERP intent 与 freshness 每条规则有边界用例。
- CLI 必须从数值和枚举计算 pass/fail，不接受只有 `status=passed` 的输入。
- provider、keyword、country、device、currency 或 observed_at 缺失时失败。

### MVP 完成验收

只有同时满足以下条件，LoopX Goal 才能标记完成：

1. 离线端到端 fixture 从 plan 跑到 accepted，并有完整 manifest/digest。
2. waiting/continue、rejected、failed、cancelled 均有测试证据。
3. 至少一个经授权的真实批次执行 3 个以上 QuerySpec，并包含“一个网络发现渠道 + 一个人工/receipt 渠道”。
4. 所有保留候选具有 batch/query/channel/source lineage，重复 URL 不丢 discovery refs。
5. 每个进入市场验证的 cluster 均有真实 metric receipt 和人工 SERP receipt。
6. `discover accept` 独立重验后通过；现有 `run-mvp`、review、acceptance 回归测试不退化。
7. 操作文档明确自动化边界，不宣称公共搜索与人工复核是全自动采集。

若真实 provider 凭据不可用，代码与离线 fixture 可以验收，但 Goal 保持 `waiting_for_authorized_live_evidence`，不得宣称完整功能已经落地。

## 10. 实现交接规则

- 找词-DEBUG 每次只实现当前 LoopX Todo 指定的一个纵向切片。
- 不修改 Workbench Adapter seam；完整找词首先属于 Radar Python CLI 领域层。
- 复用现有 intake、canonicalization、gates 和 manifest 逻辑；避免复制一套平行规则。
- 每次交付必须回报：改动文件、测试命令与结果、未通过项、artifact 示例、是否触发网络、是否使用真实数据。
- 当前设计线程只做契约审查、独立测试与 LoopX Todo 推进，不代写实现代码。
