# DeerFlow 2.0 项目分析报告

> **仓库**：bytedance/deer-flow　·　**数据快照**：2026-09-20
> **分析粒度**：README（中/英）/ CHANGELOG / `backend/pyproject.toml` / `backend/langgraph.json` / `backend/docs/ARCHITECTURE.md`（27KB，逐节读完）/ 文件树 / GitHub API
> **官网**：<https://deerflow.tech>

---

## 1. 一句话定位

**DeerFlow 2.0 是一个开源的 "super agent harness"（超级智能体运行时）**——基于 LangGraph + LangChain，把 **沙箱执行环境、长期记忆、Skills、Sub-Agents、工具/MCP、消息网关** 打包成开箱即用、又足够可拆解重组的 Agent 基础设施。

它不是"又一个 Agent 框架"，而是**让 Agent 真能把几小时长任务做完的运行时**。

---

## 2. 关键数据

| 指标 | 数值 |
|---|---|
| Star / Fork / Watcher | **82,731** / 11,425 / 346 |
| Open Issues | 894 |
| License | MIT |
| 创建 / 最近推送 | 2025-05-07 / 2026-09-20（持续在推） |
| 仓库体积 | 67 MB |
| 语言构成 | Python 22.9 MB · TypeScript 4.2 MB · MDX 0.36 MB · HTML/Shell/CSS/JS · Dockerfile · Makefile |
| 目录规模 | `backend/app` 127 · `backend/packages` 444 · `backend/docs` 40 · `docs` 13 · `frontend`(Next.js) · `skills` · `contracts` · `deploy` · `docker` · `scripts` · `tests` |
| 测试 | `backend/tests` 106 个条目（101 个 .py + 4 个 fixture 目录） |
| 当前版本 | Release v2.0.0（2026-06-25）；前端 `2.1.0-rc0`；2.1.0 里程碑已合入 **765 个 PR** |
| 贡献者 | **100+ 人**（首页 100 人合计 2,816 次提交），头部 MagicCube 610 次 |
| 近 52 周提交 | **2,924 次**（近 12 周：65,85,117,111,119,32,42,26,62,80,97,137） |
| 技术栈 | Python 3.12 + Node 22 + Next.js + FastAPI + Docker/Nginx |
| 依赖基座 | `langgraph-sdk>=0.1.51`、`langchain`（模型工厂走 `langchain_*` 类路径）、`langchain-mcp-adapters` |

---

## 3. v1 → v2 的演进（必须先知道）

- DeerFlow 起家是 **Deep Research 框架**（v1，2025-05 开源，一度是明星项目）。
- **DeerFlow 2.0 是一次彻底重写，与 v1 不共用任何代码**；v1 保留在 `main-1.x` 分支，仍接受贡献但主线已转向 2.0。
- README 记载：**2026-02-28 DeerFlow 2 发布后登上 GitHub Trending 第 1 名**（注：GitHub 上正式 Release `v2.0.0` 发布于 2026-06-25）。
- 重写的动因写在 README 里：社区把它用到了研究以外（数据流水线、生成 PPT、起 dashboard、自动化内容），于是团队把它从"需要自己拼装的 framework"改造成"**开箱即用的 harness**"。

> 结论：看 DeerFlow 的资料时务必区分 v1（Deep Research）与 v2（Super Agent Harness），两者架构完全不同。

---

## 4. 系统架构（`backend/docs/ARCHITECTURE.md` 实证）

### 4.1 服务拓扑

```
Client (Browser)
   │
   ▼
Nginx :2026 ──┬── /api/langgraph/* ──▶ Gateway 内嵌 LangGraph 兼容运行时 :8001
              ├── /api/*           ──▶ Gateway REST API :8001
              └── /*               ──▶ Frontend (Next.js) :3000
```

**最关键的一条设计**：agent runtime **内嵌在 FastAPI Gateway 进程里**，不单独跑 LangGraph Server；但 Nginx 把 `/api/langgraph/*` 重写到 Gateway 的原生 `/api/*`，**对外保持 LangGraph SDK 兼容**——既拿到单体部署的简单，又保留生态兼容。

### 4.2 Graph 注册（`backend/langgraph.json`）

