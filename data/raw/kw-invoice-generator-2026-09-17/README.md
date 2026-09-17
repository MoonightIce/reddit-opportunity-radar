# kw-invoice-generator-2026-09-17 — 第一条零成本完整链路

S0→S1→S2 全程跑通，**未使用任何付费订阅**。结果仍是 0 通过，但拒绝分布与上一批
（`kw-calculator-2026-09-16`）有本质区别，且带出一个业务信号。

## 链路与成本

```
Google 自动补全（公开接口，免费）         110 条建议
  → S0 keyword source  去重 + 溯源        88 个唯一词，11 个多源印证
  → Semrush Keyword Overview 逐词查       11 组真实指标（免费档可用）
  → S1 keyword plan    冻结阈值
  → S2 keyword import  筛选 + 排序        0 通过
```

零订阅、零验证码。

> **⚠️ 2026-09-17 修正：这不是数据源限制的绕法。** 原文此处写作「可行绕法」，是错的。
> 自动补全只能发现**说法**，不能提供**可测量的词**。后续实测见下方「修正记录」。

## 实测指标（US，2026-09-17）

| 关键词 | 量 | KD | CPC | 意图 |
| --- | ---: | ---: | ---: | --- |
| invoice generator | 673,000 | 63 | $7.11 | 商务 |
| invoice generator free | 5,400 | 59 | $4.41 | 商务 |
| invoice generator online free | 1,900 | 61 | $4.41 | 商务 |
| invoice generator online | 880 | 60 | $8.73 | 商务 |
| invoice generator by invoiced | 390 | 57 | $10.35 | 信息 |
| invoice generator app | 110 | 56 | $10.75 | 信息 |
| invoice generator ai | 70 | 33 | $10.12 | 商务 |
| invoice generator free download | 20 | 不可用 | $6.05 | 不可用 |
| invoice generator singapore | 0 | 不可用 | $0 | 不可用 |
| invoice generator uk | 不可用 | 不可用 | 不可用 | 不可用 |
| invoice generator wise | 不可用 | 不可用 | 不可用 | 不可用 |

```
rejected_by_reason: {"above_max_kd": 7, "below_min_search_volume": 5,
                     "kd_unavailable": 4, "cpc_unavailable": 2,
                     "volume_unavailable": 2, "below_min_cpc": 1}
```

## 业务信号：这个方向的 CPC 明显更高

| 方向 | CPC 区间 |
| --- | --- |
| 发票工具（本批） | **$4.41 – $10.75** |
| EV 买车决策（已否决批次） | $0.75 – $1.16 |
| `coloring pages`（方法论示例） | $1.75 |

按《再聊小词》的逻辑，CPC 量化「离钱近」。`invoice generator ai`
（70 量 / KD 33 / CPC $10.12）的 kdroi = **21.5**，仍远低于参照区间 729~3177，
但比 EV 那批最好的 4.78 高四倍多。

**发票/开票工具的商业价值明显强于 EV 买车决策。** 这是本批最有价值的产出。

## 为什么仍然 0 通过

主因是 KD：实测 33 / 56 / 57 / 59 / 60 / 61 / 63，全部高于新域名口径的 29。
最接近的 `invoice generator ai` 是 33，差 4。按 `docs/keyword-selection-standard.md`
J 节的 ahrefs 口径，60+ 已接近「先不考虑」。

四个 `kd_unavailable` 是 Semrush 确实没有数据，**如实记为缺失而非填 0**——
填 0 会让它们通过 `max_kd<=29` 制造假通过。

## 限制（重要）

1. **只查了 88 个候选中的 11 个**（多源印证的那批）。
   ~~剩余 77 个长尾未查，KD 更低的词很可能在更长尾处。~~
   **此推测已被证伪，见下方「修正记录」。**
2. **自动补全有地理偏移**。公开接口按 IP 判定位置，本机解析到新加坡，
   `gl=us` 未能覆盖。`invoice generator singapore` 即为噪音，
   `ev charging` 的试探更是全部返回 Singapore/Malaysia 结果。
   **本批 provenance 记为 `google-suggest`，未声称是美国数据源。**
3. 指标经由已登录 Chrome 读取页面 DOM 抽取，非 CSV 导出。

## 下一步

候选池（`source/keyword-candidates.json`，88 词）已在此，深挖长尾不必重新发现。

## 修正记录（2026-09-17）

本文档原有两处判断错误，均已在上文标注，此处说明依据。

### 一、「自动补全是免费档限制的可行绕法」——错

自动补全与 Semrush Keyword Variations 是**两个不同的词群**：

| | 自动补全 | Keyword Variations |
| --- | --- | --- |
| 给出什么 | 人们实际输入的词（含极冷门） | Semrush **能测量**的词 |
| 自带指标 | 否 | 是（volume / KD / CPC） |
| 覆盖长尾 | 很深 | 到收录门槛为止 |

方法论用的是后者——哥飞那 357 个词从 Keyword Variations 筛出，天然带指标。
自动补全发现能力更强，但产出的词**大部分测不了**，因此解决不了本链路缺的东西。

两者是互补关系：自动补全适合发现说法，Keyword Variations 适合发现可测量的机会。

### 二、「KD 更低的词在更长尾处」——错

2026-09-17 扩池实测：自动补全长尾探测产出 596 个唯一候选（其中 303 个为 5 词以上），
从中选 16 个「长尾 + 多源印证」的词逐个查 Keyword Overview，结果：

```
14 个  不可用（Semrush 完全无数据）
 1 个  取数异常
 1 个  有数据（invoice generator online free，本批已收录）
```

**Semrush 只收录搜索量高于门槛的词。往长尾走得到的不是低 KD，是没有数据。**

这也解释了本批为何出现 4 个 `kd_unavailable`——那已经是同一现象的早期信号，
当时未被正确解读。

### 结论

`todo_bc7ac1e0cee2`（数据源）曾据「绕法」降级为 deferred，现已**撤回并改回 blocked**。
链路需要的是「已带指标的词池」，免费档每个种子只给 10 行，此阻塞从未解除。

扩池那批（`kw-invoice-tail-2026-09-17`）已删除——其唯一结论即本节，不值得单独留一个批次目录。
