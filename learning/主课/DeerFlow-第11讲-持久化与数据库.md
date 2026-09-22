# 第 11 讲 · 持久化与数据库

> 前置：第 1 讲（RunManager/RunStore 契约）、第 4 讲（thread operation reservation）、第 8 讲（database 是启动期字段）
> 代码基线：`D:\self\deer-flow` @ `29d2857`
> 预计：读 2 小时 + 练习 1 小时
> 权威规格：`persistence/AGENTS.md` + `runtime/AGENTS.md` + `app/gateway/AGENTS.md`

---

## 1. 先看清"两种后端"到底指什么

`persistence/` 有 **87 个 py 文件、11,196 行**，但组织方式比想象中规整：

```
persistence/
├── engine.py          241 行   SQLAlchemy 引擎初始化
├── base.py             38 行   DeclarativeBase
├── bootstrap.py       598 行   建表 / 迁移编排
├── json_compat.py     186 行   JSON 语义兼容层（见第 6 节）
├── postgres_schema.py 210 行
├── migrations/         31 个   Alembic revision（0001_baseline 起）
└── <域>/                       每个业务领域一个目录
```

**每个域的文件模式**（两种形态）：

| 形态 | 文件 | 哪些域 |
|---|---|---|
| **双后端** | base.py（接口）+ file.py + sql.py + model.py | agents/、managed_subagents/ |
| **仅 SQL** | model.py + sql.py | feedback/、run/、user/、projects/、mcp_tasks/ 等 |

实测体量对比：

```
agents/base.py    115 行    <- 接口
agents/file.py    235 行    <- 文件后端
agents/sql.py     223 行    <- 数据库后端
agents/model.py    34 行    <- 数据模型

feedback/sql.py   256 行    <- 只有数据库后端
run/sql.py        852 行    <- 最大的一个（run 记录最复杂）
```

> 📌 **认知 1**：**"双后端"不是为了炫技，而是对应两种真实部署形态。**
>
> - **单机/开发**：不想让人为了试一下去装 Postgres，所以用文件（或用 SQLite）
> - **多实例/生产**：必须共享状态、必须有跨进程锁，所以用 Postgres
>
> 判断一个域该不该做双后端，标准很清楚：**这个数据会被"跨进程/跨实例的并发操作"碰吗？**
>
> - 自定义 agent 定义：低频写、单用户，**可以双后端**
> - run 记录、租约、事件流：高频并发、跨实例，**只能 SQL**（run/ 就没有 file.py）

---

## 2. 统一的 database 段：一个配置选择三样东西

第 8 讲提过，这里说清语义。config.yaml 的统一 database 段**同时选择三样东西**：

```
1. Gateway 的 LangGraph checkpointer
2. LangGraph Store
3. DeerFlow 自己的 SQL 仓储（repositories）
```

**而弃用的 checkpointer 段仍有向后兼容语义**：它存在时，**只覆盖前两样**（checkpointer 和 Store），应用仓储继续用 database。

**为什么这样分？** 因为 checkpointer 是 **LangGraph 的**东西，repositories 是 **DeerFlow 自己的**东西。老配置只想改 LangGraph 的存储，不该连带改变 DeerFlow 的仓储。**兼容层要精确到"影响范围"，而不是整体回退。**

**一个启动期约束**（第 8 讲那 18 个字段之一）：

> langgraph_runtime() 在启动时**校验 agent_storage.backend 与 database.backend 的一致性**，而且 db 后端的同步 SQLAlchemy 引擎在首次使用时被**进程缓存**；切换后端需要重启。

> 📌 **认知 2**：**"引擎在启动时绑定"是一个必须显式管理的约束。**
>
> SQLAlchemy 的 engine 持有**连接池**。连接池不是一个可以热替换的对象 —— 换掉它意味着所有在途连接、事务、锁都要处理。所以这里的策略是：**承认它必须重启，并把它写进注册表（第 8 讲），而不是假装能热重载。**
>
> 更值得学的是 agent_storage.backend **必须和 database.backend 一致**这件事 —— 两个配置项之间存在约束，而约束在**启动时**被校验（fail fast），而不是等到某个 agent 保存失败才发现。

---
## 3. ⭐ 并发安全的三层防线

这是本讲的核心。DeerFlow 在持久化层用了**三种不同量级**的并发控制，各自解决不同范围的问题：

| 层 | 机制 | 作用范围 | 例子 |
|---|---|---|---|
| **① 进程内锁** | asyncio 锁 / threading.Lock | **一个进程内** | event store 的 per-thread 锁、沙箱租约的 keyed lock |
| **② 数据库约束** | 唯一索引 / 条件唯一索引 | **所有进程** | uq_scheduled_task_run_active、thread operation 的活跃唯一约束 |
| **③ 数据库咨询锁** | Postgres advisory lock | **所有进程，事务级或会话级** | event store 的 thread mutation fence |