```json
{
  "python_version": "3.12",
  "dependencies": ["."],
  "env": "../.env",
  "graphs": { "lead_agent": "deerflow.agents:make_lead_agent" },
  "auth":  { "path": "./app/gateway/langgraph_auth.py:auth" },
  "http":  { "app": "./app/gateway/langgraph_studio.py:langgraph_app" },
  "checkpointer": { "path": "./packages/harness/deerflow/runtime/checkpointer/async_provider.py:make_checkpointer" }
}
```
> 该文件同时服务于 LangGraph Studio / LangGraph Server 工具链；但**默认入口是 Gateway 内嵌运行时**，不是它。

### 4.3 分层结构

```
backend/
├── app/                    应用层（127 文件）
│   ├── gateway/            FastAPI：runs/threads/models/mcp/skills/uploads/artifacts/
│   │                       projects/project_documents/trash/suggestions + auth/(oidc,jwt,pat,session)
│   ├── channels/           消息网关：slack, telegram, discord, feishu, wechat, wecom,
│   │                       dingtalk, github, buzz + message_bus/run_policy/dedupe_store
│   └── ...
├── packages/               领域层（444 文件）
│   └── harness/deerflow/   agents(lead_agent) · tools · sandbox · skills · models ·
│                           mcp · runtime/checkpointer · memory · client.py
├── docs/                   40 篇设计文档（ARCHITECTURE/API/CONFIGURATION/MCP_SERVER/
│                           GUARDRAILS/STREAMING/THREAD_LIFECYCLE/TUI/SSO/...）
├── langgraph.json · pyproject.toml · Dockerfile · Makefile
```
> `deerflow-harness` 与 `deerflow-extension-api` 是拆分出的独立包（公开契约面），应用层显式声明依赖以便插件化扩展。

---

## 5. Agent 运行时

### 5.1 Agent 构建与中间件链

```
make_lead_agent(config)
 ├─ Middleware Chain
 │   1. ThreadDataMiddleware     初始化 workspace/uploads/outputs
 │   2. UploadsMiddleware        处理上传文件
 │   3. SandboxMiddleware        获取沙箱环境
 │   4. SummarizationMiddleware  上下文压缩（触发条件可配：tokens/messages/比例）
 │   5. TitleMiddleware          自动生成会话标题
 │   6. TodoListMiddleware       任务跟踪（plan_mode 下）
 │   7. ViewImageMiddleware      视觉模型支持
 │   8. ClarificationMiddleware  澄清追问
 └─ Agent Core: Model(工厂) + Tools(内置+配置+MCP) + System Prompt(含 skills)
```

### 5.2 ThreadState（继承 LangGraph `AgentState`）

```python
class ThreadState(AgentState):
    messages: list[BaseMessage]
    sandbox: dict          # 沙箱环境信息
    artifacts: list[str]   # 生成的文件路径
    thread_data: dict      # {workspace, uploads, outputs} 路径
    title: str | None      # 自动标题
    todos: list[dict]      # plan mode 任务跟踪
    viewed_images: dict    # 视觉模型图片数据
```

### 5.3 请求流程（一次对话）

```
1. Client → Nginx: POST /api/langgraph/threads/{id}/runs {"input":{"messages":[...]}}
2. Nginx 重写 → Gateway :8001
3. Gateway 内嵌运行时：
   a. 加载/创建 thread state
   b. 执行 8 级中间件链
   c. 执行 Agent：模型 → 工具调用（bash/web_search/...）→ 工具在沙箱内执行 → 结果回填
   d. SSE 流式返回
4. Client 收到流式响应
```

### 5.4 工具三来源

| 来源 | 工具 |
|---|---|
| 内置（`packages/harness/deerflow/tools/`） | `present_files`、`ask_clarification`、`view_image` |
| 配置（`config.yaml`） | `web_search`、`web_fetch`、`web_capture`、`bash`、`read_file`、`write_file`、`str_replace`、`ls`、`knowledge_search`(RAGFlow) |
| MCP（`extensions_config.json`） | github、filesystem、postgres、brave-search、puppeteer … |

可选 **browser 工具组**（Playwright）：`browser_navigate`/`snapshot`/`click`/`type`/`get_text`/`back`/`screenshot`/`close`，每次操作返回带稳定 `[ref]` 编号的可交互元素快照，出站 URL 默认 SSRF 筛查；因为浏览器会话是进程本地的，启用时需 `GATEWAY_WORKERS=1`。

### 5.5 模型工厂

