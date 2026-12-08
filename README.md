# Coding Intent Runtime (CIR)

基于现有 Agent Harness 的 **Coding Intent 应用层**，对应 [PRD](docs/prd/Native_Intent_OS.md) 的工程实现。

不重写 OS / Harness，不训练模型。Harness 只当作执行内核，CIR 负责：

- 声明式 Intent DSL（goal / constraints / env_probes / allowed_actions）
- 只读环境感知与版本冲突诊断
- 分层记忆（L0 原始事件 → L1 工作状态 → L2 AtomCard → L3 经验图谱）
- 成功路径的图谱固化与版本 supersede
- 多 Agent 的声明式路由与 A2A 任务信封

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

# 查看经验图谱与候选方案
python3 -m cir graph --state-dir .cir/state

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
├ Memory & Environment Layer ───────────────────────────────┤
│ cir/env/           只读探测、EnvSnapshot、冲突诊断、插件     │
│ cir/memory/        Redis TTL、L0、L2、Router、Facts、固化    │
│ cir/graph/         InMemoryGraph、Cypher 模板、种子经验      │
│ cir/routing/       声明式路由表、A2A 信封                    │
├ Persistence Layer（可替换）────────────────────────────────┤
│ TTLStore / SQLite（默认） │ Redis │ MySQL │ Neo4j           │
└───────────────────────────────────────────────────────────┘
```

关键边界：领域逻辑只在 `cir/` 的应用层；`cir/runtime/local_harness.py` 不包含任何版本、`nvm`、图谱或存储知识，替换为真实 Harness 适配器时无需修改业务代码。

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

## 存储与生产替换

默认实现面向离线运行：

- L1 / 活跃状态：`TTLStore`（进程内 TTL，语义对齐 Redis）
- 事实库：`FactStore`（SQLite，按 `status/version/parent_version_id` 版本链）
- 经验图谱：`InMemoryGraph` + `graph.json` 持久化
- L0：`l0/<session>.jsonl` 追加写
- L2：`l2/cards.json`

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
- 经验图谱冷启动由种子经验包覆盖；负面经验保留并降权，不删除。
- A2A 仅在跨部署边界时启用，进程内优先使用 Harness 的 AgentManager。
