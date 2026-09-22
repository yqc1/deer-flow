# DeerFlow 2.0 源码精读课程

> 基于 `D:\self\deer-flow` 本地真实代码统计（2026-09-21）
> 目标不是"读完每一行"，而是**建立地图 + 打通主干 + 能按需深挖**。

## 📦 讲义索引（全部 12 讲已完成）

| 讲 | 主题 | 讲义文件 | 一句话核心 |
|---|---|---|---|
| 0 | 地图 | `research/DeerFlow-第0讲-地图.md` | 4 服务 / 4 层 / harness 永不 import app |
| 1 | 请求入口 | `research/DeerFlow-第1讲-请求入口.md` | 三条路由一个实现；`start_run` 是唯一收敛点 |
| 2 | Agent 装配 | `research/DeerFlow-第2讲-Agent装配.md` | 37 层中间件；first in list = outermost |
| 3 | 中间件体系 | `research/DeerFlow-第3讲-中间件体系.md` | **state vs request** 是分水岭 |
| 4 | checkpoint | `research/DeerFlow-第4讲-状态与checkpoint.md` | 模式进程冻结；delta 不能 fork |
| 5 | 沙箱系统 | `research/DeerFlow-第5讲-沙箱系统.md` | 租约回答"谁回收"；释放比获取固执 |
| 6 | 工具与 MCP | `research/DeerFlow-第6讲-工具与MCP.md` | 可见性服务端裁决；纵深防御有边界 |
| 7 | Skills | `research/DeerFlow-第7讲-Skills体系.md` | 三标签写入门；显式授权不被扩大 |
| 8 | 模型与配置 | `research/DeerFlow-第8讲-模型与配置.md` | 引用型配置不可回写；约束即数据 |
| 9 | 记忆与上下文 | `research/DeerFlow-第9讲-记忆与上下文.md` | 删除门槛高于写入；热度防自反馈 |
| 10 | 子智能体与目标 | `research/DeerFlow-第10讲-子智能体与目标.md` | 委派是优化；LLM 文本不做 key |
| 11 | 持久化与数据库 | `research/DeerFlow-第11讲-持久化与数据库.md` | 互斥同一原语；"不知道"有处理路径 |
| 12 | 鉴权渠道前端 | `research/DeerFlow-第12讲-鉴权渠道前端.md` | 身份服务端定；能力用标志声明 |

### 配套材料

| 文件 | 用途 |
|---|---|
| `research/DeerFlow-工程原则萃取.md` | ⭐ **跨项目通用的 40 条工程原则**，含出处、反例、自检问题 |
| `research/DeerFlow-学习路线.md` | 两周时间安排（可作排期参考） |
| `research/DeerFlow-安装命令清单.md` | 本机跑起来的完整命令 |
| `research/DeerFlow-2.0-分析报告.md` | 项目整体分析（读代码前的背景） |

**建议顺序**：
1. 先读第 0–2 讲建立主干（架构 + 一次请求 + Agent 装配）
2. 再读第 3 讲和第 4 讲（信息密度最高，建议分两次）
3. 然后按兴趣跳读 5–12 讲
4. 最后读《工程原则萃取》，把具体实现抽象成可复用的原则
5. 每讲末尾的自检问题答不上来就回读对应小节；练习 3 是检验是否真的读懂的关键

---

## 第 -1 讲 · 先认清现实（5 分钟）

实测规模：

| 部分 | 行数 | 文件数 |
|---|---|---|
| `backend/packages/harness`（Agent 框架本体） | **124,933** | 625 |
| `backend/app`（Gateway + IM 渠道） | **39,469** | 128 |
| `backend/packages/extension-api`（扩展契约） | 830 | 11 |
| `backend/tests`（测试） | **284,101** | 797 |
| `frontend/src`（Next.js 前端） | 75,078 | 514 |
| `skills` + `docs` + `backend/docs` | 37,588 | 227 |
| **后端源码合计** | **≈165,000 行** | **764** |

其中还有：
- **35 个 `AGENTS.md`** —— 维护者写给协作者的设计说明（**最高价值的读物**）
- **797 个测试文件，28 万行** —— 比源码多 1.7 倍，是事实上的规格说明书
- `agents/middlewares/` 一个目录就 **52 个中间件、15,375 行**

