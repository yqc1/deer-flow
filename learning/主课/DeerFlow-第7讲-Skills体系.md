# 第 7 讲 · Skills 体系

> 前置：第 2 讲（SkillActivationMiddleware 是第 16 层）、第 6 讲（工具可见性三层裁决）
> 代码基线：`D:\self\deer-flow` @ `29d2857`
> 预计：读 2 小时 + 练习 1 小时
> 权威规格：`skills/AGENTS.md`（27 KB）

---

## 1. Skill 是什么？—— 三个概念的边界

第 2 讲说过 Agent = 模型 + 工具 + 中间件链。那 Skill 是什么？

| 概念 | 是什么 | 谁定义 | 什么时候生效 |
|---|---|---|---|
| **Tool** | 一个可调用的函数（有 JSON schema） | 开发者写代码 | 装配期确定，全程可见 |
| **Middleware** | 一个横切关注点（钩子） | 开发者写代码 | 装配期确定，按钩子时机执行 |
| **Skill** | **一份 Markdown 指令文档** | **用户/运营写文件** | 按需加载进上下文 |

**关键差别：Skill 不是代码，是"给模型的说明书"。**

看一眼真实的例子（`skills/public/deep-research/SKILL.md`，148 行）：

```yaml
---
name: deep-research
description: Use this skill instead of WebSearch for ANY question requiring web
  research. Trigger on queries like "what is X", "explain X", "compare X and Y",
  "research X", or before content generation tasks. Provides systematic
  multi-angle research methodology instead of single superficial searches.
  Use this proactively when the user's question needs online information.
---
```

**注意 `description` 的写法** —— 它不是给人看的简介，而是**写给模型的触发条件**："用我**代替** WebSearch"、"在这些查询模式下触发"、"主动使用"。这是 **prompt engineering 作为 API 契约**的典型。

> 📌 **认知 1**：Skill 的本质是**"把 prompt 工程从代码里搬出来，交给非程序员维护"**。所以它的设计重点全都围绕三件事：**怎么被发现、怎么被激活、怎么进上下文而不撑爆**。

内置 23 个技能包（`skills/public/`），从 28 行（`web-design-guidelines`）到 463 行（`consulting-analysis`）。

---

## 2. 格式：一份 frontmatter 决定一切

`SKILL.md` 的 YAML frontmatter 字段：

| 字段 | 作用 |
|---|---|
| `name` | 技能名（也是 `/slash` 命令名） |
| `description` | **给模型的触发说明**（见上） |
| `license` | 许可证 |
| `allowed-tools` | 激活后允许用的工具（字符串或 YAML 列表） |
| `argument-hint` | 参数提示 |
| `required-secrets` | 需要的请求作用域密钥（见第 9 节） |

### 2.1 一个兼容性细节：可移植拼写

`allowed-tools` 里写 `Bash`、`Read`、`Write` 这种**首字母大写**的名字，会被映射到 DeerFlow 的运行时名字：

```
Bash      → bash          WebFetch → web_fetch      Glob → glob
WebSearch → web_search    Read     → read_file      Grep → grep
Write     → write_file    Edit     → str_replace
```

**为什么？** 因为这是 **Claude 的 Agent Skill 规范**的拼写。做这个映射意味着**一个按 Anthropic 规范写的 skill 可以直接放进 DeerFlow 用**。

而且规则很讲究：**只有这几个"可移植的确切拼写"会被映射**；小写的、未知的标量名、以及 YAML 列表里的条目**保持原样**。参数限定的条目（如 `Bash(git:*)`）**保持字面且不生效** —— 因为工具策略**不检查参数**。

> 📌 **认知 2**：**兼容外部规范时，要精确划定"哪些拼写被翻译"**，而不是做模糊匹配或全部小写化。模糊匹配会让"我明明写了但没生效"变成常态。**窄范围的确定性映射 > 宽范围的猜测。**

---

## 3. 三条生命周期：发现 → 激活 → 注入

这是本讲的骨架：

