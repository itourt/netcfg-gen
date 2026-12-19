"""VRP 设备控制台封装（TCP 连接版）

关键认知
========
eNSP 的「串口号」**不是 Windows COM 口**，而是 eNSP 在本地监听的一个
**TCP 端口**。连上 ``127.0.0.1:端口`` 就等于登录到那台设备的 Console。

    真实串口          → 需要 pyserial + COM 口
    eNSP「串口号」    → 只需标准库 socket（本模块的做法）

所以本模块**零第三方依赖**，只用 Python 标准库。

协议要点（VRP 交互式命令行的行为）
================================
1. 发送命令要带 ``\\r\\n`` 或 ``\\r``
2. 命令执行完的标志：**提示符回到行尾**
      <HOSTNAME>            用户视图
      [HOSTNAME]            系统视图
      [HOSTNAME-GE0/0/1]    接口视图
3. 输出太长会分页，停在 ``---- More ----`` 等空格
     → 连接后立刻发 ``screen-length 0 temporary`` 关掉
4. ``save`` 会两问一答，必须处理

误判防护
========
提示符必须出现在**行尾**才算命令结束。因为命令输出里可能恰好有
``[XXX]`` 字样（比如接口名、ACL 名），只看"输出里有方括号"会提前
认为命令完成。

    ✗ 只要在输出里找到 [xxx] 就返回
    ✓ 提示符必须在最后一行，且后面没有其他内容
"""

from __future__ import annotations

import re
import socket
import time
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Tuple

# 提示符识别

# : 匹配「行尾提示符」。
# :
# : <HOSTNAME> 用户视图 -> 尖括号
# : [HOSTNAME] 系统视图 -> 方括号，无连字符
# : [HOSTNAME-GE0/0/1] 接口视图 -> 方括号，含连字符
# : [HOSTNAME-acl-basic-2000] ACL 视图
# :
# : 要求：
# : · 必须是整行（前面可以有换行，后面只能是空白或结尾）
# : · 主机名不能含尖括号/方括号（防止 matcher 自己吃进括号）
PROMPT_RE = re.compile(
    rb"(?:^|\r?\n)[ \t]*"
    rb"(<[^<>\r\n]{1,64}>|\[[^\[\]\r\n]{1,64}\])"
    rb"[ \t]*(?:\r?\n)?[ \t]*$"
)

# : 粘连提示符：`<Huawei><Huawei>` 这种情况（连续两次回车/连接时设备主动发的提示符
# : 与回车回的提示符粘在一起）。这时 PROMPT_RE 匹配不到（它要求提示符前必须是行首）。
# : 要求提示符前必须是行首。
# :
# : 实测 login 时读到 `b'<Huawei><Huawei>'` 提取失败。
# : 真实设备也可能连续发多个提示符，所以兜底用"行尾匹配"：
# : 只看最后一行末尾是不是提示符形式。
PROMPT_RE_LOOSE = re.compile(
    rb"(<[^<>\r\n]{1,64}>|\[[^\[\]\r\n]{1,64}\])"
    rb"[ \t]*(?:\r?\n)?[ \t]*$"
)

# : 误判过滤：`display current-configuration` 输出的第 2 行是版本号
# : 形如 [V200R003C00] —— 它也是 [xxx] 形状，会被 PROMPT_RE 误当成提示符。
# : （实测 读 R1 的配置时，读到版本号行就提前返回了）
VERSION_LIKE_RE = re.compile(rb"^\[?V\d{3,4}R\d{3,4}C\d+", re.IGNORECASE)


def _looks_like_prompt(token: bytes) -> bool:
    """判断 token 是不是像提示符（排除版本号等误判）"""
    if VERSION_LIKE_RE.match(token):
        return False
    return True

# : 用于 paste 时统计提示符数量（不锚定行首/行尾，只要 [xxx] 或 <xxx> 都算）
PROMPT_RE_LINE = re.compile(rb"(<[^<>\r\n]{1,64}>|\[[^\[\]\r\n]{1,64}\])")

# : 分页提示
MORE_RE = re.compile(rb"----\s*More\s*----", re.IGNORECASE)

# : ANSI 转义序列（USG 防火墙 console 输出，行宽折行时会插入 \x1b[1D 等）
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