```yaml
models:
  - name: gpt-4o
    use: langchain_openai:ChatOpenAI        # 反射解析 LangChain 类路径
    model: gpt-4o
    api_key: $OPENAI_API_KEY
    supports_thinking: false
    supports_vision: true
  - name: qwen3-32b-vllm
    use: deerflow.models.vllm_provider:VllmChatModel
    base_url: http://localhost:8000/v1
```
支持 OpenAI / Anthropic(`langchain_anthropic:ChatAnthropic`) / DeepSeek / OpenRouter（`ChatOpenAI` + `base_url`）/ Responses API（`use_responses_api: true`）/ 自研 vLLM provider / **任何 LangChain 集成的模型**。推荐模型特征：100k+ 上下文、强推理、多模态、稳定 tool use。

---

## 6. 沙箱与文件系统

**Provider 抽象**：`SandboxProvider`（acquire/get/release）→ `LocalSandboxProvider`（单例直执行，开发用）/ `AioSandboxProvider`（Docker 容器隔离，生产推荐）/ E2B（远程沙箱，`sandbox.replicas` 作进程级容量限制）。

**虚拟路径映射**：

| 容器内路径 | 宿主路径 |
|---|---|
| `/mnt/user-data/workspace` | `backend/.deer-flow/threads/{thread_id}/user-data/workspace` |
| `/mnt/user-data/uploads` | 同上 `/uploads` |
| `/mnt/user-data/outputs` | 同上 `/outputs` |
| `/mnt/skills` | `deer-flow/skills/` |

**Sandbox 接口**：`execute_command()` / `read_file()` / `write_file()` / `list_dir()`。
**安全设计**：thread 级数据目录隔离、上传路径安全校验、文件操作防路径穿越、密钥不在 config 里落盘（运行时解析环境变量）。

> README 的表述很到位：*"这就是'带工具的聊天机器人'和'真正有执行环境的 agent'之间的差别。"*

---

## 7. Skills 体系（可扩展性的核心）

**格式**：一个 `SKILL.md` + YAML frontmatter
```markdown
---
name: PDF Processing
description: Handle PDF documents efficiently
license: MIT
allowed-tools: [read_file, write_file, bash]
---
# Skill Instructions ...
```
**目录**：`skills/public/`（公共、已提交）与 `skills/custom/`（用户安装、gitignore）；沙箱内呈现为 `/mnt/skills/public`、`/mnt/skills/custom`。

**23 个内置 skills**：`deep-research`、`systematic-literature-review`、`academic-paper-review`、`data-analysis`、`chart-visualization`、`ppt-generation`、`code-documentation`、`frontend-design`、`web-design-guidelines`、`image-generation`、`video-generation`、`music-generation`、`podcast-generation`、`newsletter-generation`、`github-deep-research`、`consulting-analysis`、`vercel-deploy-claimable`、`claude-to-deerflow`、`skill-creator`、`skill-reviewer`、`find-skills`、`bootstrap`、`surprise-me`。

**关键机制**：**按需渐进加载**——只有任务真正需要时才把 skill 内容载入上下文，显著降低 token 消耗。
**生态接口**：`claude-to-deerflow` 让 Claude Code 直接遥控 DeerFlow（`npx skills add https://github.com/bytedance/deer-flow --skill claude-to-deerflow`），支持 flash/standard/pro(plan)/ultra(sub-agents) 四种执行模式。

---

## 8. 记忆与上下文工程

| 能力 | 实现 |
|---|---|
| **跨会话长期记忆** | DeerMem，默认 `middleware` 模式：先判定候选信息的作用域/持久性/授权属性，再由**确定性写入门**决定是否保存——只有"稳定、描述性的用户级事实"能进长期记忆；一次性授权与当前项目约束留在会话状态。支持 `memory.mode: tool`（显式 CRUD） |
| **作用域保护删除** | 基于矛盾的删除需替代事实通过校验后才执行；写入门 fail-closed，未迁移的旧模板会导致写入停止并通过 `rejected_by_scope_gate` 指标暴露 |
| **Sub-Agent 上下文隔离** | 每个 sub-agent 独立上下文，看不到主 agent 与其他 sub-agent 的上下文 |
| **自动摘要压缩** | SummarizationMiddleware，可配 triggers：tokens / messages / 比例；保留近期消息 |
| **手动压缩** | Web UI 输入 `/compact`，把早期上下文压成摘要（历史仍留在界面） |
| **中间结果外置** | 中间结果转存文件系统，避免撑爆上下文窗口 |

---

## 9. 会话级与工作区能力

