"""M7.5 验证清单自动建议（2026-12-18）

背景
====
M7 的验证清单是手填的。用户问：换一套方案怎么办？

—— 清单本来就在 Excel 里（换方案换 Excel 就行），但「手填」这件事
本身是负担，而且新手不知道该测什么。这个模块做的事很单纯：

    从 model（Excel 解析完的结构化数据）里，把「配置上一定能推出
    怎么验证」的项列出来，写成 VerifyItem。用户拿到后再手工补几条
    只有人知道的（财务隔离、跨区 ping 这种测"意图"的）。

覆盖 5 个来源（都有配置依据，不猜）：
    1. VRRP    → display vrrp brief        → contains: Master / Backup
    2. NAT     → display nat outbound      → contains: easyip
                 display nat server        → contains: Total : N
    3. 安全策略 → display security-policy rule all → regex: Total: [1-9]
    4. 静态路由 → display ip routing-table → contains: 目的网段
    5. 终端    → ping 网关                  → packet_loss==0（PC 无串口→人工）

**只建议，不覆盖**。调用方决定：用建议（auto）还是用 Excel 里的清单。

为什么安全策略不写「Total: 9」这种精确数字：
    实测 Excel 有 10 条 policy，设备上 Total 是 9 —— 差的那条是设备
    自带的 default 规则，不在 Excel 里。数字对不上是常态，所以只判
    「有规则」而不是「恰好 N 条」。要精确条数就手工在 Excel 里写。
"""

from __future__ import annotations

from typing import List


