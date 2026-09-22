# 第 8 讲 · 模型工厂与配置系统

> 前置：第 2 讲（模型在装配流水线里的位置）、第 4 讲（为什么有些配置必须重启）
> 代码基线：`D:\self\deer-flow` @ `29d2857`
> 预计：读 2 小时 + 练习 1 小时
> 权威规格：`models/AGENTS.md`、`config/AGENTS.md`

---

## 1. 从一行 YAML 到一个模型实例

回到第 2 讲那张配置示例：

```yaml
models:
  - name: gpt-4o
    display_name: GPT-4o
    use: langchain_openai:ChatOpenAI      # ← 这一行是关键
    model: gpt-4o
    api_key: $OPENAI_API_KEY
    supports_vision: true
```

这行 `use: langchain_openai:ChatOpenAI` 的执行路径：

```
"langchain_openai:ChatOpenAI"
        ↓  split(":")
("langchain_openai", "ChatOpenAI")
        ↓  importlib 导入模块
        ↓  getattr(module, "ChatOpenAI")
  类对象
        ↓  create_chat_model(name, thinking_enabled)
  实例（带 thinking/vision 变换）
```

**这个机制叫"反射解析"**，实现在 `deerflow/reflection/` 的 `resolve_variable()`。它在整个项目里反复出现：

| 用在哪 | 例子 |
|---|---|
| 模型 | `langchain_openai:ChatOpenAI` |
| 工具 | `deerflow.community.tavily.tools:TavilySearch` |
| 沙箱 provider | `deerflow.sandbox.local:LocalSandboxProvider` |
| 护栏 provider | `guardrails_config.provider.use` |
| 扩展中间件 | `extensions.middlewares` 里的类路径 |

> 📌 **认知 1**：**"配置即代码"的代价是把类路径当成了公开 API。** 一旦有人在配置里写了 `mymodule:MyTool`，改名就是破坏性变更。所以这个项目对工具名不一致（第 6 讲 issue #1803）只警告不报错 —— 因为**配置里的字符串生命周期比代码长得多**。

**一个贴心的细节**：provider 模块缺失时，反射解析器会给出**可操作的安装提示**（例如 `uv add langchain-google-genai`），而不是抛一个裸的 `ImportError`。

---

## 2. `$ENV_VAR` 解析：小机制，大后果

配置里任何以 `$` 开头的值都会被解析成环境变量：

```yaml
api_key: $OPENAI_API_KEY
```

**为什么重要？** 因为它决定了**配置文件里能不能出现明文密钥**。而这条规则又直接导致后面第 10 节那个"绝不能序列化模型回磁盘"的设计。

**一个边界行为要注意**：规格明确写了 —— *"an unset variable becomes `""`"*（未设置的变量变成**空字符串**，而不是报错）。

> 📌 **认知 2**：**"未设置 = 空字符串"意味着错误会延后到调用时才发现**（模型认证失败），而不是配置加载时。这是可接受的取舍（配置加载不该因为一个可选密钥就崩），但要意识到**它把失败从"启动时"推迟到了"运行时"**。

---

## 3. 能力标志与 per-model 覆盖

`ModelConfig` 上有几个"声明式能力"字段：

| 字段 | 作用 |
|---|---|
| `supports_thinking` | 是否支持扩展思考 |
| `supports_vision` | 是否支持图片（决定第 24 层 `ViewImageMiddleware` 装不装） |
| `when_thinking_enabled` | **开启思考时**注入什么参数 |
| `when_thinking_disabled` | **关闭思考时**注入什么参数 |

最后两个是关键设计：**它们让"思考开关"变成一个配置驱动的变换，而不是代码里的 if-else**。

`models/AGENTS.md` 里举了真实例子 —— vLLM 上的 Qwen 推理模型：

```yaml
when_thinking_enabled:
  extra_body:
    chat_template_kwargs:
      enable_thinking: true
```

而且它**同时兼容旧的 `thinking` 别名**（向后兼容）。

**一个真实的 Python 陷阱**（规格专门警告）：

> 一个 per-request 的 `reasoning_effort` kwarg 会从 `kwargs` 里 pop 出来分层覆盖 —— **绝不能让同一个 key 同时经 `kwargs` 和 profile 设置到达构造器**，否则 Python 抛 `got multiple values for keyword argument`，那个模型就**永远建不出 lead agent**。

> 📌 **认知 3**：**"配置合并"最容易出的 bug 就是同一个参数走了两条路。** 解法是明确的**分层顺序**（per-request > profile > 变换），而且每一层都要保证 key 只走一条路。

---

## 4. Provider 补丁：真实世界的脏活

