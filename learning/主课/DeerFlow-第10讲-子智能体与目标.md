# 第 10 讲 · 子智能体与目标

> 前置：第 2 讲（SubagentLimitMiddleware 第 29 层）、第 3 讲（state vs request）、第 5 讲（沙箱租约）
> 代码基线：`D:\self\deer-flow` @ `29d2857`
> 预计：读 3 小时 + 练习 1 小时
> 权威规格：`subagents/AGENTS.md`（本讲的原始出处）

---

## 1. 先纠正一个常见误解：委派不是默认行为

很多 Agent 框架的宣传语是"复杂任务自动拆解成子智能体"。DeerFlow 的规格里写的**恰恰相反**：

> **Benefit-based routing policy**: Enabling subagents exposes delegation as an optimization, **not a default response to complexity**. The lead prompt defaults to **direct execution** and permits `task` only when parallel latency, specialist capability, or context-isolation benefit **clearly exceeds** startup, duplicate-discovery, synthesis, state-conflict, and side-effect costs.

**翻译成一句话**：**默认自己干，只有收益明确超过成本才委派。**

**成本侧被列举了五项**：启动开销、重复发现、结果综合、状态冲突、副作用。

**否决规则**：
- **跨 agent 的输出依赖** → 并行分派的**硬否决**
- **重叠的可变状态** → 同样硬否决
- 但"重复发现"和"有更便宜的直连路径"是**成本**而非硬否决 —— 值得注意这个区分

**约束**：
- 并行作用域必须**独立且不重叠**
- 用**最少的**有用子智能体
- 每一批之后**重新评估**（而不是一次性排好）
- 当强制并发上限为 **1** 时，渲染的提示词会**移除并行与多批次收益指引**，只保留"专家能力或上下文隔离收益"这一条

而且规格明确要求这个策略在三处保持一致：`lead_agent/prompt.py`、`task` 工具描述、两个内置角色的描述 —— 并有专门的测试钉住（`test_subagent_routing_prompt.py`）。

> 📌 **认知 1**：**"能力存在"不等于"应该使用"。** 委派是有成本的架构决策，不是免费的。把它写进 prompt、写进工具描述、并用测试钉住三者一致 —— 这个做法的价值在于：**如果只在 prompt 里写"请谨慎委派"，模型很容易因为"看起来复杂"就委派；把成本和否决规则都写清楚，才能约束住。**
>
> 注意"并发上限为 1 时移除并行指引"这个细节：**提示词要根据运行时能力裁剪**，否则模型会去尝试一个根本做不到的并行方案。

---

## 2. 内置 agent 与注册表

| 内置 agent | 定位 |
|---|---|
| `general-purpose` | 除 `task` 外的全部工具（**注意：子智能体不能再委派**） |
| `bash` | 命令专家 |

**注册表解析顺序**（后者覆盖前者）：

```
1. 内置（general-purpose / bash）
2. config.yaml 的 custom_agents
3. 管理员管理的定义（enabled）
4. subagents.agents.<name> 的显式覆盖
```

**默认预算**：`subagents.timeout_seconds = 1800`（30 分钟），`general-purpose` 的 `max_turns = 150`。

**一个安全细节**：自定义 agent 的 `allowed_subagents` 会被**快照进 run 元数据**（`None` = 全部，`[]` = 硬拒绝，列表 = 白名单），并且**必须同时过滤 prompt 发现和 `task` 执行**。规格明确写：

> *"never reload caller policy from mutable agent config inside the tool"*

> 📌 **认知 2**：**授权决策要在 run 开始时快照，不能在执行中重新读取可变配置。** 否则用户在运行中途改配置，就能让一个正在跑的 run 悄悄获得更多权限。这和"显式授权不能被后续隐式行为扩大"（第 7 讲）是同一条原则。

---

## 3. 上下文隔离是怎么实现的

子智能体的核心价值之一是**上下文隔离**（"让它只聚焦当前任务，不被无关信息干扰"）。实现靠三件事：

### 3.1 `checkpointer=False`

规格原文：

> Subagent graphs are compiled with `checkpointer=False` to avoid inheriting the parent run's checkpointer, since subagents are **one-shot and never resume**.

**干净利落**：子智能体不需要断点续跑，所以不挂 checkpointer —— 它的中间状态**根本不落盘**。这既省存储，也避免"子智能体的状态污染父线程的历史"。

### 3.2 隔离事件循环（本讲技术含量最高的部分）

