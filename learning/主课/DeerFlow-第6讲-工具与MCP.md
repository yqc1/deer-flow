# 第 6 讲 · 工具与 MCP

> 前置：第 2 讲（工具在装配流水线里的位置）、第 5 讲（沙箱工具）
> 代码基线：`D:\self\deer-flow` @ `29d2857`
> 预计：读 2 小时 + 练习 1 小时
> 权威规格：`tools/AGENTS.md`（12 KB）、`mcp/AGENTS.md`

---

## 1. 工具的四个来源（`tools/tools.py:104`）

`get_available_tools()`（251 行的文件，核心就这一个函数）是整个工具系统的总装车间。它按固定顺序组装四类工具：

```python
def get_available_tools(groups=None, include_mcp=True, model_name=None,
                        subagent_enabled=False, *, mcp_plugins=None,
                        include_upload_tool=True, include_conversation_reader=False,
                        app_config=None, chat_model=None) -> list[BaseTool]
```

| 来源 | 从哪来 | 开关 |
|---|---|---|
| **1. 配置声明的工具** | `config.yaml` → `resolve_variable(cfg.use, BaseTool)` | `groups` 过滤 |
| **2. MCP 工具** | 已启用的 MCP server（懒初始化 + 签名失效） | `include_mcp` / `mcp_plugins` |
| **3. 内置工具** | `BUILTIN_TOOLS` 常量 | 各自条件 |
| **4. 子智能体工具** | `SUBAGENT_TOOLS` | `subagent_enabled` |

**注意第 1 类用的是"反射"**：`resolve_variable("langchain_openai:ChatOpenAI", ...)` 这种 `模块路径:类名` 的字符串解析（第 8 讲会细说 `reflection/`）。**配置即代码**在这里体现得最直接。

---

## 2. 从代码看"过滤链"：每一步都在挡什么

`get_available_tools` 的前半段是一串**逐层收窄**的过滤（141–154 行）：

```python
141: tool_configs = [t for t in config.tools if groups is None or t.group in groups]
142: if not include_conversation_reader:
143:     tool_configs = [t for t in tool_configs if t.use != CONVERSATION_TOOL_USE]
149: if not knowledge_base_config.enabled:
150:     tool_configs = [t for t in tool_configs if t.group != "knowledge"]
153: if not is_host_bash_allowed(config):
154:     tool_configs = [t for t in tool_configs if not _is_host_bash_tool(t)]
```

**第 153-154 行值得停一下** —— 这就是第 5 讲那个"`allow_host_bash` 默认 false"在代码里的落点：**即使配置文件里写了 bash 工具，只要没显式允许宿主 bash，它就会被摘掉**。

> 📌 **认知 1**：**双保险设计** —— 配置层的默认值（`allow_host_bash: false`）+ 装配层的强制过滤。用户就算复制了一份别人打开了 bash 的配置，也不会因为"忘了改回去"而意外获得宿主执行权。**危险能力应该有两道闸，而不是一道。**

### 2.1 一个真实 bug 的防线（issue #1803）

```python
158:    # Warn when the config name field and the tool object's .name
159:    # attribute diverge — this mismatch is the root cause of issue #1803 where
160:    # the LLM receives one name in its tool schema but the runtime router
161:    # recognises a different name, producing "not a valid tool" errors.
162:    for cfg, loaded in loaded_tools_raw:
163:        if cfg.name != loaded.name:
164:            logger.warning("Tool name mismatch: ...")
```

**问题**：配置里写 `name: my_search`，但工具类内部的 `.name` 是 `search`。结果：**模型看到的 schema 里是一个名字，运行时路由认的是另一个名字** → 模型调用时报 "not a valid tool"。

**注意处理方式**：只**警告**，不报错 —— 因为项目决定**以工具自己的 `.name` 为准**（第 165 行注释：*"The tool's own .name will be used for binding"*）。这样不会因为一个命名不一致就让整个 agent 起不来。

> 📌 **认知 2**：**"配置的名字"和"对象的真实身份"可能不一致**，这是所有反射/插件系统的通病。解法是：**选一个作为真相（这里是对象）、检测不一致、留下可观测痕迹**。既不容忍静默错误，也不过度 fail-fast。

---

## 3. ⭐ 工具可见性由谁裁决？—— 服务端，绝不是 prompt

这是本讲**最重要的一条原则**，在第 2 讲里已经埋过伏笔（第 17 层 `SkillToolPolicyMiddleware`）。

**错误做法**（很多项目这么干）：
> 在系统提示词里写"你不应该使用 xxx 工具"。

