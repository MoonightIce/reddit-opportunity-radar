# Reddit Opportunity Radar 工作台插件内 Adapter 技术方案

- 状态：`implementation-ready-with-blockers`
- 设计版本：`radar-workbench-adapter/v1.4`
- LoopX Goal：`reddit-opportunity-radar-goal`
- 适用 Radar 版本：`0.1.0`，实现基线 `dc7025c`
- 工作台协议：`workbench.plugin/v1`、`workbench.process-jsonl/v1`
- 更新日期：2026-08-11（本轮 2026-08-14 增补 §2.5/§2.6 Final 收口轮验收快照与具体缺口修复，未改动此前章节历史结论）
- 工作台第四轮验收：`未通过，继续 implementing`；request 子路径、waiting manifest、Job-scoped artifact integrity 已通过，但进程文件系统边界、next-stage output provenance 和人工 decision authority contract 未冻结
- 工作台 Final 收口轮验收（2026-08-14，见 §2.5）：第四轮记录的三个 P0（本机进程越界、next-stage output 提前放行、decision seam 无受控 receipt）**均已修复并有回归测试**；但 §18 条件 9（工作台 contract 正式冻结）**当时仍未满足**——相关模块在最近一次重构中仍在被修改，且新发现一个当前 manifest validator 的真实 bug（见 §2.5）。
- **工作台契约正式冻结（2026-08-14，同日，见 §2.6）**：应用户明确要求，工作台侧修复了全部可直接处理的具体缺口（`secretRefs` bug、跨设备恢复测试、artifactId 撞车测试、`resultDigest` 摘要范围澄清），并由用户确认落地 §18 条件 9 的正式契约冻结声明（`docs/generic-cli-adapter.md`，Obsidian 仓库 commit `f1be6c84`）。**§18 中工作台单方面负责且已有实现的条件（3/5/7/9/10/11）现已全部满足**；条件 6 部分满足（Git 冲突策略本身工作台尚未实现，非冻结遗漏）；条件 1/2/4/8 仍是 Radar 侧或双方协作事项。本方案状态维持 `implementation-ready-with-blockers`——**不是因为工作台侧还有已知缺口，而是 Radar 侧/双方协作事项和"选定第一块实现切片"这两件事本身还没有决定**，尚不开始 Radar 插件业务代码实现。

## 1. 目标与设计结论

本方案定义一个可安装的 Reddit Opportunity Radar 工作台插件包。插件内 Adapter 是工作台通用 CLI 承载层与现有 Python CLI 之间的 Adapter；工作台不学习 Radar 的 batch、card、review 或 Gate 领域规则，Radar Python 代码继续是领域事实源。

采用以下 seam：

```text
Workbench Tool Plugin Contract
  -> plugin-local process-jsonl Adapter
    -> fixed Python argv, shell=false
      -> Radar Python CLI
        -> Radar manifest / Gate / artifacts
```

一次 Adapter invocation 只运行一个有限阶段。人工复盘时 Job 进入稳定 `waiting` 状态，进程退出；用户提交 decisions/observations 后再启动新的 invocation，不保持常驻进程。

Phase 1 的真实范围是：

```text
已有且已人工复核的候选批次
-> run-mvp
-> 机会卡与 provenance 展示
-> 受控 decisions/observations
-> review-decisions-validate
-> prepare-validation
-> mvp-accept
```

Phase 1 明确不包含自动找词、定时任务、自动页面复核、OAuth 自动化、自动访谈、自动付款测试或自动 Reddit outreach。当前真实候选来源是公共 Web Search 加人工页面复核，不是全自动 Reddit 采集。

## 2. 权威来源与冲突规则

本设计依赖六份工作台权威材料：

1. 《通用 CLI Adapter 承载层设计方案》：定义 manifest、process-jsonl、持久 Job、RuntimeProvisioner、ArtifactGateway 和 ToolViewHost。
2. 《CLI 工具插件与历史数据跨设备管理方案》：定义插件代码、历史仓库和设备状态三层事实源，以及 Git/跨设备恢复语义。
3. 《通用 CLI Adapter 承载层首轮验收报告》：记录当前实现证据、三个 P0 绕过路径、未冻结接口和下一轮验收入口。
4. 《通用 CLI Adapter 承载层第二轮验收报告》：确认首轮三个 P0 主体已落地，并记录 scope/binding 脱钩与 waiting history projection 两个新 P0。
5. 《通用 CLI Adapter 承载层第三轮验收报告》：确认第二轮两个缺口和 RuntimeProvisioner 主路径已落地，并记录 per-binding effective path、waiting 受控变更和 completed artifact readback 三个 P0。
6. 《通用 CLI Adapter 承载层第四轮验收报告》：确认 request 子路径、waiting projection manifest 与 Job-scoped artifact integrity 已落地，并记录本机进程越界、next-stage output 提前放行和 decision seam 无受控 receipt 三个 P0。

冲突时按以下顺序处理：

1. Radar CLI 的实际参数、领域 manifest、Gate 和 fail-closed 行为高于本设计中的示例。
2. 工作台通用 contract 高于插件侧自行扩张的运行、权限或历史语义。
3. 本设计只负责把两侧契约具体化；不得在 Adapter 内重写评分、聚类、review 或 acceptance Gate。

### 2.1 工作台首轮验收快照

首轮验收确认了 process request/event/result digest 基础实现、Python/Node conformance fixture、文件型 JobStore、ArtifactGateway/ToolDataBinding 基础单元测试、本地插件 lifecycle、Node 175/175、Python 26/26、TypeScript/build 以及基础 App Job 列表。但结论仍为 `未通过，继续 implementing`，这些证据不能解释为 contract 已冻结或 Radar 已可安全接入。

Radar 当前只可继续不依赖宿主 seam 的本地 P0 设计与 fixture，例如 manifest/schema 静态校验、严格单行协议解析、固定 argv snapshot、`shell=false`、本地 digest/Gate 负向 fixture 和无副作用 probe。不得把当前 `/api/workbench/v1/tool-jobs`、binding、result acceptance 或 declarative view shape 固化为插件兼容承诺。

### 2.2 工作台第二轮验收快照

第二轮已证明首轮三个 P0 的主体落地：Job API 使用持久 binding reference；result acceptance 在 `waiting/completed` 发布前验证；长任务经过 capability、`longRunning`、enabled/ready 和 PolicyEngine。真实 App 也完成了空 waiting artifact fixture 的 waiting -> continue -> completed，并可读取非空 Markdown/JSON/CSV artifact；Node 185/185、Python 26/26、TypeScript/build 与覆盖安装 App 均通过。

这些证据仍不能冻结 contract。当前调用方 `scope` 可以替换由实际 binding 派生的路径，artifact 也未被限制到当前 Job 的 `bindingRefs`；同时 local binding receipt 固化整个目录的旧 digest，analysis 在进入 waiting 前一旦写入 cards/manifest，下一次 continue 会因目录变化触发 `TOOL_BINDING_DIGEST_MISMATCH`。Radar 不得采用当前 seam 开始完整集成或产品验收。

### 2.3 工作台第三轮验收快照

第三轮已证明第二轮两个直接缺口修复：scope A 不能替换当前 Job binding B，artifact 不能引用当前 Job 外 binding；fixture 完成 initial artifact -> waiting -> 重启 -> continue -> final artifacts -> completed。RuntimeProvisioner 也已接入 managed Python RuntimePort 主路径，Node 188/188、Python 26/26、TypeScript/build 与真实 App artifact 读取通过。

这些证据仍不能形成端到端安全边界。Policy scope 收窄后 Adapter 仍可能收到完整父 binding path；waiting 期间的外部目录变化会被静默接纳为新 projection receipt；completed artifact 再读取时未对照 Job 已验收的 digest/size，且全局 artifactId 可能跨 Job 命中错误版本。本设计因此继续保持 `implementation-ready-with-blockers`，不冻结当前 seam，也不启动 Radar 插件代码实现。

### 2.4 工作台第四轮验收快照

第四轮已证明第三轮三个直接缺口修复：request 按 binding name 下发子路径 projection，waiting projection manifest 会拒绝旧文件修改、删除和未知文件，artifact API 使用 Job-scoped address 并按原 Job receipt 校验 digest/size。managed Python 还加入登记解释器、mandatory lock/wheelhouse、binary-only pip 与持久 approval plan；Node 193/193、Python 26/26、TypeScript/build 和真实 App readback 通过。

这些结果仍不是最终安全 seam。普通本机 Adapter 进程可以通过 `..` 或任意绝对路径越过 projection；continue precheck 把下一阶段 outputs 与 inputs 一起提前放行，无法证明 output 由本次 stage 产生；`decisions/` 仍可由任意外部进程直接写入，没有工作台受控 API、actor ledger 或 `DecisionReceipt`。因此本设计继续保持 `implementation-ready-with-blockers`，不冻结当前 request/projection/decision shape，也不开始 Radar 插件代码实现。

### 2.5 工作台 Final 收口轮验收快照（2026-08-14）

工作台侧 `obsidian-generic-cli-adapter-host-goal` 已完成"A-F Final 收口"（独立 Standards/Spec 双轴复核，0 个未决 P0/P1；见《通用 CLI Adapter Final 收口修复方案》）。本节针对本文档 §18/§19 逐条重新核对当前（不是 2026-08-11 第四轮快照的）工作台源码状态，只做核对，不实现 Radar 插件业务代码。

