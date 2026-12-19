"""交换机生成器（S5700 / S3700）。

骨架结构（实测）：
    空行
    sysname XXX
    vlan batch 10 20 30
    cluster enable / ntdp / ndp
    vlan 10 / description xxx
    aaa ...（默认段，保留）
    interface Vlanif1
    interface Vlanif10 / ip address xxx
    interface GigabitEthernet0/0/1 ...（全部 24 个口都列出）
    return

重要：骨架里带着测试数据（sysname TEST-SW、vlan 10、Vlanif10 的 IP 10.9.9.1），
生成时必须清掉这些污染，只保留真正的系统默认段。
"""

from __future__ import annotations

from collections import OrderedDict
from typing import List

from core.models import Device, NetworkModel

from .base import BaseGenerator


class SwitchGenerator(BaseGenerator):
    """交换机（S5700 / S3700）"""

    SYSMAME_INDENT = ""     # 交换机 sysname 顶格
    SKELETON = "skeletons/s5700.cfg.skeleton"

    def __init__(self, project_root: str, model_name: str = "S5700"):
        super().__init__(project_root)
        self.MODEL = model_name

# VLAN

    def _set_vlans(self, sk, dev: Device, model: NetworkModel, w: List[str]):
        vlans = sorted(self.dev_vlans(dev, model), key=lambda v: v.vlan_id)

# 1) vlan batch 行
        if vlans:
            ids = " ".join(str(v.vlan_id) for v in vlans)
            if not sk.replace_text("vlan batch", f"vlan batch {ids}"):
                sk.insert_after("sysname", f"vlan batch {ids}")
        else:
            sk.remove("vlan batch")

# 2) vlan 详细段（骨架里只有 vlan 10，要替换成全部）
        # 先删掉所有已有 vlan 详细段（注意排除 vlan batch）
        vlan_block_indices = [
            i for i, b in enumerate(sk.blocks)
            if b.head.startswith("vlan ") and not b.head.startswith("vlan batch")
        ]
        insert_pos = vlan_block_indices[0] if vlan_block_indices else None

        # 从后往前删，避免索引错乱
        for i in reversed(vlan_block_indices):
            del sk.blocks[i]

        if not vlans:
            return

        # 组装新的 vlan 段（每段用 # 分隔）
        new_blocks = []
        for v in vlans:
            lines = [f"vlan {v.vlan_id}"]
            if v.description:
                lines.append(f" description {v.description}")
            new_blocks.append("\n".join(lines))

        # 定位插入点：找 "vlan batch" 段之后
        pos = None
        for i, b in enumerate(sk.blocks):
            if b.head.startswith("vlan batch"):
                pos = i + 1
                # 跳过紧随的 #
                while pos < len(sk.blocks) and sk.blocks[pos].text.strip() == "#":
                    pos += 1
                break

        if pos is None:
            pos = insert_pos if insert_pos is not None else len(sk.blocks) - 1

        # 插入：每个 vlan 段后面跟一个 #，最后一个 # 已存在
        for k, text in enumerate(new_blocks):
            sk.blocks.insert(pos + k * 2, type(sk.blocks[0])(text=text))
            sk.blocks.insert(pos + k * 2 + 1, type(sk.blocks[0])(text="#"))

# 接口

    def _clean_skeleton_interface(self, b, port_name: str):
        """清掉骨架里残留的测试配置（如 Vlanif10 的 10.9.9.1）"""
        if port_name.startswith("Vlanif") and port_name != "Vlanif1":
            # Vlanif 段的 IP 由 Excel 决定，骨架里的要清
            return f"interface {port_name}"
        return b.text

    def _set_interfaces(self, sk, dev: Device, model: NetworkModel, w: List[str]):
        ifaces = self.dev_interfaces(dev, model)
        cfg_by_port = {i.name: i for i in ifaces}

        # 收集现有的 interface 段名
        existing = {}
        for b in sk.blocks:
            head = b.head
            if head.startswith("interface "):
                port = head[len("interface "):].strip()
                existing[port] = b

