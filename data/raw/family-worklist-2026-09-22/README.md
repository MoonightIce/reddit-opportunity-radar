# family-worklist-2026-09-22 — 三个连贯词族的待查清单

候选来自「语法框架 × 自动补全 a–z」展开，**不是按品类挑的**。

这次会话测出来关于我自己的唯一可靠事实：直觉在这个问题上没有信息量。
四个方向假设全死，凭感觉切的分组四个错三个，七个我认为有机会的品类每个都已有
5–10 个在位工具。所以这一轮我只提供**语法框架**，槽位由 Google 填，
哪个框架成立由「实际枚举出多少个不同实体」决定。

## 三个家族

| 家族 | 词数 | 框架 | 形状 |
| --- | ---: | --- | --- |
| `replacement_timing` | 435 | how often should i replace my ___ / when should i replace my ___ | 具体间隔，按型号不同；驱动耗材复购 |
| `standard_dimensions` | 248 | what is the standard size of a ___ | 一张尺寸表；事实不变，商业意图弱 |
| `passenger_capacity` | 39 | how many fit in a ___ | 按车型的载客量；小但极连贯 |
| **合计** | **722** | | |

两个替换周期的框架合并成一个家族——它们是**同一件事的两种问法**。

## 被丢掉的高分框架，以及为什么

得分排名和可用性基本相反，所以没有照搬：

- **`difference between ___ and ___`（238 分，最高）** — 语法通配符，不是家族。
  补全横跨 `xylem and phloem`、`race and ethnicity`、`catholic and christian`、
  `and and as well as`。它枚举的是整个英语。
- **`how to fix a ___`（163 分）** — 发散，且混入 YMYL：
  `dislocated shoulder`、`stye`、`yeast infection`。
- **`what to look for when buying a ___`（157 分）** — 连贯，但它是 best X 的近亲，
  而 `absolute-volume-check-2026-09-21` 测出导购词在跌
  （`best coffee maker` -28%、`best running shoes` -12%）。

**分数量的是枚举广度，不是连贯性，更不是需求。** 这条记下来，下次别再只看排名。

## 也被丢掉的：低分区

`is ___ compatible with my` 得 2 分，但本次会话早些时候
`is this compatible with my` 明明枚举出 ram / cpu / gpu / ssd 一整串。
区别是**槽位位置**——我把槽位统一放句尾，这类问题的槽位在句中。

**所以低分区不构成证据，那是我的框架设计缺陷。** 需要重写框架再测一轮，本批没做。

## YMYL 已剔除

血压计、雾化器、隐形眼镜、避孕、糖尿病相关等按词表排除。新域名在这类词上
既排不上也不该排。排除词表在 `lookup-worklist.json` 的 `ymyl_excluded`。

## 下一步怎么用

`lookup-worklist.txt` 每行一个词，直接粘进 **Google Keyword Planner**
→ Get search volume and forecasts → 导出 CSV。**免费，不限量。**

日期范围拉到覆盖两个同一月份（例如 2024-08 起），否则只有 12 个月、
首尾不同月，同比算不出来——DataForSEO 第一次跑就踩了这个。

如果粘贴有条数上限，按家族拆开分批导，`lookup-worklist.json` 里记了每个词属于哪个家族。

**预期会有相当一部分词查不到量。** 722 个多是长尾问句，Keyword Planner 对低量长句
经常不给数。那是缺口不是零——`keyword convert-planner` 会记成 unavailable，
不会写 0（写 0 会以「量太小」的名义通过阈值判定，把「不知道」变成「不合格」）。

拿到 CSV 之后：

```bash
python3 -m src.reddit_radar.cli keyword convert-planner \
  --input <导出的.csv> --seed-id <seed_id> --output-dir <batch>/converted
```

之后只对量排在前面的做 SERP，且**必须 WebSearch 交叉验证**——
本次会话已证实我的 SERP 提取系统性看不见工具站，
`nacs adapter compatibility chart` 被我读成「没有工具」，实际有个 102 车型的查询器。