子智能体跑在一个**持久化的独立事件循环**里（daemon 线程）：

```
普通 / 批量子智能体 -> 提交协程到【一个持久的隔离事件循环】
Gateway/嵌入式启动 -> 安装一个进程级异步 FIFO 准入控制器
                     （默认 3 个运行中 + 有界队列）
```

**为什么要独立循环？** 因为子智能体的执行是**长任务**（最长 30 分钟），不能占着父循环。规格说：*"Waiters hold no scheduler thread"* —— 等待者不占调度线程。

**但独立循环带来一个严峻问题：`ContextVar` 不跨循环。** 第 3 讲那个"ContextVar 不会跨线程"的坑在这里变成了**系统性的架构问题**：

```
子智能体必须继承的东西：
  · checkpoint 谱系（否则 LangGraph 认不出它是子图）
  · 用户身份
  · tracing 上下文、tags、metadata
  · LangGraph 的带命名空间的 message-stream handler
```

**解法**：提交前**复制环境 ContextVar** 到子循环，并且**复制 callback manager/list** —— 但**只移除被标记为 `deerflow_loop_bound` 的 handler**。

**为什么只移除一部分？**

| handler | 处理方式 | 理由 |
|---|---|---|
| `RunJournal` | **移除**（它带着 `deerflow_loop_bound` 标记） | 它拥有父循环的任务和 SQL store/pool，跨循环会导致**重复记账**和 `Future attached to a different loop` |
| 其他（`SubagentTokenCollector`、tracing） | **保留** | 丢弃整条 callback 链会**静默丢掉子智能体的 token 帧** |

规格还专门警告：*"Do not replace the boundary with a blank Context"* —— **不能图省事直接清空上下文**，因为继承来的 checkpoint 命名空间和框架 stream callback 是必需的。

> 📌 **认知 3**：**跨执行边界的上下文传递，正确做法是"精确地复制并选择性剔除"，而不是"全带"或"全不带"。**
>
> - 全带 → 父循环的专属资源（journal、连接池）跟过去，造成竞态
> - 全不带（blank Context）→ 丢掉了框架必需的命名空间
>
> 而且这里的"选择性"是有**机制支撑**的：不是靠一个手工维护的名单，而是靠 handler **自己打的标记**（`deerflow_loop_bound`）。**让组件自己声明"我能不能跨循环"，比在边界处硬编码名单更可维护。**
### 3.3 边界的"反方向"：清理与用量回传

隔离循环边界不只是"把东西送过去"，还有**两个反方向**的问题，都很精妙：

**① 清理必须钉在子循环上**

当 task 轮询器异常退出时，注册表清理要用 `run_on_isolated_subagent_loop()` **钉到子循环**上，而不是调用方循环。

**为什么？** 规格原文：

> `asyncio.run()` cancels caller-loop tasks on exit, so a caller-loop `asyncio.create_task` would be cancelled before running.

即：如果清理任务建在调用方的循环上，而调用方是 `asyncio.run()`，**退出时会把这个清理任务取消掉 —— 清理永远不会执行**。

**② 用量报告必须回到父循环**

最终用量报告要**跨回**父循环，用 `call_soon_threadsafe`。

规格给了一段非常具体的警告：

> `record_external_llm_usage_records` **绝不能**从持久循环或 worker 线程（`to_thread`）调用：journal 的累加器是**未加锁的读-改-写字段**，而 `get_completion_data()` 会遍历 `_tokens_by_model` —— 所以跨线程写入会**静默丢失 token 更新**或**在遍历中途破坏它**。

**还有一个内存泄漏的考量**：延迟清理器**只捕获已解析的用量记录器**（加 ids 和捕获的报告循环），**绝不捕获整个 `runtime`**：

> 强引用的清理任务会存活最长整个轮询预算，通过 `runtime` 它会**把父 run 的 journal 和 event store 钉住那么久**。

**以及一个"故意丢弃"**：当捕获的父循环已经关闭（同步 `asyncio.run` 拆除）时，报告**故意丢弃**并记 info 日志 —— 因为"run 已经持久化了它的完成数据，没有东西会读回这些计数器"。

