#!/usr/bin/env python3
"""
需求二 · 边界检查脚本：框架层不能 import 应用层
===============================================================================

【这是什么】

    一个独立脚本。它扫描框架层里的【每一个】Python 文件，
    只要发现任何一处 import 了应用层，就报错。


【为什么要它】

    需求一只是让目录"看起来"分层了 —— 但目录本身拦不住任何人。
    半年后有人图省事写一行 from app.xxx import ...，没人会发现。

    而这一行的后果是：
        框架层就不能独立发布了 —— 它绑死在了这个具体产品上。

    所以这条边界必须由【脚本】强制，而不是靠自觉。


【怎么跑】

    在 backend/ 目录下：

        uv run python tests/check_harness_boundary.py

    退出码：
        0  = 通过（没有违规）
        1  = 发现违规（下面会逐条列出）
        2  = 脚本自己有问题（比如一个文件都没扫到）


【需求二的 8 条细节，分别在哪实现】

    +----+---------------------------------------+---------------------------------+
    | #  | 细节                                  | 在哪                            |
    +----+---------------------------------------+---------------------------------+
    | 1  | 用语法树解析，不用正则                | collect_imports() 里的 ast.parse |
    | 2  | 遍历框架层下所有 Python 文件          | collect_violations() 里的 rglob  |
    | 3  | 覆盖函数体内的延迟导入                | collect_imports() 里的 ast.walk  |
    | 4  | 读文件时显式指定 UTF-8                | collect_imports() 第一行         |
    | 5  | 语法错误的文件跳过                    | collect_imports() 的 except      |
    | 6  | 收集全部违规再报错                    | collect_violations() 只收集不中断|
    | 7  | 报错带文件路径 + 行号 + 模块名        | main() 里的输出格式              |
    | 8  | 相对导入要跳过                        | collect_imports() 的 if node.module |
    +----+---------------------------------------+---------------------------------+


【它要长期存在】

    后面每一条需求做完，都要回头确认它还是通过的。
    它是整个项目里【唯一一个从第一条活到最后一条】的东西。
"""

# =============================================================================
#  标准库
# =============================================================================
#
# 注意：这里只用了 Python 自带的库，没有任何第三方依赖。
# 为什么：这个脚本要能在"项目还没装任何东西"的时候也跑得起来。
import ast  # 细节 1 的主角：把源码解析成"语法树"
import sys  # 用来设置退出码、调整输出编码
from pathlib import Path
from typing import NamedTuple

# =============================================================================
#  一、配置：扫哪里、禁止什么
# =============================================================================

# __file__ 是这个脚本自己的路径。一层层往上找：
#
#     __file__        ->  backend/tests/check_harness_boundary.py
#     .resolve()      ->  变成绝对路径（避免受"从哪个目录运行"的影响）
#     .parent         ->  backend/tests
#     .parent.parent  ->  backend                        <-- 这就是 backend 根
#
# ⭐ 用 __file__ 而不是"当前工作目录"，是因为这个脚本将来可能被
#    Makefile、CI、别的脚本从各种地方调用。基于 __file__ 算路径，
#    不管从哪调用都能找对位置。
BACKEND_ROOT = Path(__file__).resolve().parent.parent

# 框架层的位置：backend/packages/harness
#
# ⚠️ 这里扫的是 packages/harness 【整个目录】，不是只扫它下面的 deerflow 包。
#    为什么：需求一说 packages/ 的语义是"要独立发布的东西"——
#    整个 harness 目录都属于框架层，将来在它外面加的文件也该受这条约束。
HARNESS_ROOT = BACKEND_ROOT / "packages" / "harness"

# 被禁止导入的顶层模块名。
#
# 应用层的 import 前缀是 app（见需求一"两层的 import 前缀不同"）。
# 用元组而不是字符串，是为了将来要禁别的层时，加一项就行。
BANNED_MODULES = ("app",)