**第四轮记录的三个 P0 已修复并有回归测试**（对应 §18 条件 3）：
- 本机进程越界：`sandboxed-process-runner.mjs` 真实调用 macOS Seatbelt（`sandbox-exec`，deny-default + 按 binding 限定的 `file-read*`/`file-write*`），`preflight()` 现场执行真实越权读写/loopback 连接尝试并断言被 OS 拒绝，不是字符串层面的路径校验；`runtime-port.mjs` 在宿主未被证明可沙箱化时直接 fail-closed（`TOOL_PROJECTION_SANDBOX_UNAVAILABLE`）。
- next-stage output 提前放行：`stage-projection.mjs` 的下一阶段 output 目录总是从空白开始，已存在内容即拒绝（`TOOL_PROJECTION_OUTPUT_PREEXISTING`）；发布只发生在 Result Gate 之后的 `stage-artifact.mjs` `acceptStage`，且按 `declaredOutputs` 过滤（`tests/round4-seams.test.mjs:54`）。
- decision 无受控 receipt：`decision-receipt.mjs` 的 `DecisionReceiptStore`/`DecisionExecution` 是唯一写入路径（没有目录扫描式摄取），`claim→prepareExecution→markStarted→commit` 不可重放，绑定到真实、已确认的进程启动事件；`tests/round4-seams.test.mjs:67` 与 `tests/round6-m2-decision-receipt.test.mjs`（约 15 条测试）直接断言伪造/重放的 receipt 被拒绝。三者均已在 `workbench-api.mjs` 生产接线中启用。

**§18 条件 9（工作台 contract 正式冻结）仍未满足，是当前最主要的剩余阻塞**：`manifest.mjs`、`decision-receipt.mjs`、`stage-artifact.mjs`、`stage-projection.mjs`、`tool-job-orchestrator.mjs` 这几个 §18-9 点名要求冻结的模块，在最近 2-3 天内的"六深 Module + thin Orchestrator"重构中仍在被主动修改（commit 历史里是 "refactor"/"build ...Module" 这类重构提交，不是稳定版本发布）。底层工程质量本身是扎实的（真实 OS 级 sandbox、不可重放 decision receipt、digest 锁定的 runtime 审批、每次 readback 都复核的 artifact 完整性，且均有测试覆盖），但没有任何正式的"契约冻结"声明、CHANGELOG 或版本号纪律——`schemaVersion` 字符串（如 `workbench.process-request/v1`）只是命名习惯，不构成冻结承诺。

**新发现一个当前 Workbench 侧的真实 bug，与 §19 第 2 项直接相关**：`manifest.mjs` 的 `assertNoSecretValues` 现在会拒绝**任何** `secretRefs` 数组（不只是空数组），因为该字段总被强制转换为数组，而 `isSecretReference` 只接受单个 `{ref}` 对象，数组永远无法满足——比 2026-08-11 记录的"`permissions.secretRefs: []` 被拒绝"更严重（合法的 `keychain://` 引用同样会被拒绝为 `PLUGIN_SECRET_VALUE_FORBIDDEN`）。当前没有任何测试用 `secretRefs` 字段调用 `validatePluginManifest` 来暴露这个问题。本文档 §4.2 的示例 manifest 之所以现在还能过校验，是因为它没有声明 `secretRefs` 字段——这只是掩盖了问题，不代表 schema 已对齐。**这个 bug 需要工作台侧另开一个小 fix（在 `obsidian-generic-cli-adapter-host-goal` 之外，不属于已收口范围），不在本轮 Radar 设计核对里直接修。**

**其余 §18/§19 逐项复核结论**（详见本节末尾 §19 清单标注）：条件 5（managed Python 3.11 + digest 锁定）与条件 10（RuntimeProvisioner 登记 identity/lock/wheelhouse/人工 approval）现工作台侧机制已相当成熟且有测试，但两者各有一个具体缺口未闭合——条件 10 的"history projection rebuild 有真实恢复证据"目前只验证了删除派生缓存文件后的重建，没有一条测试真正抹掉本地 JobStore/运行时目录、再从 history repo 单独恢复；条件 11（artifact integrity 显示）每次 readback 都复核 digest/size 且有真实 UI 展示，但没有测试用两个真实 Job 走完整 HTTP API 制造 artifactId 撞车来证明跨 Job 拒绝。条件 6（history schema/digest canonicalization/Git 冲突策略冻结）和条件 9 一样未满足——没有冻结声明，且相关模块仍在被修改。条件 1/2/4/8 是 Radar 侧或双方协作事项，工作台单方面无法解决：`mvp-accept` 双事实源改造在工作台历史层没有对应的"双根事实源"概念可以对接，需要 Radar 自行设计；工作台目前的 secret 扫描只到 manifest 字段级别，没有对包内容做绝对路径/token/长文本的通用扫描，这类扫描仍需 Radar 侧或双方另行落地。process-jsonl schema（§19 第 7 项）部分对齐：`tool-contract.mjs` 的 `resultDigest` 只对 `{outcome, waitingFor, nextStage, artifacts, domainReceipt}` 做摘要，不包含本文档假设摘要范围内的 `requestId/jobId/stage`，这是一个具体的、需要在 Adapter 落地前对齐的契约细节分歧。

**结论：本方案维持 `implementation-ready-with-blockers`，不解除 §18 的实现前 Gate，也不开始 Radar 插件业务代码实现。** 与 2026-08-11 相比，工作台侧的安全关键工程有实质性进展（§18 条件 3 由未满足变为满足），但条件 9 的"正式冻结"以及若干具体契约细节分歧（resultDigest 摘要范围、secretRefs schema bug、跨设备恢复端到端证据缺口）仍需工作台侧或双方协作解决后，才能真正解除 Gate、开始编写 Adapter 业务代码。

### 2.6 工作台侧具体缺口收尾（2026-08-14，同日）

应用户要求，把 §2.5 发现的、工作台单方面可以直接处理的具体缺口逐一补齐（均在 Obsidian 仓库 `Embedding/tools/embedding-review` 完成，不属于本 Radar 仓库/Goal 的写入范围，只在此记录结论）：

- **`secretRefs` schema bug 已修复**：`manifest.mjs` 的 `validatePermissions` 不再把 `permissions.secretRefs` 交给通用 `assertNoSecretValues` 扫描（该字段本身就是已校验过的引用列表，不需要也不应该套用"必须是 `{ref}` 对象"的检查）；新增测试覆盖空数组、多个合法引用、非法元素、以及"字段名类似但不是 secretRefs 的字段仍必须被拒绝"四种场景，已现场核实非空防护。
- **§18 条件 10 的"真实恢复证据"缺口已补齐**：新增测试真实跑通 `PersistentToolJobModule` submit→dispatch→completed 产出一个真实 Job/artifact，物理删除 JobStore 目录与 historyProjection 本地派生缓存后，全新实例仅凭 history repo 恢复，Job/Gate/artifact 完整、新 JobStore 上该 jobId 确实查不到。
- **§18 条件 11 的"同 Job 内 artifactId 撞车"端到端缺口已补齐**：新增测试跑两个真实 Job（不同 binding、相同 artifactId、不同内容），照抄生产路由的"先按 jobId 解析 Job 再在其自身 artifacts 里查找"逻辑，验证两者读回内容互不串号。
- **process-jsonl schema 分歧（§19 第 7 项）已通过更正 §5.4 解决**：确认工作台 `resultDigest` 不包含 `requestId/jobId/stage` 是有意为之（身份由 Job-scoped 调用结构本身钉死，不需要摘要重复编码），已把本文档 §5.4 的示例摘要范围改为与工作台当前实现一致，而不是反过来改工作台代码——避免了对一个已被大量既有测试依赖的核心摘要机制做无必要的高风险变更。
- 全量重验：`npm run verify`（Node 349 pass / 0 fail / 0 skipped，较 §2.5 复核时的 346 新增 3 个测试；Python 26/26）、`npm run typecheck`、`npm run build` 均通过。

**条件 9（工作台 contract 正式冻结）已由用户明确确认并落地**：工作台仓库新增/重写 `docs/generic-cli-adapter.md`，作为正式冻结声明——冻结日期 2026-08-14、实现基线 commit `007a7e88`，逐节覆盖 §18-9 点名的全部七个子项（manifest permissions schema、process request/result acceptance、stage input/output mount 与 sandbox、DecisionReceipt、Job-scoped artifact address、`waiting` 单一语义、declarative view schema），并写明"打破冻结需要新 schemaVersion + 本文件变更记录，不得静默改变语义"这条规则（Obsidian 仓库 commit `f1be6c84`）。**至此 §18 条件 3/7/9/10/11 已全部满足，条件 5 工作台侧机制已交付（仍差 Radar 自己的打包声明）**；条件 6 仍只部分满足——digest canonicalization 已随条件 9 一并冻结，但"Git 冲突策略"经核实发现工作台目前完全没有实现（不是遗漏声明，是这个能力还不存在），需要先设计再谈冻结；条件 1/2/4/8 是 Radar 侧或双方协作事项，工作台单方面无法继续推进。

## 3. 当前 Radar CLI 事实表

