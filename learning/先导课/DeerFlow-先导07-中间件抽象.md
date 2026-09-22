# 先导 07 · 中间件：在流程的缝隙里插一脚

> **你现在的困惑**：DeerFlow 有 52 个文件放在 `middlewares/` 目录里，它们是干什么的？什么时候执行？
> **学完你能**：理解"钩子"这种设计模式，以及**理解 DeerFlow 最关键的一个区分：state vs request**。
> 预计：55 分钟读 + 20 分钟练

---

## 一、先看一个真实的需求

假设你已经用 LangGraph 搭好了一个能跑的 Agent。现在产品经理提了四个需求：

```
1. 每次调用模型前，把今天的日期告诉它
2. 每次调用工具后，记录这次用了多少 token
3. 如果模型连续 5 次调用同一个工具，就打断它（防死循环）
4. 用户消息里的手机号、邮箱要打码
```

**这四个需求有个共同点**：

| 需求 | 是不是"主流程" |
|---|---|
| 日期注入 | 不是，是附加信息 |
| token 统计 | 不是，是旁路记录 |
| 循环检测 | 不是，是安全防护 |
| 敏感信息打码 | 不是，是合规要求 |

**它们都不是"Agent 要干的事"，但都必须在"Agent 干活的过程中"发生。**

### 1.1 笨办法：改图的代码

你可以在 Agent 节点里这样写：

```python
def agent_node(state):
    state = inject_date(state)          # 需求 1
    state = redact_pii(state)           # 需求 4
    result = call_model(state)
    record_tokens(result)               # 需求 2
    if too_many_same_tool(result):      # 需求 3
        return interrupt(result)
    return result
```

**问题**：

```
- 加第二个需求 -> 再插一行
- 需求有 37 个 -> 这个函数会有 200 行，全是和"模型推理"无关的杂活
- 有些需求要在"工具调用"前后，不在这里，得去 ToolNode 里再改一遍
- 想关掉某个需求 -> 得改代码，不能靠配置
```

### 1.2 解法：钩子（hook）

**把"在某个时刻要做的事"从主流程里抽出来，变成一个独立的、可插拔的单元。**

```
主流程：    [模型调用] ------> [工具调用] ------> [模型调用] ...
                ^                  ^
钩子：      在这里插一脚        在这里插一脚
            （日期注入）        （token 统计）
```

**这个"可插拔的单元"就叫中间件（middleware）。**

**比喻**：中间件像**快递分拣线上的扫描枪**。

- 主流程是"包裹从 A 送到 B"
- 扫描枪不是主流程的一部分，但它挂在流程的某个位置上
- 每个包裹经过时它就扫一下、记一笔
- 你可以装很多把扫描枪，也可以随时拆掉一把

---

## 二、LangChain 提供的 6 个钩子

好消息是：**这套钩子不是你设计的，LangChain 已经定义好了。**

它把钩子分成三个家族：

| 家族 | 钩子 | 什么时候触发 | 触发次数 |
|---|---|---|---|
| **Agent 生命周期** | `before_agent` | 整个任务开始时 | **一次** |
| | `after_agent` | 整个任务结束时 | **一次** |
| **模型生命周期** | `before_model` | 每次调模型**之前** | 每次模型调用 |
| | `after_model` | 每次调模型**之后** | 每次模型调用 |
| | `wrap_model_call` | **包住**整个模型调用 | 每次模型调用 |
| **工具生命周期** | `wrap_tool_call` | **包住**整个工具调用 | 每次工具调用 |

**回忆先导 06 那个 Agent 循环**：

```
START -> [模型] --有tool_calls--> [工具] --+
           ^                              |
           +------------------------------+
           |
           +--没有tool_calls--> END
```

**把钩子的位置标上去**：

```
before_agent
     |
     v
START -> [模型] --有tool_calls--> [工具] --> 回到 [模型]
          ^   ^                     ^   ^
          |   |                     |   |
   before_model / wrap_model_call   wrap_tool_call
   after_model
     ...
     v
after_agent
     |
     v
    END
```

**读法**：
- `before_agent` / `after_agent` —— 整个任务的头和尾，各一次
- `before_model` / `after_model` —— 每次模型调用的前和后
- `wrap_xxx` —— 包住某次调用（下面细讲）

**每个钩子都有同步版和异步版**（异步版加 `a` 前缀，比如 `awrap_model_call`）。因为一条图既可能被同步调用，也可能被异步调用，两边都要支持。

---

## 三、两种钩子：前置型 vs 包裹型

### 3.1 前置/后置型

```python
def before_agent(self, state, runtime) -> dict | None:
    thread_id = state.get("thread_id")     # 读状态
    ...                                     # 干点事（比如建目录、排队写日志）
    return {"some_field": value}            # 可选：返回要更新的字段
    # 或者 return None 表示什么都不改
```

