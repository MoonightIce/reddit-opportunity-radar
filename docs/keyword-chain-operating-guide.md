# 找词链路操作指南（逐词节奏）

链路七个阶段，全部离线：CLI 不联网、不取指标、不判断关键词含义。
指标与人工判断通过 receipt 进入，每阶段原子发布到新目录并停在明确的 `waiting_for`。

## 数据源决定（2026-09-20 修订）

**用 Google Keyword Planner 批量拿量与出价，零成本。KD 单独补。**

### 修订了什么，以及为什么

2026-09-17 的结论是「搜索量与 KD 在所有平台都锁在账号之后，因此逐词处理十几个」。
**那个结论的取样是错的**：当时测的五条路——WordStream、keywordtool.io、ahrefs、
Semrush、Ubersuggest——**全是消费级网页 UI**，当然全是付费墙和验证码。没人试过批量入口。

Keyword Planner 免费、无每日上限、**一次接受整批关键词上传**，导出含
`Avg. monthly searches` 与 `Top of page bid`。瓶颈从来不是价格，是没往网页 UI 之外看。

（付费 API 也比想象便宜：DataForSEO 注册不要信用卡、送 $1，但既然 Keyword Planner
免费且够用，先不引入外部依赖。）

### 拿到精确搜索量

不投广告时 Keyword Planner 只给区间（`1K - 10K`），而 1,300 和 9,400 落在同一格，
对 kdroi 排序无用。两个办法拿精确值：

- **Forecast 视图，把最高 CPC 出价设成 $99**，读 Impressions 列，可导 CSV。零花费。
- 账户有任何活跃投放，历史指标即显示精确值。

### KD 仍然拿不到，而这改变了流程顺序

Keyword Planner 没有自然排名难度。它的 `Competition (indexed value)` 是 0–100，
长得和 KD 一模一样，**衡量的却是广告竞价竞争**——转换器**拒绝**做这个映射，
理由见 `src/reddit_radar/keyword_planner.py` 的模块文档。

于是稀缺资源反过来了：**量与 CPC 现在免费且批量，KD 成了要省着用的那个。**
转换器因此产出一份按 `volume × cpc` 排序的 KD 待查清单——把有限的 KD 查询
（Semrush 免费档 10 次/天，或 SERP 权威压制读数）花在商业价值最高的词上。

对比旧流程：过去每个候选词都要花一次 Semrush 查询才能同时拿到三个指标。

## 阶段与命令

### S-1 `keyword new-word-watch` — 每小时找新词（新词这条路的入口）

新词没有搜索量和 KD，下面 S1b/S2 会把它们全部筛掉，所以新词不走 S0–S3，走这一条。
默认种子词不含 `game` 和 `trend`：第一次试跑时这两个词带回来的全是 NFL、时尚和道琼斯，游戏改由 Steam 提供。
Trends 的上升词必须和它的种子词有共同的词，否则当作 Trends 塞的凑数词丢掉（`ai video` 下的 `healthy cooking tools`）。
方法见 `skills/keyword-validation/references/new-words.md`。

```bash
# 跑一轮
python3 -m src.reddit_radar.cli keyword new-word-watch

# 每 60 分钟一轮，一直跑；有空着的词时发 macOS 通知
python3 -m src.reddit_radar.cli keyword new-word-watch --every 60 --notify
```

每轮：

1. **收集线索**（新名字只当线索，不直接当词）：
   - **Trends 上升查询**：种子词是 64 个具体工具短语（`qr code generator`、`pdf to word`、`background remover`、`tiktok downloader`……，从哥飞的常见搭配和 tinywow、veed.io 的工具清单里和用户一起选的）加 5 个新玩法词（`ai video` 等）；每轮轮换 8 个，约 9 小时轮完一遍。工具短语下的上升查询必须还带明确工具字眼；新玩法词下的当线索去补全。2026-10-10 前用的是光秃秃的词根（extractor、simulator），带出的是排风扇和游戏
   - **Google 联想新词**：每轮把 64 个工具短语的联想全扫一遍，以前没出现过的联想打分排序、不删（`--no-suggest-new` 关）：含有从没见过的词（`qr code generator for threads` 里的 threads）最高分、先查；旧词新组合（`image to video ai generator free`）其次；只换了修饰词（free、online、年份、币种）的先不占检查额度，连续两轮出现再升上来。第一次读到的短语只建基线；基线每轮累积，头几天噪音多
   - **Hugging Face 热门**：近 45 天新建的图像、视频、语音类模型和 Space（`--no-hf` 关）
   - **X 新玩法帖**：主要读 5 个天天发 AI 新工具、新效果和提示词玩法的博主近 3 天的帖子（`--x-curators`，默认 minchoi、EHuanglu、techhalla、godofprompt、Artedeingenio），再用几个简单短语搜一遍（`"new ai trend"` 等，排除币圈词）。读之前先按每条帖子的「显示原文」切回原文（只切换显示，不改设置），从引号、话题标签和多词专名里取名字；原帖附在 `latest.md` 里给人读（`--no-x-trends` 关）
   - X 高赞带链接帖里 30 天内注册的新站（`--no-x-links` 关）
   - 默认关：AI 大厂官方账号（`--labs`，大厂新模型当天就被聚合站包装）、Steam 新游戏（`--steam`，游戏名是专有名词）
