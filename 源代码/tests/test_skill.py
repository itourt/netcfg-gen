"""M8 验收：AI 技能（skills/network-design-to-excel）

检查：
  1. SKILL.md 存在 + frontmatter（name/description）
  2. 5 个 references 都在，且被 SKILL.md 引用
  3. 关键原则在文里：多轮追问、假设清单、拓扑可选、验证方式 自动/人工
  4. 验证规则前缀与代码一致（judge.PREFIXES）
  5. 设备 schema 列名与模板一致
  6. 核心代码不依赖 skills（独立性）

用法：
    python tests/test_skill.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SKILL_DIR = ROOT / "skills" / "network-design-to-excel"
SKILL_MD = SKILL_DIR / "SKILL.md"
REFS = ["requirement-checklist.md", "excel-schema.md",
        "interrogation.md", "verify-rules.md", "output-guarantees.md"]

passed = 0
failed = 0
failures = []


def check(cond: bool, msg: str, detail: str = ""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ✓ {msg}")
    else:
        failed += 1
        failures.append(msg)
        print(f"  ✗ {msg}" + (f"  [{detail}]" if detail else ""))


def main():
    print("=" * 62)
    print("  M8 AI 技能 —— 测试")
    print("=" * 62)

    # ---- 1. SKILL.md + frontmatter ----
    check(SKILL_MD.exists(), "SKILL.md 存在")
    text = SKILL_MD.read_text(encoding="utf-8") if SKILL_MD.exists() else ""
    fm = re.match(r"^---\s*\n(.*?)\n---", text, re.S)
    check(fm is not None, "SKILL.md 有 frontmatter")
    if fm:
        body = fm.group(1)
        check("name:" in body, "frontmatter 有 name")
        check("description:" in body, "frontmatter 有 description")

    # ---- 2. references ----
    for r in REFS:
        p = SKILL_DIR / "references" / r
        check(p.exists(), f"参考文件 {r} 存在")
        check(r in text, f"SKILL.md 引用了 {r}")

    # ---- 3. 关键原则 ----
    check("多轮" in text or "追问到需求完整" in text,
          "SKILL.md 强调多轮追问（不是一句话生成）")
    check("假设清单" in text, "SKILL.md 要求输出假设清单")
    check("可选" in text and (".topo" in text or "拓扑" in text),
          "SKILL.md 说明拓扑是可选")
    check("不能默认生成" in text, "SKILL.md 明确不能默认生成拓扑")
    check("自动" in text and "人工" in text,
          "SKILL.md 覆盖验证方式自动/人工")

    # ---- 4. 验证规则前缀一致 ----
    from verifier.judge import PREFIXES
    vt = (SKILL_DIR / "references" / "verify-rules.md").read_text(encoding="utf-8")
    for p in PREFIXES:
        check(p in vt, f"verify-rules.md 写了规则前缀 {p}")

    # ---- 5. schema 列名与模板一致（抽查设备清单）----
    try:
        from openpyxl import load_workbook
        wb = load_workbook(ROOT / "templates" / "网络配置模板.xlsx")
        ws = wb["设备清单"]
        hdr = [c.value for c in ws[1] if c.value]
        et = (SKILL_DIR / "references" / "excel-schema.md").read_text(encoding="utf-8")
        missing = [h for h in hdr if h not in et]
        check(not missing, "excel-schema.md 设备清单列名与模板一致", str(missing))
    except Exception as exc:      # noqa: BLE001
        check(False, "schema 列名校验跑不起来", str(exc))

    # ---- 6. 独立性：核心代码不引用 skills ----
    bad = []
    for py in list((ROOT / "core").rglob("*.py")) + list((ROOT / "generators").rglob("*.py")):
        t = py.read_text(encoding="utf-8", errors="ignore")
        if "skills" in t and "import" in t:
            bad.append(py.name)
    check(not bad, "核心代码不依赖 skills（独立性）", str(bad))

    print("\n" + "=" * 62)
    print(f"  结果：通过 {passed} 项，失败 {failed} 项")
    print("=" * 62)
    if failures:
        print("\n  失败项：")
        for f in failures:
            print(f"    - {f}")
        sys.exit(1)


if __name__ == "__main__":
    main()
