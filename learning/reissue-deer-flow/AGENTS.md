# AGENTS.md

这个文件是给 **AI 编程助手**（和未来的你）看的**仓库地图**。

DeerFlow 里每个模块都有一份这样的文件 ——
⭐ **这个习惯本身就是复刻的一部分**：规矩要写在仓库里，不能记在脑子里。

---

## 这是什么项目

**DeerFlow 的复刻版** —— 一个基于 LangGraph 的 Agent 系统。

做法是：**按需求一条一条做，边做边理解它为什么这么设计。**

最终目标：支持**四类客户端** —— 命令行、网页、手机 App、桌面端。

📖 需求清单在 `../replica/需求总表.md`（或 `learning/复刻计划/` 下）。

---

## 目录结构

```
reissue-deer-flow/                    <- 仓库根（monorepo）
├── AGENTS.md                         <- 就是这个文件
├── tasks.py                          <- ⭐ 根命令入口（编排整个产品）
│
├── backend/                          <- 后端
│   ├── pyproject.toml                <- ⭐ 应用层的项目定义
│   ├── tasks.py                      <- ⭐ 后端自己的命令入口
│   ├── ruff.toml                     <- 代码风格配置
│   ├── langgraph.json                <- Agent 图的调试入口配置
│   ├── uv.lock                       <- 依赖锁定文件（要提交）
│   │
│   ├── packages/                     <- ⭐ 只有"要独立发布的东西"放这里
│   │   ├── harness/                  <- 框架层
│   │   │   ├── pyproject.toml
│   │   │   └── deerflow/             <- 包名目录（没有 src/ 这一层）
│   │   └── extension-api/            <- 扩展契约包（需求五十三才用）
│   │       ├── pyproject.toml
│   │       └── deerflow_extension_api/
│   │
│   ├── app/                          <- ⭐ 应用层
│   │   └── gateway/                  <- 网关（需求二十二才填）
│   │
│   ├── tests/                        <- 检查脚本
│   │   └── check_harness_boundary.py <- ⭐ 边界检查（需求二）
│   │
│   └── scripts/                      <- 调试脚本
│
└── frontend/                         <- Web 客户端（需求三十二才填）
```

---

## ⭐ 依赖铁律

> ### 应用层可以 import 框架层，**框架层永远不能 import 应用层**。

**为什么**：框架层是**要独立发布的框架**，应用层是**用这个框架搭出来的产品**。

一旦框架层 import 了应用层，框架层就**不能独立发布了** ——
它绑死在了这个具体产品上。

**谁在强制它**：

| 层面 | 由什么强制 |
|---|---|
| **代码层面** | ⭐ `backend/tests/check_harness_boundary.py` |
| **依赖声明层面** | `packages/harness/pyproject.toml` 的 `dependencies` 里没有应用层 |

**怎么跑那个检查**：

```bash
cd backend
python tasks.py check
```

或者从仓库根：`python tasks.py check`

⚠️ **每做完一条需求，都回头跑一次这个检查。**
它是整个项目里唯一一个从第一条活到最后一条的东西。

---

## import 约定

三个名字要先分清楚（新手最容易懵的地方）：

| 名字 | 例子 | 在哪 |
|---|---|---|
| **目录名** | `harness` | 文件系统 |
| **发行名** | `reissue-deer-flow-harness` | `pyproject.toml` 的 `name` |
| **导入名** | `deerflow` | 代码里的 `import` |

⭐ **三个可以完全不一样，互不相关。**

### 各层内部怎么写

```python
# 框架层内部（backend/packages/harness/deerflow/...）
from deerflow.config import get_app_config
from deerflow.models import create_chat_model

# 应用层内部（backend/app/...）
from app.gateway.app import app
```

### 允许 / 禁止的方向

```python
# 应用层 -> 框架层     [允许]
from deerflow.config import get_app_config

# 框架层 -> 应用层     [禁止！会被脚本拦下]
# from app.gateway.app import ...
```

---

## 命令

### 仓库根（整个产品）

```bash
python tasks.py install          安装全部模块的依赖
python tasks.py check            跑全部模块的检查
python tasks.py lint             全部模块的代码检查
python tasks.py format           全部模块的代码格式化
```

### 后端（只管自己）

```bash
cd backend
python tasks.py install
python tasks.py check
python tasks.py lint
python tasks.py format
```

⭐ **两级是故意的**：根入口负责"编排整个产品"，
模块入口负责"只管自己那一个模块"。等前端进来时，加一个模块就行。

⚠️ **注意用 `python` 而不是 `make`**：
DeerFlow 用的是 Makefile，但这个环境没装 make。
需求三要的是"统一的命令入口"，不是"必须是 Makefile"。

---

## 代码风格

配置在 `backend/ruff.toml`。

| 项 | 值 | 说明 |
|---|---|---|
| 行宽 | **240** | ⭐ 照抄 DeerFlow（不是笔误，也不是 80/88/100） |
| 引号 | 双引号 | |
| 缩进 | 空格 | |
| 目标版本 | py312 | 和 `requires-python` 一致 |

### ⚠️ 两条硬要求

**1. 读写文本文件必须显式指定 UTF-8**

```python
# 对
path.read_text(encoding="utf-8")

# 错 —— 中文 Windows 上默认是 GBK，遇到中文注释会崩
path.read_text()
```

**2. 提交前跑一次格式化和检查**

```bash
python tasks.py format
python tasks.py lint
```

---

## 环境

| 项 | 值 |
|---|---|
| Python | 需要 >= 3.12（本地 venv 实际是 3.13，uv 会自动处理） |
| 包管理器 | uv |
| 虚拟环境 | `backend/.venv`（不提交） |

⚠️ **跑任何后端命令都建议在 `backend/` 目录下**，
或者用仓库根的 `tasks.py` ——
原因和 "`app` 这个包怎么被找到" 有关，需求二十二会详细讲。

---

## 现在做到哪了

| 需求 | 状态 |
|---|---|
| 需求一 · 两层骨架与依赖方向 | ✅ 完成 |
| 需求二 · 边界检查脚本 | ✅ 完成 |
| 需求三 · 工程配套 | ✅ 完成（就是这个文件所在的需求） |
| 需求四 · 配置读取与多层来源 | ⬜ 下一步 |

📖 完整的 59 条在 `需求总表.md`。
