"""命令行入口：串口下发配置（M5）

用法
====
    # 下发全部（按配置层级排序）
    python push_config.py cases/示例方案/测试数据.xlsx

    # 只下发某几台
    python push_config.py 表.xlsx --only CORE1,R1

    # 跳过某台
    python push_config.py 表.xlsx --skip ISP

    # 指定 txt 目录（默认 output/txt/<Excel文件名>/）
    python push_config.py 表.xlsx --txt-dir output/txt

    # 先检查不真发（看会发什么）
    python push_config.py 表.xlsx --dry-run

前置条件
=======
    1. eNSP 里设备已启动
    2. Excel 的「串口号」列已填（eNSP 右键设备 → 设置 → 配置 → 串口号）
    3. 已生成 txt（generate_cfg.py 或 auto_all.py）

退出码
=====
    0 = 全部成功
    1 = 有设备失败
"""

from __future__ import annotations

import argparse
import socket
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

from core.excel_reader import read_excel          # noqa: E402
from core.models import has_console               # noqa: E402
from core.validator import validate               # noqa: E402
from pusher.pusher import order_devices, push_all, read_txt_commands  # noqa: E402


def is_port_open(port: int, host: str = "127.0.0.1", timeout: float = 2.0) -> bool:
    """TCP 端口能不能连上（判断设备是否启动）"""
    try:
        s = socket.create_connection((host, port), timeout=timeout)
        s.close()
        return True
    except OSError:
        return False


def preflight(model, txt_dir: Path, check_ports: bool = True) -> bool:
    """下发前置检查

    Args:
        check_ports: 是否检查端口是否在线（dry-run 时为 False）
    """
    print("=" * 60)
    print("  前置检查")
    print("=" * 60)

    ok = True

    # 1) 有控制台的设备是否有串口号
    need = [d for d in model.devices if has_console(d.model)]
    no_port = [d for d in need if not d.com_port]
    if no_port:
        for d in no_port:
            print(f"  ✗ {d.name}（{d.model}）没有填串口号")
            print(f"      eNSP 里右键设备 → 设置 → 配置 → 串口号")
        ok = False
    else:
        print(f"  ✓ {len(need)} 台设备都填了串口号")

    # 2) txt 是否存在
    missing = []
    for d in need:
        f = any(p.stem == d.name or p.stem.endswith("_" + d.name)
                for p in txt_dir.glob("*.txt")) if txt_dir.exists() else False
        if not f:
            missing.append(d.name)
    if missing:
        print(f"  ✗ 找不到这些设备的 txt：{', '.join(missing)}")
        print(f"      先运行 generate_cfg.py 生成")
        ok = False
    else:
        print(f"  ✓ {len(need)} 台设备的 txt 都在")

    if not ok:
        return False

    if not check_ports:
        return True

    # 3) 端口是否可连（设备是否启动）
    print()
    print("  检查串口是否在线（设备是否已启动）：")
    all_online = True
    for d in need:
        alive = is_port_open(d.com_port)
        mark = "✓" if alive else "✗"
        print(f"    {mark} {d.name:8s} 127.0.0.1:{d.com_port}  "
              f"{'在线' if alive else '连不上'}")
        if not alive:
            all_online = False

    if not all_online:
        print()
        print("  ✗ 有设备连不上。可能原因：")
        print("      1. eNSP 里设备还没启动（等它启动完）")
        print("      2. 设备窗口开着占用了串口（关掉窗口再试）")
        print("      3. 串口号填错了")
        return False

    print()
    print("  ✓ 所有串口在线")
    return True