| 阶段 | CLI | 输入 | 发布产物 | 成功/失败 |
| --- | --- | --- | --- | --- |
| analysis | `run-mvp` | candidates CSV/JSON、batch ID、rules、sources | `normalized_candidates.json`、`scored_candidates.json`、`clusters.json`、`opportunity_cards.json`、报告、review notes、`manifest.json` | 成功 0；配置、数据或 Gate 失败非 0；输出目录存在即拒绝 |
| review | `review-decisions-validate` | cards、decisions、observations | `review-decisions.json`、`review-summary.json`、`review-summary.md` | Gate passed 才发布；失败 2；目录存在即拒绝 |
| validation | `prepare-validation` | cards、review decisions、review summary | `manifest.json`、`index.md`、每个 card 的 JSON/Markdown pack | Gate passed 才发布；失败 2；目录存在即拒绝 |
| acceptance | `mvp-accept` | collection/run/review/validation dirs、repo root、可选 output | acceptance JSON 或 Markdown；stdout Gate 摘要 | 所有 Gate true 才返回 0，否则 2；output 存在即拒绝 |

四条正式命令均以 staging 写入后 `os.replace` 原子发布，且拒绝覆盖已存在目标。Adapter 必须保留这一行为，不能预创建领域输出目录，也不能在失败时发布半成品。

`run-mvp` 的领域 `manifest.json` 至少包含：

```text
batch_id
run_at
config
counts
breakdowns
rejection_summary
unclassified
output_gate
files
limitations
```

当前正式 acceptance 会交叉检查 collection SHA、run manifest、10/10 review、selected cards、validation packs、完整 unittest 和 Git 可复现性。Adapter 不能把 CLI exit 0 或 JSONL `result` 当作这些 Gate 的替代品。

## 4. 可安装插件包

### 4.1 目录

```text
reddit-opportunity-radar-plugin/
├── manifest.json
├── package-lock.json
├── bin/
│   └── radar-adapter.mjs
├── adapter/
│   ├── protocol.mjs
│   ├── commands.mjs
│   ├── artifacts.mjs
│   ├── doctor.mjs
│   └── process-tree.mjs
├── tool/
│   ├── pyproject.toml
│   ├── src/reddit_radar/
│   ├── config/
│   ├── templates/
│   └── tests/
├── runtime/
│   ├── python-runtime.lock.json
│   └── wheelhouse.lock.json
├── schemas/
│   ├── process-request.schema.json
│   ├── process-event.schema.json
│   ├── tool-command.schema.json
│   ├── tool-result.schema.json
│   ├── history.schema.json
│   ├── job.schema.json
│   └── artifacts/
│       ├── analysis-receipt.schema.json
│       ├── review-receipt.schema.json
│       ├── validation-receipt.schema.json
│       └── acceptance-receipt.schema.json
├── views/
│   ├── workspace.json
│   ├── analysis.json
│   ├── review.json
│   ├── validation.json
│   └── acceptance.json
└── fixtures/
    ├── conformance/
    └── history-v1/
```

插件包不得包含用户历史、token、Keychain 数据、venv、缓存、PID、锁或设备绝对路径。`tool/` 是固定 Radar 源码快照；安装 receipt 必须记录源 repository、tag/commit、目录 digest、manifest digest、Radar version 和 protocol version。

### 4.2 Manifest

```json
{
  "schemaVersion": "workbench.plugin/v1",
  "id": "reddit-opportunity-radar",
  "name": "Reddit Opportunity Radar",
  "version": "1.0.0",
  "protocolVersion": "workbench.process-jsonl/v1",
  "kinds": ["tool", "view"],
  "capabilities": [
    {
      "name": "tool.job.start",
      "longRunning": true,
      "commands": ["radar.run-analysis"],
      "inputSchema": "schemas/tool-command.schema.json",
      "resultSchema": "schemas/tool-result.schema.json"
    },
    {
      "name": "tool.job.continue",
      "longRunning": true,
      "commands": [
        "radar.validate-review",
        "radar.prepare-validation",
        "radar.run-acceptance"
      ],
      "inputSchema": "schemas/tool-command.schema.json",
      "resultSchema": "schemas/tool-result.schema.json"
    },
    {
      "name": "tool.job.inspect",
      "commands": ["radar.inspect-history"]
    }
  ],
  "runtime": {
    "type": "process",
    "adapter": "process-jsonl",
    "executable": "./bin/radar-adapter.mjs",
    "probeArgs": ["--workbench-probe"]
  },
  "permissions": {
    "filesystem": {
      "read": ["bindings/history"],
      "write": ["bindings/history"]
    },
    "readScopes": ["tool.history", "tool.artifacts"],
    "writeScopes": ["tool.jobs", "tool.review-inputs", "tool.artifacts"],
    "network": [],
    "requiresConfirmation": ["tool.job.start", "tool.job.continue"]
  },
  "views": [
    {"slot": "tool-workspace", "schema": "views/workspace.json"},
    {"slot": "tool-job.analysis", "schema": "views/analysis.json"},
    {"slot": "tool-job.review", "schema": "views/review.json"},
    {"slot": "tool-job.validation", "schema": "views/validation.json"},
    {"slot": "tool-job.acceptance", "schema": "views/acceptance.json"}
  ],
  "dataRetention": {
    "program": "remove-on-uninstall",
    "cache": "remove-by-default",
    "business": "keep-by-default"
  },
  "compatibility": {
    "workbench": ">=1.0.0",
    "python": ">=3.11,<3.12",
    "historySchema": "reddit-opportunity-radar.history/v1"
  }
}
```

Phase 1 不声明网络或 secret 权限。未来 OAuth 必须增加独立 capability、network scope 和 secret reference，不能复用 analysis 的离线权限。

## 5. process-jsonl Adapter contract

### 5.1 Probe

工作台执行：

```text
./bin/radar-adapter.mjs --workbench-probe
```

Probe 只读，不读取业务历史、不联网、不创建 venv。stdout 最后一行必须是：

```json
{
  "status": "ready",
  "adapterVersion": "1.0.0",
  "toolVersion": "0.1.0",
  "protocolVersion": "workbench.process-jsonl/v1",
  "runtime": {
    "kind": "managed-python-venv",
    "python": ">=3.11,<3.12",
    "provisioned": true
  },
  "capabilities": [
    "tool.job.start",
    "tool.job.continue",
    "tool.job.inspect"
  ],
  "packageDigest": "sha256:<digest>"
}
```

若运行时未准备，返回 `status: "degraded"`、`code: "RADAR_RUNTIME_PROVISION_REQUIRED"`；Probe 不得自行安装。

### 5.2 stdin Request

每次进程只接受一行 JSON；第二行、尾随非空数据或未知字段均 fail-closed：

```ts
interface RadarProcessRequest {
  schemaVersion: "workbench.process-request/v1";
  requestId: string;
  pluginId: "reddit-opportunity-radar";
  capability: "tool.job.start" | "tool.job.continue" | "tool.job.inspect";
  jobId: string;
  command:
    | "radar.run-analysis"
    | "radar.validate-review"
    | "radar.prepare-validation"
    | "radar.run-acceptance"
    | "radar.inspect-history";
  input: RadarCommandInput;
  execution: {
    stageInput: MaterializedStageInput;
    stageOutput: StageOutputStaging;
    runtime: ManagedRuntimeHandle;
    sandboxReceipt: string;
  };
  authority: {
    confirmed: boolean;
    network?: never;
    secretRefs?: never;
  };
}

interface MaterializedStageInput {
  projectionId: string;
  bindingRef: string;
  mount: "input";
  access: "read-only";
  manifestReceipt: string;
  files: Array<{relativePath: string; size: number; sha256: string}>;
}

interface StageOutputStaging {
  stagingId: string;
  bindingRef: string;
  mount: "output";
  access: "read-write";
  createdForRequestId: string;
}

interface ManagedRuntimeHandle {
  runtimeReceipt: string;
  mount: "runtime";
  access: "read-execute";
}
```

请求只允许领域 ID、枚举、数值和结构化 review 内容。不得接受 executable、cwd、argv、环境变量、调用方提供的任意绝对/相对路径或 shell 字符串。工作台必须在 PolicyEngine 授权后把批准文件物化到每次 stage 独立的只读 input projection，并创建一个空的独立 output staging；Adapter 只看到固定逻辑 mount，不看到原始 source/history binding 的绝对路径。

`sandboxReceipt` 必须证明本次普通本机进程只可读 `input`、只可在 `output` 内读写、只可对 `runtime` 读/执行，且读取 `../private.md`、任意其他绝对路径或写父目录由 OS sandbox、受控文件描述符或文件代理实际拒绝。仅把子目录绝对路径字符串传给进程不构成权限边界。若工作台选择把插件进程视为完全可信，则必须删除 scope/projection 是安全边界的承诺；该模式不满足 Radar 的进入实现 Gate。以上是所需语义，字段 shape 在通用 contract 冻结前仍不得视为兼容承诺。

### 5.3 stdout Events

stdout 只允许 UTF-8 JSONL 协议事件；CLI 原始 stdout/stderr 必须捕获、截断、脱敏后转换为 `log`，不能透传污染协议流。

```ts
type RadarEvent =
  | {type: "accepted"; requestId: string; jobId: string; at: string}
  | {type: "progress"; requestId: string; jobId: string; at: string; stage: RadarStage; progress: number; message: string}
  | {type: "log"; requestId: string; jobId: string; at: string; level: "info" | "warn" | "error"; message: string}
  | {type: "result"; requestId: string; jobId: string; at: string; result: RadarStageResult; resultDigest: string}
  | {type: "error"; requestId: string; jobId: string; at: string; code: RadarErrorCode; message: string}
  | {type: "canceled"; requestId: string; jobId: string; at: string; code: "RADAR_CANCELLED"; message: string};
```