**为什么需要三层？** 因为它们的能力不同：

```
进程内锁：快，但多实例部署下【完全无效】
唯一约束：跨进程有效，但只能表达"存在/不存在"，不能表达"谁在操作"
咨询锁：跨进程且能持有，但【只在 Postgres 上存在】-> SQLite 需要替代方案
```

**规格里有一段专门讲 SQLite 的替代方案**（第 2 讲讲过的调度器）：

> Postgres 用自己的 advisory lock；SQLite 用 BEGIN IMMEDIATE，因为它的**延迟事务**否则只会在 UPDATE 时才保留写者。

也就是说：**同一个并发语义，在两个数据库上要用不同的机制实现**，而代码必须把差异封在存储层内部。

### 3.1 唯一约束的一个精妙用法：条件唯一索引

runtime/AGENTS.md 里提到的：

> DB 强制的**部分唯一索引** uq_channel_connection_active_identity（WHERE status != 'revoked'）让这个不变量**在并发写入者之间无竞态**。

**条件唯一索引**（partial unique index）的含义：**只对满足条件的行做唯一约束**。

这里的效果是：

```
同一个外部身份【可以有多条历史记录】（被 revoke 的）
但【最多只有一条活跃记录】
```

**为什么这比"在应用层检查"好？** 因为应用层的"先查再写"有天然的竞态窗口：两个并发请求都查到"没有活跃记录"，然后都插入。**把不变量交给数据库，就从"大概率对"变成"永远对"。**

> 📌 **认知 3**：**能在数据库层表达的不变量，就不要放在应用层。**
>
> 应用层的 check-then-act 有竞态窗口，而且**这个窗口在低并发测试里完全看不出来** —— 它会一直在生产环境偶发。而唯一约束是**原子**的。
>
> 条件唯一索引是表达"最多一个活跃 X"这类业务不变量的标准工具。代价是：**你不能靠"软删除"绕过它**（软删除的行如果状态不算 revoked，仍然占着唯一约束）—— 所以**状态机设计要和索引设计一起想**。

---

## 4. ⭐ Thread operation reservation：回收前几讲的伏笔

第 1 讲提过一句、第 4 讲详细用过它（reserve_checkpoint_write()），现在说清完整设计。

### 4.1 问题

一个线程上可能同时发生多种写操作：

```
- 一个正常的 run 在执行
- 用户手动压缩上下文（/compact）
- 用户重命名线程（state update）
- 用户设置/清除 /goal
- 用户删除线程
- 系统在归档产物
```

**如果它们并发会怎样？** 举例：用户点"压缩"的同时，一个 run 正在写 checkpoint —— 压缩会基于一个**旧**状态生成摘要然后写进去，**覆盖掉 run 刚写的东西**。

### 4.2 解法：把"线程操作"提升为一等公民

规格里的设计：

> Run admission 和独立写入都是**一等公民线程操作**。runs.operation_kind 区分 run 与 checkpoint_write、artifact_write、artifact_archive、branch、delete；**每一个活跃的 kind 都共享那个持久的"活跃线程唯一约束"**。

关键点：

```
- 【每一个】操作种类共用【同一个】唯一约束
  -> 所以"一个线程同时只能有一个活跃操作"
- 新的操作种类必须走 create_thread_operation_atomic() / reserve_thread_operation()
  -> 【不允许】自己加一把新锁或加一个元数据标记
```

**为什么不允许"自己加锁"？** 因为两把不同的锁**互不排斥** —— 操作 A 拿锁 1、操作 B 拿锁 2，两个都以为自己是独占的。**只有共用同一个约束才真正互斥。**

> 📌 **认知 4**：**互斥必须建立在【同一个】原语上。**
>
> 这是一个非常容易犯的架构错误：每个新功能觉得"我需要保护自己"，于是加一把自己的锁 —— 结果它保护不了**它和别的功能之间**的关系。
>
> 正确做法是**收敛到唯一的准入点**（这里就是 create_thread_operation_atomic()），并要求所有新操作种类都走它。规格明确写了 "must go through ... **rather than** adding another lock"。

### 4.3 三种预留的语义差别

规格区分了三种情况，这个分类很值得学：

| 类型 | 能否被抢占 | 理由 |
|---|---|---|
| **活的预留**（live） | 不可中断 | 有正在跑的 worker，抢占会造成两个写者 |
| **无租约的预留**（lease-less） | 保持 fail-closed | store **无法区分**"陈旧的行"和"另一个禁用心跳的 worker 里的活写者" |
| **租约过期的预留** | 可立即被 interrupt/rollback 准入回收 | 租约过期 = 前一个持有者已经不在了 |

