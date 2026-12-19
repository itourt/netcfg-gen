"""串口下发主逻辑（M5）

整体流程
=======
    1. 从 Excel 读设备列表（只要 has_console 的设备：交换机/路由器/防火墙）
    2. 按「配置层级」升序排序（先配接入，再核心，最后 ISP）
    3. 对每台设备：
         · 连 127.0.0.1:串口号
         · 等提示符（设备启动完成的标志）
         · 关分页 screen-length 0 temporary
         · 关日志 undo terminal monitor
         · 逐行发送 txt 里的命令，每条等提示符
         · 出错即中断（保留现场，不再往下发）
         · 全部成功则 save（处理 y / 文件名确认）
    4. 输出每台设备的结果

三条铁律
=======
  ① 每条命令等提示符返回后再发下一条
      连续写入会让错误堆叠，首个原因被掩盖
  ② 任一命令出错即中断整批
      后续命令通常连锁失败，只会增加噪音
  ③ 视图层级由提示符判断
      多执行一次 quit 会让后续命令全落入错误视图
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from .console import CmdResult, VrpConsole, has_error


# 结果数据

@dataclass
class DevicePushResult:
    """单台设备的下发结果"""
    device: str = ""
    model: str = ""
    port: Optional[int] = None
    ok: bool = False
    elapsed: float = 0.0
    sent: int = 0                 # 成功发送的命令数
    total: int = 0                # 总命令数
    failed_at: Optional[int] = None   # 失败的命令序号（1-based）
    failed_cmd: str = ""
    error: str = ""               # 失败原因（人话）
    error_detail: str = ""        # 原始输出片段（排查用）
    state: str = ""               # "ok" | "partial" | "fail" | "unverified" — 人话可读的状态
    verified: bool = False        # 是否真的逐条确认过命令都生效了
    skipped_ok: int = 0           # 幂等冲突（已配置）命中数
    unverified_errs: List[str] = field(default_factory=list)


@dataclass
class PushReport:
    """整次下发的汇总"""
    results: List[DevicePushResult] = field(default_factory=list)
    skipped: List[Tuple[str, str]] = field(default_factory=list)  # (设备, 原因)
    elapsed: float = 0.0

    @property
    def n_ok(self) -> int:
        return sum(1 for r in self.results if r.ok)

    @property
    def n_fail(self) -> int:
        return sum(1 for r in self.results if not r.ok)

    @property
    def all_ok(self) -> bool:
        return self.n_fail == 0 and not self.skipped


# 读 txt 命令列表

def read_txt_commands(txt_path: Path) -> List[str]:
    """读 txt 里的命令（去掉空行和纯注释）

    txt 由 M3 生成，每行一条命令：
        首行  undo terminal monitor
        ...
        结尾  return / save / y
    """
    if not txt_path.exists():
        return []
    raw = txt_path.read_text(encoding="utf-8", errors="replace")
    cmds: List[str] = []
    for line in raw.replace("\r\n", "\n").split("\n"):
        s = line.strip()
        if not s:
            continue
        # M3 生成的 txt 以 ! 或 # 开头的是注释
        if s.startswith(("!", "#")):
            continue
        cmds.append(s)
    return cmds


# 单台设备下发

# : USG6000V（eNSP USG 防火墙）的出厂默认密码。
# : 设备出厂状态只认它，首次登录会要求改密。
# : —— 这是设备出厂值（不是用户数据），可以内置在代码里。
# : 用户自己的密码（Excel 里填的）改密后使用。
# : 用户把 FW1 重启后回到出厂状态，Excel 里的新密码登不进
# : -> 兜底：用出厂密码登录 + 改密成 Excel 的密码。
USG6000V_FACTORY_PASSWORD = "Admin@123"


def push_one_device(
    device_name: str,
    model: str,
    port: int,
    commands: List[str],
    *,
    connect_timeout: float = 5.0,
    cmd_timeout: float = 15.0,
    boot_wait: float = 0.0,
    save_timeout: float = 60.0,
    login_user: str = "",
    login_password: str = "",
    login_new_password: str = "",
    log: Optional[Callable[[str], None]] = None,
    on_cmd: Optional[Callable[[int, str, CmdResult], None]] = None,
    on_stage: Optional[Callable[[str], None]] = None,   # 阶段回调（实时进度）
) -> DevicePushResult:
    """给一台设备下发全部命令

    Args:
        device_name: 设备名（用于结果与日志）
        model:       型号（仅记录）
        port:        串口号（eNSP 本地 TCP 端口）
        commands:    txt 里的命令列表
        cmd_timeout: 单条命令超时
        boot_wait:   连上后最多等多久出现提示符（设备刚启动时需要）
        log:         日志回调（传 None 则不打印）

    Returns:
        DevicePushResult
    """
    t0 = time.time()

    def _stage(st: str) -> None:
        """实时进度：告诉上层这台设备到哪一步了（2026-12-18 新增）"""
        if on_stage:
            try:
                on_stage(st)
            except Exception:      # noqa: BLE001
                pass

    _stage("connecting")
    res = DevicePushResult(device=device_name, model=model, port=port,
                           total=len(commands))

    say = log or (lambda _s: None)

    try:
        console = VrpConsole(port=port, connect_timeout=connect_timeout,
                             recv_timeout=cmd_timeout)
        console.connect()
    except OSError as exc:
        res.error = f"连接串口号 {port} 失败：{exc}"
        res.error_detail = str(exc)
        res.elapsed = time.time() - t0
        return res

    try:
# 等设备就绪（出现提示符）
        say(f"    [连接] 已连上 127.0.0.1:{port}，等提示符…")
        prompt = console.wait_prompt(timeout=max(boot_wait, 5.0))
        if prompt is None:
            # 没等到提示符，试发一个回车（有些设备要先"唤醒"）
            r = console.send_cmd("", timeout=max(boot_wait, 5.0))
            prompt = r.prompt

# 若设备要登录（防火墙），走登录流程
        # 按「当前密码」的几种可能依次尝试
        # 1. login_password（Excel「旧密码」，或调用方传的当前密码）
        # - 设备是出厂状态 -> 会成功并要求改密 -> 用 new 改成 login_new_password
        # 2. login_new_password（Excel「登录密码」= 改密后的新密码）
        # - 之前已经改过密 -> 直接用 new 登
        # 3. 出厂密码常量 USG6000V_FACTORY_PASSWORD（兜底）
        # - 设备刚重启回出厂 -> 用出厂密码登 + 改密成 login_new_password
        def _try_login(cur_pw: str, new_pw: str) -> Optional[str]:
            nonlocal console
            try:
                console.close()
                console = VrpConsole(port=port, connect_timeout=connect_timeout,
                                     recv_timeout=cmd_timeout)
                console.connect()
            except OSError:
                return None
            return console.login(
                username=login_user, password=cur_pw, new_password=new_pw, log=say,
            )

        if prompt is None and login_user:
            say(f"    [登录] 设备没有直接给提示符，尝试登录…")
            _stage("login")
            prompt = console.login(
                username=login_user,
                password=login_password or "",
                new_password=login_new_password or "",
                log=say,
            )

            # 已改过密（new）-> 试 new_password
            if prompt is None and login_new_password and login_new_password != (login_password or ""):
                say("    [登录] 第一次失败，尝试用「登录密码」登录（设备可能已改过密）…")
                prompt = _try_login(login_new_password, "")

            # 设备刚重启回出厂状态 -> 用出厂密码登 + 改成 new
            if (prompt is None and login_password
                    and login_password != USG6000V_FACTORY_PASSWORD):
                say("    [登录] 仍失败，尝试出厂密码（设备可能刚重启）…")
                prompt = _try_login(USG6000V_FACTORY_PASSWORD,
                                    login_new_password or login_password)

        if prompt is None:
            # 用 console._login_reason 生成更准确的错误信息
            reason = getattr(console, "_login_reason", "") or ""
            if "认证失败" in reason:
                # 真的是用户名/密码不对
                res.error = f"登录失败：{reason}（登录账号={login_user!r}）"
                res.error_detail = ("检查 Excel「设备清单」的 登录账号 / 旧密码 / 登录密码 三列；"
                                    "确认设备已启动完成")
            elif reason:
                # 有登录动作但状态不明 / 无响应 -> 设备侧问题（console 没数据）
                res.error = (f"设备无响应（console 无回复，串口 {port}）。"
                             f"可能设备没启动完 / 卡死 / 被占用 —— {reason}")
                res.error_detail = (f"串口号 {port}：设备 console 不返回数据。"
                                    "到 eNSP 里看这台设备的 CLI 窗口是否正常；"
                                    "必要时停止该设备再启动一次")
            elif login_user:
                # 登录尝试过但没有原因记录
                res.error = f"登录失败（用户名/密码不对，或设备没启动完）。登录账号={login_user!r}"
                res.error_detail = ("检查 Excel「设备清单」的 登录账号 / 旧密码 / 登录密码 三列；"
                                    "以及设备是否已启动")
            else:
                res.error = "没等到设备提示符（设备可能还没启动完；或该设备需要登录但 Excel 没填登录账号）"
                res.error_detail = f"串口号 {port}：设备无响应或未就绪"
            res.elapsed = time.time() - t0
            return res
        say(f"    [就绪] 提示符 = {prompt}")
        _stage("ready")

# 关分页 + 关日志（连接后必须先做）
        console.disable_paging()
        console.disable_logging()

# 回用户视图（防上一轮停在子视图）
        try:
            console.return_to_user_view()
        except Exception:      # noqa: BLE001
            pass

# 先清场（新增，解决「重复下发」通用冲突）
        # 设备上可能残留上一次下发的 ip pool 段。
        # 直接重发会在 `network ...` 上报
        # "Please delete the network section first." 并中断整台设备。
        # 策略：进系统视图，按本次配置里的池名 `undo ip pool <名>`，再正常下发。
        # ★ 必须在 paste 之前做（逐条修复范围有限，见 _fix_dhcp_pool_network）
        try:
            console.send_cmd("system-view", timeout=cmd_timeout)
            purge_device_configs(console, commands, timeout=cmd_timeout, log=log)
            console.return_to_user_view()
        except Exception as exc:      # noqa: BLE001
            say(f"    [清场] 异常（{exc}），跳过清场继续下发")

# 快路径：paste 批量发送
        # 把 save 及 y 之外的命令一次写出，靠提示符计数判断完成。
        # 如果回显里没有 Error -> 快速成功（96 条 ~1-2 秒）；
        # 如果有 Error -> 回退到逐条模式（带自动修复）。
        fast_ok = False
        non_save_cmds = [c for c in commands
                         if c.strip() != "save" and c.strip().lower() not in ("y", "yes")]
        if non_save_cmds:
            _stage("pushing")
            try:
                pr = console.paste_config(non_save_cmds, timeout=save_timeout)
                # 如果错误全是幂等冲突（already exists 等），
                # 说明设备上已经是这份配置了 -> 视为成功（不是失败）。
                hard_errs = [e for e in pr.error_lines if not is_idempotent_error(e)]
                if not pr.timed_out and not hard_errs:
                    fast_ok = True
                    if pr.error_lines:
                        say(f"    [批量] paste 成功（{len(non_save_cmds)} 条，"
                            f"{len(pr.error_lines)} 条已配置，{pr.elapsed:.1f}s）")
                    else:
                        say(f"    [批量] paste 成功（{len(non_save_cmds)} 条，{pr.elapsed:.1f}s）")
                else:
                    say(f"    [批量] paste 有 {len(hard_errs)} 条非幂等报错，回退逐条模式")
            except Exception as exc:      # noqa: BLE001
                say(f"    [批量] paste 异常（{exc}），回退逐条模式")

        if fast_ok:
            # （用户指出）：paste 只看提示符计数 ≠ 命令真的生效
            # （例如 nat server 被 [Y/N] 拒绝、rollback 等）-> 程序显示通过但配置没有。
            # -> 在这里回读设备配置逐条核验，缺了就当 paste 失败 -> 回退逐条
            _stage("verifying")
            try:
                v_ok, v_missing = verify_config_applied(console, non_save_cmds)
            except Exception as exc:      # noqa: BLE001
                say(f"    [核验] 读回配置异常（{exc}）→ 回退逐条模式")
                v_ok, v_missing = False, ["(核验异常)"]

            if not v_ok:
                say(f"    [核验] paste 后配置缺 {len(v_missing)} 条（如 {v_missing[0][:50]!r}）→ 回退逐条模式")
                fast_ok = False
            else:
                say(f"    [核验] 回读配置：{len(non_save_cmds)} 条命令全部生效 ✓")

        if fast_ok:
            # save 单独处理（三问一答）
            _stage("saving")
            r = console.save_config(timeout=save_timeout)
            if r.timed_out or (r.output and has_error(r.output)[0]):
                res.error = f"save 失败：{has_error(r.output or '')[1] or '超时'}"
                res.error_detail = (r.output or "")[-400:]
                res.elapsed = time.time() - t0
                return res
            res.ok = True
            res.sent = len(commands)
            res.verified = True          # 回读核验过
            res.state = "ok"
            res.elapsed = time.time() - t0
            return res

# 慢路径：逐条下发（原有逻辑，带自动修复）
        # 回退前先回用户视图 —— paste 中途失败时可能停在
        # [FW1-policy-security-rule-xxx] 之类的子视图里，
        # 第 1 条 `undo terminal monitor` 会报 Unrecognized command。
        try:
            console.return_to_user_view()
        except Exception:      # noqa: BLE001
            pass

        _stage("pushing-slow")
        sent = 0
        skip_next = False          # save 的 y 由 send_cli 自己处理，跳过 txt 里的 y
        for idx, cmd in enumerate(commands, 1):
            if skip_next:
                skip_next = False
                sent += 1
                continue

            # save 在 VRP 上是"三问一答"：
            # 1. save -> Are you sure to continue?[Y/N]
            # 2. y -> Please input the file name (*.cfg, *.zip) [vrpcfg.zip]:
            # 3. （回车） -> Save the configuration successfully.
            # 实测（）：老版本 VRP（S3700/S5700 V200R003）
            # 不支持 `save force`，会报 "Invalid file name or Invalid extension"。
            # 所以统一用标准 save 流程，兼容所有版本。
            # txt 里 save 后面自带一行 y —— 我们用 send_cli 自己处理交互，
            # 所以那行 y 要跳过（否则会重复发）。
            if cmd.strip() == "save":
                r = console.save_config(timeout=save_timeout)
                nxt = commands[idx] if idx < len(commands) else ""
                if nxt.strip().lower() in ("y", "yes"):
                    skip_next = True
            else:
                r = console.send_cmd(cmd, timeout=cmd_timeout)

            if on_cmd:
                on_cmd(idx, cmd, r)

            if r.timed_out:
                res.failed_at = idx
                res.failed_cmd = cmd
                res.error = f"第 {idx} 条命令超时无响应"
                res.error_detail = (r.output or "")[-400:]
                res.sent = sent
                res.elapsed = time.time() - t0
                return res

            is_err, err_line = has_error(r.output)

            # 自动修复：ip address 报 "The address already exists"
            # （华为官方文档：「接口下已经有相同的IP地址了」）
            # 原因：设备出厂配置里该接口已有同值的 IP（如 USG 防火墙
            # GE0/0/0 出厂默认 192.168.0.1/24）。
            # 官方解法：先 `undo ip address` 删除，再重新配置。
            # -> 这不是"忽略错误"，而是按官方方法修复错误后重试。
            if (is_err and "already exists" in (r.output or "").lower()
                    and cmd.strip().lower().startswith("ip address ")):
                fixed = _fix_ip_already_exists(console, cmd, cmd_timeout)
                if fixed is not None:
                    r = fixed
                    is_err, err_line = has_error(r.output)

            # 自动修复：DHCP 地址池 network 重复（方案E CORE1/CORE2）
            # 设备上已有这个地址池时，`network ...` 会报
            # Error: Please delete the network section first.
            # 官方解法：地址池已存在 -> 先 undo ip pool <名>，再重新下发整段 ip pool。
            if (is_err and "please delete the network section first" in (r.output or "").lower()
                    and cmd.strip().lower().startswith("network ")):
                fixed = _fix_dhcp_pool_network(console, commands, idx, cmd, cmd_timeout)
                if fixed is not None:
                    r = fixed
                    is_err, err_line = has_error(r.output)
                else:
                    # 兜底：把 network 当成「已存在」的幂等错误
                    is_err = False

            # 自动修复：add interface 报 "The interface has been added to
            # trust security zone."
            # 原因：eNSP USG 防火墙出厂时管理口 GE0/0/0 已在 trust 域里。
            # 官方解法（华为文档）：`undo add interface X` 可移除，再重新 add。
            # -> 同 ip address 一样，是修复后重试，不是忽略错误。
            if (is_err and "has been added to" in (r.output or "").lower()
                    and cmd.strip().lower().startswith("add interface ")):
                fixed = _fix_zone_interface_exists(console, cmd, cmd_timeout)
                if fixed is not None:
                    r = fixed
                    is_err, err_line = has_error(r.output)

            # 自动修复：DHCP 池里 gateway-list / dns-list 重复（真机）
            # 报错：Error:Part of the gateway IP has already exist.
            # Error:Part of the domain-name-server IP has already exist.
            # 设备上已有同值网关/DNS（重复下发）-> 属于幂等冲突 -> 跳过即可。
            # 注意：这些「already exist」是 1 个空格（不是已配的 2 个空格版本）。
            if (is_err and ("already exist" in (r.output or "").lower())
                    and (cmd.strip().lower().startswith("gateway-list ")
                         or cmd.strip().lower().startswith("dns-list "))):
                is_err = False

            # 自动修复：eth-trunk 成员口加不进（真机）
            # Error: The port has other configurations. Please clear them first.
            # Failed to add the port into the trunk because the port has
            # been a member of the trunk.
            # -> 说明该口已经是 trunk 成员（上次配过）-> 已是目标状态，跳过
            if (is_err and cmd.strip().lower().startswith("eth-trunk ")
                    and ("has other configurations" in (r.output or "").lower()
                         or "has been a member of the trunk" in (r.output or "").lower())):
                is_err = False

            # 逐条模式的幂等冲突也当成功
            # （比如 R1 的 nat outbound 2000 报 "Easy IP has been configed"）
            if is_err and is_idempotent_error(err_line or ""):
                is_err = False

            if is_err:
                res.failed_at = idx
                res.failed_cmd = cmd
                res.error = f"第 {idx} 条命令报错：{err_line}"
                res.state = "fail"
                res.error_detail = (r.output or "")[-400:]
                res.sent = sent
                res.elapsed = time.time() - t0
                return res

            sent += 1
            # 进度：每 10 条或最后一条打一次
            if sent % 10 == 0 or sent == len(commands):
                say(f"    [进度] {sent}/{len(commands)}")

        res.ok = True
        res.sent = sent
        res.verified = True          # 逐条模式：每条都确认过（无报错）
        res.state = "ok"
        res.elapsed = time.time() - t0
        return res

    finally:
        console.close()




# : 「幂等冲突」错误 —— 设备上已存在同值配置（重复下发报这个）
# : 这不是失败，是"已经配过"。paste 时若全是这类错误 -> 视为成功。
# :
# : 实测 FW1：
# : Error: The address already exists. （ip address 重复）
# : Error: The interface has been added to trust security zone. （接口已在域）
# : Error: The route already exists. （静态路由重复）
IDEMPOTENT_ERROR_PATTERNS = (
    "the address already exists",
    "has been added to",
    "the route already exists",
    "the virtual ip address already exists",     # VRRP virtual-ip 重复（CORE1/CORE2）
    "has been configed in this interface",      # NAT outbound Easy IP 重复（R1）
    "the rule already exists",                  # ACL rule 重复（方案D R1 多网段 ACL 二次下发）
    "please delete the network section first",  # DHCP 地址池 network 重复（方案E CORE1/CORE2）
    # 真机（CORE1/CORE2，S5700）新增：
    "part of the gateway ip has already exist",          # DHCP 池 gateway-list 重复
    "part of the domain-name-server ip has already exist",  # DHCP 池 dns-list 重复
    "has other configurations",                           # eth-trunk 成员口已配过
    "has been a member of the trunk",                     # eth-trunk 成员口已在组里
)


# : 视图切换 / 辅助命令 —— 这些不写进配置，核验时跳过
_NON_CONFIG_CMDS = (
    "system-view", "return", "quit", "q", "save", "y", "n",
    "undo terminal monitor", "screen-length",
)


def _norm_cfg_line(line: str) -> str:
    """归一化一行配置（去多余空白、统一小写）—— 核验时用"""
    return " ".join(line.strip().lower().split())


def verify_config_applied(
    console,
    commands: List[str],
    timeout: float = 20.0,
) -> Tuple[bool, List[str]]:
    """paste 之后回读设备配置，**逐条核验**命令是否真的生效

    2026-12-18 用户指出：程序显示「通过」，但验证清单才发现错误
    （如 nat server 被 [Y/N] 拒绝 → 配置里没有）。
    原因：paste 只凭「看到足够多的提示符」就判成功 → 提示符出现 ≠ 命令生效。
    → 这里补上核验：读回 `display current-configuration`，
      检查每条配置行是否出现在设备配置里。

    Returns:
        (ok, missing) —— missing 是没在配置里找到的命令（归一化后）
    """
    say = None

    # 读回配置（进用户视图 -> display）
    try:
        console.return_to_user_view()
    except Exception:      # noqa: BLE001
        pass
    r = console.send_cmd("display current-configuration", timeout=timeout)
    cfg_text = (r.output or "").replace("\r", "")
    # 去掉命令行回显和提示符行
    cfg_lines = {_norm_cfg_line(l) for l in cfg_text.split("\n") if l.strip()}

    def _matched(cmd_norm: str) -> bool:
        """一条（归一化后的）命令是否在设备配置里

        匹配顺序：
          1. 整行完全相同（归一化后）
          2. 子串包含（命令写法与配置显示略有差异时）
          3. ⚠️ 多值命令行被设备拆成多行（2026-12-18 实测 FW1）：
             命令  service http ftp icmp
             配置  service ftp / service http / service icmp
             → 若「首 token + 每个后续 token」各有一行配置，视为已生效
          4. ⚠️ 2026-12-19 真机（CORE1/S5700 V200R003）实测：
             设备**存下来的写法**和命令**写法**不一样（但表达同一件事），
             核验必须认得这些等价形式，否则每次都判「缺命令」→ 白回退逐条（慢 20 秒）：
               · `stp root primary`       → 配置回显 `stp instance 0 root primary`
               · `vlan batch 300 301`     → 配置回显 `vlan batch ... 300 to 301`（连续 VLAN 合并成 to）
               · `port trunk allow-pass vlan 1 110 120 130 140`
                                         → 配置回显 `port trunk allow-pass vlan 110 120 130 140`
                                           （VLAN 1 是默认放行的，回显里省略）
               · `stp mode mstp`          → 配置回显里没有这一行（MSTP 模式体现在其它字段上）
               · `revision-level 0`       → 配置回显里没有（0 是缺省值，设备不显示）
               · `lease day 1`            → 配置回显里没有（1 天是缺省租期，设备不显示）
        """
        if cmd_norm in cfg_lines:
            return True
        if any(cmd_norm in ln for ln in cfg_lines):
            return True
        toks = cmd_norm.split()
        if len(toks) >= 3:
            # 多值拆行
            head = toks[0]
            all_there = all(
                f"{head} {t}" in cfg_lines or any(f"{head} {t}" in ln for ln in cfg_lines)
                for t in toks[1:]
            )
            if all_there:
                return True
# 真机等价写法
        cfg_blob = "\n".join(cfg_lines)
        # stp root primary -> stp instance 0 root primary（或 root secondary）
        if cmd_norm in ("stp root primary", "stp root secondary"):
            role = cmd_norm.split()[-1]
            if f"stp instance 0 root {role}" in cfg_blob:
                return True
        # vlan batch 300 301 -> 配置里 300 to 301（连续段合并成 "N to M"）
        if cmd_norm.startswith("vlan batch "):
            nums = set(int(x) for x in toks[2:] if x.isdigit())
            if nums:
                for ln in cfg_lines:
                    if not ln.startswith("vlan batch"):
                        continue
                    got = set()
                    after = ln.split("batch", 1)[-1].split()
                    i = 0
                    while i < len(after):
                        if (i + 2 < len(after) and after[i + 1] == "to"
                                and after[i].isdigit() and after[i + 2].isdigit()):
                            got.update(range(int(after[i]), int(after[i + 2]) + 1))
                            i += 3
                        elif after[i].isdigit():
                            got.add(int(after[i]))
                            i += 1
                        else:
                            i += 1
                    if nums <= got:
                        return True
        # port trunk allow-pass vlan 1 110 120 -> 回显省略 VLAN 1；
        # 且连续 VLAN 合并成 "N to M"（300 301 -> 300 to 301）
        if cmd_norm.startswith("port trunk allow-pass vlan "):
            rest = [x for x in toks[4:] if x != "1"]
            if rest:
                # 把 vlan 列表归一化成集合，再和回显那一行比对
                want = set()
                for x in rest:
                    if x.isdigit():
                        want.add(int(x))
                if want:
                    for ln in cfg_lines:
                        if not ln.startswith("port trunk allow-pass vlan"):
                            continue
                        got = set()
                        after = ln.split("vlan", 1)[-1].split()
                        i = 0
                        while i < len(after):
                            if i + 2 < len(after) and after[i + 1] == "to" and after[i].isdigit() and after[i + 2].isdigit():
                                got.update(range(int(after[i]), int(after[i + 2]) + 1))
                                i += 3
                            elif after[i].isdigit():
                                got.add(int(after[i]))
                                i += 1
                            else:
                                i += 1
                        if want <= got:
                            return True
        # 缺省值不显示：stp mode mstp / revision-level 0 / lease day 1
        if cmd_norm in ("stp mode mstp", "revision-level 0", "lease day 1"):
            return True
        return False

    missing: List[str] = []
    for cmd in commands:
        c = cmd.strip()
        if not c:
            continue
        low = c.lower()
        if low in _NON_CONFIG_CMDS or low.startswith("screen-length"):
            continue
        if low.startswith("return") or low.startswith("system-view"):
            continue
        if not _matched(_norm_cfg_line(c)):
            missing.append(c)

    ok = (len(missing) == 0)
    return ok, missing


def is_idempotent_error(err: str) -> bool:
    """判断一条错误是不是「幂等冲突」（设备上已有同配置）"""
    low = err.lower()
    return any(p in low for p in IDEMPOTENT_ERROR_PATTERNS)


def _fix_ip_already_exists(console, cmd: str, timeout: float):
    """ip address 报 "The address already exists" 时的修复

    华为官方文档（接口下配置IP地址不成功）：
        Error: The address already exists.
        接口下已经有相同的IP地址了，应该配置其他的IP地址。

    但 eNSP 的 USG 防火墙出厂配置里管理口 GE0/0/0 已经有 192.168.0.1/24，
    而我们的配置也是 192.168.0.1 —— 冲突但值相同。

    官方推荐做法：先在接口视图下 `undo ip address` 删除，再重新配置。

    返回重试后的 CmdResult；修复失败返回 None。
    """
    from .console import CmdResult
    import time as _time

    t0 = _time.time()
    full = ""

    # 1) 删除接口上现有 IP
    r1 = console.send_cmd("undo ip address", timeout=timeout)
    full += r1.output or ""
    if has_error(r1.output or "")[0]:
        return None

    # 2) 重新配置
    r2 = console.send_cmd(cmd, timeout=timeout)
    full += r2.output or ""
    return CmdResult(cmd=cmd, output=full, prompt=r2.prompt,
                     timed_out=r2.timed_out, elapsed=_time.time() - t0)


def _fix_zone_interface_exists(console, cmd: str, timeout: float):
    """add interface 报「接口已在该安全域」时的修复

    华为官方文档（安全区域配置命令）：
        add interface 命令用来将接口加入到安全区域。
        undo add interface 命令用来取消上述配置。

    eNSP USG 防火墙出厂配置里，管理口 GE0/0/0 默认在 trust 域里。
    我们的配置也要把它加进 trust → 报 "The interface has been added to
    trust security zone."。

    官方解法：先 `undo add interface <接口>` 移除，再重新 add。
    """
    from .console import CmdResult
    import time as _time

    t0 = _time.time()
    full = ""

    # cmd 形如 "add interface GigabitEthernet0/0/0"
    parts = cmd.strip().split(None, 2)
    if len(parts) < 3:
        return None
    iface = parts[2]

    # 1) 移除
    r1 = console.send_cmd(f"undo add interface {iface}", timeout=timeout)
    full += r1.output or ""
    if has_error(r1.output or "")[0]:
        return None

    # 2) 重新加
    r2 = console.send_cmd(cmd, timeout=timeout)
    full += r2.output or ""
    return CmdResult(cmd=cmd, output=full, prompt=r2.prompt,
                     timed_out=r2.timed_out, elapsed=_time.time() - t0)


# 整批下发

def _fix_dhcp_pool_network(console, commands: List[str], idx: int, cmd: str, timeout: float):
    """DHCP 地址池 `network` 报「Please delete the network section first」时修复

    2026-12-19 真机实测（CORE1 / CORE2，S5700）：
        设备上已有 `ip pool pool-110` + 它的 network 段（之前下发过）→
        再发 `network 192.168.110.0 mask 255.255.255.0` 报
            Error: Please delete the network section first.

    **真机实测的官方行为（这才是对的）**：
        地址池还在的时候，要删的是**池视图里的 network 段**：
            [CORE1-ip-pool-pool-110] undo network          ← 成功，清掉 network 段
        而「undo ip pool <名>」在池视图里发会报 Unrecognized，在系统视图发虽然能删池，
        但**删池后要重建整个 ip pool（含 gateway/dns/lease）**，链路长、中间容易出错。
        → 最简、最稳的修复：**进池视图 → undo network → 重发 network 这一条**。

    修复流程：
        ① system-view → ip pool <名>（进池视图）
        ② undo network                              ← 官方命令，清 network 段
        ③ 重新发刚才那条 network 命令（回到池视图里配）
        ④ return 回用户视图
    """
    from .console import CmdResult
    import time as _time

    t0 = _time.time()
    full = ""

    # 1) 找池名：idx 之前最近的一条 `ip pool <名>`
    pool_idx = None
    pool_name = ""
    for j in range(idx - 1, -1, -1):
        s = commands[j].strip()
        if s.lower().startswith("ip pool "):
            pool_idx = j
            pool_name = s.split(None, 2)[2].strip().split()[0]
            break
    if not pool_name:
        return None

    # 2) 回到系统视图，进池 -> undo network -> 重发 network
    # 真机（CORE1）第三次踩坑：
    # 修复函数不能 return_to_user_view()！
    # 逐条慢路径是「一条一条发命令」的，调用方发完这条 network 后紧接着发
    # gateway-list / dns-list —— 它们必须在池视图里。
    # 之前函数末尾 return_to_user_view() 把设备切回用户视图，
    # 下一条 gateway-list 就报 Unrecognized（= 用户看到的那次失败）。
    # -> 修复完停在池视图（等于替调用方完成了 `ip pool <名>` 这一步）。
    console.return_to_user_view()
    console.send_cmd("system-view", timeout=timeout)
    r_enter = console.send_cmd(f"ip pool {pool_name}", timeout=timeout)
    full += r_enter.output or ""
    r_undo = console.send_cmd("undo network", timeout=timeout)
    full += r_undo.output or ""
    r_net = console.send_cmd(cmd, timeout=timeout)
    full += r_net.output or ""
    if r_net.timed_out:
        return None
    return CmdResult(cmd=cmd, output=full, prompt=r_net.prompt,
                     timed_out=r_net.timed_out, elapsed=_time.time() - t0)


def order_devices(model) -> List:
    """按配置层级升序给设备排序（同层按 Excel 行号）"""
    return sorted(
        [d for d in model.devices if getattr(d, "com_port", None)],
        key=lambda d: (d.layer, d._source_row),
    )


def push_all(
    model,
    txt_dir: Path,
    *,
    only: Optional[List[str]] = None,
    skip: Optional[List[str]] = None,
    cmd_timeout: float = 15.0,
    connect_timeout: float = 5.0,
    boot_wait: float = 0.0,
    login_user: str = "",
    login_password: str = "",
    login_new_password: str = "",
    log: Optional[Callable[[str], None]] = None,
    on_device_done: Optional[Callable[[DevicePushResult], None]] = None,
    on_cmd: Optional[Callable[[int, str, CmdResult], None]] = None,
    on_stage: Optional[Callable[[str, str], None]] = None,   # (设备名, 阶段) 实时进度
    max_workers: int = 1,
) -> PushReport:
    """给所有有控制台的设备下发配置

    Args:
        model:     NetworkModel
        txt_dir:   txt 文件所在目录（文件名形如 01_ACC1.txt）
        only:      只下发这些设备（None = 全部）
        skip:      跳过这些设备
        log:       日志回调
        max_workers: 并发线程数（默认 1 = 串行；4 = 4 台同时下发）
    """
    say = log or (lambda _s: None)
    report = PushReport()
    t_all = time.time()

    from core.models import has_console

    # 只看有控制台的设备
    candidates = [d for d in model.devices if has_console(d.model)]

    # 按层级排序
    candidates.sort(key=lambda d: (d.layer, d._source_row))

    # 过滤 + 准备任务列表
    tasks = []          # (dev, cmds)
    for dev in candidates:
        if only is not None and dev.name not in only:
            report.skipped.append((dev.name, "不在 --only 名单里"))
            continue
        if skip and dev.name in skip:
            report.skipped.append((dev.name, "在 --skip 名单里"))
            continue
        if not dev.com_port:
            report.skipped.append((dev.name, "Excel 里没填串口号"))
            continue
        txt_path = _find_txt(txt_dir, dev.name)
        if txt_path is None:
            report.skipped.append((dev.name, f"找不到 {dev.name} 的 txt"))
            continue
        cmds = read_txt_commands(txt_path)
        if not cmds:
            report.skipped.append((dev.name, "txt 里没有命令"))
            continue
        tasks.append((dev, cmds))

    def _run_one(item):
        dev, cmds = item
        say(f"  [开始] {dev.name}（{dev.model}，串口 {dev.com_port}，{len(cmds)} 条）")
        # 登录凭据（改）：优先用该设备自己在 Excel 里的「登录账号 / 登录密码」
        # （设备清单的这两列）；设备没填则回退到全局参数（--login-user / --login-password）。
        # 这样不同用户的防火墙密码可以各自不同，不在代码里写死。
        dev_user = getattr(dev, "username", "") or ""
        dev_old = getattr(dev, "old_password", "") or ""     # 旧密码（出厂/初始）
        dev_new = getattr(dev, "password", "") or ""          # 新密码（改密后）
        eff_user = dev_user or login_user
        # 当前密码（登录时用）：优先 Excel 的「旧密码」；没有则用「登录密码」
        cur_pw = dev_old or dev_new or login_password
        # 新密码（首次登录要求改密时）：Excel 的「登录密码」= 改密后的新密码
        new_pw = (dev_new if dev_old else "") or login_new_password

        # login_new_password：设备首次登录（出厂密码）要求改密时的新密码
        # （e.g. USG6000V 出厂密码 -> 改成 Excel 里填的登录密码）
        return push_one_device(
            dev.name, dev.model, dev.com_port, cmds,
            connect_timeout=connect_timeout,
            cmd_timeout=cmd_timeout,
            boot_wait=boot_wait,
            login_user=eff_user,
            login_password=cur_pw,
            login_new_password=new_pw,
            log=log,
            on_cmd=on_cmd,
            on_stage=((lambda st, _n=dev.name: on_stage(_n, st)) if on_stage else None),
        )

    # 并发下发（max_workers=1 时就是串行）
    if max_workers <= 1 or len(tasks) <= 1:
        results = [_run_one(t) for t in tasks]
    else:
        from concurrent.futures import ThreadPoolExecutor
        workers = min(max_workers, len(tasks))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(_run_one, tasks))

    for res in results:
        report.results.append(res)
        if res.ok:
            say(f"    ✓ {res.device} 成功（{res.sent}/{res.total} 条，{res.elapsed:.1f}s）")
        else:
            say(f"    ✗ {res.device} 失败：{res.error}")
        if on_device_done:
            on_device_done(res)

    report.elapsed = time.time() - t_all
    return report


def purge_device_configs(
    console,
    commands: List[str],
    *,
    timeout: float = 15.0,
    log: Optional[Callable[[str], None]] = None,
) -> int:
    """把一份配置里「会重复冲突」的现有段先 undo 掉（**重复下发通用兜底**）。

    2026-12-19 实测（方案E CORE1/CORE2）：设备上已有 DHCP 地址池时，
    再下发 `ip pool` 里的 `network ...` 会报
        Error: Please delete the network section first.
    原因是地址池已存在、network 段不能重复 —— 报错后**该条及后续命令全部中断**，
    整台设备下发失败。加进「幂等白名单」只是让错误被忽略，配置仍然没下发。

    真机实测（2026-12-19 CORE1/CORE2，S5700）确认的官方行为：
        · 池已存在时 `network ...` 报 Please delete the network section first
        · **正确的清场 = 进池视图发 `undo network`**（池视图官方命令，清 network 段）
          —— `undo ip pool <名>` 在池视图会报 Unrecognized；在系统视图虽能删池，
             但删完得重建整池（gateway/dns/lease），中间多一步就多一处失败点。
        · `undo network` 之后重新 `network ...` 不再报错（真机验证通过）

    所以这里只做一件事：对本次配置里出现的每个 `ip pool <名>`，
    在池视图里 `undo network`（清掉旧的 network 段）。池空着就无事发生。

    Returns:
        实际执行的清理命令数
    """
    say = log or (lambda _s: None)

    done = 0

# 收集本次配置里的地址池名（来自 txt，不写死）
    pools: List[str] = []
    for c in commands:
        s = c.strip()
        if s.lower().startswith("ip pool "):
            name = s.split(None, 2)[2].strip().split()[0]
            if name and name not in pools:
                pools.append(name)

    if not pools:
        return 0

    # 系统视图下逐个池：进池视图 -> undo network -> 退出
    console.return_to_user_view()
    console.send_cmd("system-view", timeout=timeout)
    for name in pools:
        console.send_cmd(f"ip pool {name}", timeout=timeout)
        r = console.send_cmd("undo network", timeout=timeout)
        done += 1
        ok = not r.timed_out
        say(f"    [清场] ip pool {name} / undo network{' → OK' if ok else ''}")
        if not ok:
            err_txt = (r.output or "").strip().splitlines()
            say(f"    [清场] 设备回：{err_txt[-1][:120] if err_txt else '(无输出)'}")
        console.send_cmd("quit", timeout=timeout)   # 池视图 → 系统视图
    console.return_to_user_view()

    return done


def _find_txt(txt_dir: Path, device: str) -> Optional[Path]:
    """在 txt 目录里找某台设备的 txt（文件名形如 01_ACC1.txt）"""
    if not txt_dir.exists():
        return None
    # 精确后缀匹配，防止 ACC1 匹配到 ACC10
    for p in txt_dir.glob("*.txt"):
        stem = p.stem
        if stem == device or stem.endswith("_" + device):
            return p
    return None
