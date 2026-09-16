# kw-calculator-2026-09-16 — 回归样本：头部词全军覆没

Semrush-first 链路（S1→S2）在真实数据上的第一次运行。**结果是 0 通过，这是对的。**

## 这批证明了什么

10 行真实 Semrush 数据（`calculator` 的 Keyword Magic 首屏，US/desktop），
按 S1 冻结的规则（`max_kd=29` / `min_cpc=0.1` / `min_search_volume=600`）全部被拒：

```
10 rows read, 0 survived
rejected_by_reason: {"above_max_kd": 10, "below_min_cpc": 1}
```

| 关键词 | 搜索量 | KD | CPC |
| --- | ---: | ---: | ---: |
| calculator | 24,900,000 | 90 | 0.53 |
| bmi calculator | 4,099,999 | 100 | 0.15 |
| calorie calculator | 3,400,000 | 100 | 0.82 |
| mortgage calculator | 3,400,000 | 89 | 0.59 |
| loan calculator | 1,500,000 | 88 | 1.31 |
| tip calculator | 1,500,000 | 49 | 0.06 |
| compound interest calculator | 1,200,000 | 66 | 0.48 |
| age calculator | 1,000,000 | 70 | 0.29 |
| scientific calculator | 1,000,000 | 84 | 1.05 |
| ovulation calculator | 823,000 | 76 | 1.43 |

10 个词里 8 个 KD ≥ 66。按 `docs/keyword-selection-standard.md` J 节记录的 ahrefs 口径，
「难度超过 65，就可以先不考虑了」——新域名在这些词上做不了，这是业务事实，不是实现缺陷。

`tip calculator` 同时踩两条：KD 49 超限，且 CPC 仅 0.06 低于 0.1。

## 它作为回归样本的价值

1. **空结果必须说明原因。** 对比被关闭的 EV 批次：`discover accept` 只给 `exit 2` 和一句
   「run-dir is not a completed market stage」，无法判断问题在哪。这里每条拒绝都归因到具体规则。
2. **冻结阈值确实生效**，且 `rules_digest` 从 plan 贯穿到 rank。
3. **量级校准**：真实头部词的 KD 分布（49–100）可作为「哪些词不必再试」的参照。

## 数据来源与限制（重要）

**这不是 Semrush 的 CSV 导出。** 当时账号为免费档，Keyword Magic 只显示前 10 行、
表头不可排序、页面无导出按钮。数据是从已登录 Chrome 的 DOM 抽取的首屏内容。

因此：

- **样本是按搜索量降序的头部词**，不是方法论要求的变体长尾。真实用法应导出数百行后由 S2 筛选。
- 10 行不足以体现 kdroi 排序效果——没有任何词进入排序。
- 若日后拿到真正的导出，应另建批次，不要覆盖本批。

换言之：**这批验证的是「链路能正确拒绝并说明原因」，不是「链路能选出好词」。**
后者需要一个能导出的数据源。