# 1) 先清掉骨架里所有 Vlanif 段的残留 IP
        for port, b in existing.items():
            if port.startswith("Vlanif") and port != "Vlanif1":
                b.text = f"interface {port}"

# 2) VRRP 会往 Vlanif 里追加子命令，先收集
        vrrp_by_vlanif = {}
        for vr in self.dev_vrrps(dev, model):
            vrrp_by_vlanif.setdefault(vr.vlanif, []).append(vr)

# 3) 需要新建的接口汇总（骨架里没有的）
        new_ports: List[str] = []

        for itf in ifaces:
            b = existing.get(itf.name)
            if b is None:
                new_ports.append(itf.name)
                continue
            b.text = self._build_interface_text(itf)

# 4) 新建骨架里没有的接口（如 S3700 的 Ethernet0/0/1）
        if new_ports:
            Block = type(sk.blocks[0])
            iface_by_name = {i.name: i for i in ifaces}

            # 按接口类型分组插入位置
            vlanifs = [p for p in new_ports if p.startswith("Vlanif")]
            eth_ports = [p for p in new_ports if not p.startswith("Vlanif")]

            # Vlanif 插到第一个 GigabitEthernet/Ethernet 段之前
            if vlanifs:
                pos = None
                for i, b in enumerate(sk.blocks):
                    if b.head.startswith("interface GigabitEthernet") or \
                       b.head.startswith("interface Ethernet") or \
                       b.head.startswith("interface MEth"):
                        pos = i
                        break
                if pos is None:
                    pos = len(sk.blocks) - 1
                for k, name in enumerate(vlanifs):
                    text = self._build_interface_text(iface_by_name[name])
                    sk.blocks.insert(pos + k * 2, Block(text=text))
                    sk.blocks.insert(pos + k * 2 + 1, Block(text="#"))

            # 物理口插到 interface NULL0 之前
            if eth_ports:
                pos = None
                for i, b in enumerate(sk.blocks):
                    if b.head == "interface NULL0":
                        pos = i
                        break
                if pos is None:
                    pos = len(sk.blocks) - 1
                for k, name in enumerate(eth_ports):
                    text = self._build_interface_text(iface_by_name[name])
                    sk.blocks.insert(pos + k * 2, Block(text=text))
                    sk.blocks.insert(pos + k * 2 + 1, Block(text="#"))