**中间那条最能说明问题**：*"Lease-less rows stay fail-closed because the store cannot distinguish a stale row from a live writer in another heartbeat-disabled worker."*

即：**信息不足时，宁可卡住也不能猜。** 代价是"一次罕见的删除失败需要启动时的对账来清理"，收益是绝不会出现两个写者。

> 📌 **认知 5**：**"我们不知道"必须有自己的处理路径，而且通常是 fail-closed。**
>
> 很多系统的错误在于把"不知道"偷偷归到"大概没事"那一类。这里的做法是：明确说"隔离不了，那就锁住，靠启动对账清理"，并且把它理解为**有意的取舍**而不是 bug。

### 4.4 预留的生命周期管理（一个精妙的取消细节）

规格里有一段关于取消的说明：

> 预留体会被**附到调用方任务**上，这样租约续期检测到的丢失**会在写者继续之前取消它**。上下文管理器在清理之后把那个租约丢失的取消**翻译成 ConflictError**，这样 Gateway 的变更路由返回一个**可重试的 409**，而不是丢掉这个 HTTP 请求。

**还强调了清理范围：**

> 清理范围**从持久的准入之后立即开始**，包括"附到调用方任务"的那个 await，所以取消**不能**留下一个本地已续期但悬空的预留。

> 📌 **认知 6**：**"任务被取消"和"资源已释放"是两件事，必须显式对齐。**
>
> 这里的链条是：租约丢失 → 取消写者任务（防止它继续写）→ 但取消会抛 CancelledError，**HTTP 层看到的会是一个 500 而不是"请重试"** → 所以要在清理后**把它翻译成业务异常**（409）。
>
> 而"清理范围必须从准入之后立即开始"这一条，防的是"在 await 期间被取消 → 预留没登记完也没清理 → 永久悬空"。**并发代码里，await 点就是竞态窗口。**

---
## 5. 迁移管理

migrations/ 有 **31 个 Alembic revision**，从 0001_baseline.py 开始编号。实测命名（前 10 个）：

```
0001_baseline.py
0002_runs_token_usage.py
0003_scheduled_tasks.py
0004_run_ownership.py
0005_run_stop_reason.py
0006_agents.py
0007_scheduled_run_active_index.py
0008_thread_operation_kind.py
0009_webhook_dedupe.py
...
```

**命名本身就是文档**：每个 revision 的名字说明了它为什么存在（0004_run_ownership 对应多实例租约、0008_thread_operation_kind 对应第 4 节那个操作种类）。

**生成方式**（backend 的 Makefile）：

```bash
cd backend && make migrate-rev MSG="..."
```

**还有一个运维层面的硬要求**：

> 项目依赖当前的数据库表和列。如果数据库停留在一个旧 rollout 的版本且缺少新表结构，**启动会被拒绝**。请先按离线数据库恢复流程处理。

> 📌 **认知 7**：**"启动时校验 schema 版本，不匹配就拒绝启动"是正确的默认。**
>
> 反面做法是"尽力而为"：表缺列也跑起来，然后在某个不确定的时刻炸掉 —— 而且可能是在**写了一半数据之后**。**fail fast 在数据系统里尤其重要，因为半写状态很难恢复。**

---

## 6. json_compat.py：为什么需要一个 186 行的兼容层

这个文件的存在理由（第 3 讲讲内容时提过一句，这里说清）：

> JSON filter 语义必须在 **memory / SQLite / PostgreSQL** 之间**完全一致**：**缺失不等于 null、bool 不等于 int、float filter 接受 int 或 real 的 JSON 数字**。

**为什么这是个真问题？**

```
JSON 里 true 和 1 是不同类型，但在很多数据库比较时会被隐式转换
JSON 里 null 和"键不存在"是两回事，但很多查询语言把它们当一样
JSON 有 int 和 float 之分，但 SQL 的数值类型转换规则各异
```

**如果三者语义不一致会怎样？** 用户在 SQLite 上开发（"没问题啊"），部署到 Postgres 后**同一个查询返回不同结果** —— 而且这种 bug **极难排查**，因为两边的代码是同一份。

> 📌 **认知 8**：**当同一个抽象有多个后端实现时，"语义一致"必须是显式实现和测试的对象，不能指望它自然成立。**
>
> 这里的做法是写一个共享的匹配函数（json_value_matches），让所有后端都调它 —— 而不是"每个后端用自己的查询能力尽量实现"。
>
> **这是"多后端"架构里最容易被低估的成本**：不是写两遍 CRUD，而是**保证两遍的行为在边角情况上完全一样**。

