# 第 4 讲 · 状态、checkpoint 与可恢复执行

> 前置：第 2 讲（ThreadState 与 reducer）、第 3 讲（state vs request）
> 代码基线：`D:\self\deer-flow` @ `29d2857`
> 预计：读 3 小时 + 练习 1.5 小时
> **这是全套课程里最难的一讲。** 建议分两次读完。

---

## 1. 先问一个问题：为什么"存状态"会变成这么复杂的系统？

直觉上，LangGraph 的 checkpointer 就是"每一步存一次状态"。但 DeerFlow 在这个基础之上堆了一整套机制：

```
runtime/checkpoint_mode.py          106 行   ← 模式冻结与兼容闸门
runtime/checkpoint_state.py         175 行   ← 唯一访问收敛点
runtime/checkpointer/async_provider.py 193 行 ← langgraph.json 里的构造器
runtime/checkpointer/cached_saver.py   266 行 ← 历史缓存包装
runtime/context_compaction.py       193 行   ← 压缩（本讲的参考消费者）
checkpoint_patches.py               158 行   ← 对上游 LangGraph 的补丁
app/gateway/checkpoint_lineage.py   138 行
app/gateway/checkpoint_retention.py 460 行
```

**因为要同时满足四个互相冲突的约束：**

| 约束 | 要求 | 与其他的冲突点 |
|---|---|---|
| **省空间** | 长线程不能 O(N²) 增长 | 与"随时可恢复"冲突 |
| **可恢复** | 任意历史点都能重放 | 与"增量存储"冲突 |
| **可回滚** | 取消运行要能还原 | 与"只追加"冲突 |
| **可迁移** | 老数据不能废 | 与"改格式"冲突 |

理解这一讲的关键，就是看这四个约束怎么互相拉扯、以及每个设计决策是在向谁妥协。

---

## 2. 两种模式：`full` 和 `delta`

配置项：`config.yaml` → `checkpoint_channel_mode`，**默认 `full`**。

| | `full` | `delta` |
|---|---|---|
| 每个 checkpoint 存什么 | 完整的 messages 列表 | **sentinel + 每步的增量写入** |
| 存储增长 | **O(N²)**（N 个 checkpoint × 平均 N 条消息） | **O(N)** |
| 底层机制 | 常规 channel | LangGraph 1.2 的 `DeltaChannel` |
| 能否 fork | ✅ 能 | ❌ **不能**（见第 6 节） |
| 迁移方向 | ← 可以从 delta 回到 full（需先物化/转换） | ← full 可以平滑升级到 delta |

**一个反直觉的设计**：所有 saver 后端（memory / sqlite / postgres）**同一份代码同时支持两种模式**。因为——

> 语义在**编译图的 channel table** 里，不在 saver 里。

也就是说：决定"存全量还是存增量"的不是存储层，而是**图怎么编译的**。这解释了后面所有的复杂性来源。

---

## 3. 冻结机制：为什么改配置必须重启

这是本项目里**唯一一个显式声明"改配置必须重启"**的地方（其他配置大多热重载）。

```python
# runtime/checkpoint_mode.py
34: def frozen_checkpoint_channel_mode() -> CheckpointChannelMode | None
39: def freeze_checkpoint_channel_mode(mode) -> CheckpointChannelMode
48: def frozen_checkpoint_snapshot_frequency() -> int | None
53: def freeze_checkpoint_snapshot_frequency(snapshot_frequency: int) -> int
```

**冻结发生在编译图之前**：`make_lead_agent` 和嵌入的 `DeerFlowClient` 都会先冻结模式，再用**模式匹配的 schema** 编译图（`agents/thread_state.py::get_thread_state_schema`）。

同一进程里再出现**不同的模式或不同的 snapshot_frequency** → 抛 `CheckpointModeReconfigurationError`。

**为什么必须这样？**

因为模式决定了图的 channel table，而 channel table 是**编译期**固化的。一个进程里如果有两张用不同模式编译的图指向同一个 checkpoint 数据库，读出来的东西就没法解释。

