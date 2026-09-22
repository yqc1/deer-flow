# 先导 06 · LangGraph：Agent 的骨架

> **你现在的困惑**：Agent 到底是怎么"跑起来"的？`StateGraph`、`add_node`、`add_edge` 这些是什么？
> **学完你能**：理解 Agent 是怎么"跑起来"的 —— 这是所有 Agent 框架的共同基础。
> 预计：60 分钟读 + 20 分钟练

---

## 一、先问一个问题：模型自己能"多步完成任务"吗

**不能。**

你用先导 05 学的方式调一次模型，它只能给你**一个回答**：

```
你：帮我查一下北京天气，然后决定要不要带伞
模型：我还不知道天气。请你先告诉我天气情况。   <- 它只能"说"，不能"做"
```

**要完成多步任务，需要这样一个循环**：

```
第 1 步：把问题发给模型
第 2 步：模型说"我要调用 get_weather(city=北京)"
第 3 步：【你的代码】真的去执行，拿到结果
第 4 步：把结果发给模型
第 5 步：模型说"天气晴朗，不用带伞"  <- 完成
        （如果还没完成，回到第 2 步继续）
```

**这个"循环"需要一个东西来驱动。LangGraph 就是干这个的。**

---

## 二、用"流程图"来理解三个概念

LangGraph 的世界里只有三个概念：

| 概念 | 英文 | 比喻 | 技术含义 |
|---|---|---|---|
| **节点** | Node | 流水线上的一个工位 | **一个函数** |
| **边** | Edge | 工位之间的传送带 | **下一步去哪** |
| **状态** | State | 在工位之间传递的那张**工单** | **一个字典** |

**画出来是这样**：

```
        ┌──────────────────────────────────────┐
        │            State（工单）              │
        │  { messages: [...], count: 3, ... }  │
        └──────────────────────────────────────┘
                 |            ^
                 v            |
   START --> [节点A] --> [节点B] --> [节点C] --> END
             分析师      研究员      交易员
```

**每个节点做的事是**：
1. 拿到当前的工单（状态）
2. 干自己的活
3. **在工单上写几笔**（返回要更新的字段）
4. 交给下一个工位

---

## 三、最小的图：一个能跑的完整例子

```python
from typing import TypedDict
from langgraph.graph import StateGraph, START, END

# 1 定义"工单"上有什么字段
class MyState(TypedDict):
    messages: list
    count: int

# 2 定义一个节点（就是一个普通函数）
def greet(state: MyState) -> dict:
    # 读工单
    n = state.get("count", 0)
    # 干活
    new_message = {"role": "ai", "content": f"这是第 {n + 1} 次"}
    # 返回"要更新的字段"（不是整个状态！）
    return {"messages": [new_message], "count": n + 1}

# 3 建图
workflow = StateGraph(MyState)
workflow.add_node("greet", greet)          # 注册节点

# 4 连边
workflow.add_edge(START, "greet")           # 从起点走到 greet
workflow.add_edge("greet", END)             # 从 greet 走到终点

# 5 编译（变成一个可执行的东西）
graph = workflow.compile()

# 6 运行
result = graph.invoke({"messages": [], "count": 0})
print(result)
```

**六步走：定义状态 → 写节点 → add_node → add_edge → compile → invoke。**

---

## 四、状态（State）：最关键的设计

### 4.1 节点返回的是"更新"，不是"整个状态"

**这是最重要的一个理解**。看上面那个节点：

```python
def greet(state: MyState) -> dict:
    n = state.get("count", 0)
    return {"messages": [new_message], "count": n + 1}      # 只返回变化的字段
```

它**只返回** `messages` 和 `count`，**不返回**其他字段。LangGraph 会负责把这些更新**合并**进状态。

**为什么这样设计？**

```
如果每个节点都要返回完整状态：
  · 节点要写很多无关的字段
  · 并发节点会互相覆盖（A 读到的旧值 + B 的更新 = 丢失 A 的修改）
如果只返回变化：
  · 节点只关心自己改的东西
  · LangGraph 可以按字段做"合并策略"
```

