# 先导 05 · LangChain：它到底提供什么

> **你现在的困惑**：`use: langchain_openai:ChatOpenAI` 这行配置到底在干嘛？为什么不直接调 API？LangChain 是不是必须用？
> **学完你能**：理解 Agent 开发为什么需要框架，以及 LangChain 和 LangGraph 的分工。
> 预计：45 分钟读 + 15 分钟练

---

## 一、先看"不用框架"会怎样

假设你要写一个"让 AI 回答问题"的功能。

**直接调 OpenAI**：

```python
import openai
client = openai.OpenAI(api_key="sk-...")

resp = client.chat.completions.create(
    model="gpt-4o",
    messages=[
        {"role": "system", "content": "你是一个助手"},
        {"role": "user", "content": "你好"},
    ],
)
print(resp.choices[0].message.content)
```

能用。**但如果想换成 Claude**：

```python
import anthropic
client = anthropic.Anthropic(api_key="sk-...")

resp = client.messages.create(
    model="claude-...",
    system="你是一个助手",              # <- system 是【单独的参数】！
    messages=[
        {"role": "user", "content": "你好"},   # <- messages 里【不能有 system】
    ],
    max_tokens=1024,                   # <- 必填！
)
print(resp.content[0].text)           # <- 取值方式也变了
```

**发现了吗？两个厂商的"消息格式"和"调用方式"完全不一样**：

| | OpenAI | Anthropic |
|---|---|---|
| system 消息放哪 | messages 里的一条 | **独立的参数** |
| 必填参数 | 基本没有 | **max_tokens 必填** |
| 取回复文本 | `resp.choices[0].message.content` | `resp.content[0].text` |
| 工具调用格式 | 又一套 | 又一套 |

**支持 3 个厂商 = 3 套代码。支持 17 个 = 17 套。**

而且 DeerFlow 支持 17+ 个 provider。**没有抽象层是不可维护的。**

---

## 二、LangChain 提供的三样东西

LangChain 的核心价值就三个字：**统一接口**。

### 2.1 统一的模型接口（ChatModel）

所有厂商的模型，都包装成同一个"形状"：

```python
from langchain_openai import ChatOpenAI

model = ChatOpenAI(model="gpt-4o", api_key="...")
result = model.invoke("你好")           # 所有模型都是 .invoke(...)
print(result.content)                   # 所有返回值都是 .content
```

换成 Claude 只需要改一行：

```python
from langchain_anthropic import ChatAnthropic

model = ChatAnthropic(model="claude-...", api_key="...")
result = model.invoke("你好")           # ← 调用方式完全一样
print(result.content)                   # ← 取值方式也完全一样
```

**这就是 DeerFlow 那行配置的本质**：

```yaml
use: langchain_openai:ChatOpenAI
```

它的意思是："**到 `langchain_openai` 这个包里，拿 `ChatOpenAI` 这个类来当模型。**"

（这种写法叫"反射解析" —— 用字符串指定类路径，程序按需去 import 它。好处是改配置就能换实现，不用改代码。）

### 2.2 统一的消息格式（Messages）

LangChain 定义了**四种标准消息**，所有模型/工具都用它们：

| 类 | 谁说的 | 例子 |
|---|---|---|
| `SystemMessage` | **系统**（最高优先级指令） | "你是一个严谨的助手" |
| `HumanMessage` | **人类**（用户） | "帮我查一下天气" |
| `AIMessage` | **AI**（模型回复） | "好的，我这就查" |
| `ToolMessage` | **工具**（工具执行结果） | "北京今天晴，25 度" |

**这四种消息是 Agent 世界的通用语言。** 你在 DeerFlow 代码里会到处看到它们：

```python
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

# DeerFlow 的代码里就有
ledger_message = HumanMessage(content=ledger, additional_kwargs={"hide_from_ui": True})
```

**为什么要分四种，而不是一个 `dict`？**