```
① 发现（Discovery）   系统提示词里有哪些技能的名字/元数据
        ↓
② 激活（Activation）   某个技能被"选中"（slash 命令 或 模型读取文件）
        ↓
③ 注入（Injection）    SKILL.md 正文进入当前模型调用
        ↓
④ 策略（Tool Policy）  allowed-tools 开始生效
```

---

## 4. ⭐ ① 发现的两条路径

`skills.deferred_discovery` 这个开关决定用哪条：

### 路径 A：legacy / 默认 —— `<available_skills>`

所有启用技能的**完整元数据 + 容器路径**直接进系统提示词。

- ✅ 模型一眼看到全部，不需要额外调用
- ❌ 技能多时**系统提示词膨胀**，而且**前缀缓存失效**（第 3 讲讲过的 prefix-cache 问题）

### 路径 B：deferred discovery —— `<skill_index>`

系统提示词里**只列技能名**（保持前缀缓存友好），模型需要时：

```
1. 调 describe_skill 工具拿完整元数据
2. 再用 read_file 读 SKILL.md 正文
```

配套两个模块：
- `skills/catalog.py`（140 行）—— 不可变的 `SkillCatalog`，支持三种查询形式：
  - `select:a,b` —— 精确选择（**解析在搜索限制之前，返回全部精确匹配，不受查询长度/结果数上限**）
  - `+prefix` —— 前缀匹配
  - 自由文本意图词 —— 最多 256 字符 / 16 个唯一词，**按覆盖度排名且名字匹配优先于仅描述匹配**，同分保持目录顺序
- `skills/describe.py` —— 用闭包构建 `describe_skill` 工具，接到 agent 工厂和嵌入客户端两处

> 📌 **认知 3**：**"渐进式披露"（progressive disclosure）是 Skill 系统的核心模式** —— 名字 → 元数据 → 正文，三层按需展开。这和 `tool_search` 的延迟工具是**同一个思路的两次应用**（第 6 讲）：**上下文是稀缺资源，任何"可能用不到的东西"都不该默认塞进去。**
>
> 注意 `select:` 的特例设计：**精确选择不该被"防滥用上限"误伤**。这是"限制要打在模糊查询上，不要打在确定性操作上"的好例子。

---

## 5. ② 激活：两种方式

### 方式一：Slash 命令（用户显式）

`/skill-name 任务描述` —— 只对**当前模型调用**加载该技能的 SKILL.md。

`skills/slash.py` 的解析器会**拒绝**：
- 前导空白、缺少分隔符
- **保留命令语法**：`/new`、`/help`、`/bootstrap`、`/status`、`/models`、`/memory`、`/goal`、`/agent`、以及 composer 专用别名 `/context compact`
- 未启用的技能
- 不在自定义 agent 白名单里的技能

**一个细节**：名字叫 `context` 的自定义技能**仍然可以被其他任务文本激活** —— 只有精确的 `/context compact` 被保留。**保留要精确到"完整命令"，而不是"前缀"**，否则会误伤合法的同名技能。

读取用户原文走的是 `get_original_user_content_text` —— 因为第 1 层 `InputSanitizationMiddleware` 会改写消息内容，而 `ORIGINAL_USER_CONTENT_KEY` 保留了原文，所以**激活在净化之后仍然有效**。

### 方式二：模型自主加载

模型用 `read_file` 读了某个 SKILL.md，该技能就进入 `ThreadState.skill_context`（第 2 讲提过：**只存引用 name/path/description，不存正文**）。

> 📌 **认知 4**：注意"激活"的两条路径最终**都落到状态或运行上下文**里，而不是"读一次就完"。因为**工具策略需要知道"哪些技能当前是活跃的"**才能决定放行哪些工具。**"生效范围"必须可查询。**

---

## 6. ④ 工具策略：`allowed-tools` 什么时候才生效

这条规则很容易误解，规格里写得很明确：

> Agent 的 `allowed-tools` 声明**只**在两种情况下动态生效：**slash 激活的技能**、以及**通过配置的 `read_file` 加载后被捕获进 `skill_context` 的技能**。

**反过来说：**

