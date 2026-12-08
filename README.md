# Coding Intent Runtime (CIR)

基于现有 Agent Harness 的 **Coding Intent 应用层**，对应 [PRD](docs/prd/Native_Intent_OS.md) 的工程实现。

不重写 OS / Harness，不训练模型。Harness 只当作执行内核，CIR 负责：

- 声明式 Intent DSL（goal / constraints / env_probes / allowed_actions）
- 只读环境感知与版本冲突诊断
- 分层记忆（L0 原始事件 → L1 工作状态 → L2 AtomCard → L3 经验图谱）
- 成功路径的图谱固化与版本 supersede
- 多 Agent 的声明式路由与 A2A 任务信封
- 六个平台级运行时维度：上下文装配、工具治理、状态快照、预算与限流、输出校验、链路追踪

运行时与模型、推理后端解耦：默认离线确定性执行，可替换为任意 Harness / 本地或远端模型，不绑定 Ollama 或某个本地服务。

## 设计思想：Intent 不只是 Human-Intent，更是 LLM-Intent

传统 Agent 把 intent 理解为“人类说的一句话”，编译成一次动作。CIR 把 intent 看作一个持续演化的三层契约：

| 层 | 来源 | 作用 |
|---|---|---|
| 声明层（Declared） | 人或上游系统 | goal / constraints / allowed_actions / verification，定义边界与验收 |
| 推理层（Inferred） | 规划 LLM 的输出与思考链 | 计划、假设、候选方案、置信度、不确定性，回答“打算怎么做、为什么” |
| 执行层（Executed） | 任务执行 LLM | 具体工具调用与产物，回答“实际做了什么” |

关键点是：**思考链不是日志，而是运行时输入**。规划 LLM 输出的假设、证据、候选路径会被结构化为 intent 信号，进入治理、预算、校验和记忆，而不是停留在 prompt 里。

### 双模型分工：少而准的“指挥”，多而快的“执行”

- **规划模型（高智慧、低 token）**：消耗少量 token 做高密度推理，产出目标分解、约束、验收标准、风险与候选方案。它只读 pinned facts 与召回摘要，不必吞下全量上下文。
- **执行模型（低成本、可并行）**：拿到装配好的窄上下文执行具体任务。它的输出必须回到 intent 契约下验收，而不是自我声明完成。

这不是“一个大模型包打天下”，而是把认知分工写进运行时：规划者定义“做什么算对”，执行者负责“把它做出来”，运行时负责“不允许越界、不允许自欺”。

### 闭环

```
人类/上游 声明 intent
      │
      ▼
规划 LLM：读目标 + 硬事实 + 经验摘要
      │  产出：计划 / 假设 / 候选 / 置信度 / 验收标准
      ▼
运行时：编译为 allowed_actions + verification + 上下文预算
      │
      ▼
执行 LLM：在治理与预算内调用工具
      │  产出：工具结果 / 代码 / 验证输出
      ▼
运行时：schema / 策略 / 密钥 / grounding / 退出码校验
      │
      ├─ block → 回滚 / 升级审批
      ├─ retry → 带失败证据重新装配上下文
      └─ allow → 快照 + 追踪 + 蒸馏为 L2/L3 经验
```

### 六个维度为什么是 LLM-Intent 的基础设施

- **上下文装配 = 注意力分配**：只给执行模型“该知道的”，让低 token 执行仍然高信号。
- **工具治理 = 宪法**：规划者声明的权限就是执行者的边界，思考链里的“想做什么”不能绕过 allowed_actions。
- **状态快照 = 工作记忆**：跨模型、跨 Agent 交接时，计划、假设、审批和证据不丢失。
- **预算与限流 = 认知经济**：规划少花、执行多花但可计量，超限降级而不是失控。
- **输出校验 = 现实检验**：以 L0 事实和验收标准为准，不以模型置信度为准。
- **链路追踪 = 内省**：把 intent → plan → action → verification 的路径留下来，供审计与经验固化。

一句话：**Human-Intent 定义边界，LLM-Intent 生成计划，运行时保证计划可治理、可验证、可复现。**

### LLM-Intent 已落地

规划模型通过 [`PlannerPort`](cir/intent/synthesis.py) 输出 `IntentDraft`（约束、计划、假设、候选、置信度、推理链），`synthesize_intent()` 将其编译并校验为现有 Intent 契约，再交给同一个执行器运行：

