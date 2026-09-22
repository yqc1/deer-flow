# 第 3 讲 · 中间件体系深读

> 前置：第 2 讲（37 层链、"first in list = outermost" 铁律）
> 代码基线：`D:\self\deer-flow` @ `29d2857`
> 预计：读 2 小时 + 练习 1 小时

---

## 1. 钩子体系：3 个家族，6 个钩子

基类来自 **LangChain 自己**，不是 DeerFlow 定义的（每个中间件都写 `from langchain.agents.middleware import AgentMiddleware`）。所以这套钩子是生态标准，换项目也能用。

| 家族 | 钩子 | 触发时机 | 典型用途 |
|---|---|---|---|
| **Agent 生命周期** | `before_agent` | 整个 run 开始，**一次** | 建目录、注入上传文件、取沙箱 |
| | `after_agent` | 整个 run 结束，**一次** | 排队写长期记忆 |
| **Model 生命周期** | `before_model` | 每次模型调用**前** | 摘要压缩、MCP 路由 |
| | `after_model` | 每次模型调用**后** | 生成标题、记 token、安全终止、截断子智能体 |
| | `wrap_model_call` | **包裹**模型调用 | ⭐ 最常用：改"这次请求的消息载荷" |
| **Tool 生命周期** | `wrap_tool_call` | **包裹**工具调用 | 授权、审计、回执、错误转消息 |

每个钩子都有同步版和异步版（`a` 前缀，如 `awrap_model_call`）。**DeerFlow 两者都实现** —— 因为一条图既可能被同步调用也可能被异步调用。

---

## 2. 真实的"中间件 → 钩子"索引表（实测）

53 个文件里，**34 个实现了至少一个钩子**；另外 19 个是纯辅助模块（工具函数、常量、契约）。

钩子使用频次（我统计的）：

| 钩子 | 使用它的文件数 |
|---|---|
| `wrap_model_call` | **19** |
| `wrap_tool_call` | 13 |
| `after_model` | 10 |
| `before_agent` | 6 |
| `after_agent` | 4 |
| `before_model` | 4 |

> 📌 **认知 1**：`wrap_model_call` 用得最多是有原因的 —— 见下一节。

重建这张表的命令在第 8 节。

---

## 3. ⭐ 本讲最重要的概念：state vs request

这是读懂所有中间件的**分水岭**。

```
┌────────────────────────────────────────────────────────────┐
│  LangGraph Checkpoint State（持久化）                       │
│  · ThreadState 的字段：messages / artifacts / goal / ...    │
│  · 会写进 checkpoint、跨轮次保留、能被重放                   │
│  · 由 before_agent / after_agent / before_model /           │
│    after_model 返回 dict 来更新                             │
└────────────────────────────────────────────────────────────┘
                            ↕  投影 / 不写回
┌────────────────────────────────────────────────────────────┐
│  Model Request Payload（每次请求，用完即弃）                 │
│  · ModelRequest.messages —— 这一次要发给模型的消息列表        │
│  · 由 wrap_model_call 里 request.override(...) 改写         │
│  · ⚠️ 绝不写回 state，所以不污染 checkpoint、不会被重放      │
└────────────────────────────────────────────────────────────┘
```

**为什么这个区分如此重要？**

看 `ToolReceiptMiddleware` 的模块 docstring（`tool_receipt_middleware.py:12-14`）：

```python
12: The ledger injection mirrors DurableContextMiddleware: derived from the
13: in-flight messages on every model call, appended as a hidden HumanMessage,
14: never written back to state.
```

它每次模型调用都**重新推导**一份"工具回执清单"塞进请求，但**从不写回状态**。好处：

1. 不需要为它设计状态字段和 reducer；
2. 不会因为历史累积而重复（每次重新算）；
3. 不占用 checkpoint 空间；
4. 中断/重放时不会有残留。

同理 `ViewImageMiddleware`（第 24 层）也把 base64 图片只放进 request —— 因为如果写进 state，一条被中断的 run 会把 base64 永久留在历史里，之后每次请求都重发。

> 📌 **认知 2**：**要改"这次发给模型什么"就用 `wrap_model_call`；要改"这个线程记住了什么"才用状态更新钩子。** 新手最常犯的错就是把临时性的东西写进 state。

---

## 4. 样本 A：`memory_middleware.py`（100 行，**建议全文精读**）

全目录最小的中间件，具备一个中间件该有的**全部结构**。

### 4.1 骨架

```python
23: class MemoryMiddlewareState(AgentState):
24:     """Compatible with the ThreadState schema."""
26:     pass
29: class MemoryMiddleware(AgentMiddleware[MemoryMiddlewareState]):
39:     state_schema = MemoryMiddlewareState          # ← 声明它需要什么状态
88:     @override
89:     def after_agent(self, state, runtime) -> dict | None:
```

