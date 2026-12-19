"""
数据模型定义

所有从 Excel 读出的数据都变成这里的 dataclass 实例。
每个对象都保留 _source_row（Excel 行号），用于校验报错时定位。

命名约定：
    - Excel 行号从 1 开始（与 Excel 界面一致）
    - 第 1 行是表头，数据从第 2 行开始
"""

from dataclasses import dataclass, field
from typing import Optional, List, Dict, Any


# 设备型号接口定义表
# 基于 实测，eNSP 1.3.00.100
# 详细数据见《07_topo格式实测报告.md》

MODEL_SLOTS: Dict[str, Dict[str, Any]] = {
    "S5700": {
        "enum_mode": False,
        "slot_attrs": 'number="slot17" isMainBoard="1"',
        "interfaces": [
            {"sztype": "Ethernet", "interfacename": "GE", "count": 24},
        ],
        "cli_names": [f"GigabitEthernet0/0/{i}" for i in range(1, 25)],
        "has_console": True,
        "name_prefix": "LSW",
    },
    "S3700": {
        "enum_mode": False,
        "slot_attrs": 'number="slot17" isMainBoard="1"',
        "interfaces": [
            {"sztype": "Ethernet", "interfacename": "Ethernet", "count": 22},
            {"sztype": "Ethernet", "interfacename": "GE", "count": 2},
        ],
        "cli_names": (
            [f"Ethernet0/0/{i}" for i in range(1, 23)]
            + [f"GigabitEthernet0/0/{i}" for i in range(1, 3)]
        ),
        "has_console": True,
        "name_prefix": "LSW",
    },
    "AR2220": {
        "enum_mode": False,
        "slot_attrs": 'number="slot17" isMainBoard="1"',
        "interfaces": [
            {"sztype": "Ethernet", "interfacename": "GE", "count": 1},
            {"sztype": "Ethernet", "interfacename": "GE", "count": 2},
        ],
        "cli_names": [
            "GigabitEthernet0/0/0",
            "GigabitEthernet0/0/1",
            "GigabitEthernet0/0/2",
        ],
        "has_console": True,
        "name_prefix": "AR",
    },
    "PC": {
        "enum_mode": False,
        "slot_attrs": 'number="slot17" isMainBoard="1"',
        "interfaces": [
            # 注意：PC 是 "Ethernet" 不是 "GE"（实测确认）
            {"sztype": "Ethernet", "interfacename": "Ethernet", "count": 1},
        ],
        "cli_names": ["Ethernet0/0/1"],
        "has_console": False,
        "name_prefix": "PC",
    },
    "Server": {
        "enum_mode": False,
        "slot_attrs": 'number="slot17" isMainBoard="1"',
        "interfaces": [
            {"sztype": "Ethernet", "interfacename": "Ethernet", "count": 1},
        ],
        "cli_names": ["Ethernet0/0/1"],
        "has_console": False,
        "name_prefix": "Server",
    },
    "USG6000V": {
        "enum_mode": True,
        "slot_attrs": 'id="1"',
        # (slotIndex, interfaceIndex) 声明顺序即扁平索引
        "enum_interfaces": [
            (0, 0),
            (1, 0), (1, 1), (1, 2), (1, 3),
            (1, 4), (1, 5), (1, 6),
        ],
        # CLI 名 = GigabitEthernet{slotIndex}/0/{interfaceIndex}
        "cli_names": [
            "GigabitEthernet0/0/0",
            "GigabitEthernet1/0/0",
            "GigabitEthernet1/0/1",
            "GigabitEthernet1/0/2",
            "GigabitEthernet1/0/3",
            "GigabitEthernet1/0/4",
            "GigabitEthernet1/0/5",
            "GigabitEthernet1/0/6",
        ],
        "has_console": True,
        "name_prefix": "FW",
    },
}

# 支持的设备型号列表（校验用）
SUPPORTED_MODELS = list(MODEL_SLOTS.keys())