配置项：`database.checkpoint_delta.snapshot_frequency`（默认 **10**）—— DeltaChannel 每多少步打一次全量快照。它**和模式一起冻结**，且"必须在使用同一个 checkpoint 数据库的所有进程间一致"。注意它的元数据**故意不写进 checkpoint**，所以模式兼容标记和迁移语义不受它影响。

> 📌 **认知 1**：这是"**用重启换取可解释性**"的典型取舍。当某个配置会影响**数据结构**而不是**行为参数**时，热重载就是危险的。

---

## 4. 兼容性是不对称的，而且是 fail-closed

`delta` 模式写的每个 checkpoint 都带元数据标记：
`deerflow_checkpoint_channel_mode: "delta"`（由 `inject_checkpoint_mode` 注入）。**没有标记 = full**，所以这个特性上线前的老 checkpoint 不需要迁移。

| 读取方向 | 结果 |
|---|---|
| **delta 进程读 full checkpoint** | ✅ **允许**（老 full checkpoint 会给 delta channel 播种）→ 这是平滑升级路径 |
| **full 进程读 delta checkpoint** | ❌ **拒绝**，抛 `CheckpointModeMismatchError` |

**HTTP 映射**：`CheckpointModeMismatchError` → **409**；`CheckpointModeReconfigurationError` → **503**。

**为什么必须 fail-closed？** 源码注释给了理由：

> *"a full-mode raw read of a delta blob would silently return empty/partial messages"*

**这是最危险的一类 bug**：不是崩溃，而是**静默拿到不完整的对话历史**。Agent 会基于半截上下文继续推理，你根本看不出来。

> 📌 **认知 2**：**"静默错误比崩溃危险"**是这个项目反复出现的设计哲学。看到 `fail_closed` / `raise_if_*` 这类命名，背后通常都是"宁可报错也不能给错数据"。

---

## 5. `CheckpointStateAccessor`：唯一收敛点

`runtime/checkpoint_state.py`（175 行）是整个 checkpoint 系统的**唯一访问入口**。它绑定三样东西：

```
图（带模式匹配的 channel schema） + checkpointer + 冻结的模式
```

**每个 `get` / `update` / `history` 操作都会：**
1. 往 config 里注入模式标记
2. 过一遍兼容闸门
3. 返回**物化后**的状态

**为什么必须走它、不能直接调 checkpointer？** 文件开头的 docstring 说得非常清楚（值得背下来）：

```python
7: Delta checkpoints store no full channel_values — raw saver reads see sentinels —
8: so consumers must go through this accessor instead of calling the checkpointer directly.
```

**两个实用细节**：
- 只用元数据时用 `get_metadata` / `aget_metadata` —— 避免 delta 历史的物化开销，但**仍然过模式闸门**。
- `history(limit)` 的语义陷阱：**`0` 表示"零条"，`None` 表示"不限"**。不要直接把 `0` 透传给 `graph.get_state_history`。

**一个优雅的降级设计**：`full` 模式下，如果 agent factory 因为配置错误（模型配置坏了、MCP 挂了）**建不出图**，读路径会降级为裸 checkpointer 读（`_RawCheckpointReadAccessor`）—— 因为 full checkpoint 自带完整 `channel_values`，读并不需要图。但 **delta 模式没有这个降级**，因为物化必须要 channel table。

> 📌 **认知 3**：这个降级说明一个原则 —— **读路径应该比写路径更宽容**。配置坏了不该连历史都看不了。

---

## 6. ⭐ delta 模式不能 fork（一个真实事故的完整推演）

这是本讲最精彩的部分，也是理解 delta 模式**本质**的关键。

### 事故现场（issue #4458）

> 在一个分支线程里"重新生成"后，被替换掉的旧助手消息**又出现了**，刷新后仍然在。

### 根因推演

1. **"重新生成"= 从更早的 checkpoint 恢复** = 在 checkpoint 树上 **fork** 出一条新支线。
2. delta 模式下，一个 checkpoint 的完整状态 = **沿路径所有祖先的 pending_writes 累加**。
3. 问题来了：**共享的父节点上，也挂着被放弃的那个兄弟分支的写入**。
4. 于是 fork 出来的新支线重放时，**把"本该被替换掉的答案"又带回了消息列表**。

