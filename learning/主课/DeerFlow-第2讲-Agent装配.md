# 第 2 讲 · Agent 是怎么"装"出来的

> 前置：第 0 讲（四层结构）、第 1 讲（`start_run` 里 `resolve_agent_factory` 决定了跑哪个 agent）
> 代码基线：`D:\self\deer-flow` @ `29d2857`
> 预计：读 2 小时 + 练习 1 小时
> **这是全套课程里最重要的一讲。**

---

## 1. 起点：两个入口，不是一个

第 1 讲我们看到 `langgraph.json` 写着：

```json
"graphs": { "lead_agent": "deerflow.agents:make_lead_agent" }
```

但打开 `agents/__init__.py`（39 行，**全文值得读**），你会发现这个函数是个**薄壳**：

```python
20: def make_lead_agent(config: "RunnableConfig") -> Any:
21:     """Build the lead graph while keeping package-root imports lightweight.
22:
23:     LangGraph Server resolves configured graph factories directly from a
24:     module's __dict__, so this entrypoint must be a concrete module-level
25:     function rather than a value supplied only through __getattr__.
26:     """
27:     from .lead_agent import make_lead_agent as factory
28:     from .lead_agent.prompt import prime_enabled_skills_cache
29:
30:     prime_enabled_skills_cache()
31:     return factory(config)
```

**读懂这 12 行，你就理解了三个设计决策：**

| 现象 | 原因 |
|---|---|
| 为什么函数体里才 import？ | 让 `import deerflow.agents` 保持轻量，不把整个工具图和执行器拉进来 |
| 为什么不能写成 `__getattr__` 动态导出？ | LangGraph Server 直接从模块的 `__dict__` 里取工厂函数，动态属性拿不到 |
| 为什么要 `prime_enabled_skills_cache()`？ | 图构建前先把技能缓存预热 |

同文件还有 `__getattr__`（34 行起）做**惰性导出** `ThreadState` / `create_deerflow_agent` 等 —— 这就是"包根保持轻量"的具体手法。

> ⚠️ **重要**：`make_lead_agent` 的**签名和"返回裸图"这个约定是已发布的 ABI**。LangGraph Server 会直接调用它，两者都不能改。这是 AGENTS.md 明确写的。

### 真正的富入口

Gateway 用的其实是另一个函数（`agents/lead_agent/agent.py`）：

```python
802: def assemble_lead_agent(config, *, app_config=None) -> LeadAgentAssembly
```

`make_lead_agent` 只是它的薄包装（返回 `.graph`）。`LeadAgentAssembly` 多带一个 **descriptor**，由 `agents/assembly_descriptor.py::build_assembly_descriptor()` 生成，记录了**只有工厂才知道的四件事**：

1. 运行时覆盖后**实际解析出的模型**
2. 渲染后 prompt 的**哈希**
3. **授权过滤后**剩下的工具列表
4. **按顺序组合好的中间件栈**

> 📌 **认知 1**：descriptor 的存在说明一个设计原则 —— **"观测到的"必须等于"实际跑的"**。如果监控系统自己重新推导一遍模型和工具，就会出现"面板显示 A、实际跑 B"的漂移。所以让工厂把它知道的事实直接吐出来。

---

## 2. 装配流水线（agent.py 的调用链）

```
make_lead_agent(config)                    # 797  薄壳（ABI）
  └─ _make_lead_agent(config, app_config)  # 843
       └─ _assemble_lead_agent(...)        # 917
            ├─ build_middlewares(...)      # 484  ← 本讲主角
            ├─ get_available_tools(...)           （第 6 讲）
            ├─ create_chat_model(...)             （第 8 讲）
            ├─ apply_prompt_template(...)         （prompt.py）
            └─ create_deerflow_agent(...)   # factory.py（第 6 讲细讲）
```

先记住这张图，细节后面各讲填。

---

## 3. 主角：中间件链是怎么拼出来的

### 3.1 两层拼装

`build_middlewares()`（`agent.py:484`）**不是从零开始拼**，它第一件事是拿到"基础链"：

```python
551:    middlewares = build_lead_runtime_middlewares(**runtime_middleware_kwargs)
```

这个 `build_lead_runtime_middlewares` 定义在一个**看起来毫不相关**的文件里：
`agents/middlewares/tool_error_handling_middleware.py:331`

所以链路是：

```
基础链 build_lead_runtime_middlewares()    ← 第 1–14 层（也可被 subagent 复用）
        ↓
lead 专属 build_middlewares() 继续 append   ← 第 15–37 层
        ↓
最终 37 层中间件栈
```

> 📌 **认知 2**：**基础链可被 subagent 复用**（`build_subagent_runtime_middlewares`），lead 专属层才单独追加。这是"同一套运行时，两种装配"的复用设计。

