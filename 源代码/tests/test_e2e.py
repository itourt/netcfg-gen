"""M9：端到端回归测试

目的
====
把 M1 → M2 → M3 → M4 串成一条完整链路跑一遍，验证：

    ① 链路完整：Excel 进 → 9 份 cfg + 9 份 txt + 1 份 topo 出
    ② 内容正确：关键配置项都生成对了
    ③ 可复现：同样的输入两次运行，产物一致（时间戳除外）
    ④ 有基准：与上一次运行对比，能发现意外变化

用法
====
    # 跑一次回归（会更新基准快照）
    python tests/test_e2e.py

    # 只看结果，不更新基准
    python tests/test_e2e.py --no-save

    # 与基准对比，报告差异
    python tests/test_e2e.py --diff

基准快照位置
============
    tests/baseline/snapshot.json      ← 结构化摘要（数量、哈希、关键检查）
    tests/baseline/cfg/*.cfg          ← 完整 cfg 副本（用于逐字节对比）
    tests/baseline/txt/*.txt
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

EXCEL = ROOT / "cases" / "示例方案" / "测试数据.xlsx"
OUT = ROOT / "output"
PLAN = EXCEL.stem           # 2026-12-18：方案名 = Excel 文件名（cfg/txt 按方案分文件夹）
BASELINE = ROOT / "tests" / "baseline"

#: 配置里会随每次运行变化的内容（对比时要抹掉）
VOLATILE_PATTERNS = [
    (rb"!Last configuration was saved at [^\r\n]*",
     b"!Last configuration was saved at <TIME>"),
]


# ============================================================
# 工具函数
# ============================================================

def normalize(raw: bytes) -> bytes:
    """抹掉每次运行会变的内容，用于稳定比对"""
    for pat, repl in VOLATILE_PATTERNS:
        raw = re.sub(pat, repl, raw)
    return raw


def digest(raw: bytes) -> str:
    return hashlib.md5(normalize(raw)).hexdigest()[:12]


def human_size(n: int) -> str:
    if n < 1024:
        return f"{n}B"
    if n < 1024 * 1024:
        return f"{n/1024:.1f}K"
    return f"{n/1024/1024:.1f}M"


# ============================================================
# 链路执行
# ============================================================

def run_chain(use_topo: bool = True) -> Tuple[float, List[str]]:
    """跑完整的 M1→M2→M3→M4 链路。

    Returns:
        (耗时秒, 输出行列表)
    """
    cmd = [
        sys.executable, "auto_all.py", str(EXCEL),
        "--out", str(OUT),
    ]
    if use_topo:
        cmd += ["--make-topo",
                str(OUT / "topo" / PLAN / f"{PLAN}.topo")]

    t0 = time.time()
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=str(ROOT),
                       timeout=300, encoding="utf-8", errors="replace")
    elapsed = time.time() - t0
    lines = (r.stdout or "").splitlines() + (r.stderr or "").splitlines()
    if r.returncode != 0:
        lines.append(f"!! 进程返回码 {r.returncode}")
    return elapsed, lines


# ============================================================
# 产物检查
# ============================================================

#: 期望的设备顺序（与 manifest 一致）
EXPECTED_DEVICES = [
    ("01", "ACC1", "S3700"),
    ("02", "ACC2", "S3700"),
    ("03", "ACC3", "S3700"),
    ("04", "DMZ-SW", "S3700"),
    ("05", "CORE1", "S5700"),
    ("06", "CORE2", "S5700"),
    ("07", "FW1", "USG6000V"),
    ("08", "R1", "AR2220"),
    ("09", "ISP", "AR2220"),
]

#: 每台设备必须出现的关键配置项
REQUIRED_SNIPPETS = {
    "ACC1": [
        b"sysname ACC1",
        b"vlan batch 20 30",
        b"stp bpdu-protection",
        b"stp edged-port enable",
        b"port link-type trunk",
        b"port trunk allow-pass vlan 1 20 30",
    ],
    "ACC2": [b"sysname ACC2", b"vlan batch 20 30", b"stp bpdu-protection"],
    "ACC3": [b"sysname ACC3", b"vlan batch 40", b"stp bpdu-protection"],
    "DMZ-SW": [b"sysname DMZ-SW", b"vlan batch 50"],
    "CORE1": [
        b"sysname CORE1",
        b"stp root primary",
        b"vlan batch 20 30 40 100 101",
        b"vrrp vrid 20 virtual-ip 192.168.20.254",
        b"vrrp vrid 20 priority 120",
        b"stp disable",
        b"ip address 3.3.3.3 255.255.255.255",
        b"ip route-static 0.0.0.0 0.0.0.0 10.0.1.1",
    ],
    "CORE2": [
        b"sysname CORE2",
        b"stp root secondary",
        b"stp disable",
        b"ip address 4.4.4.4 255.255.255.255",
        b"ip route-static 0.0.0.0 0.0.0.0 10.0.2.1",
    ],
    "FW1": [
        b"sysname FW1",
        b"alias GE0/METH",
        b"ip address 192.168.0.1 255.255.255.0",
        b"firewall zone trust",
        b"firewall zone untrust",
        b"firewall zone dmz",
        b"security-policy",
        b"rule name deny_fin_to_dmz",
        b"source-address 192.168.40.0 mask 255.255.255.0",
        b"ip route-static 0.0.0.0 0.0.0.0 10.0.0.1",
    ],
    "R1": [
        b"sysname R1",
        b"acl number 2000",
        b"nat outbound 2000",
        b"nat server protocol tcp",
        b"ip address 1.1.1.1 255.255.255.255",
        b"ip route-static 0.0.0.0 0.0.0.0 202.100.1.1",
    ],
    "ISP": [
        b"sysname ISP",
        b"ip address 8.8.8.8 255.255.255.255",
        b"ip route-static 192.168.0.0 255.255.0.0 202.100.1.2",
    ],
}

#: txt 里绝不能出现的非命令行
TXT_FORBIDDEN = [
    (rb"^\[V\d+R", "版本头"),
    (rb"^snmp-agent", "snmp 默认段"),
    (rb"^aaa\b", "aaa 默认段"),
    (rb"^user-interface", "user-interface 默认段"),
    (rb"^wlan\b", "wlan 默认段"),
    (rb"^clock timezone", "clock 默认段"),
]


def inspect_outputs() -> dict:
    """检查所有产物，返回结构化摘要"""
    report: dict = {"files": {}, "checks": [], "counts": {}}

    def add_check(ok: bool, name: str, detail: str = ""):
        report["checks"].append({"ok": ok, "name": name, "detail": detail})

    # ---------- cfg ----------
    cfg_dir = OUT / "cfg" / PLAN
    cfg_files = sorted(cfg_dir.glob("*.cfg")) if cfg_dir.exists() else []
    add_check(len(cfg_files) == 9, f"cfg 数量 = 9", f"实际 {len(cfg_files)}")

    for _, dev, model in EXPECTED_DEVICES:
        f = cfg_dir / f"{_}__{dev}.cfg"
        # 实际文件名是 01_ACC1.cfg
        f = cfg_dir / f"_{dev}.cfg"
        for cand in cfg_dir.glob(f"*_{dev}.cfg"):
            f = cand
            break
        if not f.exists():
            add_check(False, f"{dev} cfg 存在", "找不到文件")
            continue
        raw = f.read_bytes()
        report["files"][f"cfg/{f.name}"] = {
            "size": len(raw),
            "md5": digest(raw),
        }
        # 关键配置项
        missing = [s.decode() for s in REQUIRED_SNIPPETS.get(dev, [])
                   if s not in raw]
        add_check(not missing, f"{dev} 关键配置齐全",
                  f"缺 {missing[:3]}" if missing else "")

    # ---------- txt ----------
    txt_dir = OUT / "txt" / PLAN
    txt_files = sorted(txt_dir.glob("*.txt")) if txt_dir.exists() else []
    add_check(len(txt_files) == 9, "txt 数量 = 9", f"实际 {len(txt_files)}")

    total_cfg_lines = 0
    total_txt_lines = 0
    for f in txt_files:
        raw = f.read_bytes()
        report["files"][f"txt/{f.name}"] = {
            "size": len(raw),
            "md5": digest(raw),
        }
        text = raw.decode("utf-8", errors="replace")
        lines = [l for l in text.replace("\r\n", "\n").split("\n") if l.strip()]
        total_txt_lines += len(lines)

        # 结构
        base = f.stem
        dev = base.split("_", 1)[1] if "_" in base else base
        add_check(lines and lines[0] == "undo terminal monitor",
                  f"{dev} txt 首行正确")
        add_check(lines[-3:] == ["return", "save", "y"],
                  f"{dev} txt 结尾正确",
                  f"{lines[-3:]}" if lines else "空")
        # 无多余行
        bad = []
        for line in lines:
            for pat, name in TXT_FORBIDDEN:
                if re.match(pat, line.encode("utf-8", errors="replace")):
                    bad.append(f"{name}:{line[:20]}")
                    break
        add_check(not bad, f"{dev} txt 无非命令行", "; ".join(bad[:2]))

        # 对应 cfg 行数（用于压缩率）
        cfg_f = cfg_dir / f"{base}.cfg"
        if cfg_f.exists():
            ctext = cfg_f.read_bytes().decode("utf-8", errors="replace")
            total_cfg_lines += len([l for l in ctext.replace("\r\n", "\n").split("\n")
                                    if l.strip() and l.strip() != "#"])

    report["counts"]["cfg_lines"] = total_cfg_lines
    report["counts"]["txt_lines"] = total_txt_lines
    if total_cfg_lines:
        ratio = total_txt_lines / total_cfg_lines
        add_check(ratio < 0.65,
                  f"txt 压缩率 {(1-ratio):.0%}",
                  f"{total_txt_lines}/{total_cfg_lines}")

    # ---------- topo ----------
    topo_files = list((OUT / "topo" / PLAN).rglob("*.topo")) if (OUT / "topo").exists() else []
    add_check(len(topo_files) >= 1, "topo 已生成", f"{len(topo_files)} 个")
    if topo_files:
        f = topo_files[0]
        raw = f.read_bytes()
        report["files"][f"topo/{f.name}"] = {
            "size": len(raw),
            "md5": digest(raw),
        }
        text = raw.decode("gbk", errors="replace")
        n_dev = text.count("<dev id=")
        n_line = text.count("<line ")
        n_shape = text.count("<shape ")
        n_tip = text.count("<txttip ")
        add_check(n_dev == 16, f"topo 设备 16 台", f"实际 {n_dev}")
        add_check(n_line == 18, f"topo 连线 18 条", f"实际 {n_line}")
        add_check(n_shape == 4, f"topo 分区 4 个", f"实际 {n_shape}")
        add_check(n_tip >= 16, f"topo 注释 ≥16 条", f"实际 {n_tip}")
        report["counts"]["topo"] = {
            "devices": n_dev, "lines": n_line,
            "areas": n_shape, "tips": n_tip,
        }

    return report


# ============================================================
# 基准快照
# ============================================================

def save_baseline(report: dict) -> None:
    """保存基准快照（摘要 + 完整文件副本）"""
    BASELINE.mkdir(parents=True, exist_ok=True)

    # 摘要
    (BASELINE / "snapshot.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # 完整副本
    for sub in ("cfg", "txt", "topo"):
        src = OUT / sub
        if not src.exists():
            continue
        dst = BASELINE / sub
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(src, dst)

    print(f"  ✓ 基准快照已保存：{BASELINE.relative_to(ROOT)}")


def load_baseline() -> Optional[dict]:
    f = BASELINE / "snapshot.json"
    if not f.exists():
        return None
    return json.loads(f.read_text(encoding="utf-8"))


def diff_baseline(report: dict, base: dict) -> List[str]:
    """与基准对比，返回差异描述列表"""
    diffs: List[str] = []

    cur = report.get("files", {})
    old = base.get("files", {})

    added = sorted(set(cur) - set(old))
    removed = sorted(set(old) - set(cur))
    changed = sorted(k for k in (set(cur) & set(old))
                     if cur[k]["md5"] != old[k]["md5"])

    for k in added:
        diffs.append(f"+ 新增 {k}")
    for k in removed:
        diffs.append(f"- 缺失 {k}")
    for k in changed:
        diffs.append(f"~ 内容变化 {k}  "
                     f"({human_size(old[k]['size'])} → {human_size(cur[k]['size'])})")

    return diffs


# ============================================================
# 主流程
# ============================================================

def main():
    ap = argparse.ArgumentParser(description="M9 端到端回归")
    ap.add_argument("--no-save", action="store_true", help="不更新基准快照")
    ap.add_argument("--diff", action="store_true", help="与基准对比并报告差异")
    args = ap.parse_args()

    print("=" * 70)
    print("  M9 端到端回归：Excel → 校验 → cfg → txt → topo")
    print("=" * 70)

    if not EXCEL.exists():
        print(f"✗ 测试数据不存在：{EXCEL}")
        return 1

    # ---------- 1. 跑链路 ----------
    print("\n【1】执行完整链路")
    print(f"  输入：{EXCEL.relative_to(ROOT)}")
    elapsed, lines = run_chain(use_topo=True)
    print(f"  耗时：{elapsed:.2f} 秒")

    failed_early = any("!!" in l for l in lines)
    for l in lines:
        if any(k in l for k in ("✓ 校验通过", "✓ 已生成", "发现", "!!", "⚠")):
            print(f"  {l.strip()}")

    if failed_early:
        print("\n  ✗ 链路执行失败")
        for l in lines[-15:]:
            print(f"    {l}")
        return 1

    # ---------- 2. 检查产物 ----------
    print("\n【2】检查产物")
    report = inspect_outputs()
    report["meta"] = {
        "elapsed_sec": round(elapsed, 2),
        "excel": str(EXCEL.relative_to(ROOT)),
    }

    n_pass = sum(1 for c in report["checks"] if c["ok"])
    n_fail = len(report["checks"]) - n_pass
    print(f"  产物文件 {len(report['files'])} 个")
    print(f"  检查项 {len(report['checks'])} 项：✓ {n_pass}  ✗ {n_fail}")

    if n_fail:
        print("\n  失败项：")
        for c in report["checks"]:
            if not c["ok"]:
                print(f"    ✗ {c['name']}" + (f"  [{c['detail']}]" if c["detail"] else ""))

    # ---------- 3. 产物清单 ----------
    print("\n【3】产物清单")
    for name, info in sorted(report["files"].items()):
        print(f"  {name:28s} {human_size(info['size']):>8s}  {info['md5']}")

    # ---------- 4. 与基准对比 ----------
    base = load_baseline()
    diffs: List[str] = []
    if base:
        diffs = diff_baseline(report, base)
        print(f"\n【4】与基准对比（{base.get('meta', {}).get('elapsed_sec', '?')}s 那次）")
        if diffs:
            for d in diffs[:30]:
                print(f"  {d}")
            if len(diffs) > 30:
                print(f"  ...还有 {len(diffs)-30} 条")
        else:
            print("  ✓ 与基准完全一致（时间戳等易变量已忽略）")
    else:
        print("\n【4】与基准对比：首次运行，还没有基准")

    # ---------- 5. 保存基准 ----------
    if not args.no_save:
        print("\n【5】保存基准快照")
        save_baseline(report)
    else:
        print("\n【5】跳过基准保存（--no-save）")

    # ---------- 总结 ----------
    print("\n" + "=" * 70)
    ok = (n_fail == 0)
    print(f"  结果：{'✓ 通过' if ok else '✗ 失败'}  "
          f"（检查 {len(report['checks'])} 项，失败 {n_fail} 项）")
    if base and diffs:
        print(f"  基准差异：{len(diffs)} 处")
    print("=" * 70)

    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