| 情况 | `allowed-tools` 是否收窄工具集 |
|---|---|
| 技能只是"启用了"（被动可见） | ❌ **不收窄** |
| 自定义 agent 配了技能白名单 | ❌ 只管发现和激活，不收窄 |
| `/skill-name` 显式激活 | ✅ **收窄** |
| 模型读了 SKILL.md | ✅ 收窄（联合语义） |

**为什么被动启用不收窄？** 因为如果每个启用的技能都去收窄工具集，那么启用 5 个技能 = 工具集的**交集**，可能什么都不剩了。**收窄必须由"这次真的要按这个技能干活"来触发。**

**Slash 优先原则**：一次运行里如果发生了 slash 激活，它**支配**整次运行 —— 之后模型读别的技能**不能扩大**权限。只有当**没有** slash 来源时，自主捕获的技能才用联合语义。

> 📌 **认知 5**：**"显式授权一旦给出，就不能被后续的隐式行为扩大"** —— 这是权限系统的通用原则。用户说了"只用这个技能的工具"，模型自己读另一个文件不该把权限加回来。

**两个框架安全例外**：`tool_search` 和 `describe_skill` 始终可用（它们是发现基础设施）；但**任何被发现的业务工具仍需要显式声明**才能可见/可执行。`task`、`list_background_tasks`、`cancel_background_tasks` 同样必须显式声明 —— **不能靠"委派给子智能体"绕过技能的策略**。

---

## 7. ③ 注入的物理侧：Sandbox Projection

技能要能被沙箱里的 `read_file` 读到，所以需要一个**物理投影**（`skills/projection.py`，746 行）。

三种视图（呼应第 5 讲的虚拟路径）：

| 场景 | 投影位置 |
|---|---|
| 共享（默认） | `{base_dir}/skills_view/public` + `users/{user_id}/skills_view/{custom,legacy,integrations}` |
| 带显式技能白名单的 agent | `users/{user_id}/threads/{thread_id}/skills_view/{...}` ← **线程级** |
| `skills=None` | 先用共享挂载；线程一旦用过显式策略，之后无限定的运行会**重新填充同一个稳定的线程根** |

**重建流程（防半成品可见）**：
```
1. 把源状态、视图状态、规范化策略签进一个 manifest
2. 【先撤销所有旧类别】
3. 在临时目录里暂存副本
4. 【原子替换】
```

注意第 2 步在加新的之前**先全部撤销**，保证"并发读者可能短暂看到更少的技能，但**绝不会看到一个已被新策略撤销的技能**"。**可见性的错误方向只能往"更少"偏，不能往"更多"偏** —— 这是权限相关的通用取舍。

**安全细节**：
- 策略限定的副本**拒绝绝对符号链接**，以及解析后**逃出自己技能包**的相对符号链接 —— 防止一个被许可的包软链回一个被排除的源
- 复制用 `_copy_into_view` 而不是硬链接 —— 因为硬链接下**沙箱里的写会改到规范技能本体**

**这里有一个明确的取舍声明**：
> 运营代价是 O(总字节) 的 IO 和每用户/线程的存储倍数，**为了写隔离而优先于零拷贝硬链接**。

> 📌 **认知 6**：**"写隔离"比"省 IO"重要** —— 因为硬链接意味着沙箱里的 `echo x > file` 会改到所有线程共享的规范技能。**这类"性能换正确性"的取舍，关键是把它显式写出来并给出理由**，而不是默默选一个。

---

## 8. SkillScan：确定性静态扫描器

`skills/skillscan/` 是**原生确定性扫描器**，处理 `.skill` 归档和 agent 管理的技能写入。

**关键定位**：
```
它在 LLM 扫描器【之前】离线运行
输出结构化 findings（rule_id, severity, file, line, message, remediation, 脱敏 evidence）
阻断面 CRITICAL
warning 级 findings 才交给 scan_skill_content()（LLM 扫描）
`skill_scan.enabled` 是总开关
```

**为什么要有确定性扫描器？** 因为**在安全关键路径上不能只依赖 LLM** —— LLM 扫描慢、贵、不确定。确定性的规则先跑，把 CRITICAL 直接拦掉，只把模糊地带交给 LLM。