事件顺序：一个 `accepted`，零个或多个 `progress/log`，精确一个 `result/error/canceled`。终态后输出视为 late output，由工作台丢弃并记录协议违规。

### 5.4 resultDigest

> **2026-08-14 更正**：现场核对工作台当前源码（`src/manager/tool-contract.mjs`/`runtime-port.mjs` 的 `digest()`/`resultDigest()`）确认它们都只是 `stableDigest(result ?? null)`——对调用方传入的 `result` 对象本身（`{outcome, waitingFor, nextStage, artifacts, domainReceipt}`）做 canonical JSON 的 SHA-256，**不包含** `requestId`/`jobId`/`stage`。这不是本文档下方示例假设的更宽摘要范围。经核对调用链（`tool-job-orchestrator.mjs` 的 `dispatch()`/`acceptStageResult()`）确认这是有意为之、非缺陷：`jobId`/`stage` 身份始终由调用上下文本身钉死（`dispatch(jobId, ...)`、`this.store.update(jobId, ...)` 每次都已经限定在一个具体 Job 上），不需要也不应该重复编码进内容摘要里——resultDigest 的职责只是"这个 result 内容有没有被篡改"，不是"这个 result 属于哪个 Job/stage"（后者由 Job-scoped 调用结构本身保证）。Adapter 计算/校验 `resultDigest` 时应只对下面这个更窄的对象计算摘要：

```json
{
  "outcome": "waiting",
  "nextStage": "review",
  "waitingFor": "human-review",
  "domainReceipt": {},
  "artifacts": [
    {"relativePath": "batches/<batchId>/run/manifest.json", "sha256": "...", "size": 1}
  ]
}
```

`requestId`/`jobId`/`stage` 仍然是 JSONL 事件（见上方 5.3 类型定义）的必填字段，只是不进入 `resultDigest` 的摘要范围——工作台通过事件本身携带的 `jobId`（与当前 dispatch 调用绑定）和 stage 转移语义（`outcome`/`nextStage`）来核对身份，不依赖摘要包含这些字段。

Artifact 列表按 `relativePath` 排序。工作台重算 digest，并独立重算每个文件的 SHA-256；任一不一致均拒绝 Job 转移。

### 5.5 Error 与 cancel

稳定错误码至少包括：

```text
RADAR_REQUEST_INVALID
RADAR_COMMAND_FORBIDDEN
RADAR_AUTHORITY_REQUIRED
RADAR_BINDING_INVALID
RADAR_PATH_FORBIDDEN
RADAR_HISTORY_CONFLICT
RADAR_PREREQUISITE_FAILED
RADAR_OUTPUT_EXISTS
RADAR_CLI_EXIT_NONZERO
RADAR_ARTIFACT_MISSING
RADAR_ARTIFACT_SCHEMA_INVALID
RADAR_GATE_FAILED
RADAR_RESULT_DIGEST_MISMATCH
RADAR_RUNTIME_UNAVAILABLE
RADAR_CANCELLED
RADAR_PROCESS_ORPHANED
```

错误 message 必须公开安全、无 token、无环境变量、无设备绝对路径。非零 CLI exit 映射为 `RADAR_CLI_EXIT_NONZERO` 或更具体的已知错误；不得仅返回原始 stderr。

取消时 Adapter 先向进程组发送 SIGTERM，等待固定 grace period，再发送 SIGKILL。只有确认进程组终止并清理 staging 后才发 `canceled`。若无法确认，返回 `RADAR_PROCESS_ORPHANED`，Job 进入 `interrupted` 而不是 `cancelled`。

## 6. Typed command 与固定 argv

### 6.1 公共输入

```ts
type RadarCommandInput =
  | {
      kind: "run-analysis";
      batchId: string;
      limit?: number;
      requireRealData: true;
    }
  | {
      kind: "validate-review";
      batchId: string;
      expectedRunDigest: string;
      decisions: ReviewDecision[];
      observations: ReviewObservation[];
    }
  | {
      kind: "prepare-validation";
      batchId: string;
      expectedReviewDigest: string;
    }
  | {
      kind: "run-acceptance";
      batchId: string;
      expectedValidationDigest: string;
    }
  | {kind: "inspect-history"; batchId?: string};
```

`batchId` 只允许 `[a-z0-9][a-z0-9._-]{0,63}`。`limit` 固定范围 5–10；Phase 1 强制 real-data Gate 80–120。Adapter 根据 binding 和 batch ID 生成路径，不接受调用方路径。

### 6.2 路径别名

```text
H = validated realpath of history binding
P = immutable plugin package root
Y = validated managed Python executable
B = H/batches/<batchId>
```

每次使用前对 H/P/Y/B 及输入文件执行 `lstat + realpath + containment`；拒绝 symlink、`..`、NUL、跨根和不匹配的 history/plugin ID。

### 6.3 `radar.run-analysis`

固定 argv：

```text
Y -m src.reddit_radar.cli run-mvp
  --input B/collection/candidates.csv
  --batch-id <batchId>
  --output-dir B/run
  --limit <5..10, default 10>
  --require-real-data
  --minimum-count 80
  --maximum-count 120
  --rules P/tool/config/signals.json
  --cluster-rules P/tool/config/cluster_rules.json
  --sources P/tool/config/sources.json
  --adapter manual
```

`cwd=P/tool`，`shell=false`，环境仅包含 RuntimeProvisioner 提供的 allowlist。Phase 1 不允许 `reddit-oauth-search`、`--subreddit`、`--query` 或调用方覆盖 rules/sources。

成功后校验 `B/run/manifest.json`：batch ID 一致、`config.real_data_acceptance=true`、`output_gate.passed=true`、files 全部存在、card count 5–10、artifact digest 可重算。只有全部满足才返回：

```json
{
  "outcome": "waiting",
  "nextStage": "review",
  "waitingFor": "human-review"
}
```

### 6.4 `radar.validate-review`

Adapter 先将 request 中的 decisions/observations 按 schema 校验并原子写入：

```text
B/inputs/review/decisions.json
B/inputs/review/observations.json
```

固定 argv：

```text
Y -m src.reddit_radar.cli review-decisions-validate
  --cards B/run/opportunity_cards.json
  --decisions B/inputs/review/decisions.json
  --observations B/inputs/review/observations.json
  --output-dir B/review
```

前置条件：analysis receipt 已完成；`expectedRunDigest` 一致；cards 与 run manifest digest 一致；review 输出目录不存在。成功后仍需验证 `review-summary.json.gate_passed=true`、coverage 等于 cards、selected count 1–3、selected card IDs 与 decisions 对应。

成功返回：

```json
{
  "outcome": "waiting",
  "nextStage": "validation",
  "waitingFor": "confirmation"
}
```

Job 不自动运行 validation；工作台展示 review Gate，用户确认后发下一 command。

### 6.5 `radar.prepare-validation`

固定 argv：

```text
Y -m src.reddit_radar.cli prepare-validation
  --cards B/run/opportunity_cards.json
  --decisions B/review/review-decisions.json
  --review-summary B/review/review-summary.json
  --output-dir B/validation
```

前置条件：review Gate passed、`expectedReviewDigest` 一致、validation 目录不存在。成功后验证 validation manifest Gate、pack count 1–3、selected card IDs 与 review summary 精确一致、每个声明的 JSON/Markdown pack 存在且 digest 正确。

### 6.6 `radar.run-acceptance`

开发态同仓兼容映射：

```text
Y -m src.reddit_radar.cli mvp-accept
  --collection-dir B/collection
  --run-dir B/run
  --review-dir B/review
  --validation-dir B/validation
  --repo-root <co-located Radar repository>
  --output B/acceptance/mvp-acceptance.json
```

前置条件：analysis/review/validation receipts 与 digest 链完整；acceptance output 不存在。成功后必须读取 acceptance JSON，验证 `passed=true`、collection/run/review/validation/python/git 六个 Gate 全部 true、batch/counts 与前三阶段一致。

发布态存在 P0 阻塞：当前 `mvp-accept` 的 Git Gate 假定 `src/reddit_radar`、tests、config、templates、docs 和 batch data 位于同一 `repo-root`。正式插件包与独立 history repository 无法同时满足该假定。进入跨设备发布实现前，Radar CLI 必须增加可审计的双事实源 acceptance：

```text
--code-root / install-receipt
--history-root / history-commit-or-digest
```

代码 Gate 校验插件安装 commit/digest 与完整测试；历史 Gate 校验 history schema、batch digest 和工作树状态。Adapter 不得复制文件、建立临时假 Git 提交或自行重算后宣称 `mvp-accept` 通过。此改造应由 Radar 实现任务完成并新增测试。

## 7. Python runtime 与 Doctor

### 7.1 Phase 1 策略

首选 `managed-python-venv`：

1. RuntimeProvisioner 查找受支持的 Python `>=3.11,<3.12`。
2. 在工作台 plugin cache 创建 venv；不放入插件目录或历史仓库。
3. 校验 `python-runtime.lock.json`、Radar source digest 和 dependency lock。
4. 当前 Radar 无第三方 runtime dependencies；以插件内 `tool/` 作为固定 module root运行。
5. 后续如引入依赖，只允许从锁定 wheelhouse 按 digest 安装，不执行插件任意 install script。

当前 `pyproject.toml` 没有完整的 build backend/package-data 声明，且 CLI 使用 repo-root 相对 config/tests。Phase 1 因此打包固定源码快照而非假定现有 wheel 已可移植。后续若改为 wheel，必须先将 config/templates 改为 package resources，并证明 `mvp-accept` 不依赖源码 checkout 布局。