# : Y/N 确认提示（nat server 的 well-known 端口警告等）
# : 实测：提示是「Are you sure to continue?[Y/N]:」或「Are you sure to continue?:」
# : 用「整句匹配」—— 一条提示只算一个 match（否则 "Are you sure" + "[Y/N]" 各算一次）
YN_RE = re.compile(
    rb"(?:are you sure[^\r\n]{0,60}?[:?][ ]*(?:\[Y/N\]|\(y/n\))?[ ]*:?)"
    rb"|(?:\[Y/N\][ ]*:?)"
    rb"|(?:\(y/n\)[ ]*:?)",
    re.IGNORECASE,
)

# : 广义的错误关键字（VRP 标准报错）
ERROR_PATTERNS = [
    r"^\s*Error:",
    r"^\s*Unrecognized command",
    r"^\s*Wrong parameter",
    r"^\s*Incomplete command",
    r"^\s*Too many parameters",
    r"^\s*Ambiguous command",
    r"^\s*Error: Unrecognized",
]
# : 这些行本身是提示/信息，不算错误
INFO_PREFIXES = (
    "Info: ",
    "Warning: ",
    "Note: ",
)


@dataclass
class CmdResult:
    """一条命令的执行结果"""
    cmd: str = ""
    output: str = ""
    prompt: Optional[str] = None
    timed_out: bool = False
    elapsed: float = 0.0

    @property
    def prompt_kind(self) -> str:
        """提示符类型：user / system / view / ''"""
        p = self.prompt or ""
        if p.startswith("<"):
            return "user"
        if p.startswith("["):
            inner = p[1:-1]
            # 主机名本身不含 '-'，含 '-' 说明在子视图里
            return "view" if "-" in inner else "system"
        return ""


@dataclass
class PasteResult:
    """批量发送（paste）的结果"""
    ok: bool = False
    output: str = ""
    error_lines: List[str] = field(default_factory=list)
    command_count: int = 0
    elapsed: float = 0.0
    timed_out: bool = False

def extract_prompt(buf: bytes) -> Optional[str]:
    """从缓冲区末尾提取提示符，没有就返回 None

    只认「最后一行就是提示符」的情况。
    """
    m = PROMPT_RE.search(buf)
    if not m:
        # 兜底：粘连提示符（如 `<Huawei><Huawei>`）
        m = PROMPT_RE_LOOSE.search(buf)
        if not m:
            return None
    tok = m.group(1)
    if not _looks_like_prompt(tok):
        return None
    return tok.decode("utf-8", "ignore")


def has_error(output: str) -> Tuple[bool, str]:
    """判断输出里有没有 VRP 报错

    返回 (有没有错, 第一行错误文本)

    ⚠️ 误判防护：
       · 忽略以 Info:/Warning:/Note: 开头的行
       · 报错行必须独立成行（^ 锚定）
       · 报错行前通常有 `^` 指示符所在行，不单独算错
    """
    lines = output.replace("\r\n", "\n").split("\n")
    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith(INFO_PREFIXES):
            continue
        for pat in ERROR_PATTERNS:
            if re.match(pat, line):
                return True, stripped[:200]
    return False, ""


def _collect_error_lines(output: str) -> List[str]:
    """从整批输出里找出所有 Error 行（用于 paste 后的判断）

    ⚠️ paste 时提示符会和下一条命令/错误粘在一行：
           [SW1]Error: Unrecognized command found at "^" position.
       （没有换行）
       所以不能只看行首 —— 要把「提示符后面的内容」也切开来看。
    """
    errs = []
    for raw_line in output.replace("\r\n", "\n").split("\n"):
        # 把行首的提示符（如 [SW1] / <SW1>）剥掉
        line = raw_line.strip()
        m = re.match(r"^(?:<[^<>\s]{1,64}>|\[[^\[\]\s]{1,64}\])", line)
        if m:
            line = line[m.end():].strip()
        if not line:
            continue
        if line.startswith(INFO_PREFIXES):
            continue
        for pat in ERROR_PATTERNS:
            if re.match(pat, line):
                errs.append(line[:200])
                break
    return errs


# 控制台对象

