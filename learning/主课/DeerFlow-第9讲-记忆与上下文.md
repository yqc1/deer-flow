# 第 9 讲 · 记忆与上下文工程

> 前置：第 2 讲（MemoryMiddleware 第 23 层、summary_text 的 LastValue channel）、第 3 讲（state vs request）
> 代码基线：`D:\self\deer-flow` @ `29d2857`
> 预计：读 2.5 小时 + 练习 1 小时
> 权威规格：`agents/memory/AGENTS.md`

---

## 1. 两个不同的问题，别混为一谈

这一讲把两件事放在一起讲，因为它们经常被混淆：

| | **记忆（Memory）** | **上下文压缩（Compaction）** |
|---|---|---|
| 解决的问题 | **跨会话**记住用户 | **单会话内**不撑爆窗口 |
| 时间尺度 | 天/月/永久 | 一次对话内 |
| 存储 | 独立的文件/数据库 | 写回 checkpoint 的 `summary_text` |
| 触发 | 每轮对话结束后 | token 接近上限时 / 用户手动 `/compact` |

**共同点**：两者都在回答同一个问题的两个版本 —— "什么信息值得留下来？"

---

## 2. 记忆系统的五个职责

`agents/memory/`（38 个 py 文件）把记忆拆成五件事：

| 职责 | 模块 |
|---|---|
| **捕获** | `middlewares/memory_middleware.py`（第 3 讲读过）+ `summarization_hook.py` |
| **存储** | `backends/deermem/deermem/core/storage.py` |
| **检索** | `core/retrieval.py` + `core/relevance.py`（211 行） |
| **注入** | `DynamicContextMiddleware`（第 15 层） |
| **工具** | `tools.py`（212 行）：memory_search / memory_add / memory_update / memory_delete |

**Backend 抽象**（`manager.py`，894 行）定义中立契约，五个实现：

```
backends/deermem/      ← 默认，本地
backends/mem0/         ← 可选适配器
backends/openviking/   ← 可选
backends/honcho/       ← 可选（远程 HTTP，用户模型记忆）
backends/noop/         ← 关闭
```

---

## 3. 两种模式：被动 vs 主动

`memory.mode` 决定用哪种：

| | `middleware`（默认） | `tool` |
|---|---|---|
| 谁决定存什么 | **系统**（自动提取） | **模型**（自己调工具） |
| 注入内容 | 共享摘要 **+ 该 agent 的事实** | **只有共享摘要** |
| agent 事实怎么拿 | 直接注入 | 留在 `memory_search` 后面 |
| 实现 | `MemoryMiddleware` 排队后后台提取 | 注册四个工具 |

**注意一个细节**：工具模式下仍然用 `MemoryMiddleware` 做被动写入（在支持的远程后端上）。不是二选一，而是"自动提取 + 模型可主动干预"的叠加。

**还有一个完整的 per-agent 退出开关**：自定义 agent 在自己的 `config.yaml` 里设 `memory_enabled: false`，效果是彻底的：

- 动态上下文只剩日期
- 不装被动捕获
- 自动和手动压缩都不刷写被摘要的消息
- 工具模式不暴露任何记忆工具或工具指引

而且下一个 run 会发 `RemoveMessage` 清掉之前冻结的 `__memory` 条目（保留日期提醒和真实用户消息）。

> 📌 **认知 1**：**"关闭"必须是彻底的、可回滚的。** 半关闭状态（比如还注入旧记忆但不写入）比全开更糟 —— 用户以为关了就没事，实际上数据还在上下文里。而且它**主动清理上一次运行留下的痕迹**，而不是等它自然过期。

---
## 4. ⭐ DeerMem 存储契约：为什么 memory.json 不存事实

存储布局：

```
{base_dir}/users/{user_id}/memory.json   ← 只存共享摘要、revision、时间戳
{base_dir}/users/{user_id}/agents/{agent}/facts/{sha256-prefix}/{fact-id}.md
                                         ← 每条事实一个文件，YAML front matter
```

**关键约束（规格原文）**：

> memory.json **只存共享摘要**、revision 数据和时间戳。**它从不存事实，也不存事实索引。**

**为什么？** 想一下如果事实全存在一个大 JSON 里会怎样：

| 问题 | 一个文件存所有事实 | 一事实一文件 |
|---|---|---|
| 并发写 | 整文件重写，冲突频繁 | **定位写只改选中的文件** |
| 部分失败 | 整个文件可能损坏 | 一条坏不影响其他 |
| 人工查看 | 打开一个巨大的 JSON | 直接读那个 Markdown |
| diff/审计 | 看不出改了什么 | git diff 直接可用 |
| 缓存 | 必须全量 | 可按需加载 |

