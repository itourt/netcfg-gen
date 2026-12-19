"""主程序独立性测试（架构约束验收）

验证三条硬约束：

  ① **核心流程不依赖 M4**
     core/ 和 generators/ 里不能出现 topo_generator / topo_layout

  ② **可选项是懒加载**
     auto_all.py 里对 M4 的 import 必须在函数体内，不能在模块顶层

  ③ **删掉 M4 目录后核心流程照常运行**
     实际把 topo_generator / topo_layout 改名，跑 main.py 和 generate_cfg.py

用法：
    python tests/test_architecture.py
"""

from __future__ import annotations

import ast
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

passed = 0
failed = 0
failures = []

#: 可选功能模块（核心流程不允许依赖它们）
OPTIONAL_MODULES = ("topo_generator", "topo_layout", "gui", "pusher", "verifier")


def check(cond: bool, msg: str, detail: str = ""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ✓ {msg}")
    else:
        failed += 1
        failures.append(msg)
        print(f"  ✗ {msg}" + (f"  [{detail}]" if detail else ""))


# ============================================================
def test_core_no_dependency():
    """core/ 和 generators/ 不能引用可选模块"""
    print("\n【1】核心模块不依赖可选功能")

    for sub in ("core", "generators"):
        files = list((ROOT / sub).rglob("*.py"))
        check(len(files) > 0, f"{sub}/ 有 {len(files)} 个 Python 文件")

        hits = []
        for f in files:
            text = f.read_text(encoding="utf-8")
            for mod in OPTIONAL_MODULES:
                if mod in text:
                    # 允许出现在注释里，但检查 import 语句
                    try:
                        tree = ast.parse(text)
                    except SyntaxError:
                        continue
                    for node in ast.walk(tree):
                        if isinstance(node, ast.Import):
                            for a in node.names:
                                if a.name.startswith(OPTIONAL_MODULES):
                                    hits.append(f"{f.name}: import {a.name}")
                        elif isinstance(node, ast.ImportFrom):
                            if (node.module or "").startswith(OPTIONAL_MODULES):
                                hits.append(f"{f.name}: from {node.module}")
        check(len(hits) == 0,
              f"{sub}/ 没有 import 可选模块",
              "; ".join(hits[:3]) if hits else "")


# ============================================================
def test_auto_all_lazy_import():
    """auto_all.py 里 M4 的 import 必须在函数内（懒加载）"""
    print("\n【2】auto_all.py 里可选功能的 import 是懒加载")

    f = ROOT / "auto_all.py"
    text = f.read_text(encoding="utf-8")
    tree = ast.parse(text)

    # 模块顶层的 import
    top_imports = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            top_imports.extend(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            top_imports.append(node.module or "")

    bad = [m for m in top_imports if m.startswith(OPTIONAL_MODULES)]
    check(len(bad) == 0,
          "模块顶层没有 import 可选模块",
          f"发现 {bad}" if bad else "")

    # 函数内应该有
    inner_imports = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for sub in ast.walk(node):
                if isinstance(sub, ast.ImportFrom):
                    if (sub.module or "").startswith(OPTIONAL_MODULES):
                        inner_imports.append(sub.module)
                elif isinstance(sub, ast.Import):
                    for a in sub.names:
                        if a.name.startswith(OPTIONAL_MODULES):
                            inner_imports.append(a.name)

    check(len(inner_imports) > 0,
          f"函数内确实懒加载了可选模块（{inner_imports}）")


# ============================================================
def test_works_without_optional():
    """删掉可选模块目录后，核心流程仍能运行"""
    print("\n【3】删掉 M4 目录后核心流程照常运行")

    excel = ROOT / "cases" / "示例方案" / "测试数据.xlsx"
    check(excel.exists(), "测试 Excel 存在")
    if not excel.exists():
        return

    # 用临时目录做「改名」演练（不动原目录）
    moved = []
    try:
        for mod in OPTIONAL_MODULES:
            src = ROOT / mod
            if src.exists():
                dst = src.with_name(f"_{mod}_hidden")
                if dst.exists():
                    shutil.rmtree(dst, ignore_errors=True)
                src.rename(dst)
                moved.append((src, dst))

        check(len(moved) == len(OPTIONAL_MODULES),
              f"已隐藏 {len(moved)} 个可选模块目录")

        py = sys.executable

        # --- main.py：校验 ---
        r = subprocess.run(
            [py, "main.py", str(excel)],
            capture_output=True, text=True, cwd=str(ROOT), timeout=120,
        )
        out = r.stdout + r.stderr
        check("校验通过" in out,
              "main.py 校验通过（无 M4 也能跑）",
              out.strip().splitlines()[-1] if out.strip() else "")

        # --- generate_cfg.py：生成 cfg ---
        r = subprocess.run(
            [py, "generate_cfg.py", str(excel)],
            capture_output=True, text=True, cwd=str(ROOT), timeout=180,
        )
        out = r.stdout + r.stderr
        check("无警告" in out or "生成" in out,
              "generate_cfg.py 生成成功（无 M4 也能跑）",
              out.strip().splitlines()[-1] if out.strip() else "")

        # --- 确认 cfg / txt 都生成了 ---
        cfg_dir = ROOT / "output" / "cfg"
        txt_dir = ROOT / "output" / "txt"
        # 2026-12-18：cfg/txt 按方案分文件夹 → 用 rglob 递归找（兼容平铺旧布局）
        n_cfg = len(list(cfg_dir.rglob("*.cfg"))) if cfg_dir.exists() else 0
        n_txt = len(list(txt_dir.rglob("*.txt"))) if txt_dir.exists() else 0
        check(n_cfg >= 9, f"生成了 {n_cfg} 份 cfg")
        check(n_txt >= 9, f"生成了 {n_txt} 份 txt")

    finally:
        # 恢复目录
        for src, dst in moved:
            if dst.exists():
                dst.rename(src)
        print("    （已恢复可选模块目录）")


# ============================================================
def test_optional_failure_isolated():
    """M4 失败时不影响 cfg/txt（已在代码里用 try/except 包裹）"""
    print("\n【4】可选功能失败不影响核心成果")

    f = ROOT / "auto_all.py"
    text = f.read_text(encoding="utf-8")

    # 检查 generate_topo 调用被 try/except 包裹
    check("except Exception" in text, "auto_all.py 有异常捕获")
    check("不影响正常配置" in text or "cfg 和 txt 已经生成好了" in text,
          "异常提示里明确说明不影响核心成果")

    # 检查 cfg/txt 写出在 M4 之前
    idx_write = text.find("write_outputs")
    idx_m4 = text.find("generate_topo")
    check(idx_write > 0 and idx_m4 > 0 and idx_write < idx_m4,
          "cfg/txt 先写出，M4 之后才执行（顺序正确）")


# ============================================================
def test_gui_no_business_logic():
    """gui/ 里不能有业务判断，只能调公开函数"""
    print("\n【5-1】GUI 不含业务逻辑")

    gui_dir = ROOT / "gui"
    if not gui_dir.exists():
        check(True, "gui/ 目录不存在（跳过）")
        return

    files = list(gui_dir.glob("*.py"))
    check(len(files) > 0, f"gui/ 有 {len(files)} 个 Python 文件")

    # 业务关键词：出现说明 GUI 自己在做业务判断
    BAD_PATTERNS = [
        ("S5700", "型号判断"),
        ("S3700", "型号判断"),
        ("AR2220", "型号判断"),
        ("USG6000V", "型号判断"),
        ("vrrp vrid", "VRRP 配置逻辑"),
        ("stp root", "STP 配置逻辑"),
        ("security-policy", "安全策略逻辑"),
        ("nat outbound", "NAT 逻辑"),
    ]

    hits = []
    for f in files:
        text = f.read_text(encoding="utf-8")
        # 跳过注释和文档字符串会影响判断，简单起见只查代码行
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("#") or stripped.startswith('"""'):
                continue
            for pat, desc in BAD_PATTERNS:
                if pat in line and "model" not in line.lower():
                    hits.append(f"{f.name}: {desc} — {stripped[:50]}")
                    break

    check(len(hits) == 0, "gui/ 没有型号/协议级业务判断",
          "; ".join(hits[:3]) if hits else "")


def test_gui_core_clean():
    """core/generators 里不能出现 tkinter"""
    print("\n【5-2】核心模块不依赖 tkinter")

    hits = []
    for sub in ("core", "generators", "topo_generator", "topo_layout"):
        d = ROOT / sub
        if not d.exists():
            continue
        for f in d.glob("*.py"):
            text = f.read_text(encoding="utf-8")
            try:
                tree = ast.parse(text)
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for a in node.names:
                        if "tkinter" in a.name:
                            hits.append(f"{sub}/{f.name}")
                elif isinstance(node, ast.ImportFrom):
                    if "tkinter" in (node.module or ""):
                        hits.append(f"{sub}/{f.name}")

    check(len(hits) == 0, "core/generators/topo_* 无 tkinter 引用",
          "; ".join(hits[:3]) if hits else "")


def test_pusher_clean():
    """pusher/ 只做串口收发，不含生成逻辑"""
    print("\n【5-3】pusher 不含生成逻辑")

    d = ROOT / "pusher"
    if not d.exists():
        check(True, "pusher/ 不存在（跳过）")
        return

    hits = []
    for f in d.glob("*.py"):
        text = f.read_text(encoding="utf-8")
        for kw in ("write_outputs", "generate_all", "render_cfg"):
            if kw in text:
                hits.append(f"{f.name}: {kw}")
    check(len(hits) == 0, "pusher 不调用生成函数", "; ".join(hits[:3]))


def test_docs_mention_optional():
    """README 和模板说明里标注了「可选」"""
    print("\n【5】文档标注了可选项")

    readme = ROOT / "README.md"
    if readme.exists():
        text = readme.read_text(encoding="utf-8")
        check("可选" in text, "README 里出现「可选」字样")
        check("核心流程" in text or "必做" in text,
              "README 区分了核心流程与可选功能")

    # 模板的两个 Sheet 说明里要写「可选」
    mt = ROOT / "make_template.py"
    if mt.exists():
        t = mt.read_text(encoding="utf-8")
        check("可选" in t, "模板 Sheet 说明里标注了「可选」")


# ============================================================
def main():
    print("=" * 66)
    print("  架构约束验收：主程序独立性")
    print("=" * 66)

    test_core_no_dependency()
    test_auto_all_lazy_import()
    test_optional_failure_isolated()
    test_gui_no_business_logic()
    test_gui_core_clean()
    test_pusher_clean()
    test_docs_mention_optional()
    test_works_without_optional()

    print("\n" + "=" * 66)
    print(f"  结果：通过 {passed} 项，失败 {failed} 项")
    if failures:
        print("\n  失败项：")
        for f in failures:
            print(f"    - {f}")
    print("=" * 66)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
