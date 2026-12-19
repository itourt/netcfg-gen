"""布局引擎测试

验证 topo_layout/engine.py 的核心保证：
  ① 分层符合网络惯例（isp→router→firewall→core→access→terminal）
  ② 同层设备垂直对齐（y 相同）
  ③ 分区矩形互不重叠
  ④ 注释互不重叠，且不压住设备图标
  ⑤ 大拓扑不失控（画布宽度有上限）

用法：
    python tests/test_topo_layout.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from topo_layout.engine import (  # noqa: E402
    ICON_HALF_W, LABEL_SPACE_BELOW, MAX_COLS_PER_TIER,
    compute_areas, compute_layout, place_tips, tip_size,
)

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


def build_campus(n_acc: int = 2, pc_per_acc: int = 2, n_srv: int = 1):
    """构造一个校园网"""
    devs = [
        {"name": "ISP", "role": "isp", "model": "AR2220"},
        {"name": "R1", "role": "router", "model": "AR2220"},
        {"name": "FW1", "role": "firewall", "model": "USG6000V"},
        {"name": "CORE1", "role": "core", "model": "S5700"},
        {"name": "CORE2", "role": "core", "model": "S5700"},
    ]
    links = [("ISP", "R1"), ("R1", "FW1"),
             ("FW1", "CORE1"), ("FW1", "CORE2"), ("CORE1", "CORE2")]

    for j in range(1, n_acc + 1):
        devs.append({"name": f"ACC{j}", "role": "access", "model": "S3700"})
        links.append(("CORE1", f"ACC{j}"))
        for k in range(pc_per_acc):
            pc = f"PC{j}_{k}"
            devs.append({"name": pc, "role": "terminal", "model": "PC"})
            links.append((f"ACC{j}", pc))

    for s in range(1, n_srv + 1):
        sv = f"SRV{s}"
        devs.append({"name": sv, "role": "server", "model": "Server"})
        links.append(("FW1", sv))

    return devs, links


def box_overlap(a, b) -> bool:
    """矩形是否相交"""
    return not (a[2] <= b[0] or a[0] >= b[2] or a[3] <= b[1] or a[1] >= b[3])


def area_box(a):
    return (a.left, a.top, a.right, a.bottom)


def main():
    print("=" * 64)
    print("  拓扑布局引擎测试")
    print("=" * 64)

    # ==========================================================
    print("\n【1】分层符合网络惯例（8 台典型拓扑）")
    devs, links = build_campus(n_acc=1, pc_per_acc=1, n_srv=1)
    lay = compute_layout(devs, links)

    role_tier = {n.name: n.tier for n in lay.nodes.values()}
    check(role_tier["ISP"] < role_tier["R1"], "ISP 在 R1 之上")
    check(role_tier["R1"] < role_tier["FW1"], "R1 在 FW1 之上")
    check(role_tier["FW1"] < role_tier["CORE1"], "FW1 在 CORE1 之上")
    check(role_tier["CORE1"] < role_tier["ACC1"], "CORE1 在 ACC1 之上")
    check(role_tier["ACC1"] < role_tier["PC1_0"], "ACC1 在 PC 之上")
    check(role_tier["CORE1"] == role_tier["CORE2"], "CORE1 与 CORE2 同层")

    # ==========================================================
    print("\n【2】同层设备垂直对齐")
    y1 = lay.nodes["CORE1"].y
    y2 = lay.nodes["CORE2"].y
    check(abs(y1 - y2) < 1, "CORE1/CORE2 的 y 相同", f"{y1} vs {y2}")
    # 同层不同设备 x 不同
    check(abs(lay.nodes["CORE1"].x - lay.nodes["CORE2"].x) > 100,
          "CORE1/CORE2 的水平位置分开")

    # ==========================================================
    print("\n【3】分区矩形不重叠")
    groups = [
        {"label": "OUTSIDE", "color": "isp", "members": ["ISP"]},
        {"label": "TRUST", "color": "trust",
         "members": ["R1", "FW1", "CORE1", "CORE2"]},
        {"label": "接入层", "color": "access",
         "members": [d["name"] for d in devs
                     if d["role"] in ("access", "terminal")]},
        {"label": "DMZ", "color": "dmz",
         "members": [d["name"] for d in devs if d["role"] == "server"]},
    ]
    areas = compute_areas(lay, groups)
    check(len(areas) == 4, "生成 4 个分区")

    ov = 0
    for i in range(len(areas)):
        for j in range(i + 1, len(areas)):
            if box_overlap(area_box(areas[i]), area_box(areas[j])):
                ov += 1
                print(f"      冲突: {areas[i].label} vs {areas[j].label}")
    check(ov == 0, "分区之间 0 重叠")

    for a in areas:
        check(a.right - a.left >= 180 and a.bottom - a.top >= 150,
              f"{a.label}：尺寸合理（{a.right-a.left}x{a.bottom-a.top}）")

    # ==========================================================
    print("\n【4】注释不重叠、不压图标")
    notes = {d["name"]: f"IP-{d['name']}" for d in devs}
    tips = place_tips(lay, areas, device_notes=notes)
    check(len(tips) == len(areas) + len(notes),
          f"注释数量正确（{len(tips)} 条）")

    ov = 0
    for i in range(len(tips)):
        for j in range(i + 1, len(tips)):
            if box_overlap(tips[i].box, tips[j].box):
                ov += 1
    check(ov == 0, "注释之间 0 重叠")

    # 注释 vs 图标（含下方标签区）
    icon_boxes = []
    for n in lay.nodes.values():
        icon_boxes.append((int(n.x - ICON_HALF_W), int(n.y - ICON_HALF_W),
                           int(n.x + ICON_HALF_W),
                           int(n.y + LABEL_SPACE_BELOW)))
    ov = 0
    for t in tips:
        for ib in icon_boxes:
            if box_overlap(t.box, ib):
                ov += 1
                print(f"      注释 {t.text[:16]} 压住图标 {ib}")
                break
    check(ov == 0, "注释 0 处压住设备图标")

    # ==========================================================
    print("\n【5】注释尺寸公式")
    w, h = tip_size("202.100.1.1/30")
    check(h == 18, f"单行高度 = 18（实际 {h}）")
    check(100 <= w <= 150, f"14 字符宽约 110（实际 {w}）")

    w2, h2 = tip_size("CORE1\nVRRP Master\nPriority 120")
    check(h2 == 50, f"3 行高度 = 50（实际 {h2}）")
    check(w2 > w * 0.5, f"3 行宽度按最长行计算（{w2}）")

    # 中文算 2 个宽度
    w_cn, _ = tip_size("中文注释四个字")
    w_en, _ = tip_size("abcdefgh")
    check(w_cn > w_en, f"中文比等长英文宽（{w_cn} > {w_en}）")

    # ==========================================================
    print("\n【6】大拓扑不失控")
    for n_acc, pc in [(6, 4), (10, 5)]:
        d2, l2 = build_campus(n_acc=n_acc, pc_per_acc=pc, n_srv=5)
        lay2 = compute_layout(d2, l2)
        total = len(d2)
        print(f"    {total} 台设备：画布 {lay2.width:.0f} x {lay2.height:.0f}")

        # 宽度不能随设备数线性爆炸：MAX_COLS_PER_TIER 限制了每行数量
        max_w = (MAX_COLS_PER_TIER + 3) * 230 + 400
        check(lay2.width <= max_w,
              f"{total} 台：画布宽度 {lay2.width:.0f} ≤ {max_w}（折行生效）")

        areas2 = compute_areas(lay2, [
            {"label": "OUTSIDE", "color": "isp", "members": ["ISP"]},
            {"label": "TRUST", "color": "trust",
             "members": ["R1", "FW1", "CORE1", "CORE2"]},
            {"label": "接入层", "color": "access",
             "members": [d["name"] for d in d2
                         if d["role"] in ("access", "terminal")]},
            {"label": "DMZ", "color": "dmz",
             "members": [d["name"] for d in d2 if d["role"] == "server"]},
        ])
        ov2 = 0
        for i in range(len(areas2)):
            for j in range(i + 1, len(areas2)):
                if box_overlap(area_box(areas2[i]), area_box(areas2[j])):
                    ov2 += 1
        check(ov2 == 0, f"{total} 台：分区 0 重叠")

        tips2 = place_tips(lay2, areas2,
                           device_notes={d["name"]: f"IP-{d['name']}"
                                         for d in d2})
        ov3 = 0
        for i in range(len(tips2)):
            for j in range(i + 1, len(tips2)):
                if box_overlap(tips2[i].box, tips2[j].box):
                    ov3 += 1
        check(ov3 == 0, f"{total} 台：注释 0 重叠")

    # ==========================================================
    print("\n" + "=" * 64)
    print(f"  结果：通过 {passed} 项，失败 {failed} 项")
    if failures:
        print("\n  失败项：")
        for f in failures:
            print(f"    - {f}")
    print("=" * 64)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
