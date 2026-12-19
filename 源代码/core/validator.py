"""
校验模块

21 条校验规则，每条都能定位到 Sheet + 行 + 列。

设计原则：
1. 一次性收集所有错误，不遇到第一个错就退出
2. 每条错误都带修复建议
3. 关键错误（阻断生成）和提示错误（警告）分开

阻断错误 → 程序不生成任何文件
警告 → 程序继续，但提示用户
"""

import sys
import ipaddress
import re
from pathlib import Path
from typing import List, Set, Dict

sys.path.insert(0, str(Path(__file__).parent.parent))
from core.models import (
    NetworkModel, ValidationError,
    SUPPORTED_MODELS, SUPPORTED_ROLES, SUPPORTED_IF_MODES,
    SUPPORTED_ZONES, MODEL_SLOTS, get_cli_names,
)

# 设备名合法字符：字母、数字、下划线、连字符（VRP 允许连字符）
DEVICE_NAME_RE = re.compile(r'^[A-Za-z0-9_-]+$')


# 工具函数

def is_valid_ip(ip: str) -> bool:
    """IP 格式是否合法"""
    try:
        ipaddress.IPv4Address(ip)
        return True
    except (ipaddress.AddressValueError, ValueError):
        return False


def normalize_mask(mask: str) -> str:
    """把掩码归一化：支持 "24" / "255.255.255.0" / "/24" 三种写法"""
    m = mask.strip().lstrip("/")
    if not m:
        return ""
    # 纯数字 -> 前缀长度
    if m.isdigit():
        n = int(m)
        if 0 <= n <= 32:
            try:
                return str(ipaddress.IPv4Network(f"0.0.0.0/{n}").netmask)
            except Exception:
                return ""
        return ""
    # 点分十进制
    if is_valid_ip(m):
        return m
    return ""


def parse_network(ip: str, mask: str):
    """返回 IPv4Network 或 None"""
    m = normalize_mask(mask)
    if not m or not is_valid_ip(ip):
        return None
    try:
        return ipaddress.IPv4Network(f"{ip}/{m}", strict=False)
    except Exception:
        return None


def is_same_subnet(ip1: str, mask1: str, ip2: str) -> bool:
    """ip2 是否与 ip1 在同一网段"""
    net = parse_network(ip1, mask1)
    if not net or not is_valid_ip(ip2):
        return False
    try:
        return ipaddress.IPv4Address(ip2) in net
    except Exception:
        return False


def _mask_to_bits(mask: str):
    """掩码 → 前缀位数。支持 24 / 255.255.255.0 / /24。失败返回 None"""
    m = normalize_mask(mask)
    if not m:
        return None
    try:
        return ipaddress.IPv4Network(f"0.0.0.0/{m}").prefixlen
    except Exception:
        return None


def _same_subnet(ip1: str, ip2: str, bits: int) -> bool:
    """两 IP 在 /bits 网段内是否同网段"""
    try:
        net = ipaddress.IPv4Network(f"{ip1}/{bits}", strict=False)
        return ipaddress.IPv4Address(ip2) in net
    except Exception:
        return False


def _guess_gateway(ip: str, bits: int) -> str:
    """根据 IP 和前缀猜一个网关地址（网段最后一个可用地址）"""
    try:
        net = ipaddress.IPv4Network(f"{ip}/{bits}", strict=False)
        # 可用地址里取倒数第二个（.254 这种）
        hosts = list(net.hosts())
        return str(hosts[-2]) if len(hosts) >= 2 else str(hosts[-1])
    except Exception:
        return "网段的网关地址"


# 校验规则



def _err(model, sheet, row, column, message, suggestion=""):
    """加一条校验错误（集中构造 ValidationError，避免到处重复五段参数）"""
    model.errors.append(ValidationError(
        sheet=sheet, row=row, column=column,
        message=message, suggestion=suggestion,
    ))


def validate(model: NetworkModel) -> NetworkModel:
    """执行全部校验，错误写入 model.errors"""
    # 清空旧错误（可能有解析阶段的）
    parse_errors = list(model.errors)
    model.errors = []

# 设备清单校验
    _check_device_required(model)

    # 设备清单为空时直接返回：继续检查接口/路由/VLAN 只会产生大量
    # 「设备不存在」的连锁噪音，淹没真正的原因（踩过这个坑）。
    if not model.devices:
        model.errors.extend(parse_errors)
        return model
    _check_device_name_unique(model)
    _check_device_name_format(model)
    _check_device_model(model)
    _check_device_role(model)
    _check_device_layer(model)
    _check_device_upstream(model)
    _check_device_cycle(model)
    _check_console_port(model)

# 接口配置校验
    _check_interface_device_exists(model)
    _check_interface_name_exists(model)
    _check_interface_duplicate(model)
    _check_interface_ip(model)
    _check_interface_mode(model)
    _check_interface_vlan(model)
    _check_interface_peer(model)
    _check_link_symmetry(model)

# 链路聚合校验（V2.0 新增）
    _check_aggregation(model)

# OSPF 校验（V2.0 新增）
    _check_ospf(model)

# STP 校验（V2.0 补）
    _check_stp(model)

# VRRP 校验
    _check_vrrp(model)

# 路由校验
    _check_routes(model)

# 安全策略校验
    _check_policies(model)
    _check_zone_interfaces(model)

# ACL 校验
    _check_acls(model)

# 终端配置校验
    _check_terminals(model)

# NAT 配置校验
    _check_nats(model)

# DHCP 配置校验（V2.0 新增）
    _check_dhcp(model)

