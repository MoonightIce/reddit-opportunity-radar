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

## 待完成

`estimate template` 已进 shortlist，S3 五项人工否决尚未执行
（`verify-template.json` 已生成）。**未经 S3 之前，它只是「数值合格」，不是「可做」**——
季节性、谷歌直达、权威站压制、更常见说法、变现门槛五项都还没验。
