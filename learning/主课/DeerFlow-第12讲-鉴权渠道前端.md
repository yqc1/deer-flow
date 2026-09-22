# 第 12 讲 · 鉴权、渠道与前端

> 前置：第 2 讲（中间件链 Layer 1/Layer 2 的位置）、第 5 讲（sandbox:execute 闸门）、第 6 讲（工具可见性三层）
> 代码基线：`D:\self\deer-flow` @ `29d2857`
> 预计：读 2.5 小时 + 练习 1 小时
> 这是课程的最后一讲。

---

## 1. 授权的全貌：一个 Principal，五种资源

`harness/authz/` 只有 **851 行 / 10 个文件** —— 相对于它承担的责任，非常精简：

```
principal.py       49 行   <- 主体（谁）
provider.py        91 行   <- Provider 抽象
rbac.py           217 行   <- 内置 RBAC 实现（最大的一个）
adapter.py        119 行   <- 适配器
sandbox_authz.py  153 行   <- 沙箱专用闸门
runtime.py         67 行   <- 运行时装配
tool_filter.py     58 行   <- 工具过滤
outcome.py         41 行   <- 授权结果契约
enforcement.py     32 行   <- 强制点
```

### 1.1 授权的两个基本问题

任何授权系统都只回答两个问题：

| 问题 | 对应操作 | 用在哪 |
|---|---|---|
| **"这个主体能看到哪些 X？"** | `filter_resources(principal, resource_type, candidates)` | **装配期**：决定装哪些工具/技能/模型 |
| **"这个主体能不能对某个 X 做某个动作？"** | `authorize(principal, resource, action, target)` | **执行期**：每次调用前的二值判定 |

**这两个问题的区别很关键**：

- `filter_resources` 是**列表 → 子列表**，用于"给模型看什么"
- `authorize` 是**布尔**，用于"放不放行"

**为什么两个都要？** 因为**只看清单不够**：

> 规格（第 7 讲引用过）明确指出：*"a custom provider may allow `list` while denying `use`"* —— 一个自定义 provider 可能允许你"看到"某个模型但拒绝你"使用"它。

所以运行时会**先用 filter 得到可见清单，再用 authorize 逐个验证候选**。这是"**可见 ≠ 可用**"这条原则的落地。

> 📌 **认知 1**：**"能列出"和"能使用"是两个独立权限，不能用一个代替另一个。**
>
> 常见的错误设计是"列表就是权限"（列出了就说明能用）。这在简单场景下成立，但只要出现"你可以看到团队共享的模型，但你的配额不允许调用它"这类需求，就必须拆开。
>
> 注意检索模型时的实现细节：deny 之后不是简单放弃，而是**扫描可见清单里其他候选并逐个 re-verify**；如果都不行，才在 `fail_closed` 下抛错。**"降级到备选方案"也要走完整的授权检查**，不能因为"这是备选"就跳过。

### 1.2 五种资源类型

`rbac.py` 里有一张**显式的资源类型 → 配置键映射表**：

```python
_RESOURCE_POLICY_KEYS: dict[str, str] = {
    "tool":        "tools",
    "model":       "models",
    "skill":       "skills",
    "sandbox":     "sandbox",
    "mcp_server":  "mcp_servers",
    "route":       "routes",
}
```

**注意注释里的理由**：

> *"Prevents silent mis-lookup when `AuthzRequest.resource` (singular, e.g. 'tool') doesn't match the config key (plural, e.g. 'tools')."*

即：请求里的资源类型是**单数**（`tool`），配置键是**复数**（`tools`）—— 如果没有这张显式映射表，一次拼写不一致就会**静默地查不到策略**，而查不到策略的默认行为可能是"允许"。

**同一文件里还有一条同类防御**：

`_SUPPORTED_POLICY_KEYS = frozenset({"allow", "deny"})` —— **任何其他键（拼写错误、未知字段）在构造时就被拒绝**，理由是 *"to prevent silent mis-grants"*。

