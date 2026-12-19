"""
Excel 模板生成器

生成一份 9 个 Sheet 的空模板（带表头、下拉选项、说明行）。

用法：
    python make_template.py [输出路径]

默认输出：templates/网络配置模板.xlsx
"""

import sys
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.utils import get_column_letter

sys.path.insert(0, str(Path(__file__).parent))
from core.models import SUPPORTED_MODELS, SUPPORTED_ROLES


# 样式定义
HEADER_FILL = PatternFill("solid", fgColor="4472C4")
HEADER_FONT = Font(bold=True, color="FFFFFF", size=11)
EXAMPLE_FILL = PatternFill("solid", fgColor="FFF2CC")
NOTE_FONT = Font(italic=True, color="7F7F7F", size=9)
NOTE_FILL = PatternFill("solid", fgColor="F2F2F2")
THIN_BORDER = Border(
    left=Side(style="thin", color="BFBFBF"),
    right=Side(style="thin", color="BFBFBF"),
    top=Side(style="thin", color="BFBFBF"),
    bottom=Side(style="thin", color="BFBFBF"),
)


def style_header(ws, ncols):
    """设置表头样式"""
    for col in range(1, ncols + 1):
        cell = ws.cell(row=1, column=col)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = THIN_BORDER
    ws.row_dimensions[1].height = 24
    ws.freeze_panes = "A2"


def style_example_row(ws, row, ncols):
    """示例行用浅黄色标注"""
    for col in range(1, ncols + 1):
        cell = ws.cell(row=row, column=col)
        cell.fill = EXAMPLE_FILL
        cell.border = THIN_BORDER


# : 说明列起始位置（放在数据区右侧，不占用填写行）
NOTE_COL_OFFSET = 2        # 数据最后一列的右边空一列做分隔，再放说明




def reserve_data_rows(ws, ncols, n_rows=30):
    """在数据区（A~ncols 列）预留 n_rows 行空白带边框的行

    只给数据列加边框，说明列（右侧）不受影响。

    Args:
        ws:     工作表
        ncols:  数据列数
        n_rows: 预留行数（不含表头）
    """
    ws._data_cols = ncols                       # type: ignore[attr-defined]
    if getattr(ws, "_note_col", None) is None:
        ws._note_col = ncols + NOTE_COL_OFFSET   # type: ignore[attr-defined]

    for r in range(2, 2 + n_rows):
        for c in range(1, ncols + 1):
            cell = ws.cell(row=r, column=c)
            cell.border = THIN_BORDER
            cell.alignment = Alignment(vertical="center")
        ws.row_dimensions[r].height = 20


def add_note(ws, row, text, span=8, note_col=None):
    """在指定行加说明文字

    重要设计变更
    ----------------------------
    原实现把说明文字写在 A 列的数据行上（第 2 行开始），
    导致用户"没有地方填数据"——要么覆盖说明，要么整体下移。

    新实现：说明文字放在**数据区右侧的独立列**（默认数据列数+2 列），
    数据区 A~N 列从第 2 行开始完全留空，用户直接往下填。

    Args:
        ws:   工作表
        row:  行号（与数据区同行的右侧）
        text: 说明文字
        span: 用途已废弃（保留参数兼容旧调用）
        note_col: 说明列位置。None 时自动用「已用列数 + 2」
    """
    if note_col is None:
        # 优先用 Sheet 创建时记录的固定说明列位置，
        # 否则退回「已用列数 + 1」——
        # 不能用 ws.max_column 每行重算：写入后 max_column 会变大，
        # 导致说明列逐行右移（踩过这个坑）。
        note_col = getattr(ws, "_note_col", None)
        if note_col is None:
            note_col = (getattr(ws, "_data_cols", 8) or 8) + NOTE_COL_OFFSET

    cell = ws.cell(row=row, column=note_col, value=text)
    cell.font = NOTE_FONT
    cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    cell.fill = NOTE_FILL
    # 说明列加宽
    ws.column_dimensions[get_column_letter(note_col)].width = 62


def set_widths(ws, widths):
    """设置列宽（只设数据列，不动说明列）"""
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w


# 全局收集各 Sheet 的示例数据，最后统一放进「填写示例」Sheet
_EXAMPLES: dict = {}


def add_dropdown(ws, col_letter, options, max_row=500):
    """给整列添加下拉选项"""
    dv = DataValidation(
        type="list",
        formula1='"' + ",".join(options) + '"',
        allow_blank=True,
        showDropDown=False,
    )
    dv.error = "请从下拉列表中选择"
    dv.errorTitle = "无效值"
    ws.add_data_validation(dv)
    dv.add(f"{col_letter}2:{col_letter}{max_row}")