# 验证清单校验
    _check_verifies(model)

    # 恢复解析错误
    model.errors = parse_errors + model.errors
    return model


# 设备清单

def _check_device_required(model: NetworkModel):
    """规则 2：设备名、型号非空"""
    if not model.devices:
        _err(model, "设备清单", 0, "", "还没有填写任何设备", "请在「设备清单」Sheet 从第 2 行开始填设备；"
                        "不确定怎么填可参考「填写示例」Sheet")
        return

    for d in model.devices:
        if not d.name:
            _err(model, "设备清单", d._source_row, "设备名", "设备名为空", "每台设备必须有名称，如 CORE1")
        if not d.model:
            _err(model, "设备清单", d._source_row, "型号", "型号为空", f"必须填写型号，可选：{', '.join(SUPPORTED_MODELS)}")


def _check_device_name_unique(model: NetworkModel):
    """规则 1：设备名唯一"""
    seen: Dict[str, int] = {}
    for d in model.devices:
        if not d.name:
            continue
        if d.name in seen:
            _err(model, "设备清单", d._source_row, "设备名", f'设备名 "{d.name}" 重复（首次出现在第 {seen[d.name]} 行）', "每台设备的名称必须唯一")
        else:
            seen[d.name] = d._source_row


def _check_device_name_format(model: NetworkModel):
    """规则 3：设备名只允许字母/数字/下划线/连字符"""
    for d in model.devices:
        if not d.name:
            continue
        if not DEVICE_NAME_RE.match(d.name):
            _err(model, "设备清单", d._source_row, "设备名", f'设备名 "{d.name}" 含非法字符', "只允许字母、数字、下划线、连字符")


def _check_device_model(model: NetworkModel):
    """规则 4：型号在白名单内"""
    for d in model.devices:
        if not d.model:
            continue
        if d.model not in SUPPORTED_MODELS:
            _err(model, "设备清单", d._source_row, "型号", f'型号 "{d.model}" 不支持', f"可选：{' / '.join(SUPPORTED_MODELS)}")


def _check_device_role(model: NetworkModel):
    """规则：角色合法"""
    for d in model.devices:
        if d.role and d.role not in SUPPORTED_ROLES:
            _err(model, "设备清单", d._source_row, "角色", f'角色 "{d.role}" 无效', f"可选：{' / '.join(SUPPORTED_ROLES)}")


def _check_device_layer(model: NetworkModel):
    """规则 5：配置层级必须是 ≥ 1 的整数"""
    for d in model.devices:
        raw = (d._raw_layer or "").strip()
        if raw and not raw.lstrip("-").isdigit():
            _err(model, "设备清单", d._source_row, "配置层级", f'配置层级 "{raw}" 必须是整数', "填 1、2、3……越小越先配置")
            continue
        if d.layer < 1:
            _err(model, "设备清单", d._source_row, "配置层级", f'配置层级 "{d.layer}" 无效', "必须是 ≥ 1 的整数，越小越先配置")


def _check_device_upstream(model: NetworkModel):
    """规则 6：上游设备必须存在"""
    names = set(model.get_device_names())
    for d in model.devices:
        if not d.upstream:
            continue
        if d.upstream not in names:
            _err(model, "设备清单", d._source_row, "上游设备", f'上游设备 "{d.upstream}" 在设备清单中不存在', f"检查拼写，或先在设备清单中添加该设备。当前已有：{', '.join(sorted(names))}")
        if d.upstream == d.name:
            _err(model, "设备清单", d._source_row, "上游设备", f'设备 "{d.name}" 的上游设备不能是自己', "")


def _check_device_cycle(model: NetworkModel):
    """规则 7：无循环依赖（DFS 检测）"""
    graph = {d.name: d.upstream for d in model.devices if d.upstream and d.name}

    WHITE, GRAY, BLACK = 0, 1, 2
    color = {name: WHITE for name in graph}
    path: List[str] = []
    reported = set()

    def dfs(node):
        if node not in color:
            return
        if color[node] == GRAY:
            # 找到环
            try:
                idx = path.index(node)
            except ValueError:
                return
            cycle = path[idx:] + [node]
            key = tuple(sorted(cycle))
            if key not in reported:
                reported.add(key)
                row = 0
                for d in model.devices:
                    if d.name == node:
                        row = d._source_row
                        break
                _err(model, "设备清单", row, "上游设备", f'检测到循环依赖：{" → ".join(cycle)}', "上游设备形成环，无法确定配置顺序。请检查是否互相指为上游")
            return
        if color[node] == BLACK:
            return

        color[node] = GRAY
        path.append(node)
        upstream = graph.get(node)
        if upstream:
            dfs(upstream)
        path.pop()
        color[node] = BLACK

    for name in list(graph.keys()):
        if color.get(name) == WHITE:
            dfs(name)


def _check_console_port(model: NetworkModel):
    """规则：需要控制台的设备必须填串口号，且不重复"""
    used: Dict[int, str] = {}
    for d in model.devices:
        spec = MODEL_SLOTS.get(d.model)

        # 先检查原始输入是否合法（避免 "abc" 被静默转成 0）
        raw = (d._raw_com_port or "").strip()
        if raw and raw not in ("0", "-"):
            if not raw.isdigit():
                _err(model, "设备清单", d._source_row, "串口号", f'串口号 "{raw}" 必须是数字', "留给需要控制台的设备填 2000-2099；PC/服务器留空或填 0")
                continue

        if not spec or not spec["has_console"]:
            continue
        if d.com_port is None or d.com_port == 0:
            _err(model, "设备清单", d._source_row, "串口号", f'设备 "{d.name}" ({d.model}) 需要串口号但未填写', "查询方法：eNSP 右键设备 → 设置 → 配置 → 串口号")
            continue
        if d.com_port in used:
            _err(model, "设备清单", d._source_row, "串口号", f'串口号 {d.com_port} 已被 "{used[d.com_port]}" 占用', "每个设备的串口号必须唯一")
        else:
            used[d.com_port] = d.name


