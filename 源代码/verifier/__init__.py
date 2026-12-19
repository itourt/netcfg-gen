"""M7：验证模块（可选）

按 Excel「验证清单」Sheet 自动跑一遍：连串口发命令 → 按判定规则判对错 → 出报告。

三个文件各干一件事：
    judge.py    判定规则（contains / regex / packet_loss / equals …）
    runner.py   连设备、发命令、收集结果
    report.py   写两份 Markdown（验证清单 + 验证报告）

可选项，不影响主流程：删掉 verifier/ 目录，main.py / generate_cfg.py / push_config.py 照常跑。
"""

from .judge import judge, parse_loss_rate, strip_echo
from .report import build_checklist_md, build_report_md
from .runner import VerifyResult, run_verifies

__all__ = [
    "VerifyResult",
    "run_verifies",
    "judge",
    "parse_loss_rate",
    "strip_echo",
    "build_checklist_md",
    "build_report_md",
]