# Sheet 1：设备清单
def create_devices_sheet(wb):
    ws = wb.create_sheet("设备清单")
    headers = ["序号", "设备名", "型号", "角色", "配置层级",
               "上游设备", "串口号", "登录账号", "旧密码", "登录密码", "备注"]
    ws.append(headers)
    style_header(ws, len(headers))

    # 示例行
    examples = [
        [1, "ACC1", "S3700", "access", 1, "", 2004, "", "", "", "接入交换机 1F"],
        [2, "CORE1", "S5700", "core", 2, "", 2002, "", "", "", "核心交换机主"],
        [3, "FW1", "USG6000V", "firewall", 3, "CORE1", 2001, "admin", "出厂密码", "改成你自己的密码", "边界防火墙"],
        [4, "R1", "AR2220", "router", 4, "FW1", 2000, "", "", "", "出口路由器"],
        [5, "ISP", "AR2220", "isp", 5, "R1", 2008, "", "", "", "模拟运营商"],
    ]
    # 示例不再写进主表，统一收集到「填写示例」Sheet
    _EXAMPLES[ws.title] = (list(headers), [list(r) for r in examples])

    # 说明
    r = 2
    add_note(ws, r, "【设备清单】一设备一行。设备名唯一，只允许字母/数字/下划线。")
    add_note(ws, r + 1, "型号：必须从下拉列表选，程序按型号决定接口数量和命令语法。")
    add_note(ws, r + 2, "配置层级：越小越先配。建议 接入=1，核心=2，防火墙=3，路由=4，ISP=5。")
    add_note(ws, r + 3, "上游设备：可选。用于检测循环依赖。")
    add_note(ws, r + 4, "串口号：PC/Server 可不填。查询方法：eNSP 右键设备→设置→配置→串口号。")
    add_note(ws, r + 5, "登录账号 / 旧密码 / 登录密码：防火墙必填（串口登录时用）；其他设备可不填。")
    add_note(ws, r + 6, "旧密码 = 初始/出厂密码（如 admin 的出厂密码）；登录密码 = 改密后的新密码。")
    add_note(ws, r + 7, "密码按你自己的设备环境填，程序不会写死任何密码。")
    add_note(ws, r + 8, "示例行（黄色）仅作参考，填写时请删除或覆盖。")

    set_widths(ws, [8, 16, 14, 12, 12, 14, 10, 12, 14, 16, 24])

    reserve_data_rows(ws, 8, 30)

    # 下拉
    add_dropdown(ws, "C", SUPPORTED_MODELS)
    add_dropdown(ws, "D", SUPPORTED_ROLES)

    return ws


# Sheet 2：接口配置
def create_interfaces_sheet(wb):
    ws = wb.create_sheet("接口配置")
    headers = ["设备名", "接口名", "模式", "VLAN", "IP 地址", "掩码/前缀",
               "描述", "对端设备", "对端接口", "STP", "聚合组"]
    ws.append(headers)
    style_header(ws, len(headers))

    examples = [
        ["ACC1", "Ethernet0/0/1", "access", "20", "", "", "to-PC1", "PC1", "Ethernet0/0/1", "", ""],
        ["ACC1", "GigabitEthernet0/0/1", "trunk", "20,30", "", "", "to-CORE1", "CORE1", "GigabitEthernet0/0/2", "", ""],
        ["CORE1", "GigabitEthernet0/0/2", "trunk", "20,30", "", "", "to-ACC1", "ACC1", "GigabitEthernet0/0/1", "", ""],
        ["CORE1", "GigabitEthernet0/0/3", "trunk", "20,30,40", "", "", "to-CORE2", "CORE2", "GigabitEthernet0/0/3", "disable", ""],
        ["CORE1", "Vlanif20", "l3", "", "192.168.20.252", "255.255.255.0", "RD-gateway", "", "", "", ""],
        ["R1", "GigabitEthernet0/0/0", "l3", "", "202.100.1.2", "255.255.255.252", "to-ISP", "ISP", "GigabitEthernet0/0/0", "", ""],
        ["CORE1", "Eth-Trunk1", "trunk", "20,30", "", "", "to-CORE2(agg)", "", "", "", ""],
        ["CORE1", "GigabitEthernet0/0/4", "trunk", "20,30", "", "", "to-CORE2(agg member)", "CORE2", "GigabitEthernet0/0/4", "", "Eth-Trunk1"],
    ]
    # 示例不再写进主表，统一收集到「填写示例」Sheet
    _EXAMPLES[ws.title] = (list(headers), [list(r) for r in examples])

    r = 2
    add_note(ws, r, "【接口配置】一接口一行。设备名必须在「设备清单」中存在。")
    add_note(ws, r + 1, "模式：access（接终端）/ trunk（接交换机）/ l3（三层口，含 Vlanif）")
    add_note(ws, r + 2, "VLAN：access 填单个号如 20；trunk 填多个用逗号如 20,30")
    add_note(ws, r + 3, "IP/掩码：只在 l3 模式填。掩码可写 255.255.255.0 或 24")
    add_note(ws, r + 4, "对端设备/对端接口：用于生成拓扑连线。两边必须互相声明（对称校验）。")
    add_note(ws, r + 5, "接口名必须是该型号真实存在的口。参考「型号接口说明」Sheet。")
    add_note(ws, r + 6, "【聚合组（V2.0）】成员口填聚合口名（如 Eth-Trunk1）；聚合口本身也写一行（接口名=Eth-Trunk1, 模式=trunk/l3）")
    add_note(ws, r + 7, "STP：留空=保持默认（参与STP）；填 disable=该口关闭STP（VRRP心跳口必须填 disable）")

    set_widths(ws, [14, 26, 10, 12, 18, 18, 18, 14, 22, 10])

    reserve_data_rows(ws, 10, 30)

    add_dropdown(ws, "C", ["access", "trunk", "l3"])
    add_dropdown(ws, "J", ["enable", "disable"])

    return ws