# 支持的角色
SUPPORTED_ROLES = ["core", "access", "firewall", "router", "isp", "server", "pc", "other"]

# 支持的接口模式
SUPPORTED_IF_MODES = ["access", "trunk", "l3"]

# 支持的安全域
SUPPORTED_ZONES = ["trust", "untrust", "dmz", "local"]


# 校验错误

@dataclass
class ValidationError:
    """一条校验错误，必须能定位到 Sheet + 行 + 列"""
    sheet: str              # Sheet 名，如 "设备清单"
    row: int                # Excel 行号（1-based）
    column: str             # 列名，如 "设备名"
    message: str            # 错误描述
    suggestion: str = ""    # 修复建议

    def __str__(self) -> str:
        base = f"[{self.sheet}] 第 {self.row} 行，{self.column}：{self.message}"
        if self.suggestion:
            base += f"\n    建议：{self.suggestion}"
        return base


# 各 Sheet 的数据模型

@dataclass
class Device:
    """设备清单（Sheet 1）"""
    seq: int = 0                    # 设备序号
    name: str = ""                  # 设备名（sysname）
    model: str = ""                 # 设备型号
    role: str = "other"             # 角色
    layer: int = 1                  # 配置层级（越小越先配）
    upstream: str = ""              # 上游设备
    com_port: Optional[int] = None  # 串口号
    remark: str = ""                # 备注
    # 登录凭据—— 用于防火墙登录 / 配置里的 manager-user 密码
    # 不同用户的设备密码不同，必须来自 Excel，不能在代码里写死
    username: str = ""              # 登录账号（可空 → 默认 admin）
    old_password: str = ""          # 旧密码（出厂/初始密码，登录时用）
    password: str = ""              # 登录密码（改密后的新密码）
    _source_row: int = 0            # Excel 行号
    _raw_com_port: str = ""         # 串口号原始文本（用于发现非法输入）
    _raw_layer: str = ""            # 层级原始文本（同上）

    def __post_init__(self):
        # 兼容 Excel 里空单元格读成 None 的情况
        if self.name is None:
            self.name = ""
        if self.model is None:
            self.model = ""
        if self.role is None:
            self.role = "other"
        if self.upstream is None:
            self.upstream = ""
        if self.remark is None:
            self.remark = ""
        if self.username is None:
            self.username = ""
        if self.old_password is None:
            self.old_password = ""
        if self.password is None:
            self.password = ""


@dataclass
class Interface:
    """接口配置（Sheet 2）"""
    device: str = ""
    name: str = ""
    mode: str = ""                  # access / trunk / l3
    vlan: str = ""                  # VLAN 号或列表（如 "20" 或 "20,30"）
    ip: str = ""
    mask: str = ""
    description: str = ""
    peer_device: str = ""           # 对端设备（生成 .topo 用）
    peer_interface: str = ""        # 对端接口
    stp: str = ""                   # STP 开关：空/enable/disable
    aggregation: str = ""           # V2.3 链路聚合：成员口填聚合口名，如 Eth-Trunk1
    _source_row: int = 0

    def __post_init__(self):
        for f_ in ("device", "name", "mode", "vlan", "ip", "mask",
                   "description", "peer_device", "peer_interface", "stp",
                   "aggregation"):
            if getattr(self, f_) is None:
                setattr(self, f_, "")

    @property
    def is_eth_trunk(self) -> bool:
        """接口名本身是聚合口（Eth-TrunkN）"""
        return self.name.lower().startswith("eth-trunk")

    @property
    def is_l3(self) -> bool:
        """是否三层接口（有 IP）"""
        return bool(self.ip)

    @property
    def stp_disabled(self) -> bool:
        """该接口是否要关闭 STP。

        优先看 STP 列（显式配置）；留空时回退到描述里含 "heartbeat"
        的智能推断（向后兼容老表格）。
        """
        v = str(self.stp or "").strip().lower()
        if v in ("disable", "disabled", "no", "off", "否", "关闭"):
            return True
        if v in ("enable", "enabled", "yes", "on", "是", "开启"):
            return False
        # 回退：老表格没 STP 列，靠描述里的 heartbeat 关键字
        return "heartbeat" in (self.description or "").lower()

    @property
    def vlan_list(self) -> List[int]:
        """解析 VLAN 字段为整数列表"""
        if not self.vlan:
            return []
        result = []
        for part in str(self.vlan).replace("，", ",").split(","):
            part = part.strip()
            if not part:
                continue
            try:
                result.append(int(part))
            except ValueError:
                pass
        return result


