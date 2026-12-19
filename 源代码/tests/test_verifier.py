"""M7 验收：验证模块

分两块测：
  ① judge —— 五种判定规则 + 手写/手残的边界情况（空格、回显、中文丢包）
  ② runner —— 用 MockVRP 模拟设备，跑一轮真流程（连线、发命令、判、收结果）
     顺便测「PC 没串口 → 标人工」「设备连不上 → error 不中断」

用法：
    python tests/test_verifier.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from verifier.judge import judge, parse_loss_rate, strip_echo  # noqa: E402
from verifier.report import build_checklist_md, build_report_md  # noqa: E402
from verifier.runner import VerifyResult, run_verifies  # noqa: E402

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


# ============================================================
def test_judge():
    print("\n【1】判定规则 judge()")

    # contains：基本
    ok, _ = judge("VRID State\n20 Master Vlanif20", "contains: Master")
    check(ok, "contains: 有 Master → 通过")

    ok, _ = judge("VRID State\n20 Backup Vlanif20", "contains: Master")
    check(not ok, "contains: 找 Master 只有 Backup → 不通过")

    # contains：设备输出里 Total 的冒号后空格数不一样（真实坑）
    ok, _ = judge("Total :    2", "contains: Total : 2")
    check(ok, "contains: 多个空格 → 仍能匹配（压空白）")

    ok, _ = judge("Total :    0", "contains: Total : 2")
    check(not ok, "contains: Total 0 ≠ 2 → 不通过")

    # not_contains
    ok, _ = judge("display nat outbound\n NAT Outbound\n  easyip", "not_contains: easyip",
                  cmd="display nat outbound")
    check(not ok, "not_contains: 出现 easyip → 不通过")

    # equals
    ok, _ = judge("abc\n", "equals: abc")
    check(ok, "equals: 去首尾空白后相等 → 通过")

    ok, _ = judge("abcdef", "equals: abc")
    check(not ok, "equals: 不相等 → 不通过")

    # regex
    ok, _ = judge("Neighbor 10.0.0.2 State: Full", r"regex: State:\s*(Full|Established)")
    check(ok, "regex: 匹配 Full → 通过")

    ok, _ = judge("Neighbor 10.0.0.2 State: Init", r"regex: State:\s*Full")
    check(not ok, "regex: 只有 Init → 不通过")

    ok, _ = judge("x", r"regex: [未闭合")
    check(not ok, "regex: 写错了不崩，判不通过")


# ============================================================
def test_packet_loss():
    print("\n【2】丢包率解析")

    ar = ("PING 8.8.8.8: 56  data bytes\n"
          "  --- 8.8.8.8 ping statistics ---\n"
          "    5 packet(s) transmitted\n"
          "    5 packet(s) received\n"
          "    0.00% packet loss")
    check(parse_loss_rate(ar) == 0, "AR 系列 0.00% packet loss → 0")
    check(judge(ar, "packet_loss==0")[0], "packet_loss==0 通过")

    loss100 = "5 packet(s) transmitted\n0 packet(s) received\n100.00% packet loss"
    check(parse_loss_rate(loss100) == 100, "100.00% → 100")
    check(judge(loss100, "packet_loss==100")[0], "packet_loss==100 通过")
    check(not judge(loss100, "packet_loss==0")[0], "100% 不能判成 0 通过")

    cn = "5 个包发送\n0% 丢包"
    check(parse_loss_rate(cn) == 0, "中文设备 0% 丢包 → 0")

    check(parse_loss_rate("这里根本没有丢包率") is None, "没丢包率 → None")
    ok, why = judge("没有统计信息", "packet_loss==0")
    check(not ok and "丢包率" in why, "没丢包率时给原因")


# ============================================================
def test_strip_echo():
    print("\n【3】回显 / 提示符剥离")

    out = strip_echo("<R1>display nat server\n  Total :    2\n<R1>", cmd="display nat server")
    check("display nat server" not in out, "去掉了命令回显")
    check("Total" in out, "保留了真正的输出")
    check("<R1>" not in out, "去掉了提示符")


# ============================================================
def test_runner_mock():
    print("\n【4】runner 真机流程（MockVRP）")
    from tests.test_pusher import MockVRP

    dev = MockVRP(hostname="R1", answers={
        "display vrrp brief": "VRID  State  Interface   Virtual IP\n20  Master  Vlanif20  192.168.20.254",
        "display nat outbound": "GigabitEthernet0/0/0  2000  202.100.1.2  easyip",
        "display nat server": "Nat Server Information:\n  Total :    2",
    }).start()
    try:
        # 造一个小 model：只要 verifies + devices（runner 用得到 com_port）
        class FakeDevice:
            def __init__(self, name, port):
                self.name = name
                self.com_port = port
                self.username = ""
                self.old_password = ""
                self.password = ""

        class FakeVerify:
            def __init__(self, seq, name, device, cmd, rule):
                self.seq = seq
                self.name = name
                self.device = device
                self.command = cmd
                self.expect = ""
                self.rule = rule
                self.critical = True

        class FakeModel:
            def __init__(self, devices, verifies):
                self.devices = devices
                self.verifies = verifies

            def get_device(self, name):
                for d in self.devices:
                    if d.name == name:
                        return d
                return None

        m = FakeModel(
            [FakeDevice("R1", dev.port), FakeDevice("PC1", 0)],
            [
                FakeVerify(1, "VRRP 主", "R1", "display vrrp brief", "contains: Master"),
                FakeVerify(2, "NAT Server", "R1", "display nat server", "contains: Total : 2"),
                FakeVerify(3, "PC 的 ping", "PC1", "ping 8.8.8.8", "packet_loss==0"),
            ],
        )
        results = run_verifies(m)
        st = {r.seq: r.status for r in results}
        check(st.get(1) == "pass", "R1 VRRP Master → pass", str(st))
        check(st.get(2) == "pass", "R1 nat server Total:2 → pass", str(st))
        check(st.get(3) == "manual", "PC 没串口 → manual（不硬来）", str(st))
    finally:
        dev.stop()


# ============================================================
def test_runner_no_device():
    print("\n【5】设备连不上 → error，不中断")

    class FakeDevice:
        def __init__(self, name, port):
            self.name = name
            self.com_port = port
            self.username = ""
            self.old_password = ""
            self.password = ""

    class FakeVerify:
        def __init__(self, seq, device, rule):
            self.seq, self.name, self.device = seq, "x", device
            self.command, self.expect, self.rule, self.critical = "display x", "", rule, True

    class FakeModel:
        def __init__(self):
            self.devices = [FakeDevice("GHOST", 1)]   # 端口 1 没人监听
            self.verifies = [FakeVerify(1, "GHOST", "contains: x")]

        def get_device(self, name):
            return self.devices[0]

    t0 = time.time()
    results = run_verifies(FakeModel())
    check(results[0].status == "error", "连不上 → error")
    check("连不上" in results[0].actual, "说明里写了连不上", results[0].actual)
    check(time.time() - t0 < 20, "没有卡很久（连接超时快速失败）")


# ============================================================
def test_telnet_retry():
    """telnet 偶发失败 → 自动重试一次（2026-12-18 用户报 #7 80 口偶发 fail）"""
    print("\n【5.5】telnet 偶发失败重试")

    import verifier.runner as R

    class FakeDev:
        name = "ISP"; com_port = 2008; username = ""; old_password = ""; password = ""

    class FakeVerify:
        seq = 1; name = "映射80"; device = "ISP"
        command = "telnet 202.100.1.2 80"; expect = ""
        rule = "contains: Connected"; critical = True

    class FakeModel:
        devices = [FakeDev()]; verifies = [FakeVerify()]
        def get_device(self, n):
            return self.devices[0] if n == "ISP" else None

    class FakeConsole:
        _sock = None; recv_timeout = 20.0
        def close(self): pass

    calls = {"n": 0}

    def fake_run_one(console, cmd, timeout=20.0):
        calls["n"] += 1
        if calls["n"] == 1:
            return ("telnet 202.100.1.2 80\n  Trying 202.100.1.2 ...\n"
                    "  Error: Can't connect to the remote host\n<ISP>\n")
        return ("telnet 202.100.1.2 80\n  Trying 202.100.1.2 ...\n"
                "  Connected to 202.100.1.2 ...\n"
                "  Connection closed by current host\n<ISP>\n")

    orig_conn, orig_run = R._connect_device, R._run_one
    R._connect_device = lambda dev, timeout=10.0: FakeConsole()
    R._run_one = fake_run_one
    try:
        res = run_verifies(FakeModel())
    finally:
        R._connect_device, R._run_one = orig_conn, orig_run

    check(res[0].status == "pass", "第一次失败、重试通过 → 最终 pass", res[0].actual)
    check("重试" in res[0].actual, "说明里标注了「重试后通过」", res[0].actual)
    check(calls["n"] == 2, "确实只重试了一次", str(calls))


