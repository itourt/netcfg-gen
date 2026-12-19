"""布局方案编排：NetworkModel → 布局引擎的输入 → 分区 → 注释

职责边界
========
- **布局引擎**（topo_layout/engine.py）只管算坐标，不认识 NetworkModel
- **本模块**负责把 Excel 数据翻译成布局引擎能吃的格式，
  并自动推断分区和注释
- **topo_writer.py** 只管把布局结果拼成 XML

自动推断策略
============
若 Excel 没有「分区规划」Sheet，按角色自动分组：

    ISP              → OUTSIDE / ISP 区
    router/firewall  → TRUST 核心区（边界部分）
    core             → TRUST 核心区
    access/terminal  → 接入层
    server           → DMZ 区

若 Excel 没有「拓扑注释」Sheet，按数据自动生成：
    接口 IP  → 从「接口配置」Sheet 的三层口提取
    VRRP     → 从「VRRP配置」Sheet 提取
    LoopBack → 从「接口配置」Sheet 提取
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from core.models import Device, NetworkModel
from topo_layout.engine import (
    Area, LayoutResult, Tip,
    compute_areas, compute_layout, compute_layout_by_zones,
    place_tips,
)


# 角色归一化（Excel 角色 -> 布局角色）

# : Excel 的 role 字段取值 -> 布局引擎的角色
ROLE_MAP = {
    "core": "core",
    "access": "access",
    "firewall": "firewall",
    "router": "router",
    "isp": "isp",
    "server": "server",
    "pc": "terminal",
    "terminal": "terminal",
    "other": "other",
    # 中文兼容
    "核心": "core",
    "接入": "access",
    "防火墙": "firewall",
    "路由": "router",
    "运营商": "isp",
    "服务器": "server",
    "终端": "terminal",
    "其他": "other",
}


def normalize_role(role: str, model: str) -> str:
    """把 Excel 的角色转成布局引擎认识的角色"""
    r = (role or "").strip().lower()
    if r in ROLE_MAP:
        return ROLE_MAP[r]
    # 型号兜底
    by_model = {
        "AR2220": "router",
        "S5700": "core",
        "S3700": "access",
        "USG6000V": "firewall",
        "USG6000V": "firewall",
        "PC": "terminal",
        "Server": "server",
    }
    return by_model.get(model, "other")


# 自动推断分区

# : 默认分区定义
DEFAULT_ZONE_GROUPS = [
    {
        "label": "OUTSIDE / ISP",
        "color": "isp",
        "roles": ["isp"],
    },
    {
        "label": "TRUST 核心",
        "color": "trust",
        "roles": ["router", "firewall", "core"],
    },
    {
        "label": "接入层",
        "color": "access",
        "roles": ["access", "terminal", "other"],
    },
    {
        "label": "DMZ",
        "color": "dmz",
        "roles": ["server"],
    },
]


def dmz_anchor_names(model: Optional[NetworkModel]) -> Optional[set]:
    """从「安全域接口」+ 连线推出 DMZ 锚点设备名（不依赖设备名）

    2026-12-18 用户指出：按名字含 "dmz" 找锚点太脆弱 —— 不同方案命名不同。
    正确做法：看防火墙的**安全域**（Excel「安全域接口」sheet）：
        zone == "dmz" 的接口 → 它的对端设备（如 DMZ-SW）→ 就是 DMZ 锚点。

    返回：
        set of 设备名 —— 按安全域推出来的 DMZ 锚点
        None —— model 里没有安全域接口数据（调用方应回退）

    没有 zone_interfaces 时（老数据/未填 sheet）：返回 None。
    """
    if model is None:
        return None
    zis = getattr(model, "zone_interfaces", None) or []
    if not zis:
        return None

    # 接口 -> (设备, 接口名) -> 对端设备
    peer_of: Dict[Tuple[str, str], str] = {}
    for itf in getattr(model, "interfaces", []) or []:
        if itf.peer_device:
            peer_of[(itf.device, itf.name)] = itf.peer_device

    anchors = set()
    for zi in zis:
        if (zi.zone or "").lower() != "dmz":
            continue
        peer = peer_of.get((zi.device, zi.interface), "")
        if peer:
            anchors.add(peer)
    return anchors if anchors else None


def resolve_dmz_anchors(
    model: Optional[NetworkModel],
    layout_roles: Optional[Dict[str, str]] = None,
) -> List[str]:
    """统一解析 DMZ 锚点（3 级 fallback，不依赖设备命名）

    1. 安全域接口（zone == dmz 的接口对端）—— 最权威（Excel「安全域接口」）
    2. 设备名含 "dmz"（老数据 / 没填安全域 sheet）
    3. 角色为 server 的设备（最后兜底）
    """
    anchors = dmz_anchor_names(model)
    if anchors is None:
        if model is not None:
            anchors = {d.name for d in model.devices
                       if "dmz" in d.name.lower()}
        else:
            anchors = set()
    if not anchors and model is not None and layout_roles:
        anchors = {d.name for d in model.devices
                   if layout_roles.get(d.name) == "server"}
    return sorted(anchors or [])


def infer_zones(
    devices: List[Device],
    layout_roles: Dict[str, str],
    model: Optional[NetworkModel] = None,
) -> List[dict]:
    """按角色自动推断分区。

    DMZ 处理（关键）：
        名字含 "dmz" 的设备（如 DMZ-SW）及其下游终端/服务器 → DMZ 区。
        这些设备不再出现在「接入层」里，避免一个分区横跨三层。

    Returns:
        [{"label","color","members"}, ...]，空分区的会被过滤
    """
# 找出 DMZ 支线的全部设备
    # 通用性：
    # ① 优先从「安全域接口」（zone == dmz 的接口对端）推锚点 —— 不看设备名
    # ② 没有安全域数据时才回退到「名字含 dmz」
    anchors = resolve_dmz_anchors(model, layout_roles)
    dmz_names: set = set(anchors)

    if model is not None and dmz_names:
        # 从 DMZ 锚点沿连线 BFS，收集终端/服务器/下游交换机
        adj: Dict[str, List[str]] = {}
        for itf in model.interfaces:
            if itf.peer_device:
                adj.setdefault(itf.device, []).append(itf.peer_device)
                adj.setdefault(itf.peer_device, []).append(itf.device)

        frontier = list(dmz_names)
        while frontier:
            cur = frontier.pop(0)
            for nb in adj.get(cur, []):
                if nb in dmz_names:
                    continue
                role = layout_roles.get(nb)
                if role in ("terminal", "server"):
                    dmz_names.add(nb)
                elif role == "access":
                    # 下游还有接入交换机（DMZ 内的级联）也归入
                    dmz_names.add(nb)
                    frontier.append(nb)

    groups = []
    for g in DEFAULT_ZONE_GROUPS:
        members = []
        for d in devices:
            role = layout_roles.get(d.name)
            if g["color"] == "dmz":
                # DMZ 区：DMZ 支线设备（从安全域接口推出的锚点 + 拓扑 BFS）
                if d.name in dmz_names:
                    members.append(d.name)
            else:
                # 其他区：按角色收，但跳过 DMZ 支线设备
                if d.name in dmz_names:
                    continue
                if role in g["roles"]:
                    members.append(d.name)

        if members:
            groups.append({
                "label": g["label"],
                "color": g["color"],
                "members": members,
            })
    return groups


# 自动推断注释

def infer_notes(model: NetworkModel) -> Dict[str, str]:
    """按数据自动生成设备注释。

    优先级（每台设备只取一条，高优先级覆盖低优先级）：
      1. 终端 → "IP: x/24\\nGW: y"          （最具体，不会被其他覆盖）
      2. VRRP 设备 → "VRRP Master\\nPriority N"
      3. 有 LoopBack0 → "LoopBack0: x/32"
      4. 有业务三层口 → 列前 2 个（跳过管理口 MEth/GE0/0/0）
    """
    notes: Dict[str, str] = {}

# 4. 业务三层口（最低优先级，先写，会被后面覆盖）
    l3_by_dev: Dict[str, List] = {}
    for itf in model.interfaces:
        if itf.mode != "l3" or not itf.ip:
            continue
        lname = itf.name.lower()
        # 跳过 LoopBack / Vlanif / 管理口（管理口单独处理）
        if lname.startswith(("loopback", "vlanif", "meth")):
            continue
        l3_by_dev.setdefault(itf.device, []).append(itf)

    for dev_name, ifs in l3_by_dev.items():
        # 判断哪些是管理口：端口名含 METH 别名，或该设备型号的管理口在 GE0/0/0
        # 规则：防火墙（USG6000V/USG6000V）的 GE0/0/0 是管理口，排除
        dev = model.get_device(dev_name)
        is_fw = dev and dev.model in ("USG6000V", "USG6000V")

        def _is_mgmt_port(port_name: str) -> bool:
            p = port_name.lower()
            if "meth" in p:
                return True
            if is_fw and _normalize_port_simple(port_name) == "ge0/0/0":
                return True
            return False

        biz = [i for i in ifs if not _is_mgmt_port(i.name)]
        if not biz:
            continue
        picked = biz[:2]
        notes[dev_name] = "\n".join(
            f"{_short_port(i.name)}: {i.ip}{_mask_text(i.ip, i.mask)}"
            for i in picked
        )

# 3. LoopBack（覆盖业务口）
    for itf in model.interfaces:
        if not itf.name.lower().startswith("loopback"):
            continue
        if not itf.ip:
            continue
        mask = _mask_text(itf.ip, itf.mask)
        notes[itf.device] = f"{itf.name}: {itf.ip}{mask}"

# 2. VRRP（覆盖 LoopBack）
    vrrp_by_dev: Dict[str, List] = {}
    for v in model.vrrps:
        vrrp_by_dev.setdefault(v.device, []).append(v)

    # 先算出每个 (device, vrid) 的全局最高优先级，用于判断主备
    best_prio: Dict[tuple, int] = {}
    for v in model.vrrps:
        key = (v.vrid,)
        p = v.priority or 0
        if key not in best_prio or p > best_prio[key]:
            best_prio[key] = p

    for dev_name, vlist in vrrp_by_dev.items():
        # 本机自己配的优先级
        my_prio = max((v.priority or 0) for v in vlist)
        # 只要本机优先级达到任意一组的最高值，就算 Master
        is_master = all(
            my_prio >= best_prio.get((v.vrid,), 0) for v in vlist
        )
        parts = ["VRRP Master" if is_master else "VRRP Backup",
                 f"Priority {my_prio}"]
        notes[dev_name] = "\n".join(parts)

# 1. 终端 IP（最高优先级）
    for t in model.terminals:
        parts = []
        if t.ip:
            m = _mask_text(t.ip, t.mask)
            parts.append(f"IP: {t.ip}{m}")
        if t.gateway:
            parts.append(f"GW: {t.gateway}")
        if parts:
            notes[t.device] = "\n".join(parts)

    return notes


def _short_port(name: str) -> str:
    """端口名缩写，用于注释（省空间）

    GigabitEthernet0/0/1 → GE0/0/1
    Ethernet0/0/1        → Eth0/0/1
    """
    s = name or ""
    if s.startswith("GigabitEthernet"):
        return "GE" + s[len("GigabitEthernet"):]
    if s.startswith("Ethernet"):
        return "Eth" + s[len("Ethernet"):]
    return s


def _normalize_port_simple(port: str) -> str:
    """端口名归一化（用于比较管理口）"""
    s = (port or "").strip().lower().replace(" ", "")
    for full, short in (("gigabitethernet", "ge"), ("ethernet", "eth")):
        if s.startswith(full):
            s = short + s[len(full):]
            break
    return s


def _mask_text(ip: str, mask: str) -> str:
    """把掩码转成 /N 附在 IP 后面

    255.255.255.0 → "/24"
    24 / /24      → "/24"
    """
    m = (mask or "").strip()
    if not m:
        return ""
    if m.startswith("/"):
        return m
    if m.isdigit():
        return f"/{m}"
    try:
        bits = sum(bin(int(x)).count("1") for x in m.split("."))
        return f"/{bits}"
    except ValueError:
        return ""


# 布局方案

@dataclass
class LayoutPlan:
    """一次完整的拓扑可视化方案"""
    layout: LayoutResult
    areas: List[Area] = field(default_factory=list)
    tips: List[Tip] = field(default_factory=list)
    layout_roles: Dict[str, str] = field(default_factory=dict)
    notes: Dict[str, str] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)


def build_plan(
    model: NetworkModel,
    extra_zones: Optional[List[dict]] = None,
    extra_notes: Optional[Dict[str, str]] = None,
) -> LayoutPlan:
    """从 NetworkModel 构建完整布局方案。

    数据来源优先级：
        分区：extra_zones（参数） > model.topo_zones（Excel「分区规划」）> 自动推断
        注释：extra_notes（参数）+ model.topo_notes（Excel「拓扑注释」）> 自动推断

    Args:
        model: 网络数据模型
        extra_zones: 代码里直接传的分区（最高优先级，GUI 用）
        extra_notes: 代码里直接传的注释（最高优先级，GUI 用）

    Returns:
        LayoutPlan
    """
    plan = LayoutPlan(layout=LayoutResult())

# 1. 角色 + 布局输入
    layout_roles: Dict[str, str] = {}
    dev_dicts: List[dict] = []
    for d in model.devices:
        role = normalize_role(d.role, d.model)
        layout_roles[d.name] = role
        dev_dicts.append({"name": d.name, "role": role, "model": d.model})
    plan.layout_roles = layout_roles

# 2. 连线（无向，去重）
    edge_set: set = set()
    links: List[Tuple[str, str]] = []
    for itf in model.interfaces:
        if not itf.peer_device or not itf.peer_interface:
            continue
        if itf.device not in layout_roles or itf.peer_device not in layout_roles:
            continue
        full = (itf.device, itf.name, itf.peer_device, itf.peer_interface)
        if full in edge_set:
            continue
        edge_set.add(full)
        links.append((itf.device, itf.peer_device))

# 3. 分区：参数 > Excel > 自动推断
    groups: Optional[List[dict]] = None
    if extra_zones:
        groups = extra_zones
    elif model.topo_zones:
        groups = [
            {"label": z.label, "color": z.color, "members": z.member_list}
            for z in model.topo_zones
        ]
        plan.warnings.append(
            f"使用 Excel「分区规划」的 {len(groups)} 个分区（覆盖自动推断）"
        )

# 3.5 算布局
    # DMZ 锚点从「安全域接口」推（不依赖设备名）
    # 3 级 fallback：安全域 -> 名字含 dmz -> role == server
    dmz_anchors = resolve_dmz_anchors(model, layout_roles)
    if groups is not None:
        # 有自定义分区 -> 走「分区网格」布局（不再是金字塔分层）
        # 这样双防火墙/服务器区可以独立成块，和其它方案一眼区分
        plan.layout, plan.areas = compute_layout_by_zones(dev_dicts, groups)
        plan.warnings.append(
            "使用分区网格布局（zones 模式，非金字塔分层）"
        )
    else:
        plan.layout = compute_layout(dev_dicts, links, dmz_anchors=dmz_anchors)
        groups = infer_zones(model.devices, layout_roles, model)
        plan.areas = compute_areas(plan.layout, groups)

# 5. 注释：自动推断 + Excel + 参数（后者覆盖前者）
    notes = infer_notes(model)

    for n in model.topo_notes:
        notes[n.device] = n.text_lines
    if model.topo_notes:
        plan.warnings.append(
            f"Excel「拓扑注释」有 {len(model.topo_notes)} 条（覆盖对应设备的自动注释）"
        )

    if extra_notes:
        notes.update(extra_notes)

    plan.notes = notes
    plan.tips = place_tips(plan.layout, plan.areas, device_notes=notes)

    return plan