# Sheet 3：VLAN 规划
def create_vlans_sheet(wb):
    ws = wb.create_sheet("VLAN规划")
    headers = ["设备名", "VLAN ID", "描述"]
    ws.append(headers)
    style_header(ws, len(headers))

    examples = [
        ["ACC1", 20, "研发部"],
        ["ACC1", 30, "办公区"],
        ["CORE1", 20, "研发部"],
        ["CORE1", 30, "办公区"],
        ["CORE1", 40, "财务部"],
    ]
    # 示例不再写进主表，统一收集到「填写示例」Sheet
    _EXAMPLES[ws.title] = (list(headers), [list(r) for r in examples])

    r = 2
    add_note(ws, r, "【VLAN 规划】一台设备的每个 VLAN 一行。")
    add_note(ws, r + 1, "描述用 description 命令（不是 name，实测 description 优先级更高）。")
    add_note(ws, r + 2, "接口配置里引用的 VLAN 必须在这里先定义。")

    set_widths(ws, [14, 10, 24])

    reserve_data_rows(ws, 3, 30)
    return ws


# Sheet 4：VRRP 配置
def create_vrrp_sheet(wb):
    ws = wb.create_sheet("VRRP配置")
    headers = ["设备名", "Vlanif 接口", "VRID", "虚拟 IP", "优先级"]
    ws.append(headers)
    style_header(ws, len(headers))

    examples = [
        ["CORE1", "Vlanif20", 20, "192.168.20.254", 120],
        ["CORE2", "Vlanif20", 20, "192.168.20.254", 100],
        ["CORE1", "Vlanif30", 30, "192.168.30.254", 120],
        ["CORE2", "Vlanif30", 30, "192.168.30.254", 100],
    ]
    # 示例不再写进主表，统一收集到「填写示例」Sheet
    _EXAMPLES[ws.title] = (list(headers), [list(r) for r in examples])

    r = 2
    add_note(ws, r, "【VRRP 配置】同组的设备 VRID 必须相同，虚拟 IP 必须相同。")
    add_note(ws, r + 1, "优先级：默认 100。数值大的成为 Master。范围 1-254。")
    add_note(ws, r + 2, "虚拟 IP 必须与 Vlanif 的实 IP 在同一网段。")
    add_note(ws, r + 3, "不需要 VRRP 时可留空此 Sheet。")

    set_widths(ws, [14, 16, 10, 18, 10])

    reserve_data_rows(ws, 5, 30)
    return ws


# Sheet 5：路由配置
def create_routes_sheet(wb):
    ws = wb.create_sheet("路由配置")
    headers = ["设备名", "目的网段", "掩码", "下一跳", "类型"]
    ws.append(headers)
    style_header(ws, len(headers))

    examples = [
        ["CORE1", "0.0.0.0", "0.0.0.0", "10.0.1.1", "default"],
        ["R1", "0.0.0.0", "0.0.0.0", "202.100.1.1", "default"],
        ["R1", "192.168.0.0", "255.255.0.0", "10.0.0.2", "static"],
        ["ISP", "192.168.0.0", "255.255.0.0", "202.100.1.2", "static"],
    ]
    # 示例不再写进主表，统一收集到「填写示例」Sheet
    _EXAMPLES[ws.title] = (list(headers), [list(r) for r in examples])

    r = 2
    add_note(ws, r, "【路由配置】一条路由一行。")
    add_note(ws, r + 1, "类型：static（静态）/ default（默认路由 0.0.0.0/0）")
    add_note(ws, r + 2, "下一跳必须在设备已配置的直连网段内（会校验）。")
    add_note(ws, r + 3, "不需要静态路由时可留空此 Sheet。")

    set_widths(ws, [14, 18, 18, 18, 10])

    reserve_data_rows(ws, 5, 30)
    add_dropdown(ws, "E", ["static", "default"])
    return ws


# Sheet 6：ACL 配置
def create_acls_sheet(wb):
    ws = wb.create_sheet("ACL配置")
    headers = ["设备名", "ACL 编号", "规则序号", "动作", "源地址", "通配符", "描述"]
    ws.append(headers)
    style_header(ws, len(headers))

    examples = [
        ["R1", 2000, 5, "permit", "192.168.0.0", "0.0.255.255", "NAT 匹配内网"],
    ]
    # 示例不再写进主表，统一收集到「填写示例」Sheet
    _EXAMPLES[ws.title] = (list(headers), [list(r) for r in examples])

    r = 2
    add_note(ws, r, "【ACL 配置】一条规则一行。")
    add_note(ws, r + 1, "ACL 编号：2000-2999 是基本 ACL（只匹配源），3000-3999 是高级 ACL。")
    add_note(ws, r + 2, "通配符（反掩码）：0 表示必须匹配，255 表示不关心。")
    add_note(ws, r + 3, "例：192.168.0.0/16 的反掩码是 0.0.255.255")
    add_note(ws, r + 4, "不需要 ACL 时可留空此 Sheet。")

    set_widths(ws, [14, 12, 12, 10, 18, 18, 24])

    reserve_data_rows(ws, 7, 30)
    add_dropdown(ws, "D", ["permit", "deny"])
    return ws


