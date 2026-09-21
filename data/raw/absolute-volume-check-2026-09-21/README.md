# absolute-volume-check-2026-09-21 — 用绝对搜索量复核四批 Trends 结论，大部分不成立

前四批全部建立在 Google Trends 上。而 Trends 报的是**搜索占比**，不是搜索次数——
这句话从 `direction-screen-2026-09-18` 的 caveats 第一条起就写着，然后每一条结论
（包括我自己加的三批）都被当成销量在读。

本批用 Google Ads 的**绝对月搜索量**复核十个词。跑之前先把 Trends 的说法
预登记在 `trends-claims.md`，免得事后挑着解释。

## 对照（夏季 6–8 月三月均值，同一日历窗口）

| 关键词 | Trends（占比） | **绝对量（次数）** | 背离 | 2025 夏 → 2026 夏 |
| --- | ---: | ---: | ---: | --- |
| unit converter | +36% | **+284%** | +248pp | 53,166 → 204,000 |
| password generator | +31% | **+50%** | +19pp | 216,000 → 323,333 |
| dentist near me | +1% | **+7%** | +6pp | 1,830,000 → 1,966,666 |
| coffee maker | +15% | **-6%** | -21pp | 155,000 → 145,000 |
| best running shoes | +40% | **-12%** | -52pp | 60,500 → 53,166 |
| how to unclog a drain | +283% | **-12%** | **-295pp** | 4,133 → 3,633 |
| resume template | -39% | **-23%** | +16pp | 450,000 → 345,666 |
| best coffee maker | -4% | **-28%** | -24pp | 40,500 → 29,100 |
| running shoes | +66% | **-52%** | **-118pp** | 516,666 → 249,333 |
| invoice template | -29% | **-79%** | -50pp | 433,666 → 90,500 |

```
中位：Trends +31%   绝对量 -12%
上涨：Trends 7/10   绝对量 3/10
```

## 被推翻的

**「消费意图在增长」不成立。** 这是今天全部方向判断的支撑点。绝对量里
`coffee maker` **-6%**、`running shoes` **-52%**、`best running shoes` -12%。
Trends 说 running shoes +66%，实际 -52%，**反转 118pp**。

**how-to 爆发是纯假象。** `how to unclog a drain` 实际 **-12%**，不是 +283%。
误差 295pp。这个词差点被当成一个方向。

**受控对比没有复现。** `consumer-intent-screen-2026-09-20` 把「best X 系统性跑输
产品词」称为唯一不受口径影响的结论。绝对量里两个配对翻了一个：

```
coffee maker  -6%  vs  best coffee maker  -28%   → 跑输 ✓
running shoes -52% vs  best running shoes -12%   → 跑赢 ✗
```

**这条不能再作为结论引用。**

## 被加强的

**文档生成类的死比记录的更惨。** `invoice template` **-79%**，Trends 只说 -29%。
`resume template` -23%。这本来就是唯一确凿的发现，现在更硬。

**两个逆势词是真的，而且更大。** `unit converter` **+284%**、
`password generator` **+50%**——十个词里仅有的真实增长。
它们为什么活着**依然没有解释**，但现在明确值得专门去解。

## 一个反直觉的细节

**背离不是单向的**，所以「分母缩小抬高占比」不足以解释全部。
`unit converter` 的绝对量比 Trends 高 248pp，`how to unclog a drain` 低 295pp。
单一分母漂移产生不了相反方向的两个偏差。

所以本批**没有确立**分母假说，只确立了「两个口径大幅不一致，且 Trends 系统性高估增长」。
成因未知。

## 测量限制，必须读

**Google Ads 的量是分桶的。** 60,500 / 201,000 / 301,000 / 450,000 这些重复值是
Google 的桶，不是测量值。桶内变化看不见，跨桶边界的小变化被放大。
**方向可用，幅度不精确。**

Google Ads 的 search volume 也有自己的口径（面向广告投放、合并近似变体），
**它不是真理**。它相对 Trends 的唯一关键优势是：它数的是**搜索次数**而不是占比。

n=10，单一地区，单一季节窗口。**足以推翻增长前提，不足以据此建立新的筛选标准。**

## 复现

```bash
export DATAFORSEO_LOGIN=... DATAFORSEO_PASSWORD=...
python3 -m src.reddit_radar.cli keyword fetch-metrics \
  --keywords data/raw/absolute-volume-check-2026-09-21/keywords.txt \
  --seed-id absolute-check --output-dir data/raw/absolute-volume-check-2026-09-21 \
  --date-from 2024-08-01
```

`--date-from` 是必须的：不给的话接口只返回 12 个月，首尾不同月，**没有任何月份
存在一年前的同月配对**，同比算不出来。第一次跑就踩了这个，`year_over_year`
正确地返回了 None 而不是拿 2025-09 硬对 2026-08。

两次请求共 $0.18。逐月原始数据在 `absolute-volume-check.json` 的
`observations[].monthly_searches` 里，25 个月，可独立复核。