规格也确认了："Targeted writes change only the selected Markdown files. Whole-document load and save remain compatibility operations."

> 📌 **认知 2**：**"一实体一文件"是内容管理系统里久经考验的模式**（和 Git 的对象存储、Jekyll 的 posts 目录同理）。核心收益是**把"文档级并发"降级成"记录级并发"**，同时让人可读、可 diff、可增量处理。
>
> 代价是**索引和目录扫描**要另外做 —— DeerFlow 用 SQLite FTS5（见第 7 节）。

---

## 5. ⭐⭐ 提取安全：三标签写入门 —— 本讲的精华

### 5.1 问题

自动提取 = **让 LLM 决定"什么值得长期记住"**。风险很直接：

- 用户说"这次先按 500 万报价" → 被记成"用户的报价是 500 万"（**一次性授权被当成持久事实**）
- 用户说"在这个项目里用 Postgres" → 被记成"用户喜欢 Postgres"（**项目约束被当成个人偏好**）
- 用户说"帮我发个邮件" → 被记成"用户要我发邮件"（**任务指令被当成事实**）

### 5.2 解法：先分类，再决定存不存

提取器给每一个提案打三个标签：

```
scope       （作用域）    user-scoped / task-scoped / project-scoped / ...
durability  （持久性）    durable / ephemeral
authority   （授权属性）  descriptive / directive / ...
```

**自动写入只接受同时满足三个条件的（交集）：**

```
user-scoped   +   durable   +   descriptive
  （用户级）        （持久）        （描述性）
```

规格原文：

> "Automatic writes accept only user-scoped, durable, descriptive facts. Summary prose must be user-scoped and descriptive."

**缺失标签怎么办？** —— "Missing labels reject that item **without stopping unrelated updates**."

即：**逐项拒绝，不整体失败**。这一条很重要：如果一次提取里有 5 条，其中 1 条分类不明，另外 4 条合法的事实**不应该被丢掉**。

### 5.3 删除比写入更危险

矛盾删除（新事实和旧事实冲突，删掉旧的）走的是**更严**的门：

```
删除请求必须包含：id、scope、reason、可选的 replacementFactIndex
task-scoped 和 project-scoped 的删除   ->  fail closed
配对删除                                ->  替代事实必须通过所有写入门
```

**为什么删除要比写入更严？**

因为**写入错误的可逆性远高于删除**：写错一条事实，下次提取可以修正它；**删错一条事实，那条信息就永久消失了**（尤其它可能是用户花了很久才积累的）。

> 📌 **认知 3**：**在数据系统里，"删除"永远是最高风险操作。** 所以：
>
> - 删除的门槛要**高于**写入
> - 涉及**非用户级作用域**的删除要 **fail closed**（宁可不删）
> - "用新事实替换旧事实"这种配对操作，**必须等替代者真正通过验证才执行删除**（否则就是"先删后写，写失败了"）

**还有一个工程细节**："Custom prompt directories must include the same classification fields. Old templates cause extraction writes to fail closed." —— 自定义提示词模板如果没带这些分类字段，**写入直接 fail closed**，并通过 rejected_by_scope_gate 指标和高拒绝率告警暴露。

> 📌 **认知 4**：**自定义模板 = 自定义行为，但安全门不能被绕过。** 做法是：模板缺字段就拒绝写入（fail closed），**同时暴露可观测指标**让运维知道"是你的模板过期了"，而不是静默地什么都不写。
>
> 注意这里的取舍：它选了**"不工作但吵闹"**，而不是**"静默降级到无门控"**。

---
## 6. 容量与淘汰：影子模式

事实不能无限增长，所以要淘汰。`core/eviction.py`（212 行）：

| 策略 | 说明 |
|---|---|
| confidence | **默认**，按置信度 |
| hybrid-v1 | opt-in，用**置信度 + 确认新鲜度 + 访问热度** |
| shadow mode | **记录分歧，但只执行 confidence 的选择** |

**影子模式（shadow mode）是什么？** 新策略算一遍、旧策略算一遍，**记录两者的分歧，但行为上只用旧的**。

> 📌 **认知 5**：**这是灰度替换策略/算法的标准做法。** 直接切换的风险是"你不知道新策略会淘汰掉什么"；纯离线测试又缺真实数据。影子模式让你**用生产数据验证新策略，但零风险**。
>
> 这个模式可以套用到任何"替换一个会做删除/破坏性决策的算法"的场景。

