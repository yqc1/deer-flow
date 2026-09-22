# 第 5 讲 · 沙箱系统

> 前置：第 2 讲（SandboxMiddleware 是第 7 层）、第 3 讲（state vs request）
> 代码基线：`D:\self\deer-flow` @ `29d2857`
> 预计：读 2.5 小时 + 练习 1 小时
> 权威规格：`backend/packages/harness/deerflow/sandbox/AGENTS.md`（40 KB，本讲的原始出处）

---

## 1. 沙箱解决的不是"能执行"，而是"隔离"

Agent 要干活就得能跑命令、读写文件。**裸跑也能做到** —— 直接在 Gateway 进程里 `subprocess.run` 就行。

那为什么要有沙箱层？三个理由，按重要性排序：

| 理由 | 说明 |
|---|---|
| **隔离** | Agent 写的代码可能毁掉宿主。容器/微 VM 把爆炸半径限制住 |
| **可移植** | 同一份 Agent 代码要能在本地、Docker、K8s、云沙箱上跑 |
| **可审计** | 每个线程的文件落在自己的目录，能追溯、能清理 |

**注意第一讲的那条配置**：
```yaml
sandbox:
  use: deerflow.sandbox.local:LocalSandboxProvider
  allow_host_bash: false     # 默认关！注释写着"不是安全隔离边界"
```

官方注释原话：*"Host bash execution is disabled by default because LocalSandboxProvider is not a secure isolation boundary for shell access."*

> 📌 **认知 1**：**"方便"和"隔离"是两个正交的维度**，这个项目把它们显式分开 —— 本地沙箱方便但**不隔离**，所以默认禁用最危险的能力（宿主 bash），要用必须显式打开并承担后果。这个设计模式（**默认关掉不安全的便利功能**）值得直接抄。

---

## 2. 两层抽象：`Sandbox` 和 `SandboxProvider`

这是整个模块的骨架，看懂这两个 ABC 就看懂了一半。

### 2.1 `Sandbox` —— "能做什么"（`sandbox.py:44`）

```python
class Sandbox(ABC):
    # 执行
    def execute_command(...)                       # 74
    def execute_command_in_scope(..., scope_id=...) # 110   ← 带作用域的命令
    def release_command_scope(scope_id)             # 127
    # 文件
    def read_file(...)          # 132
    def download_file(path)     # 151   ← 返回 bytes
    def write_file(...)         # 191
    def update_file(path, content: bytes)  # 236   ← 二进制写入
    # 检索
    def list_dir(path, max_depth=2)  # 170
    def glob(path, pattern, *, include_dirs=False, max_results=200)  # 202
    def grep(...)                    # 218
```

**注意几个接口设计细节（都有理由）：**

| 细节 | 理由 |
|---|---|
| `execute_command` 带 `env` 参数 | 每次调用可注入不同的密钥，而不是全局设置 |
| `execute_command_in_scope` | 同一作用域共享一个**有序的持久 shell 会话**（AIO 用），解决"命令之间要共享状态"的问题 |
| `download_file` 返回 `bytes`，`update_file` 收 `bytes` | 二进制安全，不走 base64/文本转换 |
| `list_dir` 的 `max_depth=2` | 对应 `ls` 工具"树形、最多两层"的产品定义 |

**接口契约（AGENTS.md 明确规定，这类细节最容易踩）**：
- `list_dir`：路径不存在 → `FileNotFoundError`；命令失败 → `OSError`，**绝不能返回 `[]`**
- 远程 `glob`/`grep` 同理：只有**真正无匹配**才返回 `[]`

> 📌 **认知 2**：**"空结果"和"失败"必须可区分**。返回 `[]` 表示失败，会让模型以为"目录是空的"，然后基于错误前提继续干活。这是 Agent 工具设计的通用原则。

### 2.2 `SandboxProvider` —— "怎么来"（`sandbox_provider.py:15`）

```python
class SandboxProvider(ABC):
    supports_agent_skill_isolation: bool = False   # 23  ← 能力标志

    def acquire(thread_id=None, *, user_id=None) -> str   # 26  返回 sandbox_id
    async def acquire_async(...) -> str                    # 34
    def get(sandbox_id) -> Sandbox | None                  # 76
    def release(sandbox_id)                                # 85
    def reset()                                            # 93

    def sync_agent_skills(...)          # 44   ← 可选能力
    async def sync_agent_skills_async(...)  # 58

    # 网络策略（一批，见 AGENTS.md）
    def sandbox_network_mode()                                   # 100
    def consume_network_policy_events(sandbox_id)                # 107
    def deny_pending_network_policy_events(sandbox_id)           # 118
    def decide_network_policy_request(sandbox_id, request_id, decision)  # 126
```

