"""防火墙生成器（USG6000V）。

骨架结构（实测，206 行）：
    空行
    !Software Version V500R005C10SPC300
    !Last configuration was saved at ...   ← 这行要改
    sysname TEST-FW
    ...大量系统默认段（l2tp / ipsec / web-manager / ike / aaa / pki ...）
    interface GigabitEthernet0/0/0
     undo shutdown
     ip binding vpn-instance default
     ip address 192.168.0.1 255.255.255.0    ← 测试残留，要清
     alias GE0/METH
    interface GigabitEthernet1/0/0 ~ 1/0/6
     undo shutdown                            ← 保留
    firewall zone local / trust / untrust / dmz
     set priority XX
     add interface XXX                        ← 测试残留，要清
    ssh ... / firewall detect ftp
    user-interface ...
    ...各种空策略段（必须保留）
    security-policy
     rule name test_rule                      ← 要替换
      source-zone trust
      destination-zone untrust
      action permit
    auth-policy / traffic-policy / ... 空段（必须保留）
    return

关键点：
1. 只有 8 个 GE 接口：GE0/0/0 + GE1/0/0~GE1/0/6
2. 每个口都有 undo shutdown，必须保留
3. security-policy 段内的 rule 要按 Excel 生成
4. 各空策略段（auth-policy 等）必须保留，删了可能导入失败
"""

from __future__ import annotations

import re as _re
from collections import OrderedDict
from typing import Dict, List

from core.models import Device, NetworkModel

from .base import BaseGenerator


# : 防火墙支持的 8 个接口
FIREWALL_PORTS = [
    "GigabitEthernet0/0/0",
    "GigabitEthernet1/0/0",
    "GigabitEthernet1/0/1",
    "GigabitEthernet1/0/2",
    "GigabitEthernet1/0/3",
    "GigabitEthernet1/0/4",
    "GigabitEthernet1/0/5",
    "GigabitEthernet1/0/6",
]

# : 四个安全域（实测的固定优先级）
ZONE_PRIORITY = {
    "local": 100,
    "trust": 85,
    "dmz": 50,
    "untrust": 5,
}


def _dedup(items) -> list:
    """去重但保持顺序"""
    seen = []
    for x in items:
        if x and x not in seen:
            seen.append(x)
    return seen


def _addr_2_seg(addr: str) -> str:
    """把地址统一成 eNSP 认的「网段 位数」格式。

    关键（示例实测）：
        正确：source-address 192.168.40.0 24
        错误：source-address 192.168.40.0/24   ← 带斜杠会报错

    输入可能是：
        192.168.40.0/24
        192.168.40.0 24
        192.168.40.0 mask 255.255.255.0
        192.168.40.0
    输出：
        192.168.40.0 24
    """
    s = (addr or "").strip()
    if not s:
        return ""

    def _bits_to_mask(bits: str) -> str:
        """位数 → 点分掩码"""
        try:
            n = int(bits)
        except ValueError:
            return ""
        if not 0 <= n <= 32:
            return ""
        value = (0xFFFFFFFF << (32 - n)) & 0xFFFFFFFF if n else 0
        return ".".join(str((value >> sh) & 0xFF) for sh in (24, 16, 8, 0))

    # 已经是「网段 位数」-> 转成 mask 写法
    parts = s.split()
    if len(parts) == 2 and parts[1].isdigit():
        mask = _bits_to_mask(parts[1])
        return f"{parts[0]} mask {mask}" if mask else s

    # 「网段 mask 掩码」：统一输出点分掩码
    if len(parts) == 3 and parts[1] == "mask":
        mask = parts[2]
        if mask.isdigit():
            mask = _bits_to_mask(mask)
        return f"{parts[0]} mask {mask}" if mask else s

    # 「网段/位数」
    if "/" in s:
        net, bits = s.split("/", 1)
        mask = _bits_to_mask(bits.strip())
        return f"{net.strip()} mask {mask}" if mask else s

    # 只有地址，默认 /32
    return f"{s} mask 255.255.255.255"


class FirewallGenerator(BaseGenerator):
    """防火墙（USG6000V）"""

    SYSMAME_INDENT = ""
    SKELETON = "skeletons/usg6000v.cfg.skeleton"

    def __init__(self, project_root: str):
        super().__init__(project_root)
        self.MODEL = "USG6000V"