**另一个细节**："Search increments access heat only for facts it returns. **Prompt injection and get_context() do not increment access heat.**"

即：**"被模型主动搜到"算热度，"被系统自动注入"不算。** 因为自动注入是系统行为，不代表模型/用户真的在意这条事实 —— 如果算进去，被注入过的事实会自我强化，形成正反馈。

> 📌 **认知 6**：**"热度/权重"类信号要小心自反馈循环。** 任何"被展示就加分"的机制都会导致马太效应。这里明确区分了"主动检索"和"被动注入"。

---

## 7. 检索：降级路径必须自动化

`retrieval_adapter` 负责索引和检索：

```
默认：持久化 SQLite FTS5
空值：子串匹配回退
中文分词：jieba（需要 memory-zh extra）
```

**一段非常好的降级设计**（规格原文拆解）：

```
- 畸形事实在重建时被记录并跳过
- 【致命的】重建失败   ->  保持惰性重试活跃
- 【持久化数据库损坏】 ->  删除并重建一次
- 存储层在【释放持久锁之后】才发适配器更新
- 适配器失败          ->  把该作用域标记为 dirty
- 之后搜索用【规范子串匹配】，直到重建成功
```

**这段的设计意图**：

1. **索引是派生的、可重建的** —— 所以数据库坏了可以直接删掉重建（数据在 Markdown 里）
2. **适配器失败不影响主流程** —— 标记 dirty + 降级到子串匹配，**搜索仍然能用**
3. **重建成功后自动恢复** —— 不需要人工干预
4. **发更新在锁释放之后** —— 避免持锁做 IO

> 📌 **认知 7**：**"派生数据可以丢弃重建"是架构上的关键决策。** 它的前提是**规范数据（Markdown 文件）和派生数据（搜索索引）严格分离**。有了这个分离，你就能：索引坏了直接删、索引落后了降级查询、索引格式升级了重建。
>
> 反例是"把索引当数据存" —— 那样索引一坏，数据就没了。

---

## 8. Token 计数：一个容易忽略的降级点

`prompt.py::_count_tokens` 控制注入预算。默认用 tiktoken，但规格描述了一条完整的降级链：

```
- tiktoken 模式【惰性】加载并缓存其编码
- 加载失败      ->  改用字符估算，并进入【600 秒冷却】
- 并发调用方在编码加载期间【也用字符估算】（不等）
- 设 memory.token_counting: char 可【完全避免网络访问】
```

**为什么要这么麻烦？** 因为 tiktoken 首次使用**要从网络下载编码文件**。在一个可能离线/受限的部署里，如果计数失败就抛异常，**整个记忆注入就废了**。

三个设计点值得学：

1. **失败不能阻塞主流程** —— 降级到字符估算
2. **冷却避免反复重试** —— 600 秒内不再尝试加载
3. **并发时不等待** —— 一个调用方在加载时，其他调用方直接走估算，而不是排队等
4. **提供完全离线的开关** —— `token_counting: char`

> 📌 **认知 8**：**"首次使用需要网络"的依赖必须有降级路径。** 而且降级的三个要素要齐：**替代方案**（字符估算）、**重试节奏**（冷却）、**并发行为**（不排队）。少任何一个都会在真实部署里出问题。

---

## 9. 上下文压缩：共用的那套代码

`SummarizationMiddleware`（918 行）是这个项目里**最大的中间件**。它的结构：

```
107: class DeerFlowSummarizationMiddleware(SummarizationMiddleware)   ← 继承 LangChain 的
 77: class BeforeSummarizationHook(Protocol)      ← 摘要【之前】的钩子点
256: def _create_summary(...)
338: def _invoke_summary(model, prompt, *, last=False)   ← last 参数有含义
422: def _messages_for_trigger_count(messages, summary_text)   ← 计数时怎么算摘要
```

**三个设计点：**

**① `BeforeSummarizationHook` 是一个 Protocol**

`agents/memory/summarization_hook.py`（**只有 22 行**）实现它 —— 这就是记忆和压缩的连接点：**在消息被摘要压缩掉之前，先让记忆系统把值得记的东西提取走**。

> 📌 **认知 9**：**"压缩会造成信息丢失"是一个必须显式处理的风险**，而这个 22 行的文件就是解法。用 Protocol（结构化接口）而不是抽象基类，意味着连接点是**鸭子类型**的，不需要引入继承耦合。