**结论：逐行读完不可能，也没必要。** 目标改为三件事：

1. **地图**：任意功能，你能说出它在哪个目录、哪个文件
2. **主干**：能把 3 条核心链路从头到尾讲清楚，并画出来
3. **深挖**：需要改某个子系统时，知道读哪几个文件 + 遵守哪些 `AGENTS.md` 约束

---

## 第 0 讲 · 地图（半天，不读代码）

**要读的（只有 3 个文件）**
- `README_zh.md`（68 KB）—— 功能全貌
- `backend/docs/ARCHITECTURE.md`（35 KB）—— 架构主文档
- `backend/AGENTS.md`（28 KB）—— 后端开发约定

**要能回答**
1. 有哪几个服务？端口分别是什么？谁是对外唯一入口？
2. `harness` / `app` / `extension-api` / `frontend` 四层的**依赖方向**是什么？哪条依赖被 CI 强制禁止？
3. 用户的一条消息，从浏览器到模型，依次经过哪些组件？

**动手验证**
```powershell
cd D:\self\deer-flow
make doctor
# 读 backend/AGENTS.md 开头的 Harness / App Split 一节
```

---

## 第 1 讲 · 一次请求的入口（1 天）

**读这些（挑函数读，不要通读）**

| 文件 | 行数 | 读什么 |
|---|---|---|
| `backend/langgraph.json` | 20 | 全文。图怎么注册、checkpointer/auth 怎么挂 |
| `backend/app/gateway/app.py` | 917 | FastAPI 装配、路由挂载、全局中间件 |
| `backend/app/gateway/routers/thread_runs.py` | 1,614 | 只读 `POST /threads/{id}/runs` 的处理函数 |
| `backend/app/gateway/routers/runs.py` | 117 | 全文。run 的生命周期查询 |
| `backend/app/gateway/services.py` | 2,108 | 只读 run 创建/调度相关的函数 |

**要能回答**
- 请求进来后先经过哪些网关中间件？（trace / csrf / auth）
- 一个 run 是怎么被创建、排队、启动的？
- 内部调用（IM 渠道、定时任务）和浏览器调用，鉴权路径有什么不同？

---

## 第 2 讲 · Agent 是怎么"装"出来的（2 天）★核心

| 文件 | 行数 | 读什么 |
|---|---|---|
| `agents/__init__.py` | 39 | 全文。包对外暴露了什么 |
| `agents/factory.py` | 426 | 全文。Agent 构建的装配逻辑 |
| `agents/lead_agent/agent.py` | **1,113** | **只读 `make_lead_agent`**：中间件链的装配顺序 |
| `agents/lead_agent/prompt.py` | 931 | 跳读。系统提示词模板结构 |
| `agents/thread_state.py` | 374 | 全文。`ThreadState` 每个字段谁写谁读 |
| `agents/middlewares/thread_data_middleware.py` | 92 | 全文。**作为"一个中间件长什么样"的样板** |

**要能回答**
- `make_lead_agent` 里中间件是按什么顺序注册的？这个顺序为什么不能随便换？
- `ThreadState` 里哪些字段是中间件写的、哪些是 LangGraph 原生状态？
- 一个中间件可以实现哪几个钩子？分别在什么时机被调用？

**动手验证**
```powershell
cd D:\self\deer-flow\backend
# 在 agent.py 里搜中间件注册的位置
Select-String -Path packages\harness\deerflow\agents\lead_agent\agent.py -Pattern "Middleware\(" | Select-Object -First 40
```

---

## 第 3 讲 · 中间件体系（2 天，别全读）

52 个中间件、15,375 行。**只精读 6 个代表，其余建立索引。**

| 精读 | 行数 | 主题 |
|---|---|---|
| `middlewares/summarization_middleware.py` | 918 | 上下文压缩 |
| `middlewares/memory_middleware.py` | — | 长期记忆写入 |
| `middlewares/skill_activation_middleware.py` | — | 技能激活 |
| `middlewares/tool_receipt_middleware.py` | — | 工具调用凭据 |
| `middlewares/loop_detection_middleware.py` | — | 死循环检测 |
| `middlewares/pii_redaction_middleware.py` | — | 敏感信息脱敏 |

