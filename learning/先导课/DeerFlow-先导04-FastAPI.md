# 先导 04 · FastAPI：一个请求怎么进来

> **你现在的困惑**：`@router.post(...)` 是什么？`request` 参数从哪来的？函数名和 URL 怎么对应上的？
> **学完你能**：读懂 `backend/app/gateway/` 下的所有接口 —— 也就是 DeerFlow 对外的全部 API。
> 预计：50 分钟读 + 20 分钟练

---

## 一、Web 框架解决什么问题

先看没有框架时你要做什么：

```
1. 监听一个端口（比如 8001），等别人连过来
2. 收到一堆原始字节，自己解析 HTTP 协议
3. 从里面找出：请求方法（GET/POST）、路径（/api/threads）、请求体（JSON）
4. 把 JSON 解析成字典
5. 根据路径判断该调用哪个函数
6. 把返回值转成 JSON，套上 HTTP 响应头，发回去
7. 出错时组装错误响应
```

**这七步每一步都能写错，而且和你的业务毫无关系。**

FastAPI 就是把这些全包了，让你只写第 5 步。

---

## 二、最小的 FastAPI 应用

```python
from fastapi import FastAPI

app = FastAPI()

@app.get("/hello")
def hello():
    return {"msg": "你好"}
```

**启动后访问 `http://localhost:8000/hello`**，你会收到 `{"msg": "你好"}`。

上面那七步，FastAPI 全做了。

---

## 三、`@app.get("/hello")` 是什么

这个语法叫**装饰器（decorator）**，是 Python 的一个特性。

### 3.1 装饰器的本质

`@xxx` 写在函数上面，意思是"**把这个函数交给 xxx 处理一下**"。

```python
@app.get("/hello")          # <- 这一行
def hello():
    return {"msg": "你好"}
```

**它等价于**：

```python
def hello():
    return {"msg": "你好"}

hello = app.get("/hello")(hello)    # 把函数传给 app.get("/hello")，拿回新东西
```

### 3.2 在这里它做了两件事

`app.get("/hello")` 的意思是：

```
1. 告诉 app："当有人用 GET 方法访问 /hello 这个路径时，"
2. "请调用这个函数，并把返回值当作响应内容"
```

**所以装饰器在这里的作用是"注册路由"** —— 把 URL 和函数绑定起来。

常见的方法装饰器：

| 装饰器 | 对应 HTTP 方法 | 用途 |
|---|---|---|
| `@app.get(...)` | GET | 读取数据 |
| `@app.post(...)` | POST | 创建/提交数据 |
| `@app.put(...)` | PUT | 替换 |
| `@app.delete(...)` | DELETE | 删除 |

---

## 四、三种获取输入的方式

FastAPI 会**根据参数的类型和名字**自动决定从哪里取值。这是它最聪明的地方。

### 4.1 路径参数：URL 里的变量

```python
@app.get("/users/{user_id}")
def get_user(user_id: int):         # <- 名字和 {user_id} 一致
    return {"id": user_id, "type": type(user_id).__name__}
```

```
访问 /users/42   ->  FastAPI 从 URL 里取出 "42"
                   因为注解是 int，自动转成数字 42
                   然后调用 get_user(42)

访问 /users/abc  ->  自动返回 422 错误
                   "Input should be a valid integer"
```

**注意**：路径参数本来是**字符串**（URL 里的一切都是文本），是**类型注解让它变成了整数**。这就是先导 02 讲的 Pydantic 机制在起作用。

### 4.2 请求体：POST 过来的 JSON

```python
from pydantic import BaseModel

class RunRequest(BaseModel):
    assistant_id: str
    input: dict | None = None

@app.post("/runs")
def create_run(body: RunRequest):     # <- 参数是 Pydantic 模型
    return {"assistant": body.assistant_id}
```

**FastAPI 看到参数类型是 `BaseModel` 的子类，就知道"从请求体里取 JSON 并校验"**。

如果你发一个不合法的请求体，FastAPI 自动返回 422 + 详细的字段级错误 —— **你一行校验代码都不用写**。