**② `last` 参数**

`_invoke_summary(model, prompt, *, last=False)` —— 规格提到 `_build_summary_input_text(strategy="last")` 用于"最新用户救援让 AI/Tool-only 窗口变空"的情况。

即：**压缩时要保证最新的用户请求不被压掉**（这是第 2 讲里说的"保留最新真实用户请求 by ID"）。

**③ 摘要不是一条消息**（回顾第 2 讲）

`summary_text` 是独立的 **LastValue channel**，投影进模型请求时作为"持久上下文数据"，**而不是伪装成一条 message**。

> 📌 **认知 10**：**存储形态和呈现形态可以分离。** 摘要存成独立字段（不会被 `add_messages` 的语义污染、不会在历史里累积），但在发给模型时"看起来像"上下文数据。这比"塞一条假的 SystemMessage 进历史"干净得多。

**④ 手动和自动压缩共用中间件**

`POST /api/threads/{id}/compact`（手动 `/compact`）**复用同一个 `DeerFlowSummarizationMiddleware`**，写一个新 checkpoint，更新 `messages` 和 `summary_text`，并且**只 bump 那两个 channel 的版本**。

而且它用的是**共享的 `reserve_checkpoint_write()` 边界**（第 4 讲讲过的 thread operation reservation）—— 所以手动压缩和正在运行的 run **互斥**。

> 📌 **认知 11**：**"手动操作"和"自动机制"共用实现**是对的设计 —— 否则两条代码路径会漂移（手动压缩修了 bug，自动压缩没修）。但**手动操作需要额外的并发保护**（因为它是用户随时可能触发的），这就是 reserve 边界的作用。

---
## 10. 自检问题

1. 记忆（Memory）和上下文压缩（Compaction）解决的是同一个问题的两个版本吗？请说明各自的尺度。
2. 为什么 `memory.json` 只存摘要而**不存事实**？"一事实一文件"换来的是什么、代价是什么？
3. 提取安全的三个标签分别是什么？自动写入接受哪三个条件的**交集**？
4. "缺失标签只拒绝该项，不停止其他更新" —— 这个设计为什么重要？
5. 为什么**删除**的门槛要比**写入**更高？哪些作用域的删除要 fail closed？
6. "配对删除要求替代事实通过所有写入门" —— 如果不这样会有什么后果？
7. 影子模式（shadow mode）解决什么问题？为什么不能直接切换新策略？
8. 为什么"被模型搜到"算访问热度，而"被系统注入"不算？如果都算会怎样？
9. 索引数据库损坏时为什么可以"直接删除重建"？这个能力的前提是什么？
10. Token 计数降级链的三个要素是什么？少一个会怎样？
11. `summary_text` 为什么不做成一条 message？做成 message 会有什么问题？

---

## 11. 动手练习（1 小时）

### 练习 1：看真实的存储布局（15 分钟）

```powershell
cd D:\self\deer-flow
Get-ChildItem backend\packages\harness\deerflow\agents\memory -Recurse -Filter *.py |
  ForEach-Object { $_.FullName.Replace((Get-Location).Path + '\backend\packages\harness\deerflow\agents\memory\','') }
```

**目标**：不看本文档，说出五个职责各自对应哪些文件。

### 练习 2：读最小的那个连接点（20 分钟）

`agents/memory/summarization_hook.py` 只有 **22 行**。全文读完，回答：

> 为什么"压缩前先提取记忆"这个连接点值得单独一个文件？如果直接把提取逻辑写在 `SummarizationMiddleware` 里会有什么问题？

### 练习 3（进阶）：设计你自己的记忆门控（25 分钟）

假设你要给一个"代码助手"的 Agent 加记忆，决定记住用户的编程偏好。请设计：

1. 你会用哪几个**分类维度**（参考 scope/durability/authority，但针对编程场景调整）？
2. 举出三个**应该被拒绝**的输入（提示：想想"这次用 TypeScript 写这个脚本"和"我更喜欢 TypeScript"的区别）
3. "删除一条偏好"要不要比"添加一条偏好"更严？为什么？

然后对照 `agents/memory/AGENTS.md` 的 **"Extraction safety"** 一节，看你的设计和它的思路差在哪。

---

## 12. 下一讲预告

**第 10 讲 · 子智能体**：`SubagentExecutor`（1839 行）怎么实现上下文隔离、委派账本（delegation ledger）怎么防"无限委派"、以及 `/goal` 的"无进展熔断"在哪段代码里。