因为：
1. **不同角色对模型的意义不同** —— system 是"必须遵守的规则"，human 是"用户的要求"，优先级完全不同
2. **消息需要有附加信息** —— 比如 `tool_calls`（AI 请求调用哪些工具）、`tool_call_id`（这个结果是回答哪次调用的）
3. **类型安全** —— 用类而不是字典，写错了编辑器和 Pydantic 能发现

### 2.3 统一的工具定义（Tools）

**工具（Tool）** 是"给模型用的函数"。

```python
from langchain_core.tools import tool

@tool
def get_weather(city: str) -> str:
    """查询某个城市的天气。"""
    return f"{city} 今天晴，25 度"
```

注意三件事：

| 部分 | 作用 |
|---|---|
| `@tool` 装饰器 | 把普通函数变成"工具对象" |
| `city: str` | 参数类型 —— 会变成给模型看的 JSON schema |
| **`"""查询某个城市的天气。"""`** | **文档字符串 —— 这是给模型看的说明书！** |

> 📌 **这一点极其重要**：函数的**注释**是写给模型看的。模型靠它判断"什么时候该用这个工具"。
>
> 所以 DeerFlow 里工具的描述写得非常详细（比如 `bash` 工具会提示"请把长驻进程放到后台"），**那不是给人看的文档，是给模型的操作指南**。

---

## 三、模型"调用工具"到底是怎么发生的

这是初学 Agent 最容易误解的一点。

**模型不能真的执行你的函数。** 它只会**输出一段结构化文本**，说"我想调用 get_weather，参数是 city=北京"。

真实过程是：

```
1. 你把「工具清单 + 每个工具的说明书」一起发给模型
2. 模型回复一个 AIMessage，里面带 tool_calls：
     {"name": "get_weather", "args": {"city": "北京"}, "id": "call_abc"}
3. 【你的代码】看到 tool_calls，去真的执行 get_weather("北京")
4. 【你的代码】把结果包成一个 ToolMessage，id 是 call_abc
5. 把结果再发给模型
6. 模型看到结果，给出最终回答
```

**"执行工具"这件事永远是你的代码在做，模型只负责"说要调什么"。**

而且第 3 步和第 4 步之间有个规矩：**ToolMessage 的 `tool_call_id` 必须和 AIMessage 里的 `id` 对上** —— 因为模型可能一次请求调多个工具，得知道"这个结果是回答哪一次的"。

> 💡 **这解释了 DeerFlow 里的一堆设计**：
> - DeerFlow 有一个专门的中间件 `DanglingToolCallMiddleware`，作用就是"给没有响应的 tool_call 补占位消息" —— 因为如果第 4 步没做，历史里就有个悬空的调用，严格厂商会报错
> - 而"剥离 tool_calls 时必须同步原始元数据"，也是因为消息之间必须自洽

---

## 四、⭐ LangChain 和 LangGraph 是什么关系

**这是初学者最容易混淆的地方，必须说清。**

```
LangChain  = 零件箱（模型、消息、工具）
LangGraph  = 装配图纸（怎么把这些零件组织成一个会循环、会记忆的流程）
```

**更准确地说**：

| | LangChain | LangGraph |
|---|---|---|
| 提供什么 | **部件**：统一的模型接口、消息类型、工具定义 | **编排**：把多个步骤连成流程图 |
| 解决什么 | "怎么和不同厂商的模型说话" | "怎么让 AI 多步循环地完成任务" |
| 一句话 | **和模型对话的 SDK** | **让 Agent 跑起来的引擎** |

**它们的关系**：

```
       LangGraph（编排层）
            |
            |  用 LangChain 的零件
            v
       LangChain（部件层）
        /    |    \
    ChatModel  Messages  Tools
        |         |        |
        v         v        v
     OpenAI   （通用格式）  你的函数
     Anthropic
     Google
```

**DeerFlow 两个都用**，而且分工明确：

