"""生成器调度：按型号选生成器，按依赖顺序批量生成。

对外接口（为 GUI 预留）：
    generate_all(model, project_root, progress) -> List[GenerateResult]

设计：不碰文件系统，只返回结果。写文件由 caller 决定。
"""

from __future__ import annotations

import os
from typing import Callable, Dict, List, Optional, Type

from core.models import Device, NetworkModel

from .base import BaseGenerator, GenerateResult
from .firewall_generator import FirewallGenerator
from .router_generator import RouterGenerator
from .switch_generator import SwitchGenerator


# : 型号 -> 生成器类
GENERATOR_MAP: Dict[str, Type[BaseGenerator]] = {
    "S5700": SwitchGenerator,
    "S3700": SwitchGenerator,
    "AR2220": RouterGenerator,
    "USG6000V": FirewallGenerator,
}

# : 不需要生成配置的设备（终端类）
SKIP_MODELS = {"PC", "Server"}

# : 端口类设备（只需生成"关日志"命令，无配置）
TERMINAL_MODELS = {"PC", "Server"}


def get_generator(model_name: str, project_root: str) -> Optional[BaseGenerator]:
    """按型号获取生成器实例"""
    cls = GENERATOR_MAP.get(model_name)
    if cls is None:
        return None
    if cls is SwitchGenerator:
        return SwitchGenerator(project_root, model_name)
    return cls(project_root)


def sort_devices(model: NetworkModel) -> List[Device]:
    """按「依赖顺序」排序设备。

    排序规则：
    1. 先按 layer 升序（用户定义的配置层级）
    2. 同层内按 role 排序（access → core → firewall → router → isp）
    3. 同 role 内按名字排序（保证输出稳定）
    """
    role_order = {
        "access": 10,
        "core": 20,
        "firewall": 30,
        "router": 40,
        "isp": 50,
        "other": 60,
    }

    def key(d: Device):
        return (
            d.layer if d.layer else 999,
            role_order.get((d.role or "other").lower(), 60),
            d.name,
        )

    return sorted(model.devices, key=key)


def generate_all(
    model: NetworkModel,
    project_root: str,
    progress: Optional[Callable[[str], None]] = None,
) -> List[GenerateResult]:
    """按依赖顺序生成所有设备的配置。

    参数：
        model: M1 产出的网络模型
        project_root: 项目根目录（用于找骨架）
        progress: 进度回调（GUI 用）

    返回：
        List[GenerateResult]，按依赖顺序排列
    """
    results: List[GenerateResult] = []
    devices = sort_devices(model)
    total = len(devices)

    for idx, dev in enumerate(devices, 1):
        if progress:
            progress(f"[{idx}/{total}] {dev.name}（{dev.model}）")

        if dev.model in SKIP_MODELS:
            # 终端设备：无需配置
            continue

        gen = get_generator(dev.model, project_root)
        if gen is None:
            r = GenerateResult(
                device=dev.name,
                model=dev.model,
                cfg_text="",
                push_commands=[],
                warnings=[f"不支持的型号 {dev.model}，跳过"],
            )
            results.append(r)
            if progress:
                progress(f"  ⚠ 型号 {dev.model} 不支持，已跳过")
            continue

        result = gen.generate(dev, model, progress=None)
        results.append(result)

        if progress:
            if result.warnings:
                for w in result.warnings:
                    progress(f"  ⚠ {w}")
            progress(f"  ✓ 生成 {len(result.cfg_text)} 字节")

    return results


def write_outputs(
    results: List[GenerateResult],
    out_dir: str,
    progress: Optional[Callable[[str], None]] = None,
    plan_name: str = "",
) -> Dict[str, str]:
    """把生成结果写到磁盘。

    输出结构（2026-12-18 改：**每套方案一个文件夹**，避免多个方案混在一起）：
        out_dir/cfg/<方案名>/01_DEVICE.cfg      完整配置（导入 eNSP 用）
        out_dir/txt/<方案名>/01_DEVICE.txt      逐条命令（串口下发用）
        out_dir/cfg/<方案名>/manifest.txt       清单
    方案名 = Excel 文件名去扩展名（如 测试数据.xlsx → 测试数据）。
    plan_name 为空时退回旧布局（向后兼容）。

    返回：{设备名: cfg 路径}
    """
    if plan_name:
        cfg_dir = os.path.join(out_dir, "cfg", plan_name)
        txt_dir = os.path.join(out_dir, "txt", plan_name)
        manifest_dir = cfg_dir
    else:
        cfg_dir = os.path.join(out_dir, "cfg")
        txt_dir = os.path.join(out_dir, "txt")
        manifest_dir = out_dir
    os.makedirs(cfg_dir, exist_ok=True)
    os.makedirs(txt_dir, exist_ok=True)

    written: Dict[str, str] = {}
    manifest: List[str] = ["# 生成清单", ""]

    for idx, r in enumerate(results, 1):
        safe_name = r.device.replace("/", "_").replace("\\", "_")
        base = f"{idx:02d}_{safe_name}"

        cfg_path = os.path.join(cfg_dir, base + ".cfg")
        with open(cfg_path, "wb") as f:
            f.write(r.cfg_text.encode("utf-8"))

        txt_path = os.path.join(txt_dir, base + ".txt")
        with open(txt_path, "w", encoding="utf-8", newline="\r\n") as f:
            for cmd in r.push_commands:
                f.write(cmd + "\n")

        written[r.device] = cfg_path
        manifest.append(f"{base}")
        manifest.append(f"  型号：{r.model}")
        manifest.append(f"  配置：{len(r.cfg_text)} 字节")
        manifest.append(f"  命令：{len(r.push_commands)} 条")
        if r.warnings:
            for w in r.warnings:
                manifest.append(f"  ⚠ {w}")
        manifest.append("")

        if progress:
            progress(f"  写出 {base}.cfg / .txt")

    with open(os.path.join(manifest_dir, "manifest.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(manifest))

    return written