> 📌 **认知 4**：这三个反方向的细节合起来说明一件事：**跨执行边界的对象生命周期管理，比边界本身更容易出错。**
>
> - 清理任务建错循环 → 永远不执行（静默泄漏）
> - 用量报告写错线程 → 静默丢失数据（比崩溃更难发现）
> - 捕获整个 runtime → 内存钉住 30 分钟
> - 循环已关闭还硬要回传 → 崩溃，所以**有意识地丢弃并记录**
>
> **注意最后一条的处理方式：不是"尽力尝试"，而是"明确判断后放弃并留下日志"。** 知道什么时候该放弃，和知道怎么做，同样重要。

### 3.4 子图命名空间：一个反直觉的"不要传"

规格里有一段极其反直觉的设计：

> `_aexecute` **故意省略** checkpoint 坐标键（`thread_id`、`checkpoint_ns`、`checkpoint_id`、`checkpoint_map`）从子 `RunnableConfig`。

**为什么"省略"反而是对的？**

> LangGraph **必须**从复制的父 ContextVar 里继承这些坐标，这样被委派的图才能保持**非根子图命名空间**；显式重新提供**哪怕相同的父 `thread_id`**，都会在 LangGraph 1.2.6+ 上**开启一个新的根谱系**，并可能把子 AI/tool 帧路由进父的 `messages` 流。

而 DeerFlow 的业务组件仍然通过 `runtime.context` 拿到父 `thread_id` —— **这是首选的查找路径**。

> 📌 **认知 5**：**"显式传参"通常更清晰，但这里恰恰相反。** 当框架用"缺省即继承"来表达"我是子图"时，**显式传父值反而会改变语义**。
>
> 这提醒我们：**"显式优于隐式"是一条启发式，不是绝对律令。** 判断依据是"这个值参与语义判定吗" —— 在这里，`thread_id` 的"有没有被显式设置"本身就是语义。
>
> 顺带注意：DeerFlow 的做法是**业务层走 `runtime.context`，框架层靠继承** —— 两条路径各司其职，而不是所有东西挤在一个 config 里。

---

## 4. ⭐ 双重限制：并发上限 + 总量上限

这是防止"委派风暴"的核心机制，**两个限制是独立的**：

### 4.1 并发上限（同时在跑几个）

```
per-run 请求
   与
startup-frozen 的 subagent_runtime.max_running
   与
schema 安全上限（1-64）
  取【最小值】
```

**关键**：*"Hot reloads must not make either layer advertise more capacity than the already-created process controller"* —— 热重载**不能**让任何一层声称的能力超过**已经创建好的进程控制器**。改这个值**只有重启才生效**（第 8 讲的热重载边界）。

### 4.2 总量上限（一次 run 总共能委派几个）

`subagents.max_total_per_run`（默认 **6**，schema 1-50，运行时可覆盖 `max_total_subagents`，同样夹在 1-50）。

它对照的是**当前 run 在委派账本（delegation ledger）里的条目数**。

规格解释了**为什么需要它**：

> 一个长时间的 lead-agent run 不能通过"在每个规划检查点反复启动合法大小的批次"来绕过并发限制；但同一线程里**之前** run 的历史委派**不消耗**新 run 的预算。

**这一句点出了两个不同的攻击/误用模式：**
- **并发限制**防的是"同时跑太多"
- **总量限制**防的是"一波一波地跑，每次都合法"

**上限耗尽时会发生什么？**（这段很具体）

```
1. 剥离剩余的 task 调用
2. 同步 provider 的 raw tool-call 元数据
3. 强制 finish_reason = "stop"
4. 追加一条【可见的】"subagent delegation limit"提示
   -> 让 agent 能【综合已有结果】收尾，而不是以一个空的 tool-call 响应结束
```

> 📌 **认知 6**：**"限制触发时"的行为和"限制本身"一样重要。**
>
> 常见错误做法是直接抛异常或静默丢弃 —— 前者让 run 崩掉，后者让模型困惑（"我调用了工具但什么都没有"）。这里的做法是**第四步**：明确告诉模型"到上限了，请你基于已有结果收尾"。**这是一条可执行的指令，而不是一个错误。**
>
> 另外注意第 2 步"同步 raw tool-call 元数据"和第 3 步"强制 finish_reason" —— 这两步是为了让**被改写后的消息在 provider 看来仍然合法**。剥离了 `tool_calls` 却不更新元数据，严格 provider 会拒绝下一个请求（这个坑第 3 讲讲过：`clone_ai_message_with_tool_calls`）。

---

## 5. 共享沙箱：子智能体不独占沙箱

第 5 讲讲沙箱租约时提过一句，这里展开。**每个被准入的子智能体 run 都携带**：

