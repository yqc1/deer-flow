# 先导 02 · Pydantic：数据契约

> **你现在的困惑**：为什么代码里到处是 `BaseModel`？`assistant_id: str | None = Field(...)` 这种写法是什么？
> **学完你能**：读懂 DeerFlow 里所有的请求模型和配置模型。
> 预计：45 分钟读 + 20 分钟练

---

## 一、先从一个问题开始

Python 有一个"坑"，很多人写了一阵子才会意识到：

```python
def greet(name):
    return "你好 " + name

greet("张三")     # -> "你好 张三"   正常
greet(123)        # -> 报错？         不，会得到 "你好 123"
greet(None)       # -> 报错？         不，会得到 "你好 None"
greet()           # -> 报错：缺少参数  这个才会报错
```

**Python 不会检查你传进来的东西对不对。** 它只检查"参数个数对不对"。

**这在 Web 服务里是灾难**。想象一下：

```
用户发来一个请求（JSON 格式）：
{ "assistant_id": "lead_agent", "input": "帮我查天气" }

程序拿到这个字典，然后写：
    body["input"]["messages"]        <- 假设 input 里有个 messages
                                   <- 实际 input 是个字符串！
                                   <- 运行时崩在第 500 行，日志里只有一句
                                      "TypeError: string indices must be integers"
```

**问题在于：错误发生的地方，离错误真正的原因很远。** 排查起来极其痛苦。

---

## 二、Python 的"类型注解"：一个反直觉的事实

Python 提供了一种写法，看起来像是类型检查：

```python
def greet(name: str) -> str:
    return "你好 " + name
```

`name: str` 表示"name 应该是个字符串"，`-> str` 表示"返回值应该是字符串"。

**但是！Python 运行时根本不检查这些注解。** 下面这段代码照样能跑：

```python
greet(123)        # 不报错
greet(["a", "b"]) # 也不报错
```

> 💡 **为什么会这样？**
> Python 的设计哲学是"灵活优先"。类型注解只是一个**可选的说明**，不是强制约束。

**那这些注解有什么用？**

| 用途 | 谁在用 |
|---|---|
| 编辑器提示 | VS Code / PyCharm 能告诉你"这里应该传字符串" |
| 代码可读性 | 人读代码时知道该传什么 |
| **给第三方库用** | ⭐ **Pydantic 就是靠它们做校验的** |

**记住这句话：类型注解本身不生效，但它可以被"激活"。**

---

## 三、Pydantic 就是那个"激活器"

Pydantic 是一个第三方库，作用是：**让类型注解真正生效**。

### 3.1 最简单的例子

```python
from pydantic import BaseModel

class User(BaseModel):
    name: str
    age: int
```

就这四行，你已经得到了一个**会自我保护的数据结构**：

```python
u1 = User(name="张三", age=25)      # 通过
u2 = User(name="张三")               # 报错：age 字段缺失
u3 = User(name="张三", age="abc")   # 报错：age 不是整数
u4 = User(name="张三", age="25")    # 通过！自动把 "25" 转成 25
u5 = User(name="张三", age=25, x=1) # 默认通过（多出的字段被忽略，可配置成报错）
```

### 3.2 它做了三件事

| 能力 | 说明 |
|---|---|
| **校验** | 类型不对就报错 |
| **转换** | 能自动转的就转（`"25"` → `25`），转不了才报错 |
| **报错** | 错误信息是人话，还告诉你是哪个字段、第几层 |

**报错信息长这样**（这是它最大的价值之一）：

```
age
  Input should be a valid integer, unable to parse string as an integer
  [type=int_parsing, input_value='abc', input_type=str]
```

**对比一下不用 Pydantic 时你会拿到的报错**：

```
TypeError: string indices must be integers
```

一个是"age 字段应该是整数"，一个是"字符串下标必须是整数" —— 后者你根本不知道指的是哪。

---