# Sheet 7：安全策略
def create_policies_sheet(wb):
    ws = wb.create_sheet("安全策略")
    headers = ["设备名", "规则名", "源域", "目的域", "源地址",
               "目的地址", "服务", "动作"]
    ws.append(headers)
    style_header(ws, len(headers))

    examples = [
        ["FW1", "trust_to_untrust", "trust", "untrust", "any", "any", "any", "permit"],
        ["FW1", "trust_to_dmz", "trust", "dmz", "192.168.0.0/16", "10.0.3.0/24", "http,ftp,icmp", "permit"],
        ["FW1", "deny_fin_to_dmz", "trust", "dmz", "192.168.40.0/24", "10.0.3.0/24", "any", "deny"],
        ["FW1", "untrust_to_web", "untrust", "dmz", "any", "10.0.3.10/32", "http", "permit"],
        ["FW1", "deny_untrust_to_trust", "untrust", "trust", "any", "any", "any", "deny"],
    ]
    # 示例不再写进主表，统一收集到「填写示例」Sheet
    _EXAMPLES[ws.title] = (list(headers), [list(r) for r in examples])

    r = 2
    add_note(ws, r, "【安全策略】一条规则一行，仅防火墙设备用。")
    add_note(ws, r + 1, "顺序很重要：从上到下匹配，命中即停。精确规则（deny）要放在宽泛规则（permit）之前。")
    add_note(ws, r + 2, "源域/目的域：trust / untrust / dmz / local（必须小写）")
    add_note(ws, r + 3, "服务：any 表示全部；多个服务用逗号如 http,ftp,icmp")
    add_note(ws, r + 4, "无防火墙时可留空此 Sheet。")

    set_widths(ws, [12, 26, 12, 12, 20, 20, 20, 10])

    reserve_data_rows(ws, 8, 30)
    add_dropdown(ws, "C", ["trust", "untrust", "dmz", "local"])
    add_dropdown(ws, "D", ["trust", "untrust", "dmz", "local"])
    add_dropdown(ws, "H", ["permit", "deny"])
    return ws


# Sheet 8：安全域接口
def create_zones_sheet(wb):
    ws = wb.create_sheet("安全域接口")
    headers = ["设备名", "安全域", "接口名"]
    ws.append(headers)
    style_header(ws, len(headers))

    examples = [
        ["FW1", "untrust", "GigabitEthernet1/0/0"],
        ["FW1", "trust", "GigabitEthernet1/0/1"],
        ["FW1", "dmz", "GigabitEthernet1/0/3"],
    ]
    # 示例不再写进主表，统一收集到「填写示例」Sheet
    _EXAMPLES[ws.title] = (list(headers), [list(r) for r in examples])

    r = 2
    add_note(ws, r, "【安全域接口】把接口加入安全域，仅防火墙设备用。")
    add_note(ws, r + 1, "安全域必须小写：trust(85) / untrust(5) / dmz(50) / local(100)")
    add_note(ws, r + 2, "接口名必须是该防火墙真实存在的口（USG6000V 共 8 个）。")

    set_widths(ws, [12, 12, 26])

    reserve_data_rows(ws, 3, 30)
    add_dropdown(ws, "B", ["trust", "untrust", "dmz", "local"])
    return ws


# Sheet：STP 配置
def create_stp_sheet(wb):
    ws = wb.create_sheet("STP配置")
    headers = ["设备名", "STP 角色", "BPDU 保护", "边缘端口", "备注",
               "区域名", "修订级别", "实例映射"]
    ws.append(headers)
    style_header(ws, len(headers))

    examples = [
        ["CORE1", "root-primary", "否", "", "主根桥", "MSTPREGION", 0, "1:10,20;2:30,40"],
        ["CORE2", "root-secondary", "否", "", "备根桥", "MSTPREGION", 0, "1:10,20;2:30,40"],
        ["ACC1", "none", "是", "Ethernet0/0/1,Ethernet0/0/2", "接终端的口设为边缘端口", "MSTPREGION", 0, "1:10,20;2:30,40"],
        ["ACC2", "none", "是", "Ethernet0/0/1,Ethernet0/0/2", "", "MSTPREGION", 0, "1:10,20;2:30,40"],
        ["ACC3", "none", "是", "Ethernet0/0/1", "", "MSTPREGION", 0, "1:10,20;2:30,40"],
    ]
    _EXAMPLES[ws.title] = (list(headers), [list(r) for r in examples])

    r = 2
    add_note(ws, r, "【STP 配置】生成 stp root primary / root secondary / bpdu-protection / edged-port。")
    add_note(ws, r + 1, "STP 角色：root-primary（主根桥）/ root-secondary（备根桥）/ none（普通设备）")
    add_note(ws, r + 2, "BPDU 保护：填「是」生成 stp bpdu-protection，防止接入层被非法 BPDU 攻击。")
    add_note(ws, r + 3, "边缘端口：接终端的口（如 Ethernet0/0/1），多个用逗号分隔，生成 stp edged-port enable。")
    add_note(ws, r + 4, "只配一层无环路的设备（如单上行接入、DMZ-SW）可以不填此页。")
    add_note(ws, r + 5, "VRRP 心跳口不要设边缘端口，生成器会自动给它 stp disable。")
    add_note(ws, r + 6, "【MSTP（V2.0）】区域名 / 修订级别 / 实例映射：三列都填了才生成 MSTP 区域配置")
    add_note(ws, r + 7, "  区域名：所有交换机必须一致；实例映射写法 1:10,20;2:30,40（实例:VLAN列表）")
    add_note(ws, r + 8, "  修订级别：默认 0；同一区域内的设备必须一致（否则视为不同区域）")

    set_widths(ws, [14, 18, 12, 40, 24, 16, 10, 24])

    reserve_data_rows(ws, 5, 30)
    add_dropdown(ws, "B", ["root-primary", "root-secondary", "none"])
    add_dropdown(ws, "C", ["是", "否"])
    return ws


