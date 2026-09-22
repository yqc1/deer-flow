# 第 1 讲 · 一次请求的入口

> 前置：完成第 0 讲（知道有 4 个服务、4 层代码、依赖方向铁律）
> 代码基线：`D:\self\deer-flow` @ main（commit `29d2857`）
> 预计：读 1 小时 + 练习 30 分钟

---

## 1. 目标：从"浏览器发一条消息"追到"run 被创建"

这一讲只回答一个问题：**一个 run 是怎么被创建出来的。**

学完你应该能画出这条链，并说出每一步为什么存在。

---

## 2. 第一站：`backend/langgraph.json`（20 行，全文读完）

这是整个系统**唯一一份"图注册表"**，也是理解一切的起点：

```json
{
  "python_version": "3.12",
  "dependencies": ["."],
  "env": "../.env",
  "graphs": {
    "lead_agent": "deerflow.agents:make_lead_agent"     // ← 图的工厂函数
  },
  "auth":  { "path": "./app/gateway/langgraph_auth.py:auth" },
  "http":  { "app": "./app/gateway/langgraph_studio.py:langgraph_app" },
  "checkpointer": {
    "path": "./packages/harness/deerflow/runtime/checkpointer/async_provider.py:make_checkpointer"
  }
}
```

**四个字段，四种"谁负责什么"的声明：**

| 字段 | 指向 | 含义 |
|---|---|---|
| `graphs` | `deerflow.agents:make_lead_agent` | **图的工厂**（不是图实例，是函数） |
| `auth` | `app/gateway/langgraph_auth.py` | 鉴权适配层（在 app 层） |
| `http` | `app/gateway/langgraph_studio.py` | 给 LangGraph Studio 用的 HTTP 装配 |
| `checkpointer` | `harness/runtime/checkpointer/async_provider.py` | 状态持久化的构造器 |

**注意依赖方向在这里的体现**：`graphs` 指向 `deerflow.*`（harness），而 `auth`/`http` 指向 `app.*`。**框架提供图，产品提供鉴权和 HTTP 外壳** —— 这正是第 0 讲那条铁律的具体形态。

> 📌 **本讲第一个认知**：`"lead_agent": "deerflow.agents:make_lead_agent"` 里的 `lead_agent` 是一个**assistant_id**，后面 `start_run` 会用它来决定"这次跑哪个 agent"。

---

## 3. 第二站：请求进入 Gateway 前，先过 4 道中间件

打开 `backend/app/gateway/app.py`，搜 `add_middleware`：

```python
797:  app.add_middleware(AuthMiddleware)
842:  app.add_middleware(CSRFMiddleware)
853:  app.add_middleware(CORSMiddleware, ...)
866:  app.add_middleware(TraceMiddleware)
```

**这里有个经典的坑**：Starlette/FastAPI 的 `add_middleware` 是**往栈顶插**的，所以**最后添加的最先执行**。真实请求顺序是：

```
请求 → TraceMiddleware → CORSMiddleware → CSRFMiddleware → AuthMiddleware → 路由
响应 ←────────────────────────────────────────────────────────────────────────┘
```

**为什么是这个顺序？**

| 中间件 | 职责 | 为什么在这个位置 |
|---|---|---|
| `TraceMiddleware` | 给请求签发 `X-Trace-Id` | **最外层**：即使后面鉴权失败、500 崩了，trace id 也已经发出去了 |
| `CORSMiddleware` | 跨域头 | 必须在鉴权前，否则预检请求（OPTIONS）会被鉴权拒掉 |
| `CSRFMiddleware` | 双提交 cookie 校验 | 依赖 CORS 判定的 origin |
| `AuthMiddleware` | 解析 session / PAT → `request.state.user` | **最内层**：只有前面都通过了才做昂贵的身份解析 |

> 📌 **本讲第二个认知**：trace id 是**服务端无条件签发**的，调用方传的会被覆盖。原因写在 `harness/AGENTS.md` 里：*"honouring it would let the persisted run disagree with the header and the logs"*（如果听调用方的，持久化的 run、响应头、日志三者会互相矛盾）。

---

