"""生成器基类：所有型号生成器的公共逻辑。

设计要点（为将来 GUI 预留）：
- 每个生成器都是纯函数式：输入 NetworkModel，输出文本，不碰文件系统
- 文件写入由外部统一处理（GUI 可以做"生成到内存 → 预览 → 保存"）
- 提供 progress_callback，GUI 可以挂进度条
"""

from __future__ import annotations

from abc import ABC
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

from core.models import Device, Interface, NetworkModel, RouteConfig, SecurityPolicy, Vlan, VrrpConfig

from .skeleton import Skeleton


ProgressFn = Optional[Callable[[str], None]]


@dataclass
class GenerateResult:
    """单台设备生成结果"""

    device: str
    model: str
    cfg_text: str                       # 完整 cfg 内容
    push_commands: List[str]            # 串口下发用的逐条命令
    warnings: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return bool(self.cfg_text)


class BaseGenerator(ABC):
    """所有生成器的基类。"""

    # : 该生成器负责的型号名（与 MODEL_SLOTS 一致）
    MODEL: str = ""

    # : 骨架文件路径（相对项目根）
    SKELETON: str = ""

    # : sysname 是否顶格（AR2220 前面有 1 空格）
    SYSMAME_INDENT: str = ""

    # : 子命令缩进（system-view 下 1 空格）
    INDENT: str = " "

    def __init__(self, project_root: str):
        self.project_root = project_root
        self._skeleton_cache: Optional[Skeleton] = None

    # ---------- 骨架加载 ----------

    def load_skeleton(self) -> Skeleton:
        """加载骨架副本（每次返回新实例，避免相互污染）"""
        import os
        path = os.path.join(self.project_root, self.SKELETON)
        return Skeleton.load(path)

    # ---------- 主流程 ----------

    def generate(self, device: Device, model: NetworkModel,
                 progress: ProgressFn = None) -> GenerateResult:
        """生成一台设备的完整配置。

        步骤：
        1. 加载骨架
        2. 逐项注入：sysname → vlan → interface → vrrp → route → acl → policy
        3. 渲染
        """
        sk = self.load_skeleton()
        warnings: List[str] = []

        def log(msg: str):
            if progress:
                progress(msg)

        log(f"生成 {device.name}（{device.model}）")
        self._set_sysname(sk, device, warnings)
        self._set_vlans(sk, device, model, warnings)
        self._set_interfaces(sk, device, model, warnings)
        self._set_vrrp(sk, device, model, warnings)
        self._set_routes(sk, device, model, warnings)
        self._set_acls(sk, device, model, warnings)
        self._set_policies(sk, device, model, warnings)
        self._set_nat(sk, device, model, warnings)
        self._set_stp(sk, device, model, warnings)
        self._set_dhcp(sk, device, model, warnings)
        self._set_ospf(sk, device, model, warnings)
        self.post_process(sk, device, model, warnings)

        cfg_text = sk.render()
        push_cmds = self._build_push_commands(sk, device)

        return GenerateResult(
            device=device.name,
            model=device.model,
            cfg_text=cfg_text,
            push_commands=push_cmds,
            warnings=warnings,
        )

    # ---------- 各项注入（子类可覆盖） ----------

    def _set_sysname(self, sk: Skeleton, dev: Device, w: List[str]):
        target = f"sysname {dev.name}"
        if not sk.replace_text("sysname", self.SYSMAME_INDENT + target):
            w.append(f"骨架中未找到 sysname 段，已跳过")

    def _set_vlans(self, sk: Skeleton, dev: Device, model: NetworkModel, w: List[str]):
        """子类实现"""
        pass

    def _set_interfaces(self, sk: Skeleton, dev: Device, model: NetworkModel, w: List[str]):
        """子类实现"""
        pass

    def _set_vrrp(self, sk: Skeleton, dev: Device, model: NetworkModel, w: List[str]):
        """子类实现"""
        pass

    def _set_routes(self, sk: Skeleton, dev: Device, model: NetworkModel, w: List[str]):
        """子类实现"""
        pass

    def _set_acls(self, sk: Skeleton, dev: Device, model: NetworkModel, w: List[str]):
        """子类实现"""
        pass

    def _set_policies(self, sk: Skeleton, dev: Device, model: NetworkModel, w: List[str]):
        """子类实现"""
        pass

    def _set_stp(self, sk: Skeleton, dev: Device, model: NetworkModel, w: List[str]):
        """子类实现。默认：无 STP 配置"""
        pass

    def _set_nat(self, sk: Skeleton, dev: Device, model: NetworkModel, w: List[str]):
        """子类实现。默认：该型号不支持 NAT"""
        nats = [n for n in model.nats if n.device == dev.name]
        if nats:
            w.append(f"{dev.name}（{self.MODEL}）不支持 NAT 配置，已忽略 {len(nats)} 条")

    def _set_dhcp(self, sk: Skeleton, dev: Device, model: NetworkModel, w: List[str]):
        """子类实现。默认：该型号不支持 DHCP 地址池"""
        pools = [p for p in model.dhcp_pools if p.device == dev.name]
        if pools:
            w.append(f"{dev.name}（{self.MODEL}）不支持 DHCP 配置，已忽略 {len(pools)} 条")

    def _set_ospf(self, sk: Skeleton, dev: Device, model: NetworkModel, w: List[str]):
        """子类实现。默认：该型号不支持 OSPF"""
        cfgs = [x for x in model.ospf_configs if x.device == dev.name]
        if cfgs:
            w.append(f"{dev.name}（{self.MODEL}）不支持 OSPF 配置，已忽略 {len(cfgs)} 条")

    def _build_ospf_text(self, dev: Device, model: NetworkModel) -> str:
        """把该设备的 OSPF 配置合并成一段文本（按进程号分组）。

        华为写法：
            ospf 1 router-id 1.1.1.1
             area 0.0.0.0
              network 10.0.0.0 0.0.0.3
        """
        cfgs = [x for x in model.ospf_configs if x.device == dev.name]
        if not cfgs:
            return ""
        # 按进程号分组
        by_proc: Dict[int, list] = {}
        for c in cfgs:
            by_proc.setdefault(c.process or 1, []).append(c)
        blocks = []
        for proc, items in by_proc.items():
            rid = next((x.router_id for x in items if x.router_id), "")
            head = f"ospf {proc}" + (f" router-id {rid}" if rid else "")
            lines = [head]
            # 按 area 分组
            by_area: Dict[str, list] = {}
            for x in items:
                by_area.setdefault(x.area_dotted, []).append(x)
            for area, xs in by_area.items():
                lines.append(f" area {area}")
                for x in xs:
                    net = x.net_only
                    wild = x.wildcard
                    if net and wild:
                        lines.append(f"  network {net} {wild}")
            blocks.append("\n".join(lines))
        return "\n".join(blocks)

    def post_process(self, sk: Skeleton, dev: Device, model: NetworkModel, w: List[str]):
        """子类可选：最后的机会（比如统一清理）"""
        pass

    # ---------- 下发命令构建 ----------

    # : 属于「用户配置」的段头白名单 —— 只有这些段才会写进下发命令。
    # : 不在白名单里的一律视为系统默认段，不下发。
    # : 说明：骨架里 80% 的行是系统默认（snmp/clock/portal/aaa/wlan/user-interface...），
    # : 逐条下发不但冗余，还可能覆盖设备上已调好的值。
    PUSH_SECTION_PREFIXES = (
        "sysname",
        "vlan ",                # vlan batch
        "vlan",                 # vlan 20（详细段）
        "interface ",           # 物理口 / Vlanif / LoopBack（空段会被跳过）
        "acl number",
        "ip route-static",
        "ip route-static ",     # 带 vpn-instance 的写法
        "ip pool",
        "nat ",
        "security-policy",
        "firewall zone ",       # 安全域成员（含 trust/untrust/dmz）
        "firewall packet-filter",
        "stp ",                 # stp root primary / stp bpdu-protection
        "dhcp enable",
        "dhcp server",
        "ospf",
        "bgp",
    )

    # : 段头命中这些前缀时明确排除（即使也在白名单里）。
    # : 例：`firewall zone Local` 是系统默认域，不下发。
    PUSH_SECTION_EXCLUDE = (
        "firewall zone Local",
        "firewall zone local",
    )

    # : 段头完全等于这些的系统段额外排除
    PUSH_SECTION_SKIP_EXACT = (
        "[V200R003C00]",
        "!Software Version",
        "return",
    )

    @classmethod
    def _is_push_section(cls, head: str) -> bool:
        """判断一个段是否应该下发给设备"""
        h = head.strip()
        if not h or h.startswith("#"):
            return False
        if h in cls.PUSH_SECTION_SKIP_EXACT:
            return False
        for ex in cls.PUSH_SECTION_EXCLUDE:
            if h.startswith(ex):
                return False
        for pre in cls.PUSH_SECTION_PREFIXES:
            if h.startswith(pre):
                return True
        return False

    def _build_push_commands(self, sk: Skeleton, dev: Device) -> List[str]:
        """把 cfg 转成串口下发用的命令序列。

        **增量下发**：只发「用户配置段」（见 PUSH_SECTION_PREFIXES），
        跳过版本头、系统默认段、空配置段。

        结构：
            undo terminal monitor
            system-view
            <用户配置段的每条命令>
            return
            save
            y
        """
        cmds: List[str] = []
        cmds.append("undo terminal monitor")
        cmds.extend(self.pre_config_commands())
        cmds.append("system-view")
        cmds.extend(self.system_view_commands())

        for b in sk.blocks:
            head = b.head
            if not self._is_push_section(head):
                continue

            lines = [ln.rstrip() for ln in b.text.split("\n")]
            # 去掉空行（避免下发时卡住）
            lines = [ln for ln in lines if ln.strip()]
            if not lines:
                continue

            # 段内除首行外没有任何子命令 -> 空段，跳过（如 interface NULL0）
            if len(lines) == 1 and head.startswith("interface "):
                continue

            for ln in lines:
                s = ln
                # 去掉一级缩进（system-view 下的命令直接发）
                if s.startswith(" ") and not s.startswith("  "):
                    s = s[1:]
                cmds.append(s)

        cmds.append("return")
        cmds.append("save")
        cmds.append("y")
        return cmds

    def pre_config_commands(self) -> List[str]:
        """进入 system-view 之前要执行的命令（子类覆盖）"""
        return []

    def system_view_commands(self) -> List[str]:
        """进入 system-view 之后立即执行的命令（子类覆盖）

        与 pre_config_commands 的区别：
          · pre_config_commands  在 system-view **之前**（用户视图）
          · system_view_commands 在 system-view **之后**（系统视图）
        有些命令必须在系统视图下执行（如防火墙的 undo info-center enable），
        放错了会报 Unrecognized command。
        """
        return []

    # ---------- 数据筛选工具 ----------

    @staticmethod
    def dev_vlans(dev: Device, model: NetworkModel) -> List[Vlan]:
        return [v for v in model.vlans if v.device == dev.name]

    @staticmethod
    def dev_interfaces(dev: Device, model: NetworkModel) -> List[Interface]:
        return [i for i in model.interfaces if i.device == dev.name]

    @staticmethod
    def dev_vrrps(dev: Device, model: NetworkModel) -> List[VrrpConfig]:
        return [v for v in model.vrrps if v.device == dev.name]

    @staticmethod
    def dev_routes(dev: Device, model: NetworkModel) -> List[RouteConfig]:
        return [r for r in model.routes if r.device == dev.name]

    @staticmethod
    def dev_policies(dev: Device, model: NetworkModel) -> List[SecurityPolicy]:
        return [p for p in model.policies if p.device == dev.name]

    # ---------- 掩码转换 ----------

    @staticmethod
    def mask_to_dotted(mask: str) -> str:
        """把 '24' 或 '255.255.255.0' 统一成点分十进制"""
        if not mask:
            return ""
        mask = str(mask).strip()
        if "." in mask:
            return mask
        try:
            bits = int(mask)
        except ValueError:
            return mask
        if bits < 0 or bits > 32:
            return mask
        val = (0xFFFFFFFF << (32 - bits)) & 0xFFFFFFFF if bits else 0
        return ".".join(str((val >> s) & 0xFF) for s in (24, 16, 8, 0))

    @staticmethod
    def mask_to_bits(mask: str) -> int:
        """点分十进制/位数 → 位数"""
        if not mask:
            return 0
        mask = str(mask).strip()
        if "." not in mask:
            try:
                return int(mask)
            except ValueError:
                return 0
        return sum(bin(int(x)).count("1") for x in mask.split("."))


    @staticmethod
    def _same_subnet_ip(ip1: str, ip2: str, mask: str) -> bool:
        """粗判 IPv4 是否同网段（用位运算，不用 ipaddress 库）"""
        def to_int(x):
            a = [int(n) for n in str(x).split(".")]
            return (a[0] << 24) | (a[1] << 16) | (a[2] << 8) | a[3]

        try:
            if not ip1 or not ip2:
                return False
            m = str(mask).strip()
            if m.isdigit():
                bits = int(m)
                mask_int = (0xFFFFFFFF << (32 - bits)) & 0xFFFFFFFF if bits > 0 else 0
            else:
                mask_int = to_int(m)
            return (to_int(ip1) & mask_int) == (to_int(ip2) & mask_int)
        except Exception:
            return False

    def _emit_dhcp(self, sk: Skeleton, dev: Device, model: NetworkModel,
                   *, vlanif_only: bool = False, pool_before: tuple = ("vlan batch",)) -> bool:
        """把该设备的 DHCP 地址池写进骨架（switch/router 共用）。

        步骤：全局 dhcp enable → 每个地址池一段 ip pool → 三段口里挂 dhcp select global。
        vlanif_only=True 时只给 Vlanif 挂（交换机）；否则所有三层口都按网段匹配（路由器）。
        pool_before 指定地址池段插在哪种 「#」块之前。
        """
        pools = [x for x in model.dhcp_pools if x.device == dev.name]
        if not pools:
            return False

        Block = type(sk.blocks[0])

        # 全局 dhcp enable —— 插在 sysname 之后（若骨架里没有）
        if "dhcp enable" not in "\n".join(b.text for b in sk.blocks):
            if any(b.head.startswith("sysname") for b in sk.blocks):
                sk.insert_after("sysname", "dhcp enable")
            else:
                sk.blocks.insert(1, Block(text="dhcp enable"))
                sk.blocks.insert(2, Block(text="#"))

        # ip pool 段
        for p in pools:
            if any(b.head == f"ip pool {p.pool_name}" for b in sk.blocks):
                continue
            lines = [f"ip pool {p.pool_name}"]
            if p.network:
                lines.append(f" network {p.network} mask {self.mask_to_dotted(p.mask) if p.mask else '255.255.255.0'}")
            if p.gateway:
                lines.append(f" gateway-list {p.gateway}")
            if p.dns:
                for d in str(p.dns).replace("，", ",").replace(" ", ",").split(","):
                    d = d.strip()
                    if d:
                        lines.append(f" dns-list {d}")
            if p.lease_days:
                lines.append(f" lease day {int(p.lease_days)}")
            pos = None
            for i, b in enumerate(sk.blocks):
                if any(b.head.startswith(k) for k in pool_before):
                    pos = i
                    break
            if pos is None:
                pos = len(sk.blocks) - 1
            sk.blocks.insert(pos, Block(text="\n".join(lines)))
            sk.blocks.insert(pos + 1, Block(text="#"))

        # 三层口下挂 dhcp select global（与池网段匹配的接口）
        for p in pools:
            for itf in model.interfaces:
                if itf.device != dev.name or not itf.ip or not itf.mask:
                    continue
                if vlanif_only and not itf.name.lower().startswith("vlanif"):
                    continue
                if not self._same_subnet_ip(itf.ip, p.network, itf.mask):
                    continue
                for b in sk.blocks:
                    if b.head == f"interface {itf.name}":
                        if "dhcp select global" not in b.text:
                            b.text += "\n dhcp select global"
                        break
        return True