2. **变成工具搜索词**：每个线索拿去 Google 联想补全，只留带工具字眼的完整说法；Hugging Face 的还要对得上模型类型（图生视频只认 video 类说法），开发者在搜的（lora、github、comfyui）不要
3. **检查**新出现的词：用户 Chrome 读第一页（每次之间停 `--serp-pause` 20 秒，防 Google 人机验证），每个站用 RDAP 查注册日期，给出判定——

| 判定 | 意思 |
| --- | --- |
| `held` 已被占 | **先判这个**：搜索词点名了已经提供这个工具的网站，且它在第一页（`rotowire cfb optimizer`、`nord password generator`）；只带 tracker/detector/optimizer/planner 这类歧义词、第一页又没有工具页也没有新站——搜的是信息不是工具（`moab 240 tracker`）；第一页超过 3 个正经网站（老牌站、名字带这个词的老站）；官方站一家占了一半以上（`elevenlabs v4`）；新站超过 5 个；或者只来自 Trends / 实验室帖子、但以前就一直有人搜。体育、新闻词也落在这里 |
| `claimed` 已有新站在做 | 第一页有近 60 天注册的域名（≤5 个）。新词被几个人同时上站是正常的，**会提醒**，并列出新站和注册日期 |
| `open` 空着 | 都没有。**会提醒** |
| `unchecked` 没读到 | 第一页读不出来（比如 Google 人机验证）。下一轮重查，绝不当成空着 |

**要找的是工具站的搜索词**：搜的人想在某个网站上用一个在线工具。词里出现工具字眼还不够——带 generator、converter、calculator、editor、template、online、free 这类明确词的，搜索词本身就说明要工具；只带歧义词的，要第一页上有工具页或新站才算。Trends 来的词先查新不新，旧词不再花一次 Google 搜索。

**纯前端能不能做**：每个词按字面判断一次——带 AI 生成、语音、换脸、下载器、爬虫、翻译、API，或「视频/图片/音乐 + 生成器」的，要后端或模型；转换器、计算器、编辑器、模板、九宫格、检查器、非 AI 的生成器、提示词页，纯前端能做。检查队列、提醒和 `latest.md` 都把「能」排在前面。原因：hotel lobby、Burning Bridges 这类 AI 视频玩法，几天内就被自带生成能力的聚合站做了页面；新手单人能抢的是不需要服务器和模型账单的那类。

游戏（Steam 来的）不看老牌站数量（游戏的第一页本来就是商店、媒体和百科），只看两样：有没有专门为它做的站，以及 IGN、Game8 这类攻略大站是否已有两个以上。

**前提**：Chrome 开着 `--remote-debugging-port=9223` 且 X 已登录。没开时只跑 Trends 和 Steam，
X 来源和第一页检查整轮跳过，词留到下一轮。

**产出**：`data/watch/state.json`（所有词和判定，跨轮累积）、`data/watch/runs/<时间>.json`、
`data/watch/latest.md`（空着的、刚被抢的、没读到的）。`data/watch/` 不进 git。

**Trends 走浏览器**：Chrome 开着时，Trends 请求在你 Chrome 的一个 trends.google.com 后台标签页里发出（带浏览器自己的 cookie 和 IP）。2026-10-09 本机直连已被限流，走浏览器 8 个种子词全部读到。

**已知限制**：Trends 接口会限流（429），被限流时本轮剩下的种子词记为没读到；
`.io` 等没有 RDAP 的后缀查不到注册日期，这类站只能靠名字判断。

