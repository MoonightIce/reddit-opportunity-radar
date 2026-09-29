# 新词一轮（2026-09-29）

按 `skills/keyword-validation/references/new-words.md` 跑的第一轮。

**结论：没有找到可以直接做的新词。** 找到的 20 多个新词，每一个在 0–3 天内就被别的新站占了，
不少是在发布之前就被抢注。还没人占的两个，现在搜索量接近 0；另有一个模型词没有专门站点，但在跌。

## 源头与做法

| 源头 | 做法 | 文件 |
| --- | --- | --- |
| Google Trends 上升查询 | `trend_api.fetch_rising_queries`，7 天，种子词 ai / ai video / game / prompt / settlement / template 等 | `rising_7d.json` `rising_utility.json` |
| AI 公司官方 X | 20 个账号，9-21 以后的帖子 | `x_official.json` |
| Steam | 热门新品、热门即将发售 | `steam.json` |
| 热度曲线 | `fetch_series`，30 / 90 天 | `cands_trends.json` `models_trends.json` |
| 量级 | Trends 同组对比 + DataForSEO 锚点（higgsfield 美国 2026-08 月搜索 246,000） | `games_compare.txt` `dfs_volume.json` |
| 第一页 | `keyword serp-scan`，AITDK 标注域名注册日期 | `serp/*.json` |

**量级换算**：候选词与锚点放进同一次 Trends 对比，按 7 天均值之比乘锚点月搜索量。
误差大（±50% 量级），且是「按本周速度折合」，不是真实月量。DataForSEO 对这些新词全部返回空。

## 结果

| 词 | 源头 | 起量 | 折合月搜索（本周速度） | 第一页上的新站（注册日期） | 判断 |
| --- | --- | --- | ---: | --- | --- |
| dressmaker game / wiki / characters | Trends、Steam | 09-15 | ~9 万，仍在涨 | dressmakerwiki.com（09-22，4,270 页）、dressmakerwiki.site（09-24）、dressmakergame.com | 已占 |
| my 9 games（及 movies / albums / animes） | Trends 上升 | 09 中 | ~5 万，仍在涨 | my9games.com（03-01，47 万访问）、.net（09-18）、.top（09-27）；my9movies.net（09-23）、my9albums.com（09-27） | 已占 |
| minimax h3 | Trends 上升 | 07 | ~4.4 万，平稳 | minimax-h3.com、minimax3.com（均 07-30） | 已占 |
| hotel lobby ai video（及 template / generator） | Trends 上升 | 09-17 | ~2.7 万，过峰 | CapCut、Kapwing、media.io、LightX；aireel.net、supermaker.ai（2025） | 大站已占 |
| qwen image 2.1 | 官方 X、Trends | 09-18 | ~2 万，24h 内降到 ~0.7 万 | **无专门站**；qwen-image.org（2025-08，12.5 万访问）做的是上一代 | 见下 |
| seedance 3.0 | Trends 上升 | 早于本轮 | — | 7 个套壳站，2026-02 至 04 注册 | 已占 |
| kling 4.0 / 4.0 flash | 官方 X | 09-28 | ~500（美国未起量） | kling3.io、klingmotion.com（2025-12）、openart、morphic、topview | 已占 |
| elevenlabs v4 | 官方 X | 09-28 | — | 第一页全是官方 | 不做 |
| genjutsu ai | Trends 上升 | 08-29 | — | Higgsfield 产品名 | 品牌词，不做 |
| ai rap video generator | Trends Breakout | 09-15 | — | revid、freebeat、invideo、higgsfield | 老词 |
| chatgpt mascot prompt | Trends 上升 | 09-11 | — | — | 09-23 见顶，已跌到 17% |
| iphone 16 settlement claim | Trends 上升 | 09 下 | 已过峰 | 官方理赔站 + Wired / CBS | 不做 |
| cvs / doordash 和解 | Trends 上升 | — | — | 官方站 + 全国性媒体 | 不做 |
| nivalis nights wiki | Steam 即将发售 | 09-29 发售 | — | 7 个 wiki 域名，07-03 至 09-28 | 已占 |
| songs of glimmerwick wiki | Steam 即将发售 | 09-30 发售 | ~0 | songsofglimmerwick.wiki（09-28）、glimmerwick.wiki（09-26） | 已占 |
| scam with your friends wiki | Steam 即将发售 | 11-05 发售 | ~1.3 万 | 2 个 .wiki（09-26、09-28） | 已占 |
| probably stolen wiki | Steam 即将发售 | 10-28 发售 | ~0 | probablystolenwiki.com（08-10，2.9 万访问）、gamewikistation | 已占 |
| wardogs / how to fish wiki | Steam 热门新品 | 08–09 | ~10 万 / ~3 万 | wardogs.wiki（08-08）、howtofishgame.wiki（08-21，4.8 万访问） | 已占 |
| **paperhead** | Steam 即将发售 | 10-10 发售 | ~0 | **无专门站** | 未占，无量 |
| **mogged: looksmaxx or die** | Steam 即将发售 | 10-01 发售 | ~0 | **无专门站**（`mogged game` 被 Omoggle 相关站混占） | 未占，无量 |

### qwen image 2.1 为什么只是「有条件」

- 精确词第一页：官方、Hugging Face、GitHub、ComfyUI、HN、Reddit、Krea、layer.ai，没有套壳站
- 但热度在跌：09-23 见顶，最近 24 小时只有本周均值的三分之一
- 上升子词是 comfyui / gguf / huggingface——**本地跑模型的人**，不是找在线工具的人
- Qwen 是阿里的品牌，不能进域名；上一代的套壳站随时会补 2.1 的页面
- 要么自己部署开源权重，要么按次调 API，都有成本

## 这一轮真正说明的事

**不是方法错了，是太慢了。** 哥飞说 Trends 比别处晚两三天；本轮每个从 Trends 找到的词，
第一页上都已经有 2–3 天前注册的新站。游戏更早：Nivalis Nights 发售当天已有 7 个 wiki 域名，
Seedance 3.0 的 7 个套壳站 2026 年 2–4 月就注册好了。

2026-03 第 1 名抓到词时，那个词还在 Trends 相关查询的第 2 页——是按小时算的领先。
一天手动扫一次，永远是第四、第五个到的。

## 已知问题

`serp-scan` 在个别行把相邻结果的 AITDK 标注记错了：例如 `hotel_lobby_ai_video.json` 第 2 行
reddit.com 的 435,990 / 2021-10-04 实际属于第 3 行 lightxeditor.com。本轮的判断只用了专门站自己那一行的注册日期，不受影响。