### 9.1 Session Goals（`/goal`）
- `/goal <完成条件>` 给当前 thread 绑定激活态目标（**thread 维度状态，跨轮次持续**，非技能激活）。
- 每次 run 结束用一个 non-thinking 评估模型比对可见对话与目标，必须返回**带类型的 blocker**（`missing_evidence` / `needs_user_input` / `run_failed` / `external_wait` / `goal_not_met_yet`）并附证据。
- 只有在"回复已持久化 checkpoint + blocker 是 goal_not_met_yet + thread 无变化 + 无进展熔断器未触发"时才注入一次 hidden continuation；安全上限默认 **8 次**，连续两次相同无进展评估即停止。
- 实现细节优秀：`/goal clear` 与任何用户手动输入优先级都高于排队中的 continuation。

### 9.2 Sub-Agents（动态委派）
- 明确的工程纪律：**sub-agent 是执行优化，不是复杂任务的默认选择**。只有"并行缩短耗时 / 专业能力收益 / 上下文隔离收益"三者之一成立才委派。
- 有跨 Agent 依赖或副作用重叠的工作不并行；专业收益明显时可用**有界顺序任务链**交给单个 sub-agent。
- 用"能取得收益的最少 sub-agents"，每批完成后重新评估；`max_concurrent_subagents=1` 时提示词会关闭并行与多批次路由指导。
- 管理员可在 **设置 → 子智能体** 增删改停用可复用工作智能体；作用域同时约束模型可见目录和服务端 `task` 工具（不能靠填名字绕过）。

### 9.3 Projects（项目）
- 项目 = 名称 + 共享指令 + 文档架，会话可显式移入/移出（**运行不会改派归属**）。
- **项目指令按运行固定（pin）**：渲染为仅在本次请求有效的 `<project>` 块——不进系统提示词、不写持久化历史，每次新运行读最新；上限 `projects.instructions_max_bytes`（默认 8192，范围 256–262144），超限 422 拒绝而非静默截断。
- **文档架**：项目级共享文件（上传/列出/预览/下载/从会话文件保存/附加到会话）；成员线程运行拿到有界的 `<documents>` 索引，agent 可用 `list_project_documents` / `read_project_document` 分页读取。
- **归档**：冻结写入但保留读取（归档项目内会话仍可运行、文档架完全可读）。
- **回收站**：删除进回收站而非抹除，默认保留 30 天（`projects.trash_retention_days`），支持逐条恢复/永久删除/清空。

### 9.4 定时任务（Scheduled Tasks，MVP）
- `/workspace/scheduled-tasks` 管理；支持 `once` / `cron` / `interval`。
- 每次运行可复用同一 thread + 历史，或新建 thread；可固定用 `lead_agent` 或某个自定义 agent（未知名字被拒）。
- 后台非交互执行（不暴露 `ask_clarification`）；thread 或全局配额忙时落为 `queued` 并在 Gateway 重启后保留，超 `scheduler.queue_timeout_seconds` 标记失败。
- 运行中会**冻结任务定义**，避免持久化执行意外换用新 prompt/thread/调度。
- 执行历史可 API 按状态筛选：`GET /api/scheduled-tasks/{task_id}/runs?status=failed&limit=50`（筛选先于分页）。
- 当前 MVP 限制：没有对话内创建任务的 `schedule_task` 工具、没有纯文本通知任务、没有渠道/GitHub 分发目标。
- 多 Pod 需设 `scheduler.multi_instance: true`；`recursion_limit` 默认 1000。

### 9.5 其他
- **会话归档**（保留消息/文件/链接，可撤销）与**从回复分叉**（自动继承标题序号 `标题 (2)`，保留 checkpoint 以支持重新生成）。
- **RAGFlow 私有知识检索**：`knowledge_search` 按 embedding 模型分组并行召回，dataset ID 与 API key 不暴露给模型；`knowledge_base.scope_selection_enabled: true` 开放模式选择器。

---

## 10. 交互面（四种入口）

| 入口 | 说明 |
|---|---|
| **Web UI**（Next.js） | 聊天、Live Browser 控件、项目/文档架/回收站、归档与分叉、浏览器侧语音听写 |
| **TUI**（`deerflow` 命令） | 内嵌在 `DeerFlowClient` 之上，**无需 Gateway/前端/nginx/Docker**；流式 Markdown 渲染、工具活动卡片、`/` 命令面板、`/model` 与 `/threads` 选择器、`Esc` 打断；支持 `--continue` / `--resume THREAD` / `--print`（无头）/ `--json`（按行 StreamEvent）；**TUI 会话会出现在 Web UI 侧边栏**（共享会话存储） |
| **内嵌 Python Client** | `DeerFlowClient().chat() / .stream() / .list_models() / .list_skills() / .update_skill() / .upload_files() / .set_goal()`；返回值与 HTTP Gateway **Pydantic 模型对齐并由 CI 校验**（`TestGatewayConformance`） |
| **IM 渠道 / 外部集成** | Slack、Telegram、Discord、飞书、微信、企业微信、钉钉、GitHub、Buzz；以及 `claude-to-deerflow` skill 从 Claude Code 遥控 |

