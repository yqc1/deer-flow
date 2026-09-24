#!/usr/bin/env python3
"""
需求三 · 仓库根的命令入口
===============================================================================

【这是什么】

    整个产品的命令入口。它自己【不做具体的事】——
    只负责把命令转发给各个模块自己的入口。

    ⭐ 这是需求三说的"两级命令入口"里的【根级】那一个。


【为什么要有两级】

    需求三的原话：
        仓库根一个（编排整个产品）、后端模块一个（只管自己）。

    看这张表就清楚了：

        你想做的事                        该用哪个入口
        ------------------------------    --------------
        装好整个项目的依赖                 根入口
        跑整个项目的所有检查               根入口
        只想单独跑后端的东西               后端入口

    ⚠️ 如果只有一个入口（什么命令都堆在仓库根），
       等需求三十二把前端加进来之后，它就会变成一坨：
       后端的命令、前端的构建、各种检查全挤在一个文件里，
       谁也不敢动它。

    ⭐ 分成两级之后，"加一个模块"只是往下面 MODULES 里加一个名字。


【怎么跑】

    在仓库根目录下：

        python tasks.py             看帮助
        python tasks.py install     装全部模块的依赖
        python tasks.py check       跑全部模块的检查

    也支持只对某一个模块跑：

        python tasks.py check backend
"""

import os
import subprocess
import sys
from pathlib import Path


# =============================================================================
#  一、位置
# =============================================================================
ROOT = Path(__file__).resolve().parent


# =============================================================================
#  二、这个产品由哪些模块组成
# =============================================================================
#
#  ⭐ 这个列表就是"整个产品有哪些部分"的答案。
#
#     现在只有一个。等需求三十二做前端时，加一个 "frontend" 就行 ——
#     根入口不用改一行逻辑，它会自动把命令转发过去。
MODULES = ["backend"]


# =============================================================================
#  三、命令
# =============================================================================
COMMANDS = ["install", "check", "lint", "format"]

HELP = """\
仓库命令（整个产品）
===============================================================================
  python tasks.py install          安装全部模块的依赖
  python tasks.py check            跑全部模块的检查
  python tasks.py lint             全部模块的代码检查
  python tasks.py format           全部模块的代码格式化

  python tasks.py <命令> <模块>     只对某一个模块跑
                                   可用模块：backend

  ⭐ 只关心后端时，也可以直接进 backend/ 用它自己的入口：
         cd backend
         python tasks.py check
===============================================================================
"""


def _child_env() -> dict[str, str]:
    """给子进程准备环境变量。

    详细解释见 backend/tasks.py 里的同名函数。简单说：

      中文 Windows 的控制台是 GBK，不设这两个变量，
      子进程打印中文时会在【打印】那一步崩，而不是在【干活】那一步崩。

    两级的入口都要设 —— 因为根入口会再起一个子进程，
    环境变量不会自动传下去。
    """
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def run_module(module: str, command: str) -> int:
    """把命令转发给某个模块自己的入口。"""
    module_dir = ROOT / module
    entry = module_dir / "tasks.py"

    if not entry.is_file():
        print(f"  ! {module} 还没有自己的命令入口：{entry}")
        return 1

    # ⭐ 用 sys.executable（当前正在跑的这个 Python）去启动模块入口，
    #    而不是写死 "python"。
    #
    #    为什么：你可能是用系统 Python 启动根入口的，
    #    也可能是用别的方式。用 sys.executable 能保证
    #    子进程用的是【同一个】解释器，行为一致。
    cmd = [sys.executable, str(entry), command]
    print(f"  > [{module}] {' '.join(cmd[1:])}")

    try:
        result = subprocess.run(cmd, cwd=module_dir, env=_child_env())
    except FileNotFoundError:
        print(f"  ! 起不了子进程：{sys.executable}")
        return 127

    return result.returncode


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    args = sys.argv[1:]

    if not args or args[0] in ("help", "-h", "--help"):
        print(HELP)
        return 0

    command = args[0]
    if command not in COMMANDS:
        print(f"没有这个命令：{command}")
        print()
        print(HELP)
        return 2

    # 第二个参数是可选的：只对某个模块跑
    if len(args) >= 2:
        target = args[1]
        if target not in MODULES:
            print(f"没有这个模块：{target}（现有：{'、'.join(MODULES)}）")
            return 2
        targets = [target]
    else:
        targets = MODULES

    print(f"== {command} ==")

    failed: list[str] = []
    for module in targets:
        if run_module(module, command) != 0:
            failed.append(module)

    print()
    if failed:
        print(f"失败：{'、'.join(failed)}")
        return 1

    print("全部成功")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
