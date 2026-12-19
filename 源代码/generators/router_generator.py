"""路由器生成器（AR2220）。

骨架结构（实测）：
    空行
    [V200R003C00]
     sysname TEST-AR              ← 注意：前面有 1 个空格！
     snmp-agent local-engineid ...  ← 默认段，保留
     clock timezone ...             ← 默认段，保留
    aaa ...（默认段，保留）
    firewall zone Local
     priority 15
    interface GigabitEthernet0/0/0
     ip address ...
    interface GigabitEthernet0/0/1   ← 空
    interface GigabitEthernet0/0/2   ← 空
    interface NULL0
    ip route-static ...
    user-interface con 0
    wlan ac
    return

关键差异：sysname 段前面有 1 个空格缩进（骨架实测）。
"""

from __future__ import annotations

from collections import OrderedDict
from typing import List

from core.models import Device, NetworkModel

from .base import BaseGenerator


# : 常见端口 ↔ 服务名（华为 VRP 都认，用服务名与示例配置一致）
_PORT_SERVICE = {
    (80,   "tcp"): "www",
    (21,   "tcp"): "ftp",
    (23,   "tcp"): "telnet",
    (25,   "tcp"): "smtp",
    (110,  "tcp"): "pop3",
    (443,  "tcp"): "https",
    (3389, "tcp"): "ms-rdp",
    (53,   "udp"): "dns",
    (53,   "tcp"): "dns",
    (69,   "udp"): "tftp",
    (161,  "udp"): "snmp",
}


def _port_to_service(port: int, proto: str) -> str:
    """端口号 → 服务名（认不出来就用数字）"""
    return _PORT_SERVICE.get((int(port), proto.lower()), str(port))


class RouterGenerator(BaseGenerator):
    """路由器（AR2220）"""

    SYSMAME_INDENT = " "        # AR2220 的 sysname 前有 1 空格（骨架实测）
    SKELETON = "skeletons/ar2220.cfg.skeleton"

    def __init__(self, project_root: str):
        super().__init__(project_root)
        self.MODEL = "AR2220"

# sysname：AR 要带 1 空格

    def _set_sysname(self, sk, dev: Device, w: List[str]):
        if not sk.replace_text("sysname", " " + f"sysname {dev.name}"):
            w.append("骨架中未找到 sysname 段")

# VLAN：路由器不需要

    def _set_vlans(self, sk, dev: Device, model: NetworkModel, w: List[str]):
        vlans = self.dev_vlans(dev, model)
        if vlans:
            w.append(f"{dev.name} 是路由器，VLAN 配置已忽略（路由器用子接口或物理口）")

# 接口

    def _set_interfaces(self, sk, dev: Device, model: NetworkModel, w: List[str]):
        ifaces = self.dev_interfaces(dev, model)
        cfg_by_port = {i.name: i for i in ifaces}

        existing = {}
        for b in sk.blocks:
            if b.head.startswith("interface "):
                port = b.head[len("interface "):].strip()
                existing[port] = b

        # 清掉骨架里残留的测试 IP（GE0/0/0 有 10.9.8.1）
        for port, b in existing.items():
            b.text = f"interface {port}"

        # 填充 Excel 配的接口
        for itf in ifaces:
            b = existing.get(itf.name)
            if b is None:
                # 骨架没有这个口 -> 新建
                new_text = self._build_interface_text(itf)
                Block = type(sk.blocks[0])
                pos = len(sk.blocks) - 1
                for i, bb in enumerate(sk.blocks):
                    if bb.head.startswith("ip route-static"):
                        pos = i
                        break
                sk.blocks.insert(pos, Block(text=new_text))
                sk.blocks.insert(pos + 1, Block(text="#"))
                continue
            b.text = self._build_interface_text(itf)

    def _build_interface_text(self, itf) -> str:
        children: List[str] = []
        # V2.3 链路聚合成员口
        if getattr(itf, "aggregation", ""):
            agg = itf.aggregation.strip()
            if agg.lower().startswith("eth-trunk"):
                num = agg[len("eth-trunk"):].strip() or "1"
                children.append(f" eth-trunk {num}")
        if itf.mode == "l3":
            if itf.ip and itf.mask:
                dotted = self.mask_to_dotted(itf.mask)
                children.append(f" ip address {itf.ip} {dotted}")
            if itf.description:
                children.append(f" description {itf.description}")
        else:
            if itf.description:
                children.append(f" description {itf.description}")
        return "\n".join([f"interface {itf.name}"] + children)

    def _set_vrrp(self, sk, dev: Device, model: NetworkModel, w: List[str]):
        vrrps = self.dev_vrrps(dev, model)
        if vrrps:
            w.append(f"{dev.name} 是路由器，VRRP 配置已忽略")

# 路由

    def _set_routes(self, sk, dev: Device, model: NetworkModel, w: List[str]):
        routes = self.dev_routes(dev, model)

        # 清掉骨架里残留的测试路由
        for i, b in enumerate(sk.blocks):
            if b.head.startswith("ip route-static"):
                sk.blocks[i].text = ""
        sk.blocks = [b for b in sk.blocks if b.text != ""]

        if not routes:
            return

        lines: List[str] = []
        for r in routes:
            mask = self.mask_to_dotted(r.mask)
            if r.route_type == "static":
                lines.append(f"ip route-static {r.destination} {mask} {r.next_hop}")

        if not lines:
            return

        Block = type(sk.blocks[0])
        text = "\n".join(lines)
        pos = None
        for i, b in enumerate(sk.blocks):
            if b.head.startswith("user-interface"):
                pos = i
                break
        if pos is None:
            pos = len(sk.blocks) - 1
        sk.blocks.insert(pos, Block(text=text))
        sk.blocks.insert(pos + 1, Block(text="#"))

