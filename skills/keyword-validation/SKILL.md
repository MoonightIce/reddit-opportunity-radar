---
name: keyword-validation
description: "Screen and validate a candidate keyword against the 哥飞 and 刘小排 methods plus this project's own measured corrections — the three traps, the fill-in-the-blank demand test, which difficulty source to trust, and the checks that must be done by eye rather than in batch."
---

# 找词与验证

用在**已经有一个或一批候选词、要判断值不值得做**的时候。
不负责产生候选（那是 `keyword competitor-scan` 和 S0），也不负责建站。

两套方法论，来源不同强度不同：

- **哥飞**：`references/gefei-method.md`。一手来源在用户 Obsidian 库
  `Sources/Person/geek/SEO/养网站防老/`，本仓库 `docs/keyword-selection-standard.md`
  已提取其中第 1、1.5、2 步。**其余大部分从未进入本仓库。**
- **刘小排**：`references/liuxiaopai-method.md`。**全部为二手转述**
  （专访、知乎、博客园整理），未取得其本人原文，措辞可能失真。
  哥飞的方法论上游即为他。

`references/sources.md`：两人的 X / 公众号 / GitHub、BuilderPulse 新词源、一手实战样本。

外加 `references/measured-corrections.md`：本项目 2026-09 实测推翻的若干条，
包括仓库自己冻结的阈值取错了出处。

---

## 顺序：先填空，再看数

**刘小排的填空题优先于一切指标。** 任何候选词，先填满这句：

> `__ 人`，在 `__ 场景`下，愿意花 `__ 钱`，解决 `__ 问题`？

四个空里有一个填不出来，就不要往下走。特别是「愿意花钱」——

> 「你做了一个手电筒或者天气软件，不管再精美，也很难帮你做到商业上的成功。」

2026-09 那轮筛掉的十七个方向里，单位换算器、扬声器检测、摄像头检测、线径计算器
**全部是「手电筒」类**——填不出「愿意花多少钱」，却在指标上耗了三天。

---

## 数值筛：阈值取哪一套

`kdroi = volume × cpc / kd`，**降序排序，不是阈值判定**。

| | 值 | 出处 |
| --- | --- | --- |
| KD | **21–49** | 原文结尾的建议 |
| CPC | ≥ 0.1 USD | |
| 搜索量 | 无单词下限，按词族整体判断 | |

⚠️ **本仓库冻结的 `max_kd=29` 取自原文操作段的「KD 设置为 0～29」，
但同一篇文章结尾写的是「KD 也不要限制得太低，建议设置在 21～49 之间」。**
取了开头没取结尾。用本 Skill 时以 21–49 为准，并在 receipt 里写明与冻结规则不符。

**KD 用哪家的数，见 `references/measured-corrections.md`** —— 实测同一个词
DataForSEO 给 24、Semrush 给 69，差 45 分。不要混用两家的数。

---

## 三个陷阱：数值过了也要逐条排除

每一条**只能靠真去搜一次**，批量指标看不出来。

### 陷阱 1 — 季节词

搜索量大、竞争低，但一年只火一阵。查 Google Trends 两年曲线，
**同一日历位置同比**，不是前后期均值（均值会把正常季节波动读成衰退）。

### 陷阱 2 — 谷歌直达

谷歌自己在结果页答完了，或者页面一全是 YouTube。
后者不是没机会，是**机会在 YouTube 不在建站**。

### 陷阱 3 — 竞争度奇低

高搜索量 + 异常低 KD，**先假设有人试过并放弃了**。
原文作者当年公开表示不解，留言给出的答案是：技术上有人主动对抗、
用户零留存、**而且品牌方因法律/侵权顾虑不投广告，根本变现不了**。

> **异常低的 KD 通常意味着「没人要」，不是「容易」。**
> 本项目 2026-09 独立复现了同一规律的另一种形态：简单工具 + 低 KD，
> 是因为页面一挤满小型专用站，每个外链都弱所以 KD 低，实际极难打。

---

## 必须用眼睛做的那一步

```bash
python3 -m src.reddit_radar.cli keyword serp-scan --query "<词>" --results 20
```

走用户自己的 Chrome，借 AITDK 扩展给每条结果标注**月访问量 + 域名注册年份**。

难度的真实来源是**前 50 名里高权重域名的个数**，不是某个分数。
2026-09 实测三次 KD 与页面一严重不符：`standard bathtub size` KD 3 / 页面一全是卖浴缸的；
`headphone test` KD 3 / 八个专用站、最老域名 1997；
`video to gif` KD 26 / 站着 Adobe 和 Canva。

**读不出页面一时抛错，绝不记成「没有对手」。**

---

## 候选从哪来：别靠碰运气

> 「不靠运气的做法：去搜集很多别的网站能够拿到搜索流量的词，去重后，一个一个按上面的方法去查。」

```bash
python3 -m src.reddit_radar.cli keyword competitor-scan --domain <站> --section tools --ranked
```

读一个流量已经证明其选择的站**实际排在哪些词**（不是它 slug 里瞄准的词）。
`--ranked` 会暴露 slug 看不出的东西：veed.io 排第 4 的 `webcam test`（9 万/月）
和第 3 的 `hashtags`（6 万/月），都跟视频剪辑无关——**大站拿高流量边缘小工具当流量入口。**

---

## 验证：不是查搜索量，是买真实转化

刘小排的做法是**投少量精准 Google 关键词广告**，看真实转化率。
转化低说明产品价值或定价有问题；高了再扩 SEO 和投放。

**搜索量只说明有人搜，不说明有人会用、会留、会付钱。**

---

## 最后一条，也是最容易忽略的

> 产品成功本质是**概率问题**。同场另一位从业者自述成功率 **5%**。
> 「大胆地放弃，快速验证，现在做产品的成本已经低到几乎可以忽略。」

**这套筛选是用来降低单次成本、加快淘汰速度的，不是用来把一次选择打磨到确定。**

2026-09 本项目连筛十七个方向、全部否决，根因就是验收标准被定成了
「必须没人做过且必须能赢」——**那不是这个游戏的标准**。
一个方向通过本 Skill 的全部检查，仍然大概率失败；它的作用是让失败便宜且快。