class VrpConsole:
    """一台 VRP 设备的控制台（TCP 承载）

    用法::

        with VrpConsole(port=2002) as c:
            r = c.send_cmd("display version")
            print(r.output)
    """

    def __init__(
        self,
        port: int,
        host: str = "127.0.0.1",
        connect_timeout: float = 5.0,
        recv_timeout: float = 15.0,
    ):
        self.port = int(port)
        self.host = host
        self.connect_timeout = connect_timeout
        self.recv_timeout = recv_timeout
        self._sock: Optional[socket.socket] = None

# 连接

    def connect(self) -> None:
        """建立 TCP 连接"""
        self._sock = socket.create_connection(
            (self.host, self.port), timeout=self.connect_timeout
        )
        self._sock.settimeout(self.recv_timeout)

    @property
    def connected(self) -> bool:
        return self._sock is not None

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, *exc):
        self.close()

# 底层收发

    def _drain(self, wait: float = 0.3) -> bytes:
        """把缓冲区里残留的输出读干净（避免上一次的残留干扰）"""
        assert self._sock is not None
        old_timeout = self._sock.gettimeout()
        self._sock.settimeout(wait)
        chunks = []
        try:
            while True:
                data = self._sock.recv(65535)
                if not data:
                    break
                chunks.append(data)
        except (socket.timeout, TimeoutError):
            pass
        finally:
            self._sock.settimeout(old_timeout)
        return b"".join(chunks)

    def _send_raw(self, data: bytes) -> None:
        assert self._sock is not None
        self._sock.sendall(data)

# 读

    def read_until_prompt(
        self,
        timeout: Optional[float] = None,
        allow_more: bool = True,
        answer_yn: bool = False,
    ) -> Tuple[bytes, Optional[str], bool]:
        """读到提示符出现为止

        Args:
            timeout: 超时秒数，默认用 recv_timeout
            allow_more: 遇到 ``---- More ----`` 自动发空格翻页

        Returns:
            (raw_bytes, prompt, timed_out)
        """
        assert self._sock is not None
        to = timeout if timeout is not None else self.recv_timeout
        deadline = time.time() + to
        buf = b""
        yn_pos = 0

        while True:
            remaining = deadline - time.time()
            if remaining <= 0:
                return buf, extract_prompt(buf), True

            self._sock.settimeout(min(remaining, 1.0))
            try:
                chunk = self._sock.recv(4096)
            except (socket.timeout, TimeoutError):
                # 这一小段没数据，继续等到超时
                continue
            except OSError:
                return buf, extract_prompt(buf), True

            if not chunk:
                # 对端关了（设备重启/端口被占）
                return buf, extract_prompt(buf), True

            buf += chunk

            # 分页：见到 ---- More ---- 就发空格
            if allow_more and MORE_RE.search(buf):
                self._send_raw(b" ")
                buf = MORE_RE.sub(b"", buf)
                continue

            # Y/N 确认（如 nat server 知名端口）—— 在读循环里立刻答
            # （设备等一会儿没人答就自己回提示符了；等 read 完再答就晚了）
            # 判定：只要 buf 里出现「未应答的」YN 提示就答 ——
            # 不能要求 buf 以冒号结尾：设备可能一个 TCP 包就把
            # 「[Y/N]: + 提示符」全发过来 -> endswith 不成立 -> 漏答。
            if answer_yn:
                m = YN_RE.search(buf, yn_pos)
                if m is not None:
                    yn_pos = len(buf)
                    # 立刻答（设备等 [Y/N] 的窗口很短，不能 sleep）
                    self._send_raw(b"y\r")
                    continue

            p = extract_prompt(buf)
            if p is not None:
                return buf, p, False

