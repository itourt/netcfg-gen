"""判定规则 —— 拿设备输出对比 Excel 里写的「判定规则」

规则格式在 Excel「验证清单」的「判定规则」列。支持 5 种：

    contains: XXX          输出里要有 XXX
    not_contains: XXX      输出里不能有 XXX
    regex: 模式            正则匹配（不区分大小写）
    packet_loss==0         丢包率等于 0（ping 用）
    equals: XXX            输出去掉首尾空白后完全等于 XXX

几种常见坑，写在前面：

1. 设备输出里带着命令回显
   `display nat server` 的输出第一行就是 `display nat server` 自己。
   如果规则是 `not_contains: easyip`，回显里恰好出现这个词就会误判。
   所以先把第一行（命令回显）和提示符行去掉再比对。

2. 丢包率有两种写法
   AR/S 系列：`0.00% packet loss`
   某些设备：`0% 丢包`
   还有 `100% packet loss`（注意 100 和 0 的匹配顺序，不能只抓两位数字）。

3. 判定规则是用户从 Excel 填的，不合法就报错 —— 不要静默判 False。
   这跟 validator 里校验「判定规则」那一列是同一套前缀，别改岔了。
"""

from __future__ import annotations

import re
from typing import Tuple

# 规则前缀，跟 core/validator.py 里的 VALID_RULE_PREFIXES 保持一致
PREFIXES = ("contains:", "not_contains:", "regex:", "packet_loss==", "equals:", "field:")


def strip_echo(text: str, cmd: str = "") -> str:
    """去掉命令回显和提示符行，只留命令真正的输出

    设备会在输出开头把命令本身回显一遍（有时每行都重复），
    末尾还会带一行 `<HOSTNAME>` / `[HOSTNAME-xxx]` 提示符。
    """
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if cmd:
        cmd_stripped = cmd.strip()
        # 设备回显通常是 `<R1>display xx`（提示符 + 命令在同一行）—— 有时也有单独行
        while lines:
            first = lines[0].strip()
            if first == cmd_stripped or first.endswith(cmd_stripped):
                lines.pop(0)
            else:
                break
    # 末尾的提示符行：<xxx> 或 [xxx]
    while lines and re.fullmatch(r"\s*[<\[][^<>\[\]]{1,64}[>\]]\s*", lines[-1]):
        lines.pop()
    return "\n".join(lines).strip()


def parse_loss_rate(text: str):
    """从 ping 输出里抠出丢包百分比（0~100 的数字），抠不到返回 None

    兼容 `5 packet(s) transmitted ... 0 packet(s) received ... 0.00% packet loss`
    和中文设备的 `0% 丢包` / `100% 丢包`。
    """
    m = re.search(r"(\d+(?:\.\d+)?)\s*%\s*(?:packet\s+)?loss", text, re.IGNORECASE)
    if m is None:
        m = re.search(r"(\d+(?:\.\d+)?)\s*%\s*丢包", text)
    if m is None:
        return None
    return float(m.group(1))


def _squash(text: str) -> str:
    """把连续空白压成一个空格再比对

    设备输出经常是 `Total :    2`（冒号、数字之间空格个数不固定），
    Excel 里手写的规则可能只打了一个空格。直接 `in` 会对不上，
    所以两边都压一下再比 —— 不改变内容，只是忽略「多了几个空格」。
    """
    return re.sub(r"\s+", " ", text).strip()


def judge(output: str, rule: str, cmd: str = "") -> Tuple[bool, str]:
    """按规则判定。返回 (通过?, 一句话说明)

    说明那句话会写进报告里的「实际」列，所以尽量说人话。
    """
    rule = (rule or "").strip()
    if not rule:
        return False, "判定规则为空"

    out = strip_echo(output, cmd)

    if rule.startswith("contains:"):
        needle = rule[len("contains:"):].strip()
        if not needle:
            return False, "contains: 后面没写要匹配的内容"
        ok = _squash(needle) in _squash(out)
        return ok, (f"输出里有「{needle}」" if ok else f"输出里找不到「{needle}」")

    if rule.startswith("not_contains:"):
        needle = rule[len("not_contains:"):].strip()
        if not needle:
            return False, "not_contains: 后面没写要排除的内容"
        ok = _squash(needle) not in _squash(out)
        return ok, (f"输出里没有「{needle}」" if ok else f"输出里出现了「{needle}」")

    if rule.startswith("regex:"):
        pattern = rule[len("regex:"):].strip()
        try:
            ok = re.search(pattern, out, re.IGNORECASE) is not None
        except re.error as exc:
            return False, f"正则写错了：{exc}"
        return ok, ("正则匹配成功" if ok else f"正则「{pattern}」没匹配上")

    if rule.startswith("packet_loss=="):
        try:
            want = float(rule[len("packet_loss=="):].strip())
        except ValueError:
            return False, f"丢包率写成了非数字：{rule}"
        got = parse_loss_rate(out)
        if got is None:
            return False, "输出里没找到丢包率（ping 没跑成？）"
        # 设备打出来的是 0.00 / 100.00，比浮点相等更稳的是允许一点点误差
        ok = abs(got - want) < 0.01
        return ok, f"丢包 {got:g}%（期望 {want:g}%）"

    if rule.startswith("equals:"):
        want = rule[len("equals:"):].strip()
        ok = out.strip() == want
        return ok, ("输出与期望一致" if ok else f"输出不等于「{want}」")

    if rule.startswith(_FIELD_RULE_PREFIX):
        return judge_field(out, rule)

    # 既不识别前缀，也不知道怎么判
    return False, f"不认识的判定规则：{rule}"


