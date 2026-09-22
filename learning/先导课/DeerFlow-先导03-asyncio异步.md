# 先导 03 · asyncio：异步与并发

> **你现在的困惑**：为什么 DeerFlow 几乎每个函数前面都有 `async`？`await` 到底在干什么？
> **学完你能**：读懂所有 `async def` 函数，理解 DeerFlow 那条"绝不能阻塞事件循环"的铁律。
> 预计：50 分钟读 + 20 分钟练

---

## 一、先讲一个餐厅的故事

假设餐厅里**只有一个服务员**。

**同步模式**：

```
1 号桌点菜  ->  服务员把单子送进厨房  ->  【站在厨房门口等菜做好】
            ->  端给 1 号桌  ->  再去 2 号桌点菜  ->  【又站着等】...
```

**异步模式**：

```
1 号桌点菜  ->  服务员把单子送进厨房  ->  【立刻去 2 号桌】
2 号桌点菜  ->  送进厨房  ->  【立刻去 3 号桌】
...
谁的菜好了，厨房喊一声  ->  服务员去端那一桌
```

**关键洞察：异步不是让服务员干活更快，而是让他"在等待的时候去干别的"。**

厨师做菜要 10 分钟，这 10 分钟里服务员**本来什么都干不了**。异步就是把这 10 分钟利用起来。

---

## 二、程序里的"等待"

程序的操作可以分成两类：

| 类型 | 例子 | CPU 在干什么 |
|---|---|---|
| **CPU 密集** | 算数学题、压缩文件、图像处理 | **一直在忙** |
| **IO 密集** | 网络请求、读文件、查数据库 | **大部分时间在等** |

**DeerFlow 里绝大多数是 IO 密集**：

- 调用 LLM 的 API（等几秒到几十秒）
- 读写文件
- 查数据库
- 调外部工具（搜索、爬网页）

**IO 密集 = 大量时间花在"等"，所以异步收益极大。**

---

## 三、同步代码的问题

```python
import requests, time

def get_price(symbol):
    r = requests.get(f"https://api.example.com/{symbol}")   # 这里要等 2 秒
    return r.json()

start = time.time()
get_price("AAPL")     # 等 2 秒
get_price("GOOG")     # 等 2 秒
get_price("MSFT")     # 等 2 秒
print(time.time() - start)      # 输出 6 秒左右
```

**6 秒 = 三个 2 秒相加。** 因为在"等 AAPL 的数据回来"那 2 秒里，程序**完全卡住**，什么都做不了。

---

## 四、异步代码：同样的三件事，2 秒做完

```python
import httpx, asyncio

async def get_price(symbol):
    async with httpx.AsyncClient() as c:
        r = await c.get(f"https://api.example.com/{symbol}")
        return r.json()

async def main():
    results = await asyncio.gather(
        get_price("AAPL"),
        get_price("GOOG"),
        get_price("MSFT"),
    )
    return results
```

**总耗时约 2 秒** —— 因为三个请求是**同时在等**的。

---

## 五、语法逐个拆解

### 5.1 `async def`：定义"协程函数"

```python
async def get_price(symbol):
    ...
```

**注意一个反直觉的地方**：调用一个 `async def` 函数，它**不会立刻执行**：

```python
result = get_price("AAPL")
print(result)      # 输出：<coroutine object get_price at 0x...>
                   # 不是价格！是一个"协程对象"
```

**你可以把它理解成"一张待办便签"** —— 函数体还没有执行，只是打包好了。

要真正执行它，必须：
- 用 `await` 等它（在另一个 async 函数里）
- 或者交给 `asyncio.gather` / `asyncio.run` 去跑

### 5.2 `await`：让出控制权的地点

```python
r = await c.get(url)
```

`await` 的含义是：**"这里要等，我先歇着，让别人去跑。"**

**这是整个异步机制的核心。** 程序执行到 `await` 时：
1. 把当前这个协程挂起
2. 控制权交还给**事件循环**（见下一节）
3. 事件循环去找别的能跑的协程
4. 等这个 `await` 的东西好了，再回来继续

### 5.3 `asyncio.gather`：一起跑

```python
results = await asyncio.gather(
    get_price("AAPL"),
    get_price("GOOG"),
    get_price("MSFT"),
)
```

把三个协程**同时**交给事件循环，全部完成后一次性返回结果。

