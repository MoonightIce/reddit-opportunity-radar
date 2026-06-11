# Linear Update Queue

These updates were prepared on 2026-06-11 but could not be written to Linear because the Linear tool call was rejected by the platform usage limit.

## Target Project

Project: Reddit 需求洞察 Agent
Team: Nancheng

## Update Existing Issue

### NAN-41: 调研 Reddit 数据获取方式与限制

State: In Progress
Labels: codex, Improvement

Add this conclusion:

已决定采用方案 3：混合侦察模式。

- 发现层使用搜索、RSS、手动链接导入等轻量来源。
- Reddit OAuth / Data API 仅在获得合规访问后用于少量详情补充。
- 所有候选内容必须保留原帖链接，人工复核后才能进入机会池。
- 首版避免自动私信、批量抓取和大规模缓存评论全文。

## Create Issues

### 初始化本地 Reddit Opportunity Radar 项目

Priority: High
State: Done
Labels: codex, Feature

本地项目已在 `/Users/chengbinghui/Documents/Reddit` 初始化，包含 README、配置、源码、测试、讨论记录和工作流文档。

验证命令：

```bash
python3 -m src.reddit_radar.cli init-data
python3 -m src.reddit_radar.cli score-sample
python3 -m src.reddit_radar.cli report
python3 -m unittest discover -s tests -p 'test_*.py'
```

### 配置 GitHub 远程仓库并推送初始项目

Priority: High
State: Todo
Labels: codex, Improvement

当前环境没有 `gh` CLI，GitHub 连接器也没有创建仓库工具。需要确认：

- GitHub owner
- 仓库名，建议 `reddit-opportunity-radar`
- public/private，建议先 private
- remote URL

推荐命令：

```bash
git remote add origin git@github.com:<owner>/reddit-opportunity-radar.git
git push -u origin main
```

### 实现混合侦察模式的第一版采集入口

Priority: High
State: Todo
Labels: codex, Feature

首版范围：

- 从 `config/sources.json` 读取 subreddit、搜索 query 和手动链接。
- 支持手动 URL 导入为候选记录。
- 为未来搜索/RSS/API source 预留 source adapter 接口。
- 输出 `data/raw/*.json`。
- 去重并保留原始 URL。

### 沉淀每周 Reddit 机会报告模板

Priority: Normal
State: Todo
Labels: codex, Feature

报告应包含：

- 本期 Top signals
- subreddit、URL、评分、命中关键词和推荐状态
- 人工复核字段：keep / watch / discard
- 机会主题聚类区域
- 下周需要调整的 subreddit、query 和关键词