# 接口配置

def _check_interface_device_exists(model: NetworkModel):
    """规则 8：接口所属设备必须存在"""
    names = set(model.get_device_names())
    for itf in model.interfaces:
        if not itf.device:
            _err(model, "接口配置", itf._source_row, "设备名", "设备名为空", "")
            continue
        if itf.device not in names:
            _err(model, "接口配置", itf._source_row, "设备名", f'设备 "{itf.device}" 在设备清单中不存在', "检查拼写，或先在「设备清单」中添加该设备")


def _check_interface_name_exists(model: NetworkModel):
    """规则 9：接口名必须在该型号中存在"""
    for itf in model.interfaces:
        dev = model.get_device(itf.device)
        if not dev or not itf.name:
            continue

        # Vlanif 特殊处理：不校验（VRP 允许任意 Vlanif）
        if itf.name.lower().startswith("vlanif"):
            continue
        # V2.3 链路聚合口 Eth-TrunkN：也不在型号接口表里，豁免
        if itf.name.lower().startswith("eth-trunk"):
            continue
        if itf.name.lower() in ("loopback0", "lo0"):
            continue

        valid_names = get_cli_names(dev.model)
        if not valid_names:
            continue

        if itf.name not in valid_names:
            # 给出相似建议
            similar = [n for n in valid_names if itf.name.lower() in n.lower()][:3]
            hint = f"，可能是：{', '.join(similar)}" if similar else ""
            _err(model, "接口配置", itf._source_row, "接口名", f'型号 {dev.model} 没有接口 "{itf.name}"（该型号共 {len(valid_names)} 个口）{hint}', f"合法接口：{', '.join(valid_names[:5])}"
                           + (f" ...共 {len(valid_names)} 个" if len(valid_names) > 5 else ""))


def _check_interface_duplicate(model: NetworkModel):
    """规则 10：同一设备同一接口只配一次"""
    seen: Dict[tuple, int] = {}
    for itf in model.interfaces:
        if not itf.device or not itf.name:
            continue
        key = (itf.device, itf.name.lower())
        if key in seen:
            _err(model, "接口配置", itf._source_row, "接口名", f'{itf.device} 的 {itf.name} 重复配置（首次在第 {seen[key]} 行）', "同一接口只能配置一次，请合并到一行")
        else:
            seen[key] = itf._source_row


def _check_interface_ip(model: NetworkModel):
    """规则 11/12：IP 和掩码格式"""
    for itf in model.interfaces:
        if not itf.ip:
            continue
        if not is_valid_ip(itf.ip):
            _err(model, "接口配置", itf._source_row, "IP 地址", f'IP "{itf.ip}" 格式错误', "正确格式如 192.168.1.1")
            continue
        if not itf.mask:
            _err(model, "接口配置", itf._source_row, "掩码/前缀", f'接口 {itf.device} {itf.name} 配了 IP 但没填掩码', "掩码可写 255.255.255.0 或 24")
        elif not normalize_mask(itf.mask):
            _err(model, "接口配置", itf._source_row, "掩码/前缀", f'掩码 "{itf.mask}" 无效', "支持 24 / 255.255.255.0 / /24 三种写法")


def _check_interface_mode(model: NetworkModel):
    """规则：接口模式合法 + 与 IP 的一致性"""
    for itf in model.interfaces:
        if itf.mode and itf.mode not in SUPPORTED_IF_MODES:
            _err(model, "接口配置", itf._source_row, "模式", f'模式 "{itf.mode}" 无效', f"可选：{' / '.join(SUPPORTED_IF_MODES)}")
        # 有二层模式但配了 IP
        if itf.mode in ("access", "trunk") and itf.ip:
            _err(model, "接口配置", itf._source_row, "IP 地址", f'{itf.device} {itf.name} 是 {itf.mode} 模式，不能配 IP', "二层口请留空 IP；需要三层请把模式改为 l3")
        # 三层模式但填了 VLAN
        if itf.mode == "l3" and itf.vlan:
            _err(model, "接口配置", itf._source_row, "VLAN", f'{itf.device} {itf.name} 是 l3 模式，不需要填 VLAN（当前为 "{itf.vlan}"）', "三层口请清空 VLAN 列")