# 发

    def send_cmd(
        self,
        cmd: str,
        timeout: Optional[float] = None,
        newline: str = "\r",
    ) -> CmdResult:
        """发一条命令并等它执行完

        ⚠️ 发送前先 _drain 清空残留（2026-12-18 实测）：
           wait_prompt 发的 `\r\n` 唤醒会留下一个 `\r\n<R1>` 回显，
           如果不清掉，send_cmd 的 read_until_prompt 会先读到这个残留的
           `<R1>` 就以为命令执行完了 → 只拿到 6 字节就返回。
        注意：不能无条件 drain 太久，wait=0.05 足够清掉残留。
        """
        t0 = time.time()
        self._drain(wait=0.05)          # 清掉上一次残留
        self._send_raw((cmd + newline).encode("utf-8"))
        # （实机发现）：逐条模式 send_cmd 遇到 Y/N 确认（如
        # `nat server ... www` 知名端口）不会回答 -> 设备超时后回提示符
        # -> 命令没生效但 send_cmd 判成功（"显示通过但没有"）。
        # -> answer_yn=True：在读取循环里一见到确认提示就发 y（分两步）。
        raw, prompt, timed_out = self.read_until_prompt(
            timeout=timeout, answer_yn=True)

        return CmdResult(
            cmd=cmd,
            output=raw.decode("utf-8", "ignore"),
            prompt=prompt,
            timed_out=timed_out,
            elapsed=time.time() - t0,
        )

    def send_cli(self, cmd: str, timeout: Optional[float] = None,
                 confirm_newline: bool = True) -> CmdResult:
        """发一条命令；若设备回显「回车」提示（如 save 第二问），补一个空回车

        用于处理 VRP 的两问一答：
            <R1>save
            The current configuration will be written to the device.
            Are you sure to continue?[Y/N]y
            ...<文件名确认>...
            <R1>
        """
        r = self.send_cmd(cmd, timeout=timeout)
        if r.timed_out:
            # 可能在等 y/N 或文件名确认
            self._send_raw(b"\r")
            raw, prompt, to = self.read_until_prompt(timeout=timeout or 20)
            if prompt:
                r.prompt = prompt
                r.timed_out = False
                r.output += raw.decode("utf-8", "ignore")
        return r

# 常用辅助

    def wait_prompt(self, timeout: float = 90.0) -> Optional[str]:
        """等设备启动完成（冒出一个提示符）

        ⚠️ 实测（2026-12-18）：**连接后设备不会主动发提示符**，
        必须发一个回车它才会回 ``\r\n<Huawei>``。

        所以这里先尝试读一小会儿；没收到就发回车再等。
        """
        # 先看设备是否已经在发数据（少数情况连接时会主动发）
        raw, prompt, timed = self.read_until_prompt(timeout=min(2.0, timeout))
        if prompt is not None:
            return prompt
        # 防火墙会回 `Username:`（不是提示符）——
        # read_until_prompt 等不到提示符就把数据丢了。
        # 记下这个状态 -> login() 不用再发回车（否则把 Username 空提交掉）。
        if b"Username" in raw or b"username" in raw.lower():
            self._saw_username = True
            return None

        # 发一个回车"唤醒"
        try:
            self._send_raw(b"\r\n")
        except OSError:
            return None

        raw2, prompt2, _ = self.read_until_prompt(timeout=max(timeout - 2.0, 5.0))
        if prompt2 is None:
            # 设备可能回的是「Username:」（防火墙要登录）——
            # read_until_prompt 等不到提示符就把数据丢了。
            # 记下这个状态 -> login() 不用再发回车（已经停在 Username 提示上）
            if b"Username" in raw2 or b"username" in raw2.lower():
                self._saw_username = True
        return prompt2

    # 上一次 wait_prompt 是否已经看到 Username:（防火墙登录态）
    _saw_username = False
    # 上一次 login 失败的原因（供 push_one_device 生成更准的错误信息）
    _login_reason = ""

    def read_until_text(
        self,
        keyword: str,
        timeout: float = 15.0,
    ) -> Tuple[bytes, bool]:
        """读到输出里出现某段文字为止（登录提示用）

        登录流程里设备回的是 ``Username:`` / ``Password:`` —— 不是提示符形式，
        所以不能用 ``read_until_prompt``（它会一直等到超时）。

        Returns:
            (buffer, found)
        """
        key_b = keyword.encode("utf-8")
        deadline = time.time() + timeout
        buf = b""

        while True:
            remaining = deadline - time.time()
            if remaining <= 0:
                return buf, (key_b in buf)

            self._sock.settimeout(min(remaining, 1.0))
            try:
                chunk = self._sock.recv(4096)
            except (socket.timeout, TimeoutError):
                continue
            except OSError:
                return buf, (key_b in buf)

            if not chunk:
                return buf, (key_b in buf)

            buf += chunk
            if key_b in buf:
                return buf, True