@dataclass
class Vlan:
    """VLAN 规划（Sheet 3）"""
    device: str = ""
    vlan_id: int = 0
    description: str = ""
    _source_row: int = 0

    def __post_init__(self):
        if self.device is None:
            self.device = ""
        if self.description is None:
            self.description = ""


@dataclass
class VrrpConfig:
    """VRRP 配置（Sheet 4）"""
    device: str = ""
    vlanif: str = ""
    vrid: int = 0
    virtual_ip: str = ""
    priority: int = 100
    _source_row: int = 0

    def __post_init__(self):
        if self.device is None:
            self.device = ""
        if self.vlanif is None:
            self.vlanif = ""
        if self.virtual_ip is None:
            self.virtual_ip = ""


@dataclass
class RouteConfig:
    """路由配置（Sheet 5）"""
    device: str = ""
    destination: str = ""
    mask: str = ""
    next_hop: str = ""
    route_type: str = "static"
    _source_row: int = 0

    def __post_init__(self):
        for f_ in ("device", "destination", "mask", "next_hop", "route_type"):
            if getattr(self, f_) is None:
                setattr(self, f_, "")


@dataclass
class AclRule:
    """ACL 配置（Sheet 6）"""
    device: str = ""
    acl_number: int = 0
    rule_id: int = 0
    action: str = "permit"
    source: str = ""
    wildcard: str = ""
    description: str = ""
    _source_row: int = 0

    def __post_init__(self):
        for f_ in ("device", "action", "source", "wildcard", "description"):
            if getattr(self, f_) is None:
                setattr(self, f_, "")


@dataclass
class SecurityPolicy:
    """防火墙安全策略（Sheet 7）"""
    device: str = ""
    rule_name: str = ""
    source_zone: str = ""
    dest_zone: str = ""
    source_addr: str = "any"
    dest_addr: str = "any"
    service: str = "any"
    action: str = "permit"
    _source_row: int = 0

    def __post_init__(self):
        for f_ in ("device", "rule_name", "source_zone", "dest_zone",
                   "source_addr", "dest_addr", "service", "action"):
            if getattr(self, f_) is None:
                setattr(self, f_, "")
        # 默认值
        if not self.source_addr:
            self.source_addr = "any"
        if not self.dest_addr:
            self.dest_addr = "any"
        if not self.service:
            self.service = "any"
        if not self.action:
            self.action = "permit"


@dataclass
class ZoneInterface:
    """安全域接口归属（Sheet 8）"""
    device: str = ""
    zone: str = ""
    interface: str = ""
    _source_row: int = 0

    def __post_init__(self):
        for f_ in ("device", "zone", "interface"):
            if getattr(self, f_) is None:
                setattr(self, f_, "")


@dataclass
class VerifyItem:
    """验证清单（Sheet 9）

    method（验证方式）：
      ""   = 未填，由程序按「设备有没有串口」自动判断
      "自动" = 程序通过串口下发命令 + 自动判定
      "人工" = 人在 eNSP 里手动执行（PC/服务器没有串口，只能人工）
    """
    seq: int = 0
    name: str = ""
    device: str = ""
    command: str = ""
    expect: str = ""
    rule: str = ""
    critical: bool = True
    method: str = ""
    _source_row: int = 0

    def __post_init__(self):
        for f_ in ("name", "device", "command", "expect", "rule", "method"):
            if getattr(self, f_) is None:
                setattr(self, f_, "")

# 完整网络模型

