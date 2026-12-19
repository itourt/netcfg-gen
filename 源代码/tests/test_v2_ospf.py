"""V2.0 · OSPF 能力测试"""
from __future__ import annotations
import shutil, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from openpyxl import load_workbook
from core.excel_reader import read_excel
from core.validator import validate
from core.models import OspfConfig
from generators.registry import generate_all

passed = failed = 0
def check(cond, msg, detail=""):
    global passed, failed
    if cond: passed += 1; print(f"  ✓ {msg}")
    else: failed += 1; print(f"  ✗ {msg}" + (f"  [{detail}]" if detail else ""))

SCHEME_A = ROOT / "cases" / "第三阶段_方案A_中型" / "方案A_中型_21台.xlsx"

def _with_ospf(rows):
    tmp = Path(tempfile.mkdtemp()) / "ospf_test.xlsx"
    shutil.copy(SCHEME_A, tmp)
    wb = load_workbook(tmp)
    ws = wb.create_sheet("OSPF配置")
    ws.append(["设备名","进程号","区域","宣告网段","Router ID","备注"])
    for r in rows: ws.append(r)
    wb.save(tmp)
    return tmp

def test_template():
    print("\n【1】模板含 OSPF配置 Sheet")
    wb = load_workbook(ROOT/"templates"/"网络配置模板.xlsx")
    check("OSPF配置" in wb.sheetnames, "模板有「OSPF配置」Sheet")
    hdr = [c.value for c in wb["OSPF配置"][1]]
    check("宣告网段" in hdr and "区域" in hdr, "表头含 宣告网段/区域", str(hdr))

def test_model():
    print("\n【2】OspfConfig 属性")
    c = OspfConfig(device="R1", area="0", network="10.0.0.0/30")
    check(c.wildcard == "0.0.0.3", "0.0.0.0/30 → wildcard 0.0.0.3", c.wildcard)
    check(c.area_dotted == "0.0.0.0", "area 0 → 0.0.0.0", c.area_dotted)
    check(c.net_only == "10.0.0.0", "net_only 正确", c.net_only)
    c2 = OspfConfig(device="R1", area="1", network="192.168.1.0/24")
    check(c2.wildcard == "0.0.0.255", "0.0.0.255 wildcard", c2.wildcard)
    check(c2.area_dotted == "0.0.0.1", "area 1 → 0.0.0.1", c2.area_dotted)

def test_generate():
    print("\n【3】生成 OSPF（R1 + FW1）")
    tmp = _with_ospf([
        ["R1", 1, "0", "10.0.0.0/30", "1.1.1.1", "R1"],
        ["FW1", 1, "0", "10.0.0.0/30", "2.2.2.2", "FW1"],
        ["FW1", 1, "0", "10.0.10.0/30", "", "FW1-2"],
    ])
    try:
        m = read_excel(str(tmp)); validate(m)
        check(len(m.errors) == 0, "OSPF 配置校验 0 错", str([e.message for e in m.errors][:3]))
        res = generate_all(m, project_root=str(ROOT))
        r1 = next(r for r in res if r.device == "R1")
        fw = next(r for r in res if r.device == "FW1")
        check("ospf 1 router-id 1.1.1.1" in r1.cfg_text, "R1 生成 ospf 1 router-id")
        check("area 0.0.0.0" in r1.cfg_text, "R1 生成 area 0.0.0.0")
        check("network 10.0.0.0 0.0.0.3" in r1.cfg_text, "R1 生成 network + 通配符")
        check("ospf 1 router-id 2.2.2.2" in fw.cfg_text, "FW1 生成 ospf（防火墙也支持）")
        check("network 10.0.10.0 0.0.0.3" in fw.cfg_text, "FW1 合并第二个 network")
        check(fw.cfg_text.count("area 0.0.0.0") == 1, "FW1 两行同区域合并成一个 area 段")
    finally:
        shutil.rmtree(tmp.parent, ignore_errors=True)

def test_validate_errors():
    print("\n【4】校验报错")
    tmp = _with_ospf([["R1", 1, "0", "10.0.0.0", "1.1.1.1", "缺前缀"]])
    try:
        m = read_excel(str(tmp)); validate(m)
        check(any("前缀" in e.message for e in m.errors), "缺前缀长度 → 报错", str([e.message for e in m.errors][:3]))
    finally:
        shutil.rmtree(tmp.parent, ignore_errors=True)
    tmp = _with_ospf([["R1", 1, "0", "10.0.0.0/30", "bad-id", ""]])
    try:
        m = read_excel(str(tmp)); validate(m)
        check(any("Router ID" in e.message for e in m.errors), "Router ID 非法 → 报错")
    finally:
        shutil.rmtree(tmp.parent, ignore_errors=True)

def test_backward():
    print("\n【5】向后兼容：没 OSPF 表 → 不生成")
    m = read_excel(SCHEME_A); validate(m)
    res = generate_all(m, project_root=str(ROOT))
    r1 = next(r for r in res if r.device == "R1")
    check("ospf " not in r1.cfg_text, "旧方案不生成 ospf")

def main():
    print("=" * 60)
    print("  V2.0 · OSPF 测试")
    print("=" * 60)
    test_template(); test_model(); test_generate(); test_validate_errors(); test_backward()
    print(f"\n  结果：通过 {passed} 项，失败 {failed} 项")
    return 0 if failed == 0 else 1

if __name__ == "__main__":
    sys.exit(main())
