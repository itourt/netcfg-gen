"""按验证清单逐条跑设备，把输出交给 judge 判

这里只管「怎么执行」和「结果长什么样」，判定规则都在 judge.py 里。

两种条目：
  · 网络设备（有串口）—— 连上、发命令、拿输出
  · PC —— 没有 console，程序够不着。不硬来，直接标「交给人」

PC 那条为什么不做「代 ping」：
  从 CORE1 用 `ping -a 192.168.20.10 8.8.8.8` 看起来像 PC1 在 ping，
  其实源地址是网关侧的，测不到 PC 网卡、VLAN 入口、ARP 这一串。
  报告里写「通过」是骗人。老老实实写「需人工」，把命令给出来。
"""

from __future__ import annotations

import re
import socket
import time
from dataclasses import dataclass
from typing import Callable, List, Optional

from pusher.console import VrpConsole
from pusher.pusher import USG6000V_FACTORY_PASSWORD

from .judge import judge
from .mode import mode_of


@dataclass
class VerifyResult:
    """一条验证项的结果"""
    seq: int = 0
    name: str = ""
    device: str = ""
    command: str = ""
    expect: str = ""
    rule: str = ""
    critical: bool = True

    status: str = ""          # pass / fail / manual（PC）/ error（连不上、超时）
    actual: str = ""          # 一句话：判定的结果（或无法执行的原因）
    output: str = ""          # 命令完整输出（给失败详情用）
    elapsed: float = 0.0
    failure_reason: str = ""  # 2026-12-18 失败分层：config / device / command / ""


def _connect_device(dev, timeout: float = 10.0) -> VrpConsole:
    """连上一台设备（含防火墙登录）

    这里不重复造轮子：连接、等提示符、登录失败重试的几种情况
    都跟 pusher 里那套一样。防火墙的账号密码在 Excel 设备清单里。
    """
    port = int(dev.com_port)
    console = VrpConsole(port=port, connect_timeout=5.0, recv_timeout=timeout)
    console.connect()

    prompt = console.wait_prompt(timeout=10.0)
    if prompt is None:
        r = console.send_cmd("", timeout=5.0)
        prompt = r.prompt

    if prompt is None:
        # 防火墙之类要登录的
        user = (getattr(dev, "username", "") or "").strip()
        old_pw = (getattr(dev, "old_password", "") or "").strip()
        new_pw = (getattr(dev, "password", "") or "").strip()
        if user:
            prompt = console.login(username=user, password=old_pw or new_pw)
            if prompt is None and new_pw and new_pw != (old_pw or ""):
                # 设备已经改过密码了
                console.close()
                console = VrpConsole(port=port, connect_timeout=5.0, recv_timeout=timeout)
                console.connect()
                prompt = console.login(username=user, password=new_pw)
            if prompt is None and old_pw and old_pw != USG6000V_FACTORY_PASSWORD:
                # 设备刚重启回出厂，用出厂密码登完改成 Excel 里的新密码
                console.close()
                console = VrpConsole(port=port, connect_timeout=5.0, recv_timeout=timeout)
                console.connect()
                prompt = console.login(username=user,
                                       password=USG6000V_FACTORY_PASSWORD,
                                       new_password=new_pw or old_pw)

    if prompt is None:
        console.close()
        raise ConnectionError(f"设备 {dev.name} 没等到提示符（没启动完 / 登录失败）")

    try:
        console.return_to_user_view()
        console.disable_paging()
    except Exception:      # noqa: BLE001
        pass
    return console


def _run_one(console: VrpConsole, cmd: str, timeout: float = 20.0) -> str:
    """发一条验证命令，拿输出"""
    c = cmd.strip().lower()
    if c.startswith("telnet"):
        out = _run_telnet(console, cmd, timeout)
    else:
        r = console.send_cmd(cmd, timeout=timeout)
        out = r.output or ""
    return out