### S0 `keyword source` — 词从哪来

```bash
python3.11 -m src.reddit_radar.cli keyword source \
  --receipt <source-receipt.json> --output-dir <batch>/source
```

四类词源：`competitor_organic` / `autocomplete` / `people_also_ask` / `manual`。
去重时区分「印证」与「重复」：跨源出现提升 `lookup_order`，同源重复只计一次。

免费词源：Google 自动补全公开接口
`https://suggestqueries.google.com/complete/search?client=firefox&hl=en&gl=us&q=<词>`
（注意：按 IP 判定地域，本机解析到新加坡，`gl=us` 不覆盖，结果会混入本地词）。

产出 `lookup-worklist.json`，按 `lookup_order` 排好的逐词查询队列。

### S0b `keyword screen` — 先用免费的 Trends 筛掉死词

```bash
python3.11 -m src.reddit_radar.cli keyword screen \
  --candidates <batch>/source --receipt <trend-receipt.json> --output-dir <batch>/screen
```

**为什么在查指标之前做**：Trends 免费不限量，Semrush 逐词查才是瓶颈。
2026-09-17 的 `estimate template` 花掉一次指标查询、过了 S2、进了 shortlist，
最后被一条 30 秒就能免费查出的趋势塌陷否掉。先查免费的，那次查询本可以不发生。

四种判定：`stable` 保留，`declining` / `seasonal` 丢弃，`insufficient_data` **保留**。

#### 对照词是必填的，而且必须在候选池之外

receipt 里必须给至少一个对照词——与本批领域无关、预期热度平稳的词（如 `coffee maker`）。

**任一对照词也下跌或读不出 → 整批不丢弃任何词**，读数保留在 `withheld_drops` 里不丢失。

理由是实测出来的：2026-09-17 观测到 `estimate template`、`purchase order template`、
`proposal template`、`work order template` 四个彼此无关的词在**同一周（2026-07-12）**
下跌 44–56%。单看一条曲线每条都像需求塌陷，放在一起才看出是数据源动了。
没有对照，预筛会为了省一次查询而系统性误杀好词——那正好反转了它存在的意义。

对照词不能取自候选池：候选不能给自己作证。（这条规则上线第一次运行就拦下了一次真实误用。）

**注意方向与 S3 相反。** S3 的 `unverified` 是「不给通过」——最终关卡默认拒绝；
预筛的「读不出曲线」是「保留」——证据不足不构成丢弃理由。
预筛只为省查询，绝不能成为好词消失的原因。未观测的候选原样保留。

丢弃必须附实际读到的曲线证据。本阶段不是判定，S3 仍会做最终季节性判断。

### S0c `keyword competitor-scan` — 读已经成功的站，而不是猜方向

**推荐作为词源的起点**，优先于 S0 的自动补全展开。

```bash
python3 -m src.reddit_radar.cli keyword competitor-scan \
  --domain <www.example.com> [--section tools] [--ranked] \
  [--limit 100] [--max-rank 10] [--output <batch>/scan.json]
```

**为什么它排在发明词源之前**：2026-09 的十七轮筛选全是「发明一个方向 → 查有没有人占」，
十七个全被占。第十八次反过来——拿一个流量已经证明其选择的站，读它自己建了哪些页、
实际排在哪些词——立刻出了前面十七轮没出过的东西。

两个读法，强度不同：

- **sitemap（免费，无需凭据）**：一个站建过的每个页面，slug 通常就是它**瞄准**的词。
  veed.io 由此暴露 917 个 `/tools/` 页、1,746 个三级页。
- **`--ranked`（约 $0.0005/条）**：它实际**打中**的词，带排名和搜索量。更强，
  因为瞄准和打中是两回事。veed.io 前十名有 14,482 个词，其中
  `webcam test`（9 万/月，第 4）和 `hashtags`（6 万/月，第 3）跟视频剪辑毫无关系——
  **大站用高流量边缘小工具当流量入口，只有查实际排名才看得见。**

`--section tools` 导出该分区的 slug 关键词；`--output` 落盘供后续接 S1b 查指标。

**不要用 KD 筛这里出来的候选。** 见 `docs/keyword-hunt-retrospective-2026-09.md` 第三节：
KD 量的是外链强度，而这类 SERP 是被大量小型专用站占据的，
每个外链都弱所以 KD 极低，实际却极难打。**低 KD + 简单工具是危险信号，不是机会。**