# ACL 与 NAT（路由器的核心用途）

    def _set_acls(self, sk, dev: Device, model: NetworkModel, w: List[str]):
        acls = [a for a in model.acls if a.device == dev.name]
        if not acls:
            return

        groups: "OrderedDict[int, list]" = OrderedDict()
        for a in acls:
            groups.setdefault(a.acl_number, []).append(a)

        blocks: List[str] = []
        for num, rules in groups.items():
            # 基本 ACL（2000-2999）还是高级 ACL（3000-3999）
            if 2000 <= num <= 2999:
                lines = [f"acl number {num}"]
            else:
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

        # 关键：ACL 必须插在 interface 段之前！
        # 原因（实测发现）：配置文件是顺序加载的。
        # interface 下有 `nat outbound 2000`，它引用 ACL 2000。
        # 如果 ACL 2000 在后面才定义，加载到 nat outbound 时
        # ACL 还不存在，命令会失败——而且导入过程不报错，
        # 结果就是 display nat outbound 显示 Total:0。
        pos = None
        for i, b in enumerate(sk.blocks):
            if b.head.startswith("interface "):
                pos = i
                break
        if pos is None:
            pos = len(sk.blocks) - 1
        sk.blocks.insert(pos, Block(text=text))
        sk.blocks.insert(pos + 1, Block(text="#"))

    def _set_policies(self, sk, dev: Device, model: NetworkModel, w: List[str]):
        policies = self.dev_policies(dev, model)
        if policies:
            w.append(f"{dev.name} 是路由器，安全策略已忽略（应由防火墙承担）")

# NAT（路由器的核心功能）

    def _set_nat(self, sk, dev: Device, model: NetworkModel, w: List[str]):
        """生成 NAT 配置。

        Easy IP：在出接口下配 `nat outbound {acl}`
        NAT Server：在出接口下配 `nat server protocol tcp global current-interface {port} inside {ip} {port}`
        """
        nats = [n for n in model.nats if n.device == dev.name]
        if not nats:
            return

        # 按出接口分组，因为命令要配在接口下
        by_iface: Dict[str, List] = {}
        for n in nats:
            if not n.out_interface:
                w.append(f"NAT 规则（第 {n._source_row} 行）没有填出接口，已跳过")
                continue
            by_iface.setdefault(n.out_interface, []).append(n)

        for iface, rules in by_iface.items():
            target_idx = None
            for i, b in enumerate(sk.blocks):
                if b.head == f"interface {iface}":
                    target_idx = i
                    break
            if target_idx is None:
                w.append(f"NAT 出接口 {iface} 在骨架中不存在，已跳过")
                continue

            b = sk.blocks[target_idx]
            lines = b.text.split("\n")

            for n in rules:
                if n.nat_type == "easyip":
                    if not n.acl_number:
                        w.append(f"Easy IP 规则（第 {n._source_row} 行）没有 ACL 编号，已跳过")
                        continue
                    lines.append(f" nat outbound {n.acl_number}")
                elif n.nat_type == "server":
                    if not n.inside_ip or not n.global_port:
                        w.append(f"NAT Server 规则（第 {n._source_row} 行）缺内网 IP 或公网端口，已跳过")
                        continue
                    inside_port = n.inside_port or n.global_port
                    proto = n.protocol or "tcp"
                    # 端口转服务名（与示例真实配置一致：www / ftp）
                    g_port = _port_to_service(n.global_port, proto)
                    i_port = _port_to_service(inside_port, proto)
                    lines.append(
                        f" nat server protocol {proto} global current-interface "
                        f"{g_port} inside {n.inside_ip} {i_port}"
                    )
                else:
                    w.append(f"未知的 NAT 类型 {n.nat_type}（第 {n._source_row} 行），已跳过")

            b.text = "\n".join(lines)

# DHCP（V2.0 新增）

    def _set_dhcp(self, sk, dev: Device, model: NetworkModel, w: List[str]):
        """路由器 DHCP：全局 ip pool + 三层口下 dhcp select global（规则在 base._emit_dhcp）"""
        self._emit_dhcp(sk, dev, model, vlanif_only=False, pool_before=("vlan batch", "interface "))


# OSPF（V2.4 新增）

    def _set_ospf(self, sk, dev: Device, model: NetworkModel, w: List[str]):
        text = self._build_ospf_text(dev, model)
        if not text:
            return
        Block = type(sk.blocks[0])
        # 插在 user-interface 之前（同路由插入位置）
        pos = None
        for i, b in enumerate(sk.blocks):
            if b.head.startswith("user-interface"):
                pos = i
                break
        if pos is None:
            pos = len(sk.blocks) - 1
        sk.blocks.insert(pos, Block(text=text))
        sk.blocks.insert(pos + 1, Block(text="#"))

# 后处理

    def post_process(self, sk, dev: Device, model: NetworkModel, w: List[str]):
        cleaned = []
        prev_hash = False
        for b in sk.blocks:
            is_hash = b.text.strip() == "#"
            if is_hash and prev_hash:
                continue
            cleaned.append(b)
            prev_hash = is_hash
        sk.blocks = cleaned

    def pre_config_commands(self) -> List[str]:
        return []
