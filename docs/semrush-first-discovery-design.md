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

## 未决问题的落点（2026-09-17 更新）

设计初稿列出的四个未决问题现已全部有答案，记录于此以免重复讨论。

1. **种子词表来源** → 已固化为 `config/keyword-seeds.json`（51 词 + 含义/用户需求/常见搭配，
   从知识库解析生成）。但它是**便利清单而非白名单**——原文交代该表由三人收集、
   未给遴选标准，因此 `seed_term` 保持自由输入。
2. **Top N 取值** → `shortlist_size` 默认 20，随 rules 一并冻结，可按批次覆盖。
3. **S3 是否可由 agent 执行** → 可以，但必须如实署名。SERP 与 Trends 观测已由 agent 完成多次
   （记 `actor_type=agent`，从不冒充人工）；「打不打得过权威站」仍建议人工复核，
   该判断在 receipt 中单独标注。
4. **三篇缺失文档** → 连同另外六篇共九篇已全部补录进知识库（`00a`–`00i`），
   判据并入 `docs/keyword-selection-standard.md`，其中 J 节的 KD 口径直接改写了 S3 的
   权威站压制判据（看前 N 名高权重域名**密度**，而非只看第一名）。

## 实施后新增的阶段（初稿未含）

- **S0 `keyword source`**：多源收集去重与溯源。初稿假设从种子词发散，
  但《陷阱》第五节明确那样「靠碰运气」，系统做法是收集竞品/补全词再逐个核验。
- **S0b `keyword screen`**：用免费 Trends 在花费指标查询前筛掉死词，**强制对照词**。
- **S2b `keyword family`**：小词→兄弟词→父词结构，kdroi 无法表达「这个词通向哪里」。
- **S2c `keyword levers`**：被拒词的重试方向（换市场 / 加限定词）。

## 两个 schema 缺口及其修复

同一种设计缺陷在两个阶段各出现一次：**无法确立的事实被迫伪装成通过**。

- `market_evidence`：指标缺失只能填 0（会通过 `max_kd<=45`）或凭空造值 → 加入 `unavailable`。
- `serp_verification`：否决项只有通过/否决，无法核验只能填「通过」 → 加入 `unverified`。

两处现已一致：**无法确立者一律不计为通过。**
