"""环境诊断脚本

由「诊断环境.bat」调用，检查运行界面所需的一切是否就绪。

用法：
    python check_env.py
"""

from __future__ import annotations

import sys
from pathlib import Path

# Windows 控制台编码修正：优先 UTF-8，失败退回 GBK
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:      # noqa: BLE001
        pass

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

ok_count = 0
fail_count = 0
warn_count = 0


def ok(msg: str) -> None:
    global ok_count
    ok_count += 1
    print(f"  [OK]   {msg}")


def fail(msg: str) -> None:
    global fail_count
    fail_count += 1
    print(f"  [FAIL] {msg}")


def warn(msg: str) -> None:
    global warn_count
    warn_count += 1
    print(f"  [WARN] {msg}")


def main() -> int:
    print("=" * 56)
    print("  Environment Diagnostic")
    print("=" * 56)

    # ---- 1. Python ----
    print("\n[1] Python")
    print(f"       {sys.version.split()[0]}")
    print(f"       {sys.executable}")
    if sys.version_info >= (3, 9):
        ok("版本 >= 3.9")
    else:
        fail(f"版本过低：{sys.version}，需要 3.9+")

    # ---- 2. tkinter ----
    print("\n[2] tkinter")
    try:
        import tkinter
        ok(f"tkinter {tkinter.TkVersion}")
        # 尝试创建窗口（真正的可用性检查）
        try:
            r = tkinter.Tk()
            r.withdraw()
            r.destroy()
            ok("能创建窗口")
        except Exception as exc:      # noqa: BLE001
            fail(f"创建窗口失败：{exc}")
    except ImportError:
        fail("未安装 tkinter（重装 Python 时勾选 tcl/tk）")

    # ---- 3. openpyxl ----
    print("\n[3] openpyxl")
    try:
        import openpyxl
        ok(f"openpyxl {openpyxl.__version__}")
    except ImportError:
        fail(f"未安装，执行：{sys.executable} -m pip install openpyxl")

    # ---- 4. 项目模块 ----
    print("\n[4] 项目模块")
    for mod_name, desc in [
        ("core.models", "数据模型"),
        ("core.excel_reader", "Excel 读取"),
        ("core.validator", "校验"),
        ("generators.registry", "配置生成"),
    ]:
        try:
            __import__(mod_name)
            ok(f"{mod_name}（{desc}）")
        except Exception as exc:      # noqa: BLE001
            fail(f"{mod_name}：{exc}")

    # ---- 5. GUI 模块 ----
    print("\n[5] GUI 模块")
    for mod_name in ["gui.theme", "gui.widgets", "gui.workers", "gui.app"]:
        try:
            __import__(mod_name)
            ok(mod_name)
        except Exception as exc:      # noqa: BLE001
            fail(f"{mod_name}：{exc}")

    # ---- 6. 字体 ----
    print("\n[6] 字体")
    try:
        from tkinter import font as tkfont
        import tkinter
        r = tkinter.Tk()
        r.withdraw()
        fams = {f.lower() for f in tkfont.families(r)}
        for name in ["Segoe UI", "Microsoft YaHei UI", "Consolas"]:
            if name.lower() in fams:
                ok(name)
            else:
                warn(f"{name} 未找到（会用兜底字体）")
        r.destroy()
    except Exception as exc:          # noqa: BLE001
        warn(f"字体检查跳过：{exc}")

    # ---- 7. 测试数据 ----
    print("\n[7] 测试数据")
    excel = HERE / "cases" / "示例方案" / "测试数据.xlsx"
    if excel.exists():
        ok("测试数据.xlsx 存在")
    else:
        warn("测试数据.xlsx 不存在（不影响程序，但无法验证）")

    template = HERE / "templates" / "网络配置模板.xlsx"
    if template.exists():
        ok("模板文件存在")
    else:
        warn("模板文件不存在（点「用模板新建」会自动生成）")

    # ---- 8. 输出目录 ----
    print("\n[8] 输出目录")
    out = HERE / "output"
    out.mkdir(exist_ok=True)
    ok(f"{out}")

    # ---- 汇总 ----
    print("\n" + "=" * 56)
    if fail_count == 0:
        print(f"  结果：全部通过（{ok_count} 项 OK，{warn_count} 项警告）")
        print("  可以直接双击「启动界面.bat」")
    else:
        print(f"  结果：{fail_count} 项失败，需要先修复")
        print(f"  （{ok_count} 项 OK，{warn_count} 项警告）")
    print("=" * 56)

    return 0 if fail_count == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
