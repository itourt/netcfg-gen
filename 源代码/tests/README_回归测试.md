# M9 端到端回归测试

> **一条命令，验证从 Excel 到配置文件的整条链路没坏。**

---

## 为什么需要它

改动任何一处代码，都可能无意中破坏别的东西。手工检查 9 份 cfg + 9 份 txt 不现实。

这套回归测试做了三件事：

| 做什么 | 怎么做到 |
|---|---|
| **验证链路完整** | 跑一遍 `auto_all.py`，确认 19 个产物全部生成 |
| **验证内容正确** | 44 项检查：关键配置项、txt 结构、topo 数量 |
| **发现意外变化** | 与基准快照逐字节对比，报告哪些文件变了 |

---

## 用法

```bash
PY="C:/Users/ZH/.workbuddy/binaries/python/envs/default/Scripts/python.exe"

# 跑回归 + 更新基准（日常用这个）
$PY tests/test_e2e.py

# 跑回归但不动基准（检查用）
$PY tests/test_e2e.py --no-save
```

---

## 输出长什么样

```
======================================================================
  M9 端到端回归：Excel → 校验 → cfg → txt → topo
======================================================================

【1】执行完整链路
  输入：cases\示例方案\测试数据.xlsx
  耗时：0.63 秒
  ✓ 校验通过
  ✓ 已生成：output\topo\示例方案_网络拓扑.topo

【2】检查产物
  产物文件 19 个
  检查项 44 项：✓ 44  ✗ 0

【3】产物清单
  cfg/01_ACC1.cfg                  1.8K  fad00492446a
  cfg/05_CORE1.cfg                 2.7K  6b0289cffd03
  ...
  txt/09_ISP.txt                  293B  94952a5e4d9d
  topo/示例方案_网络拓扑.topo      19.1K  378b053f3db9

【4】与基准对比
  ✓ 与基准完全一致（时间戳等易变量已忽略）

【5】保存基准快照
  ✓ 基准快照已保存：tests/baseline

======================================================================
  结果：✓ 通过  （检查 44 项，失败 0 项）
======================================================================
```

---

## 44 项检查明细

| 类别 | 项数 | 内容 |
|---|---|---|
| cfg 数量 | 1 | 必须 9 份 |
| cfg 关键配置 | 9 | 每台设备必含的关键命令（如 CORE1 的 `stp root primary`、`vrrp vrid 20 priority 120`） |
| txt 数量 | 1 | 必须 9 份 |
| txt 结构 | 18 | 每台：首行 `undo terminal monitor`、结尾 `return/save/y` |
| txt 无多余行 | 9 | 不能含版本头、snmp/aaa/wlan 等默认段 |
| txt 压缩率 | 1 | 必须 < 65% |
| topo 存在 | 1 | 至少 1 个 .topo |
| topo 设备数 | 1 | 16 台 |
| topo 连线数 | 1 | 18 条 |
| topo 分区数 | 1 | 4 个 |
| topo 注释数 | 1 | ≥ 16 条 |

---

## 基准快照（`tests/baseline/`）

```
tests/baseline/
├── snapshot.json              # 结构化摘要（数量、哈希、耗时）
├── cfg/*.cfg                  # 9 份完整 cfg 副本
├── txt/*.txt                  # 9 份完整 txt 副本
└── topo/*.topo                # 1 份完整 topo 副本
```

**用途：**

| 场景 | 做法 |
|---|---|
| 改了代码，想知道有没有改坏 | 跑 `test_e2e.py`，看【4】有没有差异 |
| 确认改动是无害的（比如重构） | 差异为零 → 放心 |
| 改动是**有意的**（比如修了 bug） | 跑一次，差异会列出，确认后自动更新基准 |
| 想回到某个版本的行为 | 从 baseline 里拿原始 cfg 对比 |

---

## 与基准对比的原理

**逐字节比对，但先抹掉易变内容。**

```python
VOLATILE_PATTERNS = [
    (rb"!Last configuration was saved at [^\r\n]*",
     b"!Last configuration was saved at <TIME>"),
]
```

**为什么 UUID 不用抹掉？**

因为 M4 生成 topo 时用的是**确定性 UUID**：

```python
_TOPO_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_DNS, "topo-generator.bysj.local")

def _new_uuid(seed: str = "") -> str:
    return str(uuid.uuid5(_TOPO_NAMESPACE, seed)).upper()
```

