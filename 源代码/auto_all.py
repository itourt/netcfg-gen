"""一站式自动配置入口。

功能分级（重要）
====================
**核心流程（必做）**：
    Excel → 校验 → cfg → txt
    这三步是程序的主体价值，缺了它程序没有意义。

**可选功能（用户自己决定用不用）**：
    --topo        在已有 .topo 上改 PC/服务器 IP
    --make-topo   从零生成新的 .topo 拓扑图（M4）

可选项不影响核心流程：
    - 不带可选项时，完全不 import topo_generator / topo_layout（懒加载）
    - 可选项失败不影响已经生成的 cfg / txt
    - 删除 topo_generator 和 topo_layout 目录，核心流程照常运行

用法：
    # 只生成（不碰拓扑文件）
    python auto_all.py 你的表.xlsx --topo 拓扑.topo --gen-only

    # 生成 cfg + 修改拓扑（PC/服务器 IP）
    python auto_all.py 你的表.xlsx --topo 拓扑.topo

    # 生成 + 改拓扑 + 输出到指定目录
    python auto_all.py 你的表.xlsx --topo 拓扑.topo --out output --topo-out 新拓扑.topo

流程：
    1. 读 Excel
    2. 校验
    3. 生成 9 台网络设备的 cfg
    4. 修改 .topo 里 PC/服务器 的 IP（需要 --topo）
    5. 生成全新 .topo 拓扑图（--make-topo，M4）
    6. 输出清单和后续步骤

两个拓扑相关的选项区别（都是可选的）：
    --topo       在「已有的 .topo」上改 PC/服务器 IP（保留你手工摆的布局）
    --make-topo  从零生成一个全新的 .topo（自动布局 + 分区 + 注释）

    不需要拓扑文件？两个都不加即可，配置文件照样能用。

不做的事（需要人工）：
    - 打开 eNSP
    - 点击「启动」按钮
    - 勾选服务器的 HTTP/FTP 服务
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))

from core.excel_reader import read_excel
from core.topo_editor import TopoEditor
from core.validator import validate
from generators.registry import generate_all, write_outputs


def main():
    ap = argparse.ArgumentParser(description="Excel → cfg + 拓扑 IP 配置")
    ap.add_argument("excel", help="Excel 配置文件")
    ap.add_argument("--topo", help=".topo 拓扑文件（用于写 PC/服务器 IP）")
    ap.add_argument("--out", default="output", help="cfg 输出目录（默认 output）")
    ap.add_argument("--topo-out", help="修改后的拓扑另存路径（默认覆盖原文件）")
    ap.add_argument("--gen-only", action="store_true", help="只生成 cfg，不改拓扑")
    ap.add_argument("--make-topo", metavar="路径",
                    help="【可选】从零生成 .topo 拓扑图"
                         "（如 output/topo/网络拓扑/网络拓扑.topo）。不需要拓扑就不用加这个参数")
    ap.add_argument("--push", action="store_true",
                    help="【可选】生成完配置后，通过串口自动下发到 eNSP 设备")
    args = ap.parse_args()

    print("=" * 64)
    print("  一站式自动配置")
    print("=" * 64)
    print()

    # ---------- 1. 读取 ----------
    print("【1/6】读取 Excel")
    model = read_excel(args.excel)
    print(f"  设备 {len(model.devices)} 台")
    print(f"  接口 {len(model.interfaces)} 个")
    print(f"  PC/服务器 {len(model.terminals)} 台")
    print(f"  NAT 规则 {len(model.nats)} 条")
    print()

    # ---------- 2. 校验 ----------
    print("【2/6】校验")
    validate(model)
    if model.errors:
        print(f"  发现 {len(model.errors)} 个错误：")
        for e in model.errors:
            print(f"  {e}")
        print()
        print("  校验未通过，终止。")
        return 1
    print("  ✓ 校验通过")
    print()

    # ---------- 3. 生成 cfg ----------
    print("【3/6】生成网络设备配置（按依赖顺序）")
    results = generate_all(model, str(ROOT),
                           progress=lambda m: print(f"  {m}"))
    print()

    # ---------- 4. 写 cfg ----------
    print("【4/6】写出 cfg 和 txt")
    plan_name = Path(args.excel).stem if args.excel else ""
    written = write_outputs(results, args.out, plan_name=plan_name,
                            progress=lambda m: print(f"  {m}"))
    print()

    # ---------- 5. 修改拓扑 ----------
    topo_report = None
    if args.topo and not args.gen_only:
        print("【5/6】配置 PC / 服务器 IP（写入 .topo）")
        topo_path = Path(args.topo)
        if not topo_path.exists():
            print(f"  ⚠ 拓扑文件不存在：{topo_path}")
            print("  跳过拓扑修改。")
        else:
            topo_report = configure_topo(model, topo_path, args.topo_out)
    else:
        print("【5/6】跳过拓扑 IP 修改（未指定 --topo 或用了 --gen-only）")

    # ---------- 6. 生成拓扑图（M4）----------
    topo_gen_path = None
    topo_gen_warns = []
    if args.make_topo:
        print()
        print("【6/6】生成拓扑图（M4：自动布局 + 分区 + 注释）")
        try:
            from topo_generator import generate_topo
            # 拓扑也放「同名文件夹」里
            _tp = Path(args.make_topo)
            # 已在同名文件夹里（parent.name == stem）就不嵌套
            if _tp.suffix.lower() == ".topo" and _tp.parent.name != _tp.stem:
                _tp = _tp.parent / _tp.stem / _tp.name
            topo_gen_path, plan, topo_gen_warns = generate_topo(
                model, str(_tp)
            )
            print(f"  ✓ 已生成：{topo_gen_path}")
            # 连线数按「无向去重」统计（两端各声明一次，只算一条）
            link_keys = set()
            for itf in model.interfaces:
                if itf.peer_device and itf.peer_interface:
                    link_keys.add(tuple(sorted([
                        f"{itf.device}:{itf.name}",
                        f"{itf.peer_device}:{itf.peer_interface}",
                    ])))
            print(f"    设备 {len(plan.layout.nodes)} 台 / "
                  f"连线 {len(link_keys)} 条 / "
                  f"分区 {len(plan.areas)} 个 / 注释 {len(plan.tips)} 条")
            # 布局层次概览
            tiers = plan.layout.tiers
            tier_desc = " → ".join(
                f"T{t}({len(tiers[t])})" for t in sorted(tiers)
            )
            print(f"    分层：{tier_desc}")
        except Exception as e:
            print(f"  ⚠ 拓扑生成失败：{e}")
            print("     （这只是可选功能失败，cfg 和 txt 已经生成好了，")
            print("       可以直接导入 eNSP 使用，不影响正常配置）")
            topo_gen_warns.append(str(e))
    else:
        print()
        print("【6/6】跳过拓扑图生成（未指定 --make-topo）")

    # ---------- 可选：串口下发 ----------
    push_rc = 0
    if args.push:
        print()
        print("【7/7】串口下发（M5，可选）")
        try:
            from pusher.pusher import push_all

            txt_dir = Path(args.out) / "txt" / (Path(args.excel).stem if args.excel else "")
            push_report = push_all(model, txt_dir,
                                   log=lambda m: print(m, flush=True))
            print()
            for r in push_report.results:
                mark = "✓" if r.ok else "✗"
                if r.ok:
                    print(f"  {mark} {r.device:8s} 成功（{r.sent}/{r.total} 条）")
                else:
                    print(f"  {mark} {r.device:8s} 失败：{r.error}")
            for name, reason in push_report.skipped:
                print(f"  - {name:8s} 跳过：{reason}")
            print()
            print(f"  串口下发：成功 {push_report.n_ok} 台，"
                  f"失败 {push_report.n_fail} 台")
            if not push_report.all_ok:
                push_rc = 1
        except Exception as exc:      # noqa: BLE001
            print(f"  ⚠ 串口下发失败：{exc}")
            print("    （这只是可选功能失败，cfg 和 txt 已经生成好了，")
            print("      可以右键导入 eNSP 使用，不影响正常配置）")
    else:
        print()
        print("【7/7】跳过串口下发（未指定 --push）")

    # ---------- 汇总 ----------
    print()
    print("=" * 64)
    print("  完成")
    print("=" * 64)
    print()
    _plan = Path(args.excel).stem if args.excel else ""
    print(f"  cfg 输出：{Path(args.out).resolve()}")
    print(f"     cfg/{_plan}/  {len(written)} 个")
    print(f"     txt/{_plan}/  {len(written)} 个")
    if topo_report:
        print(f"  拓扑文件（已改 IP）：{topo_report}")
    if topo_gen_path:
        print(f"  拓扑图（新生成）：  {topo_gen_path}")

    # 警告
    warns = [(r.device, w) for r in results for w in r.warnings]
    warns += [("拓扑", w) for w in topo_gen_warns]
    if warns:
        print()
        print(f"  ⚠ {len(warns)} 条警告：")
        for dev, w in warns:
            print(f"     {dev}: {w}")

    # 后续步骤
    print()
    print("-" * 64)
    print("  接下来你需要手动做（约 1 分钟）")
    print("-" * 64)
    print()
    print("  1. 双击打开拓扑文件")
    print("  2. 全选设备 → 右键 → 启动")
    print("  3. 等 60-120 秒（防火墙最慢）")
    print("  4. 双击服务器（WEB / FTP）→ 勾选 HTTP / FTP 服务")
    print()
    print("  然后逐台导入配置：")
    _pn = Path(args.excel).stem if args.excel else ""
    print(f"     右键 ACC1   → 导入设备配置 → {args.out}/cfg/{_pn}/01_ACC1.cfg")
    print(f"     右键 CORE1  → 导入设备配置 → {args.out}/cfg/{_pn}/05_CORE1.cfg")
    print("     ……（按文件编号顺序）")
    print()

    return push_rc


def configure_topo(model, topo_path: Path, topo_out: str = None) -> str:
    """把 Excel 里的 PC/服务器 IP 写入 .topo"""
    ed = TopoEditor(str(topo_path)).load()

    changed = []
    skipped = []
    missing = []

    for t in model.terminals:
        if not t.device or not t.ip:
            continue

        dev = ed.devices.get(t.device)
        if dev is None:
            missing.append(t.device)
            continue

        mask = t.mask or "255.255.255.0"
        gw = t.gateway or "0.0.0.0"

        try:
            if dev.model == "PC":
                ok = ed.set_pc_ip(t.device, t.ip, mask, gw)
            elif dev.model == "Server":
                ok = ed.set_server_ip(t.device, t.ip, mask, gw)
            else:
                skipped.append(f"{t.device}（{dev.model} 不是 PC/服务器）")
                continue

            if ok:
                changed.append(f"{t.device} → {t.ip}")
            else:
                skipped.append(f"{t.device}（IP 未变化）")
        except Exception as e:
            skipped.append(f"{t.device}（{e}）")

    if not changed:
        print("  ✓ 没有需要修改的设备")
        return str(topo_path)

    # 保存
    target = topo_out or str(topo_path)
    if topo_out:
        # 另存时把 UUID 目录一起复制（否则新 .topo 找不到设备镜像）
        src_dir = topo_path.parent
        dst = Path(topo_out)
        if dst.parent != src_dir and not dst.parent.exists():
            print(f"  ⚠ 目标目录不存在：{dst.parent}")
            print(f"  改为覆盖原文件：{topo_path}")
            target = str(topo_path)

    ed.save(target)

    for c in changed:
        print(f"  ✓ {c}")
    for s in skipped:
        print(f"  - 跳过 {s}")
    for m in missing:
        print(f"  ⚠ Excel 里的 {m} 在拓扑中不存在")

    return target


if __name__ == "__main__":
    sys.exit(main())