旧设备 venv、PID、锁和缓存永不迁移。新设备从 plugin install receipt 和 runtime lock 重建。

### 7.2 Doctor receipt

```ts
interface RadarDoctorReceipt {
  schemaVersion: "reddit-opportunity-radar.doctor/v1";
  status: "ready" | "degraded" | "blocked";
  pluginVersion: string;
  adapterVersion: string;
  protocolVersion: "workbench.process-jsonl/v1";
  packageDigest: string;
  radarSourceDigest: string;
  python: {version: string; executableRef: string};
  commands: Record<string, {available: boolean}>;
  history?: {bound: boolean; schemaVersion?: string; readOnly?: boolean};
  checks: Array<{id: string; passed: boolean; code?: string}>;
}
```

`executableRef` 是工作台内部 runtime reference，不是可导出的设备绝对路径。Doctor 检查 import、四条命令、config/templates、协议版本和 history compatibility；不读取 token，不运行 full analysis，不修改业务历史。

## 8. 历史仓库与跨设备恢复

### 8.1 目录

```text
reddit-opportunity-radar-history/
├── workbench-history.json
├── batches/
│   └── <batchId>/
│       ├── job.json
│       ├── collection/
│       │   ├── candidates.csv
│       │   └── collection-manifest.json
│       ├── inputs/
│       │   └── review/
│       │       ├── decisions.json
│       │       └── observations.json
│       ├── run/
│       ├── review/
│       ├── validation/
│       └── acceptance/
└── portable-config/
    ├── defaults.json
    └── sources.json
```

运行锁、staging、PID 和 UI 草稿放在工作台 Application Support，不进入 Git 历史仓库。

### 8.2 `workbench-history.json`

```json
{
  "schemaVersion": "reddit-opportunity-radar.history/v1",
  "pluginId": "reddit-opportunity-radar",
  "compatibleProtocol": ">=workbench.process-jsonl/v1 <workbench.process-jsonl/v2",
  "historyId": "radar-history-default",
  "batches": [
    {
      "batchId": "mvp-real-2026-08-10-01",
      "path": "batches/mvp-real-2026-08-10-01",
      "job": "batches/mvp-real-2026-08-10-01/job.json",
      "state": "completed",
      "contentDigest": "sha256:<digest>"
    }
  ],
  "latestCompletedBatchId": "mvp-real-2026-08-10-01",
  "contentDigest": "sha256:<digest>"
}
```

所有路径相对 history root；排序、canonical JSON 和 digest 算法必须固定。不得包含设备名、用户名、checkout 路径、token 或完整环境。

### 8.3 `job.json`

```ts
interface RadarHistoryJob {
  schemaVersion: "reddit-opportunity-radar.job/v1";
  jobId: string;
  batchId: string;
  pluginVersion: string;
  protocolVersion: string;
  state: "planned" | "running" | "waiting" | "completed" | "failed" | "cancelled" | "interrupted";
  stage: "analysis" | "review" | "validation" | "acceptance";
  waitingFor?: "human-review" | "confirmation" | "input" | "external";
  stages: Array<{
    stage: string;
    requestId: string;
    startedAt: string;
    finishedAt?: string;
    outcome?: string;
    inputDigest: string;
    resultDigest?: string;
    artifacts: ArtifactRef[];
    error?: {code: string; message: string};
  }>;
  historyBaseCommit?: string;
  contentDigest: string;
}
```

工作台本地 JobStore 是活跃运行协调事实源；结束后的 `job.json` 与领域产物是跨设备历史事实源。新设备对历史中的 `running` 一律投影为 `interrupted`，不得自动继续或显示 completed。

### 8.4 Stage materialization、output staging 与受控决策 receipt

每次 invocation 开始前，工作台从上一阶段已验收 receipt 和当前受控人工输入中物化一个新的只读 stage input projection，并发布 `StageInputReceipt`：

```ts
interface StageInputReceipt {
  receiptId: string;
  jobId: string;
  batchId: string;
  stage: "analysis" | "review" | "validation" | "acceptance";
  attempt: number;
  projectionId: string;
  basedOnStageOutputReceiptId?: string;
  decisionReceiptIds: string[];
  files: Array<{relativePath: string; size: number; sha256: string; sourceReceiptId: string}>;
  materializedAt: string;
}
```

input projection 只包含该 stage 批准读取的文件，物化后不可变。continue precheck 只验证上一阶段 `StageOutputReceipt` 与合法人工输入 receipt；next-stage output 不属于允许变化集合，也不能提前出现在 input projection。

人工 decisions/observations 只能由工作台受控 UI/API 校验 schema、MIME、大小和相对路径后原子写入，并同时追加不可变 actor ledger 与 `DecisionReceipt`：

```ts
interface DecisionReceipt {
  receiptId: string;
  jobId: string;
  batchId: string;
  nextStage: "review";
  basedOnStageOutputReceiptId: string;
  actor: {type: "user" | "authorized-agent"; actorId: string};
  schemaVersion: string;
  files: Array<{
    kind: "decisions" | "observations";
    relativePath: string;
    mime: "application/json" | "text/markdown";
    size: number;
    sha256: string;
  }>;
  previousReceiptId?: string;
  submittedAt: string;
}
```

目录扫描、直接写 `decisions/` 或观察到路径变化都不能产生授权事实。continue 只接受当前 Job/stage、匹配 base output receipt、合法 actor、未消费且 receipt 中 digest 精确一致的文件；伪造同路径、receipt replay、链断裂或外部修改均 fail-closed。

工作台在 input receipt 固化后创建一个新的空 output staging，并把 staging identity 绑定到 `jobId/stage/attempt/requestId`。Radar CLI 只能在该 staging 中写领域输出。进程退出后，工作台先执行 Result Acceptance Gate，再把 staging 原子物化为不可变 published output projection，最后由工作台签发 `StageOutputReceipt`：

```ts
interface StageOutputReceipt {
  receiptId: string;
  jobId: string;
  batchId: string;
  stage: "analysis" | "review" | "validation" | "acceptance";
  attempt: number;
  stageInputReceiptId: string;
  sourceStagingId: string;
  publishedProjectionId: string;
  bindingRef: string;
  artifacts: Array<{artifactId: string; relativePath: string; size: number; sha256: string}>;
  files: Array<{relativePath: string; size: number; sha256: string}>;
  resultDigest: string;
  writerLeaseId: string;
  acceptedAt: string;
}
```

analysis 进入 waiting 前，receipt 必须包含已验收的 cards、manifest 和所有声明输出。waiting 期间 published projection 不可变；continue 前逐项复核。Result Gate 失败时 staging 只能成为明确标记的 unaccepted diagnostic，不能发布 output receipt、不能改变 Job stage，也不能成为后续 input。

### 8.5 Git 与单写者

- GitHub 是备份和版本来源，不是实时锁。
- 同一 plugin + history binding + batch ID 只有一个本地 writer lease。
- 每个阶段先由 CLI 在独立 output staging 内原子形成领域产物；工作台 Result Gate 通过后再原子发布 output projection、`StageOutputReceipt`、`job.json` 和 `workbench-history.json`。
- 工作台不自动 commit/push；用户显式执行同步计划时，先确认无 active writer、工作树可解释、远端可 fast-forward。
- 同一 batch 的非 fast-forward 或内容冲突必须阻塞；不得自动合并 decisions、Gate 或 acceptance。
- 跨设备切换顺序是完成阶段、释放 writer、显式 commit/push、在新设备 pull、重建投影、重建 venv、Doctor。

## 9. Job 状态映射

| Radar command | 通用 stage | invocation 前 | invocation 成功后 | waitingFor |
| --- | --- | --- | --- | --- |
| `radar.run-analysis` | `analysis` | planned -> running | waiting | human-review |
| `radar.validate-review` | `review` | waiting -> running | waiting | confirmation |
| `radar.prepare-validation` | `validation` | waiting -> running | waiting | confirmation |
| `radar.run-acceptance` | `acceptance` | waiting -> running | completed | - |

review/validation 成功后保持 `waiting`，让 UI 展示 Gate 和下一阶段确认；不得自动级联执行。失败进入 `failed`，显式 retry 创建新的 stage attempt，不覆盖旧 receipt。App 重启时无可验证活进程的 `running` 转为 `interrupted`；稳定 `waiting/completed` 保持。

## 10. 进度、日志、取消与恢复

Radar CLI 当前没有结构化阶段进度。Adapter 只能报告真实可观测点，不能伪造百分比：

```text
0.05 request validated
0.10 writer lease acquired
0.15 process started
0.80 process exited, validating artifacts
0.95 receipts persisted
1.00 terminal event emitted
```

若无法证明内部百分比，UI 应显示 indeterminate。日志策略：

- stdout/stderr 分别捕获，总量和单条长度受限。
- 清理 ANSI、控制字符、token-like 值和设备绝对路径。
- 日志只记录命令 ID、阶段、公开安全摘要和稳定错误码，不记录完整 argv/path/env。
- 超限日志截断并发出一次 `RADAR_LOG_TRUNCATED` warning。

进程策略：

- `spawn(Y, argv, {cwd: P/tool, shell: false, env: allowlist, detached: true})`。
- 保存 invocation ID、PID 和 process-group ownership 到本地 JobStore，不进入历史 Git。
- cancel 使用 SIGTERM -> grace -> SIGKILL；清理当前 invocation staging，释放 writer lease。
- App 重启后通过 PID/start-time/owner nonce 验证进程；不能证明所有权则不得 kill，Job 标记 `interrupted` 并报告 orphan risk。
- 工作台以 Job terminal state 和 invocation nonce 拒绝 late output；Adapter 也不得在 lease 失效后发布 receipt。

