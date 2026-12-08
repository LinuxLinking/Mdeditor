以下是一份工程化 PRD（产品需求文档），严格遵循你的约束：**不重做 OS，不开发基础设施，只做应用层封装**。核心思想是：把 **Agent Harness** 当作“操作系统内核”来使用，把 LLM 当作 CPU，把 Redis / MySQL / Neo4j / 向量库当作不同性质的存储介质，把 **Cordis / CrewAI / A2A** 当作进程调度与 IPC 机制，最终封装出一个面向 Coding 的 **Intent-Native Agent Runtime**。

---

# PRD：Coding Intent Runtime（CIR）——基于 Harness 操作系统的应用层封装

**文档版本**：v0.1  
**状态**：工程方案 / 待评审  
**定位**：不开发 OS，不开发 Harness，不训练模型。用现有 Harness 底座 + 现有存储/编排组件，封装一个可运行的 Coding Agent 应用层产品。


## 1. 背景与问题

当前 Coding Agent 的核心矛盾不是“模型不够强”，而是**执行层不可靠**。LangChain 的基准测试表明，同一个模型在 Terminal Bench 上仅修改 Harness 层，得分从 52.8% 跃升至 66.5%，排名从 30 名外进入前 5。决定长任务成败的是**包裹在模型外面的执行系统**——状态能否跨会话延续、工具调用失败后能否恢复、版本冲突能否被结构化解决。

因此，本产品的工程策略是：**跳过 Harness 本身的建设，直接站在已有 Harness 底座上做上层封装**。


## 2. 目标与非目标

### 2.1 目标

在现有 Harness 运行时之上，封装一个 **Coding Intent Runtime**，使开发者能够用声明式方式定义编码意图，由运行时完成：

- 环境主动感知与版本冲突诊断；
- 任务状态跨会话持久化与恢复；
- 对话记忆的分层蒸馏与 Routing 召回；
- 成功解决路径的**经验固化**为可复用的图结构后置体；
- 多 Agent 之间的意图路由与任务委派。

### 2.2 非目标（明确不做什么）

| 不做的 | 理由 |
|---|---|
| 不开发新的 Agent OS / Harness 内核 | 使用 DeepSeek Cordis、orcakit-harness 或 AgentScope Harness 作为底座 |
| 不训练/微调模型 | 经验以外部非参数化形式存在，不进入权重 |
| 不开发向量数据库 / 图数据库 / 关系库 | 直接使用 pgvector、Neo4j、MySQL、Redis |
| 不开发多 Agent 通信协议 | 使用 A2A 或 CrewAI 内置的委派机制 |
| 不做“通用 OS” | 只聚焦 **Coding 场景** 的意图执行 |


## 3. 组件选型映射（OS 概念 → 现成基础设施）

本产品将“OS 设计思想”作为**架构语言**，但不新造轮子。每个 OS 概念都映射到已存在的开源组件或 Harness 能力。

| OS 概念 | 本产品中的角色 | 选用组件 / 依据 |
|---|---|---|
| **内核 / 进程调度** | 意图循环、工具执行、钩子、沙箱 | **Agent Harness**（DeepSeek Cordis 或 orcakit-harness） |
| **CPU** | 推理内核 | 任意 LLM（通过 Harness 的 `ctx.llm` 或 ModelRouter 适配） |
| **RAM / 活跃记忆（海马体）** | 近期对话、当前任务状态 | **Redis**（TTL 过期）+ Harness 的 **L0 原始事件** + LangGraph checkpoint |
| **持久化工作区** | 项目文件、中间产物、跨会话状态 | **本地文件系统 / S3 / PostgreSQL**（Harness 的 `BackendWorkspace`） |
| **结构化事实库** | 用户约束、环境版本、硬规则 | **MySQL / PostgreSQL**（版本化字段，软删除，不覆盖） |
| **语义召回层** | 摘要、经验片段的相似度检索 | **pgvector / Milvus**（挂载在 Harness memory 或独立中间件上） |
| **关系 / 经验图谱（大脑皮层）** | 版本冲突因果链、成功解决路径 | **Neo4j**（Code Graph + Episode 节点） |
| **IPC / 进程间通信** | 意图在多个 Coding Agent 间路由 | **A2A 协议** 或 **CrewAI 的 Crew/Process 委派** |
| **可逆副作用 / 插件生命周期** | 动态挂载/卸载感知工具、临时中间件 | **Cordis** 的 `ctx.effect` 可逆副作用机制 |
| **版本控制** | 经验与事实的冲突解决、回滚 | **Git**（文件层） + **MySQL 版本链**（事实层） |