# 字段断言（新增，M7.6 ①）
# 为什么加：contains: easyip 只能证明「配了」，证不了「配对了」。
# 比如 VRRP 只要有一行含 Master 就过 —— 哪怕 VRID 20 是 Backup、
# 只有 VRID 30 是 Master，contains 也照样通过。
# 语法（判定规则列写这个）：
# field: VRID=20 State=Master
# -> 在输出里找「VRID 是 20 的那一行」，那一行的 State 列必须是 Master
# field: Destination/Mask=192.168.0.0/16 NextHop=202.100.1.2
# -> 在路由表里找目的网段那一行，看 NextHop 列对不对
# 原理：display 输出是表格（第一段带表头的行），把表头里出现的词当列名，
# 找「有一列等于 key 值」的行，再断言该行的另一列等于期望值。
# 找不到表头/列 -> 判失败并说明原因（不静默通过）。

_FIELD_RULE_PREFIX = "field:"

# 这些词出现在表头行时才认为是「表格开始」；避免把说明文字误当表头
_TABLE_HEADER_HINTS = ("State", "VRID", "Destination/Mask", "Interface",
                       "Inside IP/Port", "Global IP/Port", "Rule", "RULE NAME")


def parse_field_rule(rule: str) -> list:
    """把 'field: A=1 B=2' 拆成 [(A,1),(B,2)]；不合法返回 []"""
    body = rule[len(_FIELD_RULE_PREFIX):].strip()
    out = []
    for tok in body.split():
        if "=" not in tok:
            return []
        k, v = tok.split("=", 1)
        k, v = k.strip(), v.strip()
        if not k or not v:
            return []
        out.append((k, v))
    return out


def _find_table_lines(out: str):
    """从输出里找出「表格区」的行 + 它的表头

    返回 (header_tokens, rows)；
    header_tokens: 表头各列名（按出现顺序）
    rows: 表格数据行的 str 列表
    """
    lines = [l for l in out.split("\n") if l.strip()]
    # 找表头行：同时含多个已知列名 / 或含第一个 key（后面由调用方再匹配）
    for i, line in enumerate(lines):
        hits = sum(1 for h in _TABLE_HEADER_HINTS if h.lower() in line.lower())
        if hits >= 2:
            header = line.split()
            rows = []
            for l in lines[i + 1:]:
                s = l.strip()
                if not s:
                    continue
                if set(s) <= set("—- "):   # 分隔线 ----
                    continue
                rows.append(s)
            return header, rows
    return [], []


def _row_field(row: str, header: list, key: str, want: str) -> bool:
    """这一行里 key 列的值是不是 want

    按表头位置取列：先把行按空白切开，再按表头列名对齐；
    取不到对齐时退化为整行里「key 后面跟 want」的字面判断。
    """
    toks = row.split()
    # 尝试按表头列名定位：找到表头里 key 所在列
    try:
        col = [h.lower() for h in header].index(key.lower())
    except ValueError:
        return _squash(f"{key} {want}") in _squash(row)
    if col < len(toks) and toks[col].lower() == want.lower():
        return True
    return _squash(want) in _squash(row)


def judge_field(out: str, rule: str) -> Tuple[bool, str]:
    """field: 规则判定"""
    pairs = parse_field_rule(rule)
    if not pairs:
        return False, f"field 规则格式不对：{rule}（应为 field: 列=值 列=值）"

    header, rows = _find_table_lines(out)
    if not rows:
        return False, "输出里没找到表格（没有表头行）"

    # 第一条 key=value 是「定位条件」，其余是「断言」
    loc_key, loc_val = pairs[0]
    targets = [r for r in rows if _row_field(r, header, loc_key, loc_val)]
    if not targets:
        return False, f"表格里找不到 {loc_key}={loc_val} 的那一行"

    for r in targets:
        # 对该行的每一条断言逐个检查
        checks = pairs[1:] if len(pairs) > 1 else pairs
        all_ok = True
        for k, v in checks:
            if not _row_field(r, header, k, v):
                all_ok = False
                break
        if all_ok:
            desc = " ".join(f"{k}={v}" for k, v in checks)
            return True, f"找到 {loc_key}={loc_val} 的行，{desc} 全部符合"
    return False, (f"找到 {loc_key}={loc_val} 的行，但 {' '.join(f'{k}={v}' for k, v in (pairs[1:] or pairs))} 不匹配")