# Sheet 10：终端配置（PC / 服务器）
def create_terminals_sheet(wb):
    ws = wb.create_sheet("终端配置")
    headers = ["设备名", "IP 地址", "掩码", "网关", "DNS", "备注"]
    ws.append(headers)
    style_header(ws, len(headers))

    examples = [
        ["PC1", "192.168.20.10", "255.255.255.0", "192.168.20.254", "", "研发部终端"],
        ["PC3", "192.168.30.10", "255.255.255.0", "192.168.30.254", "", "办公区终端"],
        ["PC5", "192.168.40.10", "255.255.255.0", "192.168.40.254", "", "财务部终端"],
        ["WEB", "10.0.3.10", "255.255.255.0", "10.0.3.254", "", "DMZ Web 服务器"],
        ["FTP", "10.0.3.20", "255.255.255.0", "10.0.3.254", "", "DMZ FTP 服务器"],
    ]
    # 示例不再写进主表，统一收集到「填写示例」Sheet
    _EXAMPLES[ws.title] = (list(headers), [list(r) for r in examples])

    r = 2
    add_note(ws, r, "【终端配置】PC 和服务器（Server）的 IP 配置。交换机/路由器不要填在这里。")
    add_note(ws, r + 1, "这些设备的配置不在 cfg 文件里，而是直接写进 .topo 拓扑文件。")
    add_note(ws, r + 2, "网关填所在网段的网关地址（通常是 VRRP 虚拟 IP，如 192.168.20.254）。")
    add_note(ws, r + 3, "掩码既支持 255.255.255.0，也支持 24 这种前缀写法。")
    add_note(ws, r + 4, "服务器的 HTTP / FTP 服务开关无法通过文件配置，需在 eNSP 界面手动启动。")

    set_widths(ws, [14, 18, 18, 18, 14, 22])

    reserve_data_rows(ws, 6, 30)
    return ws


# Sheet 11：NAT 配置
def create_nat_sheet(wb):
    ws = wb.create_sheet("NAT配置")
    headers = ["设备名", "NAT 类型", "ACL 编号", "出接口",
               "协议", "公网端口", "内网 IP", "内网端口", "备注"]
    ws.append(headers)
    style_header(ws, len(headers))

    examples = [
        ["R1", "easyip", 2000, "GigabitEthernet0/0/0", "", "", "", "", "内网访问外网"],
        ["R1", "server", "", "GigabitEthernet0/0/0", "tcp", 80, "10.0.3.10", 80, "公网访问 WEB"],
        ["R1", "server", "", "GigabitEthernet0/0/0", "tcp", 21, "10.0.3.20", 21, "公网访问 FTP"],
    ]
    # 示例不再写进主表，统一收集到「填写示例」Sheet
    _EXAMPLES[ws.title] = (list(headers), [list(r) for r in examples])

    r = 2
    add_note(ws, r, "【NAT 配置】一条规则一行。通常配在边界路由器（R1）上。")
    add_note(ws, r + 1, "easyip（源 NAT）：填 ACL 编号 + 出接口，内网就能访问外网。")
    add_note(ws, r + 2, "server（目的 NAT）：填协议 + 公网端口 + 内网IP + 内网端口，外网就能访问服务器。")
    add_note(ws, r + 3, "easyip 的 ACL 一般写成：acl 2000 / rule permit source 192.168.0.0 0.0.255.255（见 ACL 配置页）")
    add_note(ws, r + 4, "server 的 global 地址自动用出接口 IP（current-interface），不需要另填公网 IP。")
    add_note(ws, r + 5, "不需要 NAT 时可留空此 Sheet。")

    set_widths(ws, [12, 12, 12, 26, 10, 12, 18, 12, 24])

    reserve_data_rows(ws, 9, 30)
    add_dropdown(ws, "B", ["easyip", "server"])
    add_dropdown(ws, "E", ["tcp", "udp"])
    return ws