## 4. 系统架构

### 4.1 分层架构

```
┌─────────────────────────────────────────────────────┐
│  Intent Layer（应用层，本产品交付物）                    │
│  · 意图声明 DSL（YAML/JSON）：goal / constraints / env │
│  · 场景分流器（Classifier）：纯问答 vs 环境操作 vs 复杂任务 │
├─────────────────────────────────────────────────────┤
│  Runtime Layer（Harness 底座，复用，不修改内核）          │
│  · Agent Loop（ReAct / Ralph Loop）                   │
│  · Tool Executor（Shell / MCP / Browser）             │
│  · Sandbox & 自我验证循环                              │
│  · 上下文压缩 / 工具输出卸载                            │
│  · Cordis 插件生命周期（可逆副作用）                     │
├─────────────────────────────────────────────────────┤
│  Memory & Environment Layer（存储与感知中间件）           │
│  · EnvProbe（主动环境感知工具集）                        │
│  · L0→L2 记忆蒸馏管线                                  │
│  · Neo4j 经验图谱查询                                   │
│  · Redis 活跃状态 / MySQL 事实版本链                    │
├─────────────────────────────────────────────────────┤
│  Persistence Layer（完全复用现成基础设施）                │
│  Redis │ MySQL/PG │ pgvector │ Neo4j │ S3/Local FS    │
└─────────────────────────────────────────────────────┘
```

**关键边界**：Intent Layer 和 Memory & Environment Layer 是本产品**唯一编写的代码**。Runtime Layer 和 Persistence Layer 全部复用现成组件，只做配置、插件挂载和中间件接入。

### 4.2 为什么选择 Harness 作为内核而不是自己写 Loop

Harness 已经解决了 Coding Agent 最难的几个执行层问题：**上下文腐烂对抗**（压缩 + 工具输出卸载）、**自我验证循环**（写代码 → 跑测试 → 看日志 → 修错）、**沙箱与权限**、**Ralph Loop 跨迭代状态恢复**。Cordis 更进一步提供了**可逆副作用**：任何一次动态挂载的感知插件或临时工具，卸载时注册的监听器、连接、服务会被完整撤销，不会在长时间运行的 Coding 任务中留下残留。自己实现这套生命周期管理是没有必要的工程浪费。

### 4.3 多 Agent 意图路由

Coding 场景天然需要角色分工。不自己实现调度协议，而是在 Harness 之上使用两层路由：

- **进程内路由**：使用 Harness 的 `AgentManager` 注册多个隔离的 Coding Agent（如 `EnvDoctor`、`CodeWriter`、`TestRunner`），由意图分类器决定委派目标。
- **跨进程路由**：当某个 Agent 需要调用外部工具或另一个独立部署的 Agent 时，使用 **A2A 协议** 进行任务分配和产物交换。A2A 的任务生命周期对象直接作为意图的路由载体。


## 5. 关键流程

### 5.1 流程一：主动环境感知（Environment Perception）

**触发时机**：每个 Coding 意图启动时，**先于任何代码生成**。

**执行步骤**：

1. Harness 的 Tool Executor 调用一组只读探测命令（`uname`、`python --version`、`node -v`、`pip list`、`ls`、`cat` 关键配置文件）。
2. 探测结果被格式化为结构化 `EnvSnapshot`，写入 Redis（活跃层，TTL = 任务生命周期）。
3. 如果 `EnvSnapshot` 与意图声明的 `constraints`（如 “Node >= 18”）存在冲突，触发 **版本冲突诊断子流程**（见 5.3）。
4. 所有探测动作通过 Cordis 的 `ctx.effect` 注册，任务结束或回滚时探测产生的临时状态自动撤销。

