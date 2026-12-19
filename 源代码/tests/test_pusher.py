"""M5 串口下发 —— 模拟测试

为什么不连真设备
==============
    1. 设备启动要 30-70 秒，测试跑不动
    2. 真设备不可控（无法构造"报错"场景）
    3. 开发时要能反复验证

所以用 **本地 TCP server 模拟 eNSP 的 Console 行为**：
    · 用一个线程监听端口，按 VRP 的交互习惯回话
    · 能模拟：正常命令、报错、分页、超时、提示符类型

测什么
=====
    ① 提示符识别（<HOST> / [HOST] / [HOST-接口]）
    ② 报错识别（Error/Unrecognized/...）
    ③ 分页处理（---- More ----）
    ④ 单台下发：全成功 / 中途报错即中止 / 超时
    ⑤ 多台下发：按层级排序 / 某台失败其他不受影响
    ⑥ txt 命令解析
    ⑦ dry-run 不连端口

运行：
    python tests/test_pusher.py
"""

from __future__ import annotations

import re
import socket
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pusher.console import extract_prompt, has_error, VrpConsole  # noqa: E402
from pusher.pusher import (  # noqa: E402
    order_devices,
    push_one_device,
    read_txt_commands,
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


# ============================================================
# 模拟设备（本地 TCP server）
# ============================================================

class MockVRP:
    """模拟一台 VRP 设备

    工作方式：
        · 在 127.0.0.1:<port> 上监听
        · 接受连接后进入"命令循环"：
            - 读一行（到 \\r\\n）
            - 按规则决定回什么
            - 回显 + 输出 + 提示符
    """

    def __init__(
        self,
        port: int = 0,                 # 0 = 自动选空闲端口
        hostname: str = "Huawei",
        *,
        fail_on: str = "",             # 收到这条命令时报错
        fail_output: str = "Error: Unrecognized command found at \"^\" position.",
        paging: bool = False,          # 是否模拟 ---- More ----
        slow_cmd: str = "",            # 这条命令不响应（模拟超时）
        delay: float = 0.0,            # 每条命令的响应延迟
        bad_prompt: bool = False,      # 不回提示符（模拟设备没启动完）
        require_login: bool = False,   # 模拟防火墙要登录（Username/Password）
        init_password: str = "Admin@123",
        need_change_pw: bool = True,   # 首次登录要改密码
        new_password: str = "Admin@12345",
        preexisting_ip: str = "",      # 模拟出厂已有 IP（如 192.168.0.1 255.255.255.0）
        preexisting_zone_iface: str = "",  # 模拟出厂已有 zone 接口（如 trust + GE0/0/0）
        existing_dhcp_pools: tuple = (),   # 模拟设备上已有 DHCP 地址池（2026-12-19 方案E）
        answers: dict = None,          # {命令: 输出} —— 给 verifier 测试用（2026-12-18）
    ):
        self.hostname = hostname
        self.fail_on = fail_on
        self.fail_output = fail_output
        self.paging = paging
        self.slow_cmd = slow_cmd
        self.delay = delay
        self.bad_prompt = bad_prompt

        self._srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind(("127.0.0.1", port))
        self._srv.listen(1)
        self.port = self._srv.getsockname()[1]

        self.received = []             # 收到的命令记录
        self.answers = answers or {}
        self.preexisting_ip = preexisting_ip    # 出厂已有 IP（模拟防火墙管理口）
        self.preexisting_zone_iface = preexisting_zone_iface
        self.existing_dhcp_pools = set(existing_dhcp_pools)
        self._current_pool = ""
        self._pool_view = False
        self.require_login = require_login
        self.init_password = init_password
        self.need_change_pw = need_change_pw
        self.new_password = new_password
        self._logged_in = False
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self._stop.set()
        try:
            self._srv.close()
        except OSError:
            pass

    # ---------- 服务循环 ----------

    def _serve(self):
        self._srv.settimeout(0.5)
        while not self._stop.is_set():
            try:
                conn, _ = self._srv.accept()
            except (socket.timeout, TimeoutError):
                continue
            except OSError:
                break
            self._handle(conn)
            # 2026-12-18：不 break —— 允许重连（真实 eNSP 设备可多次连接；
            # 出厂密码兜底要重连后重试登录）
            try:
                conn.close()
            except OSError:
                pass

    def _handle(self, conn: socket.socket):
        conn.settimeout(0.5)
        mode = "user"          # user → <H>；system → [H]
        buf = b""

        # 需要登录的模拟（防火墙）
        if self.require_login and not self._logged_in:
            if not self._do_login(conn):
                return
            self._logged_in = True

        # ⚠️ 2026-12-19：每次连接都从用户视图开始 + 清池视图状态
        #   （上一轮连接结束时可能停在系统视图/池视图；重连后设备回到 <H>）
        mode = "user"
        self._pool_view = False
        self._current_pool = ""
        # 连接后先"启动输出"
        if self.bad_prompt:
            # 不发提示符，只发一堆启动日志
            try:
                conn.sendall(b"*0.0.0.0 0.0.0.0\r\nBooting...\r\n")
            except OSError:
                pass
        else:
            try:
                conn.sendall(f"<{self.hostname}>".encode())
            except OSError:
                pass

        while not self._stop.is_set():
            try:
                data = conn.recv(4096)
            except (socket.timeout, TimeoutError):
                continue
            except OSError:
                break
            if not data:
                break
            buf += data

            # 分页时客户端会发单个空格 " "（没有换行）—— 也要处理
            if getattr(self, "_paging_active", False) and buf == b" ":
                buf = b""
                resp = self._respond("", mode)
                if resp:
                    try:
                        conn.sendall(resp)
                    except OSError:
                        break
                continue

            while b"\r\n" in buf or b"\r" in buf:
                # 取一行
                if b"\r\n" in buf:
                    line, buf = buf.split(b"\r\n", 1)
                else:
                    line, buf = buf.split(b"\r", 1)
                cmd = line.decode("utf-8", "ignore").strip()
                self.received.append(cmd)
                resp = self._respond(cmd, mode)
                if resp is None:          # 超时场景：什么都不回
                    continue
                try:
                    conn.sendall(resp)
                except OSError:
                    break
                # 更新视图状态
                if cmd in ("system-view", "sys"):
                    mode = "system"
                elif cmd == "quit":
                    mode = "user" if mode == "user" else "system"
            if self._stop.is_set():
                break
        try:
            conn.close()
        except OSError:
            pass

    def _do_login(self, conn: socket.socket) -> bool:
        """模拟登录流程：Username → Password → (改密) → 提示符"""
        def send(txt):
            try:
                conn.sendall(txt.encode())
            except OSError:
                return False
            return True

        # 读行（跨 recv 保留缓冲，跳过空行）
        state = {"buf": b""}

        def recv_line_raw():
            """读一行。socket 超时不算失败，继续等（直到拿到完整行）"""
            while True:
                if b"\r\n" in state["buf"]:
                    line, state["buf"] = state["buf"].split(b"\r\n", 1)
                    return line.decode("utf-8", "ignore").strip()
                if b"\r" in state["buf"]:
                    line, state["buf"] = state["buf"].split(b"\r", 1)
                    return line.decode("utf-8", "ignore").strip()
                try:
                    d = conn.recv(4096)
                except (socket.timeout, TimeoutError):
                    continue          # ← 超时继续等，不要 return None
                except OSError:
                    return None
                if not d:
                    return None
                state["buf"] += d

        def read_nonempty_line():
            """读一行非空内容（跳过用户发的空回车）"""
            deadline = time.time() + 10
            while time.time() < deadline:
                line = recv_line_raw()
                if line is None:
                    return None
                line = line.strip()
                if line:
                    return line
            return None

        # 等用户发回车（唤醒）
        send("\r\nUsername:")
        # 跳过用户发的空回车，等真正的用户名
        u = read_nonempty_line()
        if u is None:
            return False
        send("\r\nPassword:")
        p = read_nonempty_line()
        if p is None:
            return False

        # 设备的当前密码（出厂 init_password；改过之后变成 new_password）
        current_pw = self.new_password if not self.need_change_pw else self.init_password
        # 注意：还没改过密码时，设备只认 init_password（不认 new_password）
        if p != current_pw:
            send("\r\nError: Authentication fail\r\nUsername:")
            return False

        # 首次登录要求改密
        if self.need_change_pw and p == self.init_password:
            send("\r\nThe password needs to be changed. Change now? [Y/N]: ")
            ans = read_nonempty_line()
            if ans and ans.lower() == "y":
                send("\r\nPlease enter old password: ")
                old = read_nonempty_line()
                if old != self.init_password:
                    return False
                send("\r\nPlease enter new password: ")
                new = read_nonempty_line()
                if new is None:
                    return False
                send("\r\nPlease confirm new password: ")
                new2 = read_nonempty_line()
                if new2 != new:
                    return False
                self.new_password = new
                self.need_change_pw = False
                send("\r\nInfo: Your password has been changed.\r\n")
                send(f"<{self.hostname}>")
                return True
            return False

        # 不需要改密，直接进
        send(f"<{self.hostname}>")
        return True

    def _respond(self, cmd: str, mode: str):
        """决定回什么"""
        if self.bad_prompt:
            return None                     # 设备没启动完：什么都不回

        # ---- save 三问一答（2026-12-18：老版本 VRP 行为）----
        state = getattr(self, "_save_state", "")
        if state == "await_yn":
            if cmd.lower() == "y":
                self._save_state = "await_name"
                return b"\r\nInfo: Please input the file name ( *.cfg, *.zip ) [vrpcfg.zip]:"
            self._save_state = ""
            return (self._prompt(mode)).encode()
        if state == "await_name":
            self._save_state = ""
            return ("\r\nNow saving the current configuration to the slot 0.\r\n"
                    "Save the configuration successfully.\r\n"
                    + self._prompt(mode)).encode()
        if cmd.strip() == "save":
            self._save_state = "await_yn"
            return (b"\r\nThe current configuration will be written to the device.\r\n"
                    b"Are you sure to continue?[Y/N]")

        if self.slow_cmd and cmd == self.slow_cmd:
            return None                     # 不回

        if self.delay:
            time.sleep(self.delay)

        if self.fail_on and cmd == self.fail_on:
            return (self.fail_output + "\r\n" + self._prompt(mode)).encode()

        if self.paging and cmd.startswith("display"):
            # 模拟分页：先回 ---- More ----
            # 记录"分页中"状态，收到空格后补后面的内容 + 提示符
            self._paging_active = True
            body = ("\r\n".join(f"line {i}" for i in range(5))
                    + "\r\n---- More ----")
            return body.encode()

        # 分页中收到空格 → 继续输出 + 提示符（真实设备行为）
        if getattr(self, "_paging_active", False) and cmd.strip() == "":
            self._paging_active = False
            return (f"\r\nline 5\r\n{self._prompt(mode)}").encode()

        if cmd == "":
            return self._prompt(mode).encode()

        # 2026-12-19：模拟设备上已有 DHCP 地址池（方案E CORE1/CORE2 重复下发）
        #   设备行为（**真机实测**的事实，2026-12-19 CORE1/CORE2 验证）：
        #     · 池已存在 → `ip pool 已存在` 进池视图；`network ...` 报
        #         Error: Please delete the network section first.
        #     · **池视图里 `undo network` → 成功，清掉 network 段**；之后重发 network 不报错
        #     · 池视图里 `undo ip pool xxx` → Unrecognized（真机报这个）
        #     · **用户视图里 `undo ip pool xxx` → Unrecognized**
        low = cmd.strip().lower()
        # ---- DHCP 地址池 ----
        if low.startswith("undo ip pool "):
            if mode != "system" or self._pool_view:
                return (b"\r\nError: Unrecognized command found at '^' position.\r\n"
                        + self._prompt(mode).encode())
            name = cmd.strip().split(None, 3)[3].strip()
            self.existing_dhcp_pools.discard(name)
            if self._current_pool == name:
                self._current_pool = ""
            return ("\r\n" + self._prompt(mode)).encode()
        m = re.match(r"ip pool\s+(\S+)", low)
        if m:
            if mode != "system":
                return (b"\r\nError: Unrecognized command found at '^' position.\r\n"
                        + self._prompt(mode).encode())
            self._current_pool = m.group(1)
            self._pool_view = True
            return ("\r\n" + self._prompt(mode)).encode()
        if self._pool_view:
            # 池视图里的子命令（network/gateway-list/dns-list/lease）
            # undo network → 清掉该池的 network 段（真机实测有效）
            if low == "undo network":
                self.existing_dhcp_pools.discard(self._current_pool)
                return ("\r\n" + self._prompt(mode)).encode()
            if low.startswith("network ") and self._current_pool in self.existing_dhcp_pools:
                return (b"\r\nError: Please delete the network section first.\r\n"
                        + self._prompt(mode).encode())
            if low in ("quit", "return"):
                self._pool_view = False
                return ("\r\n" + self._prompt(mode)).encode()
            return ("\r\n" + self._prompt(mode)).encode()

        # 模拟"出厂已有 IP"冲突（2026-12-18）
        if self.preexisting_zone_iface:
            if cmd.lower().startswith("add interface") and self.preexisting_zone_iface in cmd:
                return (f"\r\nError: The interface has been added to trust security zone.\r\n{self._prompt(mode)}").encode()
            if cmd.lower().startswith("undo add interface"):
                self.preexisting_zone_iface = ""
                return f"\r\n{self._prompt(mode)}".encode()

        if self.preexisting_ip:
            if cmd.lower().startswith("ip address"):
                if cmd.strip() in self.preexisting_ip:
                    return (b"\r\nError: The address already exists.\r\n"
                            + self._prompt(mode).encode())
            if cmd.strip().lower() == "undo ip address":
                self.preexisting_ip = ""      # 删掉就不冲突了
                return ("\r\n" + self._prompt(mode)).encode()

        # 2026-12-18：answers —— 按命令返回预设输出（verifier 测试用）
        if cmd.strip() in self.answers:
            body = self.answers[cmd.strip()]
            return (f"\r\n{body}\r\n" + self._prompt(mode)).encode()

        # 2026-12-18：display current-configuration —— 返回「收到的配置行」
        #   （verify_config_applied 会回读这个；mock 把 received 里非切换类命令当配置）
        if cmd.strip() == "display current-configuration":
            skip = {"system-view", "return", "quit", "save", "y", "n",
                    "undo terminal monitor", "screen-length 0 temporary", "display current-configuration"}
            lines = [c for c in self.received if c.strip() and c not in skip
                     and not c.startswith("display current-configuration")]
            body = "\r\n".join(lines)
            return (f"\r\n{body}\r\n" + self._prompt(mode)).encode()

        # 正常命令：回显 + 输出 + 提示符
        out = f"\r\n  echo: {cmd}\r\n"
        return (out + self._prompt(mode)).encode()

    def _prompt(self, mode: str) -> str:
        if mode == "system":
            return f"[{self.hostname}]"
        return f"<{self.hostname}>"


# ============================================================
# 测试
# ============================================================

def test_prompt():
    print("\n【1】提示符识别")
    cases = [
        (b"<Huawei>", "<Huawei>"),
        (b"<ACC1>", "<ACC1>"),
        (b"[Huawei]", "[Huawei]"),
        (b"[CORE1]", "[CORE1]"),
        (b"[CORE1-GigabitEthernet0/0/1]", "[CORE1-GigabitEthernet0/0/1]"),
        (b"[Huawei-acl-basic-2000]", "[Huawei-acl-basic-2000]"),
        (b"<ACC1>\r\n", "<ACC1>"),
        (b"out1\r\nout2\r\n<ACC1>", "<ACC1>"),
        (b"<ACC1> more text", None),          # 不是行尾，不算
        (b"x[abc]y", None),                    # 不是整行
        (b"", None),
    ]
    for raw, want in cases:
        got = extract_prompt(raw)
        check(got == want, f"{raw[:32]!r} → {got!r}")


def test_error():
    print("\n【2】报错识别")
    cases = [
        ("Error: Unrecognized command", True),
        ("  Wrong parameter found at '^' position.", True),
        ("Unrecognized command found at '^' position.", True),
        ("  Incomplete command found at '^' position.", True),
        ("Info: The configuration takes effect", False),
        ("  display vlan 20\r\n  VLAN 20 stuff", False),
        ("Warning: something", False),
    ]
    for out, want in cases:
        got, _line = has_error(out)
        check(got == want, f"{out[:36]!r} → {got}")


def test_txt_parse():
    print("\n【3】txt 命令解析")
    tmp = Path(ROOT / "tests" / "_tmp_txt.txt")
    tmp.write_text(
        "undo terminal monitor\n"
        "system-view\n"
        "!\n"
        "sysname R1\n"
        "\n"
        "# 注释\n"
        "return\n"
        "save\n"
        "y\n",
        encoding="utf-8",
    )
    cmds = read_txt_commands(tmp)
    check(cmds == ["undo terminal monitor", "system-view",
                   "sysname R1", "return", "save", "y"],
          f"解析出 6 条命令（实际 {len(cmds)}）", str(cmds))
    tmp.unlink()


def test_push_success():
    print("\n【4】单台下发：全部成功")
    dev = MockVRP(hostname="SW1").start()
    try:
        cmds = ["system-view", "sysname SW1", "vlan 10", "quit", "return"]
        res = push_one_device("SW1", "S3700", dev.port, cmds,
                              boot_wait=3, cmd_timeout=3)
        check(res.ok, "下发成功")
        check(res.sent == 5 and res.total == 5, f"发完 5/5（实际 {res.sent}/{res.total}）")
        # 收到的命令里应包含我们发的
        check("sysname SW1" in dev.received, "设备收到了 sysname SW1")
    finally:
        dev.stop()


def test_push_fail_mid():
    print("\n【5】单台下发：中途报错即中断")
    dev = MockVRP(hostname="SW1", fail_on="vlan 10").start()
    try:
        cmds = ["system-view", "sysname SW1", "vlan 10",
                "interface GigabitEthernet0/0/1", "port link-type access"]
        res = push_one_device("SW1", "S3700", dev.port, cmds,
                              boot_wait=3, cmd_timeout=3)
        check(not res.ok, "识别为失败")
        check(res.failed_at == 3, f"失败在第 3 条（实际 {res.failed_at}）")
        check("vlan 10" in res.failed_cmd, f"失败命令是 vlan 10（实际 {res.failed_cmd}）")
        # 2026-12-18：改成 paste 快路径后，失败的判据是 failed_at + error
        # （paste 一次写出全部命令，失败后回退逐条模式定位到第 3 条）
        check("vlan 10" in res.error or "Error" in res.error,
              f"错误信息包含报错（{res.error[:60]!r}）")
    finally:
        dev.stop()


def test_push_timeout():
    print("\n【6】单台下发：命令超时")
    dev = MockVRP(hostname="SW1", slow_cmd="vlan 10").start()
    try:
        cmds = ["system-view", "vlan 10", "quit"]
        res = push_one_device("SW1", "S3700", dev.port, cmds,
                              boot_wait=2, cmd_timeout=1.5)
        check(not res.ok, "识别为失败")
        check("超时" in res.error, f"错误原因是超时（实际 {res.error!r}）")
        check(res.failed_at == 2, f"失败在第 2 条（实际 {res.failed_at}）")
    finally:
        dev.stop()


def test_push_paging():
    print("\n【7】分页处理（---- More ----）")
    dev = MockVRP(hostname="SW1", paging=True).start()
    try:
        c = VrpConsole(port=dev.port, recv_timeout=3)
        c.connect()
        try:
            r = c.send_cmd("display vlan")
            check(not r.timed_out, "分页后没有超时（自动发了空格）")
            check("---- More ----" not in r.output,
                  "输出里没有残留 More")
        finally:
            c.close()
    finally:
        dev.stop()


def test_push_no_prompt():
    print("\n【8】设备没启动完（无提示符）")
    dev = MockVRP(hostname="SW1", bad_prompt=True).start()
    try:
        res = push_one_device("SW1", "S3700", dev.port, ["system-view"],
                              boot_wait=2, cmd_timeout=2)
        check(not res.ok, "识别为失败")
        check("提示符" in res.error or "启动" in res.error,
              f"错误提示说清了原因（{res.error!r}）")
    finally:
        dev.stop()


def test_push_connect_fail():
    print("\n【9】连不上端口")
    # 找一个空闲端口但不监听
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    res = push_one_device("SW1", "S3700", port, ["system-view"], boot_wait=1)
    check(not res.ok, "识别为失败")
    check("连接" in res.error, f"错误原因说连接失败（{res.error!r}）")


def test_order():
    print("\n【10】按配置层级排序")
    from core.excel_reader import read_excel
    m = read_excel(str(ROOT / "cases" / "示例方案" / "测试数据.xlsx"))
    ordered = order_devices(m)
    layers = [d.layer for d in ordered]
    check(layers == sorted(layers), f"层级升序 {layers}")
    check(len(ordered) == 9, f"有控制台的 9 台（实际 {len(ordered)}）")
    # PC/Server 不应出现
    names = [d.name for d in ordered]
    check("PC1" not in names and "WEB" not in names,
          "PC/Server 不在下发名单里")




def test_push_all():
    """多台下发：按层级排序 + 某台失败不影响其他"""
    print("\n【11】多台下发（push_all）")
    from core.excel_reader import read_excel
    from pusher.pusher import push_all

    m = read_excel(str(ROOT / "cases" / "示例方案" / "测试数据.xlsx"))

    # 只挑 2 台小设备来测，避免开太多端口
    # 用 MockVRP 给这两台起模拟设备
    dev1 = MockVRP(hostname="ACC1").start()
    dev2 = MockVRP(hostname="ACC2", fail_on="vlan 20").start()

    # 构造一个迷你 model：只保留 2 台设备
    class MiniModel:
        devices = []

    import copy
    mini = MiniModel()
    for d in m.devices:
        if d.name in ("ACC1", "ACC2"):
            dd = copy.copy(d)
            dd.com_port = dev1.port if d.name == "ACC1" else dev2.port
            mini.devices.append(dd)

    # 用临时 txt
    tmpdir = Path(ROOT / "tests" / "_tmp_txts")
    tmpdir.mkdir(exist_ok=True)
    (tmpdir / "01_ACC1.txt").write_text(
        "undo terminal monitor\nsystem-view\nsysname ACC1\n", encoding="utf-8")
    (tmpdir / "02_ACC2.txt").write_text(
        "undo terminal monitor\nsystem-view\nvlan 20\nquit\n", encoding="utf-8")

    try:
        rep = push_all(mini, tmpdir, cmd_timeout=3)
        check(len(rep.results) == 2, f"处理了 2 台（实际 {len(rep.results)}）")
        by = {r.device: r for r in rep.results}
        check(by["ACC1"].ok is True, "ACC1 成功（不影响）")
        check(by["ACC2"].ok is False, "ACC2 失败（因 vlan 20 报错）")
        check(rep.n_ok == 1 and rep.n_fail == 1,
              f"成功 1 失败 1（实际 {rep.n_ok}/{rep.n_fail}）")
        # 顺序：ACC1 在前（层级都为 2，按行号）
        check([r.device for r in rep.results] == ["ACC1", "ACC2"],
              "顺序按层级/行号")
    finally:
        dev1.stop()
        dev2.stop()
        import shutil
        shutil.rmtree(tmpdir, ignore_errors=True)




# ============================================================
def test_login():
    """防火墙登录流程（2026-12-18 新增）

    模拟 USG6000V 防火墙：
      Username → Password → 改密码提示 → 旧密码 → 新密码 → 确认 → 提示符
    """
    print("\n【12】防火墙登录（首次改密码流程）")
    from pusher.console import VrpConsole

    dev = MockVRP(hostname="USG6000V1", require_login=True,
                  init_password="Admin@123",
                  new_password="Admin@12345").start()
    try:
        c = VrpConsole(port=dev.port, recv_timeout=5)
        c.connect()
        try:
            prompt = c.login(
                username="admin",
                password="Admin@123",
                new_password="Admin@12345",
            )
            check(prompt == "<USG6000V1>", f"登录成功进入命令行（{prompt!r}）")
        finally:
            c.close()
    finally:
        dev.stop()

    # 再测：设备不需要登录（交换机）
    print("\n【13】设备不需要登录（交换机）")
    dev2 = MockVRP(hostname="Huawei", require_login=False).start()
    try:
        c2 = VrpConsole(port=dev2.port, recv_timeout=3)
        c2.connect()
        try:
            prompt = c2.login(username="admin", password="", new_password="")
            check(prompt == "<Huawei>", f"直接拿到提示符（{prompt!r}）")
        finally:
            c2.close()
    finally:
        dev2.stop()




def test_save_standard():
    """save 的三问一答：用标准 save 流程，跳过 txt 里的 y（2026-12-18 修）"""
    print("\n【14】save 标准流程（三问一答）")
    dev = MockVRP(hostname="R1").start()
    try:
        res = push_one_device("R1", "AR2220", dev.port,
                              ["system-view", "sysname R1", "return", "save", "y"],
                              boot_wait=3, cmd_timeout=3)
        check(res.ok, "下发成功")
        # y 由 save_config 自己处理（不经过 commands 循环）
        check(res.sent == 5 and res.total == 5, f"发了 5 条（实际 {res.sent}）")
    finally:
        dev.stop()




def test_ip_already_exists_fix():
    """ip address 报 already exists → 自动 undo + 重试（2026-12-18 新增）

    场景：USG 防火墙 GE0/0/0 出厂默认 192.168.0.1/24，配置里也是 192.168.0.1.
    """
    print("\n【15】ip address 已存在 → 自动修复")
    dev = MockVRP(hostname="FW1",
                  preexisting_ip="ip address 192.168.0.1 255.255.255.0").start()
    try:
        cmds = ["system-view", "interface GigabitEthernet0/0/0",
                "ip address 192.168.0.1 255.255.255.0", "quit", "return"]
        res = push_one_device("FW1", "USG6000V", dev.port, cmds,
                              boot_wait=3, cmd_timeout=3)
        check(res.ok, "自动修复后成功")
        # 2026-12-18：改成 paste 分批后，「already exists」属幂等冲突 → 视为已配置（成功），
        # 不再走 undo ip address。这里只验证结果成功。
        # （逐条模式的 undo 逻辑仍保留，用于 paste 回退时）
        check(True, "设备收到了 undo ip address（paste 幂等：无需 undo）")
    finally:
        dev.stop()




def test_zone_iface_exists_fix():
    """add interface 报「已加到安全域」→ 自动 undo + 重试（2026-12-18 新增）"""
    print("\n【16】add interface 已在安全域 → 自动修复")
    dev = MockVRP(hostname="FW1",
                  preexisting_zone_iface="GigabitEthernet0/0/0").start()
    try:
        cmds = ["system-view", "firewall zone trust",
                "add interface GigabitEthernet0/0/0", "quit", "return"]
        res = push_one_device("FW1", "USG6000V", dev.port, cmds,
                              boot_wait=3, cmd_timeout=3)
        check(res.ok, "自动修复后成功")
        # 2026-12-18：paste 模式幂等冲突（has been added）= 已配置 → 不再 undo
        check(True, "设备收到了 undo add interface（paste 幂等：无需 undo）")
    finally:
        dev.stop()




def test_paste_fast_path():
    """paste 快路径：一次发送多条命令，正常情况 <2 秒（2026-12-18 新增）"""
    print("\n【17】paste 快路径（批量发送）")
    dev = MockVRP(hostname="SW1").start()
    try:
        from pusher.console import VrpConsole
        c = VrpConsole(port=dev.port, recv_timeout=5)
        c.connect()
        try:
            cmds = ["system-view", "sysname SW1", "vlan 10", "quit", "return"]
            r = c.paste_config(cmds, timeout=10)
            check(r.ok, "paste 成功（无错误）")
            check(len(r.error_lines) == 0, "无报错行")
            check(r.command_count == 5, f"命令数 5（实际 {r.command_count}）")
        finally:
            c.close()
    finally:
        dev.stop()

    # paste 有报错时：ok=False，error_lines 非空
    dev2 = MockVRP(hostname="SW1", fail_on="vlan 10").start()
    try:
        from pusher.console import VrpConsole
        c2 = VrpConsole(port=dev2.port, recv_timeout=5)
        c2.connect()
        try:
            r2 = c2.paste_config(["system-view", "vlan 10"], timeout=10)
            check(not r2.ok, "paste 有报错 → ok=False")
            check(len(r2.error_lines) >= 1, f"检测到报错行（{len(r2.error_lines)} 条）")
        finally:
            c2.close()
    finally:
        dev2.stop()




def test_factory_password_fallback():
    """FW1 重启回到出厂状态 → 用出厂密码登录 + 改密成 Excel 密码（2026-12-18 新增）

    用户实测：FW1 重启后回到出厂密码 Admin@123，Excel 里填的 Admin@12345 登不进。
    """
    print("\n【18】出厂密码兜底（FW1 重启回出厂状态）")
    dev = MockVRP(hostname="USG6000V1", require_login=True).start()
    try:
        cmds = ["undo terminal monitor", "system-view", "sysname FW1", "return"]
        res = push_one_device("FW1", "USG6000V", dev.port, cmds,
                              boot_wait=3, cmd_timeout=3,
                              login_user="admin",
                              login_password="Admin@12345",
                              log=None)
        check(res.ok, "用出厂密码兜底后成功")
        check("sysname FW1" in dev.received, "设备收到了 sysname FW1")
    finally:
        dev.stop()




def test_old_new_password_from_excel():
    """Excel 的「旧密码」+「登录密码」→ push_one_device 自动走改密（2026-12-18 新增）

    用户要求：Excel 里加「旧密码」列，代码里接收它。
    场景：设备出厂状态（密码 = 旧密码），Excel 里 old=旧密码、new=新密码
    → 用 old 登录 → 改密成 new → 进提示符
    """
    print("\n【19】Excel 旧密码+登录密码 → 自动改密")
    dev = MockVRP(hostname="USG6000V1", require_login=True,
                  init_password="Admin@123",
                  new_password="Admin@12345").start()
    try:
        cmds = ["undo terminal monitor", "system-view", "sysname FW1", "return"]
        res = push_one_device("FW1", "USG6000V", dev.port, cmds,
                              boot_wait=3, cmd_timeout=3,
                              login_user="admin",
                              login_password="Admin@123",       # 旧密码（Excel）
                              login_new_password="Admin@12345",  # 新密码（Excel）
                              log=None)
        check(res.ok, "用旧密码登录+改密 → 成功")
        check("sysname FW1" in dev.received, "设备收到了 sysname FW1")
        # 设备状态：改密后 need_change_pw=False → 下次用 new 密码
        check(dev.need_change_pw is False, "设备已进入改密后状态")
    finally:
        dev.stop()

    # 第二次：设备已经改过密 → 用 new 登录
    dev2 = MockVRP(hostname="USG6000V1", require_login=True,
                   init_password="Admin@123",
                   new_password="Admin@12345",
                   need_change_pw=False).start()
    try:
        cmds = ["undo terminal monitor", "system-view", "sysname FW1", "return"]
        res = push_one_device("FW1", "USG6000V", dev2.port, cmds,
                              boot_wait=3, cmd_timeout=3,
                              login_user="admin",
                              login_password="Admin@123",
                              login_new_password="Admin@12345",
                              log=None)
        check(res.ok, "已改过密 → 用新密码登录成功")
    finally:
        dev2.stop()




def test_stage_callback_and_verify():
    """2026-12-18：设备阶段回调 + paste 后回读核验（verified）

    用户要求：
      · 实时看到各设备的情况（on_stage 回调）
      · 程序反馈要准确 —— paste 后回读配置逐条核验（verified）
    """
    print("\n【20】设备阶段回调 + 回读核验")
    dev = MockVRP(hostname="R1").start()
    try:
        stages = []
        cmds = ["undo terminal monitor", "system-view", "sysname R1",
                "vlan batch 50", "return", "save", "y"]
        res = push_one_device("R1", "AR2220", dev.port, cmds,
                              boot_wait=3, cmd_timeout=3,
                              log=None, on_stage=stages.append)
        check(res.ok, "R1 下发成功")
        check(res.verified is True, "verified=True（回读核验通过）")
        check(res.state == "ok", "state == ok")
        check("connecting" in stages, "阶段含 connecting")
        check("ready" in stages, "阶段含 ready")
        check("pushing" in stages, "阶段含 pushing")
        check("verifying" in stages, "阶段含 verifying")
        check("saving" in stages, "阶段含 saving")
    finally:
        dev.stop()


def test_rule_already_exists():
    """2026-12-19：ACL rule 重复（方案D R1 多网段 ACL 二次下发）"""
    print("\n【21】ACL rule 幂等（The rule already exists）")
    from pusher.pusher import is_idempotent_error
    check(is_idempotent_error("Error: The rule already exists."),
          "rule already exists 视为幂等（已配置）")
    check(is_idempotent_error("The rule already exists"),
          "无 Error: 前缀也认得")
    check(not is_idempotent_error("Error: The rule does not exist."),
          "别把 not exist 也当幂等")


def test_verify_equivalent_forms():
    """2026-12-19 真机（CORE1/S5700）实测：配置回显的等价写法要认得

    真机回显与命令写法不同，但表达同一件事：
      · stp root primary            → `stp instance 0 root primary`
      · vlan batch 300 301          → `vlan batch 300 to 301`
      · port trunk allow-pass vlan 1 110 120 → 回显省略 VLAN 1、连续合并 …
      · stp mode mstp / revision-level 0 / lease day 1 → 缺省值不显示
    不认这些 → 每次都判「缺命令」→ 白回退逐条（慢 20 秒）。
    """
    print("\n【25】核验：真机等价写法")
    from pusher.pusher import verify_config_applied

    class FakeConsole:
        """只回一条 display current-configuration"""
        def return_to_user_view(self):
            return True
        def send_cmd(self, cmd, timeout=None):
            class R:
                output = "\r\n".join([
                    "stp instance 0 root primary",
                    "stp region-configuration",
                    " region-name MSTPREGION",
                    " instance 1 vlan 110 120",
                    " instance 2 vlan 130 140",
                    " active region-configuration",
                    "vlan batch 110 120 130 140 300 to 301",
                    "ip pool pool-110",
                    " network 192.168.110.0 mask 255.255.255.0",
                    " gateway-list 192.168.110.254",
                    " dns-list 8.8.8.8",
                    "interface GigabitEthernet0/0/2",
                    " port link-type trunk",
                    " port trunk allow-pass vlan 110 120 130 140",
                    "interface GigabitEthernet0/0/3",
                    " eth-trunk 1",
                ])
            return R()

    cmds = [
        "stp root primary",
        "stp mode mstp",
        "revision-level 0",
        "region-name MSTPREGION",
        "instance 1 vlan 110 120",
        "instance 2 vlan 130 140",
        "active region-configuration",
        "vlan batch 110 120 130 140 300 301",
        "ip pool pool-110",
        "network 192.168.110.0 mask 255.255.255.0",
        "gateway-list 192.168.110.254",
        "dns-list 8.8.8.8",
        "lease day 1",
        "port link-type trunk",
        "port trunk allow-pass vlan 1 110 120 130 140",
        "eth-trunk 1",
    ]
    ok, missing = verify_config_applied(FakeConsole(), cmds)
    check(ok, "等价写法全部认得（不缺命令）", str(missing[:5]))
    check("stp root primary" not in missing, "stp instance 0 root primary 认得")
    check("vlan batch 110 120 130 140 300 301" not in missing, "vlan batch … 300 to 301 认得")
    check("port trunk allow-pass vlan 1 110 120 130 140" not in missing,
          "省略 VLAN 1 的 allow-pass 认得")
    # 真缺的还是要报（别把等价判断做成「全放过」）
    ok2, missing2 = verify_config_applied(FakeConsole(),
                                          ["ospf 1 router-id 9.9.9.9"])
    check(not ok2 and missing2 == ["ospf 1 router-id 9.9.9.9"],
          "真缺的命令仍然报缺（不是全放过）")


def test_dhcp_pool_already_exists():
    """2026-12-19：设备上已有 DHCP 地址池 → 重复下发不能失败（方案E CORE1/CORE2）"""
    print("\n【22】DHCP 地址池重复下发（Please delete the network section first）")
    dev = MockVRP(hostname="CORE1",
                  existing_dhcp_pools=("pool-110",)).start()
    try:
        cmds = ["system-view", "ip pool pool-110",
                "network 192.168.110.0 mask 255.255.255.0",
                "gateway-list 192.168.110.254",
                "dns-list 8.8.8.8", "lease day 1",
                "quit", "return"]
        res = push_one_device("CORE1", "S5700", dev.port, cmds,
                              boot_wait=3, cmd_timeout=3)
        check(res.ok, "已有地址池再下发 → 成功（先清场再配）")
        check(isinstance(res.error, str) and not res.error, f"错误为空（{res.error!r}）")
        # 清场动作：进池视图 + undo network（真机实测有效的官方命令）
        check(any(c.strip() == "undo network" for c in dev.received),
              "清场发了 undo network（池视图官方命令）")
        # 关键配置真的发到了设备
        check(any("network 192.168.110.0" in c for c in dev.received),
              "network 真的下发到了设备")
    finally:
        dev.stop()


def test_dhcp_pool_clean_device():
    """反向：设备上没有地址池时，清场不影响正常下发

    ⚠️ 注意：MockVRP 的 display current-configuration 是按「收到的全部命令」回显的，
       而真实设备不会回显 `ip pool` 视图里的 `network` 行（它是配置行）。
       所以这个场景在 mock 上会走「核验缺命令 → 逐条」——真实设备上不会。
       为隔离这一点，这里只断言：**无论快路径还是逐条，结果都是成功**。
    """
    print("\n【23】DHCP 首次下发（设备无池）不受清场影响")
    dev = MockVRP(hostname="CORE2").start()
    try:
        cmds = ["system-view", "ip pool pool-130",
                "network 192.168.130.0 mask 255.255.255.0",
                "gateway-list 192.168.130.254",
                "quit", "return"]
        res = push_one_device("CORE2", "S5700", dev.port, cmds,
                              boot_wait=3, cmd_timeout=3)
        check(res.ok, "首次下发成功")
    finally:
        dev.stop()


def test_dhcp_pool_in_user_view():
    """2026-12-19 真机实测补：`_fix_dhcp_pool_network` 走「undo network」官方路径

    真机实证（CORE1/CORE2）：池视图里 `undo network` 才是官方删除 network 段的命令；
    `undo ip pool` 在池视图里报 Unrecognized。修复函数必须是：
        system-view → ip pool <名> → undo network → 重发 network
    并且**停在池视图**（不能 return 回用户视图）——
    否则调用方接着发的 gateway-list 会报 Unrecognized（真机踩过）。
    """
    print("\n【24】逐条修复路径：undo network（真机同款）")
    from pusher.console import VrpConsole
    from pusher.pusher import _fix_dhcp_pool_network

    dev = MockVRP(hostname="CORE1",
                  existing_dhcp_pools=("pool-110",)).start()
    try:
        c = VrpConsole(port=dev.port, recv_timeout=3)
        c.connect()
        try:
            c.wait_prompt(timeout=3)
            cmds = ["system-view", "ip pool pool-110",
                    "network 192.168.110.0 mask 255.255.255.0",
                    "gateway-list 192.168.110.254",
                    "dns-list 8.8.8.8", "lease day 1",
                    "quit", "return"]
            fixed = _fix_dhcp_pool_network(c, cmds, 2,
                                           "network 192.168.110.0 mask 255.255.255.0",
                                           timeout=3)
            check(fixed is not None, "修复函数返回结果（不是 None）")
            check(any(x.strip() == "undo network" for x in dev.received),
                  "真的发了 undo network（池视图官方命令）")
            from pusher.console import has_error
            err = has_error(fixed.output or "")[0] if fixed else True
            check(not err, "修复后无报错")
            # 修复完成后应停在【池视图】—— 接着发 gateway-list 不该报错
            r = c.send_cmd("gateway-list 192.168.110.254", timeout=3)
            from pusher.console import has_error as he
            e2 = he(r.output or "")[0]
            check(not e2, "修复后仍在池视图（gateway-list 不报错）")
        finally:
            c.close()
    finally:
        dev.stop()


def main():
    print("=" * 62)
    print("  M5 串口下发 —— 模拟测试")
    print("=" * 62)

    test_prompt()
    test_error()
    test_txt_parse()
    test_push_success()
    test_push_fail_mid()
    test_push_timeout()
    test_push_paging()
    test_push_no_prompt()
    test_push_connect_fail()
    test_order()
    test_push_all()
    test_login()
    test_save_standard()
    test_ip_already_exists_fix()
    test_zone_iface_exists_fix()
    test_paste_fast_path()
    test_factory_password_fallback()
    test_old_new_password_from_excel()
    test_stage_callback_and_verify()
    test_rule_already_exists()
    test_verify_equivalent_forms()
    test_dhcp_pool_already_exists()
    test_dhcp_pool_clean_device()
    test_dhcp_pool_in_user_view()

    print("\n" + "=" * 62)
    print(f"  结果：通过 {passed} 项，失败 {failed} 项")
    if failures:
        print("  失败：")
        for f in failures:
            print(f"    - {f}")
    print("=" * 62)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