### S1 `keyword plan` — 先冻结阈值

```bash
python3.11 -m src.reddit_radar.cli keyword plan \
  --batch-id <id> --output-dir <batch>/plan \
  --seed "<种子词>" [--domain <领域>] [--all-seeds] \
  --rules-rationale "<为什么用这套阈值>"
```

默认 `max_kd=29 / min_cpc=0.1 / min_search_volume=600`，意图只排除导航。
`--rules-rationale` 是必填：阈值必须带理由，不能成为下一个查不出出处的魔数。

### 中间步骤：逐词查指标（人工）

按 `lookup-worklist.json` 的顺序，逐词打开
`https://www.semrush.com/analytics/keywordoverview/?q=<词>&db=us`，
抄 Volume / Keyword Difficulty / CPC / 意图，整理成 CSV：

```csv
Keyword,Intent,Volume,Keyword Difficulty,CPC
```

文件名必须是 `<seed_id>.csv`（seed_id 见 `plan/semrush-export-template.json`）。

**查不到的指标留空或填 n/a，不要填 0。** 留空会被记为 `unavailable` 并判不通过；
填 0 会让它通过 `max_kd<=29` 制造假通过。

### S1b 取指标 — 两条路，产出同一份 CSV

两个数据源写的是同一个格式（`src/reddit_radar/metric_export.py` 的 `CANONICAL_FIELDS`），
S2 分辨不出来源，也就无从被来源影响。

#### S1b-A `keyword fetch-metrics` — DataForSEO，全自动

```bash
export DATAFORSEO_LOGIN="<dashboard 里的 login>"
export DATAFORSEO_PASSWORD="<dashboard 里的 password>"

python3 -m src.reddit_radar.cli keyword fetch-metrics \\
  --keywords <候选词.txt 或 S0 的 screened-candidates.json> \\
  --seed-id <plan 里的 seed_id> --output-dir <batch>/fetched \\
  [--kd <kd.csv>] [--location-code 2840] [--dry-run]
```

**先跑 `--dry-run`**：它只报要发几个请求，不花钱不联网。

费用是**按请求计的，一次最多 1000 个词，与词数无关**。所以 436 个词打成一个请求
就是一次的钱——把清单砍到 200 个省不下任何东西，反而少拿数据。

凭据只走环境变量，不进文件、不进参数，免得落进 shell 历史或提交物。
注册不要信用卡，送 $1 额度。

接口的 `competition_index` 是 0–100 的广告竞价竞争度，**不映射到 KD**，理由同下。
`search_volume` 为 null 的词留空而**不是写 0**——写 0 会以「量太小」的名义
通过 `>= min_search_volume` 的判定，把「不知道」悄悄变成「不够格」。

#### S1b-B `keyword convert-planner` — Keyword Planner 导出，手工一次

```bash
python3 -m src.reddit_radar.cli keyword convert-planner \
  --input <keyword-planner-export.csv> --seed-id <plan 里的 seed_id> \
  --output-dir <batch>/converted [--kd <kd.csv>] [--bid low|high] [--intent Commercial]
```

产出 `<seed_id>.csv`（S2 直接可读）和 `<seed_id>-conversion.json`（转换报告）。

处理掉的格式坑：导出实际是 **UTF-16**、**制表符分隔**（尽管扩展名是 .csv）、
**首行是标题行**而非表头。

三条拒绝，每条都是「导出里没有的数字」：

| 情况 | 做法 | 不做什么 |
| --- | --- | --- |
| 无 KD 列 | 留空，S2 记为显式缺口 | 不拿 `Competition (indexed value)` 冒充 |
| 区间量 `1K - 10K` | 记为不可用，区间存进 `Volume Range` | 不取中位数 |
| `Top of page bid` | 映射到 CPC | 但报告里写明它是出价不是实付点击成本 |

`--kd` 接一个 `keyword,kd` 的 CSV，来源不限——Semrush 免费档，或
`docs/keyword-selection-standard.md` J 节定义的 SERP 权威压制读数。
不给 `--kd` 也能跑：S2 会把每行以 `kd_unavailable` 拒掉，**量与 CPC 照样落盘**，
然后照 KD 待查清单去补。

### S2 `keyword import` — 按冻结阈值筛选并排序