def _check_interface_vlan(model: NetworkModel):
    """规则 13：接口引用的 VLAN 必须先在 VLAN 规划中定义

    例外：VLAN 1 是华为设备的默认 VLAN，任何交换机出厂就存在，
          不需要在「VLAN规划」里定义（也不能删除）。
    """
    # 收集每台设备已定义的 VLAN
    defined: Dict[str, Set[int]] = {}
    for v in model.vlans:
        defined.setdefault(v.device, set()).add(v.vlan_id)

    # 出厂默认就存在的 VLAN，无需定义
    BUILTIN_VLANS = {1}

    for itf in model.interfaces:
        # （P-08）：VlanifNNN 也要校验 —— 设备上 interface VlanifNNN
        # 需要 VLAN NNN 存在（方案A 就栽在 Vlanif200 配了但 VLAN 200 没规划，
        # 设备报 Error: The VLAN does not exist.）
        if itf.name and itf.name.lower().startswith("vlanif"):
            digits = itf.name[len("vlanif"):].strip()
            if digits.isdigit():
                vid = int(digits)
                if vid not in BUILTIN_VLANS:
                    dev_vlans = defined.get(itf.device, set())
                    if vid not in dev_vlans:
                        _err(model, "接口配置", itf._source_row, "接口名", f'{itf.device} 的 {itf.name} 需要 VLAN {vid}，'
                                     f'但「VLAN规划」里没有定义', f"在 VLAN规划 Sheet 添加一行：设备名={itf.device}, "
                                        f"VLAN ID={vid}；或删掉这个 Vlanif 接口")
            continue

        if itf.mode not in ("access", "trunk"):
            continue
        for vid in itf.vlan_list:
            if vid in BUILTIN_VLANS:
                continue
            dev_vlans = defined.get(itf.device, set())
            if vid not in dev_vlans:
                _err(model, "接口配置", itf._source_row, "VLAN", f'{itf.device} 引用的 VLAN {vid} 未在「VLAN规划」中定义', f"在 VLAN规划 Sheet 添加一行：设备名={itf.device}, VLAN ID={vid}")


def _check_interface_peer(model: NetworkModel):
    """规则 14：对端设备必须存在"""
    names = set(model.get_device_names())
    for itf in model.interfaces:
        if not itf.peer_device:
            continue
        if itf.peer_device not in names:
            _err(model, "接口配置", itf._source_row, "对端设备", f'对端设备 "{itf.peer_device}" 不存在', "检查拼写，或先在设备清单中添加")


def _check_link_symmetry(model: NetworkModel):
    """规则 15：连线必须对称（A 连 B 的口，B 必须也连 A 的口）"""
    # 建立 (设备, 接口) -> (对端设备, 对端接口)
    links: Dict[tuple, tuple] = {}
    # 同时记录每一行的行号，用于报错定位
    rows: Dict[tuple, int] = {}
    for itf in model.interfaces:
        if itf.peer_device and itf.peer_interface:
            links[(itf.device, itf.name)] = (itf.peer_device, itf.peer_interface)
            rows[(itf.device, itf.name)] = itf._source_row

    for (dev, itf_name), (peer_dev, peer_itf) in list(links.items()):
        reverse = (peer_dev, peer_itf)
        # 声明方所在行（用户要改的是这一行）
        src_row = rows.get((dev, itf_name), 0)

        if reverse not in links:
            _err(model, "接口配置", src_row, "对端接口", f'{dev} 的 {itf_name} 声明连 {peer_dev}:{peer_itf}，'
                         f'但 {peer_dev} 那边没有对应的行', f'要么在接口配置里补一行：设备={peer_dev}, 接口={peer_itf}, '
                            f'对端设备={dev}, 对端接口={itf_name}；'
                            f'要么把本行的对端改正确')
        elif links[reverse] != (dev, itf_name):
            _err(model, "接口配置", src_row, "对端接口", f'{dev}:{itf_name} 与 {peer_dev}:{peer_itf} 的声明不一致'
                         f'（{peer_dev} 那边写的是连 {links[reverse][0]}:{links[reverse][1]}）', "检查两边是否互相对应")


# VRRP

def _check_aggregation(model: NetworkModel):
    """规则（V2.0）：链路聚合校验

    - 成员口（聚合组填了 Eth-TrunkN）→ 该设备必须有对应的 Eth-TrunkN 聚合口
    - 聚合口名必须形如 Eth-TrunkN（N 数字）
    """
    for itf in model.interfaces:
        if not itf.aggregation:
            continue
        agg = itf.aggregation.strip()
        if not agg.lower().startswith("eth-trunk"):
            _err(model, "接口配置", itf._source_row, "聚合组", f'聚合组 "{agg}" 不合法（应形如 Eth-Trunk1）', "写成 Eth-Trunk1 / Eth-Trunk2 这样")
            continue
        # 该设备上必须有同名聚合口
        has_agg = any(
            x.device == itf.device and x.name.strip().lower() == agg.lower()
            for x in model.interfaces
        )
        if not has_agg:
            _err(model, "接口配置", itf._source_row, "聚合组", f'{itf.device} 的成员口 "{itf.name}" 引用了聚合口 "{agg}"，但该设备没有这个 Eth-Trunk 接口行', f"在接口配置加一行：设备={itf.device}, 接口名={agg}, 模式=trunk/l3")


def _check_ospf(model: NetworkModel):
    """规则（V2.0）：OSPF 配置校验

    - 设备必须存在
    - 必须填宣告网段，且能解析出 网段/前缀
    - 进程号 1-65535
    - Router ID（若填）必须是合法 IP
    """
    for c in model.ospf_configs:
        if not c.device:
            _err(model, "OSPF配置", c._source_row, "设备名", "设备名为空", "填「设备清单」里的设备名")
            continue
        if model.get_device(c.device) is None:
            _err(model, "OSPF配置", c._source_row, "设备名", f'设备 "{c.device}" 不存在', "必须是设备清单中的设备")
            continue
        if not (1 <= int(c.process or 1) <= 65535):
            _err(model, "OSPF配置", c._source_row, "进程号", f'进程号 "{c.process}" 超出范围（1-65535）', "")
        if not c.network:
            _err(model, "OSPF配置", c._source_row, "宣告网段", "宣告网段为空", "如 10.0.0.0/30")
        else:
            net = c.net_only
            if not is_valid_ip(net):
                _err(model, "OSPF配置", c._source_row, "宣告网段", f'宣告网段 "{c.network}" 格式错误', "如 10.0.0.0/30")
            elif not c.wildcard:
                _err(model, "OSPF配置", c._source_row, "宣告网段", f'宣告网段 "{c.network}" 缺前缀长度', "写成 10.0.0.0/30 这种带 / 的形式")
        if c.router_id and not is_valid_ip(c.router_id):
            _err(model, "OSPF配置", c._source_row, "Router ID", f'Router ID "{c.router_id}" 格式错误', "如 1.1.1.1")