> 💡 **一个常见的困惑**：
> `await asyncio.gather(a, b, c)` 和 `await a; await b; await c` 的区别是什么？
> 前者是"三个一起跑，等最慢的"，后者是"一个跑完再跑下一个"。**效果就是 2 秒 vs 6 秒的差别。**

---

## 六、事件循环：那个看不见的调度员

**事件循环（event loop）** 是异步的大脑。它就是一个循环，反复做这件事：

```
while 还有事情没做完:
    找出所有【可以继续跑】的协程
    让它们跑到下一个 await 为止
    如果有协程在等 IO，就把控制权让给别人
```

**用一个比喻**：

```
事件循环 = 餐厅的领班
协程     = 服务员
await    = 服务员说"我这桌的菜还在做，我先去帮别人"
领班     = 记下"1 号桌在等菜"，然后指派这个服务员去做别的
菜好了   = 领班通知服务员"1 号桌的菜好了"
```

**同一时刻只有一个协程在"真正执行"**（单线程），但因为大家都在"等 IO"，所以整体吞吐量很高。

> ⚠️ **这一点很重要，也是很多人误解的地方**：
> asyncio **不是多线程**，它只有一个线程在跑。
> 它快是因为"等待时切换去做别的"，而不是"同时用多个 CPU"。
> 所以：**IO 密集 → 异步收益巨大；CPU 密集 → 异步没用**（该用多进程）。

---

## 七、⭐ 最重要的铁律：不要阻塞事件循环

这是 DeerFlow 里反复出现的一条规则，也是你看代码时最该注意的一点。

### 7.1 什么是"阻塞"

```python
# 错误示范
async def bad():
    time.sleep(5)        # 灾难！

# 正确示范
async def good():
    await asyncio.sleep(5)   # 没问题
```

**这两个看起来几乎一样，但后果天差地别。**

| | `time.sleep(5)` | `await asyncio.sleep(5)` |
|---|---|---|
| 做什么 | 让**整个线程**睡 5 秒 | 只让**当前协程**挂起 5 秒 |
| 其他协程 | **全部卡住，不能跑** | 正常跑 |
| 结果 | 网站 5 秒无响应 | 无影响 |

**为什么 `time.sleep` 是灾难？** 因为它**不让出控制权** —— 事件循环在等这个函数返回，而它在死睡 5 秒。这 5 秒里：

```
其他所有用户的请求
其他所有正在跑的 Agent
定时任务
全部停摆
```

**这不是"慢一点"，是"整站卡死 5 秒"。**

### 7.2 更隐蔽的情况：同步的网络/文件操作

```python
async def bad():
    r = requests.get(url)          # 阻塞！
    data = open("big.json").read() # 阻塞！
    db.execute("SELECT ...")       # 阻塞！
```

`requests`、普通的 `open()` 读大文件、同步的数据库驱动 —— **它们都是同步 API，都会阻塞事件循环**。

### 7.3 DeerFlow 的对策：两条

**① 有一整套测试专门抓这个**

仓库里有 `backend/tests/blocking_io/` 目录和 `Blockbuster` 库，会在测试时**真的检测**有没有在事件循环里做阻塞操作，做了就直接让测试失败。

还有一个技能 `.agent/skills/blocking-io-guard/` 专门给开发者用。

**② 用 `asyncio.to_thread` 把阻塞操作挪走**

```python
# 把同步函数丢到另一个线程去跑，不占用事件循环
result = await asyncio.to_thread(blocking_function, arg1, arg2)
```

`to_thread` 的意思是："这个函数是同步的、会阻塞，请把它放到**另一个线程**去执行，我在这里 await 等它。" 这样事件循环就能继续服务别人。

**在 DeerFlow 里你会经常看到这个写法**：

> Gateway memory 路由用 `asyncio.to_thread` 卸载同步管理契约，这样后端文件或 HTTP IO 不会跑在 ASGI 事件循环上。

---

## 八、ContextVar：DeerFlow 反复踩的坑

### 8.1 什么是 ContextVar

`ContextVar`（Context Variable，上下文变量）可以理解成 **"当前任务的随身便签"**。

它的特点是：

| 场景 | 是否有效 |
|---|---|
| 同一个 async 任务链里 | ✅ 有效 |
| 这个任务 await 出去又回来 | ✅ 有效（保持在同一个上下文） |
| **换到另一个线程** | ❌ **丢了** |
| **换到另一个事件循环** | ❌ **丢了** |

DeerFlow 用它在整个请求链路里传递"当前用户是谁""当前 trace id 是多少"这类信息 —— 因为这些信息**没有作为参数一层层传下去**。

