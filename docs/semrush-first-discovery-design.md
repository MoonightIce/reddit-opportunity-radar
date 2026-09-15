# Semrush 优先的找词链路设计

状态：设计，未实现。
依据：`docs/keyword-selection-standard.md`（方法论提取）与
`docs/ev-buyer-decision-batch-outcome.md`（现有链路失败的实证）。

## 为什么要改

现有链路从 Reddit 痛点反推关键词，再事后验证市场。EV 批次证明这条路命中率很低：
痛点真实，但三个词的月搜索量只有 140 / 50 / 20。**Reddit 讨论热度不等于谷歌搜索量。**

新链路从「确有搜索量」的池子里挑，Reddit 降级为验证源而非发现源。

## 链路对比

```
现有：  sources.json(subreddit/query) → Reddit/公开搜索发现 → 页面复核
        → 关键词簇 → 冻结规则 → 市场证据 → 验收

新：    种子词族(工具后缀 × 领域) → Semrush 导出 → 计算 kdroi 并排序
        → SERP 四项否决核验 → [Reddit 痛点验证] → 验收
```

## 阶段契约

### S1 `keyword plan` — 种子词计划

输入：种子词族配置（工具后缀词表 + 领域限定 + 国家/语言）。
输出：`keyword-plan.json`，每个种子一条 `SeedSpec`，含稳定 `seed_id`、
预登记的筛选阈值与 `rules_digest`。

阈值在此冻结，早于任何指标进入——沿用现有 `market_gate_rules` 的先冻结后取证语义。
默认取 `docs/keyword-selection-standard.md` 的 KD 0–29、CPC ≥ 0.1，并显式记录出处。

### S2 `semrush import` — 批量导入与排序

**关键改动：接收 Semrush 的 CSV/XLSX 导出，而非逐词手填。**

方法论本身的工作流就是「UI 里设好筛选 → 导出 → 表格里算」。一次导出即数百行，
彻底避开 EV 批次里「9 个数字靠人工抄」的瓶颈。

CLI 职责：
- 校验导出文件的列（Keyword / Volume / KD / CPC）与国家、设备、货币、观测时间
- 按冻结阈值筛选
- 计算 `kdroi = volume × cpc / kd`，降序排序
- 产出 `ranked-keywords.json` 与 `shortlist.json`（取 Top N）

CLI 不解释关键词含义，只做校验、计算与排序。

### S3 `serp verification` — 四项硬否决

对 shortlist 逐词核验，每条都是否决项（出自方法论第 1 步）：

1. **权威站压制** — 首页第一名是否为打不过的权威站
2. **更常见说法** — 真正常用的表达是否 KD 暴涨
3. **内页 / 首页** — 结果是内页则易于优化
4. **季节性** — Google Trends 是否平稳

外加方法论第 1 步的**变现门槛**：能否放广告或接支付。

产出 `serp-verification.json`，每词 pass/veto 与理由。

### S4 `reddit validation` — 痛点验证（降级为可选后置）

对通过 S3 的词，在 Reddit 检索是否存在真实未满足的痛点。
这是 Radar 相对方法论的增量价值：**有量的词未必有未被满足的需求**。
不作为发现入口，只回答「值得做的词里，哪些现有工具还没做好」。

### S5 `accept` — 验收

复用现有 `discovery_acceptance` 的只读重验与签发语义，无需重写。

## 必须先修的两个 schema 缺口

### 缺口一：无法表达「provider 无数据」

`market_evidence` 要求 KD 为 0–100 有限数。真实 Semrush 会返回「不可用」
（EV battery state of health 即是）。填 0 会制造虚假通过，填 100 是凭空造值。

修法：指标值允许 `{"status": "unavailable", "provider": ..., "observed_at": ...}`，
且 `unavailable` 在任何阈值检查中一律判为**不通过**，绝不视为通过。

### 缺口二：Gate 是二元判定，承载不了 kdroi 排序

方法论的主要输出是「先做哪个」，而 MarketGate 只能回答「达不达标」。

修法：S2 产出排序本身即为一等产物（`ranked-keywords.json`），
Gate 仍做阈值判定，但排序不再依附于 Gate。

## 可复用的部分

现有 8,280 行里大部分不需要重写：

- receipt 的 digest 绑定、阶段间 `prior_stage_manifest_digest` 链
- 原子发布到新目录、`waiting_for_*` 状态机
- `discovery_acceptance` 的只读重验与签发
- `page_review` 在 S4 仍可直接复用
- `candidate_identity` 的稳定 ID 规则

需要新建的只有 S1 的种子计划、S2 的导出导入与排序、S3 的四项否决记录。

## 未决问题

1. **种子词表来源**：方法论的 51 个工具后缀词已内联于知识库第 1 步，是否直接固化进
   `config/`，还是每批次由用户指定领域 + 后缀子集。
2. **Top N 取值**：shortlist 截断规则未定。
3. **S3 是否可由 agent 执行**：SERP 观测 agent 可做（EV 批次已验证），
   但「打不打得过权威站」是商业判断，可能仍需人工确认。
4. **三篇缺失方法论文档**（《Semrush 陷阱》《保小图大》《再聊小词》）中的判据尚未纳入，
   其中《陷阱》一篇涉及「数值好看但实际做不了」的识别，应在 S3 定稿前补齐。