# 头部：改 Last saved 时间

    def post_process(self, sk, dev: Device, model: NetworkModel, w: List[str]):
        import datetime
        import re as _re

        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        # 注意：骨架第一个块是「空行 + !Software Version + !Last configuration」合并在一起的，
        # block.head 是空字符串，所以必须按行遍历，不能只判断 head。
        for i, b in enumerate(sk.blocks):
            if "!Last configuration was saved" not in b.text:
                continue
            lines = b.text.split("\n")
            for j, ln in enumerate(lines):
                if ln.startswith("!Last configuration was saved"):
                    lines[j] = f"!Last configuration was saved at {stamp} UTC"
            sk.blocks[i].text = "\n".join(lines)
            break

        # 修复密码：骨架里的 password cipher @%@%... 是「别的设备」生成的密文，
        # 与设备绑定，复制到本设备后无法解密，导致登录失败。
        # 关键（实测 + 官方文档核对）：
        # USG6000V 的 manager-user 只认 password cipher，
        # 写 password simple 会导致密码无效、登录报 Authentication fail。
        # password cipher 后面可以直接跟明文，设备加载时会自己加密存储。
        # 改：密码必须来自 Excel（「设备清单」的「登录密码」列）
        # 之前写死 Admin@12345 —— 这样对不同用户不通用。
        # 没填就用空/跳过（warn 提示）。
        DEFAULT_PW = getattr(dev, "password", "") or ""
        if not DEFAULT_PW:
            w.append("防火墙没填登录密码（设备清单的「登录密码」列）——"
                     "manager-user 密码保持骨架原样")
        for i, b in enumerate(sk.blocks):
            if "password cipher" not in b.text or not DEFAULT_PW:
                continue
            lines = b.text.split("\n")
            for j, ln in enumerate(lines):
                m = _re.match(r"^(\s*)password\s+cipher\s+.*$", ln)
                if m:
                    lines[j] = f"{m.group(1)}password cipher {DEFAULT_PW}"
            sk.blocks[i].text = "\n".join(lines)

        # 清理连续 #
        cleaned = []
        prev_hash = False
        for b in sk.blocks:
            is_hash = b.text.strip() == "#"
            if is_hash and prev_hash:
                continue
            cleaned.append(b)
            prev_hash = is_hash
        sk.blocks = cleaned

# 接口

    def _set_interfaces(self, sk, dev: Device, model: NetworkModel, w: List[str]):
        ifaces = self.dev_interfaces(dev, model)
        cfg_by_port = {i.name: i for i in ifaces}

        existing: Dict[str, object] = {}
        for b in sk.blocks:
            if b.head.startswith("interface "):
                port = b.head[len("interface "):].strip()
                existing[port] = b

        # 从骨架自动识别管理口：带 alias xxx/METH 的就是管理口。
        # 不硬编码端口名，换型号（GE0/0/1 或 MEth0/0/0）也能正确识别。
        mgmt_ports: Dict[str, str] = {}     # port -> alias 值
        mgmt_bindings: Dict[str, bool] = {}  # port -> 是否有 ip binding vpn-instance
        for port, b in existing.items():
            text = b.text
            m = _re.search(r"^\s+alias\s+(\S*METH\S*)\s*$", text, _re.M)
            if m:
                mgmt_ports[port] = m.group(1)
            if _re.search(r"^\s+ip binding vpn-instance\s+", text, _re.M):
                mgmt_bindings[port] = True

        # 处理每个物理接口
        for port in FIREWALL_PORTS:
            b = existing.get(port)
            if b is None:
                continue

            itf = cfg_by_port.get(port)
            is_mgmt = port in mgmt_ports

            # 基础：undo shutdown 保留
            children: List[str] = [" undo shutdown"]

            # V2.3 链路聚合成员口：与 router 同款写法（防火墙 eth-trunk 挂在成员口）
            # 通用性补齐：之前 firewall 完全没处理 aggregation -> 静默丢弃
            if itf and getattr(itf, "aggregation", ""):
                agg = itf.aggregation.strip()
                if agg.lower().startswith("eth-trunk"):
                    num = agg[len("eth-trunk"):].strip() or "1"
                    children.append(f" eth-trunk {num}")

            # 管理口保留骨架里的 ip binding vpn-instance
            if mgmt_bindings.get(port):
                children.append(" ip binding vpn-instance default")

            if itf and itf.mode == "l3" and itf.ip and itf.mask:
                dotted = self.mask_to_dotted(itf.mask)
                children.append(f" ip address {itf.ip} {dotted}")
                # 管理口不加 service-manage（Alias 必须紧跟 ip address），
                # 业务口才需要允许 ping
                if not is_mgmt:
                    children.append(" service-manage ping permit")
                if itf.description and not is_mgmt:
                    children.append(f" description {itf.description}")
            elif itf and itf.description:
                children.append(f" description {itf.description}")

            # 管理口的 alias 必须放在最后（骨架原顺序：ip address -> alias）
            if is_mgmt:
                children.append(f" alias {mgmt_ports[port]}")

            b.text = "\n".join([f"interface {port}"] + children)