# =============================================================================
#  二、一条违规长什么样
# =============================================================================
class Violation(NamedTuple):
    """一条违规记录。

    用 NamedTuple 而不是普通元组，是为了让读取的地方能写 v.file，
    而不是 v[0]、v[1]、v[2]。

    ⭐ 三个月后回来看这段代码时，你会感谢现在的自己。
       （v[1] 到底是行号还是模块名？没人记得住。）
    """

    file: Path  # 哪个文件（相对 backend/ 的路径，方便阅读）
    line: int  # 第几行
    module: str  # 被导入的模块名


# =============================================================================
#  三、第一层：把一个文件里所有的 import 找出来
# =============================================================================
def collect_imports(filepath: Path) -> list[tuple[int, str]]:
    """读出 filepath 里所有的 import 语句，返回 [(行号, 模块名), ...]。

    ⚠️ 这个函数【不判断】对错 —— 它只负责"如实报告看到了什么"。
       判断留给下一层（is_banned）。

    ⭐ 为什么要把"找"和"判断"拆成两层：
       各自都很简单，各自都能单独验证。
       如果揉在一起，将来想改判断规则时，就得连解析逻辑一起动。
    """

    # ---- 细节 4：读文件时显式指定 UTF-8 ---------------------------------
    #
    # 为什么不写 encoding 会出问题：
    #   Python 读文本文件时，默认用"操作系统的默认编码"。
    #   在中文 Windows 上那是 GBK —— 文件里只要有 GBK 编不了的字符就崩。
    #   而我们的源码里【全是中文注释】，所以这一条是必须的。
    #
    # ⭐ 这个要求贯穿整个项目：凡是读写文本文件，都显式写 encoding="utf-8"。
    source = filepath.read_text(encoding="utf-8")

    # ---- 细节 1：用语法树解析，不用正则 ---------------------------------
    #
    # 为什么不能用正则去搜 "import app" 这类字符串？
    #
    #   因为正则会【被骗】。下面这些都不是真的 import，但正则分不出来：
    #
    #       # 注释里写一句 from app import x
    #       msg = "from app import x"          <-- 字符串里
    #       """文档里提一句 import app"""       <-- 文档字符串里
    #
    #   反过来，正则还会【漏】掉跨行的写法：
    #
    #       from app.gateway import (
    #           something,
    #       )
    #
    # 而 ast 是把源码解析成【真正的语法结构】——
    # 注释和字符串在树里根本不是 import 节点，所以骗不过去；
    # 跨行写法也照样是完整的一个节点，漏不掉。
    try:
        tree = ast.parse(source, filename=str(filepath))
    except SyntaxError:
        # ---- 细节 5：语法错误的文件跳过，不报这个脚本的错 ---------------
        #
        # 为什么不报错：
        #   语法错误该由语法检查工具（ruff、编辑器）去报，
        #   不该让"边界检查"这个职责去管。
        #   职责混在一起，将来出问题时就分不清是谁的错。
        #
        # 另外还有一个现实原因：
        #   如果语法错误也在这里报，那么一个还没写完的文件
        #   会让【整个边界检查】失败 —— 那这个脚本就太吵了，
        #   大家会开始忽略它的输出。
        return []

    results: list[tuple[int, str]] = []

    # ---- 细节 3：ast.walk 会遍历【整棵】语法树 --------------------------
    #
    # ⭐ 这一条最容易漏，也是这个脚本"有没有牙齿"的关键。
    #
    #   有人以为"我用延迟导入（写在函数体里面）就不算耦合"：
    #
    #       def do_something():
    #           from app.gateway import service     # 藏在函数里
    #           return service.run()
    #
    #   ast.walk 是【深度遍历】：函数体、类体、条件分支、
    #   甚至 try/except 里面的 import —— 全都会走到。
    #   所以这种"藏起来"的写法照样会被抓出来。
    #
    #   ⚠️ 如果这里换成 tree.body 只遍历顶层，
    #      上面那种写法就完全检查不出来了。
    for node in ast.walk(tree):
        # ---- 形式一：import a  /  import a.b  /  import a, b, c --------
        #
        # 注意最后那种：一条语句可以导好几个模块，
        # 所以 node.names 是个列表，要循环。
        if isinstance(node, ast.Import):
            for alias in node.names:
                results.append((node.lineno, alias.name))

        # ---- 形式二：from a.b import c ---------------------------------
        elif isinstance(node, ast.ImportFrom):
            # ---- 细节 8：相对导入要跳过 ---------------------------------
            #
            # 相对导入长这样：
            #       from . import x
            #       from ..models import y
            #
            # 它们的 node.module 是 None（因为压根没写模块路径）。
            # 相对导入是在【自己这一层内部】转，不可能是跨层导入，所以跳过。
            #
            # ⚠️ 如果不判断就直接取 node.module，会拿到 None，
            #    后面 startswith 的时候会直接崩掉（TypeError）。
            if node.module:
                results.append((node.lineno, node.module))

    return results


