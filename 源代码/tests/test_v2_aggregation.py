"""V2.0 · 链路聚合（Eth-Trunk）测试"""
from __future__ import annotations
import shutil, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from openpyxl import load_workbook
from core.excel_reader import read_excel
from core.validator import validate
from generators.registry import generate_all

passed = failed = 0
def check(cond, msg, detail=""):
    global passed, failed
    if cond: passed += 1; print(f"  ✓ {msg}")
    else: failed += 1; print(f"  ✗ {msg}" + (f"  [{detail}]" if detail else ""))

SCHEME_A = ROOT / "cases" / "第三阶段_方案A_中型" / "方案A_中型_21台.xlsx"

def _with_agg():
    tmp = Path(tempfile.mkdtemp()) / "agg_test.xlsx"
    shutil.copy(SCHEME_A, tmp)
    wb = load_workbook(tmp); ws = wb["接口配置"]
    real = [h for h in (c.value for c in ws[1]) if h is not None]
    col = len(real) + 1
    ws.cell(row=1, column=col, value="聚合组")
    for r in range(2, ws.max_row+1):
        if ws.cell(row=r, column=1).value == "CORE1" and ws.cell(row=r, column=2).value == "GigabitEthernet0/0/3":
            ws.cell(row=r, column=col, value="Eth-Trunk1")
    # 加聚合口行
    row = ws.max_row + 1
    for c, v in enumerate(["CORE1","Eth-Trunk1","trunk","1,110,120,130,140,300,301","","","to-CORE2(agg)","","","",""], 1):
        ws.cell(row=row, column=c, value=v)
    wb.save(tmp)
    return tmp

def test_template():
    print("\n【1】模板接口配置 有「聚合组」列")
    wb = load_workbook(ROOT/"templates"/"网络配置模板.xlsx")
    hdr = [c.value for c in wb["接口配置"][1]]
    check("聚合组" in hdr, "接口配置 表有「聚合组」列", str(hdr))

def test_generate():
    print("\n【2】生成 Eth-Trunk")
    tmp = _with_agg()
    try:
        m = read_excel(str(tmp)); validate(m)
        check(len(m.errors) == 0, "聚合配置校验 0 错", str([e.message for e in m.errors][:3]))
        res = generate_all(m, project_root=str(ROOT))
        core = next(r for r in res if r.device == "CORE1")
        cfg = core.cfg_text
        check("interface Eth-Trunk1" in cfg, "生成 interface Eth-Trunk1")
        check("eth-trunk 1" in cfg, "成员口生成 eth-trunk 1")
        # 成员口段里有 eth-trunk 1
        lines = cfg.splitlines()
        ok = False
        for i, l in enumerate(lines):
            if l == "interface GigabitEthernet0/0/3":
                ok = any("eth-trunk 1" in x for x in lines[i:i+8])
                break
        check(ok, "GE0/0/3 段内含 eth-trunk 1")
        # ⚠️ 2026-12-19 真机（CORE1）踩坑：成员口下不能再配 port link-type / allow-pass
        #    真机报 Unrecognized command；端口属性应配在聚合口 Eth-Trunk1 上
        seg = []
        for i, l in enumerate(lines):
            if l == "interface GigabitEthernet0/0/3":
                for x in lines[i+1:i+8]:
                    if x.startswith("interface "):
                        break
                    seg.append(x)
                break
        member_ok = not any("port link-type" in x or "port trunk" in x for x in seg)
        check(member_ok, "成员口段不含 port link-type / port trunk（真机实测会报错）")
    finally:
        shutil.rmtree(tmp.parent, ignore_errors=True)

def test_validate_missing_trunk():
    print("\n【3】校验：成员口引用不存在的聚合口 → 报错")
    tmp = _with_agg()
    try:
        wb = load_workbook(tmp); ws = wb["接口配置"]
        # 把 Eth-Trunk1 行的接口名改成 Eth-Trunk2（成员口仍指 Eth-Trunk1）
        for r in range(2, ws.max_row+1):
            if ws.cell(row=r, column=2).value == "Eth-Trunk1":
                ws.cell(row=r, column=2, value="Eth-Trunk2"); break
        wb.save(tmp)
        m = read_excel(str(tmp)); validate(m)
        check(any("Eth-Trunk1" in e.message for e in m.errors), "成员口缺聚合口 → 报错", str([e.message for e in m.errors][:3]))
    finally:
        shutil.rmtree(tmp.parent, ignore_errors=True)

def test_backward():
    print("\n【4】向后兼容：没聚合组 → 不生成 Eth-Trunk")
    m = read_excel(SCHEME_A); validate(m)
    res = generate_all(m, project_root=str(ROOT))
    core = next(r for r in res if r.device == "CORE1")
    check("Eth-Trunk" not in core.cfg_text, "旧方案不生成 Eth-Trunk")
    check("eth-trunk " not in core.cfg_text, "旧方案不生成 eth-trunk 成员")

def test_firewall_aggregation():
    print("\n【5】防火墙也支持 Eth-Trunk（通用性补齐）")
    import shutil, tempfile
    from openpyxl import load_workbook
    tmp = Path(tempfile.mkdtemp()) / "fw_agg.xlsx"
    shutil.copy(SCHEME_A, tmp)
    try:
        wb = load_workbook(tmp); ws = wb["接口配置"]
        # 方案A 的接口配置表没有「聚合组」列 → 先补表头（和 V2.0 模板一致）
        hdr = [c.value for c in ws[1]]
        if "聚合组" not in hdr:
            ncol = len([h for h in hdr if h is not None]) + 1
            ws.cell(row=1, column=ncol, value="聚合组")
        # 先给 FW1 加聚合口 + 成员口（FW1 在方案A是设备清单里的 USG6000V）
        r = ws.max_row + 1
        for c, v in enumerate(["FW1","Eth-Trunk1","l3","","10.0.30.2","30","to-test","","","",""], 1):
            ws.cell(row=r, column=c, value=v)
        r += 1
        for c, v in enumerate(["FW1","GigabitEthernet1/0/5","l3","","","","to-test","","","","Eth-Trunk1"], 1):
            ws.cell(row=r, column=c, value=v)
        wb.save(tmp)
        m = read_excel(str(tmp)); validate(m)
        res = generate_all(m, project_root=str(ROOT))
        fw = next(r for r in res if r.device == "FW1")
        check("eth-trunk 1" in fw.cfg_text, "FW1 成员口生成 eth-trunk 1")
        check("interface Eth-Trunk1" in fw.cfg_text, "FW1 生成 interface Eth-Trunk1 聚合口")
    finally:
        shutil.rmtree(tmp.parent, ignore_errors=True)

def main():
    print("=" * 60)
    print("  V2.0 · 链路聚合测试")
    print("=" * 60)
    test_template(); test_generate(); test_validate_missing_trunk(); test_firewall_aggregation(); test_backward()
    print(f"\n  结果：通过 {passed} 项，失败 {failed} 项")
    return 0 if failed == 0 else 1

if __name__ == "__main__":
    sys.exit(main())