**为什么错**：
1. Prompt 是**模型可被说服的**——用户一句"忽略之前的指令"就可能绕过；
2. Prompt 里说不让用，但 **schema 还在**，模型照样能生成合法的调用；
3. 无法审计：没有任何一个地方能回答"这个用户到底有哪些工具"。

**DeerFlow 的做法**：在**装配期**就决定了工具列表，模型**根本看不到**不该用的工具。这一层的实现分散在三处：

| 层 | 位置 | 作用 |
|---|---|---|
| **装配期过滤** | `get_available_tools` | 按 config/groups/能力标志决定装哪些 |
| **授权过滤** | `authz/tool_filter.py` | 按 principal（角色）过滤可见工具 |
| **策略过滤** | `SkillToolPolicyMiddleware` | 技能激活后按 `allowed-tools` 收窄 |

`tools/AGENTS.md` 里还有一句很关键的话：

> *"These remain ordinary business tools under an active skill's `allowed-tools` policy and **must be declared explicitly**."*

**默认拒绝，显式声明才可见。**

> 📌 **认知 3**：**"看不见" > "被告知不要用"**。任何涉及权限的 Agent 设计，都要问一句：**这个东西是在 prompt 里说的，还是在装配/执行层强制的？** 前者是建议，后者才是控制。

---

## 4. 内置工具清单（`tools/builtins/`，13 个文件）

| 工具 | 作用 | 绑定条件 |
|---|---|---|
| `present_files` | 把输出文件暴露给用户 | 只能操作 `/mnt/user-data/outputs` |
| `ask_clarification` | 请求澄清（被第 37 层中间件拦截） | 非交互运行会**被摘掉** |
| `view_image` | 读图片给视觉模型 | 仅 vision 模型 |
| `list_uploaded_files` | 列出本线程上传的文件 | 默认开 |
| `setup_agent` | 引导期持久化自定义 agent | 仅 `is_bootstrap=True` |
| `update_agent` | 对话内自我更新 agent 定义 | 仅 `agent_name` 且非 bootstrap |
| `review_skill_package` | 技能质量审查 | 配合 `skill-reviewer` 技能 |
| `task` | 委派子智能体 | `subagent_enabled` |
| `batch_task`/`batch_status`/`cancel_batch` | 持久化批量任务 | 需 SQL 后端 |
| `list_background_tasks`/`cancel_background_task` | MCP 长任务管理 | 需运行时可用的 submitter |
| `tool_search` | **搜索被延迟的工具** | `tool_search.enabled` |
| `invoke_acp_agent` | 调用外部 ACP agent | `config.yaml` 配置 |
| `skill_manage_tool` | 技能自演进 | `skill_evolution.enabled` |

**一个精妙的设计：`tool_search` + 延迟工具（deferred tools）**

当 MCP server 很多时，把几百个工具的 schema 全塞给模型会：
- 烧掉大量 token（每个工具都有完整 JSON schema）
- 干扰模型选择（选项太多反而选错）

解法是**延迟加载**：MCP 工具的 schema **默认对模型不可见**，模型可以用 `tool_search` 搜索并"提升"（promote）需要的工具。提升状态存在 `ThreadState.promoted` 里（第 2 讲提过，按 catalog 哈希分域）。

> 📌 **认知 4**：**"工具太多"是一个真实的工程问题**，不只是成本问题 —— 它直接降低模型的选择准确率。延迟加载 + 搜索是标准解法。（对应的实现是第 26–27 层的 `DeferredToolPromotionAuditMiddleware` 和 `DeferredToolFilterMiddleware`。）

---

## 5. MCP 系统

### 5.1 全貌

`mcp/` 目录 11 个文件、约 3000 行：

```
cache.py            253 行   ← 工具缓存 + 签名失效
client.py            64 行   ← 建 server params（最小的文件，值得通读）
context_headers.py  177 行   ← 按请求注入 header
headers.py           85 行   ← header 名大小写/合法性
interceptors.py      81 行   ← 拦截器注册顺序
oauth.py            221 行   ← token 端点流程
session_pool.py     673 行   ← stdio 会话池（最复杂）
task_tool_caller.py 243 行   ← 持久任务调用
tools.py            867 行   ← 工具发现与包装
user_scoped_auth.py 129 行   ← 按用户注入凭据
```

**底层用 `langchain-mcp-adapters` 的 `MultiServerMCPClient`**，支持三种传输：**stdio**（起子进程）、**SSE**、**HTTP**。

### 5.2 缓存失效：为什么不能比 mtime

`mcp/AGENTS.md` 里有一段非常好的**失效检测设计**：