## 四、看 DeerFlow 的真实模型

现在你能读懂这个了 —— 它就在 `backend/app/gateway/run_models.py:29`：

```python
class RunCreateRequest(BaseModel):
    """Validated run request used by both HTTP and internal launch paths."""

    model_config = ConfigDict(extra="forbid")

    assistant_id: str | None = Field(default=None, description="Agent / assistant to use")
    input: dict[str, Any] | None = Field(default=None, description="Graph input (e.g. {messages: [...]})")
    stream_subgraphs: bool = Field(default=False, description="Include subgraph events")
    on_disconnect: Literal["cancel", "continue"] = Field(default="cancel", ...)
    multitask_strategy: Literal["reject", "rollback", "interrupt"] = Field(default="reject", ...)

    @model_validator(mode="before")
    @classmethod
    def lift_context_conversation_references(cls, data: Any) -> Any:
        ...
```

**逐行拆解：**

| 写法 | 含义 |
|---|---|
| `class RunCreateRequest(BaseModel)` | 继承 Pydantic 的基类 = 声明"这是一个数据契约" |
| `model_config = ConfigDict(extra="forbid")` | **多出来的字段直接报错**（而不是默默忽略） |
| `assistant_id: str \| None` | 要么是字符串，要么是空（`\|` 是"或者"的意思） |
| `= Field(default=None, description="...")` | 默认值 + **给文档用的说明** |
| `stream_subgraphs: bool = Field(default=False)` | 布尔值，默认 False（这种简单情况不用写 Field 也行） |
| `Literal["cancel", "continue"]` | **只能是这两个字符串之一**，别的不行 |
| `@model_validator(mode="before")` | 自定义校验逻辑，在字段校验**之前**跑 |

### 4.1 三个值得单独讲的点

**① `extra="forbid"` 为什么重要**

默认情况下，Pydantic **忽略**不认识的字段。DeerFlow 选择**报错**。

为什么？因为**静默忽略会让"写错字段名"变成一个看不见的 bug**：

```
用户想传 "assistant_id"，手滑写成 "assistent_id"
默认行为：忽略，用默认值 -> 用户以为生效了，其实没有
forbid： 报错 "Extra inputs are not permitted" -> 立刻发现
```

**注意 DeerFlow 的注释里反复出现 "Compatibility placeholder"（兼容占位符）** —— 比如 `webhook: None`、`on_completion: None`。这些字段是 LangGraph SDK 会发过来的，但 DeerFlow 不支持。它们被显式声明成"必须是 None"，这样：

- 如果 SDK 发来 `null` → 通过（正常）
- 如果真有客户端想用这个功能发了别的值 → **报错**（而不是默默不支持）

**这是"宁可报错也不要静默做错事"的典型。**

**② `Literal`：把"字符串"收窄成"选项"**

```
on_disconnect: Literal["cancel", "continue"]
```

如果只写 `str`，用户可以传 `"cancel"`、`"Cancel"`、`"停止"`、`"whatever"` —— 程序后面要写一堆 if 判断。

用 `Literal` 就等于说："这个字段只有这两个合法值。" 校验自动完成，后续代码可以放心。

**③ `@model_validator`：跨字段的规则**

单个字段的校验用类型就够了。但有些规则**涉及多个字段**，比如：

> "如果传了 A，就不能同时传 B" —— 这是跨字段规则。

`@model_validator` 就是干这个的。DeerFlow 那段代码做的事是：**如果客户端把 `conversation_references` 放在 `context` 里传进来，就在校验前把它"抬"到顶层**，这样它和其他字段享受同样的校验规则和错误位置。

---

## 五、为什么 DeerFlow 到处用它（对照）

### 5.1 不用 Pydantic 会怎样