`models/` 目录里有一批文件名很直白的东西：

```
patched_deepseek.py    patched_mimo.py      patched_minimax.py
patched_openai.py      patched_stepfun.py   vllm_provider.py
claude_provider.py     mindie_provider.py   openai_codex_provider.py
```

**这些是什么？** 是"上游 LangChain 的 provider 实现在某些真实端点上不好使"的补丁。

> 📌 **认知 4**：**看到这类文件就该明白：接入真实世界比接 API 文档难得多。** 每个补丁背后都是"某个厂商的返回格式和规范不一致"。这是**任何做多 provider 支持的项目都逃不掉的成本**，区别只在于你是把它散落在业务代码里，还是收敛到 `models/patched_*.py` 里。
>
> **收敛到独立文件是正确做法** —— 上游修了之后可以直接删文件，而不是从业务逻辑里"抠"出补丁代码。

**`vllm_provider.py` 里的一个精妙设计** —— `cumulative_stream_usage`：

有些端点**在每个流式 chunk 里重复累计的 token 总量**（而不是增量）。直接累加会得到一个巨大的错误数字。provider 的处理：

```
只在有稳定 completion id 时把快照转成增量
按 id 隔离交错的流
否则原样保留 usage
per-model 跟踪加锁保护，在尾部空 choices 帧清空
软上限 1024 个 id，只淘汰空闲 ≥1 小时的条目（活跃流可以暂时超限，以免淘汰破坏它们的增量）
```

> 📌 **认知 5**：**"软上限 + 只淘汰空闲项"是缓存淘汰的正确姿势** —— 硬性淘汰活跃条目会造成数据正确性问题（这里的增量会算错），所以宁可临时超限。**缓存容量是性能问题，淘汰活跃项是正确性问题，两者不能混。**

---

## 5. 凭证加载：一个 one-shot 陷阱

`credential_loader.py` 里有一段非常值得学的分析：

`$CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR` 是**一次性**的交接：
- 如果是个 **pipe**，读一次就返回 EOF
- 如果是个 **file**，读完之后 offset 被推进，再读就是空

而 `create_chat_model` **每次运行都建新实例**（lead agent、标题生成、摘要、子智能体都要建）。所以：

```
_read_secret_from_file_descriptor 必须按 (env_var, fd) 缓存非空密钥，
且读操作要在锁里 —— 否则后续实例拿不到凭证，
Anthropic SDK 会在发送前抛 TypeError: Could not resolve authentication method
```

**三个刻意的设计决策**（注释都写了理由）：
1. **不缓存空读和 `OSError`** —— 只缓存成功的非空值
2. **key 用描述符号本身** —— 因为"关闭的交接应该继续供给它的 token"，而"进程内被回收复用的描述符号上的新密钥不该被误读"
3. **缓存是进程级的** —— 所以新进程（比如 uvicorn `--reload` 的 worker）**无法恢复已经耗尽的描述符**

> 📌 **认知 6**：**"一次性资源 + 多次消费"是所有缓存 bug 的温床。** 这类问题的排查思路：**先问这个资源能不能重复读**。不能的话，就必须在第一次读到时缓存，并明确缓存的生命周期和失效条件。

---

## 6. `request_admission`：进程级请求节奏控制

`models[].request_admission` 给每个模型挂一个 `BaseRateLimiter`：

```yaml
models:
  - name: gpt-4o
    request_admission:
      requests_per_minute: 60
      group: shared-provider-account    # 可选；默认用模型配置名
      max_wait_seconds: 300
      max_queue_size: 256
```

**几个设计点**：

| 点 | 说明 |
|---|---|
| **同 group 共享 FIFO** | 跨模型实例、跨线程、跨事件循环都共享一个队列 |
| **策略注册后不可变** | 冲突设置**直接让构造失败**，而不是悄悄重置一个正在生效的预算 |
| **单调最小间隔** | **不发放空闲期累积的突发额度** —— 这对"保护上游账号"比"允许突发"更重要 |
| **有界等待者不占执行器线程** | 在 `finally` 里注销 |
| **工厂剥掉策略并设 `max_retries=0`** | 让中间件的重试**重新进入**准入，而不是绕过它 |

**最重要的一条边界声明**：

> *"This limits model invocations, not tokens or a distributed provider account"* —— 它限的是**调用次数**，不是 token，也**不是分布式的**（是进程内的）。

> 📌 **认知 7**：**"限流器必须声明它限的是什么、以及它的作用域"** —— 进程内 vs 分布式、请求数 vs token 数。含糊的限流器会让运维以为配额受保护，实际没有。这个例子还顺带说明：**重试必须重新过准入**，否则重试风暴会绕过限流（设 `max_retries=0` 就是为此）。

