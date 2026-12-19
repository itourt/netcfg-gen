"""「能不能自动验证」的唯一判定口（2026-12-18）

用户要求：**自动测试项和不能自动测试项必须严格明确**。
原来只有一句「设备没有串口 → 人工」，但没有统一的定义，
模板、校验、runner、报告、AI 技能里各写各的。现在收在一处：

    mode_of(device, method) -> "自动" | "人工"

规则（严格、唯一，别的地方不许自己再判）：

    1. 设备没有串口（com_port == 0）  →  **人工**
       PC 和服务器在 eNSP 里没有命令行控制台，程序碰不到。
       这是硬约束，写什么都不改 —— 就算 Excel 里填了「自动」，也只能人工。
    2. 填了「人工」                    →  **人工**
    3. 其余（填「自动」或留空）        →  **自动**

为什么以「串口号」为准而不是以「型号」为准：
    串口号是设备清单里用户填的、也是 runner 真正用来连的东西 ——
    判定和执行看的必须是同一个数，否则会出现「标了自动但连不上」的假象。
"""

from __future__ import annotations


def mode_of(device, method: str = "") -> str:
    """这一条验证项能不能自动 —— 返回 "自动" 或 "人工"

    Args:
        device: 设备对象（有 com_port 属性），或直接传串口号（int）
        method: 验证清单里「验证方式」列的值（自动 / 人工 / 空）
    """
    if method and method.strip() == "人工":
        return "人工"

    if isinstance(device, (int, str)):
        try:
            port = int(device)
        except (ValueError, TypeError):
            port = 0
    else:
        port = int(getattr(device, "com_port", 0) or 0)

    return "自动" if port > 0 else "人工"
