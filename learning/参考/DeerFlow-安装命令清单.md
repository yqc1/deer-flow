# DeerFlow 2.0 本机安装命令清单（路线 C：纯 Python + TUI，不需要 Docker / nginx）

> 适用：USER04-VM-01（Windows 10，WSL 不可用，无 Docker）
> 已验证：GNU Make 4.4.1 / Node 24.9.0 / pnpm 10.26.2 / uv 0.11.19 均正常
> 实测速度：PyPI 5.6 MB/s（快）；GitHub 约 90 KB/s（慢，仅影响 Python 3.12 下载）

---

## 步骤 0 · 开一个新的 PowerShell 窗口

**必须新开**：make 是刚装的，旧窗口的 PATH 里没有它。

```powershell
make --version          # 应输出 GNU Make 4.4.1，如果报错说明窗口没刷新
cd D:\self\deer-flow
```

---

## 步骤 1 · 生成配置文件

二选一：

```powershell
# 方案 A：非交互，直接复制模板（之后自己编辑）
make config

# 方案 B：交互向导（推荐，会引导选 provider / 搜索工具 / 沙箱模式）
make setup
```

两种都会生成：
- `config.yaml`（主配置，gitignore）
- `.env`（放 API Key）
- `frontend\.env`（路线 C 用不到，无害）

> 如果先跑了 A 又想要 B，向导会问 "Do you want to reconfigure?"，答 y 即可。

---

## 步骤 2 · 装后端依赖

```powershell
cd D:\self\deer-flow\backend
make install            # 等价于 uv sync --locked
```

⚠️ **这一步会先下载 Python 3.12**（走 GitHub，约 90 KB/s，预计 **5~10 分钟**），之后装依赖包走 PyPI 很快。

**想跳过 Python 下载**（本机已有 uv 管理的 3.13.13，且 `requires-python >= 3.12` 满足）：
```powershell
uv python pin 3.13      # 会在 .python-version 留一行改动
make install
```

装终端 UI（可选，不装则 `deerflow` 降级为无头模式）：
```powershell
uv pip install textual
```

---

## 步骤 3 · 填模型配置

编辑 `D:\self\deer-flow\config.yaml`，找到 `models:` 段，填一个模型。
实际 API Key 写到 `D:\self\deer-flow\.env`，config 里只用 `$变量名` 引用。

### DeepSeek（仓库原生支持）
```yaml
models:
  - name: deepseek-chat
    display_name: DeepSeek Chat
    use: langchain_deepseek:ChatDeepSeek
    model: deepseek-chat
    api_key: $DEEPSEEK_API_KEY
```
`.env`：
```
DEEPSEEK_API_KEY=sk-你的key
```

### OpenAI
```yaml
models:
  - name: gpt-4o
    display_name: GPT-4o
    use: langchain_openai:ChatOpenAI
    model: gpt-4o
    api_key: $OPENAI_API_KEY
    supports_vision: true
```

### 通义千问（DashScope 的 OpenAI 兼容模式）
```yaml
models:
  - name: qwen-plus
    display_name: Qwen Plus
    use: langchain_openai:ChatOpenAI
    model: qwen-plus
    api_key: $DASHSCOPE_API_KEY
    base_url: https://dashscope.aliyuncs.com/compatible-mode/v1
```

### Anthropic Claude
```yaml
models:
  - name: claude
    display_name: Claude
    use: langchain_anthropic:ChatAnthropic
    model: <你账号可用的模型名>
    api_key: $ANTHROPIC_API_KEY
```

### 本地 Ollama
```yaml
models:
  - name: qwen3
    display_name: Qwen3 (Ollama)
    use: langchain_ollama:ChatOllama
    model: qwen3
    base_url: http://localhost:11434
```
（需要额外装：`uv pip install langchain-ollama`）

> **model 字段必须填你账号实际可用的模型名**，各家长得不一样，别照抄。

---

## 步骤 4 · 打开沙箱的 bash 执行（重要）

默认是本地沙箱，但宿主 bash 是**关闭**的 —— 不打开的话 agent 只能读写文件，不能跑命令/代码。

编辑 `config.yaml`：
```yaml
sandbox:
  use: deerflow.sandbox.local:LocalSandboxProvider
  allow_host_bash: true      # ← 从 false 改成 true
```

⚠️ **安全提醒**：官方注释明确写了 `LocalSandboxProvider` **不是安全隔离边界**，开启后 agent 执行的命令**直接在这台 VM 上跑，没有容器隔离**。仅供可信、单用户的本地学习环境使用。

---

## 步骤 5 · 验证并启动

```powershell
# 回到仓库根目录做体检
cd D:\self\deer-flow
make doctor                     # 检查配置与依赖（nginx 那条可忽略）

# 启动（在 backend 目录）
cd backend
uv run deerflow --print "你好，你能做什么"     # 无头冒烟测试
uv run deerflow                               # 终端工作台（TUI，需要 textual）
```

---

## 常用排错命令

```powershell
make check                      # 依赖体检（nginx 会 FAIL，路线 C 可忽略）
make doctor                     # 配置体检
make config-upgrade             # 配置模板有新增字段时合并进 config.yaml
cd backend; uv run deerflow --help    # 看 TUI 支持的参数
```

TUI 常用参数：
```
deerflow --continue             # 恢复上一次会话
deerflow --resume <THREAD_ID>   # 恢复指定会话
deerflow --print "<文本>"       # 无头模式，结果打到 stdout
deerflow --json "<文本>"        # 无头模式，输出按行分隔的 StreamEvent
```

---

## 不需要装的东西（避免走弯路）

| 项 | 结论 |
|---|---|
| **Docker / Docker Desktop** | ❌ 不需要。默认沙箱就是本地模式 |
| **WSL** | ❌ 不需要（路线 C 用不上） |
| **nginx** | ❌ 不需要。它只服务"本地全栈 Web 模式"（`make dev`），Windows 上跑不了 |
| **前端 / Node / pnpm** | ❌ 路线 C 用不到（已装但不影响） |
| **Python 3.12** | ❌ 不用手动装，uv 自动下载；或用本机 3.13 |
| **make** | ✅ 已装好（`ezwinports.make 4.4.1`） |
