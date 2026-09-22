# 先导 08 · 数据库：数据怎么存下来

> **你现在的困惑**：`class Base(DeclarativeBase)` 是什么？为什么不直接写 SQL？`migrations/` 里那 31 个文件是干什么的？
> **学完你能**：读懂 DeerFlow 所有和存储相关的代码，理解"迁移"这个后端必备概念。
> 预计：50 分钟读 + 20 分钟练

---

## 一、先问一个问题：数据存在哪

你在程序里定义了一个变量：

```python
user_name = "张三"
```

**程序一关，这个变量就没了。** 它只活在内存里。

需要**持久化**（关掉再打开还在）的数据，就得写到磁盘上。常见三种：

| 方式 | 例子 | 适合 |
|---|---|---|
| **文件** | `config.yaml`、`memory.json` | 少量、人要看、改动不频繁 |
| **数据库（嵌入式）** | SQLite（一个文件就是一个库） | 单机、并发不高 |
| **数据库（服务型）** | PostgreSQL、MySQL | 多实例、高并发 |

DeerFlow **三种都用**：配置用 YAML、长期记忆用 Markdown 文件、运行记录用 SQLite 或 PostgreSQL。

---

## 二、最原始的方式：直接写 SQL

假设你要存一个用户：

```python
import sqlite3

conn = sqlite3.connect("mydb.db")
cursor = conn.cursor()

# 建表
cursor.execute("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        age INTEGER
    )
""")

# 插一条
cursor.execute("INSERT INTO users (name, age) VALUES (?, ?)", ("张三", 25))

# 查出来
cursor.execute("SELECT id, name, age FROM users WHERE name = ?", ("张三",))
row = cursor.fetchone()
print(row)          # (1, '张三', 25)   <- 这是一个【元组】，不是对象

conn.commit()
conn.close()
```

**能用，但用起来很累**：

```
1. 结果是一个【元组】，取值靠下标：row[1] 是名字，row[2] 是年龄
   -> 字段一多就记不住，改字段顺序就全错

2. SQL 是【字符串】，写错了要到运行时才知道
   -> "SELEC * FORM users" 这种拼写错误，编译器帮不了你

3. 加一个字段要同时改：
   -> 建表语句、插入语句、查询语句、读取元组的下标、所有用到的地方

4. 类型转换要手工做
   -> 数据库里是字符串，你想当数字用，得自己 int() 一下
```

---

## 三、ORM：用"对象"操作数据库

**ORM**（Object-Relational Mapping，对象关系映射）的核心思想一句话：

> **一个类 = 一张表；一个对象 = 一行数据。**

用 ORM 重写上面的例子：

```python
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

class Base(DeclarativeBase):
    """所有表的基类"""
    pass

class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    age: Mapped[int]

# 插入：直接用对象
user = User(name="张三", age=25)
session.add(user)
session.commit()

# 查询：拿回来的是【对象】，不是元组
found = session.query(User).filter_by(name="张三").first()
print(found.name)       # 张三     <- 用属性名，不用记下标
print(found.age)        # 25       <- 已经是 int 了，不用转
```

**对照一下**：

| | 直接 SQL | ORM |
|---|---|---|
| 表怎么定义 | `CREATE TABLE` 字符串 | 一个 Python 类 |
| 一行怎么表示 | 元组 | 对象 |
| 取值 | `row[1]`（记下标） | `user.name`（属性名） |
| 拼写错误何时发现 | 运行时 | 编辑器就能提示 |
| 加字段要改几处 | 5 处以上 | 类里加一行 |
| 换数据库 | SQL 语法可能不兼容 | 大部分不用改 |

**"换数据库不用改"** 这点很重要 —— 这就是为什么 DeerFlow 同一份代码能跑在 SQLite 和 PostgreSQL 上。

### 3.1 SQLAlchemy 的三个概念

DeerFlow 用的 ORM 叫 **SQLAlchemy**。它有三个核心概念：

