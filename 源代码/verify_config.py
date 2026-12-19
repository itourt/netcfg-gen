"""命令行入口：按 Excel「验证清单」自动验证并出报告（M7）

用法
====
    # 跑全部验证项
    python verify_config.py cases/示例方案/测试数据.xlsx

    # 只跑某几台设备上的验证项
    python verify_config.py 表.xlsx --only CORE1,R1

    # 指定报告放哪（默认 output/<方案名>/）
    python verify_config.py 表.xlsx --out-dir output

前置条件
=======
    1. eNSP 里设备已启动（且配置已经下发好了）
    2. Excel 的「验证清单」Sheet 有内容
    3. 设备清单的「串口号」已填

产出
====
    output/<方案名>/验证清单.md   —— 要验证哪些东西
    output/<方案名>/验证报告.md   —— 跑完的结果

退出码
=====
    0 = 自动验证部分全部通过（可能还有需人工的 PC 项）
    1 = 有失败 / 无法执行
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

from core.excel_reader import read_excel            # noqa: E402
from core.validator import validate                 # noqa: E402
from verifier.report import build_checklist_md, build_report_md  # noqa: E402
from verifier.runner import run_verifies            # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(
        description="按 Excel 验证清单自动验证（M7）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="每一项按「判定规则」判对错，结果写到 output/<方案名>/验证报告.md",
    )
    ap.add_argument("excel", nargs="?", default=None, help="Excel 配置文件路径（--selftest 时可省）")
    ap.add_argument("--only", default=None,
                    help="只跑这些设备上的验证项，逗号分隔，如 CORE1,R1")
    ap.add_argument("--out-dir", default=None,
                    help="输出根目录（默认 output）")
    ap.add_argument("--quiet", action="store_true", help="少打印点过程")
    ap.add_argument("--auto", action="store_true",
                    help="不读 Excel 的验证清单，改按配置自动推（M7.5）")
    ap.add_argument("--selftest", action="store_true",
                    help="负样本自检：证明校验器能抓错（不连设备，离线跑）")
    args = ap.parse_args()

    if args.selftest:
        from verifier.selftest import run as _selftest
        res = _selftest()
        return 0 if all(g for g, _ in res) else 1

    if not args.excel:
        print("✗ 请给 Excel 路径，或用 --selftest 跑离线自检")
        return 1

    excel = Path(args.excel)
    if not excel.exists():
        print(f"✗ 文件不存在：{excel}")
        return 1

    print(f"读取：{excel.name}")
    model = read_excel(str(excel))
    validate(model)
    if model.errors:
        print(f"✗ Excel 校验未通过（{len(model.errors)} 个错误），请先修正：")
        for e in model.errors[:5]:
            print(f"    {e.sheet} 第{e.row}行：{e.message}")
        return 1

    if args.auto:
        from verifier.suggest import suggest_verifies
        suggested = suggest_verifies(model)
        if suggested:
            print(f"自动生成 {len(suggested)} 条验证项（--auto）")
            model.verifies = suggested
        else:
            print("自动建议也没推出东西，回退用 Excel 验证清单")

    if not model.verifies:
        print("✗ Excel「验证清单」Sheet 里没有验证项"
              "（加 --auto 可按配置自动推）")
        return 1

    plan_name = excel.stem
    out_root = Path(args.out_dir) if args.out_dir else _HERE / "output"
    plan_dir = out_root / plan_name
    plan_dir.mkdir(parents=True, exist_ok=True)

    # 先写清单（不管跑没跑，这张表都有用）
    (plan_dir / "验证清单.md").write_text(
        build_checklist_md(model, plan_name), encoding="utf-8")

    verifies = model.verifies
    if args.only:
        only = set(args.only.split(","))
        verifies = [v for v in verifies if v.device in only]
        # 临时替换一下，runner 只读 model.verifies
        model.verifies = verifies

    print(f"\n共 {len(verifies)} 条验证项，开始验证…")
    results = run_verifies(model, progress=(lambda s: None) if args.quiet else print)

    # 证据存档 —— 每条结果一个 txt（原始输出），报告里引用
    ev_dir = plan_dir / "evidence"
    ev_dir.mkdir(exist_ok=True)
    ev_index = []
    for r in results:
        safe_dev = r.device.replace("/", "_").replace("\\", "_")
        ev_name = f"#{r.seq}_{r.name}_{safe_dev}.txt".replace(" ", "_").replace("/", "_")
        ev_path = ev_dir / ev_name
        head = (f"# #{r.seq} {r.name}\n# 设备：{r.device}\n# 命令：{r.command}\n"
                f"# 判定规则：{r.rule}\n# 结果：{r.status}\n# 说明：{r.actual}\n"
                f"{'='*60}\n")
        ev_path.write_text(head + (r.output or ""), encoding="utf-8")
        ev_index.append(f"#{r.seq} → evidence/{ev_name}")

    report_path = plan_dir / "验证报告.md"
    report_path.write_text(build_report_md(results, plan_name), encoding="utf-8")

    # ---- 汇总 ----
    n_pass = sum(1 for r in results if r.status == "pass")
    n_fail = sum(1 for r in results if r.status == "fail")
    n_manual = sum(1 for r in results if r.status == "manual")
    n_err = sum(1 for r in results if r.status == "error")

    print()
    print("=" * 60)
    print("  验证结果")
    print("=" * 60)
    for r in results:
        mark = {"pass": "✓", "fail": "✗", "manual": "·", "error": "!"}.get(r.status, "?")
        print(f"  {mark} #{r.seq} {r.name:14s} {r.device:8s} {r.actual[:50]}")
    print()
    print(f"  通过 {n_pass} 条，失败 {n_fail} 条，需人工 {n_manual} 条，无法执行 {n_err} 条")
    print(f"  报告：{report_path}")
    print(f"  清单：{plan_dir / '验证清单.md'}")
    print(f"  证据：{ev_dir}（{len(ev_index)} 个 txt）")
    print()

    # 退出码（）：0 通过 / 1 有失败 / 2 无法执行（运行错误）
    if n_fail:
        return 1
    if n_err:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