**两个设计要点：**

**① 同步 + 异步双接口**。因为创建容器是重 IO（Docker 调用、跨进程锁、就绪轮询），**必须能 off-loop**。AGENTS.md 明确写：*"Async agent/tool paths use async hooks to keep Docker creation, discovery, cross-process locking, readiness polling, and release off-loop."*

**② 能力标志 `supports_agent_skill_isolation`** —— 这是一个"**诚实声明**"式的设计：

> 只有当**整个工具面**都强制了 Agent 的显式策略时，才能声明为 `True`。宿主型 provider 在 shell 可绕过路径映射时必须报 `False`。

于是中间件可以在 acquire **之前**就把不支持的 provider 拒掉 —— **fail fast，而不是等到跑起来才发现隔离没生效**。

> 📌 **认知 3**：**能力用显式布尔标志声明，而不是靠"文档说支持"**。这样组合层能提前校验，而不是运行到一半才发现。任何插件式架构都值得这么设计。

---

## 3. 虚拟路径系统：一个线程一个世界

这是整个沙箱模块**最直观、最容易理解**的部分，也是第 0 讲那张表的完整版。

### 3.1 映射关系

| Agent 看到的（虚拟） | 物理位置 |
|---|---|
| `/mnt/user-data/workspace` | `backend/.deer-flow/users/{user_id}/threads/{thread_id}/user-data/workspace` |
| `/mnt/user-data/uploads` | 同上 `/uploads` |
| `/mnt/user-data/outputs` | 同上 `/outputs` |
| `/mnt/skills` | 两套视图，见下 |
| `/mnt/acp-workspace` | ACP 工作区 |

**skills 的两种视图**（这是个巧妙设计）：
- **不受限的沙箱**：读 `backend/.deer-flow/skills_view/public/` + `users/{user_id}/skills_view/{custom,legacy,integrations}/` —— 全局视图
- **带显式 Agent 策略的线程**：读 `users/{user_id}/threads/{thread_id}/skills_view/{...}/` —— **线程级视图**

为什么？因为"Agent 策略"（能用哪些技能）是**按线程**生效的，所以物理目录也得按线程隔离，否则两个策略不同的线程会互相看到对方的技能。

### 3.2 谁来做翻译

- **`LocalSandboxProvider`** 在 `acquire` 时**构建 per-thread 的 `PathMapping`** —— 这是"provider 是 acquire 时身份与可见性的唯一来源"这条原则的落地。
- **`AioSandboxProvider`** 更简单：容器里**直接把这些目录挂载到相同的虚拟路径**，所以容器内天然认 `/mnt/user-data/...`。

**关键设计**：工具层只解析 `/mnt/user-data/...`，**技能、ACP 工作区、自定义挂载保持虚拟** —— 让 provider 的挂载表成为唯一真相来源。

`tools.py` 里保留的 `replace_virtual_path()` / `replace_virtual_paths_in_command()` 只是**纵深防御**，不是主机制。

> 📌 **认知 4**：**虚拟路径 = 沙箱侧的"命名空间"**。它的价值不只是"好看"，而是让**同一份工具代码**在本地、容器、云沙箱上都成立 —— 换 provider 不用改工具。这是"可移植性"的具体实现。

---

## 4. 环境变量清洗：最小改动、最大收益的安全设计

`sandbox/env_policy.py`。它的 docstring 直接把问题讲清楚了：

```python
3: Skill scripts run as sandbox subprocesses. By default a subprocess inherits the
4: Gateway process's entire os.environ — which holds platform credentials
5: (OPENAI_API_KEY, tracing keys, community-provider keys, ...). That makes any
6: scoped request-secret injection pointless: a script could simply read those
7: inherited platform secrets.
```

**逻辑链很清晰**：如果子进程继承整个环境，那么"给这次调用注入一个专属密钥"就是**自欺欺人** —— 脚本直接读继承来的平台密钥就行了。

**清洗规则**（`_SECRET_NAME_PATTERNS`）：
```
*KEY*   *SECRET*   *TOKEN*   *PASS*   *CREDENTIAL*   *DSN*
```

**三个值得学的细节：**

