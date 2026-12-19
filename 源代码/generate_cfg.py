"""M2 入口：Excel → eNSP 可导入的 cfg 文件。

用法：
    python generate_cfg.py <excel> [--out output]

流程：
    1. 读取 Excel（M1）
    2. 校验（M1）
    3. 按依赖顺序生成（M2）
    4. 写出 cfg + txt
    5. 打印汇总
"""

from __future__ import annotations

import sys
from pathlib import Path

# 让脚本能直接运行
ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))

from core.excel_reader import read_excel
from core.validator import validate
from generators.registry import generate_all, write_outputs


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out_dir = "output"

    for i, a in enumerate(sys.argv[1:]):
        if a == "--out" and i + 2 <= len(sys.argv[1:]):
            out_dir = sys.argv[i + 2]

    if not args:
        print("用法: python generate_cfg.py <excel文件> [--out 输出目录]")
        print("示例: python generate_cfg.py cases/示例方案/测试数据.xlsx")
        return 1

    excel_path = args[0]

    print("=" * 60)
    print(f"  M2 配置生成：{excel_path}")
    print("=" * 60)
    print()

    # ---------- 1. 读取 ----------
    print("【1/4】读取 Excel")
    model = read_excel(excel_path)
    print(f"  设备 {len(model.devices)} 台")
    print(f"  接口 {len(model.interfaces)} 个")
    print()

    # ---------- 2. 校验 ----------
    print("【2/4】校验")
    validate(model)
    if model.errors:
        print(f"  发现 {len(model.errors)} 个错误：")
        for e in model.errors:
            print(f"  {e}")
        print()
        print("  校验未通过，终止生成。")
        return 1
    print("  ✓ 校验通过")
    print()

    # ---------- 3. 生成 ----------
    print("【3/4】生成配置（按依赖顺序）")

    def progress(msg: str):
        print(f"  {msg}")

    results = generate_all(model, str(ROOT), progress=progress)
    print()

    # ---------- 4. 写出 ----------
    print("【4/4】写出文件")
    written = write_outputs(results, out_dir,
                            progress=progress,
                            plan_name=Path(excel_path).stem)
    print()

    # ---------- 汇总 ----------
    print("=" * 60)
    print("  生成完成")
    print("=" * 60)
    print()
    _plan = Path(excel_path).stem
    print(f"  输出目录：{Path(out_dir).resolve()}")
    print(f"     cfg/{_plan}/  {len(written)} 个文件（导入 eNSP 用）")
    print(f"     txt/{_plan}/  {len(written)} 个文件（串口下发用）")
    print(f"     cfg/{_plan}/manifest.txt  清单")
    print()

    warn_count = sum(len(r.warnings) for r in results)
    if warn_count:
        print(f"  ⚠ 共 {warn_count} 条警告，详见 manifest.txt")
    else:
        print("  ✓ 无警告")

    return 0


if __name__ == "__main__":
    sys.exit(main())