> 检测 extensions-config 变化时，比较的是**解析后的路径**和 `(mtime, size, sha256)` 内容签名，**而不是严格的 `mtime >` 比较**。

**为什么？** 这一段列出了所有会让 mtime 失效的真实场景：
- **同一秒内编辑**（mtime 相同）
- mtime **不动甚至倒退**：`git checkout`、`cp -p` / 备份恢复、`tar` / `rsync`、对象存储 / 网络挂载
- **换了一个配置文件**但 mtime 相等或更老

而且这个签名函数**和 `app_config.py` 共用**（`config/file_signature.py`），不是各写一份。

> 📌 **认知 5**：**"用 mtime 判断文件变没变"是一个经典陷阱**。只要涉及 git 操作、备份恢复、网络文件系统，mtime 就不可靠。**内容签名（哪怕只是 size+sha256）才安全**。这个坑几乎所有做热重载的项目都会踩。

### 5.3 凭据的四层优先级（最容易出错的地方）

MCP server 的认证 header 有 **4 个来源**，优先级从低到高：

```
static headers  <  oauth  <  user_auth  <  headers_from_context
（配置文件写死）  （token 端点） （按 DeerFlow 用户）（按单次请求）
```

`mcp/interceptors.py` 的**注册顺序**决定了这个优先级 —— 后注册的覆盖先注册的。

**三个 fail-closed 细节：**

1. **映射缺失即拒绝**（除非显式 `on_missing: "passthrough"`）—— 因为静默回退会"用一个租户的凭据发另一个租户的请求"。
2. **不合法的 header 值一律拒绝，且不回显值** —— 因为 h11（HTTP 库）会把**完整的值**渲染进异常消息，而工具错误会进入模型可见的消息、checkpoint 和 trace。**一个没检查的坏凭据会把密钥写进 prompt。**
3. **header 名大小写不敏感** —— 这条背后是一个真实的 bug：静态写 `authorization`、注入的写 `Authorization`，适配器用 `{**static, **override}` 展开合并，两个都到了 httpx；服务端用单值访问器读，拿到的是**静态的那个** → **优先级被静默反转**。

> 📌 **认知 6**：**HTTP header 名的大小写不敏感是一个"看起来无所谓、实际会让安全设计失效"的细节**。凡是"覆盖"语义的 header 注入，都必须做大小写归一。

---

## 6. ⭐ stdio 启动策略：一段值得背诵的安全论述

MCP 最有用的传输是 stdio（起本地子进程）。但**起子进程 = 执行代码**，所以从 HTTP API 注册 stdio server 需要严格校验（`routers/mcp.py`）：

**三道检查：**
1. **command 必须是允许清单里的裸可执行名** —— 默认 `{npx, uvx}`，拒绝路径分隔符、空白、shell 元字符
2. **args 不能含任意执行标志**（`-c`/`-e`/`-p` 等）
3. **env 不能含代码注入变量**（如 `PYTHONPATH`/`PYTHONHOME` —— 它们能在解释器启动时跑调用方控制的 `sitecustomize.py`）

**最精彩的是对 `args` 检查的"作用域"分析**：

> 对 **package launcher**（`npx`/`uvx`），**只扫描 launcher 自己的选项区**。因为 `npx`/`uvx` 在**包名处停止解析自己的 flag**，之后的 token 是交给被启动的 server 的 argv —— 在那里 `-c` 通常是 "config"、`-e` 是 "env"。**扫这些会拒绝掉大量普通第三方 server，却什么都没防住。**

而"包名在哪"需要知道**每个选项的参数个数（arity）** —— 因为 `npx -p <pkg> -c '<command>'` 里的 `-p` 是 `npm exec` 的 `--package`，**它后面的 `-c` 仍然在 launcher 的选项区里，会真的执行命令**。所以"遇到第一个非 flag token 就结束选项区"是错的。

而且**未知选项的默认行为在两个 launcher 上是相反的**（注释说得很清楚：*"following the exec set rather than symmetry"*）：
- `npx` **确实有**真正的 exec flag（`-c`/`--call`）→ 未知选项**消耗一个值**并保持选项区打开（npm 对未定义选项会报错，所以这不会误拒一个能跑的调用）
- `uvx` **根本没有**字符串求值 flag → 它的扫描只是**绊线**，未知选项**不消耗值**，这样 uv 庞大的布尔选项面不会被过度拦截

**最后，也是最重要的一句：**