---

## 7. 配置系统全貌

`config/` 目录 **53 个模块、5,139 行**。组织方式是**一个子系统一个模块**：

```
app_config.py          688 行  ← 总装配
database_config.py     273 行
model_config.py         68 行
sandbox_config.py      memory_config.py     skills_config.py
auth_config.py         guardrails_config.py loop_detection_config.py
...共 53 个
```

**四条值得记的机制：**

### 7.1 配置版本

`config.example.yaml` 有 `config_version`（当前 **46**）。启动时 `AppConfig.from_file()` 比对用户版本和示例版本，过期就警告。用 `make config-upgrade` 自动合并缺失字段。

**为什么需要这个？** 因为配置文件是**用户持有的、长期存在的**，而 schema 一直在演进。没有版本号就无法给出"你可能缺哪些字段"的准确提示。

### 7.2 配置优先级链（四层）

```
1. 显式传入的 config_path 参数
2. DEER_FLOW_CONFIG_PATH 环境变量
3. 当前目录的 config.yaml（backend/）
4. 父目录的 config.yaml（项目根，【推荐】）
```

`extensions_config.json` 同理。而且规格指出了一个**有意的非对称**：

> 前两层（1、2）是"操作员断言必须用这个文件"，所以**文件缺失就抛 `FileNotFoundError`**；只有回退搜索模式（3、4）找不到时返回 `None`。

### 7.3 缓存 + 内容签名

`get_app_config()` 会缓存解析结果，但**在解析后的路径或文件内容签名变化时自动重载**。签名包含文件元数据 + 内容摘要。

（这就是第 6 讲 MCP 缓存讲过的同一套机制 —— **`config/file_signature.py` 是共享的**，不是各写一份。）

### 7.4 运行时的"读原始文件再合并"

规格里有一句极其重要的话：

> Runtime writers（MCP router、skill toggle、`DeerFlowClient`）**读原始文件**（`read_raw_extensions_config`），合并进去，校验，然后写那个 raw dict。**它们从不把 `ExtensionsConfig` 模型序列化回磁盘**：它的**已解析值会把密钥以明文持久化，并抹掉引用**。

> 📌 **认知 8**：这是 **`$ENV_VAR` 机制带来的必然推论**。
>
> 假设运行时 API 修改一个 MCP server 的配置：如果它把"已解析的配置对象"写回磁盘，那么配置文件里的 `api_key: $OPENAI_API_KEY` 会变成 `api_key: sk-真实密钥` —— **一个改配置的 API 调用悄悄把密钥写进了明文文件**。
>
> **教训：当配置支持"引用"时，任何写回都必须基于原始文本，绝不能基于已解析的对象。**

---

## 8. ⭐ 热重载边界：把约束变成机器可校验的数据

`config/reload_boundary.py` 是**本讲最值得学的一个设计**。

### 8.1 问题

有些配置改了立刻生效，有些必须重启。怎么让运维知道哪些是哪些？

**常见做法（不好）**：在文档里写一段散文"以下配置需要重启..."

**DeerFlow 的做法**：一个**单一真相源**的注册表：

```python
STARTUP_ONLY_PREFIX = "startup-only:"

STARTUP_ONLY_FIELDS: dict[str, str] = {
    "plugins": ("load_extensions() runs once during create_app() and the "
                "process-wide middleware registry is not rebuilt on config.yaml "
                "edits; adding, removing or reconfiguring a plugin requires a restart."),
    "database": ("init_engine_from_config() runs once during langgraph_runtime() "
                 "startup; the SQLAlchemy engine holds the connection pool and is "
                 "not rebuilt on config.yaml edits."),
    ...
}
```

当前注册 **18 个**：`plugins`、`database`、`checkpointer`、`run_events`、`agent_storage`、`stream_bridge`、`sandbox`、`skills.container_path`、`log_level`、`logging`、`channels`、`channel_connections`、`scheduler`、`mcp_tasks`、`subagent_runtime`、`subagent_batches`、`run_ownership`、`dedupe_storage`。

### 8.2 三个精妙之处

**① 理由必须说明"是什么代码捕获了快照"**

注释明确要求：

> reason 文本必须解释**什么代码捕获了快照** —— 而不只是"这个字段需要重启" —— 这样改值的运维知道**该重启哪个子系统**。

看 `database` 的理由：它点名 `init_engine_from_config()` 和"SQLAlchemy engine 持有连接池"。运维一看就知道：**不只是重启进程，连接池也是原因**。

**② 边界在 IDE hover 里就可见**

