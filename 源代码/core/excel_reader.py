"""
Excel 读取器

把 Excel 的 9 个 Sheet 读成 NetworkModel。

设计原则：
1. 字段按「表头名」匹配，不按列号 —— 用户调整列顺序也能读
2. 空 Sheet / 不存在的 Sheet 自动跳过
3. 每行都记录 _source_row，供校验报错定位
4. 表头缺失时给出明确提示
"""

import sys
from pathlib import Path
from typing import Dict, Any

from openpyxl import load_workbook
from openpyxl.worksheet.worksheet import Worksheet

sys.path.insert(0, str(Path(__file__).parent.parent))
from core.models import (
    NatRule, TerminalConfig, StpConfig, DhcpPool, OspfConfig,
    Device, Interface, Vlan, VrrpConfig, RouteConfig,
    AclRule, SecurityPolicy, ZoneInterface, VerifyItem,
    NetworkModel, ValidationError,
    TopoZone, TopoNote,
)


# Sheet 名称（与模板一致）
SHEET_DEVICES = "设备清单"
SHEET_INTERFACES = "接口配置"
SHEET_VLANS = "VLAN规划"
SHEET_VRRP = "VRRP配置"
SHEET_ROUTES = "路由配置"
SHEET_ACLS = "ACL配置"
SHEET_POLICIES = "安全策略"
SHEET_ZONES = "安全域接口"
SHEET_STP = "STP配置"
SHEET_TERMINALS = "终端配置"
SHEET_NATS = "NAT配置"
SHEET_VERIFY = "验证清单"
SHEET_DHCP = "DHCP配置"             # V2.0 新增，可选
SHEET_OSPF = "OSPF配置"             # V2.4 新增，可选
SHEET_TOPO_ZONES = "分区规划"       # M4 可选
SHEET_TOPO_NOTES = "拓扑注释"       # M4 可选
SHEET_REFERENCE = "型号接口说明"   # 只读，不参与解析

# 可选 Sheet（不存在不报错）
OPTIONAL_SHEETS = {SHEET_VRRP, SHEET_ROUTES, SHEET_ACLS,
                   SHEET_POLICIES, SHEET_ZONES, SHEET_STP, SHEET_TERMINALS,
                   SHEET_NATS, SHEET_VERIFY, SHEET_DHCP, SHEET_OSPF,
                   SHEET_TOPO_ZONES, SHEET_TOPO_NOTES}


def _norm(v) -> str:
    """归一化单元格值：None → ''，去首尾空格"""
    if v is None:
        return ""
    return str(v).strip()


def _to_int(v, default=0) -> int:
    """转整数，失败返回默认值"""
    s = _norm(v)
    if not s:
        return default
    try:
        # 处理 "20.0" 这种情况
        f = float(s)
        return int(f)
    except (ValueError, TypeError):
        return default


def _read_header(ws: Worksheet) -> Dict[str, int]:
    """读表头，返回 {列名: 列索引(0-based)}"""
    header = {}
    for cell in ws[1]:
        if cell.value is not None:
            header[_norm(cell.value)] = cell.column - 1
    return header


def _get(row: tuple, header: Dict[str, int], name: str) -> Any:
    """按列名取值，列不存在返回 None"""
    idx = header.get(name)
    if idx is None or idx >= len(row):
        return None
    return row[idx]


def _iter_rows(ws: Worksheet, header: Dict[str, int]):
    """遍历数据行，返回 (行号, 值元组)

    跳过：
    - 第 1 行（表头）
    - 全空行
    - 说明行（内容以【开头，或只有第一列有内容且其余【已知数据列】全空）

    判定依据：只看「表头里存在的列」，不看整行。
    因为说明行是 merge 到第 1 列，其他列全 None；
    而数据行即使有空列，第一列（通常是主键）一定有值。
    """
    header_cols = sorted(header.values())      # 表头涉及的所有列索引
    if not header_cols:
        return
    first_col = header_cols[0]
    data_cols = header_cols[1:]                # 除首列外的数据列

    # 所有已知数据列的索引范围（表头覆盖到的最大列）
    max_header_col = max(header_cols) if header_cols else 0

    for row_num, row in enumerate(ws.iter_rows(min_row=2, values_only=True), 2):
        # 只判断「表头覆盖的列」是否全空。
        # 不能看整行 —— 模板的说明文字写在数据区右侧的独立列，
        # 如果按整行判断，说明行会因为右侧有字而被当成数据行，
        # 导致空模板被读成 N 台设备（踩过这个坑，）。
        header_vals = row[:max_header_col] if row else ()
        if all(v is None or str(v).strip() == "" for v in header_vals):
            continue

        # 取首列的值
        first_val = ""
        if first_col < len(row):
            first_val = _norm(row[first_col])

        # 说明行：首列内容以【开头
        if first_val.startswith("【"):
            continue

        # 说明行：首列有内容，但所有「数据列」全空
        # （数据行一定至少有一个数据列有值，否则这行没意义）
        other_has_value = False
        for ci in data_cols:
            if ci < len(row):
                v = row[ci]
                if v is not None and str(v).strip() != "":
                    other_has_value = True
                    break

        if first_val and not other_has_value:
            # 首列有值 + 其他数据列全空 = 说明行
            # 例外：如果首列本身是数字（可能是序号），不算说明行
            if not first_val.replace(".", "").isdigit():
                continue

        yield row_num, row