三个必知点：
- **`state_schema`**：中间件要声明自己的状态 schema，且必须与 `ThreadState` 兼容（不兼容会在编译图时报错）。
- **泛型参数** `AgentMiddleware[MemoryMiddlewareState]`。
- **`@override`**：Python 3.12 装饰器，标明覆写基类钩子（呼应 `requires-python >= 3.12`）。

### 4.2 一个真实的坑：ContextVar 不会跨线程

```python
74:        # Capture user_id at enqueue time while the request context is still alive.
75:        # threading.Timer fires on a different thread where ContextVar values are not
76:        # propagated, so we must store user_id explicitly in ConversationContext.
77:        user_id = resolve_runtime_user_id(runtime)
```

**这是整个项目反复出现的模式**：`ContextVar` 在异步任务内有效，但一旦跨到 `threading.Timer` 线程或独立事件循环就丢了。所以：

- **在请求上下文还活着的时候，把 id "捕获成数据"**，而不是留给下游去读 ContextVar。
- `trace_id` 同理（78–84 行）：从 runtime context 取，取不到才用环境回退。

> 📌 **认知 3**：看到 `resolve_runtime_user_id(runtime)`、`resolve_trace_id(...)`、`ensure_trace_context(...)` 这类函数，就知道这是**边界穿越点的身份传递**。第 0 讲那条"harness 不能 import app"的约束，决定了身份只能这样传。

### 4.3 职责分离：中间件只"触发"，不"实现"

```python
96:        # Hand raw messages to the manager; the backend filters to user + final-AI
97:        # turns, validates, detects correction/reinforcement, and enqueues.
98:        get_memory_manager().add(thread_id, messages, agent_name=..., user_id=..., trace_id=...)
```

中间件**只负责在正确时机把原始消息交给 manager**；过滤、校验、去重、入队全在 `memory/` 里。

> 📌 **认知 4**：中间件是**时机 + 上下文**的载体，业务逻辑应放在独立模块。这样单测可以脱离图直接测业务逻辑 —— 这也是测试量能到 28 万行的原因之一。

---

## 5. 样本 B：`tool_receipt_middleware.py`（161 行，读前 60 行 + 钩子部分）

教你 `wrap_*` 型写法，以及"顺序契约"的实战。

### 5.1 docstring 就是契约（第 1–15 行）

```python
3: Ordering contract (enforced by the build-time constraints in
4: deerflow.extensions.ordering.core_ordering_constraints): this is the
5: outermost wrap_tool_call layer — Guardrail, SandboxAudit, ReadBeforeWrite,
6: and ToolProgress can short-circuit or rebuild results, and an inner receipt
7: layer would silently gap the ledger on those.
```

**"为什么必须在最外层"的理由被写在文件开头**。这是本项目的普遍风格：**约束 + 理由 + 违反后果，三者都写下**。读中间件先读 docstring，效率最高。

### 5.2 `wrap_*` 的标准写法（97–111 行）

```python
97:    @override
98:    def wrap_tool_call(self, request, handler) -> ToolMessage | Command:
103:        return self._stamp(handler(request), request)      # ← 先调内层，再后处理

106:    async def awrap_tool_call(self, request, handler):
111:        return self._stamp(await handler(request), request)
```

**"包裹"就这三行**：拿到 `handler`（内层调用链），调它，加工返回值返回。同步/异步两份，逻辑完全一致。

### 5.3 改写请求载荷（135–143 行）

```python
135:    def _inject(self, request: ModelRequest, ledger: str) -> ModelRequest:
138:        ledger_message = HumanMessage(
139:            content=ledger,
140:            additional_kwargs={"hide_from_ui": True, _RECEIPT_CONTEXT_KEY: True},
141:        )
142:        messages = insert_after_leading_system_messages(list(request.messages), [ledger_message])
143:        return request.override(messages=messages)      # ← 只改这次请求，不写回 state
```

注意 `insert_after_leading_system_messages` —— 插在**前导 system 消息之后**，不是无脑 append。因为很多严格 provider（vLLM / SGLang / Anthropic）**只接受开头连续的 system 消息**。

### 5.4 两个可直接复用的安全写法

**① 运行时拥有的 key：永远覆盖，绝不保留**

```python
67:            # The receipt key is runtime-owned: always overwrite, never preserve
68:            # a pre-existing value — a tool could otherwise forge its own
69:            # "evidence" and have it rendered as runtime-stamped provenance.
70:            kwargs[TOOL_RECEIPT_KEY] = make_tool_receipt(request.tool_call, message)
```

**② 失败要可见，但不能阻塞**

```python
72:        except Exception:
73:            # Never block tool execution — but a systematic stamping failure must
74:            # be visible, or the ledger silently goes incomplete and citations lie.
75:            logger.warning("Failed to stamp tool receipt", exc_info=True)
```