def _check_stp(model: NetworkModel):
    """规则（V2.0 补）：STP 配置校验

    - 设备必须存在
    - STP 角色必须是 root-primary / root-secondary / none
    - MSTP：如果填了区域名，同一区域的设备 region-name / revision 必须一致（简单查）
    """
    valid_roles = {"root-primary", "root-secondary", "none"}
    regions: Dict[str, set] = {}
    for s in model.stps:
        if not s.device:
            _err(model, "STP配置", s._source_row, "设备名", "设备名为空", "填「设备清单」里的设备名")
            continue
        if model.get_device(s.device) is None:
            _err(model, "STP配置", s._source_row, "设备名", f'设备 "{s.device}" 不存在', "必须是设备清单中的设备")
            continue
        if s.stp_role and s.stp_role not in valid_roles:
            _err(model, "STP配置", s._source_row, "STP 角色", f'STP 角色 "{s.stp_role}" 不合法', "可选：root-primary / root-secondary / none")
        # 型号能力：STP 只配在交换机上（路由器/防火墙/终端没有 STP）
        d = model.get_device(s.device)
        if d is not None and d.model not in ("S5700", "S3700"):
            _err(model, "STP配置", s._source_row, "设备名", f'{s.device} 是 {d.model}，不支持 STP 配置', "STP 只能配在交换机（S5700/S3700）上")
        if s.has_mstp:
            regions.setdefault(s.region_name.strip(), set()).add(int(s.revision or 0))

    for reg, revs in regions.items():
        if len(revs) > 1:
            _err(model, "STP配置", 0, "修订级别", f'MSTP 区域 "{reg}" 的修订级别不一致（{sorted(revs)}）—— 同一区域必须一致', "所有该区域的设备统一填同一个修订级别（如 0）")


def _check_vrrp(model: NetworkModel):
    """VRRP 相关校验"""
    # 收集设备上配置的 Vlanif（有 IP 的）
    vlanif_ip: Dict[tuple, tuple] = {}
    for itf in model.interfaces:
        if itf.ip and itf.name.lower().startswith("vlanif"):
            vlanif_ip[(itf.device, itf.name.lower())] = (itf.ip, itf.mask)

    for v in model.vrrps:
        # 设备存在
        if not model.get_device(v.device):
            _err(model, "VRRP配置", v._source_row, "设备名", f'设备 "{v.device}" 不存在', "")
            continue

        # VRID 范围
        if not (1 <= v.vrid <= 255):
            _err(model, "VRRP配置", v._source_row, "VRID", f'VRID "{v.vrid}" 超出范围', "VRID 必须是 1-255")

        # 优先级范围
        if not (1 <= v.priority <= 254):
            _err(model, "VRRP配置", v._source_row, "优先级", f'优先级 "{v.priority}" 超出范围', "优先级必须是 1-254（100 为默认，数值大的为 Master）")

        # 虚拟 IP 格式
        if not is_valid_ip(v.virtual_ip):
            _err(model, "VRRP配置", v._source_row, "虚拟 IP", f'虚拟 IP "{v.virtual_ip}" 格式错误', "")
            continue

        # Vlanif 必须存在且有 IP
        key = (v.device, v.vlanif.lower())
        if key not in vlanif_ip:
            _err(model, "VRRP配置", v._source_row, "Vlanif 接口", f'{v.device} 的 {v.vlanif} 没有配置 IP（无法作为 VRRP 接口）', f"在「接口配置」中添加：设备={v.device}, 接口={v.vlanif}, 模式=l3, IP=...")
            continue

        # 虚拟 IP 必须与实 IP 同网段
        real_ip, real_mask = vlanif_ip[key]
        if not is_same_subnet(real_ip, real_mask, v.virtual_ip):
            _err(model, "VRRP配置", v._source_row, "虚拟 IP", f'虚拟 IP {v.virtual_ip} 与 {v.vlanif} 的实 IP {real_ip} 不在同一网段', "VRRP 虚拟 IP 必须与接口实 IP 同网段")


# 路由

def _check_routes(model: NetworkModel):
    """路由相关校验"""
    # 收集每台设备的直连网段
    direct_nets: Dict[str, List] = {}
    for itf in model.interfaces:
        if not itf.ip:
            continue
        net = parse_network(itf.ip, itf.mask)
        if net:
            direct_nets.setdefault(itf.device, []).append(net)

    for r in model.routes:
        if not model.get_device(r.device):
            _err(model, "路由配置", r._source_row, "设备名", f'设备 "{r.device}" 不存在', "")
            continue

        # 下一跳格式
        if not is_valid_ip(r.next_hop):
            _err(model, "路由配置", r._source_row, "下一跳", f'下一跳 "{r.next_hop}" 格式错误', "")
            continue

        # 下一跳必须可达（在某个直连网段内）
        nets = direct_nets.get(r.device, [])
        if nets:
            ipaddr = ipaddress.IPv4Address(r.next_hop)
            if not any(ipaddr in n for n in nets):
                net_list = ", ".join(str(n) for n in nets)
                _err(model, "路由配置", r._source_row, "下一跳", f'下一跳 {r.next_hop} 不在 {r.device} 的任何直连网段内', f"{r.device} 的直连网段：{net_list}")


