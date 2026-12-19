"""把验证结果写成两份 Markdown

  验证清单_<方案>.md   —— 还没跑的时候拿给人看的：要做哪些事
  验证报告_<方案>.md   —— 跑完之后的结果：过没过、没过的话长啥样

两份都放在 output/<方案名>/ 下面（跟 cfg / txt 一个文件夹）。

报告里「失败详情」是给人排查用的，所以会带上命令的原始输出。
输出太长就截最后 40 行 —— 前面多半是回显和提示符，没信息。
"""

from __future__ import annotations

import time
from typing import List

from .runner import VerifyResult

# 状态 -> 表格里的符号
STATUS_ICON = {
    "pass": "✅",
    "fail": "❌",
    "manual": "🖐 人工",
    "error": "⚠️",
}


def _cell(text: str) -> str:
    """表格单元格里不能有换行和竖线"""
    return (text or "").replace("|", "\\|").replace("\n", " ").strip()


def build_checklist_md(model, plan_name: str = "") -> str:
    """「验证清单」—— 验证项的表格（自动执行之前看的那份）"""
    from .mode import mode_of

    title = f"# 验证清单{(' · ' + plan_name) if plan_name else ''}"
    lines = [title, "",
             "> 来自 Excel「验证清单」Sheet，程序按这张表逐条执行。", "",
             "| # | 验证项 | 在哪台设备 | 命令 | 期望 | 判定规则 | 关键 | 验证方式 |",
             "|---|---|---|---|---|---|---|---|"]
    for v in model.verifies:
        dev = model.get_device(v.device)
        how = mode_of(dev, getattr(v, "method", "")) if dev else "手工"
        lines.append(
            f"| {v.seq} | {_cell(v.name)} | {_cell(v.device)} | "
            f"`{_cell(v.command)}` | {_cell(v.expect)} | "
            f"`{_cell(v.rule)}` | {'是' if v.critical else '否'} | {how} |"
        )

    auto = [v for v in model.verifies
            if model.get_device(v.device) and
            mode_of(model.get_device(v.device), getattr(v, "method", "")) == "自动"]
    manual = [v for v in model.verifies if v not in auto]

    lines += ["", "## 验证方式说明（严格区分）", "",
              "| 方式 | 含义 | 适用设备 |", "|---|---|---|",
              "| **自动** | 程序通过串口下发命令 + 按判定规则自动判对错 | "
              "有串口的设备（交换机 / 路由器 / 防火墙） |",
              "| **人工** | 人在 eNSP 里手动执行命令 | PC / 服务器（没有串口，程序碰不到）"
              "，或你标了「人工」的项 |",
              ""]

    if manual:
        lines += ["## 需要人工执行的（电脑/服务器没有串口）", ""]
        for v in manual:
            lines.append(f"- **#{v.seq} {v.name}** —— 在 `{v.device}` 上执行 `{v.command}`，"
                         f"期望：{v.expect}")

    lines.append("")
    return "\n".join(lines)


def build_report_md(results: List[VerifyResult], plan_name: str = "") -> str:
    """「验证报告」—— 跑完的结果"""
    total = len(results)
    n_pass = sum(1 for r in results if r.status == "pass")
    n_fail = sum(1 for r in results if r.status == "fail")
    n_manual = sum(1 for r in results if r.status == "manual")
    n_error = sum(1 for r in results if r.status == "error")

    # 结论：有 fail/error 就是没过；有 manual 只能算「部分验证」
    if n_fail or n_error:
        verdict = "**未通过**"
        if n_fail:
            bad = [r for r in results if r.status == "fail"]
            verdict += f"（{n_fail} 条失败：" + "、".join(f"#{r.seq} {r.name}" for r in bad[:5]) + "）"
    elif n_manual:
        verdict = f"**自动部分通过**（还有 {n_manual} 条需人工在 eNSP 里执行）"
    else:
        verdict = "**全部通过**"

    lines = [
        f"# 网络验证报告{(' · ' + plan_name) if plan_name else ''}",
        "",
        f"生成时间：{time.strftime('%Y-%m-%d %H:%M')}",
        "",
        "## 总览",
        "",
        f"- 验证项：{total}",
        f"- 通过：{n_pass}",
        f"- 失败：{n_fail}",
        f"- 需人工：{n_manual}",
        f"- 无法执行：{n_error}",
        f"- 结论：{verdict}",
        "",
        "> 验证方式（严格区分）：**自动** = 程序通过串口执行并判定（交换机 / 路由器 / 防火墙）；"
        "**人工** = 在 eNSP 里手动执行（PC / 服务器没有串口，程序碰不到）",
        "",
        "## 明细（期望 vs 实际）",
        "",
        "| # | 验证项 | 设备 | 命令 | 期望 | 实际 | 结果 | 验证方式 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        how = "人工" if r.status == "manual" else "自动"
        lines.append(
            f"| {r.seq} | {_cell(r.name)} | {_cell(r.device)} | "
            f"`{_cell(r.command)}` | {_cell(r.expect)} | {_cell(r.actual)} | "
            f"{STATUS_ICON.get(r.status, r.status)} | {how} |"
        )

    bad = [r for r in results if r.status in ("fail", "error")]
    if bad:
        lines += ["", "## 失败详情", ""]
        for r in bad:
            lines.append(f"### #{r.seq} {r.name}")
            lines.append("")
            lines.append(f"- 设备：{r.device}")
            lines.append(f"- 命令：`{r.command}`")
            lines.append(f"- 判定规则：`{r.rule}`")
            lines.append(f"- 说明：{r.actual}")
            # 失败分层（）
            reason = getattr(r, "failure_reason", "") or ""
            layer = {"config": "配置问题（命令执行了，但结果不对）",
                     "device": "设备问题（连不上 / 设备不在清单）",
                     "command": "命令问题（命令不支持 / 超时）",
                     "" : ""}.get(reason, "")
            if layer:
                lines.append(f"- 失败分层：{layer}")
            if r.output:
                tail = r.output.replace("\r", "").strip().split("\n")[-40:]
                lines.append("- 实际输出：")
                lines.append("")
                lines.append("```")
                lines += tail
                lines.append("```")
            lines.append("")

    manual = [r for r in results if r.status == "manual"]
    if manual:
        lines += ["", "## 需人工验证（设备没有串口）", ""]
        for r in manual:
            lines.append(f"- **#{r.seq} {r.name}**：在 `{r.device}` 上执行 `{r.command}`，"
                         f"期望：{r.expect}")
        lines.append("")

    lines.append("")
    return "\n".join(lines)