### 4.2 reducer：字段的合并规则

如果两个节点都往 `messages` 里加东西，怎么合并？是覆盖还是追加？

**这就是 reducer（归约函数）的作用**：

```python
from typing import Annotated
from langgraph.graph import MessagesState

class MyState(TypedDict):
    # 用 Annotated 给这个字段指定合并规则
    messages: Annotated[list, add_messages]
    count: int                # 没指定 = 默认覆盖
```

`add_messages` 是 LangGraph 内置的规则："**追加而不是覆盖，而且按消息 id 去重**"。

**DeerFlow 自己定义了 7 个 reducer**：

```
merge_artifacts       - 产物列表，去重后合并
merge_goal            - 目标，保留活跃的
merge_delegations     - 委派记录，追加；同 id 后写胜；终态不可降级
skill_context         - 技能引用，按路径去重
summary_text          - 没有 reducer，直接覆盖（LastValue）
```

> 📌 **为什么要这么细？** 因为一个真实的 Agent 有几十个字段，每种字段的"正确合并方式"都不同：
> - 消息要**追加**
> - 当前目标要**保留**（除非有人主动替换）
> - 委派记录要**追加但不能把"已完成"降级回"进行中"**
>
> **reducer 就是把这些规则写成代码，而不是靠每个节点自觉。**

### 4.3 状态会被存下来（checkpoint）

这是 LangGraph 的另一个核心能力，第 7 节细讲。

---

## 五、条件边：让流程"看情况走"

上面那个例子是**直线**：START → greet → END。

但真实的 Agent 需要**判断**：

```
模型说"我要调工具"  ->  去执行工具
模型说"我说完了"    ->  结束
```

这靠**条件边**实现：

```python
def should_continue(state: MyState) -> str:
    """返回下一个节点的名字"""
    last = state["messages"][-1]
    if last.get("tool_calls"):        # 模型请求调用工具
        return "tools"
    return "end"                       # 模型说完了

workflow.add_conditional_edges(
    "agent",                  # 从哪个节点出发
    should_continue,          # 用哪个函数判断
    {                         # 返回值 -> 目标节点的映射
        "tools": "tools",
        "end": END,
    },
)
```

**读法**：从 `agent` 节点出来后，调用 `should_continue`，它返回什么字符串就走到哪个节点。

**这就在图里造出了"循环"**：

```
      ┌──────────────────────────┐
      v                          |
   [agent] --有tool_calls--> [tools]
      |
      └--没有tool_calls--> END
```

> 💡 **这就是"Agent 循环"的本质**：
> 模型想 → 需要工具 → 调工具 → 把结果给模型 → 模型再想 → ... 直到模型说完成。
> **LangGraph 用"条件边 + 回边"表达了它。**

---

## 六、看一个真实的 Agent 结构

概念讲完了，现在看 DeerFlow 的 lead agent 长什么样：

```
START
  |
  v
[ThreadData 中间件] ... [8 层中间件]
  |
  v
[Agent 核心：模型 + 工具 + 系统提示词]
  |
  +-- 有 tool_calls --> [执行工具] --+
  |                                  |
  +----------------------------------+
  |
  +-- 没有 tool_calls --> END
```

**注意一个补充**：DeerFlow 除了"节点/边"，还大量使用了 **LangGraph 的中间件（middleware）**：

```
节点   = 一件"大事"（比如"分析师团队跑一遍"）
边     = 大事之间的走向
中间件 = 夹在每一次模型/工具调用前后的"小事"
         （比如"注入日期""记录 token""检查循环"）
```

**DeerFlow 有 37 层这样的中间件。** 它们不是图的节点，而是挂在图执行过程中的钩子。

---

## 七、checkpoint：存档与读档

### 7.1 为什么需要

想象一个跑了 30 分钟的任务，第 25 分钟服务器重启了。