> 📌 **认知 2**：**在授权系统里，"查不到"绝不能等于"允许"。**
>
> 这里的两个防御都在防同一件事：**因为拼写/结构不匹配导致策略没生效，而系统继续放行。**
>
> 具体手法：
> - **单复数差异用显式映射表消除**（不靠约定）
> - **未知键在构造时拒绝**（fail loud at startup，而不是 fail silent at runtime）
>
> 第二条尤其重要：如果配置里写了 `alow: ["x"]`（拼错 allow），一个宽松的实现会**忽略未知键**，于是这条策略变成"没有 allow 也没有 deny" —— 而默认行为通常是允许。**在授权配置里，拼写错误必须让启动失败。**

---

## 2. 授权在系统里的四个落点

第 6 讲讲"工具可见性三层裁决"时给了一张表，这里补全成完整的授权地图：

| 落点 | 位置 | 时机 | 机制 |
|---|---|---|---|
| **① 路由权限** | `gateway/authz.py::resolve_route_permissions()` | 每个 HTTP 请求 | 六个注册权限，`resource="route"` |
| **② 装配期能力过滤** | 装配流水线（Layer 1） | 构建 agent 时 | `filter_resources` |
| **③ 执行期授权** | 中间件第 10 层（Layer 2） | 每次工具调用前 | `authorize` + `GuardrailAuthorizationAdapter` |
| **④ 沙箱闸门** | `authz/sandbox_authz.py` | 每次沙箱获取前 | `authorize(principal, "sandbox", "execute", target="*")` |

### 2.1 路由权限（①）：六个注册权限

路由授权用 `resolve_route_permissions()` 作为**唯一的 provider 集成点**（同时服务 `AuthMiddleware` 和纯装饰器鉴权）。启用时它评估**六个注册的 `threads:*`/`runs:*` 权限**，作为 `resource="route"` 请求，**target 是完整的 `resource:action` 字符串**。

**三个值得注意的实现约束：**

**① 决策按请求缓存**

> 决策用异步 provider API，并在 `AuthContext` 里**为请求缓存**；**装饰器不再调用 provider**。

即：一次请求里可能有多个装饰器要求权限，但 provider 只被问一次（每个权限一次）。

**② fail_closed 是"按权限作用域"的**

> Provider 解析或决策错误遵循 `authorization.fail_closed`，**按权限分别作用域**。

即：不是"一个权限出错就全拒绝"，而是**出错的那个权限按策略处理，其他权限不受影响**。

**③ 授权关闭时返回"完整的遗留权限集"，且不解析 provider**

> 当授权被禁用时，返回遗留的完整权限集，**不解析 provider**。

> 📌 **认知 3**：**"功能关闭"要有一个明确、可预测的语义，而不是"跳过检查所以什么都没有"。**
>
> 如果禁用授权时返回空权限集，那么所有路由都会 403 —— 系统直接不可用。所以正确语义是"**关闭 = 回到遗留的全权限行为**"。而且它**不解析 provider**（避免在关闭状态下还去初始化一个可能配置错误的组件）。

### 2.2 执行期授权（③）：Layer 1 和 Layer 2 共享一个 provider

规格里有一段很经济的说明：

> 当 `authorization.enabled` 时，**已经用于 Layer 1 能力过滤的那个 `AuthorizationProvider` 实例**被 `GuardrailAuthorizationAdapter` 包装后**复用于 Layer 2 执行检查**。

**两个细节：**

**① 一个例外**：*"一个生成的 `tool_search` 只在当前构建有具体 deferred setup 时绕过适配器的第二次 provider 调用"* —— 因为它的目录**已经在 Layer 1 被过滤过了**。但**一个没有 deferred setup 的同名普通工具不享受豁免**。

**② 顺序**：授权跑在**最外层**，可以在外部护栏调用**之前**就拒绝；两者都用既有的 fail-closed、audit、sync/async 和错误 `ToolMessage` 行为。

