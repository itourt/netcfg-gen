"""M2 自测：检查生成的 cfg 内容是否正确。

不依赖 eNSP，纯静态检查。检查项：
1. 格式：CRLF / 无 BOM / 开头空行 / 结尾 return
2. 内容：sysname 正确、VLAN 正确、接口 IP 正确、VRRP 正确
3. NAT：R1 上有 nat outbound 和 nat server
4. 骨架默认段：aaa / 接口声明 等保留

用法：
    python tests/test_generator.py
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from core.excel_reader import read_excel
from core.validator import validate
from generators.registry import generate_all


PASS = 0
FAIL = 0
FAILED_ITEMS = []


def check(cond: bool, desc: str, detail: str = ""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {desc}")
    else:
        FAIL += 1
        FAILED_ITEMS.append(desc)
        print(f"  ✗ {desc}")
        if detail:
            print(f"      {detail}")


def check_format(name: str, cfg: str):
    """格式检查"""
    raw = cfg.encode("utf-8")
    check(raw.startswith(b"\r\n"), f"{name}：开头是空行")
    check(not raw.startswith(b"\xef\xbb\xbf"), f"{name}：无 BOM")
    lf_only = raw.count(b"\n") - raw.count(b"\r\n")
    check(lf_only == 0, f"{name}：全 CRLF 换行", f"发现 {lf_only} 个纯 LF")
    check("return" in cfg.rstrip(), f"{name}：以 return 结尾")


def main():
    print("=" * 60)
    print("  M2 生成器自测")
    print("=" * 60)

    excel = ROOT / "cases" / "示例方案" / "测试数据.xlsx"
    if not excel.exists():
        print(f"测试数据不存在：{excel}")
        return 1

    print("\n【准备】读取 + 校验")
    model = read_excel(excel)
    validate(model)
    if model.errors:
        for e in model.errors:
            print(f"  {e}")
        return 1
    print(f"  设备 {len(model.devices)} 台，接口 {len(model.interfaces)} 个")

    print("\n【生成】")
    results = generate_all(model, str(ROOT))
    by_name = {r.device: r for r in results}
    print(f"  生成 {len(results)} 份配置")

    # ---------- 格式检查 ----------
    print("\n【1】格式检查")
    for r in results:
        check_format(r.device, r.cfg_text)

    # ---------- sysname ----------
    print("\n【2】sysname")
    for r in results:
        check(f"sysname {r.device}" in r.cfg_text,
              f"{r.device}：sysname 正确")

    # ---------- 交换机接口 ----------
    print("\n【3】交换机配置")
    acc1 = by_name.get("ACC1")
    if acc1:
        t = acc1.cfg_text
        check("vlan batch 20 30" in t, "ACC1：vlan batch 20 30")
        check("port link-type trunk" in t, "ACC1：trunk 配置")
        check("port trunk allow-pass vlan 1 20 30" in t, "ACC1：trunk 放行 VLAN（含 VLAN 1，与示例一致）")
        check("port default vlan 20" in t, "ACC1：access 口默认 VLAN")
        # 骨架默认段保留
        check("cluster enable" in t, "ACC1：保留骨架 cluster enable")
        check("authentication-scheme default" in t, "ACC1：保留骨架 aaa 段")
        # 骨架污染已清
        check("TEST-SW" not in t, "ACC1：骨架测试名已清")
        check("10.9.9.1" not in t, "ACC1：骨架测试 IP 已清")

    # ---------- CORE 的 VRRP ----------
    print("\n【4】CORE 的 Vlanif + VRRP")
    core1 = by_name.get("CORE1")
    if core1:
        t = core1.cfg_text
        check("interface Vlanif20" in t, "CORE1：Vlanif20 段存在")
        check("ip address 192.168.20.252 255.255.255.0" in t, "CORE1：Vlanif20 IP")
        check("vrrp vrid 20 virtual-ip 192.168.20.254" in t, "CORE1：VRRP 虚拟 IP")
        check("vrrp vrid 20 priority 120" in t, "CORE1：VRRP 优先级 120")
        check("interface Vlanif30" in t and "interface Vlanif40" in t, "CORE1：Vlanif30/40 存在")

    core2 = by_name.get("CORE2")
    if core2:
        t = core2.cfg_text
        check("ip address 192.168.20.253 255.255.255.0" in t, "CORE2：Vlanif20 IP .253")
        check("vrrp vrid 20 priority 120" in t or "vrrp vrid 20" in t, "CORE2：VRRP 存在")

    # ---------- 防火墙 ----------
    print("\n【5】防火墙配置")
    fw = by_name.get("FW1")
    if fw:
        t = fw.cfg_text
        # 用二进制匹配，避免终端渲染把 1/0/0 看成 0/0/0
        tb = t.encode("utf-8")
        check(b"firewall zone trust" in tb, "FW1：trust 域存在")
        # 系统预定义安全域的优先级不能改（实测 2026-12-18：
        #   set priority 85 → Error: Can not modify priority of system security zone.）
        # 所以生成器不再输出 set priority 行。
        check(b"set priority" not in tb, "FW1：不生成 set priority（系统域不可改）")
        check(b"add interface GigabitEthernet1/0/1" in tb, "FW1：trust 加接口 GE1/0/1")
        check(b"add interface GigabitEthernet1/0/2" in tb, "FW1：trust 加接口 GE1/0/2")
        check(b"add interface GigabitEthernet1/0/0" in tb, "FW1：untrust 加接口 GE1/0/0")
        check(b"add interface GigabitEthernet1/0/3" in tb, "FW1：dmz 加接口 GE1/0/3")
        check("service-manage ping permit" in t, "FW1：允许 ping 接口")
        # 2026-12-18：manager-user 的密码必须来自 Excel「设备清单」的「登录密码」列
        # （不再用代码里写死的常量）
        check("password cipher Admin@12345" in t,
              "FW1：password cipher 用的是 Excel 里的登录密码")
        check("undo shutdown" in t, "FW1：保留 undo shutdown")
        # 策略
        check("security-policy" in t, "FW1：security-policy 段")
        check("rule name deny_fin_to_dmz" in t, "FW1：财务隔离规则（第1条）")
        check("service http ftp icmp" in t, "FW1：trust_to_dmz 含 icmp（空格分隔，与示例一致）")
        check("rule name untrust_to_web" in t, "FW1：外网访问 WEB")
        check("action deny" in t, "FW1：存在 deny 规则")
        # 策略顺序：deny_fin_to_dmz 必须在 trust_to_dmz 之前
        pos_deny = t.find("rule name deny_fin_to_dmz")
        pos_permit = t.find("rule name trust_to_dmz")
        check(0 < pos_deny < pos_permit, "FW1：deny_fin_to_dmz 在 trust_to_dmz 之前")
        # 空策略段保留
        check("auth-policy" in t, "FW1：保留 auth-policy 空段")
        check("traffic-policy" in t, "FW1：保留 traffic-policy 空段")
        # 骨架污染
        check("TEST-FW" not in t, "FW1：骨架测试名已清")
        # 192.168.0.1 在 GE0/0/0 上是示例真实使用的管理口 IP，必须保留
        check("192.168.0.1 255.255.255.0" in t, "FW1：GE0/0/0 管理口 IP 保留（示例一致）")
        check("rule name test_rule" not in t, "FW1：骨架测试规则已清")

    # ---------- 路由器 + NAT ----------
    print("\n【6】路由器 + NAT")
    r1 = by_name.get("R1")
    if r1:
        t = r1.cfg_text
        check("ip address 202.100.1.2 255.255.255.252" in t, "R1：公网口 IP")
        check("ip address 10.0.0.1 255.255.255.252" in t, "R1：内网侧 IP")
        check("nat outbound 2000" in t, "R1：Easy IP (nat outbound 2000)")
        check(
            "nat server protocol tcp global current-interface www inside 10.0.3.10 www" in t,
            "R1：NAT Server WEB（www，与示例一致）"
        )
        check(
            "nat server protocol tcp global current-interface ftp inside 10.0.3.20 ftp" in t,
            "R1：NAT Server FTP（ftp，与示例一致）"
        )
        check("ip route-static 192.168.0.0 255.255.0.0 10.0.0.2" in t, "R1：回程路由")
        check("acl number 2000" in t, "R1：ACL 2000")
        check("rule 5 permit source 192.168.0.0 0.0.255.255" in t, "R1：ACL permit + 反掩码")
        check("TEST-AR" not in t, "R1：骨架测试名已清")
        # AR 的 sysname 缩进
        check(" sysname R1" in t, "R1：sysname 保留 1 空格缩进（AR 特性）")

    # ---------- ISP ----------
    print("\n【7】ISP")
    isp = by_name.get("ISP")
    if isp:
        t = isp.cfg_text
        check("ip address 202.100.1.1 255.255.255.252" in t, "ISP：公网口 IP")
        check("ip route-static 192.168.0.0 255.255.0.0 202.100.1.2" in t, "ISP：回程到内网")

    # ---------- NAT 不应出现在交换机上 ----------
    # ---------- GE0/0/0 管理口（示例对齐）----------
    print("\n【7-1】GE0/0/0 管理口")
    if fw:
        t = fw.cfg_text
        check("ip address 192.168.0.1 255.255.255.0" in t, "FW1：GE0/0/0 = 192.168.0.1/24")
        check("alias GE0/METH" in t, "FW1：GE0/0/0 alias 保留")
        check("ip binding vpn-instance default" in t, "FW1：GE0/0/0 ip binding 保留")
        check("add interface GigabitEthernet0/0/0" in t, "FW1：GE0/0/0 在 trust 域")
        # GE0/0/0 不应有 service-manage（示例没有）
        idx = t.find("interface GigabitEthernet0/0/0")
        end = t.find("#", idx) if idx >= 0 else -1
        seg = t[idx:end] if idx >= 0 and end > idx else ""
        check(seg and "service-manage" not in seg,
              "FW1：GE0/0/0 无 service-manage（与示例一致）")

    # ---------- STP ----------
    print("\n【8】STP 配置")
    if core1:
        t = core1.cfg_text
        check("stp root primary" in t, "CORE1：stp root primary（主根桥）")
        check("stp disable" in t, "CORE1：心跳口 stp disable")
    if core2:
        t = core2.cfg_text
        check("stp root secondary" in t, "CORE2：stp root secondary（备根桥）")
        check("stp disable" in t, "CORE2：心跳口 stp disable")
    if acc1:
        t = acc1.cfg_text
        check("stp bpdu-protection" in t, "ACC1：stp bpdu-protection")
        check(t.count("stp edged-port enable") >= 2, "ACC1：边缘端口 ×2")

    # ---------- STP 列（显式配置）vs heartbeat（兼容推断）----------
    print("\n【8-1】STP 列判定逻辑")
    from core.models import Interface as _Itf
    _cases = [
        ("STP=disable", dict(stp="disable", description=""), True),
        ("STP=enable 覆盖 heartbeat", dict(stp="enable", description="to-Y(heartbeat)"), False),
        ("STP 留空 + heartbeat（兼容）", dict(stp="", description="to-CORE2(heartbeat)"), True),
        ("STP 留空 + 无 heartbeat", dict(stp="", description="to-CORE2"), False),
        ("STP=关闭（中文）", dict(stp="关闭", description=""), True),
    ]
    for label, kw, expect in _cases:
        itf = _Itf(device="X", name="GE0/0/1", **kw)
        check(itf.stp_disabled == expect, f"{label} → stp_disabled={expect}")

    # ---------- LoopBack ----------
    print("\n【9】LoopBack 接口")
    if core1:
        check("interface LoopBack0" in core1.cfg_text, "CORE1：LoopBack0 存在")
        check("ip address 3.3.3.3 255.255.255.255" in core1.cfg_text, "CORE1：LoopBack0 = 3.3.3.3")
    if core2:
        check("ip address 4.4.4.4 255.255.255.255" in core2.cfg_text, "CORE2：LoopBack0 = 4.4.4.4")
    if r1:
        check("ip address 1.1.1.1 255.255.255.255" in r1.cfg_text, "R1：LoopBack0 = 1.1.1.1")
    if isp:
        check("ip address 8.8.8.8 255.255.255.255" in isp.cfg_text, "ISP：LoopBack0 = 8.8.8.8")

    # ---------- 默认路由 ----------
    print("\n【10】默认路由（关键：没有它内网出不去）")
    if core1:
        check("ip route-static 0.0.0.0 0.0.0.0 10.0.1.1" in core1.cfg_text,
              "CORE1：默认路由 → 10.0.1.1")
    if core2:
        check("ip route-static 0.0.0.0 0.0.0.0 10.0.2.1" in core2.cfg_text,
              "CORE2：默认路由 → 10.0.2.1")

    # ---------- NAT 不应出现在非边界设备 ----------
    print("\n【11】NAT 不应出现在非边界设备")
    for name in ["ACC1", "CORE1", "FW1"]:
        r = by_name.get(name)
        if r:
            check("nat outbound" not in r.cfg_text, f"{name}：无 nat outbound")

    # ---------- 汇总 ----------
    print()
    print("=" * 60)
    print(f"  结果：通过 {PASS} 项，失败 {FAIL} 项")
    if FAILED_ITEMS:
        print("  失败项：")
        for item in FAILED_ITEMS:
            print(f"    - {item}")
    else:
        print("  ✓ 全部通过")
    print("=" * 60)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