# Sheet 15（V2.0）：DHCP配置
def create_dhcp_sheet(wb):
    """DHCP 配置（V2.0 新增，可选）—— 每行一个地址池"""
    ws = wb.create_sheet("DHCP配置")
    headers = ["设备名", "地址池名", "网段", "掩码", "网关", "DNS", "租期（天）", "备注"]
    ws.append(headers)
    style_header(ws, len(headers))

    examples = [
        ["CORE1", "pool-110", "192.168.110.0", "255.255.255.0", "192.168.110.254", "8.8.8.8", 1, "研发 DHCP"],
        ["R1", "pool-10", "10.0.10.0", "255.255.255.0", "10.0.10.254", "", 1, "路由器 DHCP"],
    ]
    _EXAMPLES[ws.title] = (list(headers), [list(r) for r in examples])

    r = 2
    add_note(ws, r, "【DHCP配置】V2.0 新增，可选。每行一个地址池，程序生成 ip pool + 在 Vlanif 下加 dhcp select global。")
    add_note(ws, r + 1, "设备名：交换机（Vlanif 接口）或路由器")
    add_note(ws, r + 2, "地址池名：如 pool-110（英文/数字，全局唯一）")
    add_note(ws, r + 3, "网段 + 掩码：地址池网段，如 192.168.110.0 / 255.255.255.0")
    add_note(ws, r + 4, "网关：通常是该 Vlanif 的 IP（如 192.168.110.254）")
    add_note(ws, r + 5, "DNS：可选；租期（天）：默认 1")
    add_note(ws, r + 6, "留空此 Sheet = 不做 DHCP（终端 IP 手工填，见「终端配置」）")

    set_widths(ws, [12, 14, 18, 16, 16, 14, 12, 24])
    reserve_data_rows(ws, 9, 20)
    return ws


# Sheet 16（V2.0）：OSPF配置
def create_ospf_sheet(wb):
    """OSPF 配置（V2.0 新增，可选）—— 每行一个 设备+区域+宣告网段"""
    ws = wb.create_sheet("OSPF配置")
    headers = ["设备名", "进程号", "区域", "宣告网段", "Router ID", "备注"]
    ws.append(headers)
    style_header(ws, len(headers))

    examples = [
        ["R1", 1, "0", "10.0.0.0/30", "1.1.1.1", "R1 OSPF area0"],
        ["FW1", 1, "0", "10.0.0.0/30", "2.2.2.2", "防火墙 OSPF"],
    ]
    _EXAMPLES[ws.title] = (list(headers), [list(r) for r in examples])

    r = 2
    add_note(ws, r, "【OSPF配置】V2.0 新增，可选。每行 = 设备 + 区域 + 一条 network 宣告。")
    add_note(ws, r + 1, "设备名：路由器（AR2220）或防火墙（USG6000V）")
    add_note(ws, r + 2, "进程号：默认 1；区域：默认 0（写 0 → 0.0.0.0）")
    add_note(ws, r + 3, "宣告网段：带前缀长度（如 10.0.0.0/30）→ 自动算通配符 0.0.0.3")
    add_note(ws, r + 4, "Router ID：一般填该设备的 LoopBack0 地址；同一设备只填一行即可（其他行留空）")
    add_note(ws, r + 5, "留空此 Sheet = 全静态路由（老方案行为不变）")

    set_widths(ws, [14, 8, 10, 20, 14, 24])
    reserve_data_rows(ws, 8, 20)
    return ws


# Sheet 10：验证清单
def create_topo_zones_sheet(wb):
    """分区规划（可选）—— 留空则按角色自动推断"""
    ws = wb.create_sheet("分区规划")
    headers = ["分区名称", "颜色", "包含设备（逗号分隔）"]
    ws.append(headers)
    style_header(ws, len(headers))

    examples = [
        ["OUTSIDE / ISP", "isp", "ISP"],
        ["TRUST 核心", "trust", "R1,FW1,CORE1,CORE2"],
        ["接入层", "access", "ACC1,ACC2,ACC3,PC1,PC2,PC3,PC4,PC5"],
        ["DMZ", "dmz", "DMZ-SW,WEB,FTP"],
    ]
    _EXAMPLES[ws.title] = (list(headers), [list(r) for r in examples])

    r = 2
    add_note(ws, r, "【分区规划】可选。留空整张表 = 按设备角色自动推断分区。")
    add_note(ws, r + 1, "分区名称：显示在矩形左上角，如「TRUST 核心」")
    add_note(ws, r + 2, "颜色：isp（黄）/ trust（绿）/ access（青）/ dmz（深黄）/ untrust（红）")
    add_note(ws, r + 3, "包含设备：填「设备清单」里的设备名，多个用逗号分隔")
    add_note(ws, r + 4, "一个设备只能属于一个分区；未列出的设备不画进任何分区矩形")

    set_widths(ws, [18, 12, 60])

    reserve_data_rows(ws, 3, 30)
    add_dropdown(ws, "B", ["isp", "trust", "access", "dmz", "untrust"])

    return ws


def create_topo_notes_sheet(wb):
    """拓扑注释（可选）—— 留空则按数据自动推断"""
    ws = wb.create_sheet("拓扑注释")
    headers = ["设备名", "注释内容"]
    ws.append(headers)
    style_header(ws, len(headers))

    examples = [
        ["ISP", "LoopBack0: 8.8.8.8/32"],
        ["CORE1", "VRRP Master\nPriority 120"],
        ["PC1", "IP: 192.168.20.10/24\nGW: 192.168.20.254"],
    ]
    _EXAMPLES[ws.title] = (list(headers), [list(r) for r in examples])

    r = 2
    add_note(ws, r, "【拓扑注释】可选。留空整张表 = 按数据自动生成注释。")
    add_note(ws, r + 1, "设备名：填「设备清单」里的设备名")
    add_note(ws, r + 2, "注释内容：想显示在设备下方的文字。要换行就写 \\n")
    add_note(ws, r + 3, "自动规则：终端→IP/网关；VRRP→主备+优先级；有LoopBack→LoopBack地址；其余→前2个三层口")
    add_note(ws, r + 4, "填了就以你填的为准，覆盖自动生成")

    set_widths(ws, [14, 50])

    reserve_data_rows(ws, 2, 30)

    return ws