| 概念 | 是什么 | DeerFlow 里的位置 |
|---|---|---|
| `DeclarativeBase` | 所有"表类"的父类 | `persistence/base.py` |
| 表类 | 一个类 = 一张表 | `persistence/*/model.py` |
| `Session` | **一次数据库会话**（类似"一次连接+事务"） | `persistence/engine.py` |

**Session 的比喻**：像去银行办业务取的号 —— 你拿着一张号，办完就作废，不是永久持有的东西。

用法：

```python
async with get_session_factory()() as session:      # 开一个会话
    ...
    await session.commit()                          # 提交
# 离开 with 块，会话自动关闭
```

**注意 `async with` 和 `await`** —— 数据库操作是 IO，所以要用异步（回顾先导 03）。

### 3.2 为什么用"异步 Session"

因为一次数据库查询要等几毫秒到几十毫秒。如果不异步，**这些等待会阻塞整个事件循环**（先导 03 讲过的那条铁律）。

DeerFlow 里到处是：

```python
result = await session.execute(select(RunRecord).where(...))
```

---

## 四、⭐ 迁移（Migration）：表结构变了怎么办

这是后端里一个**绕不过去**的问题。

### 4.1 问题场景

```
第一版：users 表有 id、name 两个字段
        -> 你的程序已经跑起来了，数据库里有 1000 条真实数据

第二版：产品要加一个 email 字段

你的选择：
  A. 把数据库删了重建 -> 1000 条数据没了
  B. 手工去数据库里执行 ALTER TABLE -> 本地改了，测试环境忘了改，线上又忘了改
```

**选 B 就是灾难的开始**：三个环境的表结构不一致，代码在本地能跑、线上报错。

### 4.2 解法：把"改表"变成有版本号的文件

**Alembic** 是 SQLAlchemy 配套的迁移工具。它的做法：

```
1. 每个"改表动作"写成一个 Python 文件，有编号
2. 数据库里记一张表，记录"我已经执行到第几个了"
3. 启动时检查：数据库的版本 vs 代码里的最新版本
4. 不一致就报错（或者自动执行缺的那几个）
```

**DeerFlow 的 31 个迁移文件**长这样：

```
migrations/
├── 0001_baseline.py               <- 最初的表结构
├── 0002_runs_token_usage.py       <- 给 runs 表加了 token 统计字段
├── 0003_scheduled_tasks.py        <- 新增定时任务相关的表
├── 0004_run_ownership.py          <- 新增多实例租约相关的字段
├── 0005_run_stop_reason.py        <- 加了"停止原因"字段
├── ...
└── 00xx_....py
```

**文件名本身就是一份"功能演进史"** —— 你看名字就能知道项目什么时候加了什么能力。

**生成一个新迁移**（DeerFlow 的 Makefile 里）：

```bash
cd backend && make migrate-rev MSG="给用户表加 email"
```

它会**自动对比**你的表类定义和当前数据库结构，生成一个"差异补丁"文件。你检查一下没问题就提交。

### 4.3 DeerFlow 的一条硬规则

DeerFlow 的做法是**启动时强校验**：

> 如果数据库停留在一个旧版本、缺少新的表结构，**启动会被拒绝**。

**为什么不"尽力而为"地跑起来？**

```
如果缺字段也让它跑：
  -> 程序启动成功
  -> 跑了十分钟
  -> 在某次写数据时炸掉
  -> 而此时【已经写了一半数据】，处于一个半坏状态
```

**在数据系统里，"启动就失败"远好于"跑一半才失败"。**

---

## 五、为什么 DeerFlow 要支持"两种后端"

回忆一下目录结构：

```
persistence/
├── agents/
│   ├── base.py     <- 接口定义
│   ├── file.py     <- 【文件】后端实现
│   └── sql.py      <- 【数据库】后端实现
├── feedback/
│   ├── model.py
│   └── sql.py      <- 只有数据库实现
└── ...
```

**"双后端"是什么意思？**

同一个功能（比如"保存自定义 Agent 的定义"），提供两种存法：

| 后端 | 存哪 | 适合什么场景 |
|---|---|---|
| **file** | 本地文件 | 单机、开发者本地跑 |
| **sql** | 数据库 | 多实例部署、需要并发控制 |

