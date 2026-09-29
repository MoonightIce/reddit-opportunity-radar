# 本项目实测推翻的（2026-09）

以下每条都有落盘证据，位置在 `data/raw/` 对应批次。

## 一、KD 换一家就变 30 分，而且校准不了

同十个词，DataForSEO Labs 对 Semrush（2026-09-29，美国）：

| 关键词 | DataForSEO | Semrush | 差 | Semrush 说需要的引荐域名 |
| --- | ---: | ---: | ---: | ---: |
| keyboard test | 24 | **70** | +46 | — |
| unit converter | 24 | **69** | +45 | 48 |
| video to gif | 26 | **69** | +43 | 100 |
| click test | 19 | **61** | +42 | 123 |
| wire size calculator | 9 | **40** | +31 | — |
| webcam test | 40 | **68** | +28 | **266** |
| password generator | 55 | 79 | +24 | — |
| headphone test | 3 | 23 | +20 | — |
| standard bathtub size | 3 | 18 | +15 | — |
| diamond painting | 45 | **37** | **-8** | — |

中位差 +30，范围 **-8 ~ +46**。**不是固定偏移，是 54 分的散布，无法换算。**

**后果**：用 `KD ≤ 29` 筛过的词几乎全是假阳性。
`unit converter` 实际 69、`click test` 61、`video to gif` 69、`keyboard test` 70。

**哪家对**：Semrush 的数与实际页面一吻合——它说 `webcam test` 要 266 个引荐域名，
而那条 SERP 上确实站着八九个专用工具站。DataForSEO 的 KD 与页面一系统性不符。

> **规则：KD 以 Semrush 为准。不要混用两家的数，也不要试图换算。**
> DataForSEO 的 KD 只可用于同一批内部的相对排序，不可与阈值比较。

搜索量也有出入但没这么离谱：`password generator` DFS 301K / Semrush 823K，
`webcam test` DFS 90.5K / Semrush 49.5K，`video to gif` 两家都是 110K。

## 二、Google Trends 报的是占比，不是搜索次数

`absolute-volume-check-2026-09-21`，十个词，Trends 说法跑前预登记：

```
中位：Trends +31%   绝对量 -12%
上涨：Trends 7/10   绝对量 3/10
```

`running shoes` Trends +66% / 绝对量 **-52%**（反转 118pp）；
`how to unclog a drain` Trends +283% / 绝对量 **-12%**（误差 295pp）。

**Trends 的百分比永远不能当销量读。** 同期组间比较（共享分母）仍然成立。

## 三、低 KD + 简单工具 = 危险信号

与哥飞「陷阱 3」同源的另一种形态：这类 SERP 不是被少数权威站占据，
而是被**大量小型专用站**占据，每个外链都弱，所以 KD 算出来极低，实际极难打。

`headphone test` KD 3 / 页面一八个专用站含精确匹配域名 `headphonetesting.com`，最老域名 1997。

## 四、批量指标筛不了这类词

只有人工看页面一有用（`keyword serp-scan`）。这是这套打法的速度上限，
不是可以优化掉的工程问题。

## 五、n=3 不能下结论

三次重犯同一错误：看一个 SERP 宣布「没有工具站」（实际十个）；
看三个词宣布「实时数据在涨」（n=15 时是平的）；
按 Trends 宣布「消费意图在涨」（绝对量里在跌）。
**每次都是先有结论，再取到正好符合的小样本。**

## 六、可用与不可用的工具

| | 状态 |
| --- | --- |
| Semrush | ✅ 用户 Chrome 登录后，CDP 可驱动。KD/量/意图/趋势/竞争密度 |
| AITDK 扩展 | ✅ 仅 SERP 自动标注（月访问 + 域名注册年份）。侧边栏/popup 要点工具栏，CDP 碰不到 |
| DataForSEO | ✅ 量/CPC/ranked_keywords 可用；**KD 不可用**（见第一条）|
| Keyword Planner | ✅ 免费不限量，需人工导出一次 |
| **SimilarWeb** | ❌ `/website/*` 路径恒 403（CloudFront），**登录后依然 403**，走搜索框也一样 |
