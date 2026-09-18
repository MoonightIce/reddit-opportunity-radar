# kw-invoice-adjacent-2026-09-17 — 第一个通过冻结阈值的关键词

三批以来首次有词通过 S2。按 `docs/keyword-chain-operating-guide.md` 的逐词节奏运行，
零订阅、零成本。

## 通过的词

| | |
| --- | --- |
| 关键词 | **estimate template** |
| 搜索量 | 2,400 |
| KD | **23**（阈值 29） |
| CPC | **$5.93** |
| kdroi | **618.8** |
| 词族 | 自身为族根，30 个直接子词，族大小 39，非孤立 |

kdroi 618.8 已接近方法论参照区间下沿（729~3177），是此前最佳 `invoice generator ai`
（21.5）的近 30 倍。

**词族位置比 kdroi 更有说服力。** 按《保小图大》，赢下一个小词之后要能扩展到兄弟词与父词；
`estimate template` 自身是根且有 30 个子词，扩展路径明确，不是赢了没地方去的孤词。

## 为什么这批能出结果

上两批都在 `invoice generator` 词族内部挖，整族 KD 56–63——那是红海。
本批改取**相邻概念**（invoice template / receipt generator / quote generator /
estimate template / billing statement / proforma invoice / credit note /
payment reminder），同样的商业价值，竞争度差异巨大。

擦肩而过的三个说明了竞争分布：

| 词 | 量 | KD | 差在 |
| --- | ---: | ---: | --- |
| receipt generator online | 320 | 25 | 难度合格，量差 280 |
| quote generator | 2,900 | 44 | 量合格，难度超 15 |
| receipt generator | 4,400 | 53 | 量很好，难度超 24 |

`receipt generator online` 的 KD 25 完全可做，只卡在 600 的量下限——
是 `add_qualifier` / `alternate_market` 杠杆的首要候选。

## 数据来源与限制

- 候选来自 Google 自动补全公开接口（8 个种子 × a–e 展开，358 条 → 329 唯一）。
- **印证度全为 1**：8 个种子互不重叠，跨源印证在本批不产生信号，
  选词改为「按种子各取最靠前的 2 个 + 领域词过滤」。
- **发生过概念漂移**：`quote generator` 的补全返回大量 `citation generator`（引用生成器），
  已由领域过滤剔除。自动补全会滑向同形不同义的词族，需人工把关。
- 指标经由已登录 Chrome 读取页面 DOM 抽取，非 CSV 导出；16 词中 10 个 KD 不可用
  （低于 Semrush 收录门槛），如实记为 unavailable 而非填 0。

## 2026-09-18 结论：存疑已解除，**否决成立**

下一批（`kw-biz-docs`）观测到 `purchase order template`、`proposal template`、
`work order template` 三个**彼此无关**的词，与本批 `estimate template` 一样在
**2026-07-12 同一周**下跌 44–56%：

| 关键词 | 7/5 前均值 | 7/12 后均值 | 跌幅 |
| --- | ---: | ---: | ---: |
| estimate template | 77.7 | 35.5 | -54% |
| purchase order template | 11.5 | 6.2 | -46% |
| proposal template | 75.8 | 42.7 | -44% |
| work order template | 13.6 | 6.0 | -56% |
| timesheet template | 13.3 | 13.8 | **-4%（未跌）** |

四个不相关的词同周同幅下跌，更像 Google Trends 的口径变化而非四次独立的需求塌陷。
**若属数据假象，本批对 `estimate template` 的 seasonality 否决就不成立。**

但 `timesheet template` 未跌，说明也不是干净的全局假象——现有证据无法区分。

**对照实验未能完成**：Trends 在连续请求后持续渲染失败（限流），
无法取得无关领域对照词的曲线。

### 对照实验结果（2026-09-18）

对照词 `coffee maker`（与商务模板无关）取得曲线后，用**同比**判定——
拿 2026-09 与 2025-09 相比，同一日历位置，自动排除季节性：