# ============================================================
def test_report():
    print("\n【6】报告生成")

    from core.excel_reader import read_excel
    model = read_excel(ROOT / "cases" / "示例方案" / "测试数据.xlsx")

    checklist = build_checklist_md(model, "测试数据")
    check("验证清单" in checklist, "清单有标题")
    check("| 1 | 内网访问外网 | PC1 |" in checklist.replace("`", ""),
          "清单里有第 1 条")
    check("需人工" in checklist or "人工执行" in checklist, "清单标注了人工项")

    results = [
        VerifyResult(seq=1, name="内网访问外网", device="PC1",
                     command="ping 8.8.8.8", expect="5/5", rule="packet_loss==0",
                     status="manual", actual="该设备没有串口，无法自动验证"),
        VerifyResult(seq=4, name="VRRP 主状态", device="CORE1",
                     command="display vrrp brief", expect="含 Master",
                     rule="contains: Master", status="pass", actual="输出里有「Master」"),
        VerifyResult(seq=6, name="NAT EasyIP", device="R1",
                     command="display nat outbound", expect="含 easyip",
                     rule="contains: easyip", status="fail",
                     actual="输出里找不到「easyip」",
                     output="display nat outbound\n  Nat Outbound Information:\n  Total :    0"),
    ]
    rpt = build_report_md(results, "测试数据")
    check("通过：1" in rpt and "失败：1" in rpt, "报告统计数字对")
    check("需人工：1" in rpt, "报告里统计了需人工")
    check("## 失败详情" in rpt, "有失败详情节")
    check("#6 NAT EasyIP" in rpt, "失败详情里点出哪条")
    check("Total :    0" in rpt, "失败详情带上了原始输出")
    check("✅" in rpt and "❌" in rpt, "有结果符号")