### 3.2 三组结构（关键代码）

基础链的最后一行揭示了内部结构：

```python
322:    middlewares = [*outer_wrappers, *thread_hooks, *tail]
```

| 组 | 含义 |
|---|---|
| `outer_wrappers` | 包裹**模型调用/工具调用**的中间件（`wrap_model_call` / `wrap_tool_call`） |
| `thread_hooks` | 按线程生命周期跑的钩子（`before_agent` / `after_agent`） |
| `tail` | 收敛尾部的策略与安全检查 |

### 3.3 ⭐ 顺序铁律：**first in list = outermost**

这是整个中间件系统**最容易搞错**的一点。源码注释说得很直白：

```python
310:    # ToolProgressMiddleware must be outer (lower index) so its wrap_tool_call handler
311:    # chain includes ToolErrorHandlingMiddleware (inner), which stamps deerflow_tool_meta
312:    # on every result before ToolProgressMiddleware reads it in _update_state_from_result.
313:    # Framework rule: first in list = outermost (types.py: "compose with first in list as outermost layer").
```

**列表里下标越小 = 越外层 = 越早介入请求、越晚看到响应。**

```
请求 →  [0] 最外层 → [1] → ... → [n] 最内层 → 真实调用
响应 ←  [0] 最外层 ← [1] ← ... ← [n] 最内层 ←┘
```

所以读中间件代码时的正确姿势是：**先看它在列表里的位置，再猜它的行为**。一个"记账"型中间件必须在"写元数据"型中间件的**外面**，否则它读到的是没盖章的结果。

### 3.4 顺序不能乱 —— 有 CI 校验

```python
324:    # Ordering invariants are declared in deerflow.extensions.ordering and
325:    # validated once at the end of the composing builder, after extension
326:    # contributions are merged in — otherwise a contribution could silently
327:    # reverse an invariant this builder had already checked.
```

**顺序约束是显式声明 + 统一校验的**，不是靠注释约定。注意后半句的用意：校验必须放在"扩展合并**之后**"，否则第三方扩展可以偷偷把已经校验过的顺序反过来。

---

## 4. 37 层中间件的"地图"（不用背，要会查）

完整的权威清单在 **`agents/middlewares/AGENTS.md`**，那里按 1–37 编号列出了每一层的职责、位置约束和回归测试。你现在只需要建立**分层直觉**：

| 区段 | 层号 | 干什么 |
|---|---|---|
| **输入净化** | 1–4 | 用户输入消毒、工具输出预算、远程内容中和、PII 脱敏 |
| **运行环境** | 5–7 | 建线程目录、注入上传文件、**获取沙箱** |
| **容错** | 8–9 | 补全悬空 tool_call、把 provider 错误转成可恢复消息 |
| **执行门禁** | 10–14 | 授权、沙箱审计、写前必读、工具进度、回执与错误处理 |
| **上下文注入** | 15–18 | 日期/记忆、技能激活、技能工具策略、持久上下文 |
| **压缩与追踪** | 19–23 | 摘要压缩、待办、token 用量、标题、记忆写入 |
| **工具治理** | 24–29 | 图片、MCP 路由、延迟工具过滤、system 合并、子智能体限额 |
| **终止与安全** | 30–32 | 循环检测、token 预算 |
| **扩展与收尾** | 33–37 | 自定义扩展、空响应兜底、长度/安全终止、**澄清（必须最后一个）** |

**几个值得记住的"顺序为什么"**：

- **第 1 层 `InputSanitizationMiddleware` 必须在最外**：让**每一个**内层（包括 LLM 重试）看到的都是消毒后的消息。
- **第 13 层 `ReadBeforeWriteMiddleware` 要坐在 ToolProgress/ToolErrorHandling 外层**：被拦截的写入要**立即返回、不占用 ToolProgress 名额**。
- **第 14 层 `ToolReceiptMiddleware` 是最外层 `wrap_tool_call`**：因为第 10–13 层都可能**短路**（直接返回自己的 ToolMessage），内层的回执层会漏记这些结果。
- **第 37 层 `ClarificationMiddleware` 必须最后**：它通过 `Command(goto=END)` **中断整个图**，后面不能再有东西。

> 📌 **认知 3**：读 `AGENTS.md` 里那些"must sit outside/inner of ... because ..."的句子，比读实现代码更能理解设计意图。**它们是这套系统真正的"架构文档"。**

---

## 5. ThreadState：中间件之间传递状态的载体

文件：`agents/thread_state.py`（374 行）。它继承 LangGraph 的 `AgentState`，加了这些字段：

```
sandbox  thread_data  title  artifacts  todos
uploaded_files  viewed_images  goal  promoted
delegations  skill_context  summary_text
```