---

## 7. Postgres bootstrap：会话级咨询锁的一个坑

规格里唯一一段（很短但信息量大）：

> Postgres bootstrap **持有它的会话级咨询锁直到 pg_advisory_unlock 完成**。在离开 SQLAlchemy 连接上下文**之前**，把这个 unlock **在宿主取消中排空**；重复取消**不能**让一个仍然持有 bootstrap mutex 的池化会话被归还。

**拆解这个坑：**

```
1. 多个实例同时启动，都想建表/迁移
   -> 用会话级 advisory lock 保证只有一个在跑
2. unlock 是一个【await 点】
3. 如果此时宿主取消进来（比如容器收到 SIGTERM）
   -> 如果不排空这个 unlock，连接会被【归还到连接池】
4. 而那个连接【还持有 mutex】！
   -> 其他实例永远拿不到锁 -> 启动全部卡死
```

**"排空"（drain）的含义**：即使收到取消，也要**完成**这个 unlock，而不是让它半途而废。而且"重复取消"（连续多次）也不能破坏这一点。

> 📌 **认知 9**：**释放类操作必须比获取类操作更"固执"。**
>
> 这是并发代码里一条反复出现的规律：**拿资源时可以优雅放弃，放资源时必须坚持完成**。因为放弃获取的后果是"我没拿到，重试即可"，而放弃释放的后果是"资源永久泄漏/死锁"。
>
> 这里的场景是一个教科书级例子 —— 它说明**取消安全（cancellation safety）不是附加项，而是并发代码的核心正确性要求**。

---

## 8. 自检问题

1. 哪些域做成了"双后端"，哪些只做 SQL？判断标准是什么？
2. agent_storage.backend 和 database.backend 为什么要一致？这个校验放在什么时候做？
3. 并发安全的三层机制分别是什么？各自的作用范围？为什么进程内锁在多实例下完全无效？
4. SQLite 没有 advisory lock，用什么替代？为什么必须用它？
5. 条件唯一索引（WHERE status != 'revoked'）表达的是什么不变量？比应用层"先查再写"好在哪？
6. 为什么不允许新的操作种类"自己加一把锁"？两把不同的锁会导致什么？
7. 三种预留（live / lease-less / expired-lease）的抢占策略分别是什么？lease-less 为什么必须 fail-closed？
8. 为什么"租约丢失的取消"要翻译成 ConflictError（409）而不是让它冒泡成 500？
9. json_compat.py 解决什么问题？不解决会怎样、为什么难排查？
10. Postgres bootstrap 的咨询锁在取消时会出什么问题？为什么"释放要排空取消"？

---

## 9. 动手练习（1 小时）

### 练习 1：数一遍双后端（15 分钟）

```powershell
cd D:\self\deer-flow\backend\packages\harness\deerflow\persistence

# 有 file.py 的域 = 双后端
Get-ChildItem -Recurse -Filter file.py | ForEach-Object { $_.Directory.Name }

# 只有 sql.py 的域 = 仅 SQL
Get-ChildItem -Recurse -Filter sql.py |
  Where-Object { -not (Test-Path (Join-Path $_.DirectoryName 'file.py')) } |
  ForEach-Object { $_.Directory.Name }
```

**目标**：验证第 1 节那个判断标准 —— 双后端的域是不是都"低频写、单用户"？

### 练习 2：读迁移命名史（20 分钟）

```powershell
Get-ChildItem D:\self\deer-flow\backend\packages\harness\deerflow\persistence\migrations -Filter '0*.py' |
  Sort-Object Name | ForEach-Object { $_.BaseName }
```

**目标**：只看文件名，推断这个项目**功能演进的顺序**；然后对照前面 10 讲讲过的内容验证你的推断。

### 练习 3（进阶）：判断互斥范围（25 分钟）

下面四组操作，判断它们**互相之间**是否需要互斥、以及应该用哪一层机制：

| 操作 A | 操作 B | 需要互斥吗 | 用哪层 |
|---|---|---|---|
| 用户重命名线程 | 一个 run 正在执行 | ? | ? |
| 两个用户上传文件到**不同**线程 | — | ? | ? |
| 手动 /compact | 一个 run 正在执行 | ? | ? |
| 两个实例同时启动 | — | ? | ? |

然后回答关键问题：

> **如果给"重命名线程"单独加一把新锁，它会和 run 互斥吗？为什么？**

---

## 10. 下一讲预告

**第 12 讲 · 鉴权、渠道与前端**：三层授权（路由权限 / 工具过滤 / 沙箱授权）、IM 渠道的适配器协议与消息总线、以及前端的数据流。这是课程的最后一讲。