```
sandbox_lease_owner_id      （由 task 派生，稳定）
sandbox_command_scope_id    （匹配上面那个）
```

**目的**：

| 问题 | 机制 |
|---|---|
| 一个子智能体结束后，**兄弟还在跑** | 沙箱中间件把执行保留在 lead 线程的活跃 provider client 上；**最后一个持有者**才执行真正的 release |
| 回滚/fork 恢复的子进程复用父的活跃 client | 绑定一个**非释放型持有者**（fence 父清理、拥有自己的命令作用域，但**自己不请求 park**） |
| 父的 park 请求早于子 | **父的请求会等子** |
| 继承的 client 不见了 | 回退到正常的全新 acquire |

**在 AIO 上**，命令作用域让**每个子智能体有一个显式的持久 shell 会话** —— 于是：
- 独立作用域可以**并发**运行
- 同一个子智能体内**保持 shell 状态有序**

**两个清理保证**：
1. `asyncio.to_thread` 卸载的同步沙箱工具体会被 **shield 并排空**（跨重复取消），这样被取消的 worker **既不能重新准入一个已释放的持有者，也不能在子智能体终止后继续跑**
2. `SubagentExecutor` 在释放沙箱租约或通知 task 停止**之前**调用活跃的 LangGraph stream 清理；中间件做正常释放，executor 在 `finally` 里**幂等地重复一次**

> 📌 **认知 7**：**"共享资源 + 多个并发使用者"需要引用计数式的生命周期，而不是简单的 acquire/release。**
>
> 这里的核心是"**最后一个持有者才释放**"，而且区分了两种持有者：
> - **正常持有者**（可以请求 park，但要等其他持有者）
> - **非释放型持有者**（fence 别人、不被 park，也不自己请求 park）
>
> 第二种是关键 —— 回滚恢复的子进程**复用**了父的 client，如果它也去请求 park，就会把父正在用的沙箱关掉。**"我知道有这个资源，但我不负责它的生死"** 是一个明确且必要的状态。
---

## 6. ⭐ 三条护栏轴：为什么用"加性字段"而不是新枚举

子智能体可能**过早结束**，有三个**独立**的原因：

| 轴 | 机制 | 触发时行为 |
|---|---|---|
| **Turn 轴** | `max_turns` 数的是**轮次**，`recursion_limit` 数的是**超步** | 耗尽时 `agent.astream` 抛 `GraphRecursionError`，`_aexecute` **专门捕获它**（在通用 `except Exception` 之前） |
| **Token 轴** | `TokenBudgetMiddleware`，默认上限**与 `summarization.enabled` 耦合** | **不抛异常**：在硬停阈值剥离本轮 tool calls、强制 `finish_reason="stop"`，**让 run 自然完成并给出最终答案** |
| **Loop 轴** | `LoopDetectionMiddleware` 抓重复的相同工具调用集合 | 同样剥离 `tool_calls` 并强制最终答案，记录 `loop_capped` |

### 6.1 一个容易被忽略的换算陷阱

规格里有一段非常实用的发现：

> `max_turns` 数的是**轮次**，`recursion_limit` 数的是**超步** —— 每个图节点一个，而 `create_agent` 会**为每个中间件钩子编译一个节点** —— 所以 `turn_budget.py::resolve_recursion_limit` 会**按装配后链条的深度**缩放轮次预算。

**后果**（规格举的真实例子）：*"a verbatim hand-off bought `general-purpose` ~18 of its 150 turns"* —— 直接照搬一个固定值，150 轮里**只有 18 轮**真正可用。

> 📌 **认知 8**：**两个看起来同义的"预算"单位可能差一个数量级。** 轮次 vs 超步、token vs 字符、字节 vs 码点 —— 凡是跨越抽象层的计量单位，都要显式确认换算关系，并且**用测试钉住**（`test_subagent_turn_budget.py` 是对着**真实编译图**做的）。
>
> 这类 bug 的可怕之处是**不报错**：它只是让你的 150 轮变成 18 轮，你会以为"模型怎么这么快就停了"。

### 6.2 最关键的设计决策：加性字段而非新枚举

**为什么不用一个新的状态值（比如 `MAX_TURNS_REACHED`）？**

规格给了明确理由：

> 一个新的状态值会**破坏 v1 消费者**；一个可选字段会被老前端和账本读取器**忽略**，所以跨语言契约能保持**向后兼容**。