# 各 Sheet 解析

def parse_devices(ws: Worksheet, model: NetworkModel) -> None:
    header = _read_header(ws)
    required = ["设备名", "型号"]
    for req in required:
        if req not in header:
            model.errors.append(ValidationError(
                sheet=SHEET_DEVICES, row=1, column=req,
                message=f"缺少必需列「{req}」",
                suggestion=f"表头必须包含：{', '.join(required)}",
            ))
            return

    for row_num, row in _iter_rows(ws, header):
        raw_com = _norm(_get(row, header, "串口号"))
        raw_layer = _norm(_get(row, header, "配置层级"))
        dev = Device(
            seq=_to_int(_get(row, header, "序号")),
            name=_norm(_get(row, header, "设备名")),
            model=_norm(_get(row, header, "型号")),
            role=_norm(_get(row, header, "角色")) or "other",
            layer=_to_int(raw_layer, default=1),
            upstream=_norm(_get(row, header, "上游设备")),
            com_port=_to_int(raw_com, default=None),
            remark=_norm(_get(row, header, "备注")),
            # 登录凭据—— 可选列；没这两列则空
            username=_norm(_get(row, header, "登录账号")),
            old_password=_norm(_get(row, header, "旧密码")),
            password=_norm(_get(row, header, "登录密码")),
            _source_row=row_num,
            _raw_com_port=raw_com,
            _raw_layer=raw_layer,
        )
        model.devices.append(dev)


def parse_interfaces(ws: Worksheet, model: NetworkModel) -> None:
    header = _read_header(ws)
    required = ["设备名", "接口名"]
    for req in required:
        if req not in header:
            model.errors.append(ValidationError(
                sheet=SHEET_INTERFACES, row=1, column=req,
                message=f"缺少必需列「{req}」",
            ))
            return

    for row_num, row in _iter_rows(ws, header):
        itf = Interface(
            device=_norm(_get(row, header, "设备名")),
            name=_norm(_get(row, header, "接口名")),
            mode=_norm(_get(row, header, "模式")),
            vlan=_norm(_get(row, header, "VLAN")),
            ip=_norm(_get(row, header, "IP 地址")),
            mask=_norm(_get(row, header, "掩码/前缀")),
            description=_norm(_get(row, header, "描述")),
            peer_device=_norm(_get(row, header, "对端设备")),
            peer_interface=_norm(_get(row, header, "对端接口")),
            stp=_norm(_get(row, header, "STP")),
            aggregation=_norm(_get(row, header, "聚合组")),
            _source_row=row_num,
        )
        model.interfaces.append(itf)


def parse_vlans(ws: Worksheet, model: NetworkModel) -> None:
    header = _read_header(ws)
    if "设备名" not in header or "VLAN ID" not in header:
        model.errors.append(ValidationError(
            sheet=SHEET_VLANS, row=1, column="表头",
            message="缺少必需列：设备名 / VLAN ID",
        ))
        return

    for row_num, row in _iter_rows(ws, header):
        model.vlans.append(Vlan(
            device=_norm(_get(row, header, "设备名")),
            vlan_id=_to_int(_get(row, header, "VLAN ID")),
            description=_norm(_get(row, header, "描述")),
            _source_row=row_num,
        ))