**没有存档**：全部重来。
**有存档**：从第 24 分钟的状态继续。

### 7.2 怎么做到的

LangGraph 可以在**每执行完一个节点后**，把当前状态存到数据库或文件里。

```python
from langgraph.checkpoint.sqlite import SqliteSaver

graph = workflow.compile(checkpointer=SqliteSaver.from_conn_string("checkpoints.db"))

# 运行时指定一个 thread_id，用来区分不同的会话
config = {"configurable": {"thread_id": "对话-123"}}
graph.invoke({"messages": [...]}, config)
```

有了 `thread_id`，LangGraph 就知道"这是哪条对话的存档"。

### 7.3 存档带来的额外能力

| 能力 | 说明 |
|---|---|
| **断点续跑** | 崩了从上次节点继续 |
| **多轮对话** | 同一个 `thread_id` 的第二次调用能看到上次的状态 |
| **时间旅行** | 可以回到任意一个历史存档点重跑 |
| **分支** | 从某个历史点"岔开"走另一条路 |

**这四种能力每一项都有不少细节和坑** —— 比如"全量存档和增量存档的区别"、"为什么增量模式不能分支"。这些属于进阶内容，现在先把概念记住就够了。

---

## 八、LangGraph 的三层扩展点

读 DeerFlow 时，你会看到它在这三个地方做定制：

| 扩展点 | 怎么用 | DeerFlow 里的例子 |
|---|---|---|
| **加节点** | `workflow.add_node(name, fn)` | 分析师团队、交易员、风控 |
| **加边** | `add_edge` / `add_conditional_edges` | 多空辩论的轮流发言 |
| **加中间件** | `AgentMiddleware` 子类 | ⭐ DeerFlow 的 37 层中间件 |

**第 3 个是 DeerFlow 用得最多的**，因为大部分需求是"在现有流程的某个时机插一脚"，而不是"改流程结构"。

---

## 九、你现在的检查清单

1. 为什么模型自己不能完成多步任务？
2. LangGraph 的三个核心概念是什么？分别对应什么现实事物？
3. 一个节点函数返回的是"完整状态"还是"部分更新"？为什么这样设计？
4. reducer 是什么？为什么 `messages` 字段需要它？
5. 条件边怎么实现"循环"？
6. 中间件和节点有什么区别？DeerFlow 主要用哪个？
7. checkpoint 是什么？有了它能得到哪四种能力？
8. 一个图从定义到运行，要经过哪六步？

---

## 十、动手练习（20 分钟）

### 练习 1：看 DeerFlow 怎么建图（10 分钟）

```powershell
cd D:\self\deer-flow

# 1 找所有建图的地方
Select-String -Path backend\**\*.py -Pattern "StateGraph\(" | Select-Object -First 10

# 2 看中间件基类用的是 LangGraph 还是 LangChain
Select-String -Path backend\packages\harness\deerflow\agents\middlewares\*.py -Pattern "from langgraph|from langchain" | Select-Object -First 8

# 3 看 checkpoint 的构造入口（langgraph.json 指向的文件）
Get-Content backend\packages\harness\deerflow\runtime\checkpointer\async_provider.py -TotalCount 40
```

### 练习 2：读一个真实的图配置（10 分钟）

回到本文第三节那个"最小的图"，**用今天学的五个概念把它逐行标注一遍**：

> 哪一行是 add_node？哪一行是 add_edge？状态里有哪些字段？如果要用条件边让 `greet` 能重复执行，需要改哪里？

---

## 十一、下一篇预告

**先导 07 · 中间件抽象**

现在你知道"节点"和"边"了。但 DeerFlow 最核心的抽象是**中间件** —— 37 层，挂在模型和工具调用的前后。

下一篇讲清楚：中间件有哪些"钩子"、什么时候触发、以及那个最重要的概念 —— **state vs request**（"改这次请求"和"改存档"的区别）。

**这是理解 DeerFlow 的一把钥匙。**
