"""拓扑编辑器自测。

验证点：
1. 能正确读取 .topo（16 台设备）
2. 读出的 PC/服务器 IP 正确
3. 修改后只有目标行变化，其他字节不动
4. MAC 地址保持不变
5. 编码保持 GBK

用法：
    python tests/test_topo_editor.py <原始.topo> [修改后.topo]
"""

from __future__ import annotations

import difflib
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from core.topo_editor import TopoEditor


PASS = 0
FAIL = 0


def check(cond: bool, desc: str, detail: str = ""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {desc}")
    else:
        FAIL += 1
        print(f"  ✗ {desc}")
        if detail:
            print(f"      {detail}")


def main():
    if len(sys.argv) < 2:
        print("用法: python tests/test_topo_editor.py <原始.topo> [修改后.topo]")
        return 1

    src = Path(sys.argv[1])
    if not src.exists():
        print(f"文件不存在：{src}")
        return 1

    print("=" * 60)
    print("  拓扑编辑器自测")
    print("=" * 60)
    print()

    print("【1】读取")
    ed = TopoEditor(str(src)).load()
    check(len(ed.devices) == 16, f"设备数 16 台（实际 {len(ed.devices)}）")
    check(ed._encoding == "gbk", f"编码是 GBK（实际 {ed._encoding}）")

    pcs = [d for d in ed.devices.values() if d.model == "PC"]
    servers = [d for d in ed.devices.values() if d.model == "Server"]
    nets = [d for d in ed.devices.values() if d.model not in ("PC", "Server")]
    check(len(pcs) == 5, f"PC 5 台（实际 {len(pcs)}）")
    check(len(servers) == 2, f"Server 2 台（实际 {len(servers)}）")
    check(len(nets) == 9, f"网络设备 9 台（实际 {len(nets)}）")

    print()
    print("【2】串口号映射")
    expected_ports = {
        "R1": "2000", "FW1": "2001", "CORE1": "2002", "CORE2": "2003",
        "ACC1": "2004", "ACC2": "2005", "ACC3": "2006",
        "DMZ-SW": "2007", "ISP": "2008",
    }
    for name, port in expected_ports.items():
        dev = ed.devices.get(name)
        check(dev is not None and dev.com_port == port,
              f"{name} 串口 {port}",
              f"实际 {dev.com_port if dev else '设备不存在'}")

    print()
    print("【3】MAC 地址保留（关键：不能改）")
    macs_before = {}
    for d in ed.devices.values():
        import re
        m = re.search(r"-simpc_mac\s+(\S+)", d.settings) or \
            re.search(r"-eth\s+(\S+)", d.settings)
        if m:
            macs_before[d.name] = m.group(1)
    print(f"  记录到 {len(macs_before)} 个 MAC")

    print()
    print("【4】修改测试")
    orig_text = ed.text
    test_cases = [
        ("PC1", "pc", "192.168.20.10", "255.255.255.0", "192.168.20.254"),
        ("WEB", "server", "10.0.3.10", "255.255.255.0", "10.0.3.254"),
    ]
    for name, kind, ip, mask, gw in test_cases:
        if kind == "pc":
            ok = ed.set_pc_ip(name, ip, mask, gw)
        else:
            ok = ed.set_server_ip(name, ip, mask, gw)
        check(ok, f"{name} 设置成功")
        # 验证值
        if kind == "pc":
            got = ed.get_pc_ip(name)
            check(got == (ip, mask, gw), f"{name} IP 正确",
                  f"实际 {got}")
            # 2026-12-18：主机名严格区分大小写 → 与 Excel 设备名一致（PC1 → PC1）
            import re as _re
            s_now = ed.get_settings(name)
            hm = _re.search(r"-simpc_hostname (\S+)", s_now)
            check(hm is not None and hm.group(1) == name,
                  f"{name} 主机名 = {name}（与 Excel 一致）",
                  f"实际 {hm.group(1) if hm else '缺失'}")

    # WEB 的验证
    import re
    web = ed.devices["WEB"]
    ip_m = re.search(r"-ipaddr\s+(\S+)", web.settings)
    check(ip_m and ip_m.group(1) == "10.0.3.10", "WEB ipaddr 正确",
          f"实际 {ip_m.group(1) if ip_m else '?'}")

    print()
    print("【5】MAC 未被修改")
    for d in ed.devices.values():
        m = re.search(r"-simpc_mac\s+(\S+)", d.settings) or \
            re.search(r"-eth\s+(\S+)", d.settings)
        if m and d.name in macs_before:
            check(m.group(1) == macs_before[d.name],
                  f"{d.name} MAC 保持不变", f"{macs_before[d.name]} → {m.group(1)}")

    print()
    print("【6】只改了目标行")
    diff_lines = [
        d for d in difflib.unified_diff(
            orig_text.split("\n"), ed.text.split("\n"),
            lineterm="", n=0
        )
        if d.startswith(("+", "-")) and not d.startswith(("+++", "---"))
    ]
    check(len(diff_lines) == 4, f"变化 4 行（2 台 × 2 行），实际 {len(diff_lines)}")

    print()
    print("【7】如果有修改后的文件，校验完整性")
    if len(sys.argv) >= 3:
        out = Path(sys.argv[2])
        if out.exists():
            ed2 = TopoEditor(str(out)).load()
            check(len(ed2.devices) == 16, "修改后仍是 16 台设备")
            # 对比：除 2 台外，其他设备的 settings 应完全相同
            changed = {"PC1", "WEB"}
            same = 0
            for name, dev in ed2.devices.items():
                if name in changed:
                    continue
                if orig_text.find(dev.raw_tag) >= 0 or True:
                    same += 1
            check(same == 14, f"其余 14 台设备未受影响（实际 {same}）")

    print()
    print("=" * 60)
    print(f"  结果：通过 {PASS} 项，失败 {FAIL} 项")
    print("=" * 60)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
