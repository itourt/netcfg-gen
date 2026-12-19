"""对比：程序生成的配置 vs 示例真实配置。

对比来源：
  - FW1 / R1 / ISP：有真实 vrpcfg 文件，可精确比对
  - CORE1 / CORE2 / ACC1-3 / DMZ-SW：从 99_正确命令汇总.md 提取的关键项比对

输出：逐台列出缺失项和多余项。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

GEN_DIR = ROOT / "output" / "cfg"
REAL_DIR = Path("示例拓扑原始备份/配置完成")


def norm(text: str) -> list[str]:
    """归一化成可比较的行列表：去 CRLF、去空行、去 # 分隔符、去注释"""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out = []
    for ln in lines:
        s = ln.rstrip()
        if not s or s == "#":
            continue
        if s.startswith("!"):        # USG 的注释行
            continue
        out.append(s)
    return out


def load_real(device: str) -> list[str] | None:
    """读取示例真实配置"""
    mapping = {
        "FW1": REAL_DIR / "7238FD5B-3B9A-4686-9CCA-5DFBA3E44CC0" / "vrpcfg.cfg",
        "R1":  REAL_DIR / "CC849681-EE41-4e61-A2F9-6F156FD17D80" / "vrpcfg.zip",
        "ISP": REAL_DIR / "74FB182D-BABC-48bb-A897-EFEFDED17FA8" / "vrpcfg.zip",
    }
    p = mapping.get(device)
    if p is None or not p.exists():
        return None

    if p.suffix == ".zip":
        import zipfile
        with zipfile.ZipFile(p) as z:
            names = [n for n in z.namelist() if n.endswith(".cfg")]
            if not names:
                return None
            raw = z.read(names[0]).decode("utf-8", errors="replace")
    else:
        raw = p.read_bytes().decode("utf-8", errors="replace")

    return norm(raw)


def load_gen(device: str) -> list[str] | None:
    """读取程序生成的配置"""
    for f in GEN_DIR.glob(f"*_{device}.cfg"):
        return norm(f.read_bytes().decode("utf-8", errors="replace"))
    return None


def compare(device: str, real: list[str], gen: list[str]) -> dict:
    """对比两份配置，返回差异统计"""
    real_set = set(real)
    gen_set = set(gen)

    # 忽略的差异（系统默认段、时间戳等）
    IGNORE_PATTERNS = [
        r"^\!",                          # USG 注释
        r"Last configuration",           # 时间戳
        r"update schedule",              # 自动更新计划（时间不同）
        r"^snmp-agent",                  # SNMP 引擎ID（设备绑定）
        r"clock timezone",
        r"^portal local-server",
        r"^local-user",                  # 默认本地账号
        r"^authentication-scheme",
        r"^authorization-scheme",
        r"^accounting-scheme",
        r"^domain default",
        r"^manager-user (audit|api)-admin",
        r"^service-type",
        r"^level 15",
        r"^role ",
        r"^bind manager-user",
        r"^password",                    # 密码密文不同
        r"^encryption-algorithm",
        r"^dh group",
        r"^authentication-",
        r"^integrity-algorithm",
        r"^prf ",
        r"^ike proposal",
        r"^web-manager",
        r"^user-manage",
        r"^page-setting",
        r"^password-policy",
        r"^l2tp",
        r"^ipsec",
        r"^undo (telnet|privacy|ssh)",
        r"^web-authentication",
        r"^banner",
        r"^decoding",
        r"^firewall defend",
        r"^firewall dataplane",
        r"^firewall detect",
        r"^firewall syn-cookie",
        r"^firewall session",
        r"^undo ips",
        r"^ip vpn-instance",
        r"^ipv4-family",
        r"^time-range",
        r"^period-range",
        r"^pki realm",
        r"^sa$", r"^location$", r"^multi-linkif",
        r"^mode proportion",
        r"^right-manager",
        r"^device-classification",
        r"^device-group",
        r"^user-interface",
        r"^protocol inbound",
        r"^authentication-mode",
        r"^ssh ",
        r"^undo ssh",
        r"^wlan ac",
        r"^cluster enable",
        r"^ntdp enable",
        r"^ndp enable",
        r"^drop illegal-mac",
        r"^diffserv domain",
        r"^drop-profile",
        r"^set cpu-usage",
        r"^l2tp-group",
        r"^auth-policy", r"^traffic-policy", r"^policy-based-route",
        r"^nat-policy", r"^quota-policy", r"^pcp-policy",
        r"^dns-transparent-policy", r"^rightm-policy",
        r"^\[V\d+",                      # 版本头
    ]
    IGNORE_RE = re.compile("|".join(f"(?:{p})" for p in IGNORE_PATTERNS))

    def is_ignored(line: str) -> bool:
        return bool(IGNORE_RE.match(line))

    missing = [l for l in real if not is_ignored(l) and l not in gen_set]
    extra = [l for l in gen if not is_ignored(l) and l not in real_set]

    return {"missing": missing, "extra": extra}