而且规格**如实记录了这个设计变过**：Phase 1 确实用了 `MAX_TURNS_REACHED` 枚举，Phase 2 按约定设计**把它换成了加性 `stop_reason` 字段**（`max_turns_reached` 状态值和 `SubagentStatus.MAX_TURNS_REACHED` 已经**删掉了**）。

**实现上的一个漂亮细节**：每个护栏在自己的 `run_id` 上暴露一个 `consume_stop_reason(run_id)`；executor 用 `hasattr` **鸭子类型**收集**所有**带这个方法的中间件，取第一个非 `None` 的原因：

> *"adding a future guard needs no executor change"* —— 加一个新护栏**不需要改 executor**。

> 📌 **认知 9**：**扩展协议时，"加一个可选字段"几乎总是优于"加一个枚举值"。**
>
> - 枚举值是**封闭集合**，加一个就要求所有消费者都更新
> - 可选字段是**开放集合**，老消费者直接忽略
>
> 而且这里的**鸭子类型自动发现**（`hasattr` + `consume_stop_reason`）比"在 executor 里维护一个护栏清单"好得多 —— **新护栏不需要碰 executor 代码**，这是开放-封闭原则的具体应用。

### 6.3 撞上限的结果要写进账本

规格提到：durable delegation ledger 会把 `stop_reason` 记到条目上，并**渲染出面向模型的指引**：

> "hit a guardrail cap with a partial result; reuse it, retry tighter, or raise the per-agent budget (`max_turns` / `token_budget`)"

即：**让 lead 明确知道"这是一个被截断的部分结果"，并给出三个具体选项**，而不是让它误以为这是一次干净的完成。

> 📌 **认知 10**：**"部分结果"必须被标记为部分结果，并且给出下一步选项。** 否则 lead 会拿着一个不完整的答案当成完整的用 —— 这是一种**静默的正确性降级**。

---

## 7. 验收清单：把"完成"变成可判定的

`acceptance_checks.py`（**1637 行** —— 比 executor 还复杂）实现了 RFC #4651 的第 4 层。

### 7.1 怎么用

lead 调 `task` 时可以带 `acceptance_criteria`，用三种**可判定叶子**形式：

```
file:<path> exists | non-empty
file_written:<path>
tests_passed:<command>
```

### 7.2 三层防御的架构

规格把整个验证体系分成三层：

```
Layer 1  报告契约（report_contract.py）：要求子智能体【引用工具回执 rN】和【可验证句柄】
Layer 2  确定性叶子检查（acceptance_checks.py）：【在代码里】检查可判定的条件
Layer 3  （未来）LLM 判官 / 重新执行
```

**Layer 2 的自我边界声明**（非常重要）：

> 已知的接受边界（由 `TestKnownBoundaries` 钉住 —— **有意识的，不要重新提出**）：裸的判据可执行文件信任 PATH/文件系统拼写；相对判据目标在 wrapper 的 cwd 里解析；**runner 语义是被信任的**（一个吞掉失败的 Makefile、一个失败却退出 0 的 runner）—— **Layer 2 只是执行证据，主张的正确性属于 PR5 判官**；证据是有界的（500 字符命令、1000 字符尾部），**截断降级为 UNVERIFIED 而不是继续证明**。

> 📌 **认知 11**：**自动验证系统的关键是"知道它证明了什么、没证明什么"，并且把这个边界写下来、用测试钉住。**
>
> 注意最后一句：**"截断降级为 UNVERIFIED 而不是继续证明"**。当证据不完整时，正确的结果是"无法判定"，**不是**"基于已有片段判定为通过"。这个方向性选择（宁可说不知道，也不给假阳性）和 `fail closed` 是同一类思路。

### 7.3 这段代码里能学到的工程手法（挑三个）

`acceptance_checks.py` 有 1637 行，其中大量篇幅在处理**"怎样才算真的证明了"**。三个值得学的：

**① 用"最严格的解释"处理歧义**

对 `tests_passed:<command>` 的匹配，规格列了极长的降级规则，核心思路是：**任何无法证明"就是这条命令跑的"的情况，一律降级为 UNVERIFIED**。例如：

- 命令里出现运行时展开（`$VAR`/`$( )`/反引号）→ 不可证明
- 环境变量赋值前缀不完全一致 → 降级
- 重复的环境变量名顺序不同（`CI=0 CI=1` vs `CI=1 CI=0`，last-wins 语义相反）→ 降级
- 判据写 `cd missing && pytest x` 但实际执行成 `cd missing; pytest x` → **预期是 `&&` 却执行成 `;`**，让失败的前置步骤被绕过 → 降级
- 但**反方向**（判据写 `;` 实际执行 `&&` 且有记录的成功）**通过** —— 因为那是**更严格**的方向