> 📌 **认知 4**：**授权决策要有明确的"已决策"标记，避免重复询问；但豁免必须精确。**
>
> `tool_search` 的豁免成立，是因为"它的目录已经被过滤过"这个**具体事实**。所以豁免条件是"**有 deferred setup**"，而不是"工具名叫 tool_search"。**按事实豁免，不按名字豁免** —— 否则一个同名工具就能蹭到豁免。

### 2.3 授权身份与执行分离

规格里一句很重要的话：

> **Authorization identity is independent of enforcement.** Gateway **剥离客户端的身份覆盖**：只有服务器 auth source 设置 `is_internal`，只有已认证的 IM `body.context` 提供 `channel_user_id`（**绝不是 `body.config`**）。

**这句话把两个概念分开了：**

| | 身份（identity） | 强制（enforcement） |
|---|---|---|
| 回答 | "你是谁" | "你能不能做这个" |
| 来源 | **服务端**（auth source） | 策略 + provider |
| 可伪造吗 | 客户端值**必须被剥离** | — |

> 📌 **认知 5**：**"我是谁"永远由服务端说了算。**
>
> 这里的具体防御是：客户端可以在 `body.context` 和 `body.config` 里塞任何东西，但**只有服务端的 auth source 能设置 `is_internal`**。这条和第 1 讲 `start_run` 里那段"信任边界净化"是同一件事的两面。
>
> **判断一个系统的身份处理是否可靠，只需问一句：有没有任何一条路径，能让客户端影响"我是谁"这个结论？**

---
## 3. IM 渠道：一个适配器 + 一个总线 + 一个管理器

`app/channels/` 是 **12,873 行 / 26 个文件**，其中：

```
manager.py   2607 行   <- 最大的文件，渠道生命周期与调度
wechat.py    1463 行   <- 最复杂的单个渠道实现
buzz.py      1314 行
feishu.py    1101 行
dingtalk.py   988 行
telegram.py   896 行
discord.py    779 行
wecom.py      574 行
service.py    530 行
slack.py      409 行
base.py       340 行   <- 适配器协议
message_bus.py 295 行  <- 消息总线
```

### 3.1 `base.py`：适配器协议（340 行，最该读的一个）

这是理解整个渠道体系的钥匙。它的职责非常明确（引自 `AGENTS.md`）：

> Channels 通过 `langgraph-sdk` HTTP 客户端与 Gateway 通信（**和前端一样**），确保线程在服务端创建和管理。

**这句话是整个设计的关键**：**渠道不是"另一条进入 Agent 的路径"，它就是"另一个客户端"**。

```
浏览器  ──┐
         ├─> Gateway REST / LangGraph 兼容 API ─> Agent 运行时
IM 渠道 ──┘   （渠道用 SDK 客户端，带内部鉴权 + CSRF cookie/header 对）
```

规格还说明了鉴权细节：

> 内部 SDK 客户端注入**进程内内部鉴权**加一对匹配的 CSRF cookie/header，让 Gateway 接受来自渠道 worker 的状态变更请求，**而不依赖浏览器 session cookie**。

> 📌 **认知 6**：**"让新入口复用已有入口"比"为新入口开一条特殊通道"安全得多。**
>
> 如果渠道直接调用 Agent 内部函数，那么所有在 HTTP 层做的检查（鉴权、归属、幂等、trace）**全部绕过**。而复用 SDK 客户端意味着渠道自动继承所有这些行为。
>
> 代价是渠道需要一套自己的凭据（内部鉴权 + CSRF 对），但这是**受控的、可审计的**（只有服务器能签出这种凭据）。

### 3.2 `message_bus.py`：消息总线

职责：异步 pub/sub 中枢。

```
InboundMessage  -> queue -> dispatcher
OutboundMessage -> listeners
```