上游的实现（`BaseCheckpointSaver.get_delta_channel_history` 及其在 `InMemorySaver`/`PostgresSaver` 的特化版本）会收集**每一个**在路径上的祖先的 pending_writes —— 它无法区分"路径上的"和"兄弟留下的"。

postgres、sqlite、内存 saver **全部复现**。

### DeerFlow 的解法：不 fork，改成"线性重写"

**关键决策**：写入归属是上游 delta 契约的事，DeerFlow **不重新实现这个遍历**。它换了思路（`_linearize_delta_checkpoint_resume`）：

```
1. 物化"被请求的那个 checkpoint"的完整状态
2. 把每个 channel 写到【当前 head】上 —— head 没有兄弟，所以不会带入别人的写入
   · reducer channel 用 Overwrite
   · 只存在于新 head 的 channel 重置为 schema 默认值（或 None）
3. 丢掉 checkpoint_id 选择器，让 run 线性继续
   → 被放弃的那一轮仍留在历史里，成为"重写后 head 的祖先"
```

**完整模式（full）保持 fork 语义不变** —— 因为它的 checkpoint 自带完整 `channel_values`，不需要重放，所以 LangGraph 的分支语义原样保留。

> 📌 **认知 4**：这是一个极好的架构案例 —— **"遇到上游语义与自身需求冲突时，不改上游，而是把自己的用法从'分叉'改成'线性'"**。代价是自己多做一次状态重写，收益是不触碰上游契约、不会随上游升级而崩。**遇到这类问题时，先想"能不能换个用法"，再想"要不要改底层"。**

**顺带一个并发保护**：worker 会在 `_capture_rollback_point` 和这个线性重写期间持有 `_checkpoint_thread_lock`，让"回滚快照"和"重写"相对于图流式执行、以及前一个 run 的时长元数据写入，**保持原子**。

---

## 7. 整状态替换：为什么需要 `Overwrite` 和 mutation graph

有两个场景要**整体替换**状态而不是合并：
- 取消运行时**回滚**到运行前
- 上下文**压缩**（compaction）

**坑在这里**：`update_state` 的值会**过一遍 channel reducer**。而 `add_messages` 是**合并/追加**语义 —— 所以直接 update 根本替换不掉 reducer channel。

**解法是 LangGraph 的 `Overwrite` 包装器**（显式声明"忽略 reducer，直接替换"）。

**第二个坑：需要一个专门的图**

`update_state(..., as_node=...)` 要求那个 node **在已编译的图里注册过**。于是有了 `build_state_mutation_graph`：

```
一个只有 no-op 节点的图，entry = finish
→ 它的 checkpoint 机制（channels/versions/metadata）和 agent 图完全一致
→ 但不调度任何 pending 节点
→ 所以"恢复/压缩后的 head 保持空闲"，不会意外把 agent 重新触发起来
```

**第三个坑（最容易踩）：`state_schema` 必须是"有效 schema"**

```python
# checkpoint_state.py docstring
52: state_schema must be the thread's *effective* schema (the class the
53: assistant graph was compiled with) whenever the write carries materialized
54: state: the base ThreadState fallback does not know channels contributed by
55: custom middleware, and writes to unknown channels are silently discarded.
```

**"静默丢弃"** 又是这个词。所以要用 `graph_state_schema(assistant_graph)` 拿真实 schema，而不是回退到基础 `ThreadState`。

> ⚠️ **绝对不要**用 `checkpointer.aput` 手写 checkpoint 做这件事 —— 手写会破坏 parentage，而**断裂的祖先链会让 delta 重放失效**。

---

## 8. 回滚：`RollbackPoint`

流程（`runtime/runs/worker.py`）：

```
run 开始前：
  _capture_rollback_point()
    · 通过 accessor 物化【完整的运行前状态】
    · 通过 aget_tuple 抓取原始 pending_writes
    · 冻结成一个不可变的 RollbackPoint
  ⚠️ 捕获失败 → 直接禁用回滚（fail-closed），绝不恢复部分状态
```