```python
def create_run(body: dict):
    # 每个字段都要手工检查
    assistant_id = body.get("assistant_id")
    if assistant_id is not None and not isinstance(assistant_id, str):
        return {"error": "assistant_id must be a string"}, 400
    input_data = body.get("input")
    if input_data is not None and not isinstance(input_data, dict):
        return {"error": "input must be an object"}, 400
    mode = body.get("on_disconnect", "cancel")
    if mode not in ("cancel", "continue"):
        return {"error": "on_disconnect must be cancel or continue"}, 400
    ...
    # 还有 20 个字段，这个函数 200 行
```

**问题**：
1. 每个接口都要重写一遍
2. 错误格式不统一
3. 文档和代码会不同步（改了代码忘了改文档）

### 5.2 用了 Pydantic

```python
@router.post("/{thread_id}/runs")
async def create_run(thread_id: ThreadId, body: RunCreateRequest, request: Request):
    ...    # 这里可以直接信任 body，因为进来之前已经校验过了
```

**收益**：

| 收益 | 说明 |
|---|---|
| **校验集中在边界** | 请求进门时检查一次，房间里可以信任数据 |
| **错误自动变成 HTTP 422** | FastAPI 自动处理，不用写代码 |
| **自动生成 API 文档** | `description` 会变成在线文档里的字段说明 |

> 📌 **这是后端设计里一条通用的原则**：
> **在系统的边界做校验，内部代码信任数据。**
> 如果内部每一层都要重新检查"这个字段是不是字符串"，那是巨大的浪费。

---

## 六、DeerFlow 里 Pydantic 的三个用途

不只在 API 层，它出现在三个地方：

| 用途 | 例子 |
|---|---|
| **① API 请求/响应** | `RunCreateRequest`、`RunResponse` |
| **② 全部配置** | `AppConfig` 和 `config/` 里的 53 个配置模块 |
| **③ LLM 的结构化输出** | 让模型按固定格式返回（比如"评估结果必须是这几个类型之一"） |

**第 ② 个特别值得注意**：你的 `config.yaml` 写错一个字，启动时就会报错并告诉你是哪一行哪个字段 —— 这就是 Pydantic 在校验配置。

**第 ③ 个是让模型按固定格式返回**：`/goal` 的评估器必须返回一个**带类型的 blocker**（五选一），这个"五选一"就是靠 Pydantic（或类似的 schema 机制）约束的。

---

## 七、你现在的检查清单

1. Python 的类型注解**运行时会不会检查**？那它有什么用？
2. Pydantic 做了哪三件事？
3. `BaseModel` 和普通 `class` 的差别是什么？
4. `extra="forbid"` 在防什么？为什么 DeerFlow 要开它？
5. `Literal["cancel", "continue"]` 比 `str` 好在哪？
6. "在边界校验，内部信任数据" —— 为什么这是好设计？
7. DeerFlow 里 Pydantic 出现在哪三个地方？

---

## 八、动手练习（20 分钟）

```powershell
cd D:\self\deer-flow

# 1 看有多少个数据模型（BaseModel 的子类）
Select-String -Path backend\**\*.py -Pattern "class \w+\(BaseModel\)" | Measure-Object

# 2 看完整的请求模型
Get-Content backend\app\gateway\run_models.py -TotalCount 80

# 3 找一个配置模型，看它怎么描述自己
Get-Content backend\packages\harness\deerflow\config\model_config.py
```

**做完回答一个问题**：
> `model_config.py` 里的字段用了哪些你刚学的写法？（`Field`、`Literal`、默认值、`| None`……）

---

## 九、下一篇预告

**先导 03 · asyncio：异步与并发**

你会遇到这个：

```python
async def stream_run(...):
    record = await start_run(...)
    return StreamingResponse(sse_consumer(...))
```

**`async` 和 `await` 到底在干什么？为什么 DeerFlow 几乎每个函数前面都有 `async`？**

下一篇用餐厅服务员的比喻讲清楚：事件循环、协程、以及 DeerFlow 里那个"绝不能阻塞事件循环"的铁律。
