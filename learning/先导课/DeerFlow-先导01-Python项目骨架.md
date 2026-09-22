# 先导 01 · Python 项目骨架与依赖方向

> **你现在的困惑**：DeerFlow 有 764 个 Python 文件，为什么这么分目录？为什么有的能互相调用、有的不能？
> **学完你能**：拿到任何一个 Python 项目，5 分钟内看懂它的结构和依赖关系。
> 预计：40 分钟读 + 20 分钟练

---

## 一、先看最小的 Python 项目长什么样

一个"能跑起来"的 Python 项目，最少只有 **2 个东西**：

```
my-project/
├── pyproject.toml      <- 说明书：我叫什么、需要哪些零件、怎么启动
└── mycode/             <- 我写的代码
    └── __init__.py     <- 一个空文件，作用是"告诉 Python 这里是个包"
```

### 1.1 `pyproject.toml` 是什么

你可以把它理解成 **一份"装配说明书"**，类似乐高盒子上印的那张纸。

DeerFlow 后端的那份：

```toml
[project]
name = "deer-flow"                  # 项目名
version = "2.1.0-rc0"               # 版本号
requires-python = ">=3.12"          # 必须用 Python 3.12 或更新

dependencies = [                    # 我依赖哪些"零件"（别人写好的库）
    "deerflow-harness",             # 自己的另一个包
    "fastapi>=0.115.0",             # Web 框架
    "langgraph-sdk>=0.1.51",        # Agent 框架的 SDK
    "e2b-code-interpreter>=2.8.1",  # 云沙箱
]
```

**关键理解**：Python 不像有些语言有内置的包管理，它靠这个文件告诉工具"去下载这些库"。

当有人运行 `uv sync`（DeerFlow 用的安装命令）时，工具会：
1. 读这个文件
2. 从网上把这些库下载到本地一个独立目录（叫**虚拟环境**，通常叫 `.venv`）
3. 之后代码里 `import fastapi` 就能找到它

> 💡 **为什么要"虚拟环境"？**
> 假设你电脑上有项目 A 需要 fastapi 1.0，项目 B 需要 fastapi 2.0。如果都装在系统里会打架。虚拟环境就是**给每个项目一个独立的工具箱**。

### 1.2 `__init__.py` 是什么

一个**通常是空**的文件。它的唯一作用是：**"这个目录是一个 Python 包"**。

有它，你才能写 `from mycode import something`；没有它，Python 不认这个目录。

DeerFlow 里有 625 个这样的文件，其中 `harness/deerflow/__init__.py` 是 **0 字节**（完全空的）—— 后面会讲为什么这是故意的。

---

## 二、`import` 到底在做什么

这可能是最关键的一节。

### 2.1 三种 import 写法

```python
# 写法 1：导入整个模块
import os
os.getcwd()                    # 用的时候要带模块名

# 写法 2：导入模块里的某个东西
from pathlib import Path
Path("file.txt")               # 直接用

# 写法 3：给个短名
import numpy as np
np.array([1, 2, 3])
```

### 2.2 Python 怎么找到 `from deerflow.config import get_app_config`

这一行是 DeerFlow 里最常见的一行。它的寻找过程是：

```
1. 找 sys.path 里的目录（包括当前目录、虚拟环境的库目录）
2. 在某个目录下找【deerflow】这个包（就是有 __init__.py 的那个目录）
3. 进到它里面找【config】这个子包或模块
4. 在 config 里找名叫【get_app_config】的东西（可以是个函数/类/变量）
5. 拿过来用
```

**"包名"其实就是"目录名"**。这就是为什么 `backend/packages/harness/deerflow/` 这个目录，在代码里就是 `deerflow`。

> 💡 **注意一个容易困惑的点**：
> 目录叫 `packages/harness/deerflow`，但 import 的时候只需要写 `deerflow`。
> 因为安装时会在虚拟环境里做一次"注册"，把 `packages/harness` 这个路径加到搜索列表里。于是 Python 能在它下面找到 `deerflow` 包。
>
> 这就是 `pyproject.toml` 里 `dependencies = ["deerflow-harness"]` 那一行的意义 —— 它是 DeerFlow **自己的另一个包**。

---

## 三、DeerFlow 的目录为什么这样分

现在进入正题。

### 3.1 它有三个"层"，不是按功能分的

很多人第一反应是把代码按功能分：

```
# 常见的（但 DeerFlow 不是这样）
my-app/
├── models/       <- 所有数据模型
├── views/        <- 所有界面
├── utils/        <- 所有工具
└── tests/
```

DeerFlow 是**按"谁依赖谁"分**的：

```
backend/
├── packages/
│   ├── extension-api/   <- 第 1 层：公开的"契约"，谁都能用
│   └── harness/         <- 第 2 层：Agent 框架本体（可独立发布）
├── app/                 <- 第 3 层：Gateway + IM 渠道（这个产品的接线）
└── tests/               <- 测试
```

