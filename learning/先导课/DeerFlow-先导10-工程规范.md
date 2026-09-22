# 先导 10 · 工程规范：测试与文档

> **你现在的困惑**：为什么要写测试？`AGENTS.md` 是什么？"代码规范"到底规范了什么？
> **学完你能**：看懂任何中大型项目的工程设施，也知道自己改代码时该遵守什么。
> 预计：50 分钟读 + 15 分钟练
> **这是先导课的最后一篇。**

---

## 一、先看没有测试会怎样

假设你接手了一个项目，要改一行代码：

```python
# 原来
timeout = 30

# 你想改成 60
timeout = 60
```

**问题**：这行代码在哪些地方被用到？改完之后有没有弄坏什么？

```
没有测试的做法：
  -> 靠眼睛找：全项目搜索 timeout，找到 47 处，逐个看
  -> 靠手工点：把 34 个接口、37 个中间件、9 个渠道全部手工试一遍
                （这根本做不完，而且每次改代码都要重来）
  -> 靠运气：改完直接上线，等用户反馈
```

**这就是"没有测试"的真实代价：你不敢改代码。**

改动的成本随着项目变大而暴涨 —— 最后所有人都在"加代码"，没人敢"改代码"。

---

## 二、测试是什么

**一句话：测试就是"一段自动检查代码对不对"的代码。**

```python
# 被测的代码
def add(a, b):
    return a + b

# 测试代码
def test_add():
    assert add(1, 2) == 3          # 如果不等，就报错
    assert add(0, 0) == 0
    assert add(-1, 1) == 0
```

**`assert` 的意思是"我断言这里应该是这样"** —— 不符合就抛错。

跑测试就是执行所有这些 `test_xxx` 函数，看有没有报错。DeerFlow 用 **pytest** 这个工具：

```bash
cd backend && make test
```

### 2.1 三类测试（按范围分）

| 类型 | 测什么 | 速度 | 例子 |
|---|---|---|---|
| **单元测试** | 一个函数/一个类 | 快（毫秒） | "这个格式化函数对空字符串返回什么" |
| **集成测试** | 多个模块配合 | 中 | "创建 run → 写数据库 → 读回来" |
| **端到端测试** | 整个系统 | 慢（秒到分钟） | "发一个 HTTP 请求，看最终响应" |

**好的项目是"金字塔形"的**：大量单元测试，适量集成测试，少量端到端测试。

**为什么？** 因为单元测试快、定位准（一报错就知道是哪个函数）；端到端测试慢、定位难（只知道"整体不对"）。

---

## 三、DeerFlow 的测试策略：28 万行测试

这是这个项目最值得学的地方之一。

**数字对比**：

```
后端源码：约 16.5 万行
测试代码：约 28.4 万行      <- 比源码还多 1.7 倍
测试文件：797 个
```

**为什么测试比源码还多？** 三个原因：

### 3.1 原因一：边界情况远多于主干逻辑

```
主干逻辑：
  "如果用户有权限就放行"
  -> 3 行代码

要测的边界情况：
  · 用户没登录
  · 用户登录了但不是这个 thread 的拥有者
  · thread 不存在
  · 权限配置读不出来（store 故障）
  · 权限配置里写了未知的键
  · 匿名用户（某些接口允许）
  · 内部调用（走另一条鉴权路径）
  -> 7 个测试用例，每个 10-20 行
```

**真正的复杂度在"如果...否则..."里，不在主流程里。**

### 3.2 原因二：测试当文档用

**这是最实用的一点。**

假设你想知道"`list_dir` 这个方法，路径不存在时会怎样"，两个办法：

```
办法 A：读实现代码（可能 50 行，还牵扯到别的函数）
办法 B：找测试
```

DeerFlow 里有这样的测试文件：

```
tests/test_sandbox_authorization.py
tests/test_checkpoint_mode.py
tests/test_thread_run_idempotency.py
tests/test_blocking_io/test_uploads_router.py
...
```

**测试用例的名字基本就是"行为契约"**。比如：

```python
def test_gateway_accepts_langgraph_sdk_default_payload():
    # 从名字就能读出：Gateway 必须接受 LangGraph SDK 发来的默认载荷
    ...

def test_list_dir_missing_path_raises_file_not_found():
    # 从名字读出：路径不存在要抛 FileNotFoundError（而不是返回空列表）
    ...
```

