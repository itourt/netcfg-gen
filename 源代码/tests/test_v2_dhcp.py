"""V2.0 · DHCP 能力测试

覆盖：
  ① 模板有「DHCP配置」Sheet
  ② 解析：读一行/多行 DHCP 池
  ③ 校验：缺设备/网段不合法/网关不同网段/与 Vlanif 不匹配 → 报错
  ④ 生成（交换机 CORE1）：dhcp enable + ip pool + network/gateway-list/dns-list/lease + Vlanif 下 dhcp select global
  ⑤ 生成（路由器 R1）：同样支持
  ⑥ 无 DHCP 表 → 不产生任何 dhcp 段（向后兼容：V1.0 方案不受影响）
"""
from __future__ import annotations
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from openpyxl import load_workbook
from core.excel_reader import read_excel
from core.validator import validate
from generators.registry import generate_all

passed = 0
failed = 0

def check(cond, msg, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ✓ {msg}")
    else:
        failed += 1
        print(f"  ✗ {msg}" + (f"  [{detail}]" if detail else ""))

SCHEME_A = ROOT / "cases" / "第三阶段_方案A_中型" / "方案A_中型_21台.xlsx"


def _with_dhcp(rows):
    """复制方案A + 写入 DHCP 行 → 返回临时路径"""
    import shutil, tempfile
    tmp = Path(tempfile.mkdtemp()) / "dhcp_test.xlsx"
    shutil.copy(SCHEME_A, tmp)
    wb = load_workbook(tmp)
    ws = wb.create_sheet("DHCP配置")
    ws.append(["设备名", "地址池名", "网段", "掩码", "网关", "DNS", "租期（天）", "备注"])
    for r in rows:
        ws.append(r)
    wb.save(tmp)
    return tmp


def test_template():
    print("\n【1】模板含 DHCP配置 Sheet")
    wb = load_workbook(ROOT / "templates" / "网络配置模板.xlsx")
    check("DHCP配置" in wb.sheetnames, "模板有「DHCP配置」Sheet")
    ws = wb["DHCP配置"]
    hdr = [c.value for c in ws[1]]
    check("地址池名" in hdr and "网段" in hdr and "网关" in hdr, "表头含 地址池名/网段/网关", str(hdr))


def test_parse_and_validate():
    print("\n【2】解析 + 校验")
    tmp = _with_dhcp([["CORE1", "pool-110", "192.168.110.0", "255.255.255.0", "192.168.110.254", "8.8.8.8", 1, "研发DHCP"]])
    try:
        m = read_excel(str(tmp))
        check(len(m.dhcp_pools) == 1, "读出 1 个地址池")
        validate(m)
        check(len(m.errors) == 0, "合法配置 0 错误", str([e.message for e in m.errors][:3]))
    finally:
        tmp.parent.exists() and __import__("shutil").rmtree(tmp.parent, ignore_errors=True)

    # 网关不同网段 → 报错
    tmp = _with_dhcp([["CORE1", "pool-x", "192.168.110.0", "255.255.255.0", "10.0.0.1", "", 1, ""]])
    try:
        m = read_excel(str(tmp)); validate(m)
        check(any("不在同一网段" in e.message for e in m.errors), "网关不同网段 → 报错", str([e.message for e in m.errors][:3]))
    finally:
        tmp.parent.exists() and __import__("shutil").rmtree(tmp.parent, ignore_errors=True)

    # 网段与 Vlanif 不匹配 → 报错
    tmp = _with_dhcp([["CORE1", "pool-y", "10.99.99.0", "255.255.255.0", "10.99.99.1", "", 1, ""]])
    try:
        m = read_excel(str(tmp)); validate(m)
        check(any("Vlanif" in e.message or "同一网段" in e.message for e in m.errors),
              "网段与 Vlanif 不匹配 → 报错", str([e.message for e in m.errors][:3]))
    finally:
        tmp.parent.exists() and __import__("shutil").rmtree(tmp.parent, ignore_errors=True)


def test_generate_switch():
    print("\n【3】生成（交换机 CORE1）")
    tmp = _with_dhcp([
        ["CORE1", "pool-110", "192.168.110.0", "255.255.255.0", "192.168.110.254", "8.8.8.8", 1, "研发"],
        ["CORE1", "pool-120", "192.168.120.0", "255.255.255.0", "192.168.120.254", "8.8.8.8", 1, "办公"],
    ])
    try:
        m = read_excel(str(tmp)); validate(m)
        res = generate_all(m, project_root=str(ROOT))
        core = next(r for r in res if r.device == "CORE1")
        cfg = core.cfg_text
        check("dhcp enable" in cfg, "有 dhcp enable")
        check("ip pool pool-110" in cfg, "有 ip pool pool-110")
        check("ip pool pool-120" in cfg, "有 ip pool pool-120")
        check("network 192.168.110.0 mask 255.255.255.0" in cfg, "有 network 行")
        check("gateway-list 192.168.110.254" in cfg, "有 gateway-list")
        check("dns-list 8.8.8.8" in cfg, "有 dns-list")
        check("lease day 1" in cfg, "有 lease day")
        check("dhcp select global" in cfg, "Vlanif 下有 dhcp select global")
    finally:
        tmp.parent.exists() and __import__("shutil").rmtree(tmp.parent, ignore_errors=True)


def test_generate_router():
    print("\n【4】生成（路由器 R1）")
    tmp = _with_dhcp([["R1", "pool-10", "10.0.10.0", "255.255.255.0", "10.0.10.254", "", 1, ""]])
    try:
        m = read_excel(str(tmp)); validate(m)
        res = generate_all(m, project_root=str(ROOT))
        r1 = next(r for r in res if r.device == "R1")
        check("ip pool pool-10" in r1.cfg_text, "R1 生成 ip pool")
        check("dhcp enable" in r1.cfg_text, "R1 生成 dhcp enable")
    finally:
        tmp.parent.exists() and __import__("shutil").rmtree(tmp.parent, ignore_errors=True)


def test_model_capability():
    print("\n【5b】型号能力：防火墙不支持 DHCP")
    tmp = _with_dhcp([["FW1", "pool-fw", "192.168.110.0", "255.255.255.0", "192.168.110.254", "", 1, "占位"]])
    try:
        m = read_excel(str(tmp)); validate(m)
        check(any("不支持 DHCP" in e.message for e in m.errors),
              "FW1 填 DHCP → 校验报错（USG6000V 不支持）")
    finally:
        tmp.parent.exists() and __import__("shutil").rmtree(tmp.parent, ignore_errors=True)


def test_backward():
    print("\n【5】向后兼容（旧 Excel 没有 DHCP表）")
    m = read_excel(SCHEME_A); validate(m)
    check(len(m.dhcp_pools) == 0, "旧 Excel 没 DHCP表 → dhcp_pools 为空")
    res = generate_all(m, project_root=str(ROOT))
    core = next(r for r in res if r.device == "CORE1")
    check("ip pool" not in core.cfg_text, "旧方案 CORE1 不出现 ip pool")


def main():
    print("=" * 60)
    print("  V2.0 · DHCP 能力测试")
    print("=" * 60)
    test_template()
    test_parse_and_validate()
    test_generate_switch()
    test_generate_router()
    test_model_capability()
    test_backward()
    print()
    print(f"  结果：通过 {passed} 项，失败 {failed} 项")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