**② "静默才算归属"**

`tests_passed` 的**摘要形状只在该输出可归属于匹配段时**才评估 —— 而"归属"要求**之前的每一段都可证明是静默的**。规格列了哪些不算静默：

> `pushd`/`umask`/`ulimit`、任何 `export`/`unset`（包括无效标识符 —— 它的 bash 错误文本是子智能体选的）、任何 `source`/`.`（它的 `*/bin/activate` 路径形状**说明不了**那个脚本会打印什么）都不算。

甚至有一个精妙的 `CDPATH` 陷阱：`cd` 会因为 `CDPATH` 打印子智能体选择的解析路径，而**通过形状能作为子串匹配上** —— 所以带摘要形状或运行时展开的 `cd` 参数**不算静默**。

**③ 明确列出"接受的局限"**

规格最后列了一批 `TestKnownBoundaries`：裸判据可执行文件信任 PATH 拼写、相对目标在 wrapper cwd 解析、runner 语义被信任。

> 📌 **认知 12**：**在一个"做判定"的系统里，"我们接受哪些局限"清单和"我们实现哪些检查"同等重要。** 它把"有意识的取舍"和"漏掉的 bug"区分开 —— 前者写在测试里防止被后人"修复"成更宽松的行为，后者才需要修。
>
> 这也回应了第 6 讲那条"纵深防御不是信任边界"：**一个检查系统必须能说清自己的边界在哪。**

---

## 8. 报告契约：让回执真正有用

`report_contract.py`（135 行）解决一个很实际的问题：**如果子智能体随便写一段话，lead 怎么判断它真的干了活？**

它把一段契约**追加到每个子智能体的 SystemMessage**（内置和自定义一视同仁）：

```
- 行动主张必须带 [rN tool_name] 引用（来自工具回执账本）
- 交付物必须给可验证句柄（绝对路径、URL、ID、HTTP 状态码）
- 失败必须显式报告
```

**一个非常讲究的安全细节**：lead 传的 `acceptance_criteria` 是**不可信输入**（可能含注入），所以：

| 内容 | 放在哪 | 为什么 |
|---|---|---|
| 判据文本 | 任务 `HumanMessage`（不可信通道，被 `InputSanitizationMiddleware` 转义和边界框定） | 它来自模型，是**数据** |
| **指针**（`build_acceptance_criteria_system_note(...)`，只说明"列表在哪、谁有权") | 子智能体 `SystemMessage` | 框架自有信息 |

规格写得很直白：

> 子智能体的 `SystemMessage` **从不携带判据文本**；它只拿到框架自有的指针，这样**判据里的自然语言注入无法获得高于框架指令的 system 通道优先级**。

> 📌 **认知 13**：**这是"prompt 注入防御"最本质的一条：区分"谁的内容"和"发到哪个通道"。**
>
> 用户/模型提供的内容，**即使被转义**，也不能放进 system 通道 —— 因为转义能防"标签伪造"，**防不住自然语言说服**（第 2 讲 `prompt trust` 那条讲的就是这个）。正确做法是：**不可信内容走 data 通道，system 通道只放框架自有的元信息。**
---

## 9. ⭐ `/goal`：一个必须有刹车的自驱动循环

`runtime/goal.py`（481 行）。用户用 `/goal <完成条件>` 给 thread 绑定一个目标，系统会在每轮结束后**自动判断是否达成**，未达成则**注入一次隐藏的继续指令**。

**这本质上是一个自驱动循环** —— 而自驱动循环最危险的就是**停不下来**（烧钱、无限循环）。所以本节的看点全在**刹车**上。

### 9.1 有界的常量（第一层刹车）

```
DEFAULT_MAX_GOAL_CONTINUATIONS = 8          ← 继续次数硬上限
DEFAULT_MAX_NO_PROGRESS_CONTINUATIONS = 2   ← 无进展熔断阈值
MAX_GOAL_OBJECTIVE_CHARS = 4000             ← 目标文本上限
MAX_GOAL_REASON_CHARS = 1000                ← 理由文本上限
MAX_GOAL_EVIDENCE_CHARS = 1000              ← 证据文本上限
MAX_GOAL_CONVERSATION_CHARS = 12000         ← 送给评估器的对话上限
MAX_GOAL_CONVERSATION_MESSAGES = 30         ← 条数上限
```