注册表里的字段，其 Pydantic `Field(description=...)` 必须带 `"startup-only:"` 前缀 —— 于是**你鼠标悬停在 `AppConfig.database` 上就能看到"这是启动期字段"**，不用去翻文档。

**③ CI 双向校验**

> `test_reload_boundary` 强制**两个方向**：注册的字段**必须**在 schema 里用这个前缀；**任何**用了这个前缀的 schema 字段**必须**在注册表里。

**双向**是关键 —— 单向校验会漏掉"注册表里有、schema 里忘了标注"或反之。

### 8.3 还有一条前瞻性注释

> *"Any future 'needs restart' scanner — operator tooling, lint hooks, doc generators — should drive off this registry rather than re-parsing prose."*

> 📌 **认知 9**：**把约束从"文档里的散文"变成"机器可校验的数据结构"**，收益是三重的：
> 1. **能 CI 校验**（防止漂移）
> 2. **能多路复用**（IDE hover、运维工具、文档生成器都读它）
> 3. **改一处生效全局**（不会出现"文档说 A、代码是 B"）
>
> 这个模式可以套用到任何"人类需要知道、但机器也需要校验"的约束上。

### 8.4 一个例外

`scheduler.recursion_limit` 是这一节里的**唯一例外** —— 它在每次调度派发时读 `get_app_config()`，所以改 YAML 下一次运行就生效，**不用重启 poller**。

> 📌 **认知 10**：**"注册表 + 显式记录的例外"比"完美的规则"更实用**。例外被写进规格（而不是默默存在），才不会在下次重构时被误当成 bug 修掉。

---

## 9. 自检问题

1. `use: langchain_openai:ChatOpenAI` 是怎么变成一个模型实例的？为什么说"配置即代码"的代价是把类路径变成了公开 API？
2. `$ENV_VAR` 的"未设置 = 空字符串"行为把失败推迟到了什么时候？这个取舍合理吗？
3. `when_thinking_enabled` 相比"代码里写 if"好在哪？
4. "同一个 key 同时经 `kwargs` 和 profile 到达构造器"会发生什么？
5. 为什么 MCP 的 `cumulative_stream_usage` 缓存要设"软上限 + 只淘汰空闲项"？
6. `CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR` 为什么必须缓存？为什么 key 要用描述符号本身？
7. `request_admission` 限的到底是什么？它的作用域有多大？为什么工厂要设 `max_retries=0`？
8. 为什么运行时写入者**绝不能**把 `ExtensionsConfig` 模型序列化回磁盘？后果是什么？
9. `STARTUP_ONLY_FIELDS` 的三个设计精妙之处分别是什么？为什么 CI 校验必须**双向**？
10. 为什么 `scheduler.recursion_limit` 要作为例外？把它排除在外有什么风险，项目怎么处理的？

---

## 10. 动手练习（1 小时）

### 练习 1：看完整的重启清单（15 分钟）

```powershell
cd D:\self\deer-flow
# 看注册表里所有必须重启的字段
Select-String -Path backend\packages\harness\deerflow\config\reload_boundary.py -Pattern '^    "' |
  ForEach-Object { ($_.Line -split '"')[1] }
```

**目标**：不看本文档，数出有多少个（答案：18 个 + 1 个例外）。

### 练习 2：追一遍反射（20 分钟）

```powershell
# reflection 模块怎么解析 "module:Attr"
Get-ChildItem backend\packages\harness\deerflow\reflection\*.py | Select-Object Name
Select-String -Path backend\packages\harness\deerflow\reflection\resolvers.py -Pattern "^def " | Select-Object -First 10
```

**目标**：找到"模块缺失时给出安装提示"的那段代码。

### 练习 3（进阶）：判断一个配置是热重载还是需重启（25 分钟）

对下面这些配置项，**不查文档**先自己判断，再去 `reload_boundary.py` 和 `config/AGENTS.md` 核对：

| 配置项 | 你的判断 | 实际 |
|---|---|---|
| `models[*].max_tokens` | ? | ? |
| `sandbox.use` | ? | ? |
| `summarization.*` | ? | ? |
| `skills.container_path` | ? | ? |
| `memory.*` | ? | ? |
| `tools[*]` | ? | ? |
| `database.backend` | ? | ? |

**判断依据**：问自己"**有没有某个进程级单例在启动时捕获了它？**" —— 引擎、连接池、IM 客户端、日志 handler、注册表。捕获了就必须重启。

---

## 11. 下一讲预告

**第 9 讲 · 记忆与上下文工程**：DeerMem 的作用域写入门、摘要压缩与 `/compact` 的共用代码、以及 token 预算的分层控制。
