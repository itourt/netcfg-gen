"""M4 验收：.topo 生成器端到端测试

检查 Excel → .topo 全过程：
  ① 文件特征（GBK 编码、CRLF 换行、XML 结构完整）
  ② 设备数量、型号、坐标、edit_left/edit_top 规则
  ③ 连线端口索引正确（与示例真实配置吻合）
  ④ 分区不重叠、注释不重叠不压图标
  ⑤ 端口索引映射函数正确（各型号）
  ⑥ Excel「分区规划」「拓扑注释」覆盖自动推断

用法：
    python tests/test_topo_generator.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.excel_reader import read_excel  # noqa: E402
from topo_generator import build_topo_text, generate_topo  # noqa: E402
from topo_generator.topo_writer import (  # noqa: E402
    index_to_port, port_to_index,
)

EXCEL = ROOT / "cases" / "示例方案" / "测试数据.xlsx"
OUTDIR = ROOT / "output" / "_test_topo"

passed = 0
failed = 0
failures = []


def check(cond: bool, msg: str, detail: str = ""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ✓ {msg}")
    else:
        failed += 1
        failures.append(msg)
        print(f"  ✗ {msg}" + (f"  [{detail}]" if detail else ""))


def box_overlap(a, b) -> bool:
    return not (a[2] <= b[0] or a[0] >= b[2] or a[3] <= b[1] or a[1] >= b[3])


# ============================================================
def test_port_mapping():
    print("\n【1】端口索引映射（各型号）")

    # S3700: 0~21 → Eth0/0/1~22，22 → GE0/0/1，23 → GE0/0/2
    cases_s3700 = [
        ("Ethernet0/0/1", 0), ("Ethernet0/0/22", 21),
        ("GigabitEthernet0/0/1", 22), ("GigabitEthernet0/0/2", 23),
    ]
    for port, idx in cases_s3700:
        check(port_to_index("S3700", port) == idx,
              f"S3700 {port} → idx {idx}")

    # S5700: 0~23 → GE0/0/1~24
    check(port_to_index("S5700", "GigabitEthernet0/0/1") == 0,
          "S5700 GE0/0/1 → idx 0")
    check(port_to_index("S5700", "GigabitEthernet0/0/24") == 23,
          "S5700 GE0/0/24 → idx 23")

    # AR2220: 0 → GE0/0/0，1 → GE0/0/1，2 → GE0/0/2
    check(port_to_index("AR2220", "GigabitEthernet0/0/0") == 0,
          "AR2220 GE0/0/0 → idx 0")
    check(port_to_index("AR2220", "GigabitEthernet0/0/1") == 1,
          "AR2220 GE0/0/1 → idx 1")

    # PC / Server
    check(port_to_index("PC", "Ethernet0/0/1") == 0, "PC Eth0/0/1 → idx 0")
    check(port_to_index("Server", "Ethernet0/0/1") == 0,
          "Server Eth0/0/1 → idx 0")

    # 防火墙：0 → GE0/0/0，1~7 → GE1/0/0~1/0/6
    check(port_to_index("USG6000V", "GigabitEthernet0/0/0") == 0,
          "FW GE0/0/0 → idx 0")
    check(port_to_index("USG6000V", "GigabitEthernet1/0/0") == 1,
          "FW GE1/0/0 → idx 1")
    check(port_to_index("USG6000V", "GigabitEthernet1/0/3") == 4,
          "FW GE1/0/3 → idx 4")

    # 反向
    check(index_to_port("S3700", 22) == "GigabitEthernet0/0/1",
          "idx 22 → S3700 GE0/0/1")
    check(index_to_port("S5700", 0) == "GigabitEthernet0/0/1",
          "idx 0 → S5700 GE0/0/1")

    # 简写兼容
    check(port_to_index("S5700", "GE0/0/1") == 0, "简写 GE0/0/1 能识别")
    check(port_to_index("S3700", "Eth0/0/1") == 0, "简写 Eth0/0/1 能识别")

    # 不存在的端口
    check(port_to_index("S5700", "GigabitEthernet0/0/99") is None,
          "不存在的端口返回 None")


# ============================================================
def test_file_and_structure():
    print("\n【2】文件特征与 XML 结构")
    model = read_excel(EXCEL)
    OUTDIR.mkdir(parents=True, exist_ok=True)
    out = OUTDIR / "e2e.topo"
    path, plan, warns = generate_topo(model, out)

    check(path.exists(), f"文件已生成：{path.name}")
    raw = path.read_bytes()

    # 编码（GBK 能解码、UTF-8 不能）
    try:
        text = raw.decode("gbk")
        gbk_ok = True
    except UnicodeDecodeError:
        text = raw.decode("utf-8", errors="replace")
        gbk_ok = False
    check(gbk_ok, "编码是 GBK（eNSP 要求；UTF-8 会导致空白画布）")

    # 换行
    check(raw.count(b"\r\n") == raw.count(b"\n"), "全部使用 CRLF 换行")
    check(raw.endswith(b"</topo>\r\n"), "文件以 </topo> + CRLF 结尾")

    # XML 结构
    for tag in ("<?xml", "<topo ", "<devices>", "</devices>",
                "<lines>", "</lines>", "<shapes>", "</shapes>",
                "<txttips>", "</txttips>", "</topo>"):
        check(tag in text, f"含 {tag}")

    # 设备数
    n_dev = text.count("<dev id=")
    check(n_dev == len(model.devices),
          f"设备数量 = {len(model.devices)}（实际 {n_dev}）")

    # edit_left / edit_top 规则
    bad_edit = 0
    for m in re.finditer(
        r'<dev[^>]*cx="([^"]*)"[^>]*cy="([^"]*)"[^>]*'
        r'edit_left="([^"]*)"[^>]*edit_top="([^"]*)"', text
    ):
        cx, cy, el, et = (float(m.group(i)) for i in range(1, 5))
        if abs(el - (cx + 27)) > 1 or abs(et - (cy + 54)) > 1:
            bad_edit += 1
    check(bad_edit == 0, "edit_left = cx+27、edit_top = cy+54（全部符合）")

    # 每台设备都有 slot
    check(text.count("<slot") == n_dev, "每台设备都有且只有一个 slot")

    # 无警告
    check(len(warns) == 0, f"无警告",
          "; ".join(warns[:2]) if warns else "")


# ============================================================
def test_links():
    print("\n【3】连线端口索引（与示例真实配置对照）")
    model = read_excel(EXCEL)
    text, plan, _ = build_topo_text(model)

    # 设备 id → (name, model)
    devs = {}
    for m in re.finditer(r'<dev id="([^"]*)" name="([^"]*)" model="([^"]*)"',
                         text):
        devs[m.group(1)] = (m.group(2), m.group(3))

    # 解析所有连线：设备名 + 端口名
    links = set()
    for m in re.finditer(
        r'<line srcDeviceID="([^"]*)" destDeviceID="([^"]*)">(.*?)</line>',
        text, re.S
    ):
        a_name, a_model = devs[m.group(1)]
        b_name, b_model = devs[m.group(2)]
        si = int(re.search(r'srcIndex="(\d+)"', m.group(3)).group(1))
        ti = int(re.search(r'tarIndex="(\d+)"', m.group(3)).group(1))
        a_port = index_to_port(a_model, si)
        b_port = index_to_port(b_model, ti)
        links.add((a_name, a_port, b_name, b_port))

    # 示例真实关键连线
    expected = [
        # (设备A, 端口A, 设备B, 端口B) —— 任一方向匹配都算对
        ("ACC1", "GigabitEthernet0/0/1", "CORE1", "GigabitEthernet0/0/2"),
        ("ACC1", "GigabitEthernet0/0/2", "CORE2", "GigabitEthernet0/0/2"),
        ("ACC2", "GigabitEthernet0/0/1", "CORE1", "GigabitEthernet0/0/4"),
        ("ACC3", "GigabitEthernet0/0/1", "CORE1", "GigabitEthernet0/0/5"),
        ("ACC3", "GigabitEthernet0/0/2", "CORE2", "GigabitEthernet0/0/4"),
        ("DMZ-SW", "GigabitEthernet0/0/1", "FW1", "GigabitEthernet1/0/3"),
        ("CORE1", "GigabitEthernet0/0/1", "FW1", "GigabitEthernet1/0/1"),
        ("CORE1", "GigabitEthernet0/0/3", "CORE2", "GigabitEthernet0/0/3"),
        ("FW1", "GigabitEthernet1/0/0", "R1", "GigabitEthernet0/0/1"),
        ("R1", "GigabitEthernet0/0/0", "ISP", "GigabitEthernet0/0/0"),
        ("ACC1", "Ethernet0/0/1", "PC1", "Ethernet0/0/1"),
        ("DMZ-SW", "Ethernet0/0/1", "WEB", "Ethernet0/0/1"),
    ]
    for a, ap, b, bp in expected:
        hit = ((a, ap, b, bp) in links) or ((b, bp, a, ap) in links)
        check(hit, f"{a} {ap} ↔ {b} {bp}")

    # 连线总数（无向去重）
    check(len(links) == 18, f"连线共 18 条（实际 {len(links)}）")


# ============================================================
def test_no_overlap():
    print("\n【4】分区与注释不重叠")
    model = read_excel(EXCEL)
    text, plan, _ = build_topo_text(model)

    # 分区
    boxes = []
    for m in re.finditer(r'<shape\s+([^>]*?)/>', text):
        a = m.group(1)
        g = lambda k: (re.search(k + r'="([^"]*)"', a) or [None, ""])[1]
        l, t = map(int, g("upleftcorner").split(","))
        boxes.append((l, t, l + int(g("width")), t + int(g("height"))))
    check(len(boxes) == 4, f"分区 4 个（实际 {len(boxes)}）")

    ov = sum(1 for i in range(len(boxes)) for j in range(i + 1, len(boxes))
             if box_overlap(boxes[i], boxes[j]))
    check(ov == 0, "分区之间 0 重叠")

    # 注释
    tb = []
    for m in re.finditer(r'<txttip\s+([^>]*?)/>', text):
        a = m.group(1)
        g = lambda k: (re.search(k + r'="([^"]*)"', a) or [None, ""])[1]
        tb.append((int(g("left")), int(g("top")),
                   int(g("right")), int(g("bottom"))))

    ov = sum(1 for i in range(len(tb)) for j in range(i + 1, len(tb))
             if box_overlap(tb[i], tb[j]))
    check(ov == 0, "注释之间 0 重叠")

    # 注释 vs 图标
    icon = []
    for m in re.finditer(r'<dev[^>]*cx="([^"]*)"[^>]*cy="([^"]*)"', text):
        cx, cy = float(m.group(1)), float(m.group(2))
        icon.append((cx - 35, cy - 35, cx + 35, cy + 100))
    ov = 0
    for t in tb:
        for ib in icon:
            if box_overlap(t, ib):
                ov += 1
                break
    check(ov == 0, "注释 0 处压住设备图标")

    # ---- 分区必须包住所有成员 ----
    miss = 0
    for a in plan.areas:
        for mn in a.members:
            nd = plan.layout.nodes[mn]
            if not (a.left <= nd.x <= a.right and a.top <= nd.y <= a.bottom):
                miss += 1
                print(f"      {a.label} 没包住 {mn}")
    check(miss == 0, "分区包住了所有成员")

    # ---- 分区不能压住非成员设备 ----
    bad = 0
    for a in plan.areas:
        for n, nd in plan.layout.nodes.items():
            if n in a.members:
                continue
            if (a.left <= nd.x <= a.right
                    and a.top - 35 <= nd.y <= a.bottom + 35):
                bad += 1
                print(f"      {a.label} 压住非成员 {n}")
    check(bad == 0, "分区不压住任何非成员设备")

    # ---- DMZ 支线在主干右侧（不与主干水平交错）----
    dmz_nodes = [n for n in plan.layout.nodes.values() if n.is_dmz_side]
    main_nodes = [n for n in plan.layout.nodes.values() if not n.is_dmz_side]
    if dmz_nodes and main_nodes:
        check(min(n.x for n in dmz_nodes) > max(n.x for n in main_nodes),
              "DMZ 支线整体位于主干右侧（不交错）")


# ============================================================
def test_dmz_from_zone_interfaces():
    """2026-12-18：DMZ 锚点从「安全域接口」推 —— 不依赖设备名

    用户指出：按设备名含 "dmz" 找锚点太脆弱，不同方案命名不同。
    正确做法：看 FW 的 zone == dmz 的接口 → 对端设备 → 沿拓扑 BFS。
    """
    print("\n【12】DMZ 锚点从安全域接口推断（不依赖名字）")
    from core.excel_reader import read_excel as _rx
    from topo_generator.layout_bridge import (
        resolve_dmz_anchors, dmz_anchor_names, normalize_role, infer_zones
    )
    model = _rx(EXCEL)
    roles = {d.name: normalize_role(d.role, d.model) for d in model.devices}

    # 1) 正常：安全域接口有 dmz → 锚点 = 对端设备（DMZ-SW）
    check(dmz_anchor_names(model) == {"DMZ-SW"},
          "安全域接口 dmz 的对端 = DMZ-SW（不靠名字）")

    # 2) 设备改名：把 DMZ-SW 改名成「地区-接入」（不含 dmz 字样）
    for d in model.devices:
        if d.name == "DMZ-SW":
            d.name = "地区-接入"
    for itf in model.interfaces:
        if itf.device == "DMZ-SW":
            itf.device = "地区-接入"
        if itf.peer_device == "DMZ-SW":
            itf.peer_device = "地区-接入"
    roles2 = {d.name: normalize_role(d.role, d.model) for d in model.devices}
    anchors = dmz_anchor_names(model)
    check(anchors == {"地区-接入"},
          "设备改名（不含 dmz）→ 锚点仍从安全域接口推得「地区-接入」",
          f"实际 {anchors}")

    zones = infer_zones(model.devices, roles2, model)
    zmap = {z["label"]: set(z["members"]) for z in zones}
    check({"WEB", "FTP", "地区-接入"} <= zmap.get("DMZ", set()),
          "改名后 WEB/FTP/地区-接入 仍在 DMZ 区")
    check("地区-接入" not in zmap.get("接入层", set()),
          "改名后的 DMZ 交换机不在接入层")


def test_auto_infer():
    print("\n【5】自动推断分区与注释")
    model = read_excel(EXCEL)
    text, plan, _ = build_topo_text(model)

    # 分区成员正确
    area_map = {a.label: set(a.members) for a in plan.areas}
    check("ISP" in area_map.get("OUTSIDE / ISP", set()),
          "ISP 在 OUTSIDE 区")
    check({"R1", "FW1", "CORE1", "CORE2"} <= area_map.get("TRUST 核心", set()),
          "R1/FW1/CORE1/CORE2 在 TRUST 区")
    check("DMZ-SW" in area_map.get("DMZ", set()),
          "DMZ-SW 在 DMZ 区（不是接入层）")
    check({"WEB", "FTP"} <= area_map.get("DMZ", set()),
          "WEB/FTP 在 DMZ 区")
    check({"ACC1", "ACC2", "ACC3"} <= area_map.get("接入层", set()),
          "接入交换机在接入层")

    # 注释内容正确
    n = plan.notes
    check("VRRP Master" in n.get("CORE1", ""), "CORE1 注释含 VRRP Master")
    check("120" in n.get("CORE1", ""), "CORE1 注释含 Priority 120")
    check("VRRP Backup" in n.get("CORE2", ""), "CORE2 注释含 VRRP Backup")
    check("8.8.8.8" in n.get("ISP", ""), "ISP 注释含 LoopBack 8.8.8.8")
    check("1.1.1.1" in n.get("R1", ""), "R1 注释含 LoopBack 1.1.1.1")
    check("192.168.20.10/24" in n.get("PC1", ""),
          "PC1 注释含 IP/24（不是 /255.255.255.0）")
    # 防火墙不应显示管理口
    check("192.168.0.1" not in n.get("FW1", ""),
          "FW1 注释不显示管理口 192.168.0.1")


# ============================================================
def test_excel_override():
    print("\n【6】Excel 分区/注释覆盖自动推断")
    model = read_excel(EXCEL)

    # 直接改 model（模拟 Excel 填了内容）
    from core.models import TopoZone, TopoNote
    model.topo_zones = [
        TopoZone(label="自定义分区A", color="trust", members="CORE1,CORE2"),
        TopoZone(label="自定义分区B", color="dmz", members="WEB,FTP"),
    ]
    model.topo_notes = [
        TopoNote(device="CORE1", text="我是自定义注释"),
    ]

    text, plan, warns = build_topo_text(model)

    labels = [a.label for a in plan.areas]
    check("自定义分区A" in labels, "Excel 分区覆盖生效（分区A）")
    check("自定义分区B" in labels, "Excel 分区覆盖生效（分区B）")
    check("OUTSIDE / ISP" not in labels, "自动推断的分区被覆盖")

    check(plan.notes.get("CORE1") == "我是自定义注释",
          "Excel 注释覆盖生效",
          f"实际 {plan.notes.get('CORE1')}")

    check(any("分区规划" in w for w in warns), "有分区覆盖的提示")
    check(any("拓扑注释" in w for w in warns), "有注释覆盖的提示")


# ============================================================
def test_large_topo():
    print("\n【7】大拓扑（40 台）不失控")
    model = read_excel(EXCEL)

    # 复制一份，把 PC 扩到 40 台
    from core.models import Device, Interface
    base_pc = [d for d in model.devices if d.model == "PC"][0]
    for i in range(35):
        nm = f"PCX{i}"
        model.devices.append(Device(
            name=nm, model="PC", role="pc", layer=4, com_port=0))
        model.interfaces.append(Interface(
            device=nm, name="Ethernet0/0/1", mode="access", vlan="20",
            peer_device="ACC1", peer_interface=f"Ethernet0/0/{i % 20 + 1}"))

    text, plan, warns = build_topo_text(model)
    n_dev = text.count("<dev id=")
    check(n_dev == len(model.devices), f"设备 {n_dev} 台全部生成")

    # 分区不重叠
    boxes = []
    for m in re.finditer(r'<shape\s+([^>]*?)/>', text):
        a = m.group(1)
        g = lambda k: (re.search(k + r'="([^"]*)"', a) or [None, ""])[1]
        l, t = map(int, g("upleftcorner").split(","))
        boxes.append((l, t, l + int(g("width")), t + int(g("height"))))
    ov = sum(1 for i in range(len(boxes)) for j in range(i + 1, len(boxes))
             if box_overlap(boxes[i], boxes[j]))
    check(ov == 0, f"{n_dev} 台：分区 0 重叠")

    # 注释不重叠
    tb = []
    for m in re.finditer(r'<txttip\s+([^>]*?)/>', text):
        a = m.group(1)
        g = lambda k: (re.search(k + r'="([^"]*)"', a) or [None, ""])[1]
        tb.append((int(g("left")), int(g("top")),
                   int(g("right")), int(g("bottom"))))
    ov = sum(1 for i in range(len(tb)) for j in range(i + 1, len(tb))
             if box_overlap(tb[i], tb[j]))
    check(ov == 0, f"{n_dev} 台：注释 0 重叠")

    # 画布宽度有上限
    check(plan.layout.width < 3500,
          f"{n_dev} 台：画布宽度 {plan.layout.width:.0f} < 3500（折行生效）")


# ============================================================


def test_terminal_settings():
    """PC / Server 的 settings 必须写入（2026-12-18 修）
    
    之前 topo_writer 的 settings="" 恒为空 → PC 配置丢失。
    """
    print("\n【8】PC / Server settings 写入")
    from topo_generator.topo_writer import build_terminal_settings

    model = read_excel(EXCEL)

    # PC settings（含 hostname/IP/掩码/网关/MAC）
    pc1 = build_terminal_settings(model, "PC1")
    # 2026-12-18 用户指出：PC 主机名大小写严格区分 → 和 Excel 设备名一致（PC1 → PC1）
    check("-simpc_hostname PC1" in pc1, "PC1 有 hostname（与 Excel 一致：PC1）")
    check("-simpc_ip 192.168.20.10" in pc1, "PC1 有 IP")
    check("-simpc_mask 255.255.255.0" in pc1, "PC1 有掩码")
    check("-simpc_gateway 192.168.20.254" in pc1, "PC1 有网关")
    check("-simpc_mac " in pc1, "PC1 有 MAC")
    check(pc1.startswith(" -simpc_hostname"), "PC settings 以空格开头（官方格式）")

    # Server settings
    web = build_terminal_settings(model, "WEB")
    check("-ipaddr 10.0.3.10" in web, "WEB 有 ipaddr")
    check("-ipmask 255.255.255.0" in web, "WEB 有 ipmask")
    check("-gateway 10.0.3.254" in web, "WEB 有 gateway")
    check("-eth " in web, "WEB 有 MAC")
    check(not web.startswith(" "), "Server settings 不以空格开头")

    # 网络设备不给 settings
    check(build_terminal_settings(model, "CORE1") == "", "网络设备 settings 为空")

    # 生成的 .topo 里也必须是写好的（不是空串）
    from topo_generator import generate_topo
    path, plan, warns = generate_topo(model, str(OUTDIR / "settings_test.topo"))
    raw = open(path, "rb").read().decode("gbk", errors="replace")
    import re
    pc1_tag = re.search(r'<dev [^>]*name="PC1"[^>]*>', raw)
    check(pc1_tag is not None and '-simpc_ip 192.168.20.10' in pc1_tag.group(0),
          "生成的 .topo 里 PC1 的 settings 有 IP")
    web_tag = re.search(r'<dev [^>]*name="WEB"[^>]*>', raw)
    check(web_tag is not None and '-ipaddr 10.0.3.10' in web_tag.group(0),
          "生成的 .topo 里 WEB 的 settings 有 IP")


def main():
    print("=" * 66)
    print("  M4 验收：.topo 生成器")
    print("=" * 66)

    if not EXCEL.exists():
        print(f"✗ 找不到测试数据：{EXCEL}")
        return 1

    test_port_mapping()
    test_file_and_structure()
    test_links()
    test_no_overlap()
    test_auto_infer()
    test_dmz_from_zone_interfaces()
    test_excel_override()
    test_large_topo()
    test_terminal_settings()

    print("\n" + "=" * 66)
    print(f"  结果：通过 {passed} 项，失败 {failed} 项")
    if failures:
        print("\n  失败项：")
        for f in failures:
            print(f"    - {f}")
    print("=" * 66)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