**建立索引的方法**（关键技巧）
```powershell
# 一次性列出所有中间件实现的钩子，形成一张表
Select-String -Path backend\packages\harness\deerflow\agents\middlewares\*.py -Pattern "async def (abefore_agent|aafter_agent|awrap_model_call|awrap_tool_call|before_agent|after_agent|wrap_model_call)" |
  ForEach-Object { $_.Filename + "  ->  " + $_.Line.Trim() }
```

---

## 第 4 讲 · 状态、checkpoint 与可恢复执行（2 天）★难点

| 文件 | 行数 | 读什么 |
|---|---|---|
| `runtime/checkpoint_state.py` | 175 | 全文 |
| `runtime/checkpoint_mode.py` | — | full / delta 双模式 |
| `runtime/checkpointer/*` | — | `async_provider.py` 是 langgraph.json 的入口 |
| `runtime/journal.py` | 1,163 | 跳读。运行日志与重放 |
| `app/gateway/checkpoint_retention.py` | — | 保留策略 |
| `backend/docs/checkpoint-retention-contract.md` | — | **先读文档再读代码** |

**要能回答**
- `full` 和 `delta` 两种 checkpoint 模式的差别是什么？为什么 delta 能把存储从 O(N²) 降到 O(N)？
- 为什么 checkpoint 模式是"进程冻结、改配置需重启"的？
- 断点续跑、分支（fork）、重放分别依赖 checkpoint 的什么能力？

---

## 第 5 讲 · 沙箱系统（2 天）

| 文件 | 行数 | 读什么 |
|---|---|---|
| `sandbox/sandbox.py` | 204 | 全文。抽象接口 |
| `sandbox/sandbox_provider.py` | 212 | 全文。Provider 抽象 |
| `sandbox/lease.py` | 616 | 租约与生命周期 |
| `sandbox/middleware.py` | 597 | 沙箱在中间件链里的接入 |
| `sandbox/path_patterns.py` | — | 虚拟路径映射 |
| `sandbox/tools.py` | **2,343** | ⚠️ **不要通读**，按需搜函数名 |
| `community/aio_sandbox/*` | — | Docker/远程实现（了解接口即可） |

**要能回答**
- 虚拟路径 `/mnt/user-data/*` 和 `/mnt/skills` 分别映射到宿主哪里？
- 本地沙箱和容器沙箱在"安全边界"上的差别是什么？
- 沙箱是怎么在中间件链里被获取和释放的？

---

## 第 6 讲 · 工具与 MCP（1.5 天）

| 文件 | 行数 |
|---|---|
| `tools/tools.py` | 251 |
| `tools/builtins/*`（13 个工具） | — |
| `mcp/client.py` | 64 |
| `mcp/session_pool.py` / `tools.py` / `interceptors.py` | — |

**要能回答**：工具从哪三个来源汇总？工具可见性由谁裁决（为什么不能只靠 prompt）？

---

## 第 7 讲 · Skills 体系（1.5 天）

| 文件 | 行数 |
|---|---|
| `skills/parser.py` | 228 |
| `skills/frontmatter.py` | — |
| `skills/catalog.py` | 140 |
| `skills/projection.py` | 746 |
| `skills/security_scanner.py` | — |

**要能回答**：SKILL.md 是怎么被解析、校验、投影进沙箱的？渐进加载在哪里实现？

---

## 第 8 讲 · 模型工厂与配置系统（1.5 天）

| 文件 | 行数 |
|---|---|
| `models/factory.py` | 321 |
| `models/credential_loader.py` / `request_admission.py` / `patched_*.py` | — |
| `config/app_config.py` | 688 |
| `config/model_config.py` | 68 |
| `config/paths.py` / `file_signature.py` | — |

**要能回答**：`use: langchain_openai:ChatOpenAI` 这行配置是怎么变成模型实例的？配置热重载靠什么机制？

---

## 第 9 讲 · 记忆与上下文工程（1.5 天）