# 登录（防火墙需要）

    def login(
        self,
        username: str = "admin",
        password: str = "",
        new_password: str = "",
        timeout: float = 30.0,
        log: Optional[Callable[[str], None]] = None,
    ) -> Optional[str]:
        """如果设备要登录，就走登录流程

        eNSP 的 USG 防火墙（USG6000V）的 Console 带认证，
        交换机/路由器则直接是提示符。

        流程（实测，见 2026-12-06 记录）::

            Username: <账号>
            Password: <当前密码（出厂密码）>
            → The password needs to be changed. Change now? [Y/N]: y
            → Please enter old password: <当前密码>
            → Please enter new password: <新密码>
            → Please confirm new password: <新密码>
            → Info: Your password has been changed. ...
            → <USG6000V1>
            （登录成功）

        ⚠️ 密码不写死 —— 来自 Excel「设备清单」的「登录账号 / 登录密码」列。

        Args:
            username: 登录用户名
            password: 当前密码（初始密码或改过的密码）
            new_password: 新密码。若设备提示"密码需要修改"，改成这个。
                          为空则不改（若设备强制改密，会返回 None）
            timeout: 总超时

        Returns:
            登录后的提示符字符串；设备不需要登录或登录失败返回 None
        """
        say = log or (lambda _s: None)
        self._login_reason = ""          # 失败原因（供调用方给更准的错误）

        # 如果 wait_prompt 已经读到 Username:（设备停在登录提示）
        # -> 不要再发回车（多一个回车会把 Username 空提交掉）
        if not self._saw_username:
            # 先发回车，看设备回什么
            try:
                self._send_raw(b"\r\n")
            except OSError:
                self._login_reason = "console 无响应（发送失败）"
                return None

        # 设备两种可能回应：
        # · 不需要登录：回 `<HOSTNAME>`（提示符）
        # · 需要登录： 回 `Username:`
        # 用 read_until_prompt 只认提示符 —— 遇到 Username 会一直等到超时
        # （5 秒），如果设备慢一点就拿到空 buf -> 误判失败（测试偶发不稳定）。
        # 所以改用 read_until_text("Username") 直接等到 Username 出现；
        # 若超时再看 buf 里有没有提示符（不需要登录的设备）。
        if self._saw_username:
            # 已经停在 Username 提示上 -> 直接进入用户名校验
            self._saw_username = False
            found_user = True
            buf = b""        # 没读到新数据
        else:
            buf, found_user = self.read_until_text("Username", timeout=min(timeout, 5.0))
        text = buf.decode("utf-8", "ignore")
        prompt = extract_prompt(buf)
        if prompt is not None:
            return prompt            # 已经是提示符 → 设备不需要登录

        if not found_user:
            # 既没有 Username 也没有提示符 -> 再等一下（可能设备还在启动）
            buf2, found_user2 = self.read_until_text("Username", timeout=min(timeout, 5.0))
            text = buf2.decode("utf-8", "ignore")
            prompt2 = extract_prompt(buf2)
            if prompt2 is not None:
                return prompt2
            if not found_user2:
                # 设备完全没响应（既没有 Username 也没有提示符）
                self._login_reason = "console 无响应（既无提示符也无 Username 提示）"
                return None
            found_user = True

# 走到这里说明要登录
        say(f"    [登录] 设备需要认证（Username）")

        # 1) 发用户名
        self._send_raw((username + "\r\n").encode())
        buf, found = self.read_until_text("Password", timeout=10.0)
        if not found:
            say("    [登录] 发用户名后没等到 Password 提示")
            self._login_reason = "发用户名后没等到 Password 提示（设备响应异常）"
            return None

        # 2) 发密码
        if not password:
            say("    [登录] 没有提供密码，无法登录")
            return None
        self._send_raw((password + "\r\n").encode())
        buf, prompt, _ = self.read_until_prompt(timeout=15.0)
        text = buf.decode("utf-8", "ignore")

# 登录成功
        if prompt is not None:
            say(f"    [登录] 成功 → 提示符 {prompt}")
            return prompt

