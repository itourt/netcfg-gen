"""
反向测试：故意制造错误，验证校验器能准确定位

每个用例都对应方案里的一条校验规则。
"""

import sys
import shutil
from pathlib import Path

from openpyxl import load_workbook

sys.path.insert(0, str(Path(__file__).parent.parent))
from core.excel_reader import read_excel
from core.validator import validate


BASE = Path(__file__).parent.parent
SRC = BASE / "cases" / "示例方案" / "测试数据.xlsx"
TMP = BASE / "tests" / "_tmp_case.xlsx"


def run_case(name, mutate_fn, expect_keywords):
    """运行一个测试用例

    mutate_fn(wb): 修改工作簿
    expect_keywords: 期望错误信息里包含的关键词列表
    """
    shutil.copy(SRC, TMP)
    wb = load_workbook(TMP)
    mutate_fn(wb)
    wb.save(TMP)
    wb.close()

    model = read_excel(TMP)
    validate(model)

    report = model.error_report()
    missing = [k for k in expect_keywords if k not in report]

    status = "✅" if not missing and model.has_errors() else "❌"
    print(f"{status} {name}")
    if missing:
        print(f"   期望包含但未找到：{missing}")
        print(f"   实际错误报告（前 500 字）：\n{report[:500]}")
    elif model.has_errors():
        # 只显示第一条，验证定位准确性
        first = str(model.errors[0])
        print(f"   {first.split(chr(10))[0]}")
    TMP.unlink(missing_ok=True)
    return status == "✅"


# ============================================================
# 用例定义
# ============================================================

def case_duplicate_device_name(wb):
    """设备名重复"""
    ws = wb["设备清单"]
    ws.cell(row=3, column=2, value="PC1")     # 第 3 行改成和 PC1 重名


def case_invalid_model(wb):
    """型号不支持"""
    ws = wb["设备清单"]
    ws.cell(row=2, column=3, value="S9999")


def case_missing_interface(wb):
    """接口名不存在（S3700 只有 24 个口，写成 0/0/30）"""
    ws = wb["接口配置"]
    # 找到 ACC1 的行
    for rn in range(2, ws.max_row + 1):
        if ws.cell(row=rn, column=1).value == "ACC1":
            ws.cell(row=rn, column=2, value="GigabitEthernet0/0/30")
            break


def case_bad_ip(wb):
    """IP 格式错误"""
    ws = wb["接口配置"]
    for rn in range(2, ws.max_row + 1):
        if ws.cell(row=rn, column=2).value == "GigabitEthernet0/0/1" and \
           ws.cell(row=rn, column=1).value == "CORE1":
            ws.cell(row=rn, column=5, value="10.0.1.300")
            break


def case_undefined_vlan(wb):
    """接口引用未定义的 VLAN"""
    ws = wb["接口配置"]
    for rn in range(2, ws.max_row + 1):
        if ws.cell(row=rn, column=1).value == "ACC1" and \
           ws.cell(row=rn, column=3).value == "access":
            ws.cell(row=rn, column=4, value="99")   # VLAN 99 未定义
            break


def case_vrrp_priority_out_of_range(wb):
    """VRRP 优先级超出范围"""
    ws = wb["VRRP配置"]
    ws.cell(row=2, column=5, value=300)


def case_vrrp_vip_diff_subnet(wb):
    """VRRP 虚拟 IP 与实 IP 不同网段"""
    ws = wb["VRRP配置"]
    ws.cell(row=2, column=4, value="10.99.99.254")


def case_route_bad_next_hop(wb):
    """路由下一跳不可达"""
    ws = wb["路由配置"]
    for rn in range(2, ws.max_row + 1):
        if ws.cell(row=rn, column=1).value == "CORE1":
            ws.cell(row=rn, column=4, value="192.168.99.1")
            break


def case_policy_wrong_zone_case(wb):
    """安全域大小写错误"""
    ws = wb["安全策略"]
    ws.cell(row=2, column=3, value="Trust")     # 大写 T


def case_policy_on_non_firewall(wb):
    """在非防火墙上配安全策略"""
    ws = wb["安全策略"]
    ws.cell(row=2, column=1, value="CORE1")


def case_cycle_dependency(wb):
    """循环依赖：PC1 -> ACC1 -> CORE1 -> PC1"""
    ws = wb["设备清单"]
    # 找到 CORE1 的行
    for rn in range(2, ws.max_row + 1):
        if ws.cell(row=rn, column=2).value == "CORE1":
            ws.cell(row=rn, column=6, value="PC1")   # CORE1 上游改成 PC1
            break