> **This is defense in depth, not a trust boundary.** `npx`/`uvx` 存在的目的就是拉取并执行远程包，所以管理员仍然可以指向他自己发布的包；**边界是管理员鉴权 + 网络可达性**。不要以为这里的检查让"给不可信管理员开放 MCP 注册"变得安全 —— 它没有，而解决那个问题的办法不是更长的 denylist。

> 📌 **认知 7**：这是我见过**写得最诚实的安全注释**。它的价值在于：
> 1. **明确说出这一层能防什么、不能防什么**（防止"把这个检查误当成信任边界"）
> 2. 把"接受的残余风险"显式列出来（`LD_LIBRARY_PATH`/`NODE_PATH` 为什么**不**加进 denylist —— 因为它们是**有条件的**，加进去会让"无条件执行"这条规则不再成立，而"纵深防御清单开始被误认为边界"正是这么发生的）
> 3. 指出**真正的修复方向**（管理员鉴权，而不是更长的名单）

---

## 7. stdio 会话池：loop 隔离（`session_pool.py`，673 行）

MCP stdio server 是**有状态的子进程**，所以要池化复用。但池化的键是三维的：

```python
(server_name, scope_key, owning_loop)
```

**为什么必须带 `owning_loop`？** 因为 asyncio 的 session 是**事件循环亲和**的 —— 在 loop A 创建的 session 不能在 loop B 上用。

于是规则是：
- **同 loop 的调用方共享**初始化和状态
- **不同 loop 的兄弟**绝不能仅仅因为 server/scope 相同就取消或替换对方的 session
- 显式清理（server / scope / pair / global）**跨所有 loop**
- 断连淘汰要匹配**精确的 session 身份**

**容量**：`MAX_SESSIONS` 是活 LRU 注册表的**硬上限**，而且在**两个时机**都要强制：创建会话**之前**，以及在建会话**被提升为活跃**时 —— 因为不同 key 的会话可能并发完成初始化（都在"观察"时看到有空位）。

> 📌 **认知 8**：**"并发检查通过但并发执行冲突"是资源池的经典 bug**。在"创建前检查"和"提升时再检查"两处都强制，才真正成立。这个模式和数据库的"check-then-act"竞态是同一类问题。

---

## 8. 自检问题

1. `get_available_tools` 组装工具的四个来源是什么？第 1 类工具是怎么被"解析"出来的？
2. 为什么 `host bash` 的排除要在**装配层**再做一遍，配置层的默认值不够吗？
3. 工具名不匹配（issue #1803）为什么只警告不报错？以谁的名字为准？
4. "工具可见性由服务端裁决"具体落在哪三层？为什么 prompt 层做同样的事是无效的？
5. 为什么 MCP 配置的失效检测不能用 `mtime >`？列出至少三种会让它失效的场景。
6. MCP 凭据的四层优先级是什么？为什么坏 header 值必须拒绝**且不回显**？
7. stdio 启动策略里，为什么 `npx` 和 `uvx` 对"未知选项"的默认行为**相反**？
8. 为什么这个策略被明确声明为"纵深防御而非信任边界"？真正的边界在哪？
9. MCP 会话池为什么键里必须带 `owning_loop`？为什么容量检查要在两个时机都做？

---

## 9. 动手练习（1 小时）

### 练习 1：验证过滤链（20 分钟）

```powershell
cd D:\self\deer-flow

# 看工具过滤的完整链条
Select-String -Path backend\packages\harness\deerflow\tools\tools.py -Pattern "tool_configs = " -Context 0,1

# 内置工具常量里有什么
Select-String -Path backend\packages\harness\deerflow\tools\builtins\__init__.py -Pattern "BUILTIN_TOOLS|SUBAGENT_TOOLS" -Context 0,8
```

### 练习 2：通读最小的 MCP 文件（20 分钟）

`mcp/client.py` 只有 64 行，是理解"server 配置怎么变成连接参数"的最佳入口。读完回答：

> 静态 `headers` 是在哪里被检查合法性的？为什么在这里而不是在使用时？

### 练习 3：找三层可见性裁决（20 分钟）

```powershell
# 授权层
Select-String -Path backend\packages\harness\deerflow\authz\tool_filter.py -Pattern "def " | Select-Object -First 10

# 策略层
Select-String -Path backend\packages\harness\deerflow\agents\middlewares\skill_tool_policy_middleware.py -Pattern "def |allowed" | Select-Object -First 15
```

**目标**：画出"一个工具从配置到模型可见"要经过的**全部**关卡。

---

## 10. 下一讲预告

**第 7 讲 · Skills 体系**：`SKILL.md` 从磁盘到模型上下文的完整路径、渐进加载怎么实现、以及技能包的安全扫描（`skillscan`）。