> 💡 **所以读代码时，"找测试"往往比"读实现"更快。** 想知道某个函数的边界行为，直接搜它的名字。

### 3.3 原因三：这个项目有专门的"防线测试"

DeerFlow 有几个测试门类，本身就是工程手段：

| 测试 | 防什么 |
|---|---|
| `tests/blocking_io/` | ⭐ 防止有人在异步函数里写阻塞操作（回顾先导 03） |
| `test_harness_boundary.py` | 防止 harness 层 import app 层（回顾先导 01） |
| `test_reload_boundary.py` | 防止配置的"需重启字段"注册表和代码不同步 |
| `TestKnownBoundaries` | 把"已知的局限"写成测试，防止后人误改 |

**`blocking_io` 那套特别值得讲**：它用 `Blockbuster` 库，在测试运行时**真的检测**有没有在事件循环里做同步阻塞 IO。有的话直接让测试失败。

**这就是"用测试守住一条架构规则"的典型做法** —— 规则不写在文档里靠自觉，而是写成测试，违反就红。

### 3.4 一个高级习惯：把"已知局限"写成测试

DeerFlow 的验收检查代码里有这样一个测试类：

```python
class TestKnownBoundaries:
    """有意识的、接受的局限 —— 不要重新提出。
    钉住这些行为，防止后人把它'修复'成更宽松的行为。"""
```

**在测什么？** 它在测"**我们已知这里处理不了某种情况，而且这是有意的**"。

**为什么这么做？**

```
假设有个检查没覆盖"相对路径"的情况。
  · 后人看到这个"漏洞"，以为是 bug，顺手改成"宽松处理"
  · 结果引入了一个更严重的安全问题（因为宽松 = 放行了不该放行的）
如果有一个 TestKnownBoundaries：
  · 后人改之前会看到："哦，这是有意的"
  · 改完测试会红，逼他去读注释
```

> 📌 **把"有意的取舍"和"漏掉的 bug"区分开** —— 前者写进测试，后者才需要修。这是成熟项目的标志。

---

## 四、`AGENTS.md`：写给协作者和 AI 的设计说明

DeerFlow 仓库里有 **35 个 `AGENTS.md`**，几乎每个重要目录一个。

### 4.1 它是什么

**不是给用户看的文档，是给"要改这个目录的代码的人"看的。**

看一个真实的例子（`config/reload_boundary.py` 里的注释）：

```python
STARTUP_ONLY_FIELDS: dict[str, str] = {
    "database": (
        "init_engine_from_config() runs once during langgraph_runtime() "
        "startup; the SQLAlchemy engine holds the connection pool and is "
        "not rebuilt on config.yaml edits."
    ),
    ...
}
```

**注意它写了什么**：

```
· 【约束】：改了这个配置需要重启
· 【理由】：因为 init_engine_from_config() 只在启动时跑一次
        而且连接池不能被热替换
· 【后果】：不重启的话，你的改动不生效
```

**约束 + 理由 + 后果，三者都有。** 这是好的工程文档的写法。

### 4.2 为什么这个项目特别依赖它

因为 DeerFlow 有 16 万行代码、764 个文件。**不可能有人全部记住。**

所以每个目录用一份 AGENTS.md 回答："**这里的代码有什么坑、为什么这么设计、改的时候要注意什么**"。

**看几个真实的标题**（都是从 `AGENTS.md` 里摘的）：

```
"Lease-less rows stay fail-closed because the store cannot distinguish
 a stale row from a live writer in another heartbeat-disabled worker."

"Never bypass CheckpointStateAccessor for thread-state access."

"Do not open-code fallback chains. Two helpers own the resolution order."
```

**这些句子的共同结构是**：**"不要做 X" + "因为 Y"**。

### 4.3 一个现代做法：这些文档也是给 AI 看的

文件名 `AGENTS.md` 就说明了 —— 它是给 **AI 编码助手**（Claude Code、Cursor 等）看的。

**思路**：与其让 AI 每次重新摸索这个目录的规矩，不如写下来让它直接读。

而且 DeerFlow 用了一个小技巧：`CLAUDE.md` 文件里只有一行：

```
@AGENTS.md
```

意思是"内容和 AGENTS.md 一样"。这样不同 AI 工具都能读到同一份说明，不用维护多份。

---

## 五、代码规范：这些"规矩"为什么存在

"代码规范"听起来像是审美问题，其实每一条背后都有实际理由。