# 安全策略

def _check_policies(model: NetworkModel):
    """安全策略校验"""
    for p in model.policies:
        dev = model.get_device(p.device)
        if not dev:
            _err(model, "安全策略", p._source_row, "设备名", f'设备 "{p.device}" 不存在', "")
            continue

        # 必须是防火墙设备
        if dev.model != "USG6000V":
            _err(model, "安全策略", p._source_row, "设备名", f'{p.device} 是 {dev.model}，不支持安全策略', "安全策略只能配在 USG6000V 上")

        # 规则名
        if not p.rule_name:
            _err(model, "安全策略", p._source_row, "规则名", "规则名为空", "每条策略必须有唯一名称，如 trust_to_untrust")

        # 安全域合法
        for zone_col, zone_val in [("源域", p.source_zone), ("目的域", p.dest_zone)]:
            if zone_val and zone_val not in SUPPORTED_ZONES:
                _err(model, "安全策略", p._source_row, zone_col, f'安全域 "{zone_val}" 无效', f"必须小写，可选：{' / '.join(SUPPORTED_ZONES)}")

        # 源域 != 目的域
        if p.source_zone and p.dest_zone and p.source_zone == p.dest_zone:
            _err(model, "安全策略", p._source_row, "目的域", f'源域和目的域相同（都是 {p.source_zone}）', "同域流量不需要安全策略，请检查")

        # 动作合法
        if p.action not in ("permit", "deny"):
            _err(model, "安全策略", p._source_row, "动作", f'动作 "{p.action}" 无效', "只能填 permit 或 deny")


def _check_zone_interfaces(model: NetworkModel):
    """安全域接口校验"""
    for z in model.zone_interfaces:
        dev = model.get_device(z.device)
        if not dev:
            _err(model, "安全域接口", z._source_row, "设备名", f'设备 "{z.device}" 不存在', "")
            continue
        if dev.model != "USG6000V":
            _err(model, "安全域接口", z._source_row, "设备名", f'{z.device} 是 {dev.model}，不支持安全域', "")
            continue
        if z.zone not in SUPPORTED_ZONES:
            _err(model, "安全域接口", z._source_row, "安全域", f'安全域 "{z.zone}" 无效', f"可选：{' / '.join(SUPPORTED_ZONES)}")
        # 接口必须存在
        valid = get_cli_names(dev.model)
        if z.interface and z.interface not in valid:
            _err(model, "安全域接口", z._source_row, "接口名", f'{dev.model} 没有接口 "{z.interface}"', f"合法接口：{', '.join(valid[:5])}")


# ACL

def _check_acls(model: NetworkModel):
    """ACL 校验"""
    for a in model.acls:
        if not model.get_device(a.device):
            _err(model, "ACL配置", a._source_row, "设备名", f'设备 "{a.device}" 不存在', "")
            continue

        if not (2000 <= a.acl_number <= 3999):
            _err(model, "ACL配置", a._source_row, "ACL 编号", f'ACL 编号 {a.acl_number} 超出范围', "2000-2999 是基本 ACL，3000-3999 是高级 ACL")

        if a.action not in ("permit", "deny"):
            _err(model, "ACL配置", a._source_row, "动作", f'动作 "{a.action}" 无效', "只能填 permit 或 deny")


# 验证清单

VALID_RULE_PREFIXES = ["contains:", "not_contains:", "regex:",
                       "packet_loss==", "equals:", "field:"]

VALID_VERIFY_METHODS = ("自动", "人工")


def _check_verifies(model: NetworkModel):
    """验证清单校验"""
    for v in model.verifies:
        if not v.name:
            _err(model, "验证清单", v._source_row, "验证项", "验证项名称为空", "")
        if v.device and not model.get_device(v.device):
            # PC 也允许（作为验证发起端）
            _err(model, "验证清单", v._source_row, "在哪台设备", f'设备 "{v.device}" 不存在', "必须是设备清单中的设备")
        if v.rule:
            ok = any(v.rule.strip().startswith(p) for p in VALID_RULE_PREFIXES)
            if not ok:
                _err(model, "验证清单", v._source_row, "判定规则", f'判定规则 "{v.rule}" 无效', "支持：contains: XXX / not_contains: XXX / "
                                "regex: XXX / packet_loss==0 / equals: XXX / "
                                "field: 列=值 列=值")
        # 验证方式（）：必须严格明确
        method = (getattr(v, "method", "") or "").strip()
        if method and method not in VALID_VERIFY_METHODS:
            _err(model, "验证清单", v._source_row, "验证方式", f'验证方式 "{method}" 无效', '只能填「自动」或「人工」；留空 = 按设备串口号自动判断')
        dev = model.get_device(v.device) if v.device else None
        if method == "自动" and dev is not None and not int(dev.com_port or 0):
            # 标了「自动」但设备没有串口 —— 做不到，必须报错而不是悄悄变人工
            _err(model, "验证清单", v._source_row, "验证方式", f'设备 "{v.device}" 没有串口，不能标「自动」'
                         f'（PC/服务器在 eNSP 里没有命令行，只能人工）', '把「验证方式」改成「人工」，或换一台有串口的设备执行这条命令')


# 终端配置校验（Sheet 9）