**它们只能"看一眼"或者"加一点东西"，不能改变流程本身。**

### 3.2 包裹型（重点）

**"包裹"的意思是：它拿到了"内层的处理函数"，可以选择怎么调用它。**

看一个真实的例子（DeerFlow 里 `tool_receipt_middleware.py` 的核心）：

```python
@override
def wrap_tool_call(self, request, handler) -> ToolMessage | Command:
    # 1 先调用内层（真正的工具执行）
    result = handler(request)
    # 2 拿到结果之后，再做点加工
    return self._stamp(result, request)
```

**三行就是"包裹"的全部含义**：

```
def wrap_xxx(self, request, handler):
    # ---- 这里：请求还没发出去，可以改 ----
    result = handler(request)         # 调用内层（真正的活）
    # ---- 这里：结果已经回来，可以加工 ----
    return result
```

**画成"洋葱"更好理解**：

```
        +-----------------------------------------+
        | 中间件 A（最外层）                        |
        |  +-----------------------------------+  |
        |  | 中间件 B                          |  |
        |  |  +-----------------------------+  |  |
        |  |  | 真正的模型/工具调用            |  |  |
        |  |  +-----------------------------+  |  |
        |  +-----------------------------------+  |
        +-----------------------------------------+

请求方向：A 的前置 -> B 的前置 -> 真正调用
响应方向：真正返回 -> B 的后置 -> A 的后置
```

**这个"洋葱模型"是所有中间件系统的通用形态**（Web 框架的中间件也一样）。

---

## 四、最重要的区分：state 和 request

**这是本篇的核心，也是理解 DeerFlow 的一把钥匙。**

中间件在干活时，手里有两个不同的东西：

| | **state（状态）** | **request（请求载荷）** |
|---|---|---|
| 是什么 | 整个对话的"存档" | **这一次**要发给模型的消息 |
| 生命周期 | **跨轮次保留** | 用完即弃 |
| 会被存下来吗 | 会写进数据库 | **不会** |
| 会被重放吗 | 中断恢复时会 | 不会 |
| 谁在改 | `before_agent` / `after_model` 等返回 dict | `wrap_model_call` 里 `request.override(...)` |

### 4.1 一个真实场景

**需求**：让模型看一张图片。

**错误做法**：把图片的 base64 数据写进 state。

```
后果：
1. 一张图可能几 MB，写进存档 -> 数据库迅速膨胀
2. 之后【每一轮】模型调用都会看到这张图 -> 白烧 token
3. 如果这一轮被中断了，图片永久留在历史里
```

**正确做法**：只在**这一次请求**里塞进去。

```python
def wrap_model_call(self, request, handler):
    # 只在本次请求的消息列表里加一条，不写回状态
    messages = list(request.messages) + [image_message]
    return handler(request.override(messages=messages))
```

**`request.override(...)` 的含义就是**："我要改的是**这次请求**，不是存档。"

### 4.2 DeerFlow 里的一段真实注释

这是 `tool_receipt_middleware.py` 开头的注释原文：

```
The ledger injection mirrors DurableContextMiddleware: derived from the
in-flight messages on every model call, appended as a hidden HumanMessage,
never written back to state.
```

**翻译**：

> 每次模型调用时，这份清单都**重新推导一遍**，作为一个隐藏消息追加到**本次请求**里，**从不写回状态**。

**为什么不写回状态？四个好处**：

```
1. 不需要为它设计状态字段和合并规则
2. 不会因为积累而重复（每次重新算）
3. 不占用存档空间
4. 中断/恢复时不会有残留
```

> 📌 **记住这条判断标准**：
> **这个数据需要"跨轮次记住"吗？**
> - **需要** -> 放 state（比如"这个对话的标题"、"用户设的目标"）
> - **只是"这次要用"** -> 放 request（比如"这次给模型看的图片/临时清单"）

---

## 五、顺序为什么重要：列表里越靠前越外层

如果同一个钩子上挂了多个中间件，谁先执行？

**规则**：**列表里下标越小 = 越外层 = 越早看到请求、越晚看到响应。**

```
middlewares = [ A, B, C ]

执行顺序：
请求：  A 的前置 -> B 的前置 -> C 的前置 -> 真正的调用
响应：  真正的返回 -> C 的后置 -> B 的后置 -> A 的后置
```

**用"记账"举个为什么不能乱的例子**：

假设有两个中间件：

- `ToolErrorHandling`：把工具抛出的异常转成一个"错误结果"，并在结果上盖一个章（`status=error`）
- `ToolReceipt`：读完结果后，记录一条"这次调用成功了还是失败了"