**注意最后两个**：送给评估模型的对话是**双重有界**的（条数 + 字符）。这防止一个超长 thread 让每次评估都烧掉大量 token。

> 📌 **认知 14**：**任何"自动重复"的机制都必须有至少三个界：总次数、单次输入大小、以及一个"没进展就停"的条件。** 只有总数限制是不够的 —— 8 次空转和 8 次有效推进，成本一样但价值完全不同。

### 9.2 第二层刹车：注入 continuation 的多条件合取

规格（第 1 讲的 gateway AGENTS.md）里列了**必须同时满足**的条件：

```
1. 评估结果是 goal_not_met_yet（而不是其他 blocker 类型）
2. 最近一轮助手回复【已被持久化 checkpoint】
3. 评估期间 thread【没有变化】
4. run 没有中止
5. run 没有撞上 token 预算硬停（stop_reason == "token_capped"）
6. 本轮没有以未回答的 Human Input Card 结束
7. 无进展熔断器没有触发
```

**为什么是合取而不是析取？** 因为**每一次 continuation 都是一次真实的 LLM 调用（花钱）**，而且它会**修改用户看到的对话**。所以条件是"所有这些都成立我才继续"，而不是"任一成立就继续"。

**评估器必须返回带类型的 blocker**：

```
missing_evidence / needs_user_input / run_failed / external_wait / goal_not_met_yet
```

只有 `goal_not_met_yet` 才触发继续。**其他四种都是"我停下来是有理由的"** —— 例如 `needs_user_input` 表示"需要人来回答"，继续下去只会空转。

> 📌 **认知 15**：**"让我继续"必须是一个需要论证的结论，而不是默认。**
>
> 这里的类型化 blocker 是一个很好的模式：**不是让模型回答"完成了吗"（是/否），而是回答"为什么没完成"（五选一）。** 后者能区分"还差一点我再试试"和"没人在回答我没法继续"，而前者会把这两种情况混成一个"否"。

### 9.3 第三层刹车：熔断器的 key 必须是稳定信号（最精彩的一处）

规格里有一句设计说明，我认为是**整个课程里最重要的教训之一**：

> 无进展熔断器**基于最新可见的助手证据**（**不是**评估器的自由文本理由 —— **一个 LLM 每轮都会改写措辞**），所以两次连续的、没有新增可见助手输出的 continuation 会在 2 次尝试后停止循环。

**说清楚这个坑：**

```
错误做法：用 evaluator 返回的 reason 文本做"是否重复"的判断
  · 第 1 轮 evaluator 说："实现尚未完成，缺少测试"
  · 第 2 轮 evaluator 说："目前实现还不完整，测试缺失"
  · 两句话【语义相同但文本不同】-> 熔断器判定"有进展"，继续
  · 循环停不下来

正确做法：用【可见助手输出的签名】判断
  · 第 1 轮结束时助手输出了 X
  · 第 2 轮结束时助手输出了 X（没变）
  · 签名相同 -> 判定无进展 -> 熔断
```

代码里的落点很清楚：`latest_visible_assistant_signature(messages)`、`visible_conversation_signature(messages)`、`compute_goal_progress_key(evaluation, *, evidence_signature="")`、`compute_no_progress_count(...)`。

> 📌 **认知 16**：**任何"检测是否重复/无进展"的机制，判据必须是【确定性且稳定的信号】，绝不能是 LLM 生成的自由文本。**
>
> 这条可以推广到所有"让 LLM 参与控制流"的场景：
> - 用它**判断**（是/否、五选一的类型）→ 可以
> - 用它**生成用于比较的 key** → **绝对不行**
>
> 因为 LLM 的输出天然带措辞随机性，用它做 key 会让所有基于"相同/不同"的机制失效 —— **而且失效方向是"永远认为有变化"，也就是永远不熔断。**

### 9.4 优先级：用户的手动输入高于排队的 continuation

规格明确：*"`/goal clear` 以及任何用户手动输入的新内容，优先级都高于排队中的 continuation。"*

> 📌 **认知 17**：**人永远优先于自动化。** 一个排队的自动动作，在用户已经输入新内容之后，必须让路 —— 否则用户会看到系统"无视"他刚说的话，继续执行旧计划。

### 9.5 评估器的运行位置