def _run_telnet(console: VrpConsole, cmd: str, timeout: float = 20.0) -> str:
    """telnet 命令走专用读法（2026-12-18 实机踩出来的）

    为什么不能直接用 send_cmd：
      eNSP 里 telnet 一个**通的**端口（21/80），连上之后会话停在
      「等密码 / 等 HTTP 请求」的交互态 —— 设备不会主动回提示符，
      只能自己按 Ctrl+] 退出；而按了 Ctrl+] 之后设备屏上回的就是一句
      `Connection closed by current host`，**连上的证据（Connected / 220）
      就只存在于这一屏里**，不自己收就只能靠 send_cmd 超时后漏掉。
      （实机表现：send_cmd 拼死等满 timeout，返回时输出里没有 220 → 误判 fail）

    所以这里：
      1) 发 telnet 命令后自己读，读到「连接被拒 / 设备回提示符」算一次结果
      2) 连上了（Connected / 220 欢迎码）再按 Ctrl+] 退出，把退出这几行也收进来
      3) 两种情况下都尽量回到普通提示符，不污染同设备后面的命令
    """
    console._drain(wait=0.05)
    console._send_raw((cmd + "\r").encode("utf-8"))

    collected = b""
    connected = False
    back_at_shell = False        # 只有「设备回了提示符」才算回到 shell
    # 写死个上限，不让单条验证拖太久。实机：21 端口 220 在 0.3 秒内到，
    # 80 端口 "Connected" 立刻到、之后连接会自己关 —— 都不需要等满。
    deadline = time.time() + min(timeout, 8.0)
    while time.time() < deadline:
        left = deadline - time.time()
        console._sock.settimeout(min(0.3, max(0.05, left)))
        try:
            chunk = console._sock.recv(4096)
        except (socket.timeout, TimeoutError):
            continue
        except OSError:
            break
        if not chunk:
            break
        collected += chunk
        text = collected.decode("utf-8", "ignore")
        if "Connected to" in text or "220" in text:
            connected = True
        if "Can't connect" in text or "Failed" in text:
            # 连接被拒，设备会自己回提示符
            if re.search(r"[<\[][^<>\[\]]{1,64}[>\]]\s*$", text):
                back_at_shell = True
                break
        if connected and re.search(r"220\s.+", text):
            # 欢迎码拿到了就是铁证，不用等服务器把会话挂到超时
            break
        if connected and "Connection closed by current host" in text:
            # 服务器自己关了（80 端口的正常反应），等设备回提示符
            if re.search(r"[<\[][^<>\[\]]{1,64}[>\]]\s*$", text):
                back_at_shell = True
                break

    # 退出 telnet：Ctrl+] 然后回车，设备回 Connection closed 再回提示符
    # 实机踩坑：连上的情况拿到 220 就 break 走了；
    # 连接被拒（22 端口）那条路没进过「按 Ctrl+]」——
    # 设备其实还在 telnet 模式里挂着，后面往串口发的命令全被 telnet
    # 吃掉（回的是 HTTP 404 或干脆没响应），ISP 就像死了。
    # 所以不管 connected 与否，只要没回到 shell 就按一次 Ctrl+]。
    if not back_at_shell:
        try:
            console._send_raw(b"\x1d")
            time.sleep(0.3)
            collected += console._drain(wait=1.0)
            console._send_raw(b"\r")
            time.sleep(0.2)
            collected += console._drain(wait=1.0)
        except OSError:
            pass

    # 不管哪条路走到这，兜底把残余读干净 + 把 socket 超时恢复原值
    try:
        collected += console._drain(wait=0.3)
    except OSError:
        pass
    try:
        console._sock.settimeout(console.recv_timeout)
    except OSError:
        pass

    return collected.decode("utf-8", "ignore")