**一个精巧的设计**：`skills/package_files.py` 是"什么是代码文件"的**唯一定义**（`scripts/` 成员、代码后缀、无扩展名的 `#!` 文件、可执行魔数），**安装器、导出守卫、SkillScan 全都 import 它**。规格明确写了 *"do not re-derive either rule locally"*。

**另一个细节**：无法做 NUL-free UTF-8 解码的文件**除非是代码文件，否则当二进制处理**；代码文件仍然要报 `package-undecodable-script`（HIGH）并**用有损解码继续分析** —— *"keeping one stray byte from hiding a file or downgrading a CRITICAL match"*。

> 📌 **认知 7**：**"一个字节就能让文件躲过扫描"是真实攻击面**。凡是"先解码、失败就跳过"的扫描器，都可以被构造一个坏字节绕过。**失败路径必须继续分析（有损），而不是放弃。**

**还有一条边界声明**：*"Do not add Semgrep/OpenGrep or YAML rule-engine dependencies to the core path"* —— 规则规格就以 Python 常量形式放在分析器旁边。

> 📌 **认知 8**：**核心安全路径不引入重型外部依赖**。Semgrep 这类工具很有用，但作为**核心路径**的依赖会带来版本漂移、性能不可控、以及"规则文件本身成了新的攻击面"。这是个克制的选择。

---

## 9. ⭐⭐ 请求作用域密钥（`required-secrets`）—— 本讲的精华

这一节解决一个非常实际的问题：

> 用户的 ERP 系统有个短期 token，我想让某个技能脚本能用它，**但不能让它进入 prompt、工具参数、命令字符串、或 trace。**

### 9.1 四步流程

| 步 | 做什么 | 载体 |
|---|---|---|
| **声明** | 技能在 frontmatter 里列 `required-secrets` | `SKILL.md` |
| **携带** | 调用方在 run 请求的 `context.secrets` 里传值（**绝不放在 message 里**） | `runtime/secret_context.py` |
| **绑定** | `SkillActivationMiddleware._resolve_secret_bindings` **每次模型调用重新计算**注入集 | `runtime.context[__active_skill_secrets]` |
| **注入** | `bash_tool` 读注入集，作为 `execute_command(env=...)` 传给子进程 | 沙箱环境变量 |

### 9.2 三个门的交集语义

这是安全模型的核心：

```
操作员【启用】了该技能   ×
调用方【按请求提供】了值  ×
frontmatter【声明】了该名字
        ↓
      交集（∩）才注入
```

**缺任何一个都不注入。**

### 9.3 最精妙的一处：从注册表重新解析，而不是信任存储的数据

> **Both sources resolve the live registry skill by normalized container path on every call** —— 并且只绑定那个技能**自己声明的**密钥。

**为什么关键？** 因为 `runtime.context` 是**调用方可合并的**。如果直接信任存进去的 `__slash_skill_secret_source`，调用方就能**伪造**一个"我激活了技能 X"，从而骗到 X 声明的密钥的注入。解法是：**每次调用拿容器路径去活的注册表重新解析**，用注册表里的真相覆盖存储的说法。

规格直接标了 issue **#3938**。

> 📌 **认知 9**：**"存下来的授权依据"不可信时，要用它做"查找键"，而不是做"事实"。** 这个模式在权限系统里反复出现：token 里带的是 user_id 不是权限列表；session 里带的是 skill 路径不是密钥名。**永远回到权威源重新判定。**

### 9.4 泄漏面密封清单

规格里有一句非常漂亮的总结：**"secret 到达了沙箱，但以下位置全都没有"**（由真实 gateway 的 e2e 跑验证）：

| 泄漏面 | 怎么防住的 |
|---|---|
| **prompt** | 值从不进入任何 message |
| **trace** | `tracing/metadata.py` 从不拷贝 `context` |
| **checkpoint** | 密钥活在 `runtime.context`，**不是图状态** |
| **audit** | journal 只记名字 |
| **stdout** | `tools.py::mask_secret_values` 从 bash 输出里把注入值打码 |
| **run 记录持久化** | `start_run` 存的是 `redact_config_secrets(body.config)`，所以 `runs.kwargs_json` 和 `RunResponse.kwargs` 从不带密钥 |