### 4.3 特殊参数：`Request` 和查询参数

```python
from fastapi import Request

@app.post("/runs")
def create_run(body: RunRequest, request: Request):
    # request 是 FastAPI 认识的"特殊类型"，它会把整个请求对象塞进来
    user = getattr(request.state, "user", None)     # 读中间件塞进去的东西
    return {"user": str(user)}
```

**这就是你在 DeerFlow 里看到的 `request` 参数的来源** —— 它不是从 URL 也不是从 JSON 来的，而是 FastAPI 提供的"整个请求的上下文对象"。

普通的查询参数（URL 里 `?key=value` 的部分）则是这样：

```python
@app.get("/search")
def search(keyword: str, limit: int = 10):     # 简单类型的参数 = 查询参数
    ...
# 访问 /search?keyword=hello&limit=5
```

---

## 五、`APIRouter`：把路由分文件管理

**问题**：如果一个项目有 34 个接口，全写在一个 `app.py` 里会撑爆。

**解法**：用 `APIRouter` 分组。

```python
# 文件：routers/thread_runs.py
from fastapi import APIRouter

router = APIRouter()                    # 注意这里是 router，不是 app

@router.post("/{thread_id}/runs")
async def create_run(thread_id: str, body: RunCreateRequest):
    ...
```

```python
# 文件：app.py
from fastapi import FastAPI
from app.gateway.routers import thread_runs, runs, skills

app = FastAPI()
app.include_router(thread_runs.router)      # <- 挂上去
app.include_router(runs.router)
app.include_router(skills.router)
...
```

**DeerFlow 的 `app.py` 里就有 34 处 `include_router`** —— 这就是它的 API 全景图。

> 💡 **一个规律**：看一个 FastAPI 项目有哪些功能，先去主文件里数 `include_router`，再去对应文件里看具体的 `@router.xxx`。

---

## 六、中间件：请求进来之前先过几道关

**中间件（middleware）** 是"夹在请求和你的函数之间的东西"。

```
请求  ->  [中间件1] -> [中间件2] -> [中间件3] -> 你的函数
响应  <-  [中间件1] <- [中间件2] <- [中间件3] <- 返回值
```

**比喻**：中间件像大楼门口的安检。每个人进楼都要过，不管你最终去哪个房间。

DeerFlow 的 Gateway 注册了 4 个中间件：

```
TraceMiddleware      - 给每个请求发一个追踪 ID
CORSMiddleware       - 处理跨域请求
CSRFMiddleware       - 防止跨站请求伪造
AuthMiddleware       - 解析"你是谁"
```

它们的注册方式是：

```python
app.add_middleware(AuthMiddleware)
app.add_middleware(CSRFMiddleware)
app.add_middleware(CORSMiddleware, ...)
app.add_middleware(TraceMiddleware)
```

> ⚠️ **一个非常容易搞错的点**：
> **`add_middleware` 是往栈顶插的，所以最后注册的最先执行。**
> 上面这段代码的**真实执行顺序**是：
> `Trace -> CORS -> CSRF -> Auth`
> （跟代码出现的顺序**相反**）

---

## 七、读懂 DeerFlow 的真实接口

现在看 DeerFlow 的一个真实接口：

```python
@router.post("/{thread_id}/runs", response_model=RunResponse)
@require_permission("runs", "create", owner_check=True, require_existing=True)
async def create_run(
    thread_id: ThreadId,
    body: RunCreateRequest,
    request: Request,
    idempotency_key: IdempotencyKeyHeader = None,
) -> RunResponse:
    """Create a background run (returns immediately)."""
    record = await start_run(body, thread_id, request, idempotency_key=...)
    return _record_to_response(record)
```

**逐行翻译**：