**两种模式的回滚方式不同**：

| 模式 | 方式 |
|---|---|
| `full` | 从运行前 checkpoint **fork**（mutation graph），非 message channel 从父节点继承 |
| `delta` | 一旦被取消的路径已经把兄弟写入挂到了运行前 checkpoint 上，**fork 就不安全** → 在当前 head 上**替换每一个捕获到的 channel** |

两种模式都**只重新挂载捕获到的运行前 pending_writes**。

**编辑重放（edit replay）** 也走同一套：失败/超时/中断时恢复运行前 checkpoint，并且**在 `end` 之前把恢复后的 `values` 快照发布到流上** —— 这样客户端不会停留在一条临时的编辑分支上。

> 📌 **认知 5**：注意"**恢复后要主动推快照**"这个细节。前端的状态是流驱动的，服务端悄悄改了状态而不推事件，前端就会显示错误的内容。**任何"服务端单方面改变状态"的操作，都要考虑怎么通知观察者。**

---

## 9. 保留策略：checkpoint 也会被删

`backend/docs/checkpoint-retention-contract.md`（标题里写着 DRAFT，但已经是权威）：

```
## Why a contract is needed
## Data model
## Protected set (MUST NOT delete without the stated compensation)
## Provably safe forms (validated by tests)
## Deletion mechanics
## History fast-path interaction (wiring requirement)
```

它的结构值得学习：**先定义"哪些绝对不能删"（保护集），再定义"哪些可证明安全"（有测试验证），最后才是删除机制**。

这是"危险操作要有契约"的标准写法 —— 不是写"我们怎么删"，而是先写"我们保证不删什么，代价是什么"。

---

## 10. 自检问题

1. `full` 和 `delta` 的存储复杂度差别是什么？这个语义由**哪一层**决定（存储层还是图）？
2. 为什么 checkpoint 模式"改配置必须重启"？如果允许热切换会发生什么？
3. full 进程读 delta checkpoint 为什么会失败？如果不失败、而是让它"尽力而为"，最坏后果是什么？
4. 为什么 delta 模式不能 fork？请把 issue #4458 的因果链复述一遍。
5. `build_state_mutation_graph` 为什么需要一个"只有一个 no-op 节点"的图？直接用 agent 图不行吗？
6. 为什么回滚时捕获失败要**禁用**回滚，而不是恢复到部分状态？

---

## 11. 动手练习（1.5 小时）

### 练习 1：找到冻结点（20 分钟）

```powershell
cd D:\self\deer-flow

# 谁调用了 freeze_checkpoint_channel_mode？
Select-String -Path backend\packages\harness\deerflow\**\*.py,backend\app\**\*.py -Pattern "freeze_checkpoint_channel_mode|freeze_checkpoint_snapshot_frequency"

# 谁在用 CheckpointStateAccessor？
Select-String -Path backend\**\*.py -Pattern "CheckpointStateAccessor|build_thread_checkpoint_state_accessor" | Select-Object -First 20
```

**目标**：确认"所有状态读写都过 accessor"这个论断。

### 练习 2：对比两种模式的实际行为（40 分钟，需要能跑起来）

```powershell
# 在 config.yaml 里设 database.checkpoint_channel_mode: delta
# 跑一轮对话，然后对比 checkpoint 表的大小
# 再切回 full（记得重启！）重复一次
```

**目标**：亲眼看到 O(N) vs O(N²) 的差别，以及"切换必须重启"的实际表现。

### 练习 3：读一份事故复盘（30 分钟）

读 `runtime/AGENTS.md` 里 "A delta-mode run cannot fork" 那一节，回答：
- 事故的直接症状是什么？
- 为什么三种 saver 后端都会复现？
- DeerFlow 为什么不修上游、而改自己的用法？

---

## 12. 下一讲预告

**第 5 讲 · 沙箱系统**：Provider 抽象（本地 / Docker / 远程三实现）、租约（lease）生命周期、虚拟路径映射、以及"为什么沙箱审计不是安全边界"。