def _check_dhcp(model: NetworkModel):
    """规则（V2.0）：DHCP 地址池校验

    - 设备必须存在
    - 地址池名不能重复（同设备）
    - 网段 / 掩码 / 网关 必须是合法 IP / 掩码，且网关与网段同网段
    - 网段必须与该设备的某个 Vlanif 接口同网段（dhcp select global 才有意义）
    """
    seen_pool: Dict[tuple, int] = {}
    for p in model.dhcp_pools:
        if not p.device:
            _err(model, "DHCP配置", p._source_row, "设备名", "设备名为空", "填「设备清单」里的设备名")
            continue
        if model.get_device(p.device) is None:
            _err(model, "DHCP配置", p._source_row, "设备名", f'设备 "{p.device}" 不存在', "必须是设备清单中的设备")
            continue

        # 型号能力：只有交换机 / 路由器支持 DHCP 地址池（防火墙 USG6000V 不支持）
        d = model.get_device(p.device)
        if d.model not in ("S5700", "S3700", "AR2220"):
            _err(model, "DHCP配置", p._source_row, "设备名", f'{p.device} 是 {d.model}，不支持 DHCP 地址池', "DHCP 只能配在交换机（S5700/S3700）或路由器（AR2220）上")

        if not p.pool_name:
            _err(model, "DHCP配置", p._source_row, "地址池名", "地址池名为空", "如 pool-110")
        else:
            key = (p.device, p.pool_name)
            if key in seen_pool:
                _err(model, "DHCP配置", p._source_row, "地址池名", f'{p.device} 的地址池 "{p.pool_name}" 重复（首次在第 {seen_pool[key]} 行）', "")
            else:
                seen_pool[key] = p._source_row

        if not is_valid_ip(p.network):
            _err(model, "DHCP配置", p._source_row, "网段", f'网段 "{p.network}" 格式错误', "如 192.168.110.0")
            continue
        if not p.mask:
            _err(model, "DHCP配置", p._source_row, "掩码", "掩码为空", "如 255.255.255.0 或 24")
            continue
        bits = normalize_mask(p.mask)
        if bits is None:
            _err(model, "DHCP配置", p._source_row, "掩码", f'掩码 "{p.mask}" 非法', "")
            continue

        if p.gateway:
            if not is_valid_ip(p.gateway):
                _err(model, "DHCP配置", p._source_row, "网关", f'网关 "{p.gateway}" 格式错误', "")
            elif not _same_subnet(p.network, p.gateway, bits):
                _err(model, "DHCP配置", p._source_row, "网关", f'网关 {p.gateway} 与网段 {p.network}/{bits} 不在同一网段', "")

        # 网段须匹配该设备的某个 Vlanif（dhcp select global 在 Vlanif 下才生效）
        dev_vlanif = [
            i for i in model.interfaces
            if i.device == p.device and i.name.lower().startswith("vlanif")
            and i.ip and i.mask
        ]
        if dev_vlanif:
            matched = False
            for itf in dev_vlanif:
                ibits = normalize_mask(itf.mask)
                if ibits is None:
                    continue
                if _same_subnet(p.network, itf.ip, ibits):
                    matched = True
                    break
            if not matched:
                _err(model, "DHCP配置", p._source_row, "网段", f'地址池网段 {p.network} 与该设备的 Vlanif 接口都不在同一网段'
                             f'（dhcp 需挂在对应 Vlanif 下）', f'该设备 Vlanif: {", ".join(i.name for i in dev_vlanif[:5])}')


def _check_terminals(model: NetworkModel):
    """规则：终端（PC/服务器）的设备存在、IP/掩码/网关合法"""
    for t in model.terminals:
        # 设备名为空
        if not t.device:
            _err(model, "终端配置", t._source_row, "设备名", "设备名为空", "填 PC 或服务器的名称，如 PC1 / WEB")
            continue

        # 设备必须存在于设备清单
        dev = model.get_device(t.device)
        if dev is None:
            _err(model, "终端配置", t._source_row, "设备名", f'设备 "{t.device}" 在设备清单中不存在', "检查拼写，或先在「设备清单」中添加该设备")
            continue

        # 只能是 PC 或 Server
        if dev.model not in ("PC", "Server"):
            _err(model, "终端配置", t._source_row, "设备名", f'{t.device} 是 {dev.model}，终端配置只适用于 PC / Server', "交换机、路由器的 IP 请填在「接口配置」页")
            continue

        # IP 必填且合法
        if not t.ip:
            _err(model, "终端配置", t._source_row, "IP 地址", f'{t.device} 没有填 IP 地址', "终端必须有 IP 才能通信")
        elif not is_valid_ip(t.ip):
            _err(model, "终端配置", t._source_row, "IP 地址", f'IP "{t.ip}" 格式错误', "IPv4 格式应为 4 段 0-255，如 192.168.20.10")

        # 掩码必填且合法
        if not t.mask:
            _err(model, "终端配置", t._source_row, "掩码", f'{t.device} 没有填掩码', "常用 255.255.255.0，也可写 24")
        else:
            bits = _mask_to_bits(t.mask)
            if bits is None:
                _err(model, "终端配置", t._source_row, "掩码", f'掩码 "{t.mask}" 格式错误', "填 255.255.255.0 或 24")

        # 网关：可空（0.0.0.0 表示不需要），有值则必须合法
        if t.gateway and t.gateway not in ("0.0.0.0", "-"):
            if not is_valid_ip(t.gateway):
                _err(model, "终端配置", t._source_row, "网关", f'网关 "{t.gateway}" 格式错误', "填所在网段的网关地址，如 192.168.20.254")
            elif t.ip and is_valid_ip(t.ip):
                # 网关应与 IP 同网段
                bits = _mask_to_bits(t.mask) if t.mask else 24
                if bits is not None and not _same_subnet(t.ip, t.gateway, bits):
                    _err(model, "终端配置", t._source_row, "网关", f'网关 {t.gateway} 与 IP {t.ip}/{bits} 不在同一网段', f"网关应形如 {_guess_gateway(t.ip, bits)}")


