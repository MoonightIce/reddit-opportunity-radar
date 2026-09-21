# consumer-intent-screen-2026-09-20 — 口径问题浮出水面，以及唯一不受它影响的那个结果

前三批把方向指向消费意图：工具品类 -27%，非工具对照 +16%。
本批要问的是：**这个 +16% 能不能传导到一个可建、可变现的形态？**

答出来两件事，第二件比第一件重要。

## 一、受控对比：导购内容系统性跑输它导购的产品

G1 和 G2 是**同样五个产品**，唯一变量是意图。

| 产品 | 产品词 | best + 产品 | 差 |
| --- | ---: | ---: | ---: |
| running shoes | +66% | +40% | **-26pp** |
| air fryer | +17% | -4% | **-21pp** |
| coffee maker | +11% | -4% | **-15pp** |
| mattress | +8% | +4% | -4pp |
| vacuum | +9% | +20% | +11pp |

**五个里四个，`best X` 跑输产品词本身，中位差 -15pp。**

这个结果的价值在于它**不受下面那个口径问题影响**——同一时期、同一产品、同一分母，
只改意图。分母怎么缩放，对两边一样。

直白含义：**联盟导购内容这个形态，在系统性跑输它所导购的品类。**

## 二、15/18 上涨，这不是需求信号

整批 18 个可读词，同比 15 个涨，中位 **+18%**。

running shoes、how to unclog a drain、plumber near me、best mattress、car wash near me——
**不相关的十八个消费词不会一起涨。**

最可能的解释：**Trends 测的是搜索占比，不是绝对量。**
分母（总搜索量）若在缩，每个活下来的词占比会机械性上升。

而这句话一直写在 `direction-screen-2026-09-18` 的 caveats 第一条：

> Trends reports relative interest, not absolute volume.
> A percentage here is a change in share of search, not in searches.

这条写着，然后包括本批在内的所有结论都被当成销量口径在读。

### 三批结论要重读

| 原结论 | 占比口径下的真实含义 |
| --- | --- |
| 非工具对照 +16% | 可能只是分母在缩，绝对量未必涨 |
| 工具品类 -27% | 分母若也在缩，**绝对跌幅比 -27% 更惨** |
| 实时数据 +2% | 占比持平 = **绝对量在跌** |

**组间相对比较仍然成立**（同一时期共享分母），所以「工具远差于消费意图」这个排序是安全的。
**所有绝对增长的说法都不成立。**

## 预测记录：4 个里错 2 个

预测在跑之前写死在脚本里并落盘，防止事后改口。

| 组 | 预测 | 实测 | |
| --- | --- | ---: | --- |
| G1 best_x | DOWN | +4% | ❌ |
| G2 product_noun | UP | +11% | ✅ |
| G3 how_to | DOWN | **+106%** | ❌ |
| G4 near_me | UP | +1%（n=3） | ✅ |

G3 错得最离谱：`how to unclog a drain` +283%、`how to change a tire` +162%。
但在口径问题下，这些数字大概率主要反映分母，不宜当成「操作指导类在爆发」来读。

三轮下来（本批、tool-survivor、live-data），凭直觉切的分组预测命中率约一半。
**直觉在这类问题上没有信息量**，这是第三次得到同样的结论。

## 一个被否掉的自我检验

先前用「前 26 周 vs 后 26 周」查出 18/18 上升，看起来更强。
**那个检验是错的**——前段是 2024 秋冬、后段是 2026 春夏，不同日历半年，被季节性污染。
上面的同比数字才是干净版本，结论相同。

## 更正上一批的一个错误陈述

`tool-survivor-screen-2026-09-20` 的 caveats 写道
「`direction-screen-2026-09-18` 保留了周粒度点，本批没有」。**这是错的。**
那一批的 `weekly_points` 字段存的是整数周数（107），不是序列。两批都没存。

**本批存了**，在 `series_weekly_values` 里，逐周原值 + `series_start`，可独立复核。

## 怎么把口径问题了结

Trends 按构造给不了绝对量，在 Trends 里无解。

Google Ads 能给。`63dacb7` 加的 `keyword fetch-metrics` 和 `keyword convert-planner`
拿的就是真实月搜索量。把 `coffee maker` / `best coffee maker` / `invoice template`
这几个词跑一遍绝对量，就能判定是消费在涨还是分母在缩。

需要 DataForSEO 凭据，或一份 Keyword Planner 导出。

## 其它

- 2 个词（`urgent care near me`、`gym near me`）触发 Trends 429 未读到，记为未读而非零，G4 因此 n=3
- 锚点：`dentist near me` 本批 +1% 对已发布 +3%；`air fryer` +17% 对 +16%；
  `running shoes` +66% 对 +55%——**11pp 漂移**，可能是两天的窗口移动，记下
---

## 2026-09-21 复核更正

`absolute-volume-check-2026-09-21` 用 Google Ads **绝对搜索量**复核了本批的词。
本批（及全部 Trends 批次）的百分比是**占比**，不是次数，两者大幅不一致：
十个词的中位数 Trends +31% 对绝对量 -12%，上涨词数 7/10 对 3/10。

**本批中受影响最重的结论：**

- `running shoes` 本批记 +66%，绝对量是 **-52%**（反转 118pp）
- `how to unclog a drain` 本批记 +283%，绝对量是 **-12%**（误差 295pp），
  「how-to 在爆发」是纯假象
- **「受控对比不受口径影响」这个说法不成立**：绝对量里两个配对翻了一个，
  `best running shoes` 反而跑赢 `running shoes` 40pp。本批把它称为唯一免疫的结论，
  **该结论不能再被引用**

以本批与绝对量批次对照阅读，不要单独引用本批的百分比。