@dataclass
class StpConfig:
    """STP 配置（Sheet 9）

    角色：root-primary（主根桥）/ root-secondary（备根桥）/ none
    BPDU 保护：生成 stp bpdu-protection
    边缘端口：接终端的口，生成 stp edged-port enable
    """
    device: str = ""
    stp_role: str = "none"
    bpdu_protection: str = "否"
    edged_ports: str = ""
    remark: str = ""
    # V2.2：MSTP 区域配置（可选，填了才生成 stp region-configuration）
    region_name: str = ""          # 区域名，填了表示启用 MSTP
    revision: int = 0              # 修订级别
    instance_map: str = ""         # 实例映射 如 "1:10,20;2:30,40"
    _source_row: int = 0

    def __post_init__(self):
        for f_ in ("device", "stp_role", "bpdu_protection", "edged_ports", "remark",
                   "region_name", "instance_map"):
            if getattr(self, f_) is None:
                setattr(self, f_, "")
        if not self.stp_role:
            self.stp_role = "none"

    @property
    def has_mstp(self) -> bool:
        """填了区域名 = 启用 MSTP"""
        return bool(self.region_name.strip())

    @property
    def instance_map_list(self):
        """把 '1:10,20;2:30,40' 解析成 [(1, [10,20]), (2, [30,40])]"""
        out = []
        if not self.instance_map:
            return out
        for part in str(self.instance_map).replace("；", ";").split(";"):
            part = part.strip()
            if not part or ":" not in part and "：" not in part:
                continue
            part = part.replace("：", ":")
            inst, vlans = part.split(":", 1)
            try:
                inst_num = int(inst.strip())
            except ValueError:
                continue
            vs = []
            for v in vlans.replace("，", ",").split(","):
                v = v.strip()
                if v.isdigit():
                    vs.append(int(v))
            if vs:
                out.append((inst_num, vs))
        return out

    @property
    def has_bpdu_protection(self) -> bool:
        return str(self.bpdu_protection).strip() in ("是", "yes", "true", "1", "Y", "y")

    @property
    def edged_port_list(self) -> list:
        if not self.edged_ports:
            return []
        return [x.strip() for x in str(self.edged_ports).replace("，", ",").split(",") if x.strip()]


@dataclass
class TerminalConfig:
    """终端配置（Sheet 10）—— PC / Server 的 IP

    这些设备没有命令行，配置直接写进 .topo 文件。
    """
    device: str = ""
    ip: str = ""
    mask: str = ""
    gateway: str = ""
    dns: str = ""
    remark: str = ""
    _source_row: int = 0

    def __post_init__(self):
        for f_ in ("device", "ip", "mask", "gateway", "dns", "remark"):
            if getattr(self, f_) is None:
                setattr(self, f_, "")


@dataclass
class NatRule:
    """NAT 配置（Sheet 9）

    两种类型：
    - easyip：源 NAT（Easy IP），让内网访问外网
        字段：acl_number, out_interface
        生成：nat outbound {acl_number}
    - server：目的 NAT（NAT Server），让外网访问内网服务器
        字段：out_interface, protocol, global_port, inside_ip, inside_port
        生成：nat server protocol {protocol} global current-interface {global_port} inside {inside_ip} {inside_port}
    """
    device: str = ""
    nat_type: str = "easyip"        # easyip / server
    acl_number: int = 0
    out_interface: str = ""
    protocol: str = "tcp"
    global_port: int = 0
    inside_ip: str = ""
    inside_port: int = 0
    remark: str = ""
    _source_row: int = 0

    def __post_init__(self):
        for f_ in ("device", "nat_type", "out_interface", "protocol",
                   "inside_ip", "remark"):
            if getattr(self, f_) is None:
                setattr(self, f_, "")
        if not self.nat_type:
            self.nat_type = "easyip"