> 📌 **认知 5**：这两条是**通用模式** —— "运行时自有字段必须无条件覆盖（防伪造）"、"中间件失败降级但不中断，同时留可观测痕迹"。任何中间件里都会看到。

### 5.5 性能设计：同一个中间件，两种渲染模式

```python
58:    def __init__(self, *, render_mode: str = "always") -> None:
```

- `"always"`：每次模型调用都渲染回执清单 → 给 **subagent** 链用（它要产出引用）
- `"delegation_only"`：只在"本回合出现了子智能体结果"时渲染 → 给 **lead** 链用，**省掉普通对话的 token 税**

而且 `_should_render` 里做了**回合边界**判断（只统计最近一条真实用户消息之后的消息），否则"一次委派会让之后每一轮都渲染"，省 token 的初衷就失效了。

> 📌 **认知 6**：同一个中间件类，通过构造参数适配**两条不同的链**。这解释了为什么基础链能被 subagent 复用。

---

## 6. 六个代表中间件定位表（知道各自解决什么问题即可）

| 中间件 | 行数 | 钩子 | 解决什么问题 |
|---|---|---|---|
| `input_sanitization_middleware` | 450 | `wrap_model_call` | **最外层**输入净化；stamp `original_user_content` 作服务端来源标记 |
| `summarization_middleware` | **918** | `before_model` | 接近 token 上限时压缩历史；保留最新真实用户请求 |
| `loop_detection_middleware` | 847 | 4 个钩子 | 检测重复工具调用循环；硬停前清空 tool_calls 强制出文本 |
| `skill_activation_middleware` | 522 | `wrap_model_call` | 识别 `/skill-name` 语法，注入 SKILL.md 正文为隐藏上下文 |
| `pii_redaction_middleware` | 391 | 两个 wrap | 把 PII 换成不可逆占位符（`[EMAIL_1]`）；**最内层**保证外置副本也脱敏 |
| `tool_receipt_middleware` | 161 | 两个 wrap | 零 LLM 成本的工具调用溯源回执 |

**读它们的顺序建议**：`tool_receipt`（已读）→ `input_sanitization`（看信任边界）→ `summarization`（最复杂，最后读）。

---

## 7. 自检问题

1. 6 个钩子分属哪三个家族？各自触发频率是什么（一次 / 每次模型 / 每次工具）？
2. `wrap_model_call` 改写的东西会不会进 checkpoint？为什么这个设计重要？举两个中间件说明。
3. `memory_middleware` 为什么要"在请求上下文还活着时"就捕获 `user_id`？
4. `ToolReceiptMiddleware` 为什么必须是最外层 `wrap_tool_call`？放到内层会怎样？
5. 为什么回执 key 的策略是"永远覆盖"而不是"保留已有值"？

---

## 8. 动手练习（1 小时）

### 练习 1：重建索引表（15 分钟）

```powershell
cd D:\self\deer-flow\backend\packages\harness\deerflow\agents\middlewares

Select-String -Path *.py -Pattern "async def a?(before_agent|after_agent|before_model|after_model|wrap_model_call|wrap_tool_call)\b" |
  ForEach-Object { "{0,-46} {1}" -f $_.Filename, ($_.Line.Trim() -replace 'async def ','') }
```

**目标**：不看本文档，自己得出"`wrap_model_call` 用得最多"这个结论。

### 练习 2：对比"写回 state" vs "只改 request"（20 分钟）

- `memory_middleware.py`：`after_agent` 返回什么？（提示：`return None` —— 它不做状态更新，只排队）
- `title_middleware.py`：`after_model` 返回什么？（提示：它**写** `title` 字段）
- `tool_receipt_middleware.py`：`_inject` 返回什么？（提示：`request.override(...)`）

**目标**：能准确说出每个中间件是"改状态"还是"改请求"。

### 练习 3（进阶）：回答第 2 讲留的那道题

> 设计一个中间件：每次模型调用前，把当前 thread 输出目录里的文件名注入 system 消息。
> ① 放在哪一层附近？② 用哪个钩子？③ 读目录的操作放哪里？

**参考答案**：
- ① 必须排在 `ThreadDataMiddleware`（第 5 层，负责建目录）**之后**（下标更大 = 更内层），否则目录还不存在；
- ② 用 `wrap_model_call`，这正是"改这次请求载荷"的场景，不该写回 state；
- ③ **不要在 `wrap_model_call` 里做同步磁盘 IO** —— 会阻塞事件循环（项目里有专门的 `blocking_io` 测试套件和 `blocking-io-guard` skill 在防这个）。要么用 `asyncio.to_thread` 卸载，要么在 `before_agent` 里读完存进 state，再在 `wrap_model_call` 里读状态。

---

## 9. 下一讲预告

**第 4 讲 · 状态、checkpoint 与可恢复执行**：`full` / `delta` 两种 checkpoint 模式为什么能把存储从 O(N²) 降到 O(N)、保留策略契约、以及"改配置要重启"的冻结机制。