# 5) 把 VRRP 追加到 Vlanif 段（此时所有 Vlanif 段都已存在）
        for vlanif, vrs in vrrp_by_vlanif.items():
            target = None
            for i, b in enumerate(sk.blocks):
                if b.head == f"interface {vlanif}":
                    target = i
                    break
            if target is None:
                w.append(f"VRRP 所在接口 {vlanif} 不存在，已跳过")
                continue
            b = sk.blocks[target]
            lines = b.text.split("\n")
            for vr in vrs:
                lines.append(f" vrrp vrid {vr.vrid} virtual-ip {vr.virtual_ip}")
                if vr.priority and vr.priority != 100:
                    lines.append(f" vrrp vrid {vr.vrid} priority {vr.priority}")
            b.text = "\n".join(lines)

    def _build_interface_text(self, itf) -> str:
        """生成单个接口的完整段文本

        真机实测（CORE1，S5700）：
           Eth-Trunk 成员口下**不能再配 `port link-type trunk` / `port trunk allow-pass vlan`**
           —— 真机报 `Error: Unrecognized command found at '^' position.`
           成员口只写 `eth-trunk N`（端口属性都配在聚合口 Eth-TrunkN 上）。
           （router_generator 早就这么做了；switch 这里漏了 → 方案E CORE1 第 64 条失败）
        """
        agg = (getattr(itf, "aggregation", "") or "").strip()
        is_member = agg.lower().startswith("eth-trunk")

        children: List[str] = []
        if is_member:
            # 成员口：只挂到聚合组；端口配置（link-type/vlan/description）在 Eth-TrunkN 上
            num = agg[len("eth-trunk"):].strip() or "1"
            children.append(f" eth-trunk {num}")
        elif itf.mode == "access":
            if itf.vlan:
                children.append(" port link-type access")
                children.append(f" port default vlan {itf.vlan}")
            if itf.description:
                children.append(f" description {itf.description}")
        elif itf.mode == "trunk":
            children.append(" port link-type trunk")
            if itf.vlan:
                vlans = str(itf.vlan).replace(",", " ").strip()
                children.append(f" port trunk allow-pass vlan {vlans}")
            if itf.description:
                children.append(f" description {itf.description}")
        elif itf.mode == "l3":
            if itf.ip and itf.mask:
                dotted = self.mask_to_dotted(itf.mask)
                children.append(f" ip address {itf.ip} {dotted}")
            if itf.description:
                children.append(f" description {itf.description}")

        # VRRP 心跳口必须关闭 STP
        # 原因（华为官方 AC6805 案例 + 多方实测）：
        # 两台核心直连会形成环路，STP 默认全局生效，
        # 会把心跳口阻塞掉 -> VRRP 组播报文过不去 ->
        # 两边都收不到对方心跳 -> 同时成为 Master（双主故障）。
        # 识别方式（两种，按优先级）：
        # ① 接口配置的「STP」列显式填 disable ← 推荐，通用
        # ② 描述里含 "heartbeat" 关键字推断 ← 向后兼容老表格
        if itf.stp_disabled:
            children.append(" stp disable")

        return "\n".join([f"interface {itf.name}"] + children)

# VRRP 已合并进 _set_interfaces

    def _set_vrrp(self, sk, dev: Device, model: NetworkModel, w: List[str]):
        # VRRP 的逻辑在 _set_interfaces 里统一处理（需要在对应 Vlanif 段内追加）
        pass

# 路由

    def _set_routes(self, sk, dev: Device, model: NetworkModel, w: List[str]):
        routes = self.dev_routes(dev, model)
        lines: List[str] = []
        for r in routes:
            if r.route_type == "static":
                mask = self.mask_to_dotted(r.mask)
                lines.append(f"ip route-static {r.destination} {mask} {r.next_hop}")

        # 清理骨架里已有的路由（都是测试数据）
        for i, b in enumerate(sk.blocks):
            if b.head.startswith("ip route-static"):
                sk.blocks[i].text = ""
        sk.blocks = [b for b in sk.blocks if b.text != ""]

        if not lines:
            return

        Block = type(sk.blocks[0])
        text = "\n".join(lines)
        # 插到 user-interface 之前
        pos = None
        for i, b in enumerate(sk.blocks):
            if b.head.startswith("user-interface"):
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

        pos = None
        for i, b in enumerate(sk.blocks):
            if b.head.startswith("user-interface"):
                pos = i
                break
        if pos is None:
            pos = len(sk.blocks) - 1
        sk.blocks.insert(pos, Block(text=text))
        sk.blocks.insert(pos + 1, Block(text="#"))

# 安全策略（交换机不支持）

    def _set_policies(self, sk, dev: Device, model: NetworkModel, w: List[str]):
        policies = self.dev_policies(dev, model)
        if policies:
            w.append(f"{dev.name} 是交换机，不支持安全策略，已忽略 {len(policies)} 条")

# DHCP（V2.0 新增）

    def _set_dhcp(self, sk, dev: Device, model: NetworkModel, w: List[str]):
        """交换机 DHCP：全局 ip pool + Vlanif 下 dhcp select global（规则在 base._emit_dhcp）"""
        self._emit_dhcp(sk, dev, model, vlanif_only=True, pool_before=("vlan batch",))