@dataclass
class OspfConfig:
    """OSPF 配置（Sheet 16，V2.0 新增，可选）

    一行 = 一个「设备 + 区域 + 宣告网段」的组合。
    列：设备名 / 进程号 / 区域 / 宣告网段 / Router ID
    生成：
        ospf <process> router-id <router_id>     （router-id 仅该设备第一行生成）
         area <area>                              （如 0 → 0.0.0.0）
          network <network> <wildcard>
    """
    device: str = ""
    process: int = 1
    area: str = "0"                # 如 "0" 或 "0.0.0.1"
    network: str = ""              # 如 "192.168.110.0" 或 "192.168.110.0/24"
    router_id: str = ""
    remark: str = ""
    _source_row: int = 0

    def __post_init__(self):
        for f_ in ("device", "area", "network", "router_id", "remark"):
            if getattr(self, f_, None) is None:
                setattr(self, f_, "")
        if not self.area:
            self.area = "0"
        if not self.process:
            self.process = 1

    @property
    def wildcard(self) -> str:
        """把 network（可能带 /24 或掩码）转成通配符掩码，如 0.0.0.255"""
        net = (self.network or "").strip()
        bits = None
        if "/" in net:
            net, b = net.split("/", 1)
            bits = int(b) if b.strip().isdigit() else None
        elif " " in net:
            parts = net.split()
            net = parts[0]
            bits = None
        if bits is None:
            return ""
        mask_int = (0xFFFFFFFF << (32 - bits)) & 0xFFFFFFFF if bits > 0 else 0
        wild = (~mask_int) & 0xFFFFFFFF
        return ".".join(str((wild >> sh) & 0xFF) for sh in (24, 16, 8, 0))

    @property
    def net_only(self) -> str:
        net = (self.network or "").strip()
        if "/" in net:
            return net.split("/", 1)[0]
        if " " in net:
            return net.split()[0]
        return net

    @property
    def area_dotted(self) -> str:
        """area "0" → "0.0.0.0"；"0.0.0.1" 原样"""
        a = (self.area or "0").strip()
        if "." in a:
            return a
        try:
            n = int(a)
            return f"0.0.0.{n}" if 0 <= n < 256 else a
        except ValueError:
            return a


@dataclass
class DhcpPool:
    """DHCP 地址池（Sheet 15，V2.0 新增，可选）

    一个池 = 一条 Excel 行。生成：
        ip pool <pool_name>
          network <network> mask <mask>
          gateway-list <gateway>
          dns-list <dns>               （可选）
          lease day <lease_days>       （可选）
    并在对应 Vlanif 接口下加：
        dhcp select global
    """
    device: str = ""
    pool_name: str = ""
    network: str = ""
    mask: str = ""
    gateway: str = ""
    dns: str = ""
    lease_days: int = 1
    remark: str = ""
    _source_row: int = 0

    def __post_init__(self):
        for f_ in ("device", "pool_name", "network", "mask", "gateway",
                   "dns", "remark"):
            if getattr(self, f_) is None:
                setattr(self, f_, "")


@dataclass
class TopoZone:
    """拓扑分区（Sheet 13，可选）"""
    label: str = ""                 # 分区名称
    color: str = "trust"            # isp/trust/access/dmz/untrust
    members: str = ""               # 设备名，逗号分隔
    _source_row: int = 0

    def __post_init__(self):
        for f_ in ("label", "color", "members"):
            if getattr(self, f_) is None:
                setattr(self, f_, "")

    @property
    def member_list(self) -> List[str]:
        """解析成员为列表"""
        if not self.members:
            return []
        raw = str(self.members).replace("，", ",")
        return [x.strip() for x in raw.split(",") if x.strip()]


@dataclass
class TopoNote:
    """拓扑注释（Sheet 14，可选）"""
    device: str = ""
    text: str = ""
    _source_row: int = 0

    def __post_init__(self):
        for f_ in ("device", "text"):
            if getattr(self, f_) is None:
                setattr(self, f_, "")

    @property
    def text_lines(self) -> str:
        """把字面 \\n 还原成真换行"""
        return str(self.text).replace("\\n", "\n")