```python
from cir.runtime.orchestrator import CodingIntentRuntime

runtime = CodingIntentRuntime(state_dir=".cir/state")
result = runtime.run_from_goal(
    "初始化 Node 工程并跑通测试",
    fixture=fixture,
    hard_facts=["node>=18.0.0"],   # 人类只给边界，计划由规划模型补全
)
result.llm_intent   # 推理链 / 假设 / 候选 / 置信度 / 风险
```

- 离线参考实现：`RuleBasedPlanner`（确定性、可测试）；真实高智慧低 token 模型只需实现同一 `PlannerPort`。
- 规划阶段计入 token 预算（`stage=synthesis`），执行阶段继续受治理、限流、校验、快照与追踪约束。
- 事件流新增 `intent_synthesized`，trace 新增 `intent.synthesize` 与 `planner.observe_env` 两个 span，推理链因此可审计。
- 无法给出可靠方案时保持 `unresolved`，不伪造成功修复。

### 环境感知：State 只是一个组件

LangGraph 的 State / 状态快照是很好的环境感知实现：它在节点边界保存工作上下文，支撑幂等、断点恢复和节点间传递。但它不是唯一实现，也不适合作为环境事实的唯一来源：

- **自报告**：State 由节点/模型写入，可能是假设而非事实，缺少外部校验时会“自洽但错误”。
- **粒度**：只在节点边界快照，节点内与节点间的外部变化看不到。
- **不可序列化**：进程、socket、锁、临时凭证只能存引用，不能存实体。
- **体积与安全**：全量快照会膨胀，裁剪又丢失证据；密钥容易泄漏进快照。
- **幂等边界**：只能恢复 State，不能保证外部副作用只执行一次。
- **无时间语义**：State 不表达 freshness / TTL，也没有“探测过但不存在”的负证据。

因此 CIR 把环境感知拆成三类平面：

| 平面 | 载体 | 角色 | 能否作为事实 |
|---|---|---|---|
| 事实现场 | `EnvSnapshot` / 只读 Probe | OS、版本、文件、命令输出 | 是（唯一 ground truth） |
| 控制状态 | 任务状态、计划、审批、断点快照 | 执行进度与恢复 | 否，只是“进行到哪” |
| 历史证据 | L0 事件、L2 卡片、L3 经验图 | 跨会话经验 | 需回读 L0 才可作为事实 |

优先级：**live probe > 结构化事实 > 控制状态 > 记忆摘要**。冲突时以 L0 / Probe 为准，State 中的声明降级为 assumption，不进入 pinned facts；该规则由 `evaluate_constraints` 与 `MemoryRouter.ground_claim` 保证。

### 环境信息按特征值落盘

原始文件内容和完整 stdout 只在单次探测的内存中存在。持久化（L0 / 快照 / 上下文）只保留**特征值 + 证据指纹**：

| 类型 | 示例特征 | 证据 |
|---|---|---|
| 运行时 | `runtime.node.major = 14` | `probe:version` |
| 项目 | `project.name = project-x`、`project.test_command = npm test` | `file:package.json` |
| 包管理 | `package_manager = npm` | 声明字段 / lockfile 推导 |
| 文件 | `file.package_json.present = true` | `sha256`、`bytes`、`lines` |
| 命令 | `command.node_version.present = true` | `sha256`、`lines`，不含 stdout 全文 |

实现位于 [`cir/env/features.py`](cir/env/features.py)：`extract_features()` 解析版本、`package.json`、`pyproject.toml`、lockfile 和命令输出，输出带 `source / confidence / evidence` 的特征；`EnvSnapshot.to_dict()` 只写 `features` 与 `raw_artifacts`（指纹），不再写 `files` / `outputs` 正文。`ContextAssembler` 只把高信号特征装入上下文，避免把全文塞给执行模型。

对应截图中的组件：`Runner` = `CodingIntentRuntime`，`Guard` = `ToolGovernor + BudgetLedger + OutputValidator`，`ContextBuilder` = `ContextAssembler`，`StateStore` = `TaskSnapshotStore` + L0/L2（快照不是事实源），`Tracer` = `Tracer`。

一句话：**State 适合回答“任务进行到哪”，不适合回答“环境到底是什么”。**

## 快速开始（Linux）

要求 Python 3.10+，运行时仅依赖 PyYAML。

```bash
python3 -m pip install -e .
# 或者不安装，直接在仓库根目录运行：
PYTHONPATH=. python3 -m cir demo
```

验收 Demo（离线、确定性，使用 `fixtures/node14.yaml` 模拟 Node 14 环境）：

```bash
python3 -m cir demo --state-dir .cir/state
```

常用命令：