**设计原则**：探测是**只读的**，不修改环境。需要安装/升级的动作必须进入经过审批的写操作通道。

### 5.2 流程二：记忆分层与 Routing 召回

复用 Harness memory 的 **L0→L2 蒸馏管线**作为基础：

- **L0（原始事件）** ：每一轮工具调用和模型输出原样写入，不丢细节。这是海马体的“情景记忆”。
- **L1（工作状态）** ：当前任务的 `goal / progress / blockers / next_steps`，以结构化 JSON 存于 Redis，每次唤醒全量加载。
- **L2（AtomCards / 场景摘要）** ：由本地 LLM 从 L0 中异步蒸馏出结构化记忆卡片，**携带指向 L0 的指针**。召回时 L2 只用于定位，细节必须回读 L0 原文。
- **L3（经验图谱）** ：仅当 L2 中的某个模式被反复验证后，才被“固化”到 Neo4j（见 5.4）。

**Routing 策略**：关键词 + 向量相似度 + 时间衰减打分。硬事实（用户约束、环境基线）**不参与衰减**，始终注入。


### 5.3 流程三：版本冲突的结构化解决

这是 Coding Agent 区别于通用 Agent 的核心能力。

当 `EnvSnapshot` 与 `constraints` 冲突，或运行时出现 `ModuleNotFoundError` / `VersionConflict` 时：

1. **分类**：Harness 钩子将错误包装为结构化 `ConflictSignal`，注入一个诊断子 Agent（`EnvDoctor`）。
2. **图谱查询**：`EnvDoctor` 在 Neo4j 中检索因果子图。经验图谱的节点包括 `EnvState`、`Error`、`Library`、`Resolution`，边包括 `INCOMPATIBLE_WITH`、`CAUSES`、`RESOLVED_BY`。
3. **候选方案排序**：按 `success_rate` 和 `times_observed` 对历史解决路径排序，同时给出多个候选，而不是让模型在无约束空间中猜测。
4. **执行与回滚**：如果首选方案失败，Harness 的 checkpoint 机制支持回滚到冲突前状态，再尝试下一候选。Cordis 的可逆副作用确保失败尝试的临时变更被撤销。
5. **固化**：成功路径被写入 Neo4j（新 `Resolution` 节点或更新 `success_rate`），失败路径同样记录并降低权重——**不删除**，保留为“负面经验”。

### 5.4 流程四：经验固化（Experience Consolidation）

**经验的本质**：经验是**记忆的后置体**，是 L2 摘要经过验证和抽象后形成的可复用决策规则。它不是模型参数，不经过微调，完全存在于外部图谱中。

**固化触发条件**（必须同时满足至少两项）：

- 同一类 `ConflictSignal` 在至少 2 个独立任务中被同一路径解决；
- 该路径的 `success_rate` 在观察窗口内高于阈值（如 0.8）；
- 解决过程经过了自我验证循环（测试通过 / 命令退出码为 0）。

**固化产物**：一条 Neo4j 经验边，例如：

```
(EnvState: {node:"v14", project:"X"})
  -[:CONFLICTS_WITH {detected_at:...}]->
(Requirement: {node:">=v18"})
  -[:RESOLVED_BY {confidence:0.92, observed:15, procedure:"nvm use 18"}]->
(Resolution)
```

**版本控制**：当新经验推翻旧经验时，不删除旧节点，而是新增 `superseded_by` 边，并在 Routing 时优先使用未被 supersede 的版本。


## 6. 数据契约（核心表/节点设计）

### 6.1 Redis（活跃状态）

| Key 模式 | 类型 | 内容 | TTL |
|---|---|---|---|
| `task:{id}:state` | Hash | goal / progress / blockers / next_steps | 任务生命周期 |
| `env:{session}:snapshot` | JSON | EnvSnapshot（版本、包、路径） | 会话结束 |
| `recall:{turn}` | List | 本轮 Routing 冻结的召回结果快照 | 短 TTL，用于回放 |

### 6.2 MySQL（结构化事实，版本链）