# V2.3 链路聚合聚合口（Eth-TrunkN）：骨架里没有，需新建
        # 通用性补齐：Eth-Trunk 聚合口在 USG 骨架中不存在
        # （只有 8 个物理口）；若不创建，成员口的 `eth-trunk 1` 会引用不存在的接口。
        new_aggs = [i for i in ifaces
                    if i.name.lower().startswith("eth-trunk") and i.name not in existing]
        if new_aggs:
            Block = type(sk.blocks[0])
            # 插到最后一个物理口段之后（GigabitEthernet1/0/6 之后）
            pos = None
            for i, b in enumerate(sk.blocks):
                if b.head.startswith("interface Virtual-if"):
                    pos = i
                    break
            if pos is None:
                pos = len(sk.blocks) - 1
            for k, agg_itf in enumerate(new_aggs):
                kids = []
                if agg_itf.mode == "l3" and agg_itf.ip and agg_itf.mask:
                    kids.append(f" ip address {agg_itf.ip} {self.mask_to_dotted(agg_itf.mask)}")
                if agg_itf.description:
                    kids.append(f" description {agg_itf.description}")
                text = "\n".join([f"interface {agg_itf.name}"] + kids)
                sk.blocks.insert(pos + k * 2, Block(text=text))
                sk.blocks.insert(pos + k * 2 + 1, Block(text="#"))

# VLAN / VRRP：防火墙一般不配

    def _set_vlans(self, sk, dev: Device, model: NetworkModel, w: List[str]):
        vlans = self.dev_vlans(dev, model)
        if vlans:
            w.append(f"{dev.name} 是防火墙，VLAN 配置已忽略")

    def _set_vrrp(self, sk, dev: Device, model: NetworkModel, w: List[str]):
        vrrps = self.dev_vrrps(dev, model)
        if vrrps:
            w.append(f"{dev.name} 是防火墙，VRRP 配置已忽略")

# 安全域

    def _set_zones(self, sk, dev: Device, model: NetworkModel, w: List[str]):
        """按 Excel 的「安全域接口」Sheet 填充各安全域的接口成员。

        骨架里已经定义了 local/trust/untrust/dmz 四个域及其 priority，
        只需重写 add interface 部分。
        """
        zone_ifaces: Dict[str, List[str]] = {}
        for zi in model.zone_interfaces:
            if zi.device != dev.name:
                continue
            zone_ifaces.setdefault(zi.zone, []).append(zi.interface)

        # 重写每个 zone 段
        for i, b in enumerate(sk.blocks):
            if not b.head.startswith("firewall zone "):
                continue
            zone_name = b.head[len("firewall zone "):].strip()

            # 不能写 `set priority XXX`
            # 系统预定义的安全域（local/trust/untrust/dmz）优先级不能被修改：
            # [FW1-zone-trust]set priority 85
            # Error: Can not modify priority of system security zone.
            # 而且它们的默认优先级本来就是 100/85/50/5（与 ZONE_PRIORITY 一致），
            # 不需要再设。
            lines = [f"firewall zone {zone_name}"]

            for iface in zone_ifaces.get(zone_name, []):
                lines.append(f" add interface {iface}")

            sk.blocks[i].text = "\n".join(lines)

            # 清掉可能紧跟的测试残留段
        # 检查是否有 Excel 用了骨架里没有的域
        for zone in zone_ifaces:
            if zone not in ZONE_PRIORITY:
                w.append(f"安全域 {zone} 不在标准四域内（local/trust/untrust/dmz）")

# 安全策略

    def _set_policies(self, sk, dev: Device, model: NetworkModel, w: List[str]):
        policies = self.dev_policies(dev, model)

        # 找 security-policy 段
        target_idx = None
        for i, b in enumerate(sk.blocks):
            if b.head == "security-policy":
                target_idx = i
                break

        if target_idx is None:
            if policies:
                w.append("骨架中未找到 security-policy 段，策略未生成")
            return

        lines = ["security-policy"]

        if not policies:
            # 没有策略：保留一个空的 security-policy 段
            sk.blocks[target_idx].text = "\n".join(lines)
            return

        # 按规则名分组：同名规则的多行（如 local_to_all 写了 3 个 destination-zone）
        # 要合并成一条规则，多个 destination-zone 分行写。
        # 这是示例真实配置的做法：
        # rule name local_to_all
        # source-zone local
        # destination-zone trust
        # destination-zone untrust
        # destination-zone dmz
        # service icmp
        # action permit
        from collections import OrderedDict
        groups: "OrderedDict[str, list]" = OrderedDict()
        for p in policies:
            groups.setdefault(p.rule_name, []).append(p)

        for rule_name, rows in groups.items():
            first = rows[0]
            lines.append(f" rule name {rule_name}")

            # 源域（可能多行不同，但通常只有一个）
            for zone in _dedup([r.source_zone for r in rows]):
                lines.append(f"  source-zone {zone}")

            # 目的域：多个 domain 分行
            for zone in _dedup([r.dest_zone for r in rows]):
                lines.append(f"  destination-zone {zone}")

            # 地址：用「网段 位数」格式，不是「网段/位数」
            src_addrs = _dedup([r.source_addr for r in rows if r.source_addr and r.source_addr != "any"])
            for a in src_addrs:
                lines.append(f"  source-address {_addr_2_seg(a)}")

            dst_addrs = _dedup([r.dest_addr for r in rows if r.dest_addr and r.dest_addr != "any"])
            for a in dst_addrs:
                lines.append(f"  destination-address {_addr_2_seg(a)}")

            # 服务：合并所有行的服务，空格分隔去重
            services: list[str] = []
            for r in rows:
                if not r.service or r.service == "any":
                    continue
                for s in str(r.service).replace(",", " ").split():
                    if s not in services:
                        services.append(s)
            if services:
                lines.append(f"  service {' '.join(services)}")

            # 动作（取第一条，同组应该一致）
            lines.append(f"  action {first.action}")

        sk.blocks[target_idx].text = "\n".join(lines)