def parse_vrrps(ws: Worksheet, model: NetworkModel) -> None:
    header = _read_header(ws)
    if "设备名" not in header:
        return
    for row_num, row in _iter_rows(ws, header):
        model.vrrps.append(VrrpConfig(
            device=_norm(_get(row, header, "设备名")),
            vlanif=_norm(_get(row, header, "Vlanif 接口")),
            vrid=_to_int(_get(row, header, "VRID")),
            virtual_ip=_norm(_get(row, header, "虚拟 IP")),
            priority=_to_int(_get(row, header, "优先级"), default=100),
            _source_row=row_num,
        ))


def parse_routes(ws: Worksheet, model: NetworkModel) -> None:
    header = _read_header(ws)
    if "设备名" not in header:
        return
    for row_num, row in _iter_rows(ws, header):
        model.routes.append(RouteConfig(
            device=_norm(_get(row, header, "设备名")),
            destination=_norm(_get(row, header, "目的网段")),
            mask=_norm(_get(row, header, "掩码")),
            next_hop=_norm(_get(row, header, "下一跳")),
            route_type=_norm(_get(row, header, "类型")) or "static",
            _source_row=row_num,
        ))


def parse_acls(ws: Worksheet, model: NetworkModel) -> None:
    header = _read_header(ws)
    if "设备名" not in header:
        return
    for row_num, row in _iter_rows(ws, header):
        model.acls.append(AclRule(
            device=_norm(_get(row, header, "设备名")),
            acl_number=_to_int(_get(row, header, "ACL 编号")),
            rule_id=_to_int(_get(row, header, "规则序号")),
            action=_norm(_get(row, header, "动作")) or "permit",
            source=_norm(_get(row, header, "源地址")),
            wildcard=_norm(_get(row, header, "通配符")),
            description=_norm(_get(row, header, "描述")),
            _source_row=row_num,
        ))


def parse_policies(ws: Worksheet, model: NetworkModel) -> None:
    header = _read_header(ws)
    if "设备名" not in header:
        return
    for row_num, row in _iter_rows(ws, header):
        model.policies.append(SecurityPolicy(
            device=_norm(_get(row, header, "设备名")),
            rule_name=_norm(_get(row, header, "规则名")),
            source_zone=_norm(_get(row, header, "源域")),
            dest_zone=_norm(_get(row, header, "目的域")),
            source_addr=_norm(_get(row, header, "源地址")) or "any",
            dest_addr=_norm(_get(row, header, "目的地址")) or "any",
            service=_norm(_get(row, header, "服务")) or "any",
            action=_norm(_get(row, header, "动作")) or "permit",
            _source_row=row_num,
        ))


def parse_zones(ws: Worksheet, model: NetworkModel) -> None:
    header = _read_header(ws)
    if "设备名" not in header:
        return
    for row_num, row in _iter_rows(ws, header):
        model.zone_interfaces.append(ZoneInterface(
            device=_norm(_get(row, header, "设备名")),
            zone=_norm(_get(row, header, "安全域")),
            interface=_norm(_get(row, header, "接口名")),
            _source_row=row_num,
        ))


def parse_stp(ws: Worksheet, model: NetworkModel) -> None:
    header = _read_header(ws)
    if "设备名" not in header:
        return
    for row_num, row in _iter_rows(ws, header):
        model.stps.append(StpConfig(
            device=_norm(_get(row, header, "设备名")),
            stp_role=_norm(_get(row, header, "STP 角色")) or "none",
            bpdu_protection=_norm(_get(row, header, "BPDU 保护")) or "否",
            edged_ports=_norm(_get(row, header, "边缘端口")),
            remark=_norm(_get(row, header, "备注")),
            region_name=_norm(_get(row, header, "区域名")),
            revision=_to_int(_get(row, header, "修订级别"), 0) or 0,
            instance_map=_norm(_get(row, header, "实例映射")),
            _source_row=row_num,
        ))


def parse_terminals(ws: Worksheet, model: NetworkModel) -> None:
    header = _read_header(ws)
    if "设备名" not in header:
        return
    for row_num, row in _iter_rows(ws, header):
        model.terminals.append(TerminalConfig(
            device=_norm(_get(row, header, "设备名")),
            ip=_norm(_get(row, header, "IP 地址")),
            mask=_norm(_get(row, header, "掩码")),
            gateway=_norm(_get(row, header, "网关")),
            dns=_norm(_get(row, header, "DNS")),
            remark=_norm(_get(row, header, "备注")),
            _source_row=row_num,
        ))