```sql
facts (
  fact_id PK,
  task_id,
  fact_type ENUM('constraint','env_baseline','user_pref'),
  content JSON,
  version INT,
  parent_version_id FK,
  status ENUM('active','superseded','deprecated'),
  created_at
)
```

**关键约束**：永不物理删除；`UPDATE` 旧行 `status='superseded'`，`INSERT` 新版本；查询时只 `SELECT status='active'`。

### 6.3 Neo4j（经验图谱）

**节点**：`AgentType`、`Episode`、`EnvState`、`ConflictSignal`、`Resolution`、`CodeArtifact`。  
**边**：`LEARNED_PATTERN`、`MENTIONS`、`CAUSES`、`RESOLVED_BY`、`SUPERSEDED_BY`。

**与 L2 的关联**：`Episode` 节点携带 `l0_pointer` 字段，指向 Redis 或文件系统中的原始事件序列。图谱查询命中后，Harness 通过指针回读 L0，避免摘要充当事实。


## 7. 交付物

| 交付物 | 形态 | 说明 |
|---|---|---|
| **Intent DSL Schema** | JSON Schema | 声明 `goal / constraints / env_probes / allowed_actions` |
| **Runtime Adapter** | Python 包 | 将 Intent DSL 编译为 Harness 的 Agent 配置 + 插件挂载指令 |
| **EnvProbe Toolkit** | Harness 插件集 | 一组只读探测工具，通过 Cordis 挂载/卸载 |
| **Memory Middleware** | Harness memory 插件扩展 | 在 L0→L2 管线上追加 L2→L3 固化钩子 |
| **Neo4j Schema + 查询层** | Cypher 模板 + Python 客户端 | 冲突诊断、经验写入、版本 supersede |
| **A2A / Crew 路由配置** | 配置层 | 定义 Coding 角色与委派规则，不写调度代码 |
| **示例 Agent 定义** | 声明式 YAML | 至少一个完整的 Coding 意图示例（含版本冲突场景） |


## 8. 验收标准

1. **环境感知**：给定一个声明了 `node>=18` 而本地为 `v14` 的意图，Runtime 能在**不生成任何代码之前**输出结构化冲突信号，并给出至少 2 个来自图谱的候选方案。
2. **记忆分层**：一次 Coding 任务跨 3 个会话后，Runtime 能从 L2 正确路由到相关历史 Episode，并回读 L0 原文；错误摘要若与 L0 冲突，以 L0 为准。
3. **经验固化**：同一类冲突在 2 个独立任务中被同一方案解决后，Neo4j 中出现可查询的 `Resolution` 边，第三个任务能直接检索到该方案。
4. **无残留**：动态挂载的探测插件在任务结束后，其注册的所有副作用（监听器、连接、临时服务）被完整撤销，Redis 中不残留孤立的探测 Key。
5. **不修改 Harness 内核**：所有定制逻辑通过插件、钩子、中间件或配置完成，Harness 底座代码零 diff。


## 9. 风险与边界

- **Cordis / Harness 的 API 稳定性**：DeepSeek Harness 仍处于 developer preview，Cordis 的插件契约可能变动。对策：将 Harness 适配层隔离为独立适配器，只暴露本产品定义的 `RuntimePort` 接口。
- **Neo4j 经验图谱的冷启动**：初期无经验可查，冲突诊断退化为纯 LLM 推理。对策：提供“种子经验包”（常见语言/包管理器的版本兼容矩阵）作为初始图谱。
- **A2A 的互操作性**：A2A 是跨企业 Agent 通信协议，如果所有 Coding Agent 都在同一进程内，使用 Harness 的 `AgentManager` 更轻量。A2A 仅在确实需要跨部署边界时启用。


**一句话总结**：本产品是 **Harness 之上的 Coding Intent 应用层**——用 Intent DSL 表达目标，用 Harness 作为执行内核，用 Redis/MySQL/Neo4j/向量库作为分层记忆介质，用 Cordis 插件和 A2A/Crew 路由作为进程调度，把“环境感知 → 冲突诊断 → 经验固化”这条 Coding Agent 最核心的闭环封装成一个可部署的运行时，而不是重新发明操作系统。