**正确的顺序**：

```
ToolReceipt 在前（外层），ToolErrorHandling 在后（内层）

ToolReceipt 的前置 -> ToolErrorHandling 的前置 -> 真正调用
                 <- ToolErrorHandling 的后置（盖章）
                 <- ToolReceipt 的后置（读章，记录）
```

**如果反了会怎样？**

```
ToolErrorHandling 在外，ToolReceipt 在内
-> ToolReceipt 读结果时，章还没盖上
-> 它记录的每一条都是"未知状态"
-> 账本悄悄不完整了
```

> 📌 **这就是"顺序不能乱"的本质**：**一个中间件依赖另一个中间件的加工结果，它就必须在更外层。**

DeerFlow 里这些顺序约束**不是靠注释约定，而是写在代码里、有测试校验的**。

---

## 六、看一个真实的中间件（100 行的完整样本）

DeerFlow 里最小的中间件之一：`memory_middleware.py`。它的结构代表了一个中间件该有的**全部要素**：

```python
from langchain.agents import AgentState
from langchain.agents.middleware import AgentMiddleware


# 1 声明自己的状态结构（必须和主状态兼容）
class MemoryMiddlewareState(AgentState):
    pass


# 2 继承中间件基类
class MemoryMiddleware(AgentMiddleware[MemoryMiddlewareState]):
    """中间件说明：在 agent 执行完之后，把对话排队等待写入长期记忆。"""

    # 3 声明用哪个状态
    state_schema = MemoryMiddlewareState

    def __init__(self, agent_name=None):
        super().__init__()
        self._agent_name = agent_name

    # 4 实现一个钩子
    @override
    def after_agent(self, state, runtime) -> dict | None:
        # 读状态、取上下文、把活交给专门的模块去做
        ...
        get_memory_manager().add(thread_id, messages, ...)
        return None      # 不改状态，只是"触发"了一件事
```

**四个要素**：

| 要素 | 作用 |
|---|---|
| 一个 State 类 | 声明这个中间件需要什么字段 |
| 继承 `AgentMiddleware` | 获得所有钩子的默认空实现 |
| `state_schema` | 告诉框架用哪个状态结构 |
| 实现钩子 + `@override` | 真正干活 |

**注意最后返回 `None`**：它**不改状态**，只是"在正确的时机触发了一件事"。

> 💡 **一个设计上的好习惯**：中间件只负责"**在正确时机、拿着正确的上下文、去调用真正干活的模块**"，业务逻辑本身放在别处（这里是 `memory_manager`）。这样业务逻辑可以单独测试，不用把整个图跑起来。

---

## 七、你现在的检查清单

1. 为什么不能把"日期注入""token 统计"这些直接写在 Agent 节点里？
2. 6 个钩子分别属于哪个家族？各自触发几次？
3. "包裹型"钩子和"前置型"钩子有什么区别？"洋葱模型"是什么意思？
4. state 和 request 的核心区别是什么？
5. 图片的 base64 数据应该放 state 还是 request？为什么？
6. 用"这个数据需要跨轮次记住吗"判断该放哪里，举两个例子。
7. 中间件列表里"越靠前"意味着什么？为什么顺序不能乱？
8. 一个中间件最少要有哪四个要素？

---

## 八、动手练习（20 分钟）

```powershell
cd D:\self\deer-flow

# 1 数一数有多少个中间件文件
Get-ChildItem backend\packages\harness\deerflow\agents\middlewares\*.py | Measure-Object

# 2 列出每个中间件实现了哪些钩子（这就是"谁在什么时机插一脚"的全景图）
cd backend\packages\harness\deerflow\agents\middlewares
Select-String -Path *.py -Pattern "async def a?(before_agent|after_agent|before_model|after_model|wrap_model_call|wrap_tool_call)\b" |
  ForEach-Object { "{0,-46} {1}" -f $_.Filename, ($_.Line.Trim() -replace 'async def ','') }

# 3 读那个最小的中间件（100 行，可以全文读完）
Get-Content memory_middleware.py
```

**做完回答一个问题**：
> 第 2 步里出现最多的钩子是哪一个？为什么它最常用？（提示：想想"改这次请求"比"改存档"安全在哪里）

---

## 九、下一篇预告

**先导 08 · 数据库：数据怎么存下来**

你会遇到这些：

```python
class Base(DeclarativeBase): ...

async with get_session_factory()() as session:
    ...
```

**还有 `migrations/` 目录里 31 个 `0001_baseline.py` 这样的文件。**

**ORM 是什么？为什么不直接写 SQL？"迁移"又是在解决什么问题？**

这些是任何后端项目都要懂的东西，也是你读 DeerFlow 存储相关代码的前提。