```bash
# 校验 Intent DSL
python3 -m cir validate --intent intents/example_coding_intent.yaml

# 编译为 Agent 配置 + 插件挂载指令（不触碰 Harness 内核）
python3 -m cir compile --intent intents/example_coding_intent.yaml

# 针对 Fixture 执行一次完整的编码意图
python3 -m cir run --intent intents/example_coding_intent.yaml \
  --fixture fixtures/node14.yaml --session demo-1 --reset

# 不给 Intent 文件：由规划模型从自然语言目标合成 LLM-Intent 并执行
python3 -m cir run-goal --goal "初始化 Node 工程并跑通测试" \
  --fixture fixtures/node14.yaml --session goal-1 --reset
# 人类只补充硬边界
python3 -m cir run-goal --goal "初始化 Node 工程并跑通测试" \
  --fixture fixtures/node14.yaml --hard-fact "node>=18.0.0"

# 查看经验图谱与候选方案
python3 -m cir graph --state-dir .cir/state

# 查看链路追踪（列表 / 单个 trace 的 span）
python3 -m cir trace --state-dir .cir/state
python3 -m cir trace --state-dir .cir/state --trace-id trace-xxxxxxxxxxxx

# 查看 / 恢复任务状态快照（含工作区漂移检测）
python3 -m cir snapshot --state-dir .cir/state
python3 -m cir snapshot --state-dir .cir/state --task-id init-node-project:demo-1 --resume

# 自动化测试
python3 -m pytest -q
```

## 分层与代码位置

```
┌ Intent Layer ─────────────────────────────────────────────┐
│ cir/intent/        DSL 模型、YAML 加载、Schema 校验、场景分流 │
├ Runtime Layer（RuntimePort 之上的应用编排）────────────────┤
│ cir/runtime/       port / local_harness / effects / compiler│
│ cir/runtime/orchestrator.py  CodingIntentRuntime            │
├ Platform Capabilities（六个一等维度）──────────────────────┤
│ cir/context/       按优先级与预算装配上下文                  │
│ cir/governance/    allow / deny / require_approval + 审计    │
│ cir/state/         任务快照、恢复、工作区漂移检测            │
│ cir/budget/        token / cost / 时长 / 工具调用 + 令牌桶    │
│ cir/validation/    分层输出校验（schema/策略/密钥/grounding）│
│ cir/observability/ trace / span 树 + JSONL 导出              │
├ Memory & Environment Layer ───────────────────────────────┤
│ cir/env/           只读探测、特征值提取、冲突诊断、插件       │
│ cir/memory/        Redis TTL、L0、L2、Router、Facts、固化    │
│ cir/graph/         InMemoryGraph、Cypher 模板、种子经验      │
│ cir/routing/       声明式路由表、A2A 信封                    │
├ Persistence Layer（可替换）────────────────────────────────┤
│ TTLStore / SQLite（默认） │ Redis │ MySQL │ Neo4j           │
└───────────────────────────────────────────────────────────┘
```

关键边界：领域逻辑只在 `cir/` 的应用层；`cir/runtime/local_harness.py` 不包含任何版本、`nvm`、图谱或存储知识，替换为真实 Harness 适配器时无需修改业务代码。

## 六个平台维度

| 维度 | 实现 | 运行时行为 | 验收方式 |
|---|---|---|---|
| 上下文装配 | `cir/context/assembler.py` | 硬事实置顶（pinned），其余按环境快照 → L2 卡片 → 工具结果 → L0 指针排序；超预算时二分截断或丢弃并记录 `dropped` | `demo` 的 `context_assembled` 事件、`RunResult.context` |
| 工具治理 | `cir/governance/tool_policy.py` | 拒绝列表、intent 读写白名单、Agent 工具白名单、危险命令、路径逃逸、写操作审批；全部落审计 | `before_tool` 钩子、`RunResult.governance`、`audit/tool_policy.jsonl` |
| 状态快照 | `cir/state/snapshots.py` | 保存计划、审批、工具结果、L0/L2 指针、工作区 manifest；恢复前检测文件漂移 | `RunResult.state_snapshot`、`cir snapshot --resume` |
| 预算与限流 | `cir/budget/limiter.py` | token / cost / wall-clock / tool-call 四类预算 + 令牌桶；超限返回 `degraded` 并阻断工具调用 | `RunResult.budget`、超限 Demo 断言 |
| 输出校验 | `cir/validation/output_validator.py` | schema、危险命令、密钥泄漏、grounding、验证退出码五层检查；输出 `allow` / `retry` / `block` | `output_validation` 事件、`RunResult.validation` |
| 链路追踪 | `cir/observability/tracer.py` | 每个阶段一个 span，含 trace/span/parent、耗时、属性与错误状态，导出 JSONL | `RunResult.trace`、`traces/<trace_id>.jsonl`、`cir trace` |