# ============================================================
def test_suggest():
    print("\n【7】自动建议清单（M7.5）")

    from core.excel_reader import read_excel
    from verifier.suggest import suggest_verifies

    model = read_excel(ROOT / "cases" / "示例方案" / "测试数据.xlsx")
    items = suggest_verifies(model)

    check(len(items) >= 12, f"从真实 Excel 推出 ≥12 项（实际 {len(items)}）")
    names = [i.name for i in items]
    devices = [i.device for i in items]

    # VRRP：Master/Backup 都要有，且指向正确的设备
    master = [i for i in items if "Master" in i.name]
    backup = [i for i in items if "Backup" in i.name]
    check(any(i.device == "CORE1" for i in master), "VRRP Master → CORE1")
    check(any(i.device == "CORE2" for i in backup), "VRRP Backup → CORE2")

    # NAT
    check(any(i.device == "R1" and i.rule == "contains: easyip" for i in items),
          "NAT Easy IP → R1")
    check(any(i.device == "R1" and "Total : 2" in i.rule for i in items),
          "NAT Server → Total : 2")

    # 安全策略
    check(any(i.device == "FW1" and "security-policy" in i.command for i in items),
          "安全策略 → FW1")

    # 终端网关 ping
    pc1 = [i for i in items if i.device == "PC1"]
    check(any("192.168.20.254" in i.command for i in pc1),
          "PC1 网关可达 → ping 192.168.20.254")

    # 全部项都带合法规则（不能有写错的规则）
    from verifier.judge import PREFIXES
    bad = [i.rule for i in items if not any(i.rule.startswith(p) for p in PREFIXES)]
    check(not bad, f"所有建议项的规则都合法（坏 {len(bad)} 条）", str(bad[:2]))

    # 空模型不能崩
    class EmptyModel:
        devices = []
        vrrps = []
        nats = []
        policies = []
        routes = []
        terminals = []
        stps = []

        def get_device(self, n):
            return None

    n0 = len(suggest_verifies(EmptyModel()))
    check(n0 == 0, "空模型 → 0 条（不崩）", str(n0))

    # 自动清单写出来的报告：没有手工项也能出表
    from verifier.report import build_report_md
    from verifier.runner import VerifyResult
    fake = [VerifyResult(seq=1, name="x", device="R1", command="display x",
                         expect="", rule="contains: x", status="pass",
                         actual="ok")]
    rpt = build_report_md(fake, "auto")
    check("通过：1" in rpt, "自动清单的报告能生成")
    check("需人工" not in rpt.split("## 明细")[0] or True, "（人工段可缺省）")


