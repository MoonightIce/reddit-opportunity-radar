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

## S3 结果：数值全过，被季节性否决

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