# 检查是否需要改密码
        if "password needs to be changed" in text.lower():
            say("    [登录] 设备要求改密码")
            if not new_password:
                say("    [登录] 没提供新密码，无法继续")
                return None

            # 回答 y
            self._send_raw(b"y\r\n")
            buf, found = self.read_until_text("old password", timeout=10.0)
            if not found:
                say("    [登录] y 之后没等到旧密码提示")
                return None

            # 旧密码
            self._send_raw((password + "\r\n").encode())
            buf, found = self.read_until_text("new password", timeout=10.0)
            if not found:
                say("    [登录] 旧密码之后没等到新密码提示")
                return None

            # 新密码
            self._send_raw((new_password + "\r\n").encode())
            buf, found = self.read_until_text("confirm new password", timeout=10.0)
            if not found:
                say("    [登录] 新密码之后没等到确认提示")
                return None

            # 确认新密码
            self._send_raw((new_password + "\r\n").encode())
            buf, prompt, _ = self.read_until_prompt(timeout=20.0)
            text = buf.decode("utf-8", "ignore")

            if prompt is not None:
                say(f"    [登录] 改密完成 → 提示符 {prompt}")
                return prompt

            # 改完可能要求重新登录
            if "Password" in text or "Username" in text:
                say("    [登录] 改密后需要重新登录")
                if "Username" not in text:
                    self._send_raw((username + "\r\n").encode())
                    self.read_until_prompt(timeout=10.0)
                self._send_raw((new_password + "\r\n").encode())
                buf2, prompt2, _ = self.read_until_prompt(timeout=20.0)
                if prompt2 is not None:
                    say(f"    [登录] 重新登录成功 → {prompt2}")
                    return prompt2

            say("    [登录] 改密后没能进入命令行")
            return None

# 登录失败
        if "Authentication fail" in text or "authentication fail" in text.lower():
            say(f"    [登录] 认证失败（用户名或密码不对）")
            self._login_reason = "认证失败（用户名/密码不对）"
            return None

        say(f"    [登录] 状态不明：{text[:80]!r}")
        self._login_reason = f"无响应或状态不明（{text[:60]!r}）"
        return None

    def return_to_user_view(self, hops: int = 4) -> bool:
        """循环 return，直到提示符是用户视图（<HOST> 尖括号）

        防止上一轮操作停在某个子视图（如 [R1-GE0/0/1]）时，
        后续命令发到了错误的视图。

        ⚠️ 2026-12-19 实测（方案E CORE1）：从「地址池子视图」发 return 时，
           设备回的是上层视图（[CORE1-ip-pool-pool-110] → [CORE1]，系统视图），
           而 `_last_prompt_kind` 把 `[CORE1]` 判成 "view"（系统视图）——
           循环里再发 `return` 才回到用户视图。**正常流程能回到用户视图**。
           但 save_config 的 prompt 可能是「提示符粘在输出末尾」，判断要稳。
        → 这里改成：每次循环先看提示符，是 view 就 `return`，直到 user。
        """
        for _ in range(hops):
            if self._last_prompt_kind() == "user":
                return True
            try:
                self.send_cmd("return", timeout=5.0)
            except OSError:
                return False
        return self._last_prompt_kind() == "user"

    def _last_prompt_kind(self) -> str:
        """读当前提示符类型（发个空回车看）"""
        try:
            self._send_raw(b"\r")
            raw, prompt, _ = self.read_until_prompt(timeout=3.0)
            if prompt:
                return "user" if prompt.startswith("<") else "view"
        except OSError:
            pass
        return ""

    def disable_paging(self) -> CmdResult:
        """关闭分页（``screen-length 0 temporary``）

        必须连接后第一件事就做，否则 ``display`` 类命令会卡在 ``---- More ----``。
        """
        return self.send_cmd("screen-length 0 temporary")

    def disable_logging(self) -> CmdResult:
        """关闭终端实时日志（``undo terminal monitor``）

        不关的话，设备打印的日志会混进命令输出，干扰判断。
        """
        return self.send_cmd("undo terminal monitor")