## 4. 第三站：三条路由，一个实现

打开 `backend/app/gateway/routers/thread_runs.py`：

```python
945: @router.post("/{thread_id}/runs", response_model=RunResponse)
946: @require_permission("runs", "create", owner_check=True, require_existing=True)
947: async def create_run(...) -> RunResponse:
953:     """Create a background run (returns immediately)."""
954:     record = await start_run(body, thread_id, request, idempotency_key=...)
960:     return _record_to_response(record)

963: @router.post("/{thread_id}/runs/stream")     # 创建 + SSE 流式
965: async def stream_run(...) -> StreamingResponse:
979:     record = await start_run(...)            # ← 同一个函数
997:     return StreamingResponse(sse_consumer(bridge, record, ...))

1018: @router.post("/{thread_id}/runs/wait", response_model=dict)
1020: async def wait_run(...) -> dict:             # 创建 + 阻塞等待结果
1034:     record = await start_run(...)            # ← 还是同一个函数
```

加上 `routers/runs.py` 里两个无状态版本，生产代码里一共有 **5 个调用点**（我实测过）：

| 调用点 | 场景 |
|---|---|
| `thread_runs.py:954` | 后台 run（立即返回） |
| `thread_runs.py:979` | 流式 run（SSE） |
| `thread_runs.py:1034` | 阻塞 run（wait） |
| `runs.py:45 / 71` | 无状态 run（不带 thread） |
| `services.py:2099 / 2181` | **内部启动器**：定时任务、MCP 任务通知 |

> 📌 **本讲第三个认知（最重要）**：`start_run()` 是**唯一的收敛点**。源码注释原话：
> *"Enforced here, the single choke point every run-creation path flows through (HTTP routes and internal launchers alike), so no entry point can bypass it."*
>
> 这意味着**所有安全校验都集中在一个函数里**。你想知道"创建 run 时会检查什么"，只需要读这一个函数。

---

## 5. 第四站：`start_run()` 逐段拆解

文件：`backend/app/gateway/services.py`，函数从 **1621 行**开始。

把它读成 5 个阶段：

### 阶段 A · 安全门禁（1643–1663）

```python
require_cancel_permission_if(request, body.multitask_strategy != "reject")   # 1650
validate_thread_id(thread_id)                                                # 1653
validate_run_metadata_secrets(body.metadata)                                 # 1660
```

- **为什么取消权限要在这里查？** 因为 `multitask_strategy="interrupt"` 会**杀掉正在跑的 run** —— 这是 `runs:cancel` 能力，不是 `runs:create`。只有 `runs:create` 的 PAT 不应该能间接取消别人的任务。
- `validate_thread_id` 强制 `^[A-Za-z0-9_-]{1,64}$`，防止 ID 被拼进文件系统路径。

### 阶段 B · 取单例 + 校验（1665–1686）

```python
stream_modes = normalize_stream_modes(body.stream_mode)   # 1665
bridge   = get_stream_bridge(request)                     # 1666
run_mgr  = get_run_manager(request)                       # 1667
run_ctx  = get_run_context(request)                       # 1668

if model_name:
    resolved = app_config.get_model_config(model_name)     # 1681
    if resolved is None:
        raise HTTPException(400, "not in the configured model allowlist")
```

**模型必须在白名单里** —— 不能由客户端指定任意模型名。这是"服务端裁决"的又一个例子。

### 阶段 C · 线程归属校验（1688–1725）

```python
async def thread_access_allowed() -> bool:
    if user is None:
        if not require_existing_thread: return True
        return await run_ctx.thread_store.get(thread_id) is not None
    allowed = await run_ctx.thread_store.check_access(thread_id, str(user.id), ...)
    ...
if not await thread_access_allowed():
    raise HTTPException(status_code=404, ...)      # ← 故意返回 404 而不是 403
```

**为什么返回 404 而不是 403？** 注释里写了：`matching thread_runs.py's anti-enumeration behaviour` —— 403 等于告诉攻击者"这个 thread 存在但不属于你"，404 什么都不泄露。

### 阶段 D · 构造图输入（1729–1747）