```bash
python3.11 -m src.reddit_radar.cli keyword import \
  --run-dir <batch>/plan --export <batch>/exports --output-dir <batch>/rank
```

产出 `ranked-keywords.json`（按 kdroi 降序）、`shortlist.json`、
`rejected-keywords.json`（每条带拒绝原因与观测值）。

`kdroi = volume × cpc / kd`。任一指标缺失或 KD=0 时为 `None`，排序沉底。

### S2b `keyword family` — 词族结构（可选）

```bash
python3.11 -m src.reddit_radar.cli keyword family \
  --candidates <batch>/source [--ranking <batch>/rank] --output-dir <batch>/family
```

亲缘只由 token 包含决定，不推断语义。`is_isolated=true` 的词赢了也没地方去。
不计算任何分数。

### S2c `keyword levers` — 被拒词的重试方向（可选）

```bash
python3.11 -m src.reddit_radar.cli keyword levers \
  --ranking <batch>/rank [--family <batch>/family] --market US --output-dir <batch>/levers
```

KD 被拒 → 换市场 + 加限定词；量被拒 → 仅换市场；
CPC 被拒或指标缺失 → 无杠杆。只提出该重查什么，不预测结果。
**重查结果开新批次，不回填已冻结的本批。**

### S3a `keyword serp-scan` — 读真实页面一，带流量和建站年份

```bash
python3 -m src.reddit_radar.cli keyword serp-scan \
  --query "<词>" [--port 9223] [--geo us] [--results 20] [--output <batch>/serp.json]
```

走**你自己的 Chrome**（需已带 `--remote-debugging-port` 启动），
借装在上面的 AITDK 扩展给每条结果标注**月访问量 + 域名注册年份**。
**在后台标签页打开，不抢焦点。**

**它修的是两个已记录的缺陷：**

1. **agent 自己读 SERP 看不见工具站。** 沙箱里读 google.com 曾判定
   `nacs adapter compatibility chart`「页面一没有工具」，实际有个 102 车型的查询器。
   而且沙箱 IP 落新加坡，`gl=us` 不生效，读到的是 google.com.hk。走你的 Chrome 两个问题都没了。
2. **KD 在这个场景是坏的。** 三次实证：`standard bathtub size` KD 3 / 页面一全是卖浴缸的；
   `headphone test` KD 3 / 页面一最老域名 1997 年；`video to gif` KD 26 / 页面一站着
   Adobe 和 Canva，月访问中位 3143 万。
   **KD 量外链强度，看不见域名年龄和站点体量——而那才是这类 SERP 的真实压制。**

输出附 `suppression` 摘要：最老域名、2015 年前注册的数量、月访问中位数与最大值。

**不做的事**：不驱动扩展的侧边栏和 popup（那两个要点工具栏按钮，CDP 碰不到），
不碰扩展私有 API 里那个混淆密钥。只用自动注入的 SERP 标注。

读不出来会**抛错**，绝不记成「页面一没有对手」——那正是本模块要终结的那个错误。

### S3 `keyword verify` — 五项人工否决

```bash
# 先出模板
python3.11 -m src.reddit_radar.cli keyword verify \
  --run-dir <batch>/rank --template <batch>/verify-template.json
# 填完后导入
python3.11 -m src.reddit_radar.cli keyword verify \
  --run-dir <batch>/rank --receipt <填好的>.json --output-dir <batch>/verify
```

五项：季节性、谷歌直达、权威站压制、更常见说法 KD、变现门槛。任一否决即否决该词。
receipt 必须精确覆盖 shortlist，每项必填 evidence（空白会被拒绝）。
reviewer 如实署名，agent 观测就写 `actor_type=agent`。

## 已知限制

1. **批量不可行**，见上方数据源决定。一次十几个词。
2. **自动补全发现的词大多测不了**。2026-09-17 实测：16 个长尾候选中 14 个
   Semrush 完全无数据——低于其收录门槛。往长尾走得到的不是低 KD，是没有数据。
3. **自动补全有地理偏移**，接口按 IP 判定，`gl=us` 不生效。

## 参考批次

- `data/raw/kw-calculator-2026-09-16` — 头部词全灭（10 词，KD 49–100）
- `data/raw/kw-invoice-generator-2026-09-17` — 首条零成本完整链路；发票方向
  CPC $4.41–10.75，明显高于 EV 方向的 $0.75–1.16