| 关键词 | 2025-09 | 2026-09 | 同比 |
| --- | ---: | ---: | ---: |
| **coffee maker（对照）** | 25.0 | 29.0 | **+16%** |
| estimate template | 65.3 | 23.0 | **-65%** |
| purchase order template | 15.0 | 5.0 | -67% |
| proposal template | 90.0 | 33.5 | -63% |
| work order template | 18.3 | 5.5 | -70% |
| timesheet template | 12.7 | 8.5 | -33% |

**对照词同比上涨 16%，模板词同比下跌 33%–70%。若为 Trends 全局口径变化，对照词也应下跌。**

`coffee maker` 前后期均值确实降了 35%，但那是 4 月峰值平滑回落至自身基线，
7/12 当周仅 -10% 且无断点；模板组是单周 -23%~-46% 的断崖后持平。形状不同。

**结论：7/12 断崖是真实需求下滑，不是数据假象。本批对 `estimate template` 的
seasonality 否决成立，存疑解除。**

此前的「四词同周下跌 = 可能是假象」这一怀疑，经对照实验证伪。
该怀疑仍促成了 S0b 的强制对照词机制（commit ca05559），机制本身保留——
它的价值不在于这次结论是哪一边，而在于没有它就无法作出这个判断。

## S3 结果（原记录）：数值全过，被季节性否决

**`estimate template` 最终 vetoed。** 这是 S3 存在的全部理由。

| 检查 | 判定 | 依据 |
| --- | --- | --- |
| **seasonality** | **⛔ 否决** | 见下 |
| google_answers_directly | ✅ | 常规蓝链，无直答框，非视频主导 |
| authority_pressure | ✅ | 前10名4个大站（Canva / QuickBooks / Pinterest / Wave），
但 Docelf、Togal.AI、Skynova 等小站同在首页，未被封死 |
| common_phrasing | ⚠️ 未核验 | 高频变体均为本词子形式；但未查任何替代说法的 KD |
| monetizable | ✅ | 首页全是付费 SaaS；CPC $5.93 |

### 趋势在崩，而 Semrush 的量看不出来

Google Trends 美国近 12 个月（53 周）：

```
峰值 100  →  最新 23        较峰值 -77%
7月5日 95 → 7月12日 51      单周腰斩 -46%
此后 10 周全部 ≤52          此前 43 周仅 4 周低于该值
前43周均值 77.7 → 后10周均值 35.5
```

**断崖出现在 7 月，已持续 10 周未回升。**

Semrush 报的 2,400 是滞后的历史均值，反映不了 7 月之后的塌陷。
**只看 S2 的数值会买到一个正在消失的需求**——这正是 S3 不可省略的证明。

未能取得 5 年数据（Trends 长区间在浏览器面板渲染失败），
因此无法区分「季节性回落」与「结构性衰退」。但两者都不满足 `stable`，判定不受影响。

## 三项如实记录的不确定

1. **未查替代说法的 KD。** `common_phrasing` 仅依据出现形态判定，
   `detail.kd` 记为 `unavailable` 并写明原因（该词已被否，不再为它驱动浏览器取数）。
2. **schema 缺「未核验」状态 —— 已修复。** 原先五项否决只有通过/否决两值，
   `common_phrasing` 被迫填成 `no_escalation`。现已加入 `unverified` 第三态：
   须给出未能核验的理由、一律不计为通过、与 `vetoed` 分开计数。
   本批 receipt 已按实情改判，最终记录为「因 seasonality 否决，且 common_phrasing 未核验」——
   两个事实并存，不再互相掩盖。
3. **未见 Sponsored 块，但 CPC 为 $5.93。** 两者略相左，如实记为存疑，未强行解释。

## 本批的真正产出

不是一个可做的词，而是一次**完整链路的有效性验证**：

- S2 让数值合格的词通过（三批以来第一次）
- S2b 确认它词族位置理想（30 个子词，非孤立）
- **S3 抓住了数值看不见的塌陷并否决**

如果没有 S3，这个词会以 kdroi 618.8、词族 39 的姿态被选中去做。