**关键在自定义 reducer**（决定"多个中间件同时写同一字段"时如何合并）：

| {字段} | reducer | 合并语义 |
|---|---|---|
| `artifacts` | `merge_artifacts` | 去重 |
| `viewed_images` | `merge_viewed_images` | 合并/清空 |
| `goal` | `merge_goal` | **保留活跃目标**，除非写入方主动替换 |
| `promoted` | `merge_promoted` | 按 catalog 哈希分域 |
| `delegations` | `merge_delegations` | 追加；同 id 后写胜；**终态不可降级**；有上限 |
| `skill_context` | `merge_skill_context` | 按路径去重，保留最近读取的 |
| `summary_text` | **LastValue（无 reducer）** | 直接覆盖 |

**两个精妙之处值得单独记住：**

1. **`skill_context` 只存"引用"不存"正文"** —— 存的是 name/path/description，不是 SKILL.md 的 body。这样状态不会因为加载了几个技能就爆掉。
2. **`summary_text` 不是 messages 里的一条** —— 它是独立的 LastValue channel，投影进模型请求时作为"持久上下文数据"，而不是伪装成一条消息。这避免了"摘要被当成对话历史"的语义污染。

---

## 6. 一个中间件的最小样板

别从 37 层里挑，从最简单的看起 —— `middlewares/thread_data_middleware.py`（**92 行，全文读**）。

它是第 5 层，职责单一：**给当前 thread 建目录**。

```
backend/.deer-flow/users/{user_id}/threads/{thread_id}/user-data/
    ├── workspace/     ← agent 的工作目录
    ├── uploads/       ← 用户上传
    └── outputs/       ← 最终交付物
```

注意它的身份解析：`resolve_runtime_user_id(runtime)`，会依次尝试 Gateway 运行时上下文、独立 LangGraph Server 鉴权，最后回退到 ContextVar / `"default"`。

> 这就是第 0 讲那条"harness 不依赖 app"的具体形态：**harness 不能 import app，所以用户身份只能通过 runtime 上下文/ContextVar 传进来，而不是直接读 Gateway 的 request。**

---

## 7. 自检问题

1. `make_lead_agent` 为什么是个"薄壳"而不是直接实现？它的什么部分是 ABI、不能改？
2. Gateway 用的富入口叫什么？它比薄壳多返回什么？为什么要多这个？
3. 中间件列表里"越靠前"意味着什么？请用 `ToolReceiptMiddleware` 或 `ReadBeforeWriteMiddleware` 举例说明为什么。
4. 为什么 `ClarificationMiddleware` 必须是最后一个？
5. `skill_context` 为什么只存引用不存正文？`summary_text` 为什么不做成一条 message？

---

## 8. 动手练习（1 小时）

```powershell
cd D:\self\deer-flow

# ① 看清"两层拼装"：基础链在哪个文件里
Select-String -Path backend\packages\harness\deerflow\**\*.py -Pattern "def build_lead_runtime_middlewares" |
  Select-Object Path, LineNumber

# ② 找到"first in list = outermost"这条铁律的定义处
Select-String -Path backend\packages\harness\deerflow\**\*.py -Pattern "first in list as outermost"

# ③ 数一数 lead 专属层 append 了多少个中间件
$f = 'backend\packages\harness\deerflow\agents\lead_agent\agent.py'
Select-String -Path $f -Pattern "middlewares\.append" | Measure-Object

# ④ 列出全部中间件文件，对照 AGENTS.md 的 37 层编号看
Get-ChildItem backend\packages\harness\deerflow\agents\middlewares\*.py |
  Select-Object -ExpandProperty Name

# ⑤ 【核心练习】读权威规格里你最关心的连续 5 层
Select-String -Path backend\packages\harness\deerflow\agents\middlewares\AGENTS.md -Pattern "^1[0-4]\." -Context 0,3
```

**进阶练习（真正检验是否读懂）**：
> 假设你要新增一个中间件，功能是"每次模型调用前，把当前 thread 的输出目录里所有文件名注入到 system 消息里"。
> 回答三个问题：① 它该放在哪一层附近？② 它实现 `wrap_model_call` 还是 `before_agent`？为什么？③ 它读取目录要放在 `before_agent` 里还是 `wrap_model_call` 里？为什么？

（提示：想想第 5 层 `ThreadDataMiddleware` 为什么必须在它前面，以及 `wrap_model_call` 每次调用都会跑。）

---

## 9. 下一讲预告

**第 3 讲 · 中间件体系深读**：从 37 层里挑 6 个代表（摘要压缩 / 记忆 / 技能激活 / 工具回执 / 循环检测 / PII 脱敏）逐个拆开，并教你用 grep 建立自己的"中间件 → 钩子"索引表。