### 5.1 分层：谁能 import 谁

```
frontend  ->  app  ->  harness  ->  extension-api
（箭头表示"可以依赖"）
```

**规矩**：`harness` 绝不能 import `app`。

**理由**（先导 01 讲过）：harness 是要独立发布的框架，且反向依赖会造成循环。

**怎么保证**：不是靠自觉，是靠 `test_harness_boundary.py` **测试强制**。

### 5.2 类型注解

DeerFlow 要求所有函数都写类型注解：

```python
def create_run(body: RunCreateRequest, thread_id: str) -> RunResponse:
    ...
```

**理由**：

```
1. 编辑器能提示（写错了当场知道）
2. Pydantic 能靠它做校验（先导 02）
3. 读代码的人不用猜参数是什么
```

### 5.3 自动格式化：ruff

**为什么需要工具来统一格式？**

```
如果不统一：
  · 有人用 4 空格缩进，有人用 tab
  · 有人喜欢单引号，有人喜欢双引号
  · 每次提交的 diff 里全是格式变化，真正的逻辑改动被淹没
```

**解法**：用一个工具（DeerFlow 用 **ruff**）自动格式化。**格式不再需要讨论，也不该在代码评审里讨论。**

```bash
cd backend && make format      # 自动格式化
cd backend && make lint        # 检查有没有问题
```

### 5.4 命名的讲究

DeerFlow 里有很多"名字本身就是文档"的例子：

| 名字 | 从名字能读出什么 |
|---|---|
| `_resolve_add_args` | 下划线开头 = 内部函数；名字说"解析参数" |
| `MemoryMiddlewareState` | 中间件的状态类 |
| `merge_delegations` | 合并委派记录（reducer） |
| `frozen_checkpoint_channel_mode` | "冻结的"模式 —— 一看就知道不能改 |
| `test_gateway_accepts_langgraph_sdk_default_payload` | 一句话说清了测什么 |

**好名字能省掉大量注释。** 反过来，如果一段代码需要很长的注释才能解释名字，通常是名字没起好。

---

## 六、CI：自动化的守门人

**CI**（Continuous Integration，持续集成）是指：**每次有人提交代码，自动跑一遍所有检查。**

DeerFlow 有 **16 条 GitHub Actions 工作流**。典型的流程：

```
有人提交代码
    |
    v
自动执行：
  1. 跑所有测试          <- 有没有弄坏别的东西
  2. 检查代码格式        <- ruff format --check
  3. 检查分层规则        <- test_harness_boundary
  4. 检查阻塞 IO         <- blocking_io 测试
  5. 检查 AGENTS.md 是否和代码同步
    |
    v
任何一条失败 -> 【代码合不进去】
```

**为什么这很重要？**

```
没有 CI：
  · "我本地跑过了" —— 但你的本地和别人不一样
  · 代码评审靠人眼 —— 37 条规则记不住
  · 规范慢慢腐烂

有 CI：
  · 规则是【机器执行】的，不靠自觉
  · 评审可以专注在"逻辑对不对"，不用管格式
```

> 📌 **一个规律**：**凡是"重要但容易忘"的规则，都应该变成 CI 检查，而不是写在文档里。**

---

## 七、如果你要改 DeerFlow 的代码

把前面所有内容汇总成一份"动手前的检查清单"：

```
1. 我要改的目录，有 AGENTS.md 吗？-> 先读它
2. 这个目录在分层结构的哪一层？-> 我的 import 会不会违反方向
3. 这个功能要跨进程并发吗？-> 决定用文件还是数据库
4. 我加的东西需要跨轮次保留吗？-> 决定放 state 还是 request
5. 我写的是异步函数吗？-> 里面有没有阻塞操作
6. 我要加配置吗？-> 它需要重启才能生效吗
7. 我改了行为吗？-> 对应的地方要改文档
8. 我加功能了吗？-> 【必须写测试】（这个项目的硬规定）
```

**第 8 条是 DeerFlow 明文规定的**：

> 每个新功能或 bug 修复**必须**附带单元测试，没有例外。

---

## 八、你现在的检查清单