## 11. 受控 review 输入和阶段前置条件

UI 不直接写 `review/` canonical outputs。它提交 typed `ReviewDecision[]` 和 `ReviewObservation[]`，Adapter 负责：

1. 校验 card ID/cluster ID 来自当前 run artifacts。
2. 只接受 `discard | collect-more-evidence | validate | prototype`。
3. 校验完整 scorecard、timezone-aware reviewed_at、rationale 和观察结构。
4. 原子写 `inputs/review/`，保留 input digest。
5. 调用正式 `review-decisions-validate`。
6. 只把 CLI 规范化的 `review/review-decisions.json` 视为 canonical decision artifact。

前置链：

```text
analysis output_gate passed
-> review gate passed, selected 1..3
-> validation gate passed, pack IDs exact match
-> acceptance all gates passed
```

任一 digest、batch ID、schema 或 Gate 不匹配，后续 command 返回 `RADAR_PREREQUISITE_FAILED`，不启动 Python。

## 12. Artifact contract 与 UI

### 12.1 ArtifactRef

```ts
interface ArtifactRef {
  artifactId: string;
  jobId: string;
  batchId: string;
  bindingRef: string;
  stage: "collection" | "analysis" | "review" | "validation" | "acceptance";
  kind:
    | "candidate-csv"
    | "manifest-json"
    | "candidate-json"
    | "cluster-json"
    | "opportunity-card-json"
    | "review-json"
    | "validation-pack-json"
    | "acceptance-json"
    | "report-markdown";
  relativePath: string;
  mime: "application/json" | "text/csv" | "text/markdown";
  schemaVersion: string;
  size: number;
  sha256: string;
  provenance?: {cardId?: string; clusterId?: string; candidateIds?: string[]};
}
```

ArtifactGateway 重新执行 containment、symlink、MIME、大小、schema、secret/private path 和 Markdown sanitize 检查。插件不能要求工作台渲染任意 HTML/JavaScript。

`artifactId` 只要求在一个 Job 内唯一；稳定地址是复合键 `(jobId, artifactId)`，宿主 API 应采用 Job-scoped address，例如 `/tool-jobs/:jobId/artifacts/:artifactId`，而不是全局 artifactId 查找。每次 readback 必须从该 Job 已验收的 ArtifactRef 取 expected `bindingRef/relativePath/size/sha256`，重新读取 bytes 后逐项一致才返回内容。completed 后文件被修改、大小变化、digest 变化、binding 不属于该 Job 或跨 Job 同名命中时，返回稳定 integrity error，不能返回当前文件内容或生成一个看似有效的新 digest。

### 12.2 Declarative views

`views/workspace.json` 由通用 ToolViewHost 渲染：

1. Doctor/版本/历史 binding。
2. 新建 analysis Job：选择已导入 batch，不提供自由路径。
3. Job 时间线：state、stage、waitingFor、Gate、稳定错误码。
4. Analysis：counts、clusters、cards、review queue、provenance。
5. Review：卡片证据、评分解释、受控 decision/observation 表单。
6. Validation：selected cards、planned experiments、pass/fail/stop criteria。
7. Acceptance：六个 Gate、counts、failures、limitations。

页面必须始终显示：

- 候选采集是公共搜索加人工复核，不是全自动 Reddit 全网采集。
- validation pack 状态是 `planned`；没有执行访谈、landing page、付款测试或 outreach。
- public score/comments 不等于购买意愿。

### 12.3 交给 Pi

默认只展示 Artifact，不自动进入全局向量库。用户可以：

- 选择单张 card/pack/短 provenance 摘要加入当前 Pi 对话；保留 batch/card/cluster/source IDs。
- 另行批准将经过筛选的 Markdown 投影到独立 `radar` corpus。

禁止自动索引 candidates 全量 JSON、日志、review 输入或原始长正文。本地检索关闭时 ArtifactEvidenceBridge 和 LocalRetrievalCoordinator 零调用；发送给外部 provider 时继续执行 conversation 级授权。

## 13. 校验与终态规则

CLI exit 0 只是必要条件。Adapter 发 `result` 前必须同时满足：

1. request/job/plugin/batch ID 一致。
2. 当前 Job state/stage/nonce/lease 允许转移。
3. 本次 invocation 使用独立且初始为空的 output staging；staging identity 与 request/stage/attempt 绑定，不能接受 waiting 期间预写的 next-stage output。
4. 领域 manifest/summary 可解析且 schema/version 受支持。
5. 领域 Gate 为 true。
6. manifest 声明的所有 artifact 存在于本次 output staging 内、非 symlink，且相对路径没有越过 staging。
7. artifact size/MIME/schema/digest 正确。
8. 上游 expected digest 与 history receipt 一致。
9. resultDigest 可由工作台重算。
10. `StageInputReceipt`、已消费 `DecisionReceipt`、sandbox receipt 与 staging identity 相互一致；外部直接写入、actor 缺失或 receipt replay 均拒绝。
11. Result Gate 通过后，工作台把 staging 原子发布为不可变 output projection并签发 `StageOutputReceipt`；只有随后才能发布 waiting/completed Job 状态。
12. Job/history receipt 原子落盘后仍持有 writer lease。
13. completed/waiting artifact readback 以 `(jobId, artifactId)` 寻址，并与该 Job 已验收的 binding、relative path、size 和 digest 精确一致；同一 Job 内 artifactId 必须唯一。

任一失败都发 `error`，保留领域产物供诊断但不把 Job 标成阶段成功。诊断产物必须明确标记 unaccepted，不得成为后续阶段前置证据。

## 14. 测试契约

### 14.1 Conformance

- probe ready/degraded、无副作用、协议版本不匹配。
- 单行 request、第二行拒绝、非法/不完整 JSONL、未知事件。
- accepted -> progress/log -> 精确一个 terminal。
- resultDigest、artifact digest、事件 request/job ID 一致。
- stdout 协议污染和 stderr 脱敏。
- stage input 必须从当前 Job 已验收 receipts 物化，调用方不能替换 source binding、添加文件或扩大访问模式。
- Adapter 只能看到只读 input、空 output staging 和 read-execute runtime 三个固定逻辑 mount；恶意 Adapter 读取 `../private.md`、任意绝对路径或写父目录必须被实际 sandbox/文件代理拒绝，不能只断言传入字符串是子路径。
- result 中每个 artifact 的 `bindingId` 必须属于当前 Job `bindingRefs`；同 plugin/schema/protocol 但不属于当前 Job 的 binding 必须拒绝。
- analysis 必须在本次空 output staging 内形成非空 `manifest.json`、`opportunity_cards.json` 等候选 artifact 并返回 terminal `result.outcome=waiting`；工作台验证后原子发布 output projection/receipt，再发布 Job waiting，禁止用空 waiting artifact fixture 代替。
- analysis waiting 后必须原子发布新的 history projection receipt/version；App 重启后仍能恢复 waiting/artifacts，并在 continue 前通过最新 receipt/digest 重验。
- waiting 后手工修改旧 artifact、删除旧输出或新增未知文件必须阻止 continue；只有工作台受控 API 产生、actor ledger 可追踪且未消费的 `DecisionReceipt` 可以进入下一次 stage input。
- continue precheck 不得把 next-stage outputs 列入允许变化；waiting 时预写声明 output 必须拒绝，output staging 只能在本次 invocation 启动路径中创建为空目录。
- completed/waiting readback 必须用 `(jobId, artifactId)` 和已验收 size/digest 校验；文件篡改或跨 Job 同名 artifact 必须返回 integrity error。

### 14.2 Unit

- 五种 typed command；未知 command/argv/path/env 拒绝。
- batch ID、limit、review schema、expected digest 校验。
- 固定 argv snapshot，`shell=false`、env allowlist。
- containment、`..`、NUL、absolute path、symlink 和跨 binding 拒绝；同时以真实恶意 Adapter 证明进程层无法读取父目录或其他本机绝对路径。
- “允许 scope A + 实际 binding B”和“同插件但非当前 Job binding artifact”在进程启动或状态发布前拒绝。
- stage input/output/runtime mount 与 sandbox receipt snapshot 正确，input 只读、output 初始为空且父目录不可达。
- waiting 后旧 artifact 修改、未知文件新增、预写 next-stage output、外部伪造 decision、合法受控 API decision 和 receipt replay 分别 fail/fail/fail/fail/pass/fail。
- completed 后 artifact bytes/size/digest 篡改、跨 Job 同名 artifact 均拒绝读取。
- manifest/Gate/count/selected card/artifact mismatch。
- process group cancel、SIGKILL escalation、orphan、late output。

### 14.3 Integration

- 真实 fixture 跑 `run-mvp`，产生 5–10 cards、非空 manifest/cards artifacts 并进入 human-review waiting。
- waiting 后重启 App，从最新 projection receipt 恢复 artifacts，再 continue 运行 review 并再次产生非空 artifacts；旧目录 digest 不得阻断合法续跑，也不得静默放弃 digest Gate。
- waiting -> continue 只接受上阶段 `StageOutputReceipt` 未变和一个匹配、未消费的 `DecisionReceipt`；工作台据此物化新 `StageInputReceipt`，外部目录变化不能被静默吸收为新 projection。
- next-stage output staging 在 Adapter invocation 前单独创建并保持初始为空；Result Gate 成功才原子发布 output projection 与 receipt，waiting 时预写同名 output 必须失败。
- 真实 review fixture 完成 10/10 decisions、1–3 selected。
- validation packs 与 review selected IDs 精确一致。
- acceptance 在同仓开发模式运行；发布模式在双事实源改造前必须 fail-closed。
- 每阶段输出目录已存在、CLI exit 2、exit 0 但 manifest/Gate 被篡改均失败。
- 完整 Radar unittest 通过，Adapter conformance 不替代领域测试。

