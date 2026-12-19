"""拓扑自动布局引擎（M4 核心组件）

设计原则
========
网络拓扑图有强烈的行业惯例，不能交给通用图算法自由发挥：

    出口层 (ISP)
       │
    边界层 (R1 / FW)
       │
    核心层 (CORE1 ── CORE2)      ← 同层横向互联
      ╱ ╲
  接入层 (ACC1  ACC2 ...)        ← 多个接入并排
       │
    终端层 (PC / Server)

因此采用「业务分层硬约束 + 层内横向优化」的策略：

1. **分层由设备角色决定**（row/core/access/terminal/isp），不靠算法猜
2. **同层设备按连接关系排序**，尽量少交叉（重心法一次迭代）
3. **层间距固定**，保证 eNSP 图标 + 说明文字不重叠

为什么不直接用现成库
====================
- Graphviz dot：质量最好，但要装外部二进制，不符本项目「纯 Python」定位
- fast-sugiyama：纯 Python 可用，但会把横向互联（CORE1↔CORE2）误判为分层依据，
  导致同一层的设备被拆到不同层（实测 CORE2 被挤到最左边）
- ELK / dagre：需要 Java / Node 运行时

网络拓扑的层级本来就是已知的，不需要算法推断。
把层级固定住，剩下只有「层内怎么排」这一个问题，规则很清晰。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


# 布局参数（单位：像素，与 eNSP 画布一致）

# : 层间垂直距离。要留够：图标(约 70) + 设备名 + 接口标签 + 说明注释
# : 压缩原理：eNSP 图标本身约 70x70，下方标签到 cy+100；
# : 注释高 34（2行），所以层间距最小 = 100 + 34 + 20(间隔) + 35(下一层图标上沿) ≈ 190
# : 但注释可以放在图标「右侧」而不是正下方，从而压缩到 155
LAYER_GAP = 155

# : 同层设备水平间距。eNSP 图标宽约 70，加左右接口标签约 100；
# : 150 既不会让标签重叠，又能大幅压缩宽度
NODE_GAP = 150

# : 单层最大列数。超过就折行成「子行」，
# : 否则 24 台 PC 排一行会把画布拉到 5000px 宽，无法阅读。
MAX_COLS_PER_TIER = 8

# : 子行之间的垂直间距（同层内折行时用）
SUBROW_GAP = 150

# : DMZ 支线与主干之间的水平间距（设备中心到设备中心）
# : 只需保证：主干最右设备的右侧标签 + DMZ 最左设备的左侧标签 不重叠。
# : 两侧标签各约 60px 宽，所以 180 足够。
DMZ_GAP = 155

# : DMZ 区块内部设备之间的间距（比主干更紧，因为 DMZ 设备少）
DMZ_NODE_GAP = 125

# : 画布起始位置
ORIGIN_X = 180
ORIGIN_Y = 110

# : eNSP 图标的视觉半径（用于计算分区矩形和注释位置）
ICON_HALF_W = 35
ICON_HALF_H = 35

# : 图标下方 eNSP 自动渲染的标签高度（设备名 + 接口名）
# : 实测：注释必须放在 cy + 100 以下才不会压住接口标签
LABEL_SPACE_BELOW = 100


# 角色 -> 层级映射

# : 层层递进的上->下顺序
# : 注意：server/terminal 必须分开档，否则 DMZ 和接入层的矩形会重叠。
ROLE_TIERS = {
    "isp": 0,           # 运营商
    "router": 1,        # 出口路由器
    "firewall": 2,      # 防火墙
    "core": 3,          # 核心交换机
    "access": 4,        # 接入交换机
    "terminal": 5,      # 终端（PC）
    "server": 6,        # 服务器（DMZ，单独一层，避免和终端混）
    "other": 5,
}

# : 型号兜底（Excel 没填角色时用）
MODEL_ROLES = {
    "AR2220": "router",
    "S5700": "core",
    "S3700": "access",
    "USG6000V": "firewall",
    "PC": "terminal",
    "Server": "server",
}


@dataclass
class LayoutNode:
    """布局中的一个设备"""
    name: str
    role: str = "other"
    model: str = ""
    tier: int = 5
    col: int = 0                    # 层内列号
    x: float = 0.0
    y: float = 0.0
    is_dmz_side: bool = False       # 是否 DMZ 侧设备（排在层内最右）

    @property
    def pos(self) -> Tuple[float, float]:
        return (self.x, self.y)


@dataclass
class LayoutResult:
    """布局结果"""
    nodes: Dict[str, LayoutNode] = field(default_factory=dict)
    tiers: Dict[int, List[str]] = field(default_factory=dict)
    width: float = 0.0
    height: float = 0.0

    def pos(self, name: str) -> Optional[Tuple[float, float]]:
        n = self.nodes.get(name)
        return n.pos if n else None


def _resolve_role(role: str, model: str) -> str:
    """确定设备的逻辑角色"""
    r = (role or "").strip().lower()
    if r in ROLE_TIERS:
        return r
    # 兼容中文角色
    cn = {"运营商": "isp", "出口": "router", "路由": "router",
          "防火墙": "firewall", "核心": "core", "接入": "access",
          "终端": "terminal", "服务器": "server"}
    if r in cn:
        return cn[r]
    return MODEL_ROLES.get(model, "other")


def compute_layout(
    devices: List[dict],
    links: List[Tuple[str, str]],
    dmz_side: bool = True,
    dmz_anchors: Optional[List[str]] = None,
) -> LayoutResult:
    """计算拓扑布局。

    策略：**业务分层硬约束 + 层内重心排序**。

    DMZ 处理（关键）：
        名字含 "dmz" 的设备（如 DMZ-SW）以及挂在它下面的服务器，
        整体视为「DMZ 支线」：与主干同层排布，但在水平方向靠右独立成列。
        这样 DMZ 分区矩形才是一个紧凑的竖条，而不是横跨三层的大框。

    Args:
        devices: [{"name","role","model",...}, ...]
        links:   [(设备A, 设备B), ...]  无向
        dmz_side: 启用 DMZ 支线处理

    Returns:
        LayoutResult，含每个设备的 (x, y)
    """
    result = LayoutResult()

# 1. 分档
    nodes: Dict[str, LayoutNode] = {}
    for d in devices:
        name = d["name"]
        role = _resolve_role(d.get("role", ""), d.get("model", ""))
        tier = ROLE_TIERS.get(role, 5)
        nodes[name] = LayoutNode(
            name=name, role=role, model=d.get("model", ""), tier=tier
        )

    # 邻接表
    adj: Dict[str, List[str]] = {n: [] for n in nodes}
    for a, b in links:
        if a in adj and b in adj:
            adj[a].append(b)
            adj[b].append(a)

# 2. 识别 DMZ 支线
    # 通用性：优先用「安全域接口」推出来的 DMZ 锚点（dmz_anchors）——
    # 不依赖设备名（用户命名任意）。
    # 没传 dmz_anchors 时回退到旧规则（名字含 "dmz"），兼容旧测试/老数据。
    if dmz_anchors is not None:
        dmz_anchor = {n for n in dmz_anchors if n in nodes}
    else:
        dmz_anchor = {n for n in nodes if "dmz" in n.lower()}

    dmz_members: set = set(dmz_anchor)
    if dmz_anchor and dmz_side:
        # 从锚点往下 BFS，收集所有下游设备
        frontier = list(dmz_anchor)
        while frontier:
            cur = frontier.pop()
            for nb in adj.get(cur, []):
                if nb in dmz_members:
                    continue
                nb_role = nodes[nb].role
                # 只收终端和服务器（下一跳是接入设备的继续往下）
                if nb_role in ("terminal", "server"):
                    dmz_members.add(nb)
                elif nb_role == "access":
                    dmz_members.add(nb)
                    frontier.append(nb)

# 3. DMZ 支线分层
    # DMZ 设备要和主干「同层」，这样水平并排。
    # 做法：DMZ 锚点对齐到主干上游（防火墙）的下一层；
    # DMZ 下游依次 +1 层。
    if dmz_members and dmz_side:
        # 找到 DMZ 锚点的上游（通常是 firewall）
        for anchor in dmz_anchor:
            ups = [nb for nb in adj[anchor]
                   if nb not in dmz_members and nodes[nb].role == "firewall"]
            if not ups:
                ups = [nb for nb in adj[anchor] if nb not in dmz_members]
            if not ups:
                continue
            base_tier = min(nodes[u].tier for u in ups) + 1

            # 从锚点向下重新分配层级
            level: Dict[str, int] = {anchor: base_tier}
            queue = [anchor]
            while queue:
                cur = queue.pop(0)
                for nb in adj.get(cur, []):
                    if nb not in dmz_members or nb in level:
                        continue
                    level[nb] = level[cur] + 1
                    queue.append(nb)

            for n, lv in level.items():
                nodes[n].tier = lv
                nodes[n].is_dmz_side = True

    # 收集每层成员（区分主干和 DMZ 支线）
    tiers: Dict[int, List[str]] = {}
    for n in nodes.values():
        tiers.setdefault(n.tier, []).append(n.name)

# 4. 层内排序（重心法）
    sorted_tiers = sorted(tiers)

    col_of: Dict[str, int] = {}
    for t in sorted_tiers:
        members = tiers[t]
        main = [n for n in members if not nodes[n].is_dmz_side]
        dmz = [n for n in members if nodes[n].is_dmz_side]

        if t == sorted_tiers[0] and not col_of:
            order = members
        else:
            def barycenter(name: str) -> float:
                ups = [col_of[nb] for nb in adj[name]
                       if nb in col_of and nodes[nb].tier < t
                       and not nodes[nb].is_dmz_side]
                if ups:
                    return sum(ups) / len(ups)
                return 1e6
            order_main = sorted(main, key=lambda n: (barycenter(n), n))
            order = order_main + dmz        # DMZ 永远排主干的右边

        for i, name in enumerate(order):
            col_of[name] = i
            nodes[name].col = i
        tiers[t] = order

    # 再从下往上微调一次
    for t in reversed(sorted_tiers):
        if t == sorted_tiers[-1]:
            continue
        members = tiers[t]
        main = [n for n in members if not nodes[n].is_dmz_side]
        dmz = [n for n in members if nodes[n].is_dmz_side]

        def bary_down(name: str) -> float:
            downs = [col_of[nb] for nb in adj[name]
                     if nb in col_of and nodes[nb].tier > t
                     and not nodes[nb].is_dmz_side]
            if downs:
                return sum(downs) / len(downs)
            return col_of.get(name, 0)

        order_main = sorted(main, key=lambda n: (bary_down(n), col_of.get(n, 0)))
        order = order_main + dmz
        for i, name in enumerate(order):
            col_of[name] = i
            nodes[name].col = i
        tiers[t] = order

# 5. 坐标计算
    # 布局分成两个水平区域：
    # 左：主干（ISP->R1->FW1->CORE->ACC->PC）
    # 右：DMZ 支线（DMZ-SW->WEB/FTP），整体右移 DMZ_GAP
    # 这样 DMZ 分区矩形是一个紧凑的竖条，不会和接入层交错。
    for t, members in tiers.items():
        main = [n for n in members if not nodes[n].is_dmz_side]
        dmz = [n for n in members if nodes[n].is_dmz_side]
        base_y = ORIGIN_Y + t * LAYER_GAP

# 主干：按 MAX_COLS_PER_TIER 折行
        main_rows = [main[i:i + MAX_COLS_PER_TIER]
                     for i in range(0, len(main), MAX_COLS_PER_TIER)] or [[]]
        main_cols = max(len(r) for r in main_rows)
        main_w = max((main_cols - 1) * NODE_GAP, 0)

        for r_idx, row in enumerate(main_rows):
            span = (len(row) - 1) * NODE_GAP
            offset = (main_w - span) / 2.0
            for i, name in enumerate(row):
                node = nodes[name]
                node.x = ORIGIN_X + offset + i * NODE_GAP
                node.y = base_y + r_idx * SUBROW_GAP

# DMZ：固定在主干右侧，用更紧的内部间距
        if dmz:
            dmz_x0 = ORIGIN_X + main_w + DMZ_GAP
            for i, name in enumerate(dmz):
                node = nodes[name]
                node.x = dmz_x0 + i * DMZ_NODE_GAP
                node.y = base_y

# tier 下推
    tier_span: Dict[int, float] = {}
    for t, members in tiers.items():
        main = [n for n in members if not nodes[n].is_dmz_side]
        n_main_rows = max(1, (len(main) + MAX_COLS_PER_TIER - 1) // MAX_COLS_PER_TIER)
        tier_span[t] = (n_main_rows - 1) * SUBROW_GAP + LAYER_GAP

    acc = ORIGIN_Y
    for t in sorted(tiers):
        for name in tiers[t]:
            node = nodes[name]
            rel = node.y - (ORIGIN_Y + t * LAYER_GAP)
            node.y = acc + rel
        acc += tier_span[t]

# DMZ 支线整体右移，直到不与主干任何设备水平重叠
    dmz_nodes = [n for n in nodes.values() if n.is_dmz_side]
    if dmz_nodes:
        main_nodes = [n for n in nodes.values() if not n.is_dmz_side]
        if main_nodes:
            main_max_x = max(n.x for n in main_nodes)
            dmz_min_x = min(n.x for n in dmz_nodes)
            # 需要的位移：让 DMZ 最左设备比主干最右设备再往右 DMZ_GAP
            shift = (main_max_x + DMZ_GAP) - dmz_min_x
            if shift > 0:
                for n in dmz_nodes:
                    n.x += shift

# 4. 统计
    if nodes:
        xs = [n.x for n in nodes.values()]
        ys = [n.y for n in nodes.values()]
        result.width = max(xs) - min(xs) + 2 * NODE_GAP
        result.height = max(ys) - min(ys) + 2 * LAYER_GAP

    result.nodes = nodes
    result.tiers = tiers
    return result


# 分区矩形

@dataclass
class Area:
    """一个分区（可视化矩形）"""
    label: str
    color: int
    left: int
    top: int
    right: int
    bottom: int
    members: List[str] = field(default_factory=list)


# : 分区颜色（eNSP 用 BGR 整数）
AREA_COLORS = {
    "isp": 65535,          # 黄
    "trust": 65280,        # 绿
    "access": 16776960,    # 青
    "dmz": 16744448,       # 深黄
    "untrust": 255,        # 红
}

# : 分区内边距
# : 关键约束：相邻两层的分区不能重叠。
# : 层间距 LAYER_GAP=155，设备图标半径 35、下方标签 100，
# : 所以两层之间可用空隙 = 155 - 135 = 20px。
# : 上下 pad 各取 6，正好填满这 20px 而不越界。
AREA_PAD_X = 34
AREA_PAD_TOP = 24          # 上方留出放标题的空间
AREA_PAD_BOTTOM = 6        # 下方几乎不留（避免压住下一层）


# : 分区最小尺寸（保证不会缩成一条线）
AREA_MIN_W = 180
AREA_MIN_H = 150


def compute_areas(
    layout: LayoutResult,
    groups: List[dict],
    protect_rects: Optional[List[Tuple[int, int, int, int]]] = None,
) -> List[Area]:
    """按分组计算分区矩形。

    核心约束（三条，按优先级）：
      1. **必须包住自己的所有成员**
      2. **不能包住任何非成员设备**（关键：否则分区框会伸到下一层去）
      3. 分区之间不重叠

    做法：先按成员算理想矩形，再用「非成员设备」把它裁到边界内。

    Args:
        layout: compute_layout 的结果
        groups: [{"label": "TRUST 核心", "color": "trust", "members": ["R1","FW1"]}, ...]
        protect_rects: 额外要避让的矩形

    Returns:
        Area 列表
    """
    # 所有成员名（用于判断非成员）
    all_member_names: set = set()
    for g in groups:
        all_member_names.update(g.get("members", []))

    raw: List[Area] = []
    for g in groups:
        members = [m for m in g.get("members", []) if m in layout.nodes]
        if not members:
            continue
        xs = [layout.nodes[m].x for m in members]
        ys = [layout.nodes[m].y for m in members]

# 垂直边界：按「层中线」切分
        # 关键：分区上下边界不取「成员 y ± padding」，而是取
        # 「本区最上成员所在层」与「上一个分区最下成员所在层」之间的一半，
        # 这样相邻两层天然不会重叠。
        min_y, max_y = int(min(ys)), int(max(ys))

        # 上方边界：如果上方还有别的层，就取中线
        upper_limits = [n.y for n in layout.nodes.values()
                        if n.y < min_y - 1]
        if upper_limits:
            nearest_up = max(upper_limits)
            own_top = int((nearest_up + min_y) // 2)
        else:
            own_top = int(min_y - ICON_HALF_H - AREA_PAD_TOP)

        # 下方边界：如果下方还有别的层，就取中线
        lower_limits = [n.y for n in layout.nodes.values()
                        if n.y > max_y + 1]
        if lower_limits:
            nearest_down = min(lower_limits)
            own_bottom = int((max_y + nearest_down) // 2)
        else:
            own_bottom = int(max_y + LABEL_SPACE_BELOW + AREA_PAD_BOTTOM)

        left = int(min(xs) - ICON_HALF_W - AREA_PAD_X)
        right = int(max(xs) + ICON_HALF_W + AREA_PAD_X)

# 约束 2：不能被非成员设备侵占
        # 对每个非成员设备，如果它的图标区落在「本分区水平范围内」且
        # 在本分区竖直范围附近，就收缩对应边界。
        for name, n in layout.nodes.items():
            if name in members:
                continue
            # 设备图标占的竖直范围（含下方标签）
            dev_top = int(n.y - ICON_HALF_H)
            dev_bottom = int(n.y + LABEL_SPACE_BELOW)

            # 水平上是否有交集（决定要不要避让）
            if not (left < n.x + ICON_HALF_W and n.x - ICON_HALF_W < right):
                continue

            # 设备在本分区下方：把 bottom 收到设备上沿之上
            if dev_top >= own_top and dev_top < own_bottom:
                if n.y > max(ys):
                    own_bottom = min(own_bottom, dev_top - 8)
            # 设备在本分区上方：把 top 收到设备下沿之下
            elif dev_bottom > own_top and dev_bottom <= own_bottom:
                if n.y < min(ys):
                    own_top = max(own_top, dev_bottom + 8)

# 保证最小尺寸
        if own_bottom - own_top < AREA_MIN_H:
            # 优先往下扩（下方通常是空的）
            own_bottom = own_top + AREA_MIN_H
        if right - left < AREA_MIN_W:
            right = left + AREA_MIN_W

        raw.append(Area(
            label=g.get("label", ""),
            color=AREA_COLORS.get(g.get("color", "trust"), 65535),
            left=left, top=own_top, right=right, bottom=own_bottom,
            members=members,
        ))

    # 按 top 排序后依次避让（从上往下处理，天然不冲突）
    raw.sort(key=lambda a: (a.top, a.left))

    placed: List[Area] = []
    for a in raw:
        # 记录成员的真实包围盒（避让时不能把它弄丢）
        mine = [layout.nodes[m] for m in a.members]
        my_min_y = min(n.y for n in mine) - ICON_HALF_H
        my_max_y = max(n.y for n in mine) + LABEL_SPACE_BELOW
        my_min_x = min(n.x for n in mine) - ICON_HALF_W
        my_max_x = max(n.x for n in mine) + ICON_HALF_W

        # 重复检查，直到没有任何冲突
        for _ in range(50):
            conflict = None
            for p in placed:
                if not (a.right <= p.left or a.left >= p.right
                        or a.bottom <= p.top or a.top >= p.bottom):
                    conflict = p
                    break
            if conflict is None:
                break

            w = a.right - a.left
            h = a.bottom - a.top

            v_ov = min(a.bottom, conflict.bottom) - max(a.top, conflict.top)
            h_ov = min(a.right, conflict.right) - max(a.left, conflict.left)

            if v_ov <= h_ov:
                # 垂直方向让：优先压紧本区高度（保持包住成员），
                # 压紧后仍冲突才整体下移
                new_top = max(a.top, conflict.bottom + 6)
                new_bottom = new_top + h
                # 是否还能包住成员？
                if new_top <= my_min_y and new_bottom >= my_max_y:
                    a.top, a.bottom = new_top, new_bottom
                else:
                    # 收紧到刚好包住成员
                    a.top = min(my_min_y - 6, conflict.bottom + 6)
                    a.bottom = max(my_max_y + 6, a.top + AREA_MIN_H)
            else:
                # 水平方向让：整体右移
                a.left = conflict.right + 6
                a.right = a.left + w
                if a.left > my_min_x:
                    # 右移后包不住成员了 —— 改为把右侧收窄到成员边界
                    a.left = min(my_min_x - 6, a.left)
                    a.right = max(a.left + AREA_MIN_W, my_max_x + 6)

        # 兜底：确保至少包住成员（但不能破坏已避让好的关系）
        a.top = min(a.top, int(my_min_y) - 4)
        a.bottom = max(a.bottom, int(my_max_y) + 4)
        a.left = min(a.left, int(my_min_x) - 4)
        a.right = max(a.right, int(my_max_x) + 4)

        # 最后一轮：如果因为兜底又和已放置的区重叠，做「最小侵入」修正
        for _ in range(30):
            conflict = None
            for p in placed:
                if not (a.right <= p.left or a.left >= p.right
                        or a.bottom <= p.top or a.top >= p.bottom):
                    conflict = p
                    break
            if conflict is None:
                break
            # 只在「不破坏包住成员」的前提下微调
            moved = False
            # 尝试抬高 top
            cand_top = conflict.bottom + 4
            if cand_top <= my_min_y and cand_top > a.top:
                a.top = cand_top
                moved = True
            # 尝试压低 bottom
            cand_bottom = conflict.top - 4
            if cand_bottom >= my_max_y and cand_bottom < a.bottom:
                a.bottom = cand_bottom
                moved = True
            if not moved:
                break

        # 统一转成 int（避免 float 混进 XML）
        a.left = int(round(a.left))
        a.top = int(round(a.top))
        a.right = int(round(a.right))
        a.bottom = int(round(a.bottom))

        placed.append(a)

    return placed


# 注释（文字标签）放置

# : 单行注释高度（eNSP 实测）
TIP_LINE_H = 16
# : padding
TIP_PAD_W = 8
TIP_PAD_H = 2
# : 每单位显示宽度的像素（eNSP 实测 7.9，取 8 留余量）
TIP_PX_PER_UNIT = 8.0


def text_display_width(s: str) -> int:
    """显示宽度：ASCII 算 1，中文/全角算 2"""
    return sum(2 if ord(ch) > 127 else 1 for ch in s)


def tip_size(content: str) -> Tuple[int, int]:
    """计算注释框的 (宽, 高)"""
    lines = content.split("\n")
    maxw = max(text_display_width(x) for x in lines) if lines else 0
    w = int(maxw * TIP_PX_PER_UNIT) + TIP_PAD_W
    h = len(lines) * TIP_LINE_H + TIP_PAD_H
    return w, h


@dataclass
class Tip:
    """一条文字注释"""
    left: int
    top: int
    text: str

    @property
    def box(self) -> Tuple[int, int, int, int]:
        w, h = tip_size(self.text)
        return (self.left, self.top, self.left + w, self.top + h)


def _overlaps(a: Tuple[int, int, int, int],
              b: Tuple[int, int, int, int]) -> bool:
    """两个矩形是否相交"""
    return not (a[2] <= b[0] or a[0] >= b[2] or a[3] <= b[1] or a[1] >= b[3])


def place_tips(
    layout: LayoutResult,
    areas: List[Area],
    area_titles: bool = True,
    device_notes: Optional[Dict[str, str]] = None,
    note_side: str = "right",
) -> List[Tip]:
    """放置所有注释，保证互不重叠、且不压住设备图标。

    Args:
        note_side: 设备注释放哪边
            "right"（默认）→ 放在图标右侧，与图标同一水平带
                             优点：不占用垂直空间，可压缩层间距
            "below"        → 放在图标正下方（LABEL_SPACE_BELOW 之后）

    规则：
      1. 分区标题放在矩形左上角内侧
      2. 设备注释按 note_side 放置，跳过 eNSP 自动渲染的标签区
      3. 任何冲突都向右/向下移动，并留 10px 安全间距
    """
    tips: List[Tip] = []
    occupied: List[Tuple[int, int, int, int]] = []

# 设备图标独占区（含 eNSP 自动渲染的接口标签）
    for node in layout.nodes.values():
        box = (
            int(node.x - ICON_HALF_W - 6),
            int(node.y - ICON_HALF_H - 6),
            int(node.x + ICON_HALF_W + 6),
            int(node.y + LABEL_SPACE_BELOW),
        )
        occupied.append(box)

    SAFE_GAP = 10
    STEP = 8

    def try_place(left: int, top: int, text: str) -> Tip:
        """尝试放置，冲突则依次向右、向下移动"""
        w, h = tip_size(text)
        cur_left, cur_top = left, top
        for i in range(400):
            box = (cur_left - SAFE_GAP // 2, cur_top - SAFE_GAP // 2,
                   cur_left + w + SAFE_GAP // 2, cur_top + h + SAFE_GAP // 2)
            conflicts = [o for o in occupied if _overlaps(box, o)]
            if not conflicts:
                real = (cur_left, cur_top, cur_left + w, cur_top + h)
                occupied.append(real)
                return Tip(left=cur_left, top=cur_top, text=text)
            # 交替尝试：先往下移；连续冲突 6 次后改往右移
            if i < 6:
                cur_top = max(o[3] for o in conflicts) + STEP
            else:
                cur_left = max(o[2] for o in conflicts) + STEP
        occupied.append((cur_left, cur_top, cur_left + w, cur_top + h))
        return Tip(left=cur_left, top=cur_top, text=text)

# 1. 分区标题
    # 关键：标题要放在框内左上角，但那里可能被设备图标占着，
    # 所以要沿框顶向右找一个空位，而不是盲目向下找。
    if area_titles:
        for area in areas:
            if not area.label:
                continue
            text = f"=== {area.label} ==="
            w, h = tip_size(text)
            # 沿框顶从左往右扫，找第一个不冲突的位置
            placed_ok = False
            for dx in range(8, max(area.right - area.left - w, 8), 12):
                cand_left = area.left + dx
                cand_top = area.top + 5
                box = (cand_left, cand_top, cand_left + w, cand_top + h)
                if not any(_overlaps(box, o) for o in occupied):
                    occupied.append(box)
                    tips.append(Tip(left=cand_left, top=cand_top, text=text))
                    placed_ok = True
                    break
            if not placed_ok:
                # 框顶实在没位置，放到框的右上角外侧（不压内容）
                cand_left = area.right + 6
                cand_top = area.top + 5
                tips.append(try_place(cand_left, cand_top, text))

# 2. 设备说明
    if device_notes:
        ordered = sorted(
            ((layout.nodes[n], txt) for n, txt in device_notes.items()
             if n in layout.nodes),
            key=lambda pair: (pair[0].y, pair[0].x),
        )
        for node, text in ordered:
            w, h = tip_size(text)
            if note_side == "right":
                # 放图标右侧：水平紧贴图标右边，垂直与图标居中对齐
                left = int(node.x + ICON_HALF_W + 14)
                top = int(node.y - h / 2)
                # 不能超出 eNSP 自动渲染的接口标签范围（约 cy-30 ~ cy+30）
                top = max(top, int(node.y - 30))
            else:
                left = int(node.x - w / 2)
                top = int(node.y + LABEL_SPACE_BELOW + 4)
            tips.append(try_place(left, top, text))

    return tips


# 分区网格布局（zones 模式，新增）
# 为什么加：分层布局（compute_layout）永远是「ISP 在上、终端在下」的
# 金字塔，所有方案看起来都差不多。分区网格布局把每个分区当一块
# 「拼图」：先按 zone 标题/成员/列数摆成网格，再算分区矩形。
# 适合「双防火墙 / 服务器区独立成块」这类需要一眼区分的设计
# （参考 ensp-mcp 的 topo_layout zones 模式 + 双栈校园网案例的
# 「外围一圈分区框 + 中央骨架」思路）。

# : 分区之间的间距
ZONE_GAP_X = 120
ZONE_GAP_Y = 120

# : 分区标题栏高度（分区框顶部留给 "=== 标题 ===" 的位置）
ZONE_TITLE_H = 46

# : 分区内边距
ZONE_PAD_X = 40
ZONE_PAD_Y = 24


def _zone_cols(members: List[str], columns: int = 0) -> int:
    """分区内的列数：没指定就按 sqrt 取（不超过 6 列）"""
    if columns and columns > 0:
        return columns
    n = len(members) or 1
    c = int(n ** 0.5 + 0.999)          # ceil(sqrt(n))
    return max(1, min(c, 6))


def compute_layout_by_zones(
    devices: List[dict],
    zones: List[dict],
) -> Tuple[LayoutResult, List[Area]]:
    """按「分区网格」排布设备并给出分区矩形。

    Args:
        devices: [{"name","role","model",...}, ...]
        zones:   [{"label","color","members":[...],"columns":n?}, ...]
                 没被任何分区收录的设备会被丢到「未分区」块。

    Returns:
        (LayoutResult, [Area, ...])
    """
    result = LayoutResult()
    nodes: Dict[str, LayoutNode] = {}
    for d in devices:
        name = d["name"]
        role = _resolve_role(d.get("role", ""), d.get("model", ""))
        nodes[name] = LayoutNode(
            name=name, role=role, model=d.get("model", ""),
            tier=ROLE_TIERS.get(role, 5),
        )
    result.nodes = nodes

    # 收进所有分区的设备名
    covered: set = set()
    for z in zones:
        for m in z.get("members", []):
            covered.add(m)

    # 未分区的设备单列一块（排最后，免得它们没地方去）
    leftovers = [n for n in nodes if n not in covered]
    all_zones = [dict(z, members=list(z.get("members", []))) for z in zones]
    if leftovers:
        all_zones.append({
            "label": "未分区", "color": "trust",
            "members": leftovers,
        })

    areas: List[Area] = []
    cur_x = ORIGIN_X
    cur_y = ORIGIN_Y
    row_h = 0
    MAX_ROW_W = 2600

    for z in all_zones:
        members = [m for m in z.get("members", []) if m in nodes]
        if not members:
            continue
        cols = _zone_cols(members, int(z.get("columns", 0) or 0))
        n_rows = (len(members) + cols - 1) // cols
        n_cols = min(cols, len(members))

        # 分区内网格坐标（第一个成员在区内左上，其余按行填）
        inner_x0 = cur_x + ZONE_PAD_X
        inner_y0 = cur_y + ZONE_TITLE_H + ZONE_PAD_Y
        for i, m in enumerate(members):
            r, c = divmod(i, cols)
            node = nodes[m]
            node.x = inner_x0 + c * NODE_GAP
            node.y = inner_y0 + r * SUBROW_GAP

        zone_w = (n_cols - 1) * NODE_GAP + 2 * ZONE_PAD_X + 80
        zone_h = ZONE_TITLE_H + (n_rows - 1) * SUBROW_GAP + 2 * ZONE_PAD_Y + LABEL_SPACE_BELOW

        color_key = z.get("color", "trust")
        if color_key not in AREA_COLORS:
            color_key = "trust"
        areas.append(Area(
            label=z.get("label", ""),
            color=AREA_COLORS[color_key],
            left=int(cur_x), top=int(cur_y),
            right=int(cur_x + zone_w), bottom=int(cur_y + zone_h),
            members=members,
        ))

        row_h = max(row_h, zone_h)
        cur_x += zone_w + ZONE_GAP_X
        # 换行：这一行分区累计宽度超上限
        if cur_x - ORIGIN_X > MAX_ROW_W:
            cur_x = ORIGIN_X
            cur_y += row_h + ZONE_GAP_Y
            row_h = 0

    if areas:
        xs = [n.x for n in nodes.values()]
        ys = [n.y for n in nodes.values()]
        result.width = max(xs) - min(xs) + 2 * NODE_GAP
        result.height = max(ys) - min(ys) + 2 * LAYER_GAP

    return result, areas