**两个关键字段**（第 1 讲讲渠道时的 `chat_id` 讨论）：
- `chat_id` —— 平台相关的会话标识
- `topic_id` —— 同一 `chat_id` 内共享同一 topic 的消息会走同一个 thread

**过载行为**（规格里专门写了一节）：

> 准入**从不等待队列空间**，因为等待的生产者协程只会把无界积压搬到队列外面。容量满时：
>
> - Slack、Discord、Feishu/Lark、DingTalk、Telegram、WeChat、WeCom **在 DeerFlow 发出工作确认之前丢弃新消息**。`MessageBus` 发出一个**限流的警告**，带累计拒绝计数。
> - Buzz 保持每渠道的重放水位不变并重连，允许中继历史重放该事件。
> - GitHub webhook fan-out 返回 `503`。

**为什么"丢弃"反而比"排队"好？**

```
如果排队：积压无界增长 -> 内存耗尽 -> 【整个进程崩】
         而且用户等待的是【几分钟前的消息】的回复，已经没有意义
如果丢弃：用户立刻知道没收到（没有工作确认）
         系统保持健康，拒绝计数可观测
```

> 📌 **认知 7**：**"有界队列 + 明确丢弃 + 可观测拒绝" 优于 "无界队列"。**
>
> 这是背压（backpressure）设计的核心取舍。注意规格给的理由很精辟：**"等待的生产者协程只会把无界积压搬到队列外面"** —— 换句话说，**在最后一层做无界等待，等于把问题藏起来而不是解决**。
>
> 而且丢弃的时机很讲究：**在发出"工作确认"之前**。如果先确认再丢弃，用户会以为消息被接受了。**失败必须在承诺之前发生。**

### 3.3 同步渠道 vs 流式渠道

第二个关键抽象（规格里的 mermaid 图拆解）：

```
分流依据：ChannelRunPolicy.supports_streaming
          （每个渠道在 CHANNEL_CAPABILITIES 里注册）
```

| | **同步渠道** | **流式渠道** |
|---|---|---|
| 谁 | Slack、Discord、DingTalk | Telegram、WeCom（AI 卡片）、Feishu |
| 怎么拿结果 | `runs.wait()` → 抽最终 AI 文本 | `runs.stream()`（`messages-tuple` + `values`） |
| 中间态 | 无 | `publish_outbound(is_final=False)`（限流） |
| 怎么更新 | — | Telegram 编辑占位消息；Feishu 打补丁运行中卡片；WeCom 走 `PUT /v1.0/card/streaming` |
| 结束 | `publish_outbound(is_final=True)` | 同左 |

**为什么要有两条路？** 因为不同平台的能力差别很大：

- Slack/Discord 的消息编辑有严格限流，频繁编辑会被封 → 适合"等结果出来再发"
- Telegram/飞书/企微支持"卡片式"消息，可以原地更新 → 适合流式

> 📌 **认知 8**：**抽象要按"能力"而不是按"平台"来设计。**
>
> 如果按平台写 if-else（"如果是 Telegram 就…否则…"），加一个新平台就要改所有分支。这里的做法是：**每个渠道声明自己的 `supports_streaming` 能力，调度逻辑只看能力标志。** 新平台只需要声明能力 + 实现自己的流式 API 调用。
>
> 这和沙箱的 `supports_agent_skill_isolation`（第 5 讲）、模型的 `supports_vision`（第 8 讲）是**同一个模式**：**能力用显式布尔标志声明，调度层按标志分派。**

### 3.4 连接绑定层：一个"用户拥有的渠道"的完整设计

第 12 讲开头提过渠道的鉴权，这里说清绑定机制（规格里 `IM_CHANNEL_CONNECTIONS.md` 的一节）。

**问题**：一个 Slack workspace 里有很多人，怎么知道某条消息是"哪个 DeerFlow 用户的"？

**设计**：在**已有的 provider bot 凭据之上**叠一层"按用户绑定"：