# =============================================================================
#  四、第二层：判断一个模块名是不是"被禁止的"
# =============================================================================
def is_banned(module: str) -> bool:
    """module 是不是导入了被禁止的层？

    ⚠️ 这里有个容易写错的地方，值得单独说：

        我们要禁的是 app 这个包，
        但【不能】把 appendix、app_config 这种也一起禁掉。

    所以判断条件必须是二选一：

        module == "app"            <-- 正好就是它（import app / from app import x）
        module.startswith("app.")  <-- 是它的子模块（app.gateway、app.gateway.routers）

    如果偷懒写成 module.startswith("app")，那么一个叫 app_config 的包
    也会被误判 —— 那种"假警报"会让人开始不信任这个脚本。
    """
    return any(module == banned or module.startswith(banned + ".") for banned in BANNED_MODULES)


# =============================================================================
#  五、第三层：扫描全部文件，把所有违规收集起来
# =============================================================================
def collect_violations() -> tuple[list[Violation], int]:
    """扫描整个框架层，返回 (违规列表, 扫了多少个文件)。

    ⭐ 为什么要返回"扫了多少个文件"：

       因为"脚本没报错"其实有两种可能 ——

           1. 代码是对的                              [好]
           2. 脚本根本没在工作（路径写错，扫了个空目录） [坏]

       把这个数字打印出来，第 2 种情况当场就露馅了。
       否则你会以为"检查通过了"，实际上什么都没检查。
    """
    violations: list[Violation] = []
    scanned = 0

    # ---- 细节 2：遍历框架层下所有 Python 文件，全量扫描 -----------------
    #
    # rglob = "递归地找"，它会钻进每一层子目录。
    # sorted 只是为了让输出顺序稳定（不然每次跑的顺序可能不一样，看着乱）。
    #
    # ⚠️ 这里【不跳过任何目录】，也【不设例外文件名单】。
    #
    #    需求二特意要求"全量扫描，不设例外名单"——
    #    因为一旦有了例外名单，早晚有人把自己的文件加进去，
    #    这条边界就形同虚设了。
    #
    #    （顺带说明：__pycache__ 里只有 .pyc，.ruff_cache 里根本没有 .py，
    #      所以 rglob("*.py") 本来就扫不到它们，不需要额外判断。）
    for py_file in sorted(HARNESS_ROOT.rglob("*.py")):
        scanned += 1

        for lineno, module in collect_imports(py_file):
            if is_banned(module):
                # ---- 细节 6：只收集，不中断 -----------------------------
                #
                # 如果发现第一处违规就 return，有十处违规你就要：
                #     跑一次 -> 修一处 -> 再跑 -> 再修一处 ... 跑十次
                #
                # 全部收集起来一次报完，修一遍就够了。
                violations.append(
                    Violation(
                        # relative_to 是为了输出好看：
                        #   packages/harness/deerflow/config.py
                        # 而不是一长串绝对路径。
                        file=py_file.relative_to(BACKEND_ROOT),
                        line=lineno,
                        module=module,
                    )
                )

    return violations, scanned