> 📌 **认知 10**：**这是"密钥不泄漏"该有的做法 —— 逐个泄漏面列举并给出各自的防线。**
>
> 注意 `checkpoint` 那一行：**密钥放在 `runtime.context` 而不是图状态**。这正是第 3 讲那个 **state vs request** 区分的直接应用 —— 因为图状态会被持久化、会被重放、会在历史里留下副本。**理解了那个区分，才能做出这个正确的存储位置选择。**

### 9.5 诚实的边界声明

规格最后列了**明确的非目标**：
- **不做持久化/保险库** —— 值是请求作用域的，服务端从不存储，所以长期使用意味着调用方每次都要重新提供
- **子智能体不继承**技能的注入集
- **历史遗留问题照实说**：API 响应隐藏能阻止旧的 `metadata.auth_token` 被返回，但**不会删除已经落在数据库、run 事件、日志、快照、导出或备份里的值**。用过旧载体的部署**必须轮换凭据并清理所有留存副本**，而"重启或升级 DeerFlow 这两件事都不会做"。

> 📌 **认知 11**：最后这段是**安全文档的典范** —— 它明确区分了"我们现在能挡住的"和"历史上已经泄漏的、需要你自己处理的"。**含糊其辞地说"已修复"是最危险的做法。**

---

## 10. 自检问题

1. Tool / Middleware / Skill 三者的本质差别是什么？为什么说 Skill 是"把 prompt 工程搬出代码"？
2. `allowed-tools` 里写 `Bash` 和写 `bash` 有什么区别？为什么参数限定的条目不生效？
3. 发现的两条路径各自的优劣是什么？`select:` 为什么不受结果数上限约束？
4. 为什么"被动启用"的技能**不**收窄工具集？被动启用和显式激活的差别在权限上的意义是什么？
5. Slash 优先原则解决的是什么问题？
6. Sandbox projection 为什么用复制而不是硬链接？代价是什么？
7. 为什么"一个坏字节"能让文件躲过扫描？SkillScan 怎么处理的？
8. `required-secrets` 的三个门分别是什么？为什么是交集而不是并集？
9. 为什么绑定密钥时要"从活的注册表重新解析"，而不是直接用 `runtime.context` 里存的信息？
10. 密钥为什么放在 `runtime.context` 而不是图状态？这跟第 3 讲的哪个概念直接相关？

---

## 11. 动手练习（1 小时）

### 练习 1：读一个真实技能（20 分钟）

```powershell
cd D:\self\deer-flow
# 挑一个最小的看格式
Get-Content skills\public\web-design-guidelines\SKILL.md -TotalCount 20

# 看一个带 allowed-tools 的
Select-String -Path skills\public\*\SKILL.md -Pattern "^allowed-tools" -Context 0,4
```

**目标**：找出哪些技能声明了 `allowed-tools`，以及它们用了哪种拼写。

### 练习 2：追一遍解析（20 分钟）

`skills/parser.py`（228 行）读全文，回答：
- `allowed-tools` 的标量分词器为什么要"保留空格、引号和转义括号"？
- 畸形条目是怎么处理的？（提示：看 `parse_required_secrets`）

### 练习 3（进阶）：设计一个技能（20 分钟）

写一个技能的 frontmatter 草稿，要求：
- 名字 `weekly-report`
- 需要一个只在某些情况下的密钥（提示：看 `required-secrets` 的 `{name, optional}` 形式）
- 只允许读文件、搜索和写文件（用**可移植拼写**写 `allowed-tools`）

然后回答：**用户不激活它、只是让模型自己读到它时，`allowed-tools` 会生效吗？为什么？**

---

## 12. 下一讲预告

**第 8 讲 · 模型工厂与配置系统**：`use: langchain_openai:ChatOpenAI` 这行配置怎么变成模型实例、53 个配置模块怎么组织、以及配置热重载的边界（为什么有些字段必须重启）。