`CodingIntentRuntime` 在一次 `run()` 内自动开启 trace 与预算，上下文装配计入 token 预算，工具调用经过治理与限流，结束时校验输出并写入快照。

## 验收标准对应

| PRD 验收项 | 实现与验证 |
|---|---|
| 环境感知先于代码生成 | `EnvProbePlugin` 先探测，`evaluate_constraints` 产出 `ConflictSignal`；冲突路径不会产生 `code_generated` 事件 |
| 图谱给出 ≥2 候选 | `graph/seed.py` 种子经验（含负面经验）+ `EnvDoctor.diagnose`；Demo/测试断言 |
| 跨 3 会话 L2 召回并回读 L0 | `EventLog`、`AtomDistiller`、`MemoryRouter.open_detail` |
| 摘要与 L0 冲突以 L0 为准 | `MemoryRouter.ground_claim` 始终返回 L0 证据 |
| 2 个任务后固化，第 3 个任务可检索 | `ExperienceConsolidator`（≥2 个独立成功任务 + 至少 2/3 条件） |
| 插件卸载无残留 | `EffectScope` LIFO 释放；Demo 校验 Redis Key 与 effects 均为 0 |
| 不修改 Harness 内核 | 仅通过 `RuntimePort`、插件、钩子、配置接入；测试扫描内核源码无领域关键字 |
| LLM-Intent 闭环 | `RuleBasedPlanner` → `synthesize_intent` → 同一执行器；推理链、假设、候选进入 `RunResult.llm_intent` 并可追踪 |

## 存储与生产替换

默认实现面向离线运行：

- L1 / 活跃状态：`TTLStore`（进程内 TTL，语义对齐 Redis）
- 事实库：`FactStore`（SQLite，按 `status/version/parent_version_id` 版本链）
- 经验图谱：`InMemoryGraph` + `graph.json` 持久化
- L0：`l0/<session>.jsonl` 追加写
- L2：`l2/cards.json`
- 任务快照：`snapshots/<task>--<snapshot>.json`
- 治理审计：`audit/tool_policy.jsonl`
- 链路追踪：`traces/<trace_id>.jsonl`

生产适配器（按需安装可选依赖）：

```python
from cir.memory.redis_store import RedisTTLStore
from cir.memory.facts import MySQLFactStore
from cir.graph.neo4j_store import Neo4jQueryLayer
from cir.runtime.orchestrator import CodingIntentRuntime

runtime = CodingIntentRuntime(
    state_dir=".cir/state",
    store=RedisTTLStore("redis://127.0.0.1:6379/0"),
    facts=MySQLFactStore(host="127.0.0.1", user="cir", password="***", database="cir"),
)
```

- MySQL DDL：[sql/mysql_schema.sql](sql/mysql_schema.sql)
- Neo4j 约束与索引：[sql/neo4j_schema.cypher](sql/neo4j_schema.cypher)
- Cypher 模板：[cir/graph/queries.py](cir/graph/queries.py)

## Harness 替换

`RuntimePort` 定义唯一依赖面：

```python
register_tool / unregister_tool / invoke_tool
mount_plugin / unmount_plugin
register_hook / emit
checkpoint / rollback
```

将 `LocalHarness` 替换为 Cordis / orcakit-harness / AgentScope 的适配器即可，`CodingIntentRuntime` 与所有领域组件无需改动。生产环境还应把 `LocalHarness` 的模拟执行替换为真实沙箱写通道（当前 `EnvDoctor.execute` 为确定性模拟）。

## 目录

```
agents/            声明式 Agent 定义
config/routes.yaml 角色、委派计划与 handoff
fixtures/          环境探测 Fixture（node14 / node18）
intents/           Coding Intent 示例
schemas/           Intent JSON Schema
cir/               运行时实现
sql/               MySQL / Neo4j Schema
tests/             验收测试
```

## 边界说明

- 当前 LLM 与候选修复执行为离线模拟，目的是让“感知 → 诊断 → 固化”闭环可重复验收；接入真实 Harness 后由 `ctx.llm` 与沙箱执行替换。
- 六个平台维度不依赖具体模型或推理后端：上下文装配、治理、预算、校验、追踪均为确定性策略，替换 Ollama / vLLM / 远端模型时行为一致。
- 经验图谱冷启动由种子经验包覆盖；负面经验保留并降权，不删除。
- A2A 仅在跨部署边界时启用，进程内优先使用 Harness 的 AgentManager。
