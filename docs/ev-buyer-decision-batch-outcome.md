# EV buyer decision 批次结论（2026-09-15 关闭）

批次 `mvp-ev-buyer-decision-2026-09-05-02`。**方向否决，不再推进。**

## 实测数据

Semrush 只读核验，美国 / 桌面设备 / USD，观测于 2026-09-14 与 2026-09-15（两次一致）。

| 关键词 | 搜索量 | KD | CPC | SERP 意图 | kdroi |
| --- | ---: | ---: | ---: | --- | ---: |
| EV charging route planner | 140 | 34% | $1.16 | commercial | 4.78 |
| EV comparison tool | 50 | 47% | $0.75 | commercial | 0.80 |
| EV battery state of health | 20 | 不可用 | $0 | informational | — |

SERP 意图为实地加载 google.com（US/desktop）观测所得，三个词均无 Sponsored 块。

## 结论

按 `docs/keyword-selection-standard.md` 提取的标准（KD 0–29、CPC ≥ 0.1、按 kdroi 排序，
参照区间 729 ~ 3177）：**三个词全部不通过，且低出两到三个数量级。**

每月 140 / 50 / 20 次精确搜索，即便排到首位、取三成点击，月访客也只有数十量级。
这些词做出来没有可承接的流量，与难度和 CPC 无关。

## 最重要的发现：Reddit 讨论热度 ≠ 谷歌搜索量

这三个词是从 r/electricvehicles 与 r/electriccars 的真实讨论中提炼的，**痛点是真实的**——
候选里确有人认真讨论选车、估算 TCO、核查二手电池健康。

但讨论热度没有转化为搜索量。人们在论坛里长篇提问「Help me choose my next EV」，
却不会在搜索框里敲 `EV comparison tool`——他们直接搜车型名。

这暴露了当前发现链路的结构性问题：

- **Radar 现有方向**：Reddit 痛点 → 提炼关键词 → 事后验证市场
- **方法论方向**：工具类种子词 → Semrush 拉取全部变种 → 按 KD/CPC 筛选 → 按 kdroi 排序 → 最后验证

后者从一开始就站在「确有搜索量」的池子里挑选；前者是先选词再祈祷它有量。
本批次的结果表明先选后验的命中率很低。

## 未完成项与理由

`run-rules-narrow` 停在 `waiting_for_market_evidence`，未签发终态 DiscoveryAcceptanceReceipt。

补完它需要为 `EV battery state of health` 填写一个 KD 值，而 Semrush 对该词返回「不可用」，
`market_evidence` 的 schema 要求 KD 必须是 0–100 的有限数，无法表达「provider 无数据」。
填 0 会让它通过 `max_kd<=45` 检查，制造虚假通过；填 100 则是凭空造值。

由于三个词的搜索量已独立判定该方向不可行，补一份注定 `rejected` 的收据不改变任何决策，
故在此显式记录结论并关闭，而不是为记账目的填入未观测到的数值。

## 遗留的两个 schema 缺口

1. **`market_evidence` 无法表达「指标不可用」**——真实 provider 会返回无数据，schema 假设总有值。
2. **MarketGate 是二元判定，无法表达 kdroi 排序**——方法论的主要输出是「先做哪个」，
   而 Gate 只能回答「达不达标」。

两者都应在下一版发现链路中处理。