**为什么要两种？** 因为**用户的部署场景差别很大**：

```
场景 A：我就想在笔记本上试试 DeerFlow
        -> 不想为了试一下去装 PostgreSQL
        -> 用文件就够了

场景 B：公司部署，3 个 Gateway 实例
        -> 必须共享状态、必须有跨进程锁
        -> 只能用数据库
```

**判断标准**（这个可以直接用到你自己的项目）：

> **这个数据会被"跨进程/跨实例的并发操作"碰吗？**
> - 会 -> 只能数据库（比如运行记录、租约、事件流）
> - 不会 -> 可以给个文件实现（比如 Agent 定义，低频写、单用户）

**这就是为什么有些目录有 `file.py`、有些没有。**

---

## 六、多后端的隐藏成本：JSON 兼容层

DeerFlow 里有个文件叫 `persistence/json_compat.py`（186 行）。它的存在理由值得单独讲。

**问题**：很多字段存的是 JSON（比如"运行元数据"），而 JSON 在不同数据库里的比较行为**不完全一样**：

```
JSON 里 true 和 1 是不同类型，但有些数据库比较时会自动转换
JSON 里 null 和"这个键不存在"是两回事，但有些查询语言把它们当一样
JSON 有整数和小数之分，但各数据库的数值转换规则不同
```

**后果**：你在 SQLite 上开发，查询返回 5 条；部署到 PostgreSQL，同一个查询返回 3 条。**代码是同一份**，所以极难排查。

**解法**：写一个共享的匹配函数，**所有后端都调它**，而不是"每个后端用自己的查询能力尽量实现"。

> 📌 **这是"多后端"架构里最容易被低估的成本**：
> **不是写两遍增删改查，而是保证两遍的行为在边角情况上完全一样。**

---

## 七、你现在的检查清单

1. 程序里的变量为什么关掉就没了？持久化有哪三种常见方式？
2. 直接写 SQL 有哪四个麻烦？
3. ORM 的核心思想是什么？它比 SQL 好在哪四个方面？
4. `DeclarativeBase`、表类、`Session` 分别是什么？
5. 为什么数据库操作要用 `await`？
6. "迁移"解决什么问题？不解决会怎样（想想三个环境）？
7. `0002_runs_token_usage.py` 这样的文件名告诉了你什么？
8. 为什么 DeerFlow 在"数据库版本不匹配"时选择**拒绝启动**，而不是尽力跑起来？
9. 判断一个功能该不该做"双后端"，标准是什么？
10. `json_compat.py` 在防什么？为什么这种 bug 特别难查？

---

## 八、动手练习（20 分钟）

```powershell
cd D:\self\deer-flow

# 1 看 ORM 的基类定义（38 行，很短）
Get-Content backend\packages\harness\deerflow\persistence\base.py

# 2 看引擎初始化（数据库连接的建立）
Select-String -Path backend\packages\harness\deerflow\persistence\engine.py -Pattern "^def |^async def "

# 3 数一数迁移文件，看它们的命名
Get-ChildItem backend\packages\harness\deerflow\persistence\migrations -Filter '0*.py' |
  Sort-Object Name | Select-Object -ExpandProperty Name

# 4 看一个"表类"长什么样（选最小的）
Get-Content backend\packages\harness\deerflow\persistence\feedback\model.py
```

**做完回答一个问题**：
> 第 3 步的文件名里，哪几个能让你猜出"这个项目加了什么功能"？试着说出三个。

---

## 九、下一篇预告

**先导 09 · 前端：Next.js 与流式**

你会遇到这些问题：

```
浏览器里的页面是怎么来的？
为什么 AI 回复是"一个字一个字"冒出来的？
前端怎么知道后端跑完了？
```

**特别是"流式"** —— 这是所有 AI 应用都要处理的特殊问题：**后端要 30 秒才出完整答案，怎么让用户不干等？**

下一篇讲清楚：React 组件、Next.js、SSE（服务器推送）、以及"流驱动的界面"是怎么回事。