`agents/memory/`（53 文件、12,033 行）+ `runtime/context_compaction.py` + `summarization_middleware.py`

**要能回答**：DeerMem 的"作用域写入门"在拦什么？`/compact` 手动压缩和自动摘要共用哪些代码？

---

## 第 10 讲 · 子智能体与目标（1.5 天）

| 文件 | 行数 |
|---|---|
| `subagents/executor.py` | **1,839** |
| `subagents/registry.py` / `runtime.py` / `capacity.py` | — |
| `runtime/goal.py` | 481 |
| `agents/goal_state.py` | — |

**要能回答**：子智能体的上下文隔离是靠什么实现的？`/goal` 的"无进展熔断"在哪段代码里？

---

## 第 11 讲 · 持久化与数据库（1.5 天）

`persistence/`（87 文件、11,196 行）：`engine.py`、`base.py`、`migrations/`、`agents/model.py`

**要能回答**：为什么同一份代码要同时支持 file 和 sql 两种后端？迁移是怎么管理的？

---

## 第 12 讲 · 鉴权 / 渠道 / 前端（按需）

| 主题 | 文件 |
|---|---|
| 鉴权 | `app/gateway/authz.py`、`gateway/auth/*`、`harness/authz/*` |
| IM 渠道 | `app/channels/base.py`(340)、`message_bus.py`(295)、`manager.py`(2,607) + 任选 1 个渠道 |
| 前端 | `frontend/src/core/threads/*`、`core/api/*` |

---

## 贯穿全程的 5 个方法论

1. **`AGENTS.md` 优先** —— 35 个文件，是维护者写的"为什么这么设计、改了会崩什么"。**先读它再读代码**，能省掉大量猜测。但别从它开始学（没有铺垫）。
2. **测试当规格说明书** —— 28 万行测试，用例名 ≈ 行为契约。想知道某个函数的边界条件，直接搜测试。
3. **从入口函数往下读，不从目录树往下读** —— `make_lead_agent` → 中间件 → 工具 → 图编译，一条线走通胜过横向扫十个包。
4. **用 grep 建索引，不要线性阅读** —— 例：
   ```powershell
   Select-String -Path backend\packages\harness\deerflow\**\*.py -Pattern "class .*Middleware" | Select Filename,LineNumber,Line
   ```
5. **边读边画** —— 四张图覆盖 80% 心智模型：服务拓扑 / 中间件链 / 沙箱路径映射 / 一次 run 的时序。

## 明确的"不读清单"

- `sandbox/tools.py`（2,343 行）—— 工具实现集合，按需查函数
- `agents/lead_agent/prompt.py`（931 行）—— prompt 工程 ≠ 框架开发
- `persistence/migrations/` 全量 —— 用到再看
- `community/` 里的第三方适配器 —— 知道有适配器接口即可
- `app/channels/` 里除 `base`/`message_bus`/`manager` 外的具体渠道 —— 选一个读即可

---

## 进度自检表

| 讲 | 完成标准 | 状态 |
|---|---|---|
| -1 | 知道项目 16.5 万行源码 / 28 万行测试，放弃"逐行读完" | ☐ |
| 0 | 能画出服务拓扑与四层依赖方向 | ☐ |
| 1 | 能讲清一条 HTTP 请求到 run 创建的全过程 | ☐ |
| 2 | 能背出中间件链的顺序并解释原因 | ☐ |
| 3 | 有一张自己整理的"中间件 → 钩子"索引表 | ☐ |
| 4 | 能解释 full/delta checkpoint 差异与保留策略 | ☐ |
| 5 | 能画出虚拟路径映射，说清安全边界 | ☐ |
| 6 | 能说出工具的三个来源与可见性裁决点 | ☐ |
| 7 | 能说清 SKILL.md 从磁盘到模型上下文的完整路径 | ☐ |
| 8 | 能说清一行 YAML 配置如何变成模型实例 | ☐ |
| 9 | 能说清记忆写入的门控逻辑 | ☐ |
| 10 | 能说清子智能体隔离与目标熔断 | ☐ |
| 11 | 能说清双后端持久化与迁移流程 | ☐ |
| 12 | 能独立定位任一子系统并安全改动 | ☐ |