```
1. 【归属身份】每个 (provider, 外部账号, workspace) 精确映射到一个 DeerFlow 账号
   (owner_user_id)。从该连接产生的每个 run 都跑在【owner 的桶】里
   （记忆、上传、输出、自定义 agent）。

2. 【一次性绑定码】浏览器 Connect 流程生成一个短时 secrets.token_urlsafe(16)
   （600 秒 TTL，单次使用），只在发起用户的浏览器里显示。
   平台 worker 在应用任何 allowed_users 过滤【之前】消费 /connect <code>，
   所以一个【尚未进白名单】的用户也能完成首次绑定。

3. 【严格归属转移】最后成功的绑定获胜；upsert_connection 会撤销
   同一外部身份下其他 owner 的活跃行。
```

**第 3 条的"竞态自由"靠什么？** —— 就是第 11 讲那个**条件唯一索引**：

> DB 强制的部分唯一索引 `uq_channel_connection_active_identity`（`WHERE status != 'revoked'`）让这个不变量**在并发写入者之间无竞态**。

**第 2 条的细节很讲究**：绑定码要在 `allowed_users` 过滤**之前**消费 —— 否则一个还没进白名单的新用户**永远无法完成首次绑定**（死锁：要绑定需要先进白名单，要进白名单需要先绑定）。

> 📌 **认知 9**：**"引导问题"（bootstrap problem）必须有显式的例外通道。**
>
> 任何"先有鸡还是先有蛋"的流程都需要一个被仔细设计的例外。这里的做法是：**把一次性绑定码的校验插在白名单过滤之前**，而不是放宽白名单。
>
> 关键约束是"**一次性 + 短 TTL + 只在发起者浏览器可见**" —— 这个例外通道的**攻击面被压到最小**，而不是开一个"任何人都能绑定"的口子。

---
## 4. 前端：一个流驱动的状态机

`frontend/src/` 有 **75,078 行 / 514 文件**。技术栈（引自 `frontend/AGENTS.md`）：

```
Next.js 16 + React 19 + TypeScript 5.8 + Tailwind CSS 4 + pnpm 10.26.2
@langchain/langgraph-sdk ^1.5.3      <- Agent 编排与流式
@langchain/core ^1.1.15
@tanstack/react-query ^5.90.17       <- 服务端状态管理
```

### 4.1 `core/` 是业务逻辑的心脏

`frontend/AGENTS.md` 对 `src/` 的分层很清晰，其中 `core/` 被明确称为 **"Business logic, the heart of the app"**：

```
core/
├── threads/        <- 线程创建、流式、状态（本讲重点）
├── api/            <- LangGraph client 单例
├── agents/         <- 自定义 agent
├── subagents/      <- 运行时 worker 目录与管理操作
├── auth/           <- 认证
├── artifacts/  channels/  integrations/  i18n/  settings/
├── memory/  skills/  messages/  mcp/  models/  input-polish/
├── voice-input/  suggestions/  tasks/  todos/  tools/
├── workspace-changes/   <- 运行期间改动文件摘要与 diff
└── ...
```

而 `core/threads/` 里的 15 个文件就是前端数据流的核心：

```
api.ts               hooks.ts            stream-state.ts
message-order.ts     thread-list-model.ts  thread-branch-tree.ts
token-usage.ts       archive.ts          thread-search-query.ts
composer-draft.ts    export.ts           static-demo.ts
types.ts             utils.ts            index.ts
```

### 4.2 数据流：一个消息要经过什么

```
用户输入
  ↓
component（workspace/ 下的 React 组件）
  ↓
core/threads/hooks.ts  ← 状态与副作用
  ↓
core/api/ 里的 LangGraph client 单例
  ↓  HTTP（经 nginx 的 /api/langgraph/*）
Gateway 内嵌运行时
  ↓  SSE 流
core/threads/stream-state.ts  ← 把流式帧归约成 UI 状态
  ↓
components 重新渲染
```