def parse_nats(ws: Worksheet, model: NetworkModel) -> None:
    header = _read_header(ws)
    if "设备名" not in header:
        return
    for row_num, row in _iter_rows(ws, header):
        nat_type = _norm(_get(row, header, "NAT 类型")).lower()
        model.nats.append(NatRule(
            device=_norm(_get(row, header, "设备名")),
            nat_type=nat_type or "easyip",
            acl_number=_to_int(_get(row, header, "ACL 编号")),
            out_interface=_norm(_get(row, header, "出接口")),
            protocol=_norm(_get(row, header, "协议")).lower() or "tcp",
            global_port=_to_int(_get(row, header, "公网端口")),
            inside_ip=_norm(_get(row, header, "内网 IP")),
            inside_port=_to_int(_get(row, header, "内网端口")),
            remark=_norm(_get(row, header, "备注")),
            _source_row=row_num,
        ))


def parse_dhcp(ws: Worksheet, model: NetworkModel) -> None:
    """解析「DHCP配置」Sheet（V2.0 新增，可选）。

    一行一个地址池。列：设备名 / 地址池名 / 网段 / 掩码 / 网关 / DNS / 租期(天) / 备注
    """
    header = _read_header(ws)
    if "设备名" not in header or "地址池名" not in header:
        return
    for row_num, row in _iter_rows(ws, header):
        model.dhcp_pools.append(DhcpPool(
            device=_norm(_get(row, header, "设备名")),
            pool_name=_norm(_get(row, header, "地址池名")),
            network=_norm(_get(row, header, "网段")),
            mask=_norm(_get(row, header, "掩码")),
            gateway=_norm(_get(row, header, "网关")),
            dns=_norm(_get(row, header, "DNS")),
            lease_days=_to_int(_get(row, header, "租期（天）"), 1) or 1,
            remark=_norm(_get(row, header, "备注")),
            _source_row=row_num,
        ))


def parse_ospf(ws: Worksheet, model: NetworkModel) -> None:
    """解析「OSPF配置」Sheet（V2.4 新增，可选）。

    列：设备名 / 进程号 / 区域 / 宣告网段 / Router ID / 备注
    """
    header = _read_header(ws)
    if "设备名" not in header or "宣告网段" not in header:
        return
    for row_num, row in _iter_rows(ws, header):
        model.ospf_configs.append(OspfConfig(
            device=_norm(_get(row, header, "设备名")),
            process=_to_int(_get(row, header, "进程号"), 1) or 1,
            area=_norm(_get(row, header, "区域")) or "0",
            network=_norm(_get(row, header, "宣告网段")),
            router_id=_norm(_get(row, header, "Router ID")),
            remark=_norm(_get(row, header, "备注")),
            _source_row=row_num,
        ))


def parse_verify(ws: Worksheet, model: NetworkModel) -> None:
    header = _read_header(ws)
    if "验证项" not in header:
        return
    for row_num, row in _iter_rows(ws, header):
        critical_raw = _norm(_get(row, header, "是否关键"))
        model.verifies.append(VerifyItem(
            seq=_to_int(_get(row, header, "序号")),
            name=_norm(_get(row, header, "验证项")),
            device=_norm(_get(row, header, "在哪台设备")),
            command=_norm(_get(row, header, "命令")),
            expect=_norm(_get(row, header, "期望结果")),
            rule=_norm(_get(row, header, "判定规则")),
            critical=(critical_raw != "否"),
            method=_norm(_get(row, header, "验证方式")),
            _source_row=row_num,
        ))


# 主入口



# Sheet 13：分区规划（M4，可选）
def parse_topo_zones(ws: Worksheet, model: NetworkModel) -> None:
    """解析分区规划。整张表为空 = 让程序自动推断。"""
    header = _read_header(ws)
    if "分区名称" not in header or "包含设备（逗号分隔）" not in header:
        # 表头不对就跳过（这是可选表，不算错误）
        return

    valid_colors = {"isp", "trust", "access", "dmz", "untrust"}
    for row_num, row in _iter_rows(ws, header):
        label = _norm(_get(row, header, "分区名称"))
        members = _norm(_get(row, header, "包含设备（逗号分隔）"))
        if not label and not members:
            continue

        color = _norm(_get(row, header, "颜色")).lower() or "trust"
        if color not in valid_colors:
            model.errors.append(ValidationError(
                sheet=SHEET_TOPO_ZONES, row=row_num, column="颜色",
                message=f"颜色「{color}」不合法",
                suggestion="可选值：isp / trust / access / dmz / untrust",
            ))
            color = "trust"

        zone = TopoZone(label=label, color=color, members=members,
                        _source_row=row_num)

        # 成员必须是已存在的设备
        for name in zone.member_list:
            if model.get_device(name) is None:
                model.errors.append(ValidationError(
                    sheet=SHEET_TOPO_ZONES, row=row_num, column="包含设备",
                    message=f"设备「{name}」不在设备清单里",
                    suggestion="检查拼写，或先在「设备清单」里加上这台设备",
                ))
        model.topo_zones.append(zone)


