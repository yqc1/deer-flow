# 学习资料索引

这个目录是我学习 **DeerFlow 2.0**（本仓库上游 `bytedance/deer-flow`）的完整资料，以及一个"自己动手复刻核心功能"的计划。

放在仓库里的原因：**公司 / 家里两台机器都能拉下来继续**。

---

## 目录结构

```
learning/
├── 先导课/      11 个   零基础到能读懂框架（从这里开始）
├── 主课/        14 个   DeerFlow 12 讲源码精读
├── 复刻计划/     4 个   自己动手写一个迷你版（需求文档）
└── 参考/         4 个   分析报告 / 学习路线 / 安装命令 / 工程原则
```

---

## 怎么用

### 第一步：读先导课（约 8-9 小时）

**按 01 → 10 顺序读，它们是自包含的**（不依赖主课）。

| 文件 | 讲什么 |
|---|---|
| `先导课/DeerFlow-先导课-总纲.md` | 怎么读、每篇解决什么困惑 |
| `先导课/DeerFlow-先导01-Python项目骨架.md` | 为什么这样分文件；依赖方向铁律 |
| `先导课/DeerFlow-先导02-Pydantic数据契约.md` | `BaseModel` 是什么；类型注解怎么"生效" |
| `先导课/DeerFlow-先导03-asyncio异步.md` | `async/await`、事件循环、不能阻塞的铁律 |
| `先导课/DeerFlow-先导04-FastAPI.md` | 装饰器、参数从哪来、中间件顺序 |
| `先导课/DeerFlow-先导05-LangChain.md` | 统一的模型/消息/工具 |
| `先导课/DeerFlow-先导06-LangGraph.md` | 节点/边/状态/条件边/checkpoint |
| `先导课/DeerFlow-先导07-中间件抽象.md` | 钩子体系、state vs request |
| `先导课/DeerFlow-先导08-数据库ORM与迁移.md` | ORM 与迁移 |
| `先导课/DeerFlow-先导09-前端Nextjs与流式.md` | React/Next.js、SSE 流式 |
| `先导课/DeerFlow-先导10-工程规范.md` | 测试、AGENTS.md、CI + 总结 |

每篇结尾有**检查清单**（8-10 个问题）和**动手练习**。

### 第二步：读主课（约 15-20 小时）

DeerFlow 自己的设计决策，12 讲源码精读。

`主课/DeerFlow-精读课程.md` 是索引。建议顺序：

```
第 0 讲 地图          ->  第 1 讲 请求入口  ->  第 2 讲 Agent 装配（最重要）
第 3 讲 中间件体系    ->  第 4 讲 checkpoint（最难，分两次读）
之后按兴趣：5 沙箱 / 6 工具MCP / 7 技能 / 8 模型配置 / 9 记忆 / 10 子智能体 / 11 持久化 / 12 鉴权渠道前端
```

### 第三步：动手复刻（约 12-16 天）

`复刻计划/00-路线图.md` 是总纲：**12 个阶段，从零搭一个迷你 DeerFlow**。

**工作方式**：我出需求 → 你写代码 → 你回报 → 我出下一阶段需求。

| 文件 | 阶段 |
|---|---|
| `复刻计划/00-路线图.md` | 12 阶段总览、技术选型、回报格式 |
| `复刻计划/阶段0-项目骨架.md` | 搭项目结构 |
| `复刻计划/阶段1-第一次对话.md` | 反射建模型 + CLI 对话 |
| `复刻计划/阶段2-工具与Agent循环.md` | ⭐ 核心：手工搭 LangGraph 图 |

**阶段 3 之后的需求等做到再要** —— 因为需求要根据实际写出来的代码调整。

---

## 参考

| 文件 | 用途 |
|---|---|
| `参考/DeerFlow-工程原则萃取.md` | 40 条跨项目通用工程原则（含反例与自检） |
| `参考/DeerFlow-2.0-分析报告.md` | 项目整体分析（读代码前的背景） |
| `参考/DeerFlow-学习路线.md` | 两周时间安排 |
| `参考/DeerFlow-安装命令清单.md` | 把 DeerFlow 在本机跑起来的命令 |

---

## 关于本仓库

这是 `bytedance/deer-flow` 的 fork。`learning/` 目录是学习资料，**和上游代码无关**。

```
origin    https://github.com/yqc1/deer-flow.git        （你的 fork，可 push）
upstream  https://github.com/bytedance/deer-flow.git   （官方，只读跟随）
```

**拉取上游更新**（不会和 `learning/` 冲突）：

```bash
git fetch upstream
git merge upstream/main
```

**注意**：当前是浅克隆（`--depth 1`），没有历史。想补历史要 `git fetch --unshallow`。
