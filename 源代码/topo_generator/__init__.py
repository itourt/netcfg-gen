"""M4：eNSP 拓扑文件（.topo）生成

把 Excel 描述的网络方案，生成可以直接在 eNSP 打开的 .topo 文件。

用法：
    from topo_generator import generate_topo
    generate_topo(model, "output/topo/网络拓扑.topo")

模块划分：
    layout_bridge.py  数据翻译 + 分区/注释自动推断
    topo_writer.py    XML 拼装 + 文件写入
    （坐标计算在 topo_layout/engine.py）
"""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional

from core.models import NetworkModel

from .layout_bridge import LayoutPlan, build_plan
from .topo_writer import TopoWriter


def generate_topo(
    model: NetworkModel,
    output_path: str | Path,
    extra_zones: Optional[List[dict]] = None,
    extra_notes: Optional[Dict[str, str]] = None,
) -> tuple[Path, LayoutPlan, List[str]]:
    """生成 .topo 文件。

    Args:
        model: 网络数据模型
        output_path: 输出路径
        extra_zones: 用户自定义分区（覆盖自动推断）
        extra_notes: 用户自定义注释（覆盖自动推断）

    Returns:
        (文件路径, 布局方案, 警告列表)
    """
    plan = build_plan(model, extra_zones=extra_zones, extra_notes=extra_notes)

    writer = TopoWriter(model, plan)
    path = writer.save(output_path)

    warnings = list(plan.warnings) + list(writer.warnings)
    return path, plan, warnings


def build_topo_text(
    model: NetworkModel,
    extra_zones: Optional[List[dict]] = None,
    extra_notes: Optional[Dict[str, str]] = None,
) -> tuple[str, LayoutPlan, List[str]]:
    """只生成文本，不写文件（GUI 预览用）"""
    plan = build_plan(model, extra_zones=extra_zones, extra_notes=extra_notes)
    writer = TopoWriter(model, plan)
    text = writer.build()
    warnings = list(plan.warnings) + list(writer.warnings)
    return text, plan, warnings


__all__ = [
    "generate_topo",
    "build_topo_text",
    "build_plan",
    "LayoutPlan",
    "TopoWriter",
]