# Sheet 14：拓扑注释（M4，可选）
def parse_topo_notes(ws: Worksheet, model: NetworkModel) -> None:
    """解析拓扑注释。整张表为空 = 让程序自动生成。"""
    header = _read_header(ws)
    if "设备名" not in header or "注释内容" not in header:
        return

    for row_num, row in _iter_rows(ws, header):
        dev = _norm(_get(row, header, "设备名"))
        text = _norm(_get(row, header, "注释内容"))
        if not dev and not text:
            continue

        if not dev:
            model.errors.append(ValidationError(
                sheet=SHEET_TOPO_NOTES, row=row_num, column="设备名",
                message="设备名为空",
                suggestion="填「设备清单」里已有的设备名",
            ))
            continue
        if model.get_device(dev) is None:
            model.errors.append(ValidationError(
                sheet=SHEET_TOPO_NOTES, row=row_num, column="设备名",
                message=f"设备「{dev}」不在设备清单里",
                suggestion="检查拼写，或先在「设备清单」里加上这台设备",
            ))
            continue

        model.topo_notes.append(TopoNote(device=dev, text=text,
                                         _source_row=row_num))


PARSERS = {
    SHEET_DEVICES: parse_devices,
    SHEET_INTERFACES: parse_interfaces,
    SHEET_VLANS: parse_vlans,
    SHEET_VRRP: parse_vrrps,
    SHEET_ROUTES: parse_routes,
    SHEET_ACLS: parse_acls,
    SHEET_POLICIES: parse_policies,
    SHEET_ZONES: parse_zones,
    SHEET_STP: parse_stp,
    SHEET_TERMINALS: parse_terminals,
    SHEET_NATS: parse_nats,
    SHEET_DHCP: parse_dhcp,
    SHEET_OSPF: parse_ospf,
    SHEET_VERIFY: parse_verify,
    SHEET_TOPO_ZONES: parse_topo_zones,
    SHEET_TOPO_NOTES: parse_topo_notes,
}


def read_excel(path) -> NetworkModel:
    """读取 Excel，返回 NetworkModel"""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Excel 文件不存在：{path}")

    model = NetworkModel()

    try:
        wb = load_workbook(path, data_only=True)
    except Exception as e:
        model.errors.append(ValidationError(
            sheet="(文件)", row=0, column="",
            message=f"无法打开 Excel：{e}",
            suggestion="确认文件不是正在被 Excel 独占，且格式为 .xlsx",
        ))
        return model

    # 必需 Sheet 检查
    for required in [SHEET_DEVICES, SHEET_INTERFACES, SHEET_VLANS]:
        if required not in wb.sheetnames:
            model.errors.append(ValidationError(
                sheet="(文件)", row=0, column="",
                message=f"缺少必需 Sheet「{required}」",
                suggestion=f"请使用模板生成：python make_template.py",
            ))

    # 逐个解析
    for sheet_name, parser in PARSERS.items():
        if sheet_name not in wb.sheetnames:
            if sheet_name not in OPTIONAL_SHEETS:
                continue
            continue
        ws = wb[sheet_name]
        try:
            parser(ws, model)
        except Exception as e:
            model.errors.append(ValidationError(
                sheet=sheet_name, row=0, column="",
                message=f"解析失败：{e}",
                suggestion="检查该 Sheet 的格式是否符合模板",
            ))

    wb.close()
    return model


if __name__ == "__main__":
    # 简单自测
    target = sys.argv[1] if len(sys.argv) > 1 else "templates/网络配置模板.xlsx"
    base = Path(__file__).parent.parent      # 项目根目录
    m = read_excel(base / target)

    print("=" * 60)
    print("读取结果")
    print("=" * 60)
    print(m.summary())
    print()
    if m.errors:
        print(m.error_report())
    else:
        print("✓ 无解析错误")
        print("\n设备列表：")
        for d in m.devices:
            print(f"  [{d._source_row}] {d.name:10s} {d.model:10s} "
                  f"role={d.role:10s} layer={d.layer} port={d.com_port}")
