"""M5：串口下发（可选功能）

⚠️ 定位
======
**可选项**——不做也能用（右键导入 cfg）。
做了只是把 9 台设备的「4 分钟手工导入」压成「一键」。

⚠️ 独立性
========
本包**只读 model 和 txt 目录**，不修改 core / generators。
删掉 ``pusher/`` 目录，主流程照常运行。

⚠️ 技术要点
===========
eNSP 的「串口号」**不是 Windows COM 口**，而是本地 TCP 端口：
    连 127.0.0.1:2002 == 登录 CORE1 的 Console
所以只用标准库 socket，**零第三方依赖**。
"""

from .console import CmdResult, VrpConsole, extract_prompt, has_error
from .pusher import (
    DevicePushResult,
    PushReport,
    order_devices,
    push_all,
    push_one_device,
    read_txt_commands,
)

__all__ = [
    "CmdResult",
    "VrpConsole",
    "extract_prompt",
    "has_error",
    "DevicePushResult",
    "PushReport",
    "order_devices",
    "push_all",
    "push_one_device",
    "read_txt_commands",
]
