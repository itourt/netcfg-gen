"""负样本自检 —— 证明「校验器真的能抓错」（2026-12-18，M7.6 ②）

GitHub 上的 network-validation-framework 有一条做法：
**故意注入故障，确认框架能检出**。我们照做：

    正样本：这段输出在规则下应该 PASS
    负样本：这段输出（错一个字 / 少一行 / 换个数）在规则下必须 FAIL

如果负样本也判 PASS，说明规则是摆设 —— 这条自检直接报错。

离线跑（不连设备），也可以作为自检材料：
    python -c "from verifier.selftest import run; run()"
    # 或
    python verify_config.py 表.xlsx --selftest
"""

from __future__ import annotations

from typing import List, Tuple

from .judge import judge


# 每组 = (规则, 正样本, 负样本, 说明)
# 负样本必须判 FAIL，否则说明规则没见过「错的样子」
_CASES: List[Tuple[str, str, str, str]] = [
    # ---- contains ----
    ("contains: Master",
     "VRID State\n20 Master Vlanif20",
     "VRID State\n20 Backup Vlanif20",
     "VRRP 主状态：Backup 应判不通过"),
    ("contains: easyip",
     "NAT Outbound\n  easyip",
     "NAT Outbound\n  Total : 0",
     "NAT EasyIP：没配应判不通过"),
    # ---- not_contains ----
    ("not_contains: Error",
     "display clock\n12:00:00",
     "display clock\nError: Unrecognized command",
     "not_contains：出现 Error 应判不通过"),
    # ---- regex ----
    (r"regex: Total:\s*[1-9]",
     "security-policy rule all\nTotal:9 ",
     "security-policy rule all\nTotal:0 ",
     "策略条数：Total:0 应判不通过"),
    # ---- packet_loss ----
    ("packet_loss==0",
     "5 packet(s) transmitted\n5 packet(s) received\n0.00% packet loss",
     "5 packet(s) transmitted\n0 packet(s) received\n100.00% packet loss",
     "ping 通：100% 丢包应判不通过"),
    ("packet_loss==100",
     "5 packet(s) transmitted\n0 packet(s) received\n100.00% packet loss",
     "5 packet(s) transmitted\n5 packet(s) received\n0.00% packet loss",
     "隔离：反而通了应判不通过"),
    # ---- equals ----
    ("equals: Total : 2",
     "Total : 2",
     "Total : 3",
     "equals：数字不对应判不通过"),
    # ---- field（结构化，新增）----
    ("field: VRID=20 State=Master",
     "VRID  State  Interface  Type  Virtual IP\n20  Master  Vlanif20  Normal  192.168.20.254\n30  Backup  Vlanif30  Normal  192.168.30.254",
     "VRID  State  Interface  Type  Virtual IP\n20  Backup  Vlanif20  Normal  192.168.20.254\n30  Master  Vlanif30  Normal  192.168.30.254",
     "field：VRID20 是 Backup、30 是 Master → contains Master 会误过，field 必须抓出来"),
    ("field: VRID=20 State=Master",
     "VRID  State  Interface  Type  Virtual IP\n20  Master  Vlanif20  Normal  192.168.20.254",
     "VRID  State  Interface  Type  Virtual IP\n99  Master  Vlanif99  Normal  192.168.99.254",
     "field：没有 VRID=20 这行 → 必须判不通过（不能看到别的行 Master 就过）"),
    ("field: Destination/Mask=192.168.0.0/16 NextHop=202.100.1.2",
     "Destination/Mask    Proto   Pre  Cost      Flags NextHop         Interface\n192.168.0.0/16  Static  60   0  RD  202.100.1.2  GigabitEthernet0/0/0",
     "Destination/Mask    Proto   Pre  Cost      Flags NextHop         Interface\n192.168.0.0/16  Static  60   0  RD  10.0.0.1     GigabitEthernet0/0/1",
     "field：路由下一跳不对 → 必须判不通过"),
]


def run(verbose: bool = True) -> List[Tuple[bool, str]]:
    """跑全部负样本自检。返回 [(是否通过, 说明)]

    「通过」= 正样本判 PASS 且 负样本判 FAIL。
    """
    out: List[Tuple[bool, str]] = []
    for rule, pos, neg, desc in _CASES:
        ok_pos, why_pos = judge(pos, rule)
        ok_neg, why_neg = judge(neg, rule)
        good = ok_pos and not ok_neg
        out.append((good, desc))
        if verbose:
            mark = "✓" if good else "✗"
            print(f"  {mark} {desc}")
            if not good:
                print(f"      正样本={ok_pos}（{why_pos}） 负样本={ok_neg}（{why_neg}）")
    n_ok = sum(1 for g, _ in out if g)
    if verbose:
        print(f"\n  负样本自检：{n_ok}/{len(out)} 通过"
              + ("（校验器能抓错 ✓）" if n_ok == len(out) else "（有规则抓不到错，要修！）"))
    return out


if __name__ == "__main__":
    res = run()
    raise SystemExit(0 if all(g for g, _ in res) else 1)