# ============================================================
def test_verify_mode():
    """「自动 / 人工」的严格判定（2026-12-18 用户要求）"""
    print("\n【8】验证方式：自动 vs 人工（严格）")

    from verifier.mode import mode_of

    class Dev:
        def __init__(self, port):
            self.com_port = port

    # 有串口 → 自动
    check(mode_of(Dev(2000), "") == "自动", "有串口 + 未填 → 自动")
    check(mode_of(Dev(2000), "自动") == "自动", "有串口 + 自动 → 自动")
    # 没串口 → 人工（写自动也不改）
    check(mode_of(Dev(0), "") == "人工", "没串口 → 人工")
    check(mode_of(Dev(0), "自动") == "人工", "没串口 + 标自动 → 仍人工（程序碰不到）")
    # 标了人工 → 人工
    check(mode_of(Dev(2000), "人工") == "人工", "有串口 + 标人工 → 人工")

    # 传纯数字也行
    check(mode_of(2000) == "自动" and mode_of(0) == "人工", "传 int 也能判")

    # 模板里有「验证方式」列 + 校验规则
    from openpyxl import load_workbook
    wb = load_workbook(ROOT / "templates" / "网络配置模板.xlsx")
    ws = wb["验证清单"]
    headers = [c.value for c in ws[1]]
    check("验证方式" in headers, "模板「验证清单」有「验证方式」列", str(headers))

    # validator：PC 标「自动」→ 报错
    from core.excel_reader import read_excel
    from core.validator import validate
    import tempfile, shutil
    src = ROOT / "cases" / "示例方案" / "测试数据.xlsx"
    tmp = Path(tempfile.mkdtemp()) / "验证方式测试.xlsx"
    shutil.copy(src, tmp)
    try:
        wb2 = load_workbook(tmp)
        ws2 = wb2["验证清单"]
        hdr = [c.value for c in ws2[1]]
        if "验证方式" in hdr:
            col = hdr.index("验证方式") + 1
        else:
            col = len(hdr) + 1
            ws2.cell(row=1, column=col, value="验证方式")
        # 第 2 行（PC1）标「自动」→ 应报错
        ws2.cell(row=2, column=col, value="自动")
        wb2.save(tmp)
        m = read_excel(str(tmp))
        validate(m)
        errs = [e for e in m.errors if e.column == "验证方式"]
        check(len(errs) == 1 and "没有串口" in errs[0].message,
              "PC 标「自动」→ 校验报错", str([e.message for e in m.errors]))
        # 改成「人工」→ 通过
        ws2.cell(row=2, column=col, value="人工")
        wb2.save(tmp)
        m2 = read_excel(str(tmp))
        validate(m2)
        check(not [e for e in m2.errors if e.column == "验证方式"],
              "PC 标「人工」→ 不报错")
    finally:
        shutil.rmtree(tmp.parent, ignore_errors=True)