**规则**：

```
extension-api  可以被任何层使用
harness        可以使用 extension-api，但【绝不能】使用 app
app            可以使用 harness 和 extension-api
```

### 3.2 为什么要有这条规则？

**因为 `harness` 是要"独立发布给别人用"的。**

打个比方：

```
harness     = 一台发动机（可以卖给任何车厂）
app         = 一个具体的车型（用了这台发动机）
extension-api = 发动机的接口标准（螺丝孔位、油管口径）
```

如果**发动机里写死了"只有某某车型才能启动"**（也就是 harness 里 import 了 app），那：
1. 这台发动机**没法卖给别的车厂**了
2. 而且会**循环依赖** —— 车型依赖发动机，发动机依赖车型，谁也编译不出来

### 3.3 这条规则被测试强制了

不是靠自觉。DeerFlow 里有一个测试文件专门检查：

`backend/tests/test_harness_boundary.py`

如果有人在 harness 里写了 `from app.xxx import yyy`，**CI 会直接失败，代码合不进去**。

我实测过这个仓库的现状：

```
harness 里 import app.* 的次数：  0     （正确）
app 里 import deerflow.* 的次数：192   （正常，允许）
```

### 3.4 所以目录是"依赖方向"的可视化

```
frontend/                       <- 最外层：只通过 HTTP 和后端说话
    |
    v
app/                            <- 产品层
    |  可以 import deerflow.*
    v
packages/harness/deerflow/      <- 框架层
    |  绝不能 import app.*
    v
packages/extension-api/         <- 契约层，最底层
```

**看一个项目分不分层，就看它的 import 方向是不是单向的。** 双向依赖 = 没分层。

---

## 四、再看一个细节：为什么 `__init__.py` 可以是空的

回到前面那个问题。DeerFlow 的 `packages/harness/deerflow/__init__.py` 是 **0 字节**。

**为什么这是故意的？**

因为 Python 有一个特性：**你 import 一个包时，会执行它的 `__init__.py`**。

如果 `__init__.py` 里写了：

```python
from .agents import make_lead_agent
from .sandbox import LocalSandboxProvider
from .tools import get_available_tools
...100 行
```

那么任何一句 `import deerflow`（哪怕只是想用一个小工具），都会**把上面这 100 行涉及的所有模块全部加载一遍** —— 包括可能很慢的、需要联网的、甚至会报错的部分。

**空文件 = 最快的加载速度。**

需要什么就显式 import 什么，而不是让包根一次加载所有东西。这是 Python 项目的一个常见优化手段。

---

## 五、你现在的检查清单

读完这一篇，你应该能回答：

1. `pyproject.toml` 是干什么的？`uv sync` 在做哪三件事？
2. 什么是虚拟环境？为什么需要它？
3. `__init__.py` 有什么用？为什么有时是空的？
4. `from deerflow.config import get_app_config` 这一行，Python 在做什么？
5. DeerFlow 的三层是什么？哪条依赖被禁止？为什么？
6. 看到一个陌生的 Python 项目，你怎么判断它有没有分层？

**答不上来的**：回到对应小节重读。**全部答得上**：可以做练习，也可以直接进下一篇。

---

## 六、动手练习（20 分钟）

```powershell
cd D:\self\deer-flow

# 1 看后端是怎么声明自己的
Get-Content backend\pyproject.toml -TotalCount 40

# 2 找所有的 __init__.py，感受"包"的分布
Get-ChildItem backend -Recurse -Filter __init__.py | Measure-Object

# 3 看 harness 是不是真的没依赖 app（期望 0）
Select-String -Path backend\packages\harness\deerflow\**\*.py -Pattern "^\s*from app\." | Measure-Object

# 4 看 app 依赖 harness 多少次（期望一个较大的数）
Select-String -Path backend\app\**\*.py -Pattern "^\s*from deerflow\." | Measure-Object

# 5 那个空文件的证据
Get-Item backend\packages\harness\deerflow\__init__.py | Select-Object Length, FullName
```

**做完请确认两件事**：
- 第 3 步的结果是 0（说明铁律成立）
- 第 5 步的 Length 是 0（说明空文件是真的）

---

## 七、下一篇预告

**先导 02 · Pydantic：数据契约**

你会遇到这个问题：

```python
class RunCreateRequest(BaseModel):
    assistant_id: str = "lead_agent"
    input: dict | None = None
    stream_mode: list[str] = ["values"]
```

**为什么不用普通的 `class`？为什么要继承 `BaseModel`？`assistant_id: str` 这种写法是什么？**

下一篇讲清楚：Python 的"类型注解"、Pydantic 怎么用它做自动校验、以及为什么 DeerFlow 的每一个 API 请求和配置项都是 Pydantic 模型。