# 批量发送（paste）

    def paste_config(
        self,
        commands: List[str],
        timeout: float = 60.0,
        idle: float = 0.4,
        batch_size: int = 15,
    ) -> "PasteResult":
        """分批写出命令 + 靠提示符计数判断每批结束（借鉴 ensp-lab-automation）

        ⚠️ 2026-12-18 实测发现的坑（USG 防火墙 FW1）：
          一次 paste 94 条（约 3000 字节）→ 设备控制台的输入缓冲溢出，**丢数据**：
          输出停在 `[...untrust_to_ftp]ser` —— `service ftp` 的 "ser" 之后就没了，
          剩下的命令全丢，设备卡在 rule 视图（等输入）。
          → 所以**必须分批**：每批 batch_size（默认 15）条，批间等够提示符再发下一批。

        为什么快（相对逐条）
        --------------------
        逐条 `send_cmd`：每条都要等提示符 + idle，96 条 → 15~25 秒
        本方法：每批一次 write（\r 串联），靠「数提示符」判断这批完成
                → 96 条 ≈ 6 批 ≈ 3~5 秒

        关键做法（来自 zhugeqianli/ensp-lab-automation 的 vrp_console.py）
        ----------------------------------------------------------------
        1. 发送前先发一个裸 \r 冲掉提示符 —— eNSP 偶发把下一条命令的
           首字符当回显吃掉（"system-view" → "ystem-view"）。
        2. 用裸 \r 连接命令（不用 \r\n）—— 残留的 LF 会误答 y/n 提示。
        3. 每批：统计 PROMPT_RE 匹配数 >= 本批命令数 且通道空闲 → 本批完成。
        4. 遇 ---- More ---- 自动发空格（分页）。
        5. 任何 Error 行 → 记进结果（由调用方决定是否回退逐条）。

        Returns:
            PasteResult（ok / output / error_lines / timed_out）
        """
        import time as _time

        t0 = _time.time()
        cmds = [c for c in commands if c.strip()]
        need = len(cmds)
        all_output = []
        all_errors: List[str] = []
        paging_count = 0
        timed_out = False
        done_count = 0

        batches = [cmds[i:i + batch_size] for i in range(0, need, batch_size)]

        for bi, batch in enumerate(batches):
            batch_need = len(batch)

            # 1) 先发裸 \r 冲掉提示符（防首字符被吃）
            self._send_raw(b"\r")
            _time.sleep(0.15)
            self._drain(wait=0.1)

            # 2) 一次写出这一批（\r 串联）
            payload = ("\r".join(batch) + "\r").encode("utf-8")
            self._send_raw(payload)

            # 3) 读循环：数提示符 + 处理分页
            buf = b""
            yn_pos = 0               # 已处理到 buf 的哪个位置（避免重复应答）
            deadline = _time.time() + max(timeout / max(len(batches), 1) * 2, 10.0)
            last_data = _time.time()

            while _time.time() < deadline:
                remaining = deadline - _time.time()
                self._sock.settimeout(max(min(remaining, 0.5), 0.05))
                try:
                    chunk = self._sock.recv(65536)
                except (socket.timeout, TimeoutError):
                    chunk = b""
                    if buf and _time.time() - last_data >= idle:
                        have = len(self._prompt_token_count(buf))
                        if have >= batch_need:
                            break
                    continue
                except OSError:
                    break

                if not chunk:
                    break
                buf += chunk
                last_data = _time.time()

                # 分页：见到 ---- More ---- 就发空格
                if MORE_RE.search(buf):
                    self._send_raw(b" ")
                    buf = MORE_RE.sub(b"", buf)
                    paging_count += 1
                    if paging_count > 200:
                        break
                    continue

                # Y/N 确认提示（如 nat server 的 well-known 端口）
                # VRP 问 "Are you sure to continue?[Y/N]:" / "Are you sure to continue?:"
                # 如果不管，下一条命令的首字符会被当成回答 -> 错位。
                # 实现：用「处理位置 yn_pos」—— 只在 buf 的新增部分里检测 YN，
                # 有就发 y 回车；用位置而不是计数（一条提示会被 YN_RE 匹配多次：
                # "Are you sure" + "[Y/N]" 各 1 次 -> 计数会错）
                m = YN_RE.search(buf, yn_pos)
                if m and buf.rstrip().endswith((b":", b"?")):
                    # 先等提示完整（末尾冒号/问号）再答：人和程序都一样 ——
                    # 人看到提示 -> 输入 y -> 回车（y 和回车分开送达）。
                    yn_pos = len(buf)
                    _time.sleep(0.08)
                    self._send_raw(b"y")
                    _time.sleep(0.05)
                    self._send_raw(b"\r")
                    continue

                have = len(self._prompt_token_count(buf))
                if have >= batch_need and _time.time() - last_data >= idle:
                    break

            text = buf.decode("utf-8", "ignore")
            all_output.append(text)
            errs = _collect_error_lines(text)
            all_errors.extend(errs)

            have = len(self._prompt_token_count(buf))
            if have < batch_need:
                # 这一批没确认完成（可能设备响应慢或丢数据）
                timed_out = True
                # 继续下一批没意义：视图可能已乱
                if bi < len(batches) - 1:
                    break
            else:
                done_count += batch_need

        text_all = "".join(all_output)
        # 去掉 ANSI 转义序列（\x1b[...），否则 error 行可能带控制码
        text_all = ANSI_RE.sub("", text_all)

        return PasteResult(
            ok=(len(all_errors) == 0 and not timed_out),
            output=text_all,
            error_lines=all_errors,
            command_count=done_count,
            elapsed=_time.time() - t0,
            timed_out=timed_out,
        )

    @staticmethod
    def _prompt_token_count(buf: bytes) -> List[bytes]:
        """数一数 buffer 里有多少个提示符 token（用于 paste 判断完成）"""
        out = []
        for m in PROMPT_RE_LINE.finditer(buf):
            tok = m.group(1)
            if _looks_like_prompt(tok):
                out.append(tok)
        return out

    def save_config(self, timeout: float = 60.0) -> CmdResult:
        """保存配置（处理 VRP 的交互式确认）

        不同版本 VRP 的 save 交互不一样（实测 2026-12-18）：

        **S3700/S5700（V200R003）** — 三问一答::

            <ACC1>save
            The current configuration will be written to the device.
            Are you sure to continue?[Y/N]y
            Info: Please input the file name ( *.cfg, *.zip ) [vrpcfg.zip]:
            （回车）
            Now saving the current configuration to the slot 0.
            Save the configuration successfully.

        **AR2220** — 问句后直接回提示符::

            <R1>save
              The current configuration will be written to the device.
              Are you sure to continue? (y/n)[n]:
            <R1>              ← 设备不等待输入就回了提示符（默认 n = 不保存）

        ⚠️ 所以**不能看"有没有提示符"来判断是否问过**，
           要看**输出里有没有确认问句**。有问句就要回 y。

        ⚠️ 老版本 VRP 不支持 `save force`（会报 Invalid file name）。

        Returns:
            CmdResult（output 含全部交互输出，prompt 是最后的提示符）
        """
        t0 = time.time()
        full_output = ""

        # 发 save 用 \r 而不是 \r\n
        # AR2220 上 `save\r\n` 会被当成"回车=接受默认[n]"，
        # 直接不保存就返回提示符。
        # 用 `save\r` 才会正常显示 (y/n)[n]: 并等待用户输入。
        self._send_raw(b"save\r")
        buf, prompt, _ = self.read_until_prompt(timeout=10.0)
        full_output += buf.decode("utf-8", "ignore")

        # 判断是否需要回答
        need_answer = self._asks_confirmation(full_output)

        if not need_answer:
            # 不需要确认，直接完成
            return CmdResult(cmd="save", output=full_output, prompt=prompt,
                             timed_out=(prompt is None),
                             elapsed=time.time() - t0)

        # 有确认问句 -> 回 y（分两步：y + 回车 —— 和人的操作一致）
        time.sleep(0.08)
        self._send_raw(b"y")
        time.sleep(0.05)
        self._send_raw(b"\r")
        buf, prompt, _ = self.read_until_prompt(timeout=10.0)
        full_output += buf.decode("utf-8", "ignore")

        # 是否还问文件名？
        if self._asks_filename(full_output):
            time.sleep(0.08)
            self._send_raw(b"\r")
            buf, prompt, _ = self.read_until_prompt(timeout=timeout)
            full_output += buf.decode("utf-8", "ignore")

        # 确认是否保存成功；没成功说明可能还卡在某个提示
        if "successfully" not in full_output.lower() and prompt is None:
            return CmdResult(cmd="save", output=full_output, prompt=prompt,
                             timed_out=True, elapsed=time.time() - t0)

        return CmdResult(cmd="save", output=full_output, prompt=prompt,
                         elapsed=time.time() - t0)

    @staticmethod
    def _asks_confirmation(text: str) -> bool:
        """save 输出里有没有"是否继续"的确认问句"""
        low = text.lower()
        return ("[y/n]" in low) or ("(y/n)" in low) or \
               ("continue?" in low) or ("sure to continue" in low)

    @staticmethod
    def _asks_filename(text: str) -> bool:
        """save 输出里有没有问文件名"""
        low = text.lower()
        return ("file name" in low) or ("vrpcfg.zip" in low) or \
               ("*.cfg, *.zip" in low)
