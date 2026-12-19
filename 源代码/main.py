"""
M1 入口：读取 Excel → 校验 → 输出报告

用法：
    python main.py <excel文件>

示例：
    python main.py cases/示例方案/测试数据.xlsx
    python main.py templates/网络配置模板.xlsx
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from core.excel_reader import read_excel
from core.validator import validate


def main():
    if len(sys.argv) < 2:
        print("用法：python main.py <excel文件>")
        print("示例：python main.py cases/示例方案/测试数据.xlsx")
        sys.exit(1)

    path = Path(sys.argv[1])
    if not path.is_absolute():
        path = Path(__file__).parent / path

    if not path.exists():
        print(f"✗ 文件不存在：{path}")
        sys.exit(1)

    print("=" * 70)
    print(f"读取：{path.name}")
    print("=" * 70)

    # 1. 读取
    model = read_excel(path)

    if model.errors:
        print("\n【解析阶段就出错】")
        print(model.error_report())
        sys.exit(1)

    print()
    print(model.summary())

    # 2. 校验
    print()
    print("=" * 70)
    print("校验")
    print("=" * 70)

    validate(model)

    if model.has_errors():
        print()
        print(model.error_report())
        sys.exit(1)

    print("✓ 校验通过，没有错误")

    # 3. 打印详情（便于人工核对）
    print()
    print("=" * 70)
    print("设备清单")
    print("=" * 70)
    print(f"{'序号':<6}{'设备名':<12}{'型号':<12}{'角色':<12}{'层级':<6}{'串口':<8}{'上游'}")
    print("-" * 70)
    for d in sorted(model.devices, key=lambda x: (x.layer, x.seq)):
        print(f"{d.seq:<6}{d.name:<12}{d.model:<12}{d.role:<12}"
              f"{d.layer:<6}{d.com_port or '-':<8}{d.upstream or '-'}")

    print()
    print("=" * 70)
    print("配置依赖顺序（按层级排序，程序将按此顺序生成和下发）")
    print("=" * 70)
    for layer in sorted(set(d.layer for d in model.devices)):
        layer_devs = [d for d in model.devices if d.layer == layer]
        names = ", ".join(d.name for d in sorted(layer_devs, key=lambda x: x.seq))
        print(f"  第 {layer} 层：{names}")

    print()
    print("=" * 70)
    print("接口统计")
    print("=" * 70)
    by_device = {}
    for itf in model.interfaces:
        by_device.setdefault(itf.device, []).append(itf)
    for dev_name in sorted(by_device, key=lambda n: (
            model.get_device(n).layer if model.get_device(n) else 99,
            n)):
        itfs = by_device[dev_name]
        l2 = sum(1 for i in itfs if i.mode in ("access", "trunk"))
        l3 = sum(1 for i in itfs if i.mode == "l3" or i.ip)
        print(f"  {dev_name:<12} 共 {len(itfs):>2} 个（二层 {l2}，三层 {l3}）")

    print()
    print("=" * 70)
    print("✓ M1 完成：Excel 可正常读取，数据通过全部校验")
    print("=" * 70)


if __name__ == "__main__":
    main()