```python
agent_factory = resolve_agent_factory(body.assistant_id)     # 1729 ← langgraph.json 的 assistant_id 在这用上
if command and command.get("resume") is not None:
    graph_input = Command(resume=command["resume"])           # 1733 ← 恢复被中断的图
else:
    graph_input = normalize_input(body.input, trusted_internal=is_internal_caller)

run_metadata = dict(body.metadata)
run_metadata[DEERFLOW_TRACE_METADATA_KEY] = ensure_trace_id()  # 1745 ← 服务端覆盖 trace id
config = build_run_config(thread_id, body.config, run_metadata, ...)  # 1747
```

### 阶段 E · 信任边界净化（1754–1758）

```python
merge_run_context_overrides(config, body.context, internal=is_internal_caller)  # 1754
if not is_internal_caller:
    strip_internal_context_keys(config)     # 1758 ← 把客户端走私进来的内部 key 刮掉
```

**这段是整段代码的思想内核**：`body.config` 是自由格式、会被原样拷贝，所以必须在最后**刮掉服务端专用的 key**。只有内部调用（`AUTH_SOURCE_INTERNAL`）才允许带这些 key。

> 📌 **本讲第四个认知**：这个项目到处是**"信任边界"**思维 —— 客户端能写什么、服务端必须覆盖什么、哪些字段双重来源需要交叉校验。读代码时看到 `is_internal` / `trusted_internal` / `_SERVER_OWNED_*` 这类命名，就是在标记边界。

---

## 6. 自检问题（答不上就回去重读对应段）

1. `langgraph.json` 里有 4 个字段，哪两个指向 `harness`、哪两个指向 `app`？这说明了什么？
2. Gateway 的 4 个中间件真实执行顺序是什么？为什么 trace 必须在最外层、auth 必须在最内层？
3. 三个 thread 作用域的 run 接口 + 两个无状态接口 + 两个内部启动器，它们共用哪个函数？
4. 为什么线程不属于当前用户时返回 404 而不是 403？
5. `body.config` 为什么要被"净化"？谁有权带内部 key？

---

## 7. 动手练习（30 分钟）

```powershell
cd D:\self\deer-flow

# ① 验证"单一收敛点"：找出所有生产调用点（应只有 5 处，其余全是测试）
Select-String -Path backend\app\**\*.py -Pattern "start_run\(" |
  Where-Object { $_.Path -notmatch '\\tests\\' } |
  Select-Object @{n='文件';e={$_.Filename}}, LineNumber, @{n='行';e={$_.Line.Trim()}}

# ② 验证中间件顺序（看 add_middleware 的出现次序，记住要倒着读）
Select-String -Path backend\app\gateway\app.py -Pattern "add_middleware"

# ③ 亲手跟一遍 start_run 的五个阶段
Select-String -Path backend\app\gateway\services.py -Pattern "^async def start_run" -Context 0,2

# ④ 进阶：读 AGENTS.md 里关于 RunManager/RunStore 契约的部分
Select-String -Path backend\app\gateway\AGENTS.md -Pattern "RunManager / RunStore contract" -Context 0,12
```

**练习的预期结果**：
- ① 应输出恰好 5 行生产调用（thread_runs 3 处 + runs 2 处），加上 services.py 内部 2 处
- ② 应输出 4 行，且顺序是 Auth → CSRF → CORS → Trace（**执行顺序要倒过来读**）

---

## 8. 本讲没讲的东西（故意留白）

`start_run` 后面还有 500 多行（到 2100+ 行），涉及：

| 主题 | 归属 |
|---|---|
| RunManager 的准入、幂等键、租约 | → 第 4 讲（checkpoint/运行时） |
| 知识范围恢复、replay、regenerate | → 进阶，用时再读 |
| run 记录如何写库 | → 第 11 讲（持久化） |

**别现在读。** 主干读通了，这些"边界情况"才有归属感。

---

## 9. 下一讲预告

**第 2 讲 · Agent 是怎么"装"出来的**：从 `make_lead_agent` 进去，看中间件链的装配顺序、`ThreadState` 的字段谁写谁读、以及为什么 52 个中间件的注册顺序不能随便换。