1. "没有测试"的真实代价是什么？（提示：不只是"可能有 bug"）
2. 三类测试按范围怎么分？为什么好项目是"金字塔形"？
3. 为什么 DeerFlow 的测试比源码还多？
4. "测试当文档用"是什么意思？读代码时怎么利用它？
5. `blocking_io` 那套测试在守什么规则？
6. `TestKnownBoundaries` 为什么要把"已知局限"写成测试？
7. `AGENTS.md` 是写给谁的？好的工程注释包含哪三个要素？
8. 为什么会有人写 `CLAUDE.md` 只放一行 `@AGENTS.md`？
9. 代码规范里的"分层""类型注解""格式化"各自的理由是什么？
10. CI 的作用是什么？为什么"重要但容易忘的规则"应该变成 CI 检查？

---

## 九、动手练习（15 分钟）

```powershell
cd D:\self\deer-flow

# 1 数一数 AGENTS.md（这就是这个项目的"设计文档"）
Get-ChildItem . -Recurse -Filter AGENTS.md | Measure-Object

# 2 读一个简短的 AGENTS.md
Get-Content backend\packages\harness\deerflow\persistence\AGENTS.md

# 3 看 CI 都检查什么
Get-ChildItem .github\workflows -Filter *.yml | Select-Object -ExpandProperty Name

# 4 看测试的门类
Get-ChildItem backend\tests -Directory | Select-Object -ExpandProperty Name

# 5 验证"测试当文档"：随便找一个测试名，看它是否说清了行为
Select-String -Path backend\tests\test_checkpoint_mode.py -Pattern "^def test_" | Select-Object -First 8
```

**做完回答一个问题**：
> 第 5 步里，哪几个测试的名字让你**不读代码就知道它在测什么**？这说明什么？

---

## 十、先导课总结

十篇走完了。回头看，你学到了什么：

| 篇 | 主题 | 一句话 |
|---|---|---|
| 01 | Python 项目骨架 | 目录 = 分层 = 依赖方向；`pyproject.toml` 是装配说明书 |
| 02 | Pydantic | 类型注解本身不生效，Pydantic 让它生效（校验+转换+报错） |
| 03 | asyncio | 异步是"等待时去干别的"；`time.sleep` 会卡死全站 |
| 04 | FastAPI | 装饰器注册路由；参数从哪来由类型决定 |
| 05 | LangChain | 统一的模型/消息/工具；文档字符串是写给模型看的 |
| 06 | LangGraph | 节点+边+状态；条件边造出 Agent 循环；checkpoint 是存档 |
| 07 | 中间件 | 挂在流程缝隙里的钩子；**state 存档案，request 是草稿** |
| 08 | 数据库 | ORM 把表变成类；迁移让改表有版本号 |
| 09 | 前端 | 组件+状态；SSE 让 AI 回复一个一个冒出来 |
| 10 | 工程规范 | 测试守住规则；AGENTS.md 写下"为什么"；CI 自动执行 |

### 你现在具备的通用能力

**这十篇不只是为了 DeerFlow**。换任何一个中大型 Python 项目，你都能：

```
1. 用 pyproject.toml 看出它依赖什么、怎么启动
2. 用目录结构看出它怎么分层
3. 用 import 方向判断架构是否清晰
4. 认出 Pydantic 模型 = 数据契约
5. 认出 async def = 会做 IO 的函数
6. 认出 APIRouter = 接口定义
7. 认出 LangGraph 的图 = Agent 的骨架
8. 读懂中间件的钩子和顺序
9. 认出 ORM 类和迁移文件
10. 找到测试来回答"这个函数边界行为是什么"
```

### 如果只记三件事

1. **看一个项目先看四样东西**：`pyproject.toml`（依赖）、目录结构（分层）、`AGENTS.md` 或 README（设计理由）、`tests/`（行为契约）
2. **问"这个数据要跨轮次记住吗"** —— 它决定了该放 state 还是 request，也决定了该用文件还是数据库
3. **重要但容易忘的规则，要变成机器能检查的东西**（测试、CI、注册表），而不是写在文档里靠自觉

---

## 十一、接下来

先导课结束了。你现在有两个选择：

**A. 直接去看主课 12 讲**（`research/DeerFlow-精读课程.md` 里有索引）

现在你应该能读懂了 —— 那些文档讲的是"DeerFlow 为什么这样设计"，而你已经有读懂它们所需的全部前置知识。

**B. 先动手改一点东西**

选一个最小的练习，比如"新建一个 `SKILL.md`"，或者"给某个工具加一行日志"。**动手一次比读十篇更有用。**

**如果读主课时又卡住了**：那说明先导课还有缺口。告诉我卡在哪句话，我再补一篇。