1. **`*PASS*` 故意宽**：不仅覆盖 `PASSWORD`/`PASSWD`，还覆盖 `DB_PASS`、`PGPASSFILE`，**甚至连 `GIT_ASKPASS`/`SSH_ASKPASS` 也一起清掉** —— 虽然它们指向的是"程序"而不是"密钥"，但那个程序的用途就是交出凭据，继承这个指针是同一类泄漏。注释明确写了这是**有意的**。

2. **`*DSN*` 单列**：数据源名几乎总是带密码的连接串。

3. **不搞 `*URL*` 一刀切** —— 会误伤技能合法要读的服务地址。真需要的走 `required-secrets` 显式声明，注入的值优先。

**最后一句 docstring 点明了取舍**：

> *"unlike codex (which defaults the exclude off), DeerFlow scrubs by default — security first."*

> 📌 **认知 5**：这是**"安全默认值"的教科书案例** —— 默认开启清洗，误伤的少数场景用显式声明豁免。**默认安全 + 显式豁免**永远优于"默认放开 + 文档提醒"。而且注释里明确写出了与同类实现的取舍对比，这是很好的工程习惯。

---

## 5. 五种实现，一个接口

| Provider | 隔离级别 | 关键特性 |
|---|---|---|
| `LocalSandboxProvider` | ❌ **无隔离**（宿主直接执行） | per-thread `PathMapping`；LRU 缓存默认 256；`supports_agent_skill_isolation` **动态**（宿主 bash 开着就是 `False`） |
| `AioSandboxProvider` | ✅ Docker 容器 | 跨实例所有权存储；温池；就绪探测 |
| `E2BSandboxProvider` | ✅ 云微 VM | 容量/配额管理；Redis 跨部署容量；孤儿回收 |
| `BoxliteProvider` | ✅ 微 VM | 私有事件循环（句柄 loop-affine，用 `run_coroutine_threadsafe` 编组） |
| `TenkiSandboxProvider` | ✅ 云微 VM | 同步 SDK 直调；原生 `fs` API 做文件传输（二进制安全，不走 base64/shell） |

**共享组件 `WarmPoolLifecycleMixin`**：温池生命周期是共用的 —— 默认 `IDLE_TIMEOUT=600`、`IDLE_CHECK_INTERVAL=60`、`DEFAULT_REPLICAS=3`，以及空闲检查循环、最老温池淘汰、副本计数。

> 📌 **认知 6**：**"温池"是沙箱性能的关键**。既然一次 acquire 要几秒（起容器/VM），那就在 release 后**不销毁**，留着给下一次同线程复用，但要有超时和容量上限防止泄漏。这个"延迟销毁 + 池化 + 兜底回收"的模式在连接池/线程池里也通用。

---

## 6. ⭐ 租约（lease）：跨实例所有权 —— 本讲最难的部分

`sandbox/lease.py`（616 行）。这是**多实例部署**才会遇到的真实难题。

### 6.1 问题

假设你部署了 3 个 Gateway 实例。用户 A 的第 42 号线程，第 1 轮被实例 1 处理，第 2 轮被实例 2 处理。容器是"每个 (user, thread) 一个"的确定性命名。

那么：**谁有权回收这个容器？** 如果实例 1 以为"这个容器闲置了，我删掉吧"，而实例 2 正在用它 —— 就出事了。

### 6.2 第一个关键论断

> **租约回答"谁负责回收这个容器"，不是"谁能用它"。**

这个区分决定了接口要拆成两个方法：

| 方法 | 用在 | 语义 |
|---|---|---|
| `take()` | **acquire** 路径 | **转移**所有权。因为容器是 per-(user,thread) 确定的，连续两轮**本来就可能落在不同实例上**；如果这里做条件抢占，会把线程卡死到上一个租约过期 |
| `claim()` | **adopt/reap** 路径 | 只在"无主"或"就是我的"时才成功 |

### 6.3 第二个关键论断：租约要带状态

`own:` = 我负责这个容器；`del:` = 我正在拆它。

**为什么必须有 `del:`？** 因为销毁是有时间窗的：

```
无状态版本（错误示范）：
  实例1: claim() → 开始 stop 容器（耗时 3 秒）
  实例2: take()  → 抢走，认为"我拥有了"，把容器交给 agent
  实例1: stop 完成 → 【把正在用的容器杀了】
```

有了 `del:`，`take()` 会被**拒绝** —— 容器的"正在销毁"和"已就绪"之间不能被打断。注释里点名这就是 issue **#4206**。