---

## 11. MCP、可观测与生态

- **MCP 双向**：作为客户端通过 `langchain-mcp-adapters` 的 `MultiServerMCPClient` 消费 stdio/SSE/HTTP 三类 MCP server；也可作为 **MCP Server** 对外暴露（`backend/docs/MCP_SERVER.md`）。
- **MCP 安全**：每个 server 独立进程；stdio 命令限制在允许清单（默认 `npx`、`uvx`，可用 `DEER_FLOW_MCP_STDIO_COMMAND_ALLOWLIST` 扩展）；拒绝会导致任意代码求值的参数与环境变量。官方同时明确：**Gateway 管理员权限 ≈ 宿主机代码执行**，这是纵深防御不是安全边界。
- **追踪**：LangSmith / Langfuse（可同时使用），trace-id 贯穿日志、run 记录、checkpoint metadata 与 trace。
- **治理能力**：guardrails、循环检测、blocking-io 检测、checkpoint 保留策略（`checkpoint-retention-contract.md`）、summarization 策略。
- **性能**：MCP 工具按文件 mtime 失效缓存、配置加载一次并按文件变更重载、skills 启动解析后常驻内存；SSE 降低首 token 延迟并让长任务进度可见。

---

## 12. 部署与运维

```bash
git clone https://github.com/bytedance/deer-flow.git && cd deer-flow
make setup        # 交互向导：选 provider / 搜索工具 / sandbox 模式 / bash 权限，生成 config.yaml + .env（约 2 分钟）
make doctor       # 体检并给出可执行修复建议
# 方式一：Docker（推荐）——Nginx + Gateway + Frontend + Sandbox 全栈
# 方式二：本地开发（Python 3.12 + Node 22 + uv）
```
- **LangGraph Studio** 可选接入（`langgraph.json` 已备好 graphs/auth/http/checkpointer 四项）。
- **排障**：`make support-bundle` 产出脱敏 summary、面向 AI 提 issue 的 draft、可选证据 zip（不含 `.env`、原始消息、用户文件）。
- **鉴权**：本地账号（`/setup` 首建管理员）/ OIDC / SSO / JWT / PAT / session cookie，含细粒度权限（如 `threads:read`）。
- **安全模型（README 明确）**：默认设计为**本地可信环境（仅 127.0.0.1 回环）**；跨机访问需设 `BIND_HOST` 并配合 IP 白名单 / 前置认证 / VLAN 隔离。给出"不恰当部署 → 未授权调用 → 合规与法律风险"的直白警告。

---

## 13. 工程质量与社区

| 维度 | 表现 |
|---|---|
| 提交活跃度 | 52 周 **2,924 次**；近 12 周稳定在 26–137 次/周，**无停摆周** |
| 团队规模 | 100+ 贡献者（首页 100 人合计 2,816 次提交），头部 610 次——组织级投入，非个人项目 |
| 文档 | `backend/docs` 40 篇 + `docs` 13 篇，覆盖架构/API/配置/MCP/流式/线程生命周期/SSO/TUI/记忆/计划模式/checkpoint 保留契约/RFC 等 |
| 测试 | `backend/tests` 106 个条目（101 个 .py）+ 4 个 fixture 目录；CI 含 conformance 校验 |
| CI/CD | 16 条 GitHub Actions workflow；仓库自带维护者 skills（`smoke-test`、`blocking-io-guard`、`engineer-system-change`） |
| 国际化 | README 五语（中/英/日/法/俄）+ CHANGELOG 中英双份 |
| 发布管理 | Keep a Changelog + SemVer；2.1.0 里程碑 **765 个 PR** 集中发布；破坏性变更单独标注 |

---

## 14. 优势