# NAT 配置校验（Sheet 10）

def _check_nats(model: NetworkModel):
    """规则：NAT 的设备存在、出接口存在、字段完整"""
    for n in model.nats:
        # 设备名为空
        if not n.device:
            _err(model, "NAT配置", n._source_row, "设备名", "设备名为空", "NAT 一般配在边界路由器上，如 R1")
            continue

        dev = model.get_device(n.device)
        if dev is None:
            _err(model, "NAT配置", n._source_row, "设备名", f'设备 "{n.device}" 在设备清单中不存在', "检查拼写，或先在「设备清单」中添加该设备")
            continue

        # NAT 类型
        if n.nat_type not in ("easyip", "server"):
            _err(model, "NAT配置", n._source_row, "NAT 类型", f'NAT 类型 "{n.nat_type}" 无效', "只能填 easyip（内网出外网）或 server（外网访问内网）")
            continue

        # 出接口必填
        if not n.out_interface:
            _err(model, "NAT配置", n._source_row, "出接口", "没有填出接口", "填公网侧接口，如 GigabitEthernet0/0/0")
        else:
            # 出接口必须在接口配置里存在，且属于该设备
            found = any(
                i.device == n.device and i.name == n.out_interface
                for i in model.interfaces
            )
            if not found:
                _err(model, "NAT配置", n._source_row, "出接口", f'{n.device} 上没有配置接口 "{n.out_interface}"', "先在「接口配置」页配置该接口")

        # 分类型校验
        if n.nat_type == "easyip":
            if not n.acl_number:
                _err(model, "NAT配置", n._source_row, "ACL 编号", "Easy IP 必须填 ACL 编号", "如 2000，并在「ACL配置」页定义对应的 permit 规则")
            else:
                # ACL 必须在该设备的 ACL 配置里存在
                acl_exists = any(
                    a.device == n.device and a.acl_number == n.acl_number
                    for a in model.acls
                )
                if not acl_exists:
                    _err(model, "NAT配置", n._source_row, "ACL 编号", f'ACL {n.acl_number} 在「ACL配置」页中没有定义', f"请添加 ACL {n.acl_number} 的 permit 规则，否则 NAT 不生效")
                else:
                    # ACL 里必须至少有一条 permit，否则 NAT 不生效
                    has_permit = any(
                        a.device == n.device and a.acl_number == n.acl_number
                        and a.action == "permit"
                        for a in model.acls
                    )
                    if not has_permit:
                        _err(model, "NAT配置", n._source_row, "ACL 编号", f'ACL {n.acl_number} 里没有 permit 规则，NAT 不会生效', "华为官方：ACL 的 rule 必须是 permit 才做地址转换")

        elif n.nat_type == "server":
            # 协议
            if n.protocol not in ("tcp", "udp"):
                _err(model, "NAT配置", n._source_row, "协议", f'协议 "{n.protocol}" 无效', "只能填 tcp 或 udp")

            # 公网端口
            if not n.global_port:
                _err(model, "NAT配置", n._source_row, "公网端口", "NAT Server 必须填公网端口", "如 80（HTTP）、21（FTP）")
            elif not (1 <= n.global_port <= 65535):
                _err(model, "NAT配置", n._source_row, "公网端口", f'端口 {n.global_port} 超出范围', "端口范围 1-65535")

            # 内网 IP
            if not n.inside_ip:
                _err(model, "NAT配置", n._source_row, "内网 IP", "NAT Server 必须填内网服务器 IP", "如 10.0.3.10")
            elif not is_valid_ip(n.inside_ip):
                _err(model, "NAT配置", n._source_row, "内网 IP", f'内网 IP "{n.inside_ip}" 格式错误', "IPv4 格式应为 4 段 0-255")

            # 内网端口（可空，默认同公网端口）
            if n.inside_port and not (1 <= n.inside_port <= 65535):
                _err(model, "NAT配置", n._source_row, "内网端口", f'端口 {n.inside_port} 超出范围', "端口范围 1-65535，留空则与公网端口相同")

    # 端口冲突检查：同一设备同一出接口，同一协议的同一公网端口不能重复
    seen: Dict[tuple, int] = {}
    for n in model.nats:
        if n.nat_type != "server" or not n.global_port:
            continue
        key = (n.device, n.out_interface, n.protocol, n.global_port)
        if key in seen:
            _err(model, "NAT配置", n._source_row, "公网端口", f'{n.device} {n.out_interface} 的 {n.protocol} '
                         f'端口 {n.global_port} 与第 {seen[key]} 行重复', "同一接口同一端口只能映射一个内网服务")
        else:
            seen[key] = n._source_row


# 自测入口

if __name__ == "__main__":
    from core.excel_reader import read_excel

    target = sys.argv[1] if len(sys.argv) > 1 else "templates/网络配置模板.xlsx"
    base = Path(__file__).parent.parent
    m = read_excel(base / target)
    validate(m)

    print("=" * 60)
    print("校验结果")
    print("=" * 60)
    print(m.summary())
    print()
    if m.has_errors():
        print(m.error_report())
        sys.exit(1)
    else:
        print("✓ 校验通过，没有错误")