def case_link_asymmetry(wb):
    """连线不对称：让 PC1 声明连一个 ACC1 上不存在的端口"""
    ws = wb["接口配置"]
    # PC1 那行，对端改成 ACC1 上一个没被任何行声明的端口
    for rn in range(2, ws.max_row + 1):
        if ws.cell(row=rn, column=1).value == "PC1" and \
           ws.cell(row=rn, column=2).value == "Ethernet0/0/1":
            ws.cell(row=rn, column=8, value="ACC1")
            ws.cell(row=rn, column=9, value="Ethernet0/0/20")   # ACC1 没配这个口
            break


def case_bad_verify_rule(wb):
    """验证清单判定规则写错"""
    ws = wb["验证清单"]
    ws.cell(row=2, column=6, value="contain Master")   # 少了 s


def case_duplicate_console_port(wb):
    """串口号重复"""
    ws = wb["设备清单"]
    for rn in range(2, ws.max_row + 1):
        if ws.cell(row=rn, column=2).value == "CORE2":
            ws.cell(row=rn, column=7, value=2002)    # 和 CORE1 相同
            break


def case_l3_with_vlan(wb):
    """三层口填了 VLAN"""
    ws = wb["接口配置"]
    for rn in range(2, ws.max_row + 1):
        if ws.cell(row=rn, column=2).value == "Vlanif20":
            ws.cell(row=rn, column=4, value="20")    # l3 不该填 VLAN
            break


def case_missing_mask(wb):
    """配了 IP 没填掩码"""
    ws = wb["接口配置"]
    for rn in range(2, ws.max_row + 1):
        if ws.cell(row=rn, column=2).value == "Vlanif30":
            ws.cell(row=rn, column=6, value="")   # 空字符串
            break


# ============================================================
# 主流程
# ============================================================

def case_console_non_numeric(wb):
    """串口号填了非数字"""
    ws = wb["设备清单"]
    for rn in range(2, ws.max_row + 1):
        if ws.cell(row=rn, column=2).value == "ACC1":
            ws.cell(row=rn, column=7, value="abc")
            break


def case_nat_easyip_no_acl(wb):
    """Easy IP 没填 ACL 编号"""
    ws = wb["NAT配置"]
    for rn in range(2, ws.max_row + 1):
        if ws.cell(row=rn, column=2).value == "easyip":
            ws.cell(row=rn, column=3, value="")
            break


def case_nat_server_no_inside_ip(wb):
    """NAT Server 没填内网 IP"""
    ws = wb["NAT配置"]
    for rn in range(2, ws.max_row + 1):
        if ws.cell(row=rn, column=2).value == "server":
            ws.cell(row=rn, column=7, value="")
            break


def case_nat_bad_interface(wb):
    """NAT 出接口在该设备上不存在"""
    ws = wb["NAT配置"]
    for rn in range(2, ws.max_row + 1):
        if ws.cell(row=rn, column=2).value == "easyip":
            ws.cell(row=rn, column=4, value="GigabitEthernet9/9/9")
            break


def case_nat_port_conflict(wb):
    """两条 NAT Server 用了同一端口"""
    ws = wb["NAT配置"]
    rows = []
    for rn in range(2, ws.max_row + 1):
        if ws.cell(row=rn, column=2).value == "server":
            rows.append(rn)
    if len(rows) >= 2:
        ws.cell(row=rows[1], column=6, value=ws.cell(row=rows[0], column=6).value)


def case_terminal_bad_ip(wb):
    """终端 IP 格式错误"""
    ws = wb["终端配置"]
    for rn in range(2, ws.max_row + 1):
        if ws.cell(row=rn, column=1).value == "PC1":
            ws.cell(row=rn, column=2, value="999.1.1.1")
            break


def case_terminal_missing_device(wb):
    """终端引用了不存在的设备"""
    ws = wb["终端配置"]
    for rn in range(2, ws.max_row + 1):
        if ws.cell(row=rn, column=1).value == "PC1":
            ws.cell(row=rn, column=1, value="PC99")
            break


def case_terminal_gateway_wrong_subnet(wb):
    """终端网关与 IP 不同网段"""
    ws = wb["终端配置"]
    for rn in range(2, ws.max_row + 1):
        if ws.cell(row=rn, column=1).value == "PC1":
            ws.cell(row=rn, column=4, value="10.99.99.1")
            break