def suggest_verifies(model) -> List[object]:
    """从 model 推一组「可自动验证」的清单项，返回 VerifyItem 列表

    返回对象的字段跟 core.models.VerifyItem 一样
    （seq/name/device/command/expect/rule/critical），
    可直接塞回 model.verifies，也可写回 Excel。
    """
    from core.models import VerifyItem

    items: List[VerifyItem] = []
    seq = 0

    from .mode import mode_of

    def add(name, device, command, expect, rule, critical=True):
        nonlocal seq
        seq += 1
        dev = model.get_device(device) if hasattr(model, "get_device") else None
        items.append(VerifyItem(
            seq=seq, name=name, device=device, command=command,
            expect=expect, rule=rule, critical=critical,
            method=mode_of(dev, "") if dev is not None else "人工",
        ))

    # ---------- 1. VRRP ----------
    # 同一 vrid 的多台设备：优先级最高 = Master，最低 = Backup
    by_vrid: dict = {}
    for v in getattr(model, "vrrps", []) or []:
        by_vrid.setdefault(v.vrid, []).append(v)

    seen = set()
    for vrid, rows in by_vrid.items():
        if len(rows) < 2:
            continue
        rows = sorted(rows, key=lambda r: -int(getattr(r, "priority", 0) or 0))
        for want, row in (("Master", rows[0]), ("Backup", rows[-1])):
            key = (row.device, want)
            if key in seen:
                continue
            seen.add(key)
            # 结构化断言（）：锁定「VRID=X 那一行」的 State，而不是
            # 只要输出里出现过 Master 就过
            add(f"VRRP {want}（VRID {vrid}）", row.device,
                "display vrrp brief", f"VRID {vrid} 为 {want}",
                f"field: VRID={vrid} State={want}")

    # ---------- 2. NAT ----------
    easyip_by_dev: dict = {}
    server_by_dev: dict = {}
    for n in getattr(model, "nats", []) or []:
        t = (n.nat_type or "").lower()
        if t == "easyip":
            easyip_by_dev.setdefault(n.device, []).append(n)
        elif t == "server":
            server_by_dev.setdefault(n.device, []).append(n)

    # Easy IP：除了「有 easyip」再验一次绑定的 ACL 号在不在（ACL 没配
    # / 配错号，是「配了但不生效」的常见姿势）
    for dev, rules in sorted(easyip_by_dev.items()):
        add("NAT Easy IP", dev, "display nat outbound",
            "含 easyip", "contains: easyip")
        acl_no = int(rules[0].acl_number or 0)
        if acl_no:
            add(f"NAT Easy IP 的 ACL {acl_no}", dev,
                f"display acl {acl_no}", f"ACL {acl_no} 存在",
                f"contains: {acl_no}")
    for dev, rules in server_by_dev.items():
        add("NAT Server", dev, "display nat server",
            f"Total : {len(rules)}", f"contains: Total : {len(rules)}")

    # ---------- 3. 安全策略 ----------
    for dev in sorted({p.device for p in (getattr(model, "policies", []) or [])}):
        add("安全策略已下发", dev, "display security-policy rule all",
            "有策略规则（Total:>0）", r"regex: Total:\s*[1-9]")

    # ---------- 4. ET0 端到端：公网口 -> 内网服务 ----------
    # 判「配了 NAT Server 到底通不通」：从公网口那一侧的设备去 telnet 映射端口。
    # 依据：nat server 的 out_interface 找到它的 IP（interface 表里），
    # 再找 peer_device（ISP）作为发起端 —— 发起端必须是「公网侧设备」，
    # 没填 peer 就跳过（不猜）。
    port_service = 80   # 起始端口；同设备多条 server 时依次往后推
    for dev, rules in server_by_dev.items():
        # 找该设备出接口的 IP
        dev_ifaces = [i for i in (getattr(model, "interfaces", []) or [])
                      if i.device == dev]
        for n in rules:
            oif = getattr(n, "out_interface", "") or ""
            ip = ""
            peer = ""
            for i in dev_ifaces:
                if (i.name or "").lower() == oif.lower():
                    ip = (i.ip or "").strip()
                    peer = (i.peer_device or "").strip() or (
                        model.get_device(i.device).name if model.get_device(i.device) else "")
                    break
            if not (ip and peer):
                continue
            gp = int(getattr(n, "global_port", 0) or 0)
            proto = (getattr(n, "protocol", "") or "tcp").lower()
            cmd = (f"telnet {ip} {gp}" if gp else f"telnet {ip}")
            # 80 端口回 Connected 就算通；其余（21 等）认欢迎码 220，
            # 但判据因服务而异 —— 统一用 Connected（TCP 三次握手，
            # 端口被关了 / NAT 没生效都不会有这行）
            add(f"NAT Server 映射端口 {gp or '默认'}", peer, cmd,
                "Connected", "contains: Connected")
            port_service += 1

    # ---------- 5. 静态路由 ----------
    # 默认路由（0.0.0.0/0）大家都有一条，不单独验；
    # 非默认的静态路由：按设备验「路由表里能看到目的网段」
    routes_by_dev: dict = {}
    for r in getattr(model, "routes", []) or []:
        if (getattr(r, "route_type", "") or "").lower() != "static":
            continue
        dest = (getattr(r, "destination", "") or "").strip()
        mask = (getattr(r, "mask", "") or "").strip()
        if dest in ("0.0.0.0", ""):
            continue
        routes_by_dev.setdefault(r.device, []).append((dest, mask))
    for dev, rs in routes_by_dev.items():
        dest, mask = rs[0]
        nh = ""
        for r in (getattr(model, "routes", []) or []):
            if r.device == dev and (r.destination or "").strip() == dest:
                nh = (getattr(r, "next_hop", "") or "").strip()
                break
        if nh:
            add("静态路由存在", dev, "display ip routing-table",
                f"{dest}/{mask} → {nh}",
                f"field: Destination/Mask={dest}/{mask} NextHop={nh}")
        else:
            add("静态路由存在", dev, "display ip routing-table",
                f"含 {dest}", f"contains: {dest}")

    # ---------- V2：DHCP 地址池 ----------
    for pool in getattr(model, "dhcp_pools", []) or []:
        add(f"DHCP 地址池 {pool.pool_name}", pool.device,
            "display ip pool", f"含 {pool.pool_name}", f"contains: {pool.pool_name}")

    # ---------- V2：OSPF 邻居 ----------
    ospf_devs = sorted({c.device for c in (getattr(model, "ospf_configs", []) or [])})
    for d in ospf_devs:
        add("OSPF 邻居 Full", d, "display ospf peer", "有 Full",
            "contains: Full")

    # ---------- V2：MSTP 区域 ----------
    for s_ in (getattr(model, "stps", []) or []):
        if getattr(s_, "has_mstp", False):
            add("MSTP 区域配置", s_.device, "display stp region-configuration",
                f"含 {s_.region_name}", f"contains: {s_.region_name}")

    # ---------- V2：Eth-Trunk 聚合 ----------
    agg_devs = sorted({i.device for i in (getattr(model, "interfaces", None) or [])
                       if str(getattr(i, "aggregation", "") or "").lower().startswith("eth-trunk")})
    for d in agg_devs:
        add("Eth-Trunk 聚合口", d, "display eth-trunk", "含 Eth-Trunk",
            "contains: Eth-Trunk")

    # ---------- 5. 终端网关 ping ----------
    for t in getattr(model, "terminals", []) or []:
        name = (getattr(t, "device", "") or "").strip()
        ip = (getattr(t, "ip", "") or "").strip()
        gw = (getattr(t, "gateway", "") or "").strip()
        if not (name and ip and gw):
            continue
        add(f"{name} 网关可达", name, f"ping {gw}", "0% 丢包", "packet_loss==0")

    return items