**几个文件名的含义值得注意**：`message-order.ts`（消息排序）、`stream-state.ts`（流状态归约）、`thread-branch-tree.ts`（分叉树）。**它们的存在说明前端不是"拿到消息就渲染"** —— 而是要处理**顺序、流式增量、以及分叉谱系**这三个真实复杂度。

### 4.3 一个必须前后端对齐的契约

第 4 讲讲 seq 标记时提过一句，这里作为前端的核心教训：

> `RunEventStore.getMessageSeqs` 用 `runtime/events/message_identity.py::message_identity` 解析 —— 它是身份规则的**后端半边**，对应 `frontend/src/core/threads/hooks.ts::messageIdentity` 应用的**前端半边**（tool message 按 `tool_call_id`；`X` / `X__user` 的人类副本合并为一个）。
>
> **两半必须保持同步：不匹配是静默的，只是降低放置质量而不会抛错。**

> 📌 **认知 10**：**跨语言、跨进程的"身份规则"是最容易腐化的一类契约。**
>
> 因为它**错了也不报错** —— 只是偶尔消息位置不对，用户和开发者都很难归因。规格把它明确写出来（"两半必须保持同步"）是正确做法。
>
> 更一般地：**任何"两边必须算出同样结果"的逻辑（哈希、身份、排序 key、去重规则），都要在文档里显式点名它的所有实现位置。**

---

## 5. 自检问题

1. `filter_resources` 和 `authorize` 分别回答什么问题？为什么两个都需要（"列出"为什么不能代替"可用"）？
2. `_RESOURCE_POLICY_KEYS` 那张映射表在防什么？**如果没有它，一次拼写不匹配会发生什么？**
3. 为什么授权配置里的未知键要在**构造时**拒绝，而不是运行时忽略？
4. 授权被禁用时应该返回什么？返回空权限集会有什么后果？
5. `tool_search` 为什么可以跳过 Layer 2 的第二次 provider 调用？豁免条件为什么是"有 deferred setup"而不是"名字是 tool_search"？
6. "授权身份与执行分离"是什么意思？客户端能影响"我是谁"吗？
7. 渠道为什么用 `langgraph-sdk` 客户端而不是直接调用内部函数？这样继承了什么？
8. 消息总线为什么"宁可丢弃也不排队"？规格给的理由是什么？
9. 丢弃为什么必须在"发出工作确认之前"？
10. `supports_streaming` 这个能力标志相比"按平台 if-else"好在哪？举出另两个用同样模式的例子。
11. 连接绑定的"引导问题"是什么？绑定码为什么要插在白名单过滤**之前**？这个例外通道的攻击面靠什么压住？
12. 前端的 `messageIdentity` 和后端的 `message_identity` 为什么必须同步？不同步的后果为什么难排查？

---

## 6. 动手练习（1 小时）

### 练习 1：画出完整的授权地图（20 分钟）

```powershell
cd D:\self\deer-flow

# 四个落点各自的入口
Select-String -Path backend\app\gateway\authz.py -Pattern "def resolve_route_permissions|def try_acquire_sandbox_for_request" | Select-Object LineNumber,Line
Select-String -Path backend\packages\harness\deerflow\authz\tool_filter.py -Pattern "def " | Select-Object -First 5
Select-String -Path backend\packages\harness\deerflow\authz\sandbox_authz.py -Pattern "def " | Select-Object -First 5
```

**目标**：把第 2 节那张四落点表补上具体的函数名和行号。

### 练习 2：看渠道能力注册表（20 分钟）

```powershell
# CHANNEL_CAPABILITIES 在哪、注册了什么
Select-String -Path backend\app\channels\*.py -Pattern "CHANNEL_CAPABILITIES|supports_streaming" | Select-Object -First 15
```

**目标**：列出每个渠道的 `supports_streaming` 取值，验证第 3.3 节那张表。