### 6.4 第三个关键论断：`del:` 必须被"持有"，而不只是"写过"

这一条极其精妙：

> 两个状态**本身**并不能让 `flock` 变得多余 —— **锁不会过期，而租约会**。

`claim(for_destroy=True)` 写的标记带的是**普通租约 TTL**，而没有任何东西会刷新它（`renew()` 只续 `own:`，并且**故意**把销毁中的报告为 `LOST`）。

于是：如果一次容器 stop 超过了 TTL，标记就失效了 → peer 的 `take()` 成功 → stop 落在刚被交出去的容器上 —— **`del:` 想关的那扇窗，被它自己的过期重新打开了**。

解法：`_held_teardown_lease` 包住**每一个** `del:` 标记的 stop，按 `renewal_interval_seconds` **反复重claim**，直到 stop 返回。而且——

**最终释放是心跳线程自己的最后一个动作，不是调用方的。** 因为如果调用方释放，一个还在路上的刷新 claim 可能**落在释放之后**，把 `del:` 重新写到已经停完的容器上，导致后续 take 被卡到 TTL 过期。

### 6.5 第四：fail-closed 是双向的

| 方向 | 策略 |
|---|---|
| **建立**（发布所有权失败） | **绝不放出去** —— 刚创建的容器**销毁掉**，而不是泄漏成可被收养的孤儿 |
| **回收**（store 答不上来） | **当作 peer 持有** —— 一次 store 故障绝不能把活着的 peer 容器变成孤儿 |
| **续约**（store 答不上来） | ⚠️ **刻意的例外**：视为 **unknown 而不是 lost**，保留沙箱并重试 |

最后一条注释写得很漂亮：*"failing closed on that path would evict every live sandbox on every instance the moment the store blinked."*

### 6.6 第五：`LAPSED` 和 `LOST` 不能混为一谈

- `LAPSED` = 租约**就是不存在**（没人抢）→ **重新建立**
- `LOST` = **peer 持有** → 永不重取

**如果混了会怎样？** Redis 重启（无持久化）后所有 key 消失，每个实例都会把在飞的沙箱判为 lost 并全部驱逐 —— 一次 store 抖动打掉整个集群的沙箱。

配套还有 `_adoptable_after_grace`：无主容器必须**被观察满一整个租约 TTL** 才能被收养。因为它重建了 Redis flush 抹掉的延迟：**活着的 owner 会在一个续约周期内重新发布**，而真正崩掉的 owner 永远不会，所以它的容器仍会在一个 grace 之后被收养（而不是泄漏）。

> 📌 **认知 7**：这是全套课程里**最值得学的一段分布式系统设计**。它展示了三层防御：
> 1. **状态机**（`own:`/`del:`）隔离危险的时间窗
> 2. **心跳持有 + 最后动作释放** 保证标记的寿命覆盖被保护的操作
> 3. **grace 观察期** 区分"状态丢失"和"真的没有 owner"
>
> 而且每一处 fail-closed 的方向都是**经过论证的选择**，不是一刀切 —— 续约路径**故意** fail-open，因为在那里 fail-closed 的代价更大。

---

## 7. 授权闸门：`sandbox:execute`

每一个走沙箱的工具调用都要过这道闸（`deerflow/authz/sandbox_authz.py`）：

```python
authorize(principal, "sandbox", "execute", target="*")   # 二值判定
```

**三个设计点：**

1. **复用已缓存的沙箱也要重新检查**。理由：*"authorization config and user roles can change while the sandbox remains cached"* —— 沙箱还在缓存里，但用户的角色可能已经被降级了。

2. **闸门放在唯一的工具初始化入口**（`tools.py` 的 `ensure_sandbox_initialized` / `_async`），而 `SandboxMiddleware.before_agent` 用匹配的检查做**急切获取**。

3. **拒绝的呈现方式**：抛 `SandboxAuthorizationError`，在工具执行边界被转成一条**友好的错误 `ToolMessage`**（"sandbox execution is not permitted for your role"）—— **让模型知道发生了什么**，而不是让整个 run 崩掉。

> 📌 **认知 8**：**授权检查要放在"唯一入口"，而不是散落在各个工具里**。这样不可能漏掉，也不会随工具增加而失效。

---

## 8. 沙箱工具清单（`sandbox/tools.py`，2343 行 —— **不要通读**）