# OSPF（V2.4 新增）

    def _set_ospf(self, sk, dev: Device, model: NetworkModel, w: List[str]):
        """三层交换机 OSPF（S5700 常作为 OSPF 节点）"""
        text = self._build_ospf_text(dev, model)
        if not text:
            return
        Block = type(sk.blocks[0])
        pos = None
        for i, b in enumerate(sk.blocks):
            if b.head.startswith("ip route-static") or b.head.startswith("return"):
                pos = i
                break
        if pos is None:
            pos = len(sk.blocks) - 1
        sk.blocks.insert(pos, Block(text=text))
        sk.blocks.insert(pos + 1, Block(text="#"))

# STP

    def _set_stp(self, sk, dev: Device, model: NetworkModel, w: List[str]):
        """生成 STP 配置。

        来源：Excel 的「STP配置」Sheet
          - root-primary   → stp root primary（主根桥）
          - root-secondary → stp root secondary（备根桥）
          - BPDU 保护「是」  → stp bpdu-protection
          - 边缘端口列表     → 在对应接口下 stp edged-port enable
        """
        stp = next((s for s in model.stps if s.device == dev.name), None)
        if stp is None:
            return

        global_lines: List[str] = []
        if stp.has_mstp:
            # V2.2：MSTP 模式 + 区域配置
            global_lines.append("stp mode mstp")
        if stp.stp_role == "root-primary":
            global_lines.append("stp root primary")
        elif stp.stp_role == "root-secondary":
            global_lines.append("stp root secondary")
        if stp.has_bpdu_protection:
            global_lines.append("stp bpdu-protection")

        # 全局 STP 命令插在 sysname 之后（vlan batch 之前的位置也可，只要在系统视图）
        if global_lines:
            Block = type(sk.blocks[0])
            pos = None
            for i, b in enumerate(sk.blocks):
                if b.head.startswith("vlan batch"):
                    pos = i
                    break
            if pos is None:
                pos = 1
            text = "\n".join(global_lines)
            sk.blocks.insert(pos, Block(text=text))
            sk.blocks.insert(pos + 1, Block(text="#"))

        # 边缘端口：在对应接口段里加 stp edged-port enable
        for port in stp.edged_port_list:
            found = False
            for b in sk.blocks:
                if b.head == f"interface {port}":
                    if "stp edged-port enable" not in b.text:
                        b.text = b.text + "\n stp edged-port enable"
                    found = True
                    break
            if not found:
                w.append(f"STP 边缘端口 {port} 在骨架中不存在，已跳过")

# V2.2：MSTP 区域配置（stp region-configuration）
        if stp.has_mstp:
            Block = type(sk.blocks[0])
            if not any(b.head.startswith("stp region-configuration") for b in sk.blocks):
                lines = ["stp region-configuration",
                         f" region-name {stp.region_name}",
                         f" revision-level {int(stp.revision) if stp.revision else 0}"]
                for inst, vlans in stp.instance_map_list:
                    lines.append(f" instance {inst} vlan " + " ".join(str(v) for v in vlans))
                lines.append(" active region-configuration")
                # 插在 stp root 段之后
                pos = None
                for i, b in enumerate(sk.blocks):
                    if b.head.startswith("stp "):
                        pos = i + 1
                        break
                if pos is None:
                    pos = 1
                sk.blocks.insert(pos, Block(text="\n".join(lines)))
                sk.blocks.insert(pos + 1, Block(text="#"))

# 后处理：清理空段和连续 #

    def post_process(self, sk, dev: Device, model: NetworkModel, w: List[str]):
        cleaned = []
        prev_was_hash = False
        for b in sk.blocks:
            is_hash = b.text.strip() == "#"
            if is_hash and prev_was_hash:
                continue        # 跳过连续 #
            cleaned.append(b)
            prev_was_hash = is_hash
        # 去掉开头的 #
        while cleaned and cleaned[0].text.strip() == "#":
            cleaned.pop(0)
            # 保留第一行空行
            cleaned.insert(0, type(sk.blocks[0])(text=""))
            break
        sk.blocks = cleaned

    def pre_config_commands(self) -> List[str]:
        return []