**同样的设备名 → 同样的 UUID。** 所以同一份 Excel 反复生成，topo 文件逐字节一致。

> 这是 M9 阶段做的改动。原来用 `uuid4()` 随机生成，
> 每次跑 topo 的 MD5 都不同，无法做回归比对。

---

## 回归检测能力验证（已实测）

**故意把 `stp root primary` 改坏成 `stp root SECONDARY_BROKEN`，回归能发现：**

```
检查项 44 项：✓ 43 ✗ 1
  ✗ CORE1 关键配置齐全  [缺 ['stp root primary']]
  ~ 内容变化 cfg/05_CORE1.cfg  (2.7K → 2.7K)
  ~ 内容变化 txt/05_CORE1.txt  (1.5K → 1.5K)
结果：✗ 失败  （检查 44 项，失败 1 项）
```

**双重发现：**
1. **内容检查**发现关键配置缺失（语义层）
2. **基准对比**发现文件内容变化（字节层）

---

## 什么时候该跑

| 时机 | 为什么 |
|---|---|
| **改完任何 `core/` `generators/` 代码后** | 防止改坏已验收的功能 |
| **改完模板（`make_template.py`）后** | 模板变了会影响所有产物 |
| **加新功能前** | 先确认基准是绿的，出问题才知道是自己改的 |
| **交付前一天** | 确保交付版本一切正常 |

---

## 完整测试套件（9 个）

```bash
PY="C:/Users/ZH/.workbuddy/binaries/python/envs/default/Scripts/python.exe"

$PY main.py "cases/示例方案/测试数据.xlsx"     # M1 正向校验
$PY tests/test_validator_negative.py               # M1 反向（24 项）
$PY tests/test_generator.py                        # M2 cfg（117 项）
$PY tests/test_txt_push.py                         # M3 txt（75 项）
$PY tests/test_topo_layout.py                      # M4 布局引擎（28 项）
$PY tests/test_topo_generator.py                   # M4 .topo（79 项）
$PY tests/test_topo_editor.py "原拓扑路径"           # 拓扑编辑器（27 项）
$PY tests/test_architecture.py                     # 架构约束（18 项）
$PY tests/test_e2e.py                              # M9 端到端（44 项）
$PY tests/test_verifier.py                         # M7 验证（71 项）
$PY tests/test_skill.py                            # M8 AI 技能（27 项）
# ---- V2.0 四项能力 ----
$PY tests/test_v2_dhcp.py                          # DHCP（19 项）
$PY tests/test_v2_mstp.py                          # MSTP（12 项）
$PY tests/test_v2_aggregation.py                   # 链路聚合（11 项）
$PY tests/test_v2_ospf.py                          # OSPF（17 项）
$PY tests/test_pusher.py                           # M5 串口下发（87 项）
```

**合计 600+ 项（随 V2.0 持续增加）。**

> 2026-12-19：新增 V2.0 测试（DHCP 19 / MSTP 12 / 聚合 11 / OSPF 17 / pusher 87）。
> 编号口径：validator_negative 26 / generator 118 / e2e 44 / architecture 22 / verifier 71 / skill 27。

---

## 注意

- `tests/baseline/` 会随代码改动更新，**建议纳入版本控制**（git）
- 如果基线目录丢失，第一次跑会自动重建
- **确认差异是有意的**，再让它更新基准 —— 不要盲目刷新

---

## 2026-12-19 V2.0 回归状态

| 测试 | 项数 | 状态 |
|---|---|---|
| test_architecture | 22 | ✓ |
| test_generator | 118 | ✓ |
| test_e2e | 44 | ✓ |
| test_validator_negative | 26 | ✓ |
| test_v2_dhcp | 19 | ✓ |
| test_v2_mstp | 12 | ✓ |
| test_v2_aggregation | 11 | ✓ |
| test_v2_ospf | 17 | ✓ |
| test_verifier | 71 | ✓ |
| test_skill | 27 | ✓ |
| test_pusher | 87 | ✓ |
| **合计** | **454** | **全过** |

> 注：`test_topo_editor.py <topo>` 的 2 个失败项（PC1 设置成功 / WEB 设置成功）是因为
> 「测试期望的 IP 与该 topo 的现值相同」→ `_apply_settings` 返回 False（无变化），
> 不是 bug；换一个值就能成功（已人工验证）。这个测试需给一个「值不同」的 topo 跑。
