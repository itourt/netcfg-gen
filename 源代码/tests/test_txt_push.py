"""M3 验收：txt 增量下发内容正确性

M3 验收标准：**内容正确、无多余行**

本测试检查 9 台设备的 .txt 下发命令：
  ① 不包含非命令行（版本头、注释、系统默认段、空行）
  ② 包含所有必要的用户配置段
  ③ 结构正确（undo terminal monitor 开头、return/save/y 结尾）
  ④ 行数明显少于 cfg（证明是增量而非全量）

用法：
    python tests/test_txt_push.py
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

def _resolve_dir(base: Path) -> Path:
    """2026-12-18：cfg/txt 按方案分文件夹（output/<type>/<方案名>/）——
    有子目录就用子目录（取最新的那个/第一个），否则用平铺旧布局"""
    subs = [d for d in base.iterdir() if d.is_dir()] if base.exists() else []
    if subs:
        # 优先「测试数据」（本测试的默认方案）
        for d in subs:
            if d.name == "测试数据":
                return d
        return subs[0]
    return base


CFG_DIR = _resolve_dir(ROOT / "output" / "cfg")
TXT_DIR = _resolve_dir(ROOT / "output" / "txt")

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


#: 绝不允许出现在 txt 里的模式（非命令行）
FORBIDDEN = [
    (r"^\[V\d+R", "版本头如 [V200R003C00]"),
    (r"^\s*!Software", "!Software Version 注释行"),
    (r"^snmp-agent", "系统默认：snmp-agent"),
    (r"^clock timezone", "系统默认：clock timezone"),
    (r"^portal ", "系统默认：portal"),
    (r"^wlan\b", "系统默认：wlan"),
    (r"^cluster ", "系统默认：cluster"),
    (r"^diffserv", "系统默认：diffserv"),
    (r"^drop\b", "系统默认：drop"),
    (r"^drop-profile", "系统默认：drop-profile"),
    (r"^set cpu-usage", "系统默认：set cpu-usage"),
    (r"^aaa\b", "系统默认：aaa 段（含默认账号）"),
    (r"^user-interface", "系统默认：user-interface"),
    (r"^pki ", "系统默认：pki"),
    (r"^sa$", "系统默认：sa 空段"),
    (r"^location$", "系统默认：location 空段"),
    (r"^ike ", "系统默认：ike"),
    (r"^l2tp", "系统默认：l2tp"),
    (r"^page-setting", "系统默认：page-setting"),
    (r"^multi-linkif", "系统默认：multi-linkif"),
    (r"^right-manager", "系统默认：right-manager"),
    (r"^rightm-policy", "系统默认：rightm-policy"),
    (r"^device-classification", "系统默认：device-classification"),
    (r"^user-manage", "系统默认：user-manage"),
    (r"^auth-policy", "系统默认：auth-policy 空段"),
    (r"^traffic-policy", "系统默认：traffic-policy 空段"),
    (r"^policy-based-route", "系统默认：policy-based-route 空段"),
    (r"^nat-policy", "系统默认：nat-policy 空段"),
    (r"^quota-policy", "系统默认：quota-policy 空段"),
    (r"^pcp-policy", "系统默认：pcp-policy 空段"),
    (r"^dns-transparent-policy", "系统默认：dns-transparent-policy 空段"),
    (r"^ip vpn-instance", "系统默认：ip vpn-instance"),
    (r"^firewall zone Local$", "系统默认域：firewall zone Local"),
    (r"^firewall detect", "系统默认：firewall detect"),
    (r"^firewall dataplane", "系统默认：firewall dataplane"),
    (r"^undo ssh server", "系统默认：undo ssh server"),
    (r"^undo telnet server", "系统默认：undo telnet server"),
    (r"^\s+$", "空行（下发时会卡住）"),
]

#: 每台设备必须包含的命令（按设备关键字匹配）
REQUIRED = {
    "ACC1": ["sysname ACC1", "stp bpdu-protection", "vlan batch 20 30",
             "interface GigabitEthernet0/0/1", "port link-type trunk",
             "interface Ethernet0/0/1", "port default vlan 20",
             "stp edged-port enable"],
    "ACC2": ["sysname ACC2", "stp bpdu-protection", "interface Ethernet0/0/1"],
    "ACC3": ["sysname ACC3", "stp bpdu-protection", "port default vlan 40"],
    "DMZ-SW": ["sysname DMZ-SW", "port default vlan 50"],
    "CORE1": ["sysname CORE1", "stp root primary",
              "vlan batch 20 30 40 100 101",
              "vrrp vrid 20 virtual-ip 192.168.20.254",
              "vrrp vrid 20 priority 120",
              "stp disable",
              "ip route-static 0.0.0.0 0.0.0.0 10.0.1.1",
              "interface LoopBack0"],
    "CORE2": ["sysname CORE2", "stp root secondary", "stp disable",
              "ip route-static 0.0.0.0 0.0.0.0 10.0.2.1"],
    "FW1": ["sysname FW1", "alias GE0/METH", "ip address 192.168.0.1 255.255.255.0",
            "firewall zone trust", "firewall zone untrust", "firewall zone dmz",
            "security-policy", "rule name deny_fin_to_dmz",
            "ip route-static 0.0.0.0 0.0.0.0 10.0.0.1"],
    "R1": ["sysname R1", "acl number 2000", "nat outbound 2000",
           "nat server protocol tcp", "ip route-static 0.0.0.0 0.0.0.0 202.100.1.1"],
    "ISP": ["sysname ISP", "ip route-static 192.168.0.0 255.255.0.0 202.100.1.2"],
}


def main():
    print("=" * 62)
    print("  M3 验收：txt 增量下发内容检查")
    print("=" * 62)

    if not CFG_DIR.exists() or not TXT_DIR.exists():
        print("✗ 找不到 output/cfg 或 output/txt，请先运行 generate_cfg.py")
        return 1

    cfg_files = sorted(f for f in os.listdir(CFG_DIR) if f.endswith(".cfg"))
    check(len(cfg_files) == 9, f"找到 9 份 cfg（实际 {len(cfg_files)}）")

    total_cfg = 0
    total_txt = 0

    for cf in cfg_files:
        name = cf[:-4]
        dev = name.split("_", 1)[1] if "_" in name else name
        print(f"\n【{dev}】")

        txt_path = TXT_DIR / f"{name}.txt"
        check(txt_path.exists(), f"{dev}：txt 文件存在")
        if not txt_path.exists():
            continue

        cfg_text = (CFG_DIR / cf).read_text(encoding="utf-8")
        # 注意：必须 newline="" 才不会被自动转成 \n（否则 \r\n 分不开）
        with open(txt_path, "r", encoding="utf-8", newline="") as fh:
            txt_text = fh.read()
        txt_lines = txt_text.split("\r\n")

        # ---------- ① 结构 ----------
        non_empty = [l for l in txt_lines if l.strip()]
        check(non_empty and non_empty[0] == "undo terminal monitor",
              f"{dev}：第一行是 undo terminal monitor")
        check("system-view" in non_empty[:5], f"{dev}：有 system-view")
        check(non_empty[-3:] == ["return", "save", "y"],
              f"{dev}：结尾是 return / save / y",
              f"实际 {non_empty[-3:]}")
        check("save" in non_empty, f"{dev}：含 save")

        # ---------- ② 无多余行 ----------
        bad = []
        for i, line in enumerate(txt_lines, 1):
            for pat, desc in FORBIDDEN:
                if re.match(pat, line):
                    if line.strip():
                        bad.append(f"第{i}行 {desc}: {line!r}")
                    break
        check(len(bad) == 0, f"{dev}：无非命令行",
              "; ".join(bad[:3]) if bad else "")

        # ---------- ③ 必要命令齐全 ----------
        req = REQUIRED.get(dev, [])
        missing = [r for r in req if r not in txt_text]
        check(len(missing) == 0, f"{dev}：必要命令齐全",
              f"缺 {missing}" if missing else "")

        # ---------- ④ 增量比例 ----------
        with open(CFG_DIR / cf, "r", encoding="utf-8", newline="") as fh:
            cfg_raw = fh.read()
        cfg_count = len([l for l in cfg_raw.split("\r\n")
                         if l.strip() and l.strip() != "#"])
        txt_count = len(non_empty)
        total_cfg += cfg_count
        total_txt += txt_count
        ratio = txt_count / cfg_count if cfg_count else 1
        check(ratio < 0.85,
              f"{dev}：txt 行数 {txt_count} < cfg 行数 {cfg_count} 的 85%"
              f"（{ratio:.0%}）")

    # ---------- ⑤ 总体 ----------
    print("\n【总体】")
    check(total_txt > 0, f"txt 总行数 {total_txt}")
    overall = total_txt / total_cfg if total_cfg else 1
    check(overall < 0.65,
          f"整体压缩率 {(1 - overall):.0%}（cfg {total_cfg} 行 → txt {total_txt} 行）")

    print("\n" + "=" * 62)
    print(f"  结果：通过 {passed} 项，失败 {failed} 项")
    if failures:
        print("\n  失败项：")
        for f in failures:
            print(f"    - {f}")
    print("=" * 62)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