1. **工程完整度是同类里最高的一档**：网关鉴权、沙箱隔离、SSE 流式、checkpoint 保留、IM 渠道、多租户项目、可观测——它是一套**能上生产的骨架**，而不是库。
2. **扩展面设计清晰**：模型（LangChain 类路径反射）、工具（config + MCP + 代码）、能力（`SKILL.md`）、编排（sub-agents）四层扩展点都有文档与约定。
3. **执行环境是真的**：Docker/E2B 隔离 + 虚拟路径挂载 + 线程级数据隔离，"带工具的聊天机器人"与"有执行环境的 agent"的差别被工程化落地。
4. **上下文工程有方法论**：渐进加载 skills、sub-agent 上下文隔离、自动+手动压缩、中间结果外置，针对"长任务不爆上下文"是一整套组合拳而非单点。
5. **进入门槛低**：`make setup` 向导 + `make doctor` + TUI 免网关启动 + 内嵌 Python client + 一句话交给 coding agent 安装。
6. **生态兼容**：对外 LangGraph SDK 兼容 API、LangGraph Studio 可接、MCP 双向、LangSmith/Langfuse 追踪。

## 15. 局限与风险

| 风险 | 说明 |
|---|---|
| **复杂度与上桌成本** | Docker + Nginx + Python 3.12 + Node 22 + 沙箱，仓库 67 MB；比轻量框架重一个数量级 |
| **Issue 积压大** | 894 个 open issue；迭代快意味着变更频繁 |
| **2.1.0 含破坏性变更** | ① trace-id 无条件下发并新增 `X-Trace-Id`；② 沙箱 `/mnt/skills` 改为托管投影，`DEER_FLOW_HOST_SKILLS_PATH`/`SKILLS_HOST_PATH` 废弃；③ E2B `sandbox.replicas` 变为进程级容量限制。升级需评估 |
| **v1 → v2 无共享代码** | 老用户迁移等于重做；搜到的旧资料可能不适用 |
| **生态绑定倾向** | README 推荐字节火山引擎方舟 Coding Plan、集成 BytePlus InfoQuest，企业选型需评估中立性 |
| **安全边界靠部署纪律** | 默认只绑 127.0.0.1；一旦暴露公网且未加白名单/前置认证，风险由部署方承担（官方已显著警告） |
| **浏览器控制有运维约束** | 需 `GATEWAY_WORKERS=1`（进程本地会话）、Playwright 为可选 extra、CDP 场景 SSRF 防护 fail-closed |
| **MVP 尚未完整** | 定时任务缺 `schedule_task` 工具/通知/渠道分发；PVC 模式下禁用 skill 的文件隔离未实现 |
| **默认单实例调度** | 多 Pod 需显式 `scheduler.multi_instance: true` |

## 16. 适合 / 不适合

**适合**
- 需要**长时程、多步骤、会写文件/跑代码**的通用 Agent 产品底座（研究、报告、PPT、数据分析、内容生产）
- 需要把 Agent 接入企业 IM（飞书/企微/钉钉/Slack/Teams 生态）与 Web 前端
- 想要一套**生产级参考实现**：网关分层、鉴权、checkpoint、沙箱隔离、可观测、流式
- 想要 skill 化扩展、MCP 生态接入、可控记忆的团队

**不适合**
- 只想学 LangGraph 图编排（`langgraph.json` + 中间件链 + 444 文件的 harness 包，学习曲线陡）
- 资源受限/单人玩具项目（67 MB + Node + Docker 栈）
- 对升级稳定性要求极高、不能承受破坏性变更的场景（除非锁版本）
- 需要严格中立、无厂商倾向的技术选型

---

## 17. 数据来源与核验

| 数据 | 来源 |
|---|---|
| star/fork/issue/license/体积/语言/topics | GitHub REST API `/repos/bytedance/deer-flow` |
| 52 周提交分布 | `/repos/bytedance/deer-flow/stats/participation` |
| Release | `/releases`（v2.0.0，2026-06-25） |
| 贡献者 | `/contributors?per_page=100`（100 人 / 2,816 次提交） |
| 依赖 | `backend/pyproject.toml`（原文摘录） |
| Graph 注册 | `backend/langgraph.json`（全文） |
| 架构 / 中间件 / 沙箱 / 工具 / 模型 / MCP / 线程状态 / 请求流程 / 安全 / 性能 | `backend/docs/ARCHITECTURE.md`（27KB 逐节） |
| 功能与用法 | `README.md`、`README_zh.md`、`CHANGELOG.md`、`backend/README.md` |
| 目录与测试规模 | GitHub `/contents/` 与仓库文件清单 |