def case_vlanif_without_vlan(wb):
    """Vlanif777 存在但 VLAN规划 里没有 777（P-08）"""
    ws = wb["接口配置"]
    hdr = [c.value for c in ws[1]]
    # 找一条已有的 l3 接口行（设备名 + 接口名）
    row = None
    for r in range(2, ws.max_row + 1):
        if ws.cell(row=r, column=3).value == "l3" or str(ws.cell(row=r, column=3).value).lower() == "l3":
            row = r
            break
    if row is None:
        # 退而求其次：重写第一行数据
        row = 2
    dev = ws.cell(row=row, column=1).value
    # 覆盖这一行的接口名为 Vlanif777（用现有 dev）
    ws.cell(row=row, column=2, value="Vlanif777")
    ws.cell(row=row, column=3, value="l3")
    ws.cell(row=row, column=5, value="10.77.77.1")
    ws.cell(row=row, column=6, value="24")
    return dev


# 用例定义结束


def case_empty_device_list(wb):
    """设备清单全空（模拟用户用空模板运行）

    回归背景（2026-12-13）：
        模板说明文字移到数据区右侧后，_iter_rows 若按整行判断空行，
        会把说明行误当数据行，导致空模板读出 6 台设备。
    """
    ws = wb["设备清单"]
    # 清空所有数据区（A~H 列，第 2 行起）
    # ⚠️ 必须用 cell.value = None 显式赋值；
    #    ws.cell(..., value=None) 在 openpyxl 里可能不改动已有值（踩过坑）
    # 清空数据区所有列（2026-12-18：设备清单加了「登录账号」等列后，
    # 原来写死的 1~8 列不够了 → 改成 max_column）
    for rn in range(2, ws.max_row + 1):
        for c in range(1, ws.max_column + 1):
            ws.cell(row=rn, column=c).value = None


CASES = [
    ("设备名重复", case_duplicate_device_name, ["重复"]),
    ("型号不支持", case_invalid_model, ["不支持"]),
    ("接口不存在", case_missing_interface, ["没有接口", "GigabitEthernet0/0/30"]),
    ("IP 格式错误", case_bad_ip, ["格式错误"]),
    ("VLAN 未定义", case_undefined_vlan, ["未在「VLAN规划」中定义"]),
    ("VRRP 优先级超范围", case_vrrp_priority_out_of_range, ["超出范围"]),
    ("VRRP 虚拟IP不同网段", case_vrrp_vip_diff_subnet, ["不在同一网段"]),
    ("路由下一跳不可达", case_route_bad_next_hop, ["不在", "直连网段内"]),
    ("安全域大小写错误", case_policy_wrong_zone_case, ["无效", "Trust"]),
    ("非防火墙配策略", case_policy_on_non_firewall, ["不支持安全策略"]),
    ("循环依赖", case_cycle_dependency, ["循环依赖"]),
    ("连线不对称", case_link_asymmetry, ["没有对应的行"]),
    ("验证规则写错", case_bad_verify_rule, ["无效"]),
    ("串口号重复", case_duplicate_console_port, ["已被", "占用"]),
    ("三层口填VLAN", case_l3_with_vlan, []),
    ("配IP没掩码", case_missing_mask, ["没填掩码"]),
    # ---- M1 验证新增：之前漏掉的 6 个 + 3 个额外规则 ----
    ("串口号非数字", case_console_non_numeric, ["必须是数字"]),
    ("NAT缺ACL号", case_nat_easyip_no_acl, ["必须填 ACL"]),
    ("NAT缺内网IP", case_nat_server_no_inside_ip, ["必须填内网服务器 IP"]),
    ("NAT出接口不存在", case_nat_bad_interface, ["没有配置接口", "GigabitEthernet9/9/9"]),
    ("NAT端口冲突", case_nat_port_conflict, ["重复"]),
    ("终端IP非法", case_terminal_bad_ip, ["格式错误"]),
    ("终端设备不存在", case_terminal_missing_device, ["不存在"]),
    ("终端网关不同网段", case_terminal_gateway_wrong_subnet, ["不在同一网段"]),
    ("设备清单为空", case_empty_device_list, ["还没有填写任何设备"]),
    ("Vlanif缺VLAN规划", case_vlanif_without_vlan, ["VLAN 777"]),
]


def main():
    print("=" * 70)
    print("反向测试：故意制造错误，验证校验器定位能力")
    print("=" * 70)
    print()

    passed = 0
    failed = 0
    for name, fn, keywords in CASES:
        try:
            ok = run_case(name, fn, keywords)
            if ok:
                passed += 1
            else:
                failed += 1
        except Exception as e:
            print(f"❌ {name} — 执行异常：{e}")
            failed += 1

    print()
    print("=" * 70)
    print(f"结果：{passed} 通过，{failed} 失败（共 {len(CASES)} 个用例）")
    print("=" * 70)


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