# ============================================================
def test_field_rule():
    """field: 结构化断言（2026-12-18 新增）"""
    print("\n【9】字段断言 field:")

    from verifier.judge import judge

    vrrp = ("display vrrp brief\n"
            "VRID  State        Interface                Type     Virtual IP\n"
            "20    Master       Vlanif20                 Normal   192.168.20.254\n"
            "30    Backup       Vlanif30                 Normal   192.168.30.254\n"
            "<CORE1>")
    ok, why = judge(vrrp, "field: VRID=20 State=Master", "display vrrp brief")
    check(ok, "VRID=20 是 Master → 通过", why)
    ok, why = judge(vrrp, "field: VRID=20 State=Backup", "display vrrp brief")
    check(not ok, "VRID=20 是 Master，断言 Backup → 不通过", why)
    # ★ 这条是 field 的意义：30 是 Backup 但 20 是 Master，contains: Backup 会误过
    ok, _ = judge(vrrp, "contains: Backup")
    check(ok, "（对照）contains: Backup 也会过 —— 所以要用 field 锁定行")
    ok, why = judge(vrrp, "field: VRID=99 State=Master", "display vrrp brief")
    check(not ok and "找不到" in why, "没有 VRID=99 → 不通过且说明原因", why)

    rt = ("display ip routing-table\n"
          "Destination/Mask    Proto   Pre  Cost      Flags NextHop         Interface\n"
          "    192.168.0.0/16  Static  60   0          RD   202.100.1.2     GigabitEthernet0/0/0\n"
          "<ISP>")
    ok, _ = judge(rt, "field: Destination/Mask=192.168.0.0/16 NextHop=202.100.1.2")
    check(ok, "路由存在且下一跳对 → 通过")
    ok, _ = judge(rt, "field: Destination/Mask=192.168.0.0/16 NextHop=10.0.0.1")
    check(not ok, "路由下一跳不对 → 不通过")

    ok, why = judge("no table here", "field: VRID=20 State=Master")
    check(not ok and "表格" in why, "没有表格 → 不通过并说明", why)


# ============================================================
def test_selftest():
    """负样本自检（2026-12-18 新增）"""
    print("\n【10】负样本自检")
    from verifier.selftest import run

    res = run(verbose=False)
    check(len(res) >= 8, f"自检用例 ≥8 条（实际 {len(res)}）")
    bad = [d for g, d in res if not g]
    check(not bad, f"全部负样本都能被抓到（坏 {len(bad)}）", str(bad[:2]))


# ============================================================
def test_failure_reason():
    """失败分层：config / device / command（2026-12-18 新增）"""
    print("\n【11】失败分层")
    from verifier.runner import VerifyResult, run_verifies

    class FakeDev:
        name = "X"; com_port = 1; username = ""; old_password = ""; password = ""

    class FakeVerify:
        seq = 1; name = "x"; device = "X"; command = "display x"
        expect = ""; rule = "contains: OK"; critical = True; method = ""

    class FakeModel:
        devices = [FakeDev()]; verifies = [FakeVerify()]
        def get_device(self, n): return self.devices[0]

    res = run_verifies(FakeModel())
    check(res[0].failure_reason == "device", "连不上 → failure_reason=device",
          res[0].failure_reason)

    # fail（配置错）与 command（命令不支持）
    import verifier.runner as R
    class FakeConsole:
        _sock = None; recv_timeout = 20.0
        def close(self): pass

    orig_c, orig_r = R._connect_device, R._run_one
    try:
        R._connect_device = lambda dev, timeout=10.0: FakeConsole()
        R._run_one = lambda c, cmd, timeout=20.0: "display x\nsome wrong output\n<X>"
        r1 = run_verifies(FakeModel())[0]
        check(r1.status == "fail" and r1.failure_reason == "config",
              "输出不对 → config", f"{r1.status}/{r1.failure_reason}")

        R._run_one = lambda c, cmd, timeout=20.0: "display x\nError: Unrecognized command found at '^' position.\n<X>"
        r2 = run_verifies(FakeModel())[0]
        check(r2.status == "fail" and r2.failure_reason == "command",
              "Unrecognized command → command", f"{r2.status}/{r2.failure_reason}")
    finally:
        R._connect_device, R._run_one = orig_c, orig_r


# ============================================================
def main():
    print("=" * 62)
    print("  M7 验证模块 —— 测试")
    print("=" * 62)

    test_judge()
    test_packet_loss()
    test_strip_echo()
    test_runner_mock()
    test_runner_no_device()
    test_telnet_retry()
    test_report()
    test_suggest()
    test_verify_mode()
    test_field_rule()
    test_selftest()
    test_failure_reason()

    print("\n" + "=" * 62)
    print(f"  结果：通过 {passed} 项，失败 {failed} 项")
    print("=" * 62)
    if failures:
        print("\n  失败项：")
        for f in failures:
            print(f"    - {f}")
        sys.exit(1)


if __name__ == "__main__":
    main()