| 工具 | 职责 | 值得注意的细节 |
|---|---|---|
| `bash` | 执行命令 + 路径翻译 | 自有进程组 + 墙钟超时（`sandbox.bash_command_timeout`，默认 600s）；超时杀**整个进程组/进程树**；输出用有界管道排空线程捕获；stdin 是 `/dev/null`（读到 EOF 立即返回） |
| `ls` | 树形列目录（最多两层） | 远程命令预检根存在性，发 `__DF_FIND_STATUS__:missing`；**`find` 状态 1 一律视为不完整遍历的 `OSError`**，不能仅凭状态 1 判断"路径不存在" |
| `glob` | 按模式找文件/目录 | 结果有界（`max_results`） |
| `grep` | 单文件或递归搜索 | 支持 glob 过滤、行级结果有界 |
| `read_file` | 带行范围读取 | 与 read-before-write 的哈希共用同一路径解析 |
| `write_file` | 写/追加（默认覆盖） | 受 read-before-write 闸门约束 |
| `str_replace` | 子串替换（单个/全部） | 同路径串行化的粒度是 `(sandbox.id, path)` —— 让**隔离的沙箱之间不会在相同虚拟路径上互相阻塞** |

**`bash` 的超时设计值得单独说**：命令在自己的进程组里跑，超时后**杀整个进程组**（POSIX）或**进程树**（Windows），并给 agent 一条提示"请把长驻进程放到后台"。同时它**主动引导模型**把服务器类命令后台化（`server &`），避免白白浪费一轮。

> 📌 **认知 9**：**给 Agent 的工具报错要"可操作"**。不是一句"timeout"，而是"timeout + 你应该把长驻进程放到后台"。工具的错误信息是给**模型**看的，直接影响它下一步怎么做。

---

## 9. 自检问题

1. `Sandbox` 和 `SandboxProvider` 各自的职责边界是什么？为什么 acquire 返回的是**字符串 id** 而不是 `Sandbox` 对象？
2. 为什么 `list_dir` 在"命令失败"时必须抛 `OSError` 而不能返回 `[]`？
3. `supports_agent_skill_isolation` 为什么在 `LocalSandboxProvider` 上是"动态"的？
4. 为什么"给这次调用注入密钥"在不清洗环境变量的情况下是**自欺欺人**？
5. 租约的 `take()` 和 `claim()` 分别用在什么路径？为什么 acquire 路径不能用 `claim()`？
6. `del:` 状态解决的是什么时间窗问题？为什么它还**必须被心跳持有**而不只是写一次？
7. 为什么续约路径的 fail 策略与其他路径**相反**（fail-open）？
8. `LAPSED` 和 `LOST` 混为一谈会导致什么后果？

---

## 10. 动手练习（1 小时）

### 练习 1：验证接口契约（20 分钟）

```powershell
cd D:\self\deer-flow

# 看 Sandbox 抽象类定义的全部方法
Select-String -Path backend\packages\harness\deerflow\sandbox\sandbox.py -Pattern "^    (async )?def " |
  ForEach-Object { $_.Line.Trim() }

# 看 provider 的能力标志默认值
Select-String -Path backend\packages\harness\deerflow\sandbox\sandbox_provider.py -Pattern "supports_agent_skill_isolation"
```

### 练习 2：追一遍虚拟路径（20 分钟）

```powershell
# LocalSandboxProvider 在哪里构建 path_mappings？
Select-String -Path backend\packages\harness\deerflow\sandbox\local\*.py -Pattern "PathMapping|path_mappings" |
  Select-Object -First 15

# 虚拟路径常量定义在哪
Select-String -Path backend\packages\harness\deerflow\sandbox\path_patterns.py -Pattern "mnt" | Select-Object -First 10
```

**目标**：能说出从 `/mnt/user-data/workspace` 到宿主机真实目录的完整翻译链路。

### 练习 3：读租约的状态机（20 分钟）

读 `sandbox/AGENTS.md` 里 **"Cross-instance ownership store"** 那一节（很长，重点读 `own:`/`del:`、fail-closed 双向、`LAPSED` vs `LOST` 三段），然后回答：

> 如果 Redis 因为 maxmemory 淘汰了所有租约 key，会发生什么？
> 系统靠什么机制避免"所有实例同时收养所有容器"？

---

## 11. 下一讲预告

**第 6 讲 · 工具与 MCP**：工具的**三个来源**如何汇总、工具可见性由谁裁决（为什么不能只靠 prompt）、以及 MCP 客户端的连接池、缓存与拦截器。