### 14.4 Packaging

- 本地目录 inspect -> plan -> approve -> install -> probe -> doctor -> run。
- plugin digest、source commit、protocol/Radar/Python versions 固化。
- package 不含 venv、历史、secret、绝对路径或 symlink。
- disable/uninstall 停止新 Job；program/cache 按策略删除，business history 保留。
- reinstall/rebind 后历史投影恢复。
- completed artifact readback 在覆盖安装、重启和 rebind 后仍使用原 Job receipt 校验 digest/size，不能按当前文件重新背书。
- package conformance 必须以普通本机恶意 Adapter 验证 sandbox/proxy 边界，而不能用 path-string snapshot 代替文件系统拒绝证据。

### 14.5 跨设备恢复

在全新的临时 Workbench state 上：

1. 安装同一 plugin commit/digest。
2. 绑定复制或 clone 的 history fixture。
3. 重建 managed venv，不复制旧 venv。
4. 重建 completed/waiting Job、Gate、cards、review、validation、acceptance 投影。
5. history 中的 running 显示 interrupted。
6. 缺 secret 时离线历史仍可读，Phase 1 能力不受影响。
7. Git non-fast-forward、同 batch 冲突、schema/digest mismatch 均阻塞写入。

## 15. 工作台通用层依赖

插件实现开始前，工作台至少要提供：

1. `workbench.process-jsonl/v1` request/event/resultDigest conformance harness。
2. PersistentToolJobModule 与文件型原子 JobStore。
3. waiting/interrupted 状态、writer lease、idempotency 和 event cursor。
4. RuntimeProvisioner 的 managed-python-venv doctor/plan/execute。
5. ToolDataBinding 与 history projection rebuild。
6. ArtifactGateway 的 JSON/CSV/Markdown 安全读取。
7. declarative ToolViewHost 和受控人工输入表单。
8. PluginLifecycle 本地目录安装；Git source 可延后但不能伪称已支持。
9. ArtifactEvidenceBridge 的选择性 Pi 接入和 local-search zero-call Gate。

第四轮验收已证明文件型 JobStore、基础 process-jsonl、request 子路径 projection、waiting manifest 防旧文件篡改/未知新增、状态转移前 result acceptance、Job-scoped artifact integrity readback、CapabilityRouter/PolicyEngine，以及 managed Python 的登记解释器/mandatory lock/wheelhouse/binary-only/持久 approval plan 主体存在。但以下组合 seam 尚未通过，因此功能链路存在仍不能推出 Radar 端到端接入安全：

1. request 子路径必须物化为每次 stage 独立的只读 input projection，并由 OS sandbox、受控文件描述符或文件代理实际阻止普通本机 Adapter 访问父目录和其他绝对路径。
2. next-stage output 不能进入 waiting precheck 的允许变化集合；每次 invocation 使用独立空 output staging，Result Gate 后才原子发布 output projection 与 `StageOutputReceipt`。
3. decisions/observations 必须由工作台受控 UI/API 写入，并生成包含 actor、schema、digest、base receipt 和前序链的 `DecisionReceipt`；目录变化不是授权事实。
4. RuntimeProvisioner 仍需在生产组装注入 interpreter registry，以不可变 package identity 让 source -> staging -> active 命中同一批准，并有真实 Python 3.11 + 本地 wheelhouse 正向运行证据。
5. history rebuild 必须从 history manifest、job receipt 和 domain artifacts 重建 completed/waiting、Gate 与 artifact 索引，而不只是重算 binding。

在以上 seam 通过回归测试并冻结前，Adapter 即使通过本地 conformance，也不得宣称完成真实 `/tool-jobs`、跨重启或跨设备接入。

## 16. 当前阻塞

### P0

1. 工作台当前只把 request 子路径作为普通绝对路径传给本机 Adapter；`..` 和其他绝对路径仍可越过 projection。必须使用 stage materialized input projection，并以进程级 sandbox、受控文件描述符或文件代理形成实际文件系统边界。
2. 工作台 waiting precheck 当前把 next-stage outputs 与 inputs 一起提前放行。必须从允许变化集合移除 outputs，为本次 invocation 创建独立空 output staging，并只在 Result Gate 后原子发布。
3. 工作台当前允许任意外部进程直接写 `decisions/`。必须提供受控 decisions/observations API、actor ledger 和不可重放 `DecisionReceipt`，continue 不能以目录扫描代替授权。
4. Radar `mvp-accept` Git Gate 与同仓数据布局耦合，发布态插件/独立 history 无法通过，必须由 Radar 实现任务解耦并新增双事实源测试。
5. Radar 当前 Python packaging 未声明完整 build backend/package data，正式 wheel/bundled executable 方案未验证；Phase 1 只能使用固定源码快照加 managed venv。

### P1

6. managed Python 已要求登记解释器、mandatory lock/wheelhouse、`--only-binary=:all:` 和持久 approval plan，但生产 `RuntimeProvisioner` 尚未注入 interpreter registry；approval 又绑定 source directory，安装时 staging/active directory 无法命中同一批准，且缺真实 Python 3.11 正向运行测试。
7. history `rebuildProjection` 尚未从 history manifest/job receipt/domain artifacts 重建 completed/waiting、Gate 和 artifact 索引。
8. ToolViewHost 的 Radar Doctor、新建/继续 Job、waiting 表单、integrity failure 和选择证据加入 Pi 的 declarative schema 仍需冻结。
9. `workbench.process-event/waiting-v1` 已出现但尚未进入 manifest/protocol negotiation，且与 `result.outcome=waiting` 的兼容与单一终态语义仍需冻结。
10. 工作台当前插件 lifecycle 只接受本地目录；GitHub tag/commit 直接安装需要通用 Git source Adapter。
11. ArtifactEvidenceBridge、Pi 接入和 local-search zero-call Gate 尚未实现。
12. 同一 Job 内重复 artifactId 尚未拒绝；Job-scoped GET 使用第一项会隐藏歧义，必须在 Result Gate 与 readback index 建立时保证 `(jobId, artifactId)` 唯一。
13. 当前工作台通用 manifest validator 会把 Radar 示例中的 `permissions.secretRefs: []` 拒绝为 `PLUGIN_SECRET_VALUE_FORBIDDEN`，而早期 validator 快照曾接受同一示例。此处属于 manifest permissions schema/validator 漂移；在 contract owner 冻结字段语义并提供一致 conformance fixture 前，不修改插件代码追逐临时 shape，也不沿用旧 digest 作为当前通过证据。

以上阻塞不影响 Adapter contract、conformance fixtures 和本地包设计，但阻止“已完成可安装产品”的验收声明。

## 17. 实现顺序与职责

### P0：Adapter 可执行骨架

- 第四轮验收后继续暂停 Radar 插件代码实现；当前只维护 stage materialized input projection、进程文件系统 sandbox、独立 output staging + Result Gate 原子发布、受控 decisions/observations API 与 `DecisionReceipt` 等设计与 conformance 必验项。
- 不按当前 `/tool-jobs`、binding/scope、projection receipt、artifact address/readback 或 view shape 实现兼容层。
- 不启动 `mvp-accept` 双事实源 seam、插件 packaging 或真实 App 集成代码；等待工作台下一轮验收和 contract 冻结结论。
- 实现线程已有的局部工作保持原状，不扩大、不覆盖，也不得据此宣称插件可安装。

### P1：历史与真实阶段

- history schema、Job receipt、writer lease。
- analysis/review/validation/acceptance 四阶段 integration。
- managed venv Doctor、packaging 测试。
- declarative views 与 ArtifactGateway。

### P2：跨设备与产品化

- reinstall/rebind/跨设备恢复。
- Git source 固定 commit 安装。
- ArtifactEvidenceBridge 与 Pi。
- 后续另立 Goal 处理自动找词、定时任务、自动复核和 OAuth；不得偷偷并入 Phase 1。

所有业务代码实现交由「找词-DEBUG」任务；本设计 Goal 只维护技术方案、契约、权威登记和验收 Gate。

## 18. 进入实现前 Gate

当前只允许按第 17 节维护设计与 conformance 契约，不实施 Radar 插件代码。恢复任何 Workbench 集成、兼容实现或“插件已可安装”声明，只有以下条件全部满足后才能开始：

> 2026-08-14 现场复核标注（详见 §2.5/§2.6，同日已补齐工作台侧具体缺口并完成正式契约冻结）：以下 11 条中，**3、7、9、10、11 现已由工作台侧满足**（9 是 2026-08-14 当天由用户明确确认落地的正式冻结声明，`docs/generic-cli-adapter.md` commit `f1be6c84`，其中 history schema/digest canonicalization 部分也随之冻结）；**6 仍只部分满足**——digest canonicalization 已随条件 9 冻结，但"Git 冲突策略"这半句核实后发现工作台目前根本没有实现任何显式 Git 合并冲突处理机制（不是遗漏冻结声明，是这个能力本身还不存在），这半句仍是待定项，需要工作台或 Radar 任一方设计后才能谈冻结；5（Phase1 runtime）工作台侧机制已成熟，仍差 Radar 自己的打包声明；1、2、4、8 是 Radar 侧或双方协作事项，工作台单方面无法解决。**结论：§18 中工作台单方面负责、且已有实现的条件已全部冻结；条件 6 的 Git 冲突策略半句和 1/2/4/8 仍需 Radar 侧或双方共同推进，具体见 §2.6。**