| 代码 | 含义 |
|---|---|
| `@router.post("/{thread_id}/runs")` | 当有人向 `/api/threads/abc123/runs` 发 POST 时，调用下面这个函数 |
| `response_model=RunResponse` | 返回值要符合 `RunResponse` 这个模型（自动校验 + 生成文档） |
| `@require_permission(...)` | **DeerFlow 自己写的装饰器**：要求调用者有 `runs:create` 权限，且必须拥有这个 thread |
| `async def` | 这个函数会做 IO，用异步（先导 03） |
| `thread_id: ThreadId` | 从 URL 路径取值。`ThreadId` 是一个带格式校验的自定义类型（必须符合 `^[A-Za-z0-9_-]{1,64}$`） |
| `body: RunCreateRequest` | 从请求体取 JSON，用 Pydantic 校验（先导 02） |
| `request: Request` | FastAPI 塞进来的整个请求对象 |
| `idempotency_key: IdempotencyKeyHeader = None` | 从 HTTP **请求头**里取 `Idempotency-Key`，可选 |
| `await start_run(...)` | 真正的业务逻辑在别处 |
| `return _record_to_response(record)` | 把内部数据结构转成 API 响应格式 |

**注意这个装饰器栈的顺序**：

```
@router.post(...)              <- 最上面，注册路由
@require_permission(...)       <- 下面，做权限检查
async def create_run(...):
```

**Python 装饰器是"从下往上"执行的**：先应用 `require_permission`，再应用 `router.post`。所以权限检查包装在函数外面，请求进来时先检查权限、再执行业务。

---

## 八、免费得到的东西：自动文档

FastAPI 会根据你的类型注解自动生成**交互式 API 文档**。

启动 DeerFlow 的 Gateway 后访问：

```
http://localhost:8001/docs          <- Swagger UI，可以直接在网页上试调接口
http://localhost:8001/openapi.json  <- 机器可读的接口描述
```

**这是 Pydantic 的 `Field(description=...)` 派上用场的地方** —— 你在模型上写的说明，会直接出现在文档里。

> 注意：DeerFlow 可以用 `GATEWAY_ENABLE_DOCS=false` 关掉它（生产环境常这么做，减少暴露面）。

---

## 九、你现在的检查清单

1. 没有 Web 框架时，你要做哪七件事？
2. `@app.get("/hello")` 这个装饰器在做什么？装饰器本质是什么？
3. FastAPI 怎么决定一个参数从哪里取值？（路径/请求体/查询/特殊对象）
4. `APIRouter` 解决什么问题？怎么知道一个 FastAPI 项目有哪些功能？
5. 中间件是什么？为什么说它像"大楼门口的安检"？
6. `add_middleware` 的执行顺序和代码顺序是什么关系？
7. 在 `create_run` 那个例子里，`thread_id`、`body`、`request`、`idempotency_key` 分别从哪里来？
8. 装饰器栈 `@router.post` + `@require_permission` 是哪个先执行？

---

## 十、动手练习（20 分钟）

```powershell
cd D:\self\deer-flow

# 1 数一数 Gateway 挂了多少路由
Select-String -Path backend\app\gateway\app.py -Pattern "include_router" | Measure-Object

# 2 看中间件注册顺序（记住：执行顺序要倒过来读）
Select-String -Path backend\app\gateway\app.py -Pattern "add_middleware"

# 3 看一个完整的接口文件（从最小的开始）
Get-Content backend\app\gateway\routers\runs.py        # 只有 117 行，适合入门

# 4 看 DeerFlow 自己的权限装饰器
Select-String -Path backend\app\gateway\authz.py -Pattern "def require_permission" -Context 0,8
```

**做完回答一个问题**：
> 第 3 步那个文件里，每个接口用了几种参数来源？分别是什么？

---

## 十一、下一篇预告

**先导 05 · LangChain：它到底提供什么**

你会遇到这个配置：

```yaml
models:
  - name: gpt-4o
    use: langchain_openai:ChatOpenAI
```

**`langchain_openai` 是什么？为什么模型要用它而不是直接调 API？LangChain 到底帮你做了什么？**

下一篇讲完，你就理解了 Agent 开发的第一个框架。之后是 **06 LangGraph** —— 那个真正让 Agent "跑起来"的东西。