### 练习 3（综合）：给自己出一道"新增功能"的题（20 分钟）

这是检验你是否读懂全项目的最终测试。任选一个：

**A. 新增一个工具**（比如"查询天气"）—— 需要改哪些文件？
**B. 新增一个技能**（一个 `SKILL.md` + 需要的工具声明）—— 放哪个目录？怎么让它被激活？
**C. 新增一个中间件**（比如"每次模型调用前统计消息条数并记日志"）—— 放哪一层？用哪个钩子？

对选中的题，回答三个问题：
1. **要写哪些文件？**（给出具体路径）
2. **要改哪些配置？**（`config.yaml` 还是 `extensions_config.json`，还是都不用？）
3. **要遵守哪些约束？**（翻一翻对应的 `AGENTS.md`）

**如果这三题你能独立答对，这门课的目标就达成了** —— 这正是课程目标里说的"能动手新增 tool/skill/middleware"。

---

## 7. 课程总结：回头看这 12 讲

| 讲 | 主题 | 一句话核心 |
|---|---|---|
| 0 | 地图 | 4 个服务、4 层代码、依赖铁律（harness 永不 import app） |
| 1 | 请求入口 | 三条路由一个实现；`start_run` 是唯一收敛点 |
| 2 | Agent 装配 | 37 层中间件；**first in list = outermost** |
| 3 | 中间件体系 | **state vs request** 是分水岭；失败降级但留痕 |
| 4 | checkpoint | 模式进程冻结；delta 不能 fork；**静默错误比崩溃危险** |
| 5 | 沙箱 | 租约回答"谁回收"不是"谁能用"；**释放要比获取固执** |
| 6 | 工具与 MCP | 可见性由服务端裁决；**纵深防御不是信任边界** |
| 7 | Skills | 三标签写入门；**显式授权不能被隐式扩大** |
| 8 | 模型与配置 | 引用型配置不可序列化回写；**约束要变成机器可校验的数据** |
| 9 | 记忆与上下文 | 删除比写入更严；**热点信号要防自反馈** |
| 10 | 子智能体 | 委派是优化不是默认；**LLM 文本不能做比较 key** |
| 11 | 持久化 | 互斥必须同一个原语；**"我们不知道"要有处理路径** |
| 12 | 鉴权渠道前端 | 身份由服务端定；**能力用标志声明，不按平台分支** |

### 你现在应该能做到的三件事

1. **画出架构**：服务拓扑、四层依赖、中间件链、一次 run 的时序 —— 四张图覆盖 80% 心智模型
2. **定位任一子系统**：给我一个功能描述，你能说出它在哪个目录、入口函数叫什么
3. **安全地改动**：知道要读哪个 `AGENTS.md`、要遵守什么顺序约束、要补什么测试

### 如果只记三件事

如果这门课你只记住三件事，我希望是：

1. **区分"存下来的"和"这次用的"**（state vs request，第 3 讲）—— 它决定了 checkpoint 大小、密钥存放位置、以及大多数"数据怎么不一致了"的答案
2. **失败要可见，降级要有路径，边界要写下来**（第 5/6/9/11 讲反复出现）—— 静默错误、无边界声明、无降级的硬依赖，是生产事故的三大来源
3. **授权与可见性永远在服务端裁决，且用同一个原语**（第 6/7/11/12 讲）—— prompt 不是控制，多把锁不是互斥

---

## 8. 后续

课程到此结束。配套还有两份材料：

- `research/DeerFlow-学习路线.md` —— 最初的两周学习计划（第 0 讲之前写的，仍可作为时间安排的参考）
- `research/DeerFlow-安装命令清单.md` —— 本机跑起来的完整命令

如果要继续深入，建议的方向：
- **向上**：读 `backend/docs/` 的 40 篇设计文档（`RFC-*.md` 尤其有价值）
- **向外**：把这 12 讲里沉淀的**跨项目通用原则**用到你自己的项目上