# =============================================================================
#  六、输出与退出码
# =============================================================================
def main() -> int:
    # ---- 先把标准输出切成 UTF-8 ----------------------------------------
    #
    # ⭐ 这一段是为了 Windows，不解会踩坑。
    #
    #   中文 Windows 的控制台默认用 GBK 编码。
    #   这个脚本要打印中文和 ✅ ❌ 这类符号 —— GBK 编不了它们，
    #   于是脚本会在【打印的时候】崩掉，而不是在检查的时候。
    #
    #   那种报错非常迷惑人："我明明检查通过了，怎么报错了？"
    #
    #   reconfigure 是 Python 3.7+ 提供的，把标准输出换成 UTF-8 就没事了。
    #   errors="replace" 是兜底：万一还有编不了的字符，用问号代替，别崩。
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    print("=" * 72)
    print("需求二 · 边界检查：框架层不能 import 应用层")
    print("=" * 72)
    print(f"  框架层目录：{HARNESS_ROOT.relative_to(BACKEND_ROOT)}")
    print(f"  禁止导入  ：{'、'.join(BANNED_MODULES)} 及其子模块")
    print()

    # ---- 先确认目录存在 -------------------------------------------------
    #
    # 不加这一段的话，目录不存在时 rglob 会安静地返回空，
    # 然后脚本会打印"通过"—— 那是最坏的情况：假绿灯。
    if not HARNESS_ROOT.is_dir():
        print(f"❌ 框架层目录不存在：{HARNESS_ROOT}")
        print("   检查一下需求一的目录结构是不是建对了。")
        return 2

    violations, scanned = collect_violations()

    # ---- 扫了 0 个文件 = 脚本坏了，不是检查通过 -------------------------
    if scanned == 0:
        print("⚠️  一个 Python 文件都没扫到 —— 路径大概率写错了。")
        print("   注意：这种情况【不能】算通过，否则这个脚本就是个摆设。")
        return 2

    print(f"  实际扫描：{scanned} 个 Python 文件")
    print()

    # ---- 情况一：通过 ---------------------------------------------------
    if not violations:
        print("✅ 通过：框架层没有 import 应用层。")
        return 0

    # ---- 情况二：有违规，一次全报出来 -----------------------------------
    #
    # ---- 细节 7：报错带文件路径 + 行号 + 被导入的模块 -------------------
    #
    # 这三种信息缺一不可：
    #     文件路径 -> 知道去哪个文件改
    #     行号     -> 知道改哪一行
    #     模块名   -> 知道是哪个 import 犯了规
    #
    # ⭐ 报错信息的目标是"让人不用再去翻代码就能动手改"。
    print(f"❌ 发现 {len(violations)} 处违规：")
    print()
    for v in violations:
        print(f"    {v.file}:{v.line}  ->  imports {v.module}")
    print()
    print("-" * 72)
    print("为什么这是错的：")
    print("    应用层可以 import 框架层，但反过来不行。")
    print("    一旦框架层 import 了应用层，框架层就不能独立发布了 ——")
    print("    它绑死在了这个具体产品上。")
    print()
    print("怎么修：")
    print("    把那个 import 去掉，改成由【应用层】把需要的东西传进来。")
    print("    （比如：框架层定义一个接口，应用层实现它，运行时注入。）")
    print("-" * 72)
    return 1


# =============================================================================
#  七、入口
# =============================================================================
if __name__ == "__main__":
    # SystemExit(main()) 会把 main() 的返回值当成【进程退出码】。
    #
    # 这样 Makefile、CI、别的脚本都能靠退出码判断成败，
    # 不需要去解析输出文本 —— 那是很脆的做法。
    #
    # ⭐ 这也呼应需求二的"本需求不做"：现在还不接进命令入口（那是需求三），
    #    但退出码已经准备好了，接的时候只要在 Makefile 里加一行。
    raise SystemExit(main())