@dataclass
class NetworkModel:
    """整个网络的数据模型"""
    devices: List[Device] = field(default_factory=list)
    interfaces: List[Interface] = field(default_factory=list)
    vlans: List[Vlan] = field(default_factory=list)
    vrrps: List[VrrpConfig] = field(default_factory=list)
    routes: List[RouteConfig] = field(default_factory=list)
    acls: List[AclRule] = field(default_factory=list)
    policies: List[SecurityPolicy] = field(default_factory=list)
    zone_interfaces: List[ZoneInterface] = field(default_factory=list)
    stps: List[StpConfig] = field(default_factory=list)
    terminals: List[TerminalConfig] = field(default_factory=list)
    nats: List[NatRule] = field(default_factory=list)
    dhcp_pools: List["DhcpPool"] = field(default_factory=list)   # V2.0 新增
    ospf_configs: List["OspfConfig"] = field(default_factory=list)   # V2.4 新增
    verifies: List[VerifyItem] = field(default_factory=list)
    # 拓扑可视化（M4，可选）
    topo_zones: List["TopoZone"] = field(default_factory=list)
    topo_notes: List["TopoNote"] = field(default_factory=list)
    errors: List[ValidationError] = field(default_factory=list)

# 查询辅助方法

    def get_device(self, name: str) -> Optional[Device]:
        for d in self.devices:
            if d.name == name:
                return d
        return None

    def get_device_names(self) -> List[str]:
        return [d.name for d in self.devices]

    def get_interfaces_of(self, device_name: str) -> List[Interface]:
        return [i for i in self.interfaces if i.device == device_name]

    def get_vlans_of(self, device_name: str) -> List[Vlan]:
        return [v for v in self.vlans if v.device == device_name]

    def get_routes_of(self, device_name: str) -> List[RouteConfig]:
        return [r for r in self.routes if r.device == device_name]

    def get_policies_of(self, device_name: str) -> List[SecurityPolicy]:
        return [p for p in self.policies if p.device == device_name]

    def has_errors(self) -> bool:
        return len(self.errors) > 0

    def error_report(self) -> str:
        """生成错误报告文本"""
        if not self.errors:
            return "没有错误。"
        lines = [f"发现 {len(self.errors)} 个错误：", ""]
        for e in self.errors:
            lines.append(str(e))
            lines.append("")
        lines.append(f"共 {len(self.errors)} 个错误，已终止生成。修正后重新运行。")
        return "\n".join(lines)

    def summary(self) -> str:
        """生成统计摘要"""
        from collections import Counter
        model_count = Counter(d.model for d in self.devices)
        return (
            f"设备 {len(self.devices)} 台："
            + "、".join(f"{m}×{c}" for m, c in model_count.items())
            + f"\n接口 {len(self.interfaces)} 个"
            + f"\nVLAN {len(self.vlans)} 条"
            + f"\nVRRP {len(self.vrrps)} 组"
            + f"\n路由 {len(self.routes)} 条"
            + f"\nACL 规则 {len(self.acls)} 条"
            + f"\n安全策略 {len(self.policies)} 条"
            + f"\n验证项 {len(self.verifies)} 条"
        )


# 辅助函数

def get_model_spec(model: str) -> Optional[Dict[str, Any]]:
    """获取型号定义"""
    return MODEL_SLOTS.get(model)


def get_cli_names(model: str) -> List[str]:
    """获取型号的所有 CLI 接口名"""
    spec = MODEL_SLOTS.get(model)
    return spec["cli_names"] if spec else []


def cli_name_to_index(model: str, cli_name: str) -> Optional[int]:
    """把 CLI 接口名换算成 .topo 的扁平索引

    返回 None 表示该型号没有这个接口。
    """
    names = get_cli_names(model)
    try:
        return names.index(cli_name)
    except ValueError:
        return None


def has_console(model: str) -> bool:
    """该型号是否有控制台（能否串口下发）"""
    spec = MODEL_SLOTS.get(model)
    return spec["has_console"] if spec else False