def run_verifies(
    model,
    progress: Optional[Callable[[str], None]] = None,
    on_item: Optional[Callable[["VerifyResult"], None]] = None,
    on_stage: Optional[Callable[[str, str], None]] = None,
) -> List[VerifyResult]:
    """把 model.verifies 全部走一遍

    每台设备只连一次（按验证清单出现的顺序），连不上就把它名下
    所有条目记成 error，继续下一台 —— 不因为一台失败把整张表停掉。
    """
    say = progress or (lambda _s: None)
    results: List[VerifyResult] = []
    consoles = {}         # 设备名 -> (VrpConsole, 错误信息)

    devices = {d.name: d for d in model.devices}

    for v in model.verifies:
        res = VerifyResult(
            seq=v.seq, name=v.name, device=v.device, command=v.command,
            expect=v.expect, rule=v.rule, critical=bool(v.critical),
        )

        dev = devices.get(v.device)
        if dev is None:
            res.status = "error"
            res.actual = f"验证清单里的设备「{v.device}」不在设备清单里"
            res.failure_reason = "device"
            results.append(res)
            if on_item is not None:
                on_item(res)
            continue

        if mode_of(dev, getattr(v, "method", "")) == "人工":
            # 不能自动：PC/服务器没有串口（程序碰不到），或者用户标了「人工」
            res.status = "manual"
            res.actual = "该设备没有串口，无法自动验证（请在 eNSP 里手动执行这条命令）" \
                if not int(dev.com_port or 0) else \
                "该验证项标注为「人工」，请在 eNSP 里手动执行这条命令"
            results.append(res)
            if on_item is not None:
                on_item(res)
            continue

        if v.device not in consoles:
            say(f"  连接 {v.device}（串口 {dev.com_port}）…")
            if on_stage is not None:
                on_stage(v.device, "connecting")
            try:
                consoles[v.device] = (_connect_device(dev), "")
            except (OSError, ConnectionError) as exc:
                consoles[v.device] = (None, str(exc) or exc.__class__.__name__)

        console, err = consoles[v.device]
        if console is None:
            res.status = "error"
            res.actual = f"连不上设备：{err}"
            res.failure_reason = "device"
            results.append(res)
            if on_item is not None:
                on_item(res)
            continue

        t0 = time.time()
        try:
            if on_stage is not None:
                on_stage(v.device, "verifying")
            # ```实测：eNSP 里 `telnet 公网IP 80` 偶尔会回
            # `Can't connect to the remote host`（20:54 用户报告那次，重跑就好），
            # 跑一次 25s 的整轮验证，就因为这一条偶发把结论打成「未通过」不划算。
            # 所以 telnet 命令失败时自动重试 1 次（只在第一次没连上时重试）。
            out = _run_one(console, v.command)
            ok, why = judge(out, v.rule, cmd=v.command)
            if not ok and v.command.strip().lower().startswith("telnet"):
                retry_out = _run_one(console, v.command)
                retry_ok, retry_why = judge(retry_out, v.rule, cmd=v.command)
                if retry_ok:
                    ok, why, out = retry_ok, retry_why + "（第一次偶发失败，重试后通过）", retry_out
                else:
                    why = why + "；重试后仍失败"
                    out = retry_out
            res.status = "pass" if ok else "fail"
            res.actual = why
            res.output = out
            if not ok:
                # 失败分层（）：含 Error/Unrecognized -> 命令问题，其余 -> 配置问题
                low = (out or "").lower()
                if ("unrecognized command" in low or "too many parameters" in low
                        or "error:" in low and "unrecognized" in low):
                    res.failure_reason = "command"
                else:
                    res.failure_reason = "config"
        except (OSError, socket.timeout, TimeoutError) as exc:
            res.status = "error"
            res.actual = f"执行命令出错：{exc}"
            res.failure_reason = "command"
        res.elapsed = time.time() - t0
        if on_stage is not None:
            on_stage(v.device, "done")
        say(f"  #{res.seq} {res.name}  →  {res.status}  {res.actual}")
        results.append(res)
        if on_item is not None:
            on_item(res)

    for console, _ in consoles.values():
        if console is not None:
            try:
                console.close()
            except Exception:      # noqa: BLE001
                pass

    return results