def create_verify_sheet(wb):
    ws = wb.create_sheet("验证清单")
    headers = ["序号", "验证项", "在哪台设备", "命令", "期望结果", "判定规则",
               "是否关键", "验证方式"]
    ws.append(headers)
    style_header(ws, len(headers))

    examples = [
        [1, "内网访问外网", "PC1", "ping 8.8.8.8", "5/5 通，0% 丢包", "packet_loss==0", "是", "自动"],
        [2, "跨 VLAN 通信", "PC1", "ping 192.168.30.10", "5/5 通，0% 丢包", "packet_loss==0", "是", "自动"],
        [3, "VRRP 主备", "CORE1", "display vrrp brief", "含 Master", "contains: Master", "是", "自动"],
        [4, "财务隔离", "PC5", "ping 10.0.3.10", "完全不通", "packet_loss==100", "是", "自动"],
        [5, "外网访问服务器", "ISP", "telnet 202.100.1.2 21", "220 开头", "contains: 220", "是", "自动"],
    ]
    # 示例不再写进主表，统一收集到「填写示例」Sheet
    _EXAMPLES[ws.title] = (list(headers), [list(r) for r in examples])

    r = 2
    add_note(ws, r, "【验证清单】配置完成后逐项验证。AI 设计时会自动填充这一页。")
    add_note(ws, r + 1, "判定规则支持的写法：")
    add_note(ws, r + 2, "  contains: XXX        → 输出包含 XXX")
    add_note(ws, r + 3, "  not_contains: XXX    → 输出不包含 XXX")
    add_note(ws, r + 4, "  regex: 正则表达式     → 正则匹配")
    add_note(ws, r + 5, "  packet_loss==0       → 丢包率等于 0")
    add_note(ws, r + 6, "  packet_loss==100     → 完全不通（用于验证隔离策略）")
    add_note(ws, r + 7, "  equals: XXX          → 输出完全等于 XXX")
    add_note(ws, r + 8, "  field: 列=值 列=值   → 按表格列名断言（锁定某一行），如 field: VRID=20 State=Master")
    add_note(ws, r + 9, "是否关键：关键项失败则整体判 FAIL；非关键项失败只记录不阻断。")
    add_note(ws, r + 10, "【验证方式】必须二选一：自动 / 人工")
    add_note(ws, r + 11, "  自动 = 程序通过串口下发命令、自动判定（只能用在有串口的设备上：交换机 / 路由器 / 防火墙）")
    add_note(ws, r + 12, "  人工 = 手在 eNSP 里点（PC 和服务器没有串口，永远只能人工）")
    add_note(ws, r + 13, "  留空 = 程序自动判断：设备填了串口号 → 自动；没填（PC/服务器）→ 人工")
    add_note(ws, r + 14, "★ 自动验证的前提：设备已启动、串口号在「设备清单」里填对。"
                         "没填串口的一律走人工，不能标「自动」")

    set_widths(ws, [8, 22, 14, 26, 22, 24, 10, 10])

    reserve_data_rows(ws, 8, 30)
    add_dropdown(ws, "G", ["是", "否"])
    add_dropdown(ws, "H", ["自动", "人工"])
    return ws


# Sheet 10：型号接口说明（只读参考）
def create_model_reference_sheet(wb):
    ws = wb.create_sheet("型号接口说明")
    headers = ["型号", "接口数量", "接口列表", "说明"]
    ws.append(headers)
    style_header(ws, len(headers))

    from core.models import MODEL_SLOTS
    for model, spec in MODEL_SLOTS.items():
        names = spec["cli_names"]
        short = ", ".join(names) if len(names) <= 5 else \
            ", ".join(names[:3]) + f", ... 共 {len(names)} 个"
        note = ""
        if model == "PC" or model == "Server":
            note = "接终端，无控制台（串口号填 0 或留空）"
        elif model == "USG6000V":
            note = "防火墙，接口写法与其他型号不同（枚举式）"
        elif model == "AR2220":
            note = "路由器，接口从 GE0/0/0 开始"
        elif model == "S5700":
            note = "24 口千兆交换机"
        elif model == "S3700":
            note = "22 个百兆 + 2 个千兆"
        ws.append([model, len(names), short, note])

    r = len(MODEL_SLOTS) + 3
    add_note(ws, r, "【型号接口说明】本页只读参考，不要修改。")
    add_note(ws, r + 1, "「接口配置」Sheet 里填的接口名必须与这里的接口列表一致。")

    set_widths(ws, [14, 10, 50, 40])

    # 这是只读参考页，不预留空行
    # 注意：freeze_panes=None 后 openpyxl 仍留着 selection pane="bottomLeft"，
    # 无 <pane> 元素却声明 pane → Excel 报「部分内容有问题」并尝试修复（sheet18 视图）
    ws.freeze_panes = None
    for _sel in ws.sheet_view.selection:
        _sel.pane = None
    return ws


