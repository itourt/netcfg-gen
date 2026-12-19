"""eNSP .topo 文件写入

格式规则（全部来自 2026-12-13 实机验证，以及 40 个官方样例的交叉分析）：

    <?xml version="1.0" encoding="UNICODE" ?>
    <topo version="1.3.00.100">
        <devices>
            <dev id="UUID" name="..." model="..." settings="" com_port="..." bootmode="0"
                 cx="..." cy="..." edit_left="..." edit_top="...">
                <slot ...>
                    <interface ... />
                </slot>
            </dev>
        </devices>
        <lines>
            <line srcDeviceID="..." destDeviceID="...">
                <interfacePair lineName="Copper" srcIndex="..." ... tarIndex="..." ... />
            </line>
        </lines>
        <shapes>    ← 分区矩形（可空）
        </shapes>
        <txttips>   ← 文字注释（可空）
        </txttips>
    </topo>

关键实测结论
============
1. **编码**：GBK（本项目所有样例都是 GBK；XML 声明写 UNICODE 但实际存 GBK）
   —— 写成 UTF-8 会导致 eNSP 打开空白画布，且不给任何报错
2. **换行**：CRLF
3. **edit_left = cx + 27，edit_top = cy + 54**（40 个官方样例无一例外）
4. **端口索引是扁平序号**，从 0 开始，顺序 = slot 里 interface 的声明顺序
   - S3700: 0~21 → Ethernet0/0/1~22，22 → GE0/0/1，23 → GE0/0/2
   - S5700: 0~23 → GE0/0/1~24
   - AR2220: 0 → GE0/0/0，1 → GE0/0/1，2 → GE0/0/2
   - PC/Server: 0 → Ethernet0/0/1
   - USG6000V(USG6000V): 0 → GE0/0/0，1~7 → GE1/0/0~1/0/6
5. **txttip 尺寸**：宽 = 最长行显示宽度 × 7.9 + padding，高 = 行数 × 16 + 2
6. **图标下方有 eNSP 自动渲染的标签**（设备名 + 接口名），注释必须放在 cy+100 以下
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Dict, List, Optional

from core.models import MODEL_SLOTS, Device, NetworkModel

from .layout_bridge import LayoutPlan

CRLF = "\r\n"

# : eNSP 写出的 topo 版本号
TOPO_VERSION = "1.3.00.100"

# : 文件编码（实测必须是 GBK，UTF-8 会静默失败）
TOPO_ENCODING = "gbk"

# : UUID 命名空间（固定值，保证同一设备名生成同一 UUID）
_TOPO_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_DNS, "topo-generator.bysj.local")


# 端口索引映射

def model_cli_names(model: str) -> List[str]:
    """返回某型号的 CLI 端口名列表（顺序 = 扁平索引）"""
    info = MODEL_SLOTS.get(model)
    if not info:
        return []
    return list(info.get("cli_names", []))


def port_to_index(model: str, port: str) -> Optional[int]:
    """端口名 → 扁平索引。

    Args:
        model: 设备型号
        port:  端口名，如 "GigabitEthernet0/0/3" / "Ethernet0/0/1"

    Returns:
        扁平索引，找不到返回 None
    """
    names = model_cli_names(model)
    if not names:
        return None

    # 精确匹配
    if port in names:
        return names.index(port)

    # 兼容简写：GE0/0/3 / Gi0/0/3 / Eth0/0/1 / Ethernet0/0/1
    norm = _normalize_port(port)
    for i, n in enumerate(names):
        if _normalize_port(n) == norm:
            return i
    return None


def _normalize_port(port: str) -> str:
    """把端口名归一化，便于比较

    GigabitEthernet0/0/3 → ge0/0/3
    GE0/0/3              → ge0/0/3
    Gi0/0/3              → ge0/0/3
    Ethernet0/0/1        → eth0/0/1
    Eth0/0/1             → eth0/0/1
    """
    s = (port or "").strip().lower().replace(" ", "")
    for full, short in (
        ("gigabitethernet", "ge"),
        ("ethernet", "eth"),
        ("serial", "ser"),
    ):
        if s.startswith(full):
            s = short + s[len(full):]
            break
    # Gi -> Ge
    if s.startswith("gi") and not s.startswith("gig"):
        s = "ge" + s[2:]
    return s


def index_to_port(model: str, idx: int) -> Optional[str]:
    """扁平索引 → 端口名"""
    names = model_cli_names(model)
    if 0 <= idx < len(names):
        return names[idx]
    return None


# XML 片段生成

def _new_uuid(seed: str = "") -> str:
    """生成设备 UUID（大写，与 eNSP 老版本一致）

    设计要点：**确定性**
        同样的设备名 → 同样的 UUID。
        这样同一份 Excel 反复生成，产物逐字节一致，
        便于回归测试比对、版本管理、以及排查「明明没改为什么文件变了」。

        用 uuid5（基于 SHA-1 的命名空间 UUID）保证：
          - 确定性：同一 seed 永远同一结果
          - 唯一性：不同 seed 几乎不可能碰撞
          - 格式合法：符合 RFC 4122

    Args:
        seed: 种子字符串（通常用设备名）。为空时退回随机 UUID。
    """
    if not seed:
        return str(uuid.uuid4()).upper()
    # 固定命名空间 -> 结果稳定
    return str(uuid.uuid5(_TOPO_NAMESPACE, seed)).upper()


def build_slot_xml(model: str) -> List[str]:
    """生成 <slot> 段（含所有 <interface>）"""
    info = MODEL_SLOTS.get(model)
    if not info:
        return []

    lines = []
    if info.get("enum_mode"):
        # 枚举式（防火墙）：每个接口单独一行
        lines.append(f'            <slot {info["slot_attrs"]}>')
        for (slot_idx, if_idx) in info.get("enum_interfaces", []):
            lines.append(
                f'                <interface category="Ethernet" type="GE" '
                f'slotIndex="{slot_idx}" cardIndex="0" interfaceIndex="{if_idx}" />'
            )
    else:
        # 计数式（交换机/路由器/PC）：按 interfacename + count
        lines.append(f'            <slot {info["slot_attrs"]}>')
        for itf in info.get("interfaces", []):
            lines.append(
                f'                <interface sztype="{itf["sztype"]}" '
                f'interfacename="{itf["interfacename"]}" count="{itf["count"]}" />'
            )

    lines.append("            </slot>")
    return lines


def _esc_attr(s: str) -> str:
    """XML 属性值转义"""
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _esc_tip_text(s: str) -> str:
    """注释内容转义（换行换成 eNSP 认识的字符实体）"""
    return (_esc_attr(s).replace("\r\n", "&#x0D;&#x0A;")
            .replace("\n", "&#x0D;&#x0A;"))


def _fmt_coord(v: float) -> str:
    """坐标格式：6 位小数"""
    return f"{v:.6f}"


# 主生成器

# PC / Server settings 生成
# 为什么需要
# PC 和 Server 没有命令行（com_port=0），无法导入 cfg、也无法串口下发。
# 它们的 IP/掩码/网关只能写在 .topo 文件的 devices/settings 属性里。
# 之前生成拓扑时 settings="" 恒为空 -> PC 配置丢失。
# 格式来源
# 1. PC: eNSP 官方 40 个样例（Campus_Network.topo 等）+ GitHub
# zhugeqianli/ensp-lab-automation 的 make_topo.py 双重验证
# 2. PC 的 -simpc_hostname：来自 实测记录
# settings=" -simpc_hostname pc1 -simpc_ip 192.168.20.10 ..."
# 要写，值 = 设备名小写
# 3. Server: 来自 记录
# settings="-domain 0 -eth 54-89-98-6B-07-3D -ipaddr 10.0.3.10 ..."
# 格式要点
# · PC 的 settings 以空格开头（" -simpc_hostname ..."），末尾带空格
# · 每个参数之间用 " "（两个空格）分隔（官方样例如此）
# · MAC 必须 6 段（54-89-98-XX-XX-XX），否则 eNSP 静默丢弃该设备
# · Server 的 settings 不以空格开头

# : PC settings 模板（{hostname} 在最前）
_PC_SETTINGS_TEMPLATE = (
    " -simpc_hostname {hostname}"
    "  -simpc_ip {ip}  -simpc_mask {mask}  -simpc_gateway {gateway}"
    "  -simpc_mac {mac}"
    "  -simpc_mc_dstip 0.0.0.0  -simpc_mc_dstmac 00-00-00-00-00-00"
    "  -simpc_dns1 {dns1}  -simpc_dns2 0.0.0.0"
    "  -simpc_ipv6 ::  -simpc_prefix 128  -simpc_gatewayv6 ::"
    "  -simpc_dhcp_state 0  -simpc_dhcpv6_state 0  -simpc_dns_auto_state 0"
    "  -simpc_igmp_version 1"
    "  -simpc_group_ip_start 0.0.0.0  -simpc_src_ip_start 0.0.0.0"
    "  -simpc_group_num 0  -simpc_group_step 0  -simpc_src_num 0  -simpc_src_step 0"
    "  -simpc_type MODE_IS_INCLUDE "
)

# : Server settings 模板（{mac} 在 -eth 后）
_SERVER_SETTINGS_TEMPLATE = (
    "-domain 0 -eth {mac}"
    " -ipaddr {ip} -ipmask {mask} -gateway {gateway}"
    " -dns1 {dns1} -dns2 0.0.0.0"
)


def _pc_mac(device_name: str) -> str:
    """确定性 MAC（同设备名永远同 MAC）

    用 54-89-98 前缀（华为 PC 的 OUI），后 3 段用名字的 md5 派生。
    """
    import hashlib
    digest = hashlib.md5(("mac:" + device_name).encode("utf-8")).hexdigest().upper()
    return f"54-89-98-{digest[0:2]}-{digest[2:4]}-{digest[4:6]}"


def _server_mac(device_name: str) -> str:
    import hashlib
    digest = hashlib.md5(("mac:" + device_name).encode("utf-8")).hexdigest().upper()
    return f"00-E0-FC-{digest[0:2]}-{digest[2:4]}-{digest[4:6]}"


def build_terminal_settings(model: NetworkModel, device_name: str) -> str:
    """给 PC / Server 生成 settings 字符串

    Args:
        model:        NetworkModel（含 model.terminals）
        device_name:  设备名（如 PC1 / WEB）

    Returns:
        settings 字符串；如果是网络设备或找不到终端配置，返回空串 ""
    """
    # 找设备型号
    dev = None
    for d in model.devices:
        if d.name == device_name:
            dev = d
            break
    if dev is None:
        return ""

    model_upper = dev.model.upper()
    if model_upper not in ("PC", "SERVER"):
        return ""

    # 找终端配置（Excel「终端配置」Sheet）
    t = None
    for tc in model.terminals:
        if tc.device == device_name:
            t = tc
            break
    if t is None or not t.ip:
        return ""      # 没配终端 IP → settings 留空（eNSP 打开 PC 是默认 0.0.0.0）

    mask = t.mask or "255.255.255.0"
    gw = t.gateway or "0.0.0.0"
    dns1 = t.dns or "0.0.0.0"

    if model_upper == "PC":
        return _PC_SETTINGS_TEMPLATE.format(
            # 用户指出：PC 主机名严格区分大小写 -> 必须和 Excel 里的
            # 设备名完全一致（Excel 写 PC3 -> 拓扑里主机名就是 PC3；
            # 用户写 pc3 -> 就是 pc3）。不能再 .lower()。
            hostname=device_name,
            ip=t.ip,
            mask=mask,
            gateway=gw,
            mac=_pc_mac(device_name),
            dns1=dns1,
        )
    else:  # SERVER
        return _SERVER_SETTINGS_TEMPLATE.format(
            mac=_server_mac(device_name),
            ip=t.ip,
            mask=mask,
            gateway=gw,
            dns1=dns1,
        )


class TopoWriter:
    """把布局方案写成 .topo 文件"""

    def __init__(self, model: NetworkModel, plan: LayoutPlan):
        self.model = model
        self.plan = plan
        self.warnings: List[str] = []

        # 设备名 -> Device
        self._dev_by_name: Dict[str, Device] = {
            d.name: d for d in model.devices
        }

        # 预生成 UUID（同一台设备在多处引用要一致）
        self._uuid: Dict[str, str] = {}

# 对外

    def build(self) -> str:
        """生成完整的 .topo 文本"""
        lines: List[str] = []
        lines.append('<?xml version="1.0" encoding="UNICODE" ?>')
        lines.append(f'<topo version="{TOPO_VERSION}">')

        lines.extend(self._build_devices())
        lines.extend(self._build_lines())
        lines.extend(self._build_shapes())
        lines.extend(self._build_txttips())

        lines.append("</topo>")
        return CRLF.join(lines) + CRLF

    def save(self, path: str | Path) -> Path:
        """写文件（GBK + CRLF）"""
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        content = self.build()
        p.write_bytes(content.encode(TOPO_ENCODING, errors="replace"))
        return p

# 设备

    def _build_devices(self) -> List[str]:
        lines = ["    <devices>"]
        for dev in self.model.devices:
            pos = self.plan.layout.pos(dev.name)
            if pos is None:
                self.warnings.append(f"{dev.name} 不在布局结果里，已跳过")
                continue
            cx, cy = pos
            self._uuid[dev.name] = _new_uuid(dev.name)

            # PC / Server 的 settings：从 Excel「终端配置」Sheet 生成
            # （修：之前恒为 ""，PC 配置丢失）
            settings = build_terminal_settings(self.model, dev.name)

            attrs = [
                f'id="{self._uuid[dev.name]}"',
                f'name="{_esc_attr(dev.name)}"',
                f'model="{_esc_attr(dev.model)}"',
                f'settings="{_esc_attr(settings)}"',
                f'com_port="{dev.com_port if dev.com_port is not None else 0}"',
                'bootmode="0"',
                f'cx="{_fmt_coord(cx)}"',
                f'cy="{_fmt_coord(cy)}"',
                f'edit_left="{int(cx + 27)}"',
                f'edit_top="{int(cy + 54)}"',
            ]
            lines.append(f"        <dev {' '.join(attrs)}>")
            lines.extend(build_slot_xml(dev.model))
            lines.append("        </dev>")

        lines.append("    </devices>")
        return lines

# 连线

    def _build_lines(self) -> List[str]:
        """从接口配置的「对端设备/对端接口」生成连线。

        只处理 A→B 一次（按设备清单顺序），避免重复。
        """
        lines = ["    <lines>"]
        seen: set = set()

        for itf in self.model.interfaces:
            if not itf.peer_device or not itf.peer_interface:
                continue

            a, b = itf.device, itf.peer_device
            if a not in self._uuid or b not in self._uuid:
                continue

            # 去重（无向边只画一次）
            key = tuple(sorted([f"{a}:{itf.name}", f"{b}:{itf.peer_interface}"]))
            if key in seen:
                continue
            seen.add(key)

            da = self._dev_by_name.get(a)
            db = self._dev_by_name.get(b)
            if not da or not db:
                continue

            ia = port_to_index(da.model, itf.name)
            ib = port_to_index(db.model, itf.peer_interface)

            if ia is None:
                self.warnings.append(
                    f"{a}：端口 {itf.name} 不在 {da.model} 的接口列表里，该连线已跳过"
                )
                continue
            if ib is None:
                self.warnings.append(
                    f"{b}：端口 {itf.peer_interface} 不在 {db.model} 的接口列表里，"
                    f"该连线已跳过"
                )
                continue

            ax, ay = self.plan.layout.pos(a)
            bx, by = self.plan.layout.pos(b)

            lines.append(
                f'        <line srcDeviceID="{self._uuid[a]}" '
                f'destDeviceID="{self._uuid[b]}">'
            )
            lines.append(
                f'            <interfacePair lineName="Copper" '
                f'srcIndex="{ia}" srcBoundRectIsMoved="0" '
                f'srcBoundRect_X="{_fmt_coord(ax)}" srcBoundRect_Y="{_fmt_coord(ay)}" '
                f'srcOffset_X="0.000000" srcOffset_Y="0.000000" '
                f'tarIndex="{ib}" tarBoundRectIsMoved="0" '
                f'tarBoundRect_X="{_fmt_coord(bx)}" tarBoundRect_Y="{_fmt_coord(by)}" '
                f'tarOffset_X="0.000000" tarOffset_Y="0.000000" />'
            )
            lines.append("        </line>")

        lines.append("    </lines>")
        return lines

# 分区

    def _build_shapes(self) -> List[str]:
        lines = ["    <shapes>"]
        for area in self.plan.areas:
            lines.append(
                f'        <shape type="1" filloption="0" color="{area.color}" '
                f'upleftcorner="{area.left},{area.top}" '
                f'width="{area.right - area.left}" '
                f'height="{area.bottom - area.top}" '
                f'startpt="0,0" endpt="0,0" borderStyle="1" borderWidth="2" />'
            )
        lines.append("    </shapes>")
        return lines

# 注释

    def _build_txttips(self) -> List[str]:
        lines = ["    <txttips>"]
        for tip in self.plan.tips:
            from topo_layout.engine import tip_size  # 避免循环导入
            w, h = tip_size(tip.text)
            lines.append(
                f'        <txttip left="{tip.left}" top="{tip.top}" '
                f'right="{tip.left + w}" bottom="{tip.top + h}" '
                f'content="{_esc_tip_text(tip.text)}" '
                f'fontname="Consolas" fontstyle="0" editsize="100" '
                f'txtcolor="-16777216" txtbkcolor="-7278960" charset="1" />'
            )
        lines.append("    </txttips>")
        return lines