一个实现细节：**评估器在 graph root 的 tracing scope 已经关闭之后运行**，所以它必须**自己附加模型级 tracing callbacks**，并直接把 Langfuse trace metadata 注入 `ainvoke` 调用。

**这是一个"通用模式"**：任何在"正常请求生命周期之外"运行的 LLM 调用（评估器、一次性 LLM、记忆更新器），都必须**自己处理可观测性**，因为没人替它做了。

> 📌 **认知 18**：**"脱离主流程的调用"要自己承担横切关注点。** 主流程里的中间件/tracing/重试都是靠框架挂上去的；一旦你跳出去（后台线程、独立循环、评估器），这些**全部失效**，必须显式重建。第 3 讲那个"用量报告必须回到父循环"、这一节的"评估器自己挂 tracing"，都是同一个坑的不同表现。

---

## 10. 自检问题

1. 为什么说"委派不是默认行为"？成本侧列了哪五项？哪些是**硬否决**、哪些只是成本？
2. 当并发上限为 1 时，提示词为什么要**移除并行指引**？
3. 自定义 agent 的 `allowed_subagents` 为什么要**快照进 run 元数据**，而不是执行时重新读配置？
4. 子智能体为什么用 `checkpointer=False`？
5. 隔离事件循环边界上，为什么要**复制 callback 但只移除带 `deerflow_loop_bound` 标记的 handler`？全带和全不带分别会怎样？
6. 清理任务为什么必须钉在**子循环**上？用量报告为什么必须回到**父循环**？各举一个失败后果。
7. 为什么 checkpoint 坐标键要被**故意省略**？显式传父 `thread_id` 会发生什么？
8. 并发上限和总量上限分别防的是什么？"一波一波地跑"能被哪个挡住？
9. 上限耗尽时的四步处理里，为什么要有"追加可见提示"这一步？去掉会怎样？
10. `max_turns` 和 `recursion_limit` 的差别是什么？为什么照搬一个固定值会让 150 轮变成 18 轮？
11. 为什么护栏结果用**加性字段**而不是新枚举？鸭子类型收集（`hasattr` + `consume_stop_reason`）比维护清单好在哪？
12. 验收清单里的"截断降级为 UNVERIFIED"体现了什么方向性选择？
13. 为什么判据文本放 `HumanMessage` 而 system 通道只放指针？转义为什么不够？
14. `/goal` 的三层刹车分别是什么？
15. 为什么无进展熔断器**不能**用评估器的理由文本做判据？用它会朝哪个方向失效？
16. 为什么 `needs_user_input` 这类 blocker 不触发继续？把它也当成"未完成就继续"会怎样？

---

## 11. 动手练习（1 小时）

### 练习 1：看三个护栏的实现位置（20 分钟）

```powershell
cd D:\self\deer-flow

# 三条轴各自的 consume_stop_reason
Select-String -Path backend\packages\harness\deerflow\**\*.py -Pattern "def consume_stop_reason" |
  ForEach-Object { $_.Path.Replace((Get-Location).Path + '\','') + " : " + $_.LineNumber }

# executor 怎么用鸭子类型收集它们
Select-String -Path backend\packages\harness\deerflow\subagents\executor.py -Pattern "consume_stop_reason|hasattr" -Context 1,2
```

**目标**：确认"加一个新护栏不需要改 executor"这个论断。

### 练习 2：读 25 行的 goal_state（15 分钟）

`agents/goal_state.py` 只有 **25 行**。读完回答：

> 目标状态为什么值得单独一个文件？它和图状态（ThreadState）是什么关系？

### 练习 3（进阶）：设计一个"带刹车"的自动循环（25 分钟）

假设你要做一个"自动重试直到测试通过"的功能。请设计三层刹车：

1. **总次数上限**应该设多少？依据是什么？
2. **"没进展"**怎么判定？注意：**不能用 LLM 的输出文本做判据** —— 那你会用什么确定性信号？
3. 有哪些情况应该**立即停止而不是重试**（对应这里的 `needs_user_input`/`external_wait`）？

然后对照第 9.2 节那七条合取条件，看你的设计漏了哪些。

---

## 12. 下一讲预告

**第 11 讲 · 持久化与数据库**：`persistence/`（87 文件、11,196 行）为什么要同时支持 file 和 sql 两种后端、迁移怎么管理、以及 `RunStore` 的租约与 thread operation reservation 怎么保证并发安全。
