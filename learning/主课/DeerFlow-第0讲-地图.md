# 第 0 讲 · 地图

> 这是全套课程的第一讲。目标：**不读代码，先建立地图**。
> 代码基线：`D:\self\deer-flow` @ `29d2857`
> 预计：半天

---

## 1. 四个服务，只有一个对外入口

```
                    ┌─────────────────────────────┐
   浏览器  ────────> │  Nginx  :2026  <- 唯一门面  │
                    └──────┬───────────┬──────────┘
                           │           │
        /api/langgraph/*   │           │  /*（其余所有路径）
        /api/*（其他）      │           │
                           v           v
              ┌────────────────────┐  ┌──────────────────┐
              │ Gateway API :8001  │  │ Frontend :3000   │
              │ FastAPI REST       │  │ Next.js          │
              │ + 内嵌 LangGraph   │  └──────────────────┘
              │   兼容运行时       │
              └────────────────────┘
                           │
                    （仅 K8s 沙箱模式才启动）
                           v
              ┌────────────────────┐
              │ Provisioner :8002  │
              └────────────────────┘
```

**最反直觉的一点**：这里**没有独立的 LangGraph Server 进程**。Agent 运行时是**内嵌在 FastAPI Gateway 进程里**的（`RunManager` + `run_agent()` + `StreamBridge`），但 Nginx 把 `/api/langgraph/*` 重写到 Gateway 的原生 `/api/*`，**对外伪装成 LangGraph 平台**。所以 LangGraph SDK / Studio 能直接连，而你只部署了一个进程。

> 这是"自研内核 + 兼容生态协议"的典型产品策略，值得记住。

---

## 2. 四层代码 —— 有一条被 CI 强制的铁律

```
┌──────────────────────────────────────────────────────────┐
│ frontend/          Next.js 16 + React 19                  │
│                    75,078 行 / 514 文件                    │
└───────────────────────────┬──────────────────────────────┘
                            │ HTTP（LangGraph SDK 协议）
                            v
┌──────────────────────────────────────────────────────────┐
│ backend/app/       Gateway REST + IM 渠道                 │
│                    39,469 行 / 128 文件                    │
│  实测：import deerflow.* 出现 192 处   允许                │
└───────────────────────────┬──────────────────────────────┘
                            v
┌──────────────────────────────────────────────────────────┐
│ backend/packages/harness/   Agent 框架本体（可发布包）    │
│                    124,933 行 / 625 文件                   │
│  实测：import app.* 出现 0 处          禁止（CI 会拦）     │
└──────────────────────────────────────────────────────────┘

        backend/packages/extension-api/  830 行 / 11 文件
        （公开扩展契约，两边都可以依赖）
```

**铁律：`app` 可以依赖 `harness`，`harness` 永远不能依赖 `app`。**

这不是口头约定 —— `backend/tests/test_harness_boundary.py` 在 CI 里强制。实测：`harness` 里 `import app.*` = **0 处**，`app` 里 `import deerflow.*` = **192 处**。

**为什么这条最重要**：它意味着 `harness` 是一个**能独立发布给别人用的 Agent 框架**，而 `app` 只是它的一种部署形态。读代码时，凡是 `deerflow.*` 开头的都是"框架能力"，凡是 `app.*` 开头的都是"这个产品的接线"。

另一个细节：`harness/deerflow/__init__.py` 是 **0 字节的空文件** —— 故意的，避免 `import deerflow` 时把整个工具图和执行器都拉进来。

---

## 3. 目录地图（真实行数，按重要性排序）

| 目录 | 行数 | 文件 | 一句话 |
|---|---|---|---|
| `harness/agents/` | 30,298 | 105 | **核心**：Agent 装配 + 52 个中间件 + 记忆 |
| `harness/agents/middlewares/` | 15,267 | 52 | 横切关注点，一个个独立文件 |
| `harness/runtime/` | 12,500 | 50 | checkpointer / journal / goal / 上下文压缩 |
| `harness/persistence/` | 11,196 | 87 | 双后端（file/sql）+ 迁移 |
| `harness/sandbox/` | 6,372 | 21 | 沙箱抽象 + 租约 + 路径映射 |
| `harness/skills/` | 5,975 | 33 | SKILL.md 解析/校验/投影 |
| `harness/subagents/` | 5,568 | 19 | 子智能体执行器 |
| `harness/config/` | 5,139 | 53 | 一个子系统一个配置模块 |
| `harness/tools/` | 3,853 | 20 | 工具汇总 + 内置工具 |
| `harness/mcp/` | 3,258 | 16 | MCP 客户端/连接池/拦截器 |
| `harness/models/` | 2,558 | 14 | 模型工厂 + provider 补丁 |
| `harness/authz/` | 851 | 10 | RBAC + 工具过滤 |
| **`app/gateway/`** | **24,324** | 92 | REST API（**34 处 `include_router`**） |
| **`app/channels/`** | **12,873** | 26 | 9 个 IM 渠道 + 消息总线 |
| `backend/tests/` | **284,101** | 797 | 比源码多 1.7 倍的"规格说明书" |

**总计：后端源码约 16.5 万行，测试 28 万行。**

---

## 4. 最重要的一条认知

**16.5 万行源码里，真正需要"读懂"的主干只有几千行。**

其余的绝大多数是**边界情况处理**：Windows ACL、E2B 上传配额、飞书卡片状态机、SQLite 迁移、PII 脱敏…… 这些东西的价值在于"知道它存在、需要时能找到"，不在于"现在读完"。

所以课程设计的逻辑是：**先用几十个文件建立主干骨架，其余全部靠"索引 + 按需深挖"。**

---

## 5. 自检三问

1. 用户发一条消息，从浏览器到模型，依次经过哪几个进程/端口？
2. 如果我想改"Agent 的系统提示词"，应该去 `app/` 还是 `harness/`？为什么？
3. `backend/tests/` 有 28 万行，但它对读代码有什么用？

---

## 6. 动手练习（10 分钟，建立"找代码"的肌肉记忆）

```powershell
cd D:\self\deer-flow

# 1 看有哪些服务定义
Get-ChildItem docker\*.yaml, docker\*.yml | Select-Object Name

# 2 数一数 Gateway 挂了哪些路由
Select-String -Path backend\app\gateway\app.py -Pattern "include_router" | Measure-Object

# 3 找出所有中间件（第 2、3 讲的主角）
Get-ChildItem backend\packages\harness\deerflow\agents\middlewares\*.py |
  Select-Object -ExpandProperty Name

# 4 验证依赖方向铁律（期望 Count = 0）
Select-String -Path backend\packages\harness\deerflow\**\*.py -Pattern "^\s*from app\." | Measure-Object
```

---

## 7. 下一讲预告

**第 1 讲 · 请求入口**：从 `langgraph.json`（20 行）开始，追到 `start_run()` 这个"唯一收敛点"，看清一次请求要过哪些关。