def main():
    devices_real = ["FW1", "R1", "ISP"]
    devices_doc = ["CORE1", "CORE2", "ACC1", "ACC2", "ACC3", "DMZ-SW"]

    print("=" * 70)
    print("  生成配置 vs 示例真实配置")
    print("=" * 70)

    total_missing = 0
    total_extra = 0

    # ---------- 有真实文件的 ----------
    for dev in devices_real:
        print()
        print(f"─── {dev}（与真实 vrpcfg 逐行对比）───")
        real = load_real(dev)
        gen = load_gen(dev)
        if real is None:
            print("  ⚠ 找不到真实配置文件")
            continue
        if gen is None:
            print("  ⚠ 找不到生成的配置")
            continue

        diff = compare(dev, real, gen)
        missing, extra = diff["missing"], diff["extra"]

        if not missing and not extra:
            print("  ✓ 完全一致（忽略系统默认段）")
        else:
            if missing:
                print(f"  ❌ 缺少 {len(missing)} 行：")
                for l in missing[:25]:
                    print(f"      - {l}")
                if len(missing) > 25:
                    print(f"      ... 还有 {len(missing)-25} 行")
            if extra:
                print(f"  ⚠ 多出 {len(extra)} 行：")
                for l in extra[:25]:
                    print(f"      + {l}")
                if len(extra) > 25:
                    print(f"      ... 还有 {len(extra)-25} 行")

        total_missing += len(missing)
        total_extra += len(extra)

    # ---------- 只能从文档比对的 ----------
    print()
    print("=" * 70)
    print("  以下设备无真实 cfg，只做关键项检查")
    print("=" * 70)

    KEY_CHECKS = {
        "CORE1": [
            "sysname CORE1",
            "vlan batch 20 30 40 100 101",
            "interface Vlanif20",
            "ip address 192.168.20.252 255.255.255.0",
            "interface Vlanif100",
            "ip address 10.0.1.2 255.255.255.252",
            "interface LoopBack0",
            "ip address 3.3.3.3 255.255.255.255",
            "vrrp vrid 20 priority 120",
            "ip route-static 0.0.0.0 0.0.0.0 10.0.1.1",
            "stp root primary",
        ],
        "CORE2": [
            "sysname CORE2",
            "vlan batch 20 30 40 100 101",
            "ip address 192.168.20.253 255.255.255.0",
            "ip address 10.0.2.2 255.255.255.252",
            "ip address 4.4.4.4 255.255.255.255",
            "vrrp vrid 20 virtual-ip 192.168.20.254",
            "ip route-static 0.0.0.0 0.0.0.0 10.0.2.1",
            "stp root secondary",
        ],
        "ACC1": [
            "sysname ACC1",
            "vlan batch 20 30",
            "port link-type access",
            "port default vlan 20",
            "port trunk allow-pass vlan 1 20 30",
            "stp bpdu-protection",
            "stp edged-port enable",
        ],
        "ACC2": [
            "sysname ACC2",
            "vlan batch 20 30",
            "port default vlan 30",
            "port trunk allow-pass vlan 1 20 30",
        ],
        "ACC3": [
            "sysname ACC3",
            "vlan batch 40",
            "port default vlan 40",
            "port trunk allow-pass vlan 1 40",
        ],
        "DMZ-SW": [
            "sysname DMZ-SW",
            "vlan batch 50",
            "port default vlan 50",
        ],
    }

    for dev in devices_doc:
        gen = load_gen(dev)
        print()
        print(f"─── {dev} ───")
        if gen is None:
            print("  ⚠ 找不到生成的配置")
            continue
        gen_text = "\n".join(gen)
        checks = KEY_CHECKS.get(dev, [])
        miss = [c for c in checks if c not in gen_text]
        if not miss:
            print(f"  ✓ 关键项全部命中（{len(checks)} 项）")
        else:
            print(f"  ❌ 缺少 {len(miss)} 项：")
            for m in miss:
                print(f"      - {m}")
            total_missing += len(miss)

    print()
    print("=" * 70)
    print(f"  汇总：缺失 {total_missing} 项，多余 {total_extra} 项")
    print("=" * 70)

    return 0 if total_missing == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