### 8.2 一个真实的坑（DeerFlow 源码里的注释）

这是 `agents/middlewares/memory_middleware.py` 的原文注释：

```python
# Capture user_id at enqueue time while the request context is still alive.
# threading.Timer fires on a different thread where ContextVar values are not
# propagated, so we must store user_id explicitly in ConversationContext.
user_id = resolve_runtime_user_id(runtime)
```

**翻译成大白话**：

> 我们要把这次对话排队等一会儿再处理（用 `threading.Timer` 定时器）。
> **但定时器会跑在另一个线程上，ContextVar 传不过去。**
> 所以必须**趁着现在上下文还活着**，把 `user_id` 抄下来存好。

**这就是为什么 DeerFlow 里到处是 `resolve_runtime_user_id(runtime)`、`resolve_trace_id(...)` 这类函数** —— 它们是**在边界上把"上下文里的东西"变成"实实在在的数据"**，因为过了这个边界，上下文就没了。

> 📌 **记住这条规律**：
> **只要跨越线程或事件循环，"随身便签"就作废，必须提前把值抄成普通变量传过去。**
>
> DeerFlow 的子智能体跑在一个独立的事件循环上，就必须靠"复制上下文"跨过这个边界 —— 那就是这条规律的复杂版本。

---

## 九、DeerFlow 里的真实用法

你会在这三个地方反复看到 asyncio：

| 场景 | 写法 | 说明 |
|---|---|---|
| **几乎所有后端函数** | `async def` | 因为都要做 IO（调 LLM、读写文件） |
| **卸载阻塞操作** | `await asyncio.to_thread(...)` | 同步的库调用 |
| **独立事件循环** | 另起一个循环 + 一个线程 | 长任务不能占着主循环 |

看 DeerFlow 的一个真实接口，现在你能读懂了：

```python
@router.post("/{thread_id}/runs/stream")
async def stream_run(...) -> StreamingResponse:
    bridge = get_stream_bridge(request)
    record = await start_run(...)          # 等 run 创建完成
    return StreamingResponse(sse_consumer(...))
```

- `async def`：这个接口会做 IO，所以是异步的
- `await start_run(...)`：创建 run 可能要查数据库、写文件，等它
- 等待期间，事件循环去服务别的请求

---

## 十、你现在的检查清单

1. 异步让程序变快的原理是什么？（提示：不是"算得更快"）
2. `async def` 定义的函数，直接调用会执行吗？得到什么？
3. `await` 在做什么？
4. `asyncio.gather(a, b, c)` 和 `await a; await b; await c` 的区别？
5. asyncio 是多线程吗？CPU 密集的任务适合用它吗？
6. `time.sleep(5)` 和 `await asyncio.sleep(5)` 差在哪？为什么前者是灾难？
7. `asyncio.to_thread` 解决什么问题？
8. ContextVar 在什么情况下会"丢"？DeerFlow 怎么应对？

---

## 十一、动手练习（20 分钟）

```powershell
cd D:\self\deer-flow

# 1 数一数有多少异步函数（感受一下规模）
Select-String -Path backend\**\*.py -Pattern "^\s*(async def|    async def)" | Measure-Object

# 2 找 to_thread 的用法（把阻塞操作挪走的证据）
Select-String -Path backend\**\*.py -Pattern "asyncio.to_thread" | Measure-Object

# 3 看那条"不要阻塞"的测试套件长什么样
Get-ChildItem backend\tests\blocking_io -Filter *.py | Select-Object -First 8 -ExpandProperty Name

# 4 读那段讲 ContextVar 的注释原文
Select-String -Path backend\packages\harness\deerflow\agents\middlewares\memory_middleware.py -Pattern "ContextVar" -Context 2,2
```

**做完回答一个问题**：
> 第 2 步的结果有多少个？这说明了什么？（提示：如果很多，说明 DeerFlow 大量使用了同步库）

---

## 十二、下一篇预告

**先导 04 · FastAPI：一个请求怎么进来**

你会遇到这个：

```python
@router.post("/{thread_id}/runs", response_model=RunResponse)
@require_permission("runs", "create", owner_check=True, require_existing=True)
async def create_run(thread_id: ThreadId, body: RunCreateRequest, request: Request) -> RunResponse:
```

**这一堆装饰器是什么？FastAPI 怎么知道哪个 URL 对应哪个函数？`request` 参数是从哪来的？**

下一篇讲完，DeerFlow 里那些接口你就能逐行读懂了。