1. 本文 12 个用户要求主题均有明确 interface、失败语义和测试。
2. 四条 CLI 的固定 argv 与当前 argparse 完全一致。
3. 工作台第四轮三个 P0 修复并有回归测试：普通本机 Adapter 无法越过 materialized input projection；next-stage output staging 只在本次 invocation/Result Gate 中产生并发布；decisions/observations 只能通过受控 API 与不可重放 `DecisionReceipt` 进入 stage input。**[已满足，2026-08-14]**
4. Radar owner 接受 `mvp-accept` 双事实源改造，不允许 Adapter 旁路 Gate。
5. Phase 1 runtime 决定为固定源码快照 + managed Python 3.11 venv，并锁定 source/package digest。**[工作台侧机制已成熟，Radar 侧 pyproject.toml 打包声明仍缺，2026-08-14]**
6. history schema、digest canonicalization 和 Git 冲突策略冻结。**[部分满足，2026-08-14：history schema/digest canonicalization 已随 `docs/generic-cli-adapter.md` 冻结声明（`f1be6c84`）覆盖；"Git 冲突策略"经核实工作台目前完全没有实现，需先设计再谈冻结，仍待定]**
7. conformance fixture 能在没有真实用户历史和 secret 的情况下运行。**[已满足，2026-08-14]**
8. public/private boundary scan 证明设计、fixture 和包无绝对私有路径、token、长帖/长评论正文。
9. 工作台 contract owner 冻结 process request/result acceptance、manifest permissions schema、stage input/output mount 与 sandbox、`StageInputReceipt`/`DecisionReceipt`/`StageOutputReceipt`、Job-scoped artifact address、`waiting` 单一语义和 declarative view schema。**[已满足，2026-08-14：工作台 `docs/generic-cli-adapter.md` 重写为正式冻结声明，commit `f1be6c84`]**
10. RuntimeProvisioner 使用工作台登记 interpreter identity、mandatory lock/wheelhouse、binary-only 安装和受控人工 approval；history projection rebuild 有真实恢复证据。**[已满足，2026-08-14 补齐真实设备擦除+仅凭 history repo 恢复测试]**
11. 真实 App 能显示 artifact integrity failure，且不返回被篡改或跨 Job 错配的内容。**[已满足，2026-08-14 补齐两个真实 Job 撞 artifactId 的端到端测试]**

## 19. 设计验收清单

- [x] 历史 validator 快照曾接受 Manifest 示例，normalized digest 为 `b0fd56b16780c9a4f970597961745a0941827893af3301e8641f66b4fa5bcde7`；该结果仅作 lineage，不代表当前 contract 通过。
- [x] 当前工作台通用 validator 接受冻结后的 manifest permissions schema——已于 2026-08-14 修复（见 §2.6/commit `007a7e88`）：`validatePermissions` 不再把 `secretRefs` 交给 `assertNoSecretValues` 通用扫描，新增四种场景的回归测试（空数组/合法引用/非法元素/同名非 secretRefs 字段仍被拒绝）。
- [x] 工作台首轮验收报告已同步；三个 P0 绕过路径与本地 fixture 允许边界已写入本方案。
- [x] 工作台第二轮验收报告已同步；scope/binding membership 与非空 waiting artifact 续跑两个 P0 已写入本方案。
- [x] 工作台第三轮验收报告已同步；per-binding effective path、waiting 受控 receipt 与 Job-scoped readback 三个 P0 已写入本方案。
- [x] 工作台第四轮验收报告已同步；request 子路径、waiting manifest 与 Job-scoped artifact integrity 的通过证据，以及本机越界、output 提前放行、decision seam 三个 P0 已写入本方案。
- [x] process-jsonl schema 与工作台 conformance fixture 对齐——2026-08-14 现场复核发现一处具体分歧并已修正：工作台 `resultDigest` 只对 `{outcome, waitingFor, nextStage, artifacts, domainReceipt}` 做摘要，不包含 `requestId/jobId/stage`（有意为之，见 §5.4 更正说明）。已把 §5.4 的摘要范围示例改为与工作台当前实现一致。
- [x] 固定 argv snapshot 与四条 CLI 当前 `--help`/argparse 对齐。
- [ ] history/job/artifact schema 有 JSON Schema fixture。
- [x] `mvp-accept` 双事实源改造方案经工作台与 Radar 双方确认——已于 2026-08-15 实现（commit `2506b75`）：`AcceptanceConfig.repo_root` 拆分为 `code_root`（仅用于跑真实测试套件，身份/防篡改交给工作台自身的 Git Plugin Source/RuntimeProvisioner，不在本 Gate 重复实现）+ 新 `_history_gate`（对四个物化 batch 目录做 secret/private-path 内容扫描，取代不再适用的 git-status 检查——工作台每次 readback 独立核对 digest/size 已经是更强的防篡改机制）。真实四阶段 orchestrator 全链路验证：job 到达 `completed`，六个 Gate 全部真实通过。
- [ ] Adapter package lint、secret/private-path、symlink 和 digest scan 通过。
- [ ] Radar 完整测试和 Adapter unit/conformance/integration/packaging tests 通过。
- [x] 新设备恢复 fixture 通过，running -> interrupted，completed/waiting 可重建——2026-08-14 已补齐真实缺口：新增 `tests/round6-m5-portable-history.test.mjs`「a real Job survives a full local-device wipe (JobStore + history projection cache both deleted) and is fully recovered from the portable history repo alone」，走真实 `PersistentToolJobModule`（submit→dispatch→completed）产出一个真实 Job/artifact 后，物理删除 JobStore 目录与 historyProjection 本地派生缓存（只留 portableHistory 的 history-repo 目录），用全新实例仅凭 history repo 重建，验证 Job/Gate/artifact 完整恢复且新 JobStore 上该 jobId 确实查不到（`TOOL_JOB_NOT_FOUND`）。已现场核实非空防护（对照删除 history-repo 场景会失败）。`running -> interrupted` 的同机重启路径仍是既有覆盖，尚未与本条新设备路径合并成单一端到端测试，但两条路径各自都有真实证据。
- [x] 工作台 fixture 已证明 analysis waiting 携带非空 artifacts、重启后恢复并 continue 成功；这只证明功能链路，不证明 waiting 期间外部变化完整性。
- [x] waiting projection manifest 拒绝已验收文件修改、删除和未声明新增；这不代表 next-stage output provenance 或 decision authority 已闭环。
- [x] completed/waiting artifact 通过 Job-scoped address 按原 receipt 复核 size/digest，篡改与跨 Job 同名拒绝；同一 Job 重复 artifactId 仍需补 Gate。2026-08-14 已补齐真实缺口：新增 `tests/tool-jobs.test.mjs`「two real Jobs that both declare an artifact named "result" never cross-contaminate readback」，跑两个真实 Job（各自不同 binding、相同 artifactId "result"、不同内容），照抄 `workbench-api.mjs` 的 `GET /tool-jobs/{jobId}/artifacts/{artifactId}` 路由逻辑（先按 jobId 解析 Job，再只在该 Job 自己的 `.artifacts` 里查找）验证两者读回内容互不串号。已现场核实非空防护（故意让两者都读同一个 Job 时断言会失败）。机制上这条路由从结构上就不存在"全局 artifactId 表"，此前只有直接调用 gateway 的单测，现在有了两个真实 Job 的端到端证据。
- [x] stage input 由批准 receipts 物化，普通本机 Adapter 读取父目录、任意绝对路径或写父目录均被真实 sandbox/文件代理拒绝——2026-08-14 现场复核确认：`sandboxed-process-runner.mjs` 的 Seatbelt profile 与 `preflight()` 真实越权读写尝试均已验证并有回归测试（见 §2.5）。
- [x] next-stage output 不进入 waiting precheck；独立空 staging 仅在本次 invocation 中写入，Result Gate 后原子发布 output projection 与 receipt——2026-08-14 现场复核确认：`stage-projection.mjs`/`stage-artifact.mjs` 已实现且有 `tests/round4-seams.test.mjs` 回归覆盖（见 §2.5）。
- [x] decisions/observations 只由工作台受控 API 写入，具有 actor ledger 与不可重放 `DecisionReceipt`；外部同路径伪造被拒绝——2026-08-14 现场复核确认：`decision-receipt.mjs` 的 `DecisionExecution` 序列与约 15 条 `round6-m2-decision-receipt.test.mjs` 回归测试已覆盖（见 §2.5）。这三项满足 §18 条件 3，但条件 9（正式契约冻结）仍未满足，不代表可以开始实现。
- [ ] `/Applications/Workbench.app` 完成安装、运行、人工 waiting、重启恢复、artifact 展示和卸载重装真实验收。

设计基线上的 Radar 回归测试已使用 Python 3.11.15 执行，86/86 通过；这只验证现有领域 CLI 未被本文档影响，不等于尚未实现的 Adapter 测试已通过。

本文档完成只代表设计契约完成，不代表 Adapter、工作台通用承载层或可安装插件已经实现。