def main() -> int:
    ap = argparse.ArgumentParser(
        description="串口下发配置（M5）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="eNSP 的串口号是本地 TCP 端口，连 127.0.0.1:端口 就是 Console。",
    )
    ap.add_argument("excel", help="Excel 配置文件路径")
    ap.add_argument("--txt-dir", default=None,
                    help="txt 目录（默认 output/txt）")
    ap.add_argument("--only", default=None,
                    help="只下发这些设备，逗号分隔，如 CORE1,R1")
    ap.add_argument("--skip", default=None,
                    help="跳过这些设备，逗号分隔，如 ISP")
    ap.add_argument("--cmd-timeout", type=float, default=15.0,
                    help="单条命令超时秒数（默认 15）")
    ap.add_argument("--login-user", default="admin",
                    help="登录用户名（全局兜底）。优先用 Excel「设备清单」里该设备的「登录账号」")
    ap.add_argument("--login-password", default="",
                    help="登录密码（全局兜底）。优先用 Excel「设备清单」里该设备的「登录密码」")
    ap.add_argument("--login-new-password", default="",
                    help="首次登录要求改密时的新密码（如设备还是出厂密码）")
    ap.add_argument("--workers", type=int, default=4,
                    help="并发下发的设备数（默认 4）")
    ap.add_argument("--dry-run", action="store_true",
                    help="只检查，不真正下发")
    args = ap.parse_args()

    excel = Path(args.excel)
    if not excel.exists():
        print(f"✗ 文件不存在：{excel}")
        return 1

    # ---- 读 + 校验 ----
    print(f"读取：{excel.name}")
    model = read_excel(str(excel))
    validate(model)
    if model.errors:
        print(f"✗ Excel 校验未通过（{len(model.errors)} 个错误），请先修正：")
        for e in model.errors[:5]:
            print(f"    {e.sheet} 第{e.row}行：{e.message}")
        return 1
    print(f"  ✓ 校验通过（{len(model.devices)} 台设备）")

    # txt 在 output/txt/<方案名>/（方案名 = Excel 文件名去扩展名）
    if args.txt_dir:
        txt_dir = Path(args.txt_dir)
    else:
        _plan_dir = _HERE / "output" / "txt" / Path(args.excel).stem
        txt_dir = _plan_dir if _plan_dir.exists() else _HERE / "output" / "txt"

    # ---- 前置检查 ----
    print()
    if not preflight(model, txt_dir, check_ports=not args.dry_run):
        return 1

    # ---- 排序 ----
    devices = order_devices(model)
    only = set(args.only.split(",")) if args.only else None
    skip = set(args.skip.split(",")) if args.skip else set()

    if only:
        devices = [d for d in devices if d.name in only]
    devices = [d for d in devices if d.name not in skip]

    print()
    print("=" * 60)
    print(f"  下发顺序（按配置层级）共 {len(devices)} 台")
    print("=" * 60)
    for i, d in enumerate(devices, 1):
        txt = None
        for p in txt_dir.glob("*.txt"):
            if p.stem == d.name or p.stem.endswith("_" + d.name):
                txt = p
                break
        n = len(read_txt_commands(txt)) if txt else 0
        print(f"  {i}. {d.name:8s} {d.model:10s} 串口 {d.com_port:<5d} "
              f"层级 {d.layer}  {n} 条命令")

    if args.dry_run:
        print()
        print("  （--dry-run 模式，没有真正下发）")
        return 0

    # ---- 下发 ----
    print()
    print("=" * 60)
    print("  开始下发")
    print("=" * 60)

    def log(msg: str) -> None:
        print(msg, flush=True)

    report = push_all(
        model, txt_dir,
        only=only, skip=skip or None,
        cmd_timeout=args.cmd_timeout,
        login_user=args.login_user,
        login_password=args.login_password,
        login_new_password=args.login_new_password,
        log=log,
        max_workers=args.workers,
    )

    # ---- 汇总 ----
    print()
    print("=" * 60)
    print("  下发结果")
    print("=" * 60)
    for r in report.results:
        if r.ok:
            print(f"  ✓ {r.device:8s} 成功（{r.sent}/{r.total} 条，{r.elapsed:.1f}s）")
        else:
            print(f"  ✗ {r.device:8s} 失败：{r.error}")
            if r.error_detail:
                print(f"      现场输出：{r.error_detail[:120]!r}")
    for name, reason in report.skipped:
        print(f"  - {name:8s} 跳过：{reason}")

    print()
    print(f"  成功 {report.n_ok} 台，失败 {report.n_fail} 台，"
          f"跳过 {len(report.skipped)} 台，总耗时 {report.elapsed:.1f}s")

    return 0 if report.all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