# 主流程
# Sheet：填写示例（独立页，不参与解析）
def create_examples_sheet(wb):
    """把所有 Sheet 的示例数据集中到一个独立页，方便对照填写。

    主表保持空白，这样用户打开模板不会因为示例数据不完整而报错。
    """
    ws = wb.create_sheet("填写示例")

    r = 1
    ws.cell(row=r, column=1,
            value="本页只是示例，不参与解析。照着填到对应的 Sheet 即可。")
    ws.cell(row=r, column=1).font = Font(size=12, bold=True, color="C00000")
    r += 2

    for sheet_name, (headers, examples) in _EXAMPLES.items():
        # 小标题
        c = ws.cell(row=r, column=1, value=f"【{sheet_name}】")
        c.font = Font(bold=True, size=11, color="1F4E79")
        r += 1

        # 表头
        for j, h in enumerate(headers, 1):
            cell = ws.cell(row=r, column=j, value=h)
            cell.fill = HEADER_FILL
            cell.font = HEADER_FONT
            cell.border = THIN_BORDER
            cell.alignment = Alignment(horizontal="center", vertical="center")
        r += 1

        # 示例数据
        for row in examples:
            for j, v in enumerate(row, 1):
                cell = ws.cell(row=r, column=j, value=v)
                cell.fill = EXAMPLE_FILL
                cell.border = THIN_BORDER
            r += 1
        r += 1   # 空行分隔

    ws.column_dimensions["A"].width = 22
    for col in "BCDEFGHIJ":
        ws.column_dimensions[col].width = 18

# 统一各块宽度
    # 之前每个示例块只给自己的列填色，导致长短不一（截图里参差不齐）。
    # 这里把整页所有块补齐到同一列数（以最宽的块为准），视觉上对齐。
    max_col = max((len(h) for h, _ in _EXAMPLES.values()), default=1)
    max_col = max(max_col, 1)

    for row_cells in ws.iter_rows(min_row=1, max_row=ws.max_row,
                                  min_col=1, max_col=max_col):
        for cell in row_cells:
            if cell.value is None and cell.fill.fgColor.rgb not in (
                    "00000000", None):
                # 已有底色的行：补齐右侧空单元格
                pass

    # 逐行判断：如果该行有任意单元格有底纹/边框，就整行补齐到 max_col
    for r in range(1, ws.max_row + 1):
        has_style = False
        for c in range(1, max_col + 1):
            cell = ws.cell(row=r, column=c)
            if (cell.value is not None
                    or cell.fill.fgColor.rgb not in ("00000000", None, "0")):
                has_style = True
                break
        if not has_style:
            continue

        # 判断本行是不是数据行（有底纹）
        ref = ws.cell(row=r, column=1)
        is_data = ref.fill.fgColor.rgb == EXAMPLE_FILL.fgColor.rgb
        is_header = ref.fill.fgColor.rgb == HEADER_FILL.fgColor.rgb

        for c in range(1, max_col + 1):
            cell = ws.cell(row=r, column=c)
            if is_data:
                cell.fill = EXAMPLE_FILL
                cell.border = THIN_BORDER
            elif is_header:
                cell.fill = HEADER_FILL
                cell.font = HEADER_FONT
                cell.border = THIN_BORDER
                cell.alignment = Alignment(horizontal="center",
                                           vertical="center")

# 表头行加高，便于阅读
    for r in range(1, ws.max_row + 1):
        ref = ws.cell(row=r, column=1)
        if ref.fill.fgColor.rgb == HEADER_FILL.fgColor.rgb:
            ws.row_dimensions[r].height = 22
        elif ref.fill.fgColor.rgb == EXAMPLE_FILL.fgColor.rgb:
            ws.row_dimensions[r].height = 18

# 冻结首行
    ws.freeze_panes = "A2"

    return ws


def create_workbook(output_path):
    _EXAMPLES.clear()        # 每次生成前清空（多次调用时不残留）
    wb = Workbook()
    # 删除默认 sheet
    wb.remove(wb.active)

    create_devices_sheet(wb)
    create_interfaces_sheet(wb)
    create_vlans_sheet(wb)
    create_vrrp_sheet(wb)
    create_routes_sheet(wb)
    create_acls_sheet(wb)
    create_policies_sheet(wb)
    create_zones_sheet(wb)
    create_stp_sheet(wb)
    create_terminals_sheet(wb)
    create_nat_sheet(wb)
    create_dhcp_sheet(wb)
    create_ospf_sheet(wb)
    create_verify_sheet(wb)
    create_topo_zones_sheet(wb)        # 拓扑分区（可选）
    create_topo_notes_sheet(wb)        # 拓扑注释（可选）
    create_examples_sheet(wb)          # 示例集中页
    create_model_reference_sheet(wb)

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(output_path)
    print(f"✓ 模板已生成：{output_path}")
    print(f"  共 {len(wb.sheetnames)} 个 Sheet：")
    for i, name in enumerate(wb.sheetnames, 1):
        print(f"    {i}. {name}")
    return output_path


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "templates/网络配置模板.xlsx"
    base = Path(__file__).parent
    create_workbook(base / out)
