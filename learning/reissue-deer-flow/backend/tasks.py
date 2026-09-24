#!/usr/bin/env python3
"""
需求三 · 后端模块的命令入口
===============================================================================

【这是什么】

    后端自己的命令入口。它【只】管后端这一个模块的事。

    ⭐ 这是需求三说的"两级命令入口"里的【模块级】那一个。


【为什么是 Python，不是 Makefile】

    DeerFlow 用的是 Makefile。但这个项目跑在 Windows 上，而且没装 make。

    ⚠️ 写一个跑不起来的入口，比没有入口更糟 ——
       你会以为是项目坏了，而不是"少装了一个工具"。

    Python 你肯定有，所以用它。

    ⭐ 需求三要的是"一个统一的命令入口"，不是"必须是 Makefile"。
       用什么工具实现是【实现细节】，不是需求。


【怎么跑】

    在 backend/ 目录下：

        python tasks.py             看帮助
        python tasks.py install     安装依赖
        python tasks.py check       跑边界检查
        python tasks.py lint        代码检查
        python tasks.py format      代码格式化

    在仓库根也能用同样的命令（根入口会转发到这里的）。


【退出码】

    0 = 成功；非 0 = 失败（就是最后那条失败命令的退出码）。
    这样以后接进 CI 时，不需要去解析输出文本 —— 那是很脆的做法。
"""

import os
import subprocess
import sys
from pathlib import Path

# =============================================================================
#  一、位置
# =============================================================================

# __file__ 是这个脚本自己 -> backend/tasks.py
# .resolve()  -> 变成绝对路径，不受"从哪个目录运行"影响
# .parent     -> backend/
BACKEND_ROOT = Path(__file__).resolve().parent


# =============================================================================
#  二、命令表
# =============================================================================
#
#  ⭐ 把"有哪些命令"集中写在一张表里，而不是散在一堆 if/else 里。
#
#     好处有两个：
#       · 加一个命令只要加一行
#       · 帮助信息可以照着这张表写，不会出现"帮助里写了、实际没有"
#
#  为什么每个命令对应【一串步骤】而不是一条：
#     因为有些命令将来会需要多步。现在都是一步，
#     但结构先留好，将来改的时候不用重写。
#
#  ⚠️ 每一步用【列表】而不是一个字符串：
#
#       列表：  ["uv", "run", "ruff", "check", "."]
#       字符串："uv run ruff check ."
#
#     列表形式不会被"参数里的空格"坑到，也不依赖系统的命令行解析规则。
#     这是个通用习惯，值得从一开始就用。
TASKS: dict[str, list[list[str]]] = {
    "install": [
        ["uv", "sync"],
    ],
    "check": [
        # 需求二的边界检查脚本 —— 需求二说"还不接进命令入口"，
        # 就是在这里接进来的。
        ["uv", "run", "python", "tests/check_harness_boundary.py"],
    ],
    "lint": [
        ["uv", "run", "ruff", "check", "."],
    ],
    "format": [
        ["uv", "run", "ruff", "format", "."],
    ],
}


# =============================================================================
#  三、帮助信息
# =============================================================================
HELP = """\
后端模块命令
===============================================================================
  python tasks.py install     安装依赖（uv sync）
  python tasks.py check       跑边界检查（框架层不能 import 应用层）
  python tasks.py lint        代码检查（ruff check）
  python tasks.py format      代码格式化（ruff format）

  在仓库根也可以：python tasks.py <同样的命令>
===============================================================================
"""


# =============================================================================
#  四、跑一串步骤
# =============================================================================
def _child_env() -> dict[str, str]:
    """给子进程准备环境变量。

    ⭐ 为什么要专门做这件事（Windows 上的一个坑）：

      中文 Windows 的控制台默认是 GBK 编码。
      子进程如果要打印中文或者 ✅ ❌ 这类符号，
      在 GBK 控制台上会直接崩 —— 而且是在【打印的时候】崩，
      不是在【干活的时候】崩。那种报错非常迷惑人。

      PYTHONUTF8=1       让 Python 全程用 UTF-8
      PYTHONIOENCODING   让标准输入输出也用 UTF-8

    ⭐ DeerFlow 的 Makefile 里每一行都带着这两个变量，就是这个原因。
       这不是"多余的保险"，是真的踩过。
    """
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def run_steps(steps: list[list[str]]) -> int:
    """按顺序跑一串命令。任何一步失败就停下，返回它的退出码。"""
    env = _child_env()

    for cmd in steps:
        # 先把要执行的命令打出来 —— 出问题时你才知道它到底跑了什么
        print(f"  > {' '.join(cmd)}")

        try:
            result = subprocess.run(cmd, cwd=BACKEND_ROOT, env=env)
        except FileNotFoundError:
            # 最常见的情况：uv 没装，或者不在 PATH 里
            print()
            print(f"找不到命令：{cmd[0]}")
            print("  如果这是 uv，装一下：https://docs.astral.sh/uv/")
            return 127

        if result.returncode != 0:
            print()
            print(f"命令失败，退出码 {result.returncode}")
            return result.returncode

    return 0


# =============================================================================
#  五、入口
# =============================================================================
def main() -> int:
    # 让自己的输出也用 UTF-8（同上，是为了 Windows 控制台）
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    # 没给命令，或者明确要帮助
    if len(sys.argv) < 2 or sys.argv[1] in ("help", "-h", "--help"):
        print(HELP)
        return 0

    command = sys.argv[1]

    if command not in TASKS:
        print(f"没有这个命令：{command}")
        print()
        print(HELP)
        return 2

    print(f"[后端] {command}")
    return run_steps(TASKS[command])


if __name__ == "__main__":
    raise SystemExit(main())
