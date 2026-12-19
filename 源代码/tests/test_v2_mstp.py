"""V2.0 · MSTP 能力测试"""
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

def _with_mstp(instance_map="1:110,120;2:130,140", region="MSTPREGION", rev=0):
    tmp = Path(tempfile.mkdtemp()) / "mstp_test.xlsx"
    shutil.copy(SCHEME_A, tmp)
    wb = load_workbook(tmp); ws = wb["STP配置"]
    hdr = [c.value for c in ws[1]]
    real = [h for h in hdr if h is not None]
    for name in ("区域名", "修订级别", "实例映射"):
        if name not in real:
            real.append(name); ws.cell(row=1, column=len(real), value=name)
    ci = {n: real.index(n)+1 for n in ("区域名","修订级别","实例映射")}
    for r in range(2, ws.max_row+1):
        if ws.cell(row=r, column=1).value:
            ws.cell(row=r, column=ci["区域名"], value=region)
            ws.cell(row=r, column=ci["修订级别"], value=rev)
            ws.cell(row=r, column=ci["实例映射"], value=instance_map)
    wb.save(tmp)
    return tmp

def test_template():
    print("\n【1】模板 STP 表有 MSTP 列")
    wb = load_workbook(ROOT/"templates"/"网络配置模板.xlsx")
    hdr = [c.value for c in wb["STP配置"][1]]
    check("区域名" in hdr and "实例映射" in hdr, "STP配置 表有 区域名/实例映射", str(hdr))

def test_generate():
    print("\n【2】生成 MSTP 配置")
    tmp = _with_mstp()
    try:
        m = read_excel(str(tmp)); validate(m)
        check(len(m.errors) == 0, "MSTP 配置校验 0 错", str([e.message for e in m.errors][:3]))
        res = generate_all(m, project_root=str(ROOT))
        core = next(r for r in res if r.device == "CORE1")
        cfg = core.cfg_text
        check("stp mode mstp" in cfg, "生成 stp mode mstp")
        check("stp region-configuration" in cfg, "生成 stp region-configuration")
        check("region-name MSTPREGION" in cfg, "生成 region-name")
        check("instance 1 vlan 110 120" in cfg, "生成 instance 1 vlan 110 120")
        check("instance 2 vlan 130 140" in cfg, "生成 instance 2 vlan 130 140")
        check("active region-configuration" in cfg, "生成 active region-configuration")
    finally:
        shutil.rmtree(tmp.parent, ignore_errors=True)

def test_validate_inconsistent_rev():
    print("\n【3】校验：同一区域修订级别不一致")
    tmp = _with_mstp()
    try:
        wb = load_workbook(tmp); ws = wb["STP配置"]
        # 改一行修订级别为 1（不一致）
        for r in range(2, ws.max_row+1):
            if ws.cell(row=r, column=1).value == "CORE2":
                ws.cell(row=r, column=7, value=1)
                break
        wb.save(tmp)
        m = read_excel(str(tmp)); validate(m)
        check(any("修订级别" in e.message for e in m.errors), "修订级别不一致 → 报错", str([e.message for e in m.errors][:3]))
    finally:
        shutil.rmtree(tmp.parent, ignore_errors=True)

def test_model_capability():
    print("\n【3b】型号能力：路由器不支持 STP")
    import shutil, tempfile
    from openpyxl import load_workbook
    tmp = Path(tempfile.mkdtemp()) / "mstp_model.xlsx"
    shutil.copy(SCHEME_A, tmp)
    try:
        wb = load_workbook(tmp); ws = wb["STP配置"]
        # 方案A 的 STP 表没有 MSTP 三列 → 先补表头（和模板一致）
        for ci, h in ((6, "区域名"), (7, "修订级别"), (8, "实例映射")):
            ws.cell(row=1, column=ci, value=h)
        r = ws.max_row + 1
        ws.cell(row=r, column=1, value="R1")
        ws.cell(row=r, column=6, value="MSTPREGION")
        ws.cell(row=r, column=7, value=0)
        ws.cell(row=r, column=8, value="1:110")
        wb.save(tmp)
        m = read_excel(str(tmp)); validate(m)
        check(any("不支持 STP" in e.message for e in m.errors),
              "R1 填 STP → 校验报错（AR2220 不支持）")
    finally:
        shutil.rmtree(tmp.parent, ignore_errors=True)

def test_backward():
    print("\n【4】向后兼容：没填 MSTP → 不生成")
    m = read_excel(SCHEME_A); validate(m)
    res = generate_all(m, project_root=str(ROOT))
    core = next(r for r in res if r.device == "CORE1")
    check("stp mode mstp" not in core.cfg_text, "旧方案不生成 stp mode mstp")
    check("stp region-configuration" not in core.cfg_text, "旧方案不生成 region-configuration")

def main():
    print("=" * 60)
    print("  V2.0 · MSTP 测试")
    print("=" * 60)
    test_template(); test_generate(); test_validate_inconsistent_rev(); test_model_capability(); test_backward()
    print(f"\n  结果：通过 {passed} 项，失败 {failed} 项")
    return 0 if failed == 0 else 1

if __name__ == "__main__":
    sys.exit(main())