```
harness/models/factory.py     -> 用 LangChain 建模型（ChatOpenAI 等）
harness/agents/thread_state.py -> 用 LangChain 的消息类型（AIMessage 等）
harness/agents/lead_agent/agent.py -> 用 LangGraph 编译整个图
```

> 💡 **一个判断方法**：
> 看到 `from langchain_xxx import ...` → 这是**部件**
> 看到 `from langgraph.xxx import ...` → 这是**编排**
>
> 在 DeerFlow 里搜这两个前缀，你就能看出每个文件属于哪一层。

---

## 五、DeerFlow 用了 LangChain 的哪些部分

| LangChain 的东西 | DeerFlow 里的用途 |
|---|---|
| `ChatOpenAI` / `ChatAnthropic` 等 | 统一 17+ 个模型厂商 |
| `SystemMessage`/`HumanMessage`/`AIMessage`/`ToolMessage` | 所有消息流转 |
| `@tool` / `BaseTool` | 工具定义 |
| `AgentMiddleware` | ⭐ 37 层中间件的基类 |
| `langchain-mcp-adapters` | 接 MCP 协议的外部工具 |

**注意第 4 行**：`AgentMiddleware` 是 **LangChain 提供的基类**，DeerFlow 只是用了它。所以 DeerFlow 那 37 层中间件的钩子体系（`before_agent`/`wrap_model_call` 等）**是 LangChain 的标准接口**，不是 DeerFlow 自己发明的 —— 这也意味着你学到的这套钩子，在别的 LangChain 项目里能直接用。

---

## 六、你现在的检查清单

1. 不用 LangChain，支持 3 个模型厂商要写几套代码？问题出在哪？
2. LangChain 统一的"三样东西"是什么？
3. 四种标准消息分别是谁说的？为什么不用一个普通字典？
4. 工具函数上的**文档字符串**是给谁看的？为什么这么重要？
5. 模型"调用工具"的真实过程是怎样的？谁在执行函数？
6. `ToolMessage` 的 `tool_call_id` 是干什么的？
7. LangChain 和 LangGraph 的分工是什么？用"零件箱/装配图纸"解释一遍。
8. 怎么从 import 语句判断一个文件属于哪一层？

---

## 七、动手练习（15 分钟）

```powershell
cd D:\self\deer-flow

# 1 看 DeerFlow 依赖了哪些 LangChain 包
Select-String -Path backend\packages\harness\pyproject.toml -Pattern "langchain"

# 2 数一数代码里 langchain 和 langgraph 的出现次数（感受分工）
Write-Output "--- langchain 相关 ---"
Select-String -Path backend\packages\harness\deerflow\**\*.py -Pattern "from langchain" | Measure-Object
Write-Output "--- langgraph 相关 ---"
Select-String -Path backend\packages\harness\deerflow\**\*.py -Pattern "from langgraph" | Measure-Object

# 3 看中间件基类是从哪来的（验证"钩子体系是 LangChain 的"）
Select-String -Path backend\packages\harness\deerflow\agents\middlewares\*.py -Pattern "import AgentMiddleware" | Select-Object -First 3

# 4 看一个真实工具的定义（注意文档字符串）
Get-Content backend\packages\harness\deerflow\tools\builtins\clarification_tool.py -TotalCount 40
```

**做完回答一个问题**：
> 第 2 步两个数字的比例大概是多少？这说明 LangChain 和 LangGraph 哪个被用得更多？

---

## 八、下一篇预告

**先导 06 · LangGraph：Agent 的骨架**

这是**最关键的一篇**。你会看到：

```python
workflow = StateGraph(AgentState)
workflow.add_node("Bull Researcher", bull_fn)
workflow.add_conditional_edges("Bull Researcher", should_continue_debate, ...)
graph = workflow.compile()
```

**节点、边、状态、条件边、checkpoint —— 这五个概念构成了 Agent 的骨架。**

下一篇把这些零件装配成一台会自己循环的机器。