# 路由

    def _set_routes(self, sk, dev: Device, model: NetworkModel, w: List[str]):
        routes = self.dev_routes(dev, model)
        if not routes:
            return

        lines: List[str] = []
        for r in routes:
            if r.route_type == "static":
                mask = self.mask_to_dotted(r.mask)
                lines.append(f"ip route-static {r.destination} {mask} {r.next_hop}")

        if not lines:
            return

        Block = type(sk.blocks[0])
        text = "\n".join(lines)
        # 插到 security-policy 之前
        pos = None
        for i, b in enumerate(sk.blocks):
            if b.head == "security-policy":
                pos = i
                break
        if pos is None:
            pos = len(sk.blocks) - 1
        sk.blocks.insert(pos, Block(text=text))
        sk.blocks.insert(pos + 1, Block(text="#"))

# OSPF（V2.4 新增）

    def _set_ospf(self, sk, dev: Device, model: NetworkModel, w: List[str]):
        """防火墙 OSPF（USG6000V 也是华为 VRP，语法同 AR）"""
        text = self._build_ospf_text(dev, model)
        if not text:
            return
        Block = type(sk.blocks[0])
        pos = None
        for i, b in enumerate(sk.blocks):
            if b.head == "security-policy":
                pos = i
                break
        if pos is None:
            pos = len(sk.blocks) - 1
        sk.blocks.insert(pos, Block(text=text))
        sk.blocks.insert(pos + 1, Block(text="#"))

# ACL

    def _set_acls(self, sk, dev: Device, model: NetworkModel, w: List[str]):
        acls = [a for a in model.acls if a.device == dev.name]
        if not acls:
            return

        groups: "OrderedDict[int, list]" = OrderedDict()
        for a in acls:
            groups.setdefault(a.acl_number, []).append(a)

        blocks: List[str] = []
        for num, rules in groups.items():
            lines = [f"acl number {num}"]
            for r in sorted(rules, key=lambda x: x.rule_id):
                if r.source:
                    wc = r.wildcard or "0"
                    lines.append(f" rule {r.rule_id} {r.action} source {r.source} {wc}")
                else:
                    lines.append(f" rule {r.rule_id} {r.action}")
            blocks.append("\n".join(lines))

        Block = type(sk.blocks[0])
        text = "\n#\n".join(blocks)
        # 同路由器：ACL 要在 interface 之前定义，避免被引用的命令先执行而失败
        pos = None
        for i, b in enumerate(sk.blocks):
            if b.head.startswith("interface "):
                pos = i
                break
        if pos is None:
            pos = len(sk.blocks) - 1
        Block = type(sk.blocks[0])
        sk.blocks.insert(pos, Block(text=text))
        sk.blocks.insert(pos + 1, Block(text="#"))

# 主流程：防火墙要额外处理安全域

    def generate(self, device: Device, model: NetworkModel, progress=None):
        # 把 _set_zones 挂在 policies 之前
        orig = self._set_policies

        def wrapped(sk, dev, m, w):
            self._set_zones(sk, dev, m, w)
            orig(sk, dev, m, w)

        self._set_policies = wrapped
        try:
            return super().generate(device, model, progress)
        finally:
            self._set_policies = orig

    def pre_config_commands(self) -> List[str]:
        # 不要在 user view 执行 undo info-center enable
        # FW1 在 <HOST> 用户视图下执行会报：
        # undo info-center enable
        # ^
        # Error: Unrecognized command found at '^' position.
        # 必须在 system-view 之后执行。
        # 这里返回空，改为由 system_view_commands() 输出。
        return []

    def system_view_commands(self) -> List[str]:
        """system-view 之后立即执行的命令（防火无关日志）"""
        return ["undo info-center enable"]
