# 网络设备配置生成器 netcfg-gen

一个把「Excel 里的网络方案」变成「eNSP 可用的设备配置」的桌面工具。

把设备清单、接口、VLAN、IP、路由、策略……填进一份 Excel 模板，
程序自动校验、生成每台设备的 `.cfg` / `.txt`（可导入 eNSP 或逐条下发），
可选生成 `.topo` 拓扑图、串口批量下发、自动验证报告。

**一句话：填一张 Excel，剩下的配置生成、下发、验证交给它。**

## 简介

| 项 | 说明 |
|---|---|
| 做什么 | Excel（网络方案）→ 校验 → 生成 eNSP `.cfg` / `.txt` → 可选 `.topo` / 串口下发 / 自动验证 |
| 面向谁 | 学网络工程的学生、做 eNSP 实验的人、要批量配多台模拟设备的人 |
| 平台 | Windows 桌面（Tkinter 图形界面 + 命令行，Python 3.13 打包成 exe） |
| 形态 | **绿色版**：免安装、不写注册表，解压双击 `netcfg-gen.exe` 即用 |
| 支持型号 | S5700 / S3700（交换机）、AR2220（路由器）、USG6000V（防火墙）、PC / Server |
| 支持能力 | VLAN、接口、VRRP、静态路由、ACL、安全策略、安全域、NAT、STP / **MSTP**、**DHCP**、**OSPF**、**链路聚合 Eth-Trunk**、终端配置 |
| 验证规模 | 多套方案真机实测：21 台 / 30 台双防火墙 / 50 台上限 / 21 台四项全开，全部通过 |

### 核心功能

1. **Excel → 校验**：21 条校验规则（字段格式、引用完整性、连线对称、型号能力、VLAN 定义……），错误定位到「哪个 Sheet、第几行、哪一列 + 修复建议」
2. **Excel → 配置**：按 S5700 / AR2220 / USG6000V 三套真实骨架生成 `.cfg`（可直接导入 eNSP），并生成串口下发用的 `.txt`（增量，压缩约 52%）
3. **拓扑图 (.topo)**：从零生成 eNSP 拓扑图——自动分层布局（ISP→路由→防火墙→核心→接入→终端）、分区框、注释、连线，可直接在 eNSP 打开
4. **串口下发**：TCP 连接 eNSP 串口（2000-2099），按依赖顺序逐台下发；批量 paste 快路径 + 逐条慢路径 + 回读核验 + 失败自动重试
5. **配置验证**：从配置自动推验证清单（37 条），自动执行并出报告（自动/人工严格区分；失败分层定位）
6. **AI 技能**：`skills/network-design-to-excel` —— 让 AI 助手通过多轮追问把自然语言需求变成一份填好的 Excel

### 目录导航

| 想看什么 | 去哪 |
|---|---|
| 怎么跑起来 | [快速开始](#快速开始) |
| Excel 怎么填 | [Excel 模板说明（18 个 Sheet）](#excel-模板说明18-个-sheet) |
| 校验会报哪些错 | [校验规则（21 条）](#校验规则21-条) |
| 生成的配置长什么样 | [用法](#用法) / [输出结构](#输出结构) |
| 怎么打包 exe | `netcfg-gen.spec` + `dist/netcfg-gen/` |
| 测试与回归 | [tests/README_回归测试.md](tests/README_回归测试.md) |

---

### 旧版说明（第二阶段）

基于 Excel 的网络设备配置批量生成器（第二阶段）

**M1**：Excel 模板 + 读取 + 校验  
**M2**：生成可导入 eNSP 的 `.cfg` + 写 PC/服务器 IP 到 `.topo`

---

## 功能分级：核心流程 vs 可选项（重要）

**程序分两层，核心流程永远不依赖可选项。**

### 核心流程（必做，程序的主体价值）

```
Excel → M1 校验 → M2 cfg → M3 txt
```

**这三步缺了，程序没有任何意义。** 生成的 cfg 导入 eNSP 就能用，txt 可以串口下发。

### 可选项（用户自己决定用不用）

| 可选项 | 说明 | 不用会怎样 |
|---|---|---|
| **M4 .topo 生成** | 从零生成拓扑图（自动布局+分区+注释） | 完全没影响，用你已有的拓扑即可 |
| M5 串口下发 | 自动逐台下发配置 | 手动导入 cfg 也行 |
| ~~M6 自动启动~~ | ~~自动点启动按钮~~ | **已取消**（改为手动点一下启动） |
| M7 验证报告 | 自动跑验证清单 | 手工 `display` 检查 |

### 可选项的三条独立性保证

| 保证 | 怎么做到的 |
|---|---|
| **不拖累核心流程** | `auto_all.py` 对 M4 的 import 在函数内（懒加载），不带 `--make-topo` 完全不加载 |
| **失败不影响成果** | M4 整段包在 `try/except` 里，且 cfg/txt 在 M4 **之前**已经写完 |
| **可整块删除** | 删掉 `topo_generator/` 和 `topo_layout/` 两个目录，`main.py`、`generate_cfg.py`、`auto_all.py` 照常运行 |

> **这三条由 `tests/test_architecture.py` 自动验收**（18 项），
> 包括「真的把目录改名后跑一遍」的实地演练。

### 交互页面（M10 GUI）的提示要求

M4 相关选项在界面上必须：

- 标注「**可选**」，默认**不勾选**
- 旁边有说明文字：
  > 「生成全新的 .topo 拓扑图（可选）。
  >  如果你已有拓扑，不需要用这个功能。
  >  只生成配置文件也完全可以正常使用。」
- 勾选后才显示输出路径输入框

### AI 技能（M8）的提示要求

M8 生成 Excel 时：

- **不能默认生成拓扑**
- 要主动问：「需要同时生成拓扑图吗？（可选）」
- 明确说明：不生成拓扑不影响配置下发

---

## 开发进度（第二阶段：主要功能开发）

| 里程碑 | 内容 | 定位 | 状态 |
|---|---|---|---|
| **M1** | Excel 模板（18 Sheet）+ 读取 + 校验 | 核心 | ✅ **完成** |
| **M2** | cfg 生成（三套骨架） | 核心 | ✅ **完成**（真机验收） |
| **M3** | txt 增量生成 | 核心 | ✅ **完成**（压缩 52%） |
| **M4** | .topo 生成 | 可选 | ✅ **完成**（画布 1168×940） |
| **M5** | 串口下发 | 可选 | ✅ **完成**（实机验证：9 台全通；回读核验 + 实时设备状态 + y/n 分步应答） |
| ~~**M6**~~ | ~~自动启动设备~~ | — | ~~已取消~~（风险高收益低） |
| **M7** | 验证模块 | 可选 | ✅ **完成**（手动清单 + 自动建议 18 项；已接 GUI；47 项测试；实机 11 通过 + 7 需人工） |
| **M8** | AI 技能（多轮追问） | 可选 | ✅ **完成**（skills/network-design-to-excel：SKILL.md + 5 参考文件；27 项测试） |
| **M9** | 端到端回归 | 收尾 | ✅ **完成**（412 项测试） |
| **M10** | **交互页面（GUI）** | **重要** | ✅ **完成**（人工验证通过） |
| **M11** | **打包发布（exe + GitHub）** | **新阶段** | ⬜ 未开始 |
| **V2-0** | 回滚准备（V1.0 冻结 + V2.0 台账） | V2.0 | ✅ **完成** |
| **V2-1** | DHCP 能力 | V2.0 | ✅ **完成**（19 项测试 + 真机通过） |
| **V2-2** | MSTP 能力 | V2.0 | ✅ **完成**（12 项测试 + 真机通过） |
| **V2-3** | 链路聚合能力 | V2.0 | ✅ **完成**（11 项测试 + 真机通过 + 防火墙补齐） |
| **V2-4** | OSPF 能力 | V2.0 | ✅ **完成**（17 项测试；防火墙也做） |
| **V2-5** | 方案 E（21 台，四项全开） | V2.0 | ✅ **完成**（真机 12 台全过 + 手工四项全过） |
| **V2-6** | 代码优化（数据结构/注释/性能/去 AI 味） | V2.0 | ✅ **完成**（12套测试全过 + 产物零差异） |
| **V2-7** | 布局引擎多模式 | V2.0 | ⏭️ 跳过（2026-12-19 决定不做） |
| **V2-8** | V2.0 封版 + 备份 | V2.0 | ✅ **完成**（V2.0/ 快照：306 文件 + 5 方案 + 16 文档） |

**下一步：M11（打包发布 exe + GitHub）**

> **2026-12-18 决定**：不申请软著；**GitHub 发布计划保留**（作为简历项目）
> - 打包：PyInstaller 打 exe（`gui/app.py` 入口）
> - GitHub：README 截图 + LICENSE + Release 放 exe

> **2026-12-18 新增（M5 收尾）**
> - 回读核验 `verify_config_applied`：paste 后回读配置逐条校验，缺了回退逐条（防"显示通过但实际没有"）
> - 设备实时状态面板（GUI）：按设备显示 连接/登录/下发/核验/保存/成功/失败
> - y/n 确认分步应答（先 y 再回车，模拟人操作）+ `send_cmd` 支持 Y/N + newline 用 `\r`
> - 目录规范：`output/cfg/<方案名>/`、`output/txt/<方案名>/`、`output/topo/<拓扑名>/<拓扑名>.topo`
> - PC 主机名严格按 Excel 大小写；DMZ 分区从「安全域接口」推（不是按名字猜）
> - 实机验证清单 17 项全过

> **为什么 GUI 不能拖到最后**：GUI 会暴露核心接口的设计缺陷
> （函数不好调用、错误信息看不懂），越早接上越早发现，修复成本越低。

### M10 交互页面的实现

| 项 | 实现 |
|---|---|
| 技术选型 | **Tkinter**（标准库，零依赖） |
| 设计规范 | 参照 **Apple HIG 的 macOS 桌面端**（不是 iOS） |
| 界面结构 | 三步区块 + 可选项：文件 → 配置生成 → 附加功能（可选） |
| 核心/可选分区 | ①②③ 与 ④ 用分隔线隔开，④ 标注「可选」默认不勾选 |
| 错误显示 | 绿✓/橙!/红✕（不只靠颜色，符合 HIG 无障碍要求） |
| 结果展示 | 生成后启用「打开文件夹」按钮 |
| 长任务 | 后台线程 + 状态行提示，不卡界面 |
| **独立性** | **只调公开函数，不含业务逻辑；删掉 gui/ 目录命令行照常跑（已自动测试）** |

#### 关键设计数值（来源标注）

| 项目 | 值 | 来源 |
|---|---|---|
| 正文字号 | **13pt** | [Apple] `typography.md › macOS built-in text styles` |
| 最小字号 | **10pt** | [Apple] 同上 |
| 点击区 | **28pt 默认 / 20pt 最小** | [Apple] `accessibility.md › Mobility`（macOS，非 iOS 的 44pt） |
| 间距阶梯 | 4/8/12/16/20/24 | [Suggested] Apple 未规定间距标尺 |
| 主按钮背景 | **`#0071EC`** | [Computed] 白字 4.59:1（`#007AFF` 只有 4.02:1） |
| 蓝字 | **`#0062CE`** | [Computed] 白底 5.77:1 |
| 成功文字 | **`#0F7B32`** | [Computed] 白底 5.39:1（系统绿 `#34C759` 只有 2.22:1） |
| 警告文字 | **`#9A5B00`** | [Computed] 白底 5.43:1 |
| 错误文字 | **`#D32F2F`** | [Computed] 白底 4.98:1 |

> 设计规范参考：`D://AI_skill//apple-design-skill`（Apple HIG 知识库，124 个官方页面）

#### 运行方式

```bash
# 需要带 tkinter 的 Python
C:/Users/ZH/AppData/Local/Programs/Python/Python313/python.exe -m gui.app
```

---

## 通用性（重要）

**这是一个通用程序，`cases/示例方案/` 只是测试用的样例数据。**

| 保证 | 验证方式 |
|---|---|
| 代码不耦合任何具体案例 | `core/` `generators/` `topo_*` `gui/` 无案例名硬编码 |
| 设备数量可变 | 3 台 / 16 台 / 50 台 都能跑 |
| 拓扑结构可变 | 实测 3 台小网络 `PC-SW-R` 正常生成 cfg + topo |
| 型号从白名单读 | 模板下拉列表，不是写死的分支 |
| 串口号从 Excel 读 | 不假设固定值 |

> 测试里的 `cases/示例方案/` 只是**一份符合格式的输入**，
> 换成任何同格式的 Excel 都能工作。

---

## 核心设计：产品与案例分离

| 目录 | 职责 | 是否依赖具体网络 |
|---|---|---|
| `core/` `generators/` | **产品代码**，通用逻辑 | ❌ 完全不依赖 |
| `templates/` | **产品模板**，空白表 | ❌ 不依赖 |
| `main.py` / `generate_cfg.py` / `auto_all.py` | 产品入口 | ❌ 不依赖 |
| **`cases/`** | **案例库**（具体方案的数据） | ✅ 依赖，可替换 |

**一句话：产品代码只认 Excel，不认任何具体设备名/网段/拓扑。**

```
通用代码  +  案例数据（Excel）  =  与参考实现一致的输出
```

> **铁律：已有参考实现时，先把参考实现完整读出来录入 Excel，不要凭理解重新设计。**
> 详见 `cases/README.md`。

---

## 快速开始

### 环境要求

```
Python 3.10+
openpyxl 3.1+
```

安装依赖：

```bash
pip install openpyxl
```

### 三步跑通

```bash
PY="C:/Users/ZH/.workbuddy/binaries/python/envs/default/Scripts/python.exe"

# 1. 生成空白模板
$PY make_template.py
# → templates/网络配置模板.xlsx

# 2. 生成案例数据（示例方案，16 台设备）
$PY "cases/示例方案/生成器.py"
# → cases/示例方案/测试数据.xlsx

# 3. 校验 + 生成配置
$PY main.py "cases/示例方案/测试数据.xlsx"
$PY generate_cfg.py "cases/示例方案/测试数据.xlsx"
```

---

## 目录结构

```
07_第二阶段代码/
├── main.py                        # 入口：读取 + 校验 + 报告
├── generate_cfg.py                # 生成 cfg / txt
├── auto_all.py                    # 一站式：cfg + 写拓扑 IP
├── push_config.py                 # 命令行：串口下发（M5）
├── verify_config.py               # 命令行：按验证清单验证并出报告（M7；--auto 用自动建议）
├── make_template.py               # 生成空白 Excel 模板
│
├── core/                          # 【产品】通用逻辑
│   ├── models.py                  # 数据模型 + 型号接口定义
│   ├── excel_reader.py            # Excel → NetworkModel
│   ├── validator.py               # 校验规则
│   └── topo_editor.py             # .topo 读写（PC/服务器 IP + 主机名）
│
├── generators/                    # 【产品】配置生成
│   ├── skeleton.py                # 骨架引擎（拆段/替换/重组）
│   ├── base.py                    # 生成器基类
│   ├── switch_generator.py        # S5700 / S3700
│   ├── router_generator.py        # AR2220
│   ├── firewall_generator.py      # USG6000V
│   └── registry.py                # 调度 + 输出
│
├── gui/                           # 【产品】图形界面（M10）
│   ├── app.py                     # 主窗口（四步向导）
│   ├── theme.py                   # 设计 token（字号/颜色/间距）
│   ├── widgets.py                 # 自定义控件
│   └── workers.py                 # 后台线程封装
│
├── verifier/                      # 【可选】验证（M7）
│   ├── judge.py                   # 判定规则
│   ├── runner.py                  # 连设备、发命令
│   ├── report.py                  # 写验证清单 / 验证报告
│   └── suggest.py                 # 从配置自动推验证清单（M7.5）
│
├── skills/                        # 【可选】AI 技能（M8）
│   └── network-design-to-excel/
│       ├── SKILL.md               # 主流程（多轮追问 → Excel）
│       └── references/            # 需求检查清单 / 字段定义 / 追问话术 / 验证规则 / 输出保证
│
├── pusher/                        # 【可选】串口下发（M5）
│   ├── console.py                 # VRP 控制台封装（TCP，提示符识别）
│   └── pusher.py                  # 下发主逻辑（排序/中断/超时）
│
├── topo_layout/                   # 【产品】布局引擎（M4）
│   └── engine.py                  # 分层 + 重心排序 + 分区/注释避让
│
├── topo_generator/                # 【产品】.topo 生成（M4）
│   ├── layout_bridge.py           # 数据翻译 + 分区/注释自动推断
│   └── topo_writer.py             # XML 拼装 + 文件写入
│
├── skeletons/                     # 【产品】三套真实骨架
│   ├── s5700.cfg.skeleton
│   ├── ar2220.cfg.skeleton
│   └── usg6000v.cfg.skeleton
│
├── templates/
│   └── 网络配置模板.xlsx           # 【产品】空白模板（18 个 Sheet）
│
├── cases/                         # 【案例】具体方案
│   ├── README.md
│   └── 示例方案/
│       ├── 生成器.py               # 把示例配置录入 Excel
│       └── 测试数据.xlsx           # 16 台设备 / 49 接口
│
└── tests/                         # 【产品】测试
    ├── test_generator.py          # cfg 内容检查
    ├── test_validator_negative.py # 反向测试（25 用例）
    ├── test_topo_editor.py        # .topo 编辑器测试
    ├── test_txt_push.py           # M3：txt 增量下发验收（75 项）
    ├── test_topo_layout.py        # M4：布局引擎（28 项）
    ├── test_topo_generator.py     # M4：.topo 端到端（97 项）
    ├── test_architecture.py       # 架构约束：主程序独立性（22 项）
    ├── test_gui.py                # M10：图形界面（113 项）
    ├── test_pusher.py             # M5：串口下发（70 项，模拟设备）
    ├── test_verifier.py           # M7 验证（71 项）
    ├── test_skill.py              # M8 AI 技能（27 项）
    ├── test_e2e.py                # M9：完整链路回归（44 项）
    ├── README_回归测试.md          # M9 使用说明
    └── baseline/                  # M9 基准快照
    └── test_phase1_compare.py     # 与示例真实配置逐行对比
```

---

## Excel 模板说明（18 个 Sheet）

> V2.0 新增：DHCP配置（Sheet 12）、OSPF配置（Sheet 13）；STP配置 加 MSTP 三列；
> 接口配置 加「聚合组」列；验证清单 加「验证方式」列。

### 必填 Sheet

| # | Sheet | 内容 | 一行代表 |
|---|---|---|---|
| 1 | **设备清单** | 序号、设备名、型号、角色、配置层级、上游设备、串口号、登录账号、登录密码、备注 | 一台设备 |
| 2 | **接口配置** | 设备名、接口名、模式、VLAN、IP、掩码、描述、对端设备、对端接口、STP、聚合组 | 一个接口 |
| 3 | **VLAN规划** | 设备名、VLAN ID、描述 | 一个 VLAN |

### 按需填 Sheet

| # | Sheet | 用途 |
|---|---|---|
| 4 | VRRP配置 | 网关冗余 |
| 5 | 路由配置 | 静态路由 |
| 6 | ACL配置 | 访问控制列表 |
| 7 | 安全策略 | 防火墙策略 |
| 8 | 安全域接口 | 接口划入安全域 |
| 9 | STP配置 | STP 角色 / BPDU 保护 / 边缘口 / **MSTP 区域（区域名·修订级别·实例映射）** |
| 10 | 终端配置 | PC/服务器的 IP、掩码、网关、DNS |
| 11 | NAT配置 | NAT EasyIP / NAT Server |
| 12 | **DHCP配置**（V2.0） | 全局地址池：地址池名、网段、掩码、网关、DNS、租期 |
| 13 | **OSPF配置**（V2.0） | 进程号、区域、宣告网段、Router ID |
| 14 | 验证清单 | 配置完的验证项（判定规则 + 验证方式） |
| 15 | 分区规划 | 拓扑分区（可选） |
| 16 | 拓扑注释 | 拓扑注释（可选） |

### 只读 / 示例 Sheet

| # | Sheet | 用途 |
|---|---|---|
| 17 | 填写示例 | 各 Sheet 的示例集中页（不参与解析） |
| 18 | 型号接口说明 | 各型号的接口列表（参考，只读） |

> 模板由 `make_template.py` 生成：`python make_template.py` → `templates/网络配置模板.xlsx`。
> 新增/修改能力后重跑一次，模板与解析器（`core/excel_reader.py` 的 PARSERS）即同步。

---

## 字段详解

### 设备清单

| 列 | 必填 | 说明 | 示例 |
|---|---|---|---|
| 序号 | 否 | 输出文件名的前缀 | 1 |
| **设备名** | **是** | sysname，唯一，只允许字母/数字/下划线/连字符 | CORE1 |
| **型号** | **是** | 从下拉选：S5700 / S3700 / AR2220 / USG6000V / PC / Server | S5700 |
| 角色 | 否 | core / access / firewall / router / isp / server / pc / other | core |
| **配置层级** | **是** | 越小越先配。建议：终端=1，接入=2，核心=3，防火墙=4，路由=5，ISP=6 | 3 |
| 上游设备 | 否 | 用于检测循环依赖 | FW1 |
| 串口号 | 视型号 | 查询方法：eNSP 右键设备→设置→配置→串口号 | 2002 |
| 登录账号 | 防火墙必填 | 串口登录用户名（不填默认 admin） | admin |
| 登录密码 | 防火墙必填 | 串口登录密码；也是防火墙配置里 manager-user 的密码（**每台设备可不同**） | 你自己的密码 |
| 备注 | 否 | 只进文档，不进配置 | 核心主 |

> **登录账号 / 登录密码**（2026-12-18 新增）：
> 防火墙 USG6000V 的 Console 需要登录认证。密码**不在代码里写死**，必须填在 Excel「设备清单」对应设备上。
> - 生成防火墙配置时：`manager-user ... password cipher` 用这一列的值
> - 串口下发时：用这一列的值登录
> - 其他设备（交换机/路由器）可不填（它们不需要登录）

### 接口配置

| 列 | 说明 |
|---|---|
| 设备名 | 必须在设备清单中存在 |
| 接口名 | 必须是该型号真实存在的口（参考 Sheet 10） |
| 模式 | access / trunk / l3 |
| VLAN | access 填单个如 20；trunk 填多个如 20,30 |
| IP 地址 | 只在 l3 模式填 |
| 掩码/前缀 | 可写 255.255.255.0 或 24 或 /24 |
| 描述 | description 命令内容 |
| 对端设备 | 生成拓扑连线用 |
| 对端接口 | 必须与对端设备的声明互相对应 |

---

## 校验规则（21 条）

系统会在生成配置前检查所有数据，任何一条不通过都终止。

| # | 校验项 | 报错示例 |
|---|---|---|
| 1 | 设备名唯一 | `[设备清单] 第 8 行：设备名 "CORE1" 重复（首次出现在第 3 行）` |
| 2 | 设备名非空 | `[设备清单] 第 5 行：设备名为空` |
| 3 | 设备名格式 | `[设备清单] 第 6 行：设备名含非法字符` |
| 4 | 型号在白名单 | `[设备清单] 第 8 行：型号 "S5701" 不支持` |
| 5 | 配置层级 ≥ 1 | `[设备清单] 第 9 行：配置层级 "0" 无效` |
| 6 | 上游设备存在 | `[设备清单] 第 12 行：上游设备 "CORE3" 不存在` |
| 7 | **无循环依赖** | `[设备清单] 检测到循环依赖：CORE1 → FW1 → CORE1` |
| 8 | 串口号必填且唯一 | `[设备清单] 第 12 行：串口号 2002 已被 "CORE1" 占用` |
| 9 | 接口所属设备存在 | `[接口配置] 第 15 行：设备 "CORE3" 不存在` |
| 10 | 接口名存在 | `[接口配置] 第 18 行：型号 S5700 没有接口 "GigabitEthernet0/0/25"` |
| 11 | 接口不重复 | `[接口配置] 第 20 行：CORE1 的 GigabitEthernet0/0/1 重复配置` |
| 12 | IP 格式 | `[接口配置] 第 22 行：IP "192.168.1.300" 格式错误` |
| 13 | 掩码格式 | `[接口配置] 第 23 行：掩码 "255.255.255.100" 无效` |
| 14 | 模式与 IP 一致 | `[接口配置] 第 25 行：GigabitEthernet0/0/1 是 access 模式，不能配 IP` |
| 15 | l3 不填 VLAN | `[接口配置] 第 22 行：Vlanif20 是 l3 模式，不需要填 VLAN` |
| 16 | VLAN 已定义 | `[接口配置] 第 25 行：ACC1 引用的 VLAN 99 未在「VLAN规划」中定义` |
| 17 | 对端设备存在 | `[接口配置] 第 28 行：对端设备 "SW9" 不存在` |
| 18 | **连线对称** | `[接口配置] PC1:Ethernet0/0/1 声明连 ACC1:Ethernet0/0/2，但 ACC1 未声明反向` |
| 19 | VRID 范围 1-255 | `[VRRP配置] 第 6 行：VRID "300" 超出范围` |
| 20 | 虚拟 IP 同网段 | `[VRRP配置] 第 7 行：虚拟 IP 与 VlanIf 实 IP 不在同一网段` |
| 21 | 下一跳可达 | `[路由配置] 第 12 行：下一跳 10.0.9.1 不在任何直连网段内` |
| 22 | 安全域合法 | `[安全策略] 第 5 行：安全域 "Trust" 无效（必须小写）` |
| 23 | 安全策略只在防火墙 | `[安全策略] 第 5 行：CORE1 是 S5700，不支持安全策略` |
| 24 | 验证规则语法 | `[验证清单] 第 8 行：判定规则 "contain Master" 无效` |

---

## 验证判定规则语法

| 写法 | 含义 | 示例 |
|---|---|---|
| `contains: XXX` | 输出包含 XXX | `contains: Master` |
| `not_contains: XXX` | 输出不含 XXX | `not_contains: Error` |
| `regex: 正则` | 正则匹配 | `regex: Master:\d+` |
| `packet_loss==0` | 丢包率等于 0 | 通 |
| `packet_loss==100` | 完全不通 | 用于验证隔离 |
| `equals: XXX` | 完全相等 | `equals: Total : 2` |
| `field: 列=值 列=值` | 按表格列名断言（锁定行） | `field: VRID=20 State=Master` |

### 验证模块进阶（M7.6，2026-12-18）

| 能力 | 说明 |
|---|---|
| **field: 结构化断言** | `field: VRID=20 State=Master` —— 锁定表格里 VRID=20 的那一行再看 State，不再「输出里有个 Master 就过」 |
| **负样本自检** | `python verify_config.py --selftest` —— 故意喂错样本，证明校验器真能抓错（10/10） |
| **证据存档** | 每条验证的原始输出存 `output/<方案>/evidence/#N_xxx.txt`，报告可追溯 |
| **失败分层** | 失败详情标注：配置问题 / 设备问题（连不上）/ 命令问题（不支持） |
| **退出码分层** | 0 通过 / 1 有失败 / 2 无法执行（运行错误） |

### 验证清单：手动 vs 自动（M7.5）

两套来源，二选一：

| 来源 | 怎么用 | 适合 |
|---|---|---|
| **手填清单** | 在 Excel「验证清单」Sheet 写 7 列 | 想精确控制测什么 |
| **自动建议**（`--auto` / GUI 勾「自动生成验证清单」） | 程序从配置推：VRRP 主备、NAT EasyIP+ACL、NAT Server 条数与映射端口、安全策略、静态路由、终端网关 | 换方案不想重新设计测试项 |

自动建议覆盖不了的（跨区 ping、财务隔离这种测"意图"的）—— 手工补在 Excel 里，
两种来源可以混着用（先 `--auto` 看建议，再在 Excel 里加自己那几条）。

---

## 型号接口对照

| 型号 | 接口数 | 接口名 | 说明 |
|---|---|---|---|
| **S5700** | 24 | GigabitEthernet0/0/1 ~ 24 | 24 口千兆交换机 |
| **S3700** | 24 | Ethernet0/0/1 ~ 22，GigabitEthernet0/0/1 ~ 2 | 22 百兆 + 2 千兆 |
| **AR2220** | 3 | GigabitEthernet0/0/0 ~ 2 | 路由器，从 0 开始 |
| **USG6000V** | 8 | GigabitEthernet0/0/0，GigabitEthernet1/0/0 ~ 6 | 防火墙 |
| **PC** | 1 | Ethernet0/0/1 | 无控制台 |
| **Server** | 1 | Ethernet0/0/1 | 无控制台 |

---

## 测试情况

### 正向测试

```
输入：tests/测试数据_示例.xlsx（14 台设备，38 个接口）
结果：✓ 校验通过，0 错误
```

### 反向测试

```
16 个用例，全部通过：
  ✅ 设备名重复        ✅ 型号不支持
  ✅ 接口不存在        ✅ IP 格式错误
  ✅ VLAN 未定义       ✅ VRRP 优先级超范围
  ✅ VRRP VIP不同网段  ✅ 路由下一跳不可达
  ✅ 安全域大小写      ✅ 非防火墙配策略
  ✅ 循环依赖          ✅ 连线不对称
  ✅ 验证规则写错      ✅ 串口号重复
  ✅ 三层口填VLAN      ✅ 配IP没掩码
```

---

## M1 完成标志

- [x] Excel 模板（18 Sheet，带下拉、示例、说明）
- [x] 数据模型（8 个 dataclass）
- [x] Excel 读取（支持任意 Sheet/行顺序）
- [x] 24 条校验规则（全部能定位到 Sheet+行+列）
- [x] 循环依赖检测
- [x] 连线对称性校验
- [x] 正向测试通过（0 错误）
- [x] 反向测试通过（16/16）

---

## 已知限制

| 限制 | 说明 |
|---|---|
| 只支持 6 种型号 | S5700 / S3700 / AR2220 / USG6000V / PC / Server |
| 不支持 Sheet 增删 | 10 个 Sheet 名称固定 |
| 中文列名 | 表头必须是中文（不支持英文表头） |
| 不支持合并单元格数据 | 数据区不能用合并单元格 |

---

---

# M2：配置生成

## 做了什么

把 Excel 数据注入真实设备的配置骨架，生成可直接导入 eNSP 的 `.cfg`。

**核心思路：骨架注入**

```
eNSP 真实导出的 .cfg（骨架）
        ↓
只替换用户数据段（sysname / vlan / interface / route / nat / policy）
        ↓
系统默认段原样保留 → 100% 可导入
```

**为什么不手写模板**：USG6000V 的 cfg 有 206 行，大部分是系统默认段（ike、ssh、各种 policy 空段）。手写必漏，漏了可能导入失败。用真实骨架最保险。

## 三套骨架

| 骨架 | 型号 | 行数 | 特殊点 |
|---|---|---|---|
| `skeletons/s5700.cfg.skeleton` | S5700 / S3700 | 89 | 无版本头，24 个 GE 口 |
| `skeletons/ar2220.cfg.skeleton` | AR2220 | 47 | `[V200R003C00]`，**sysname 前有 1 空格** |
| `skeletons/usg6000v.cfg.skeleton` | USG6000V | 206 | `!Software Version`，8 个 GE 口、4 个安全域 |

## 用法

```bash
PY="C:/Users/ZH/.workbuddy/binaries/python/envs/default/Scripts/python.exe"

# 生成配置
$PY generate_cfg.py tests/测试数据_示例.xlsx

# 指定输出目录
$PY generate_cfg.py 你的表.xlsx --out my_output

# 自测（94 项检查）
$PY tests/test_generator.py
```

## 输出结构

```
output/
├── cfg/
│   ├── 01_ACC1.cfg        ← 导入 eNSP 用（完整配置，含系统默认段）
│   ├── 02_ACC2.cfg
│   └── ...
├── txt/
│   ├── 01_ACC1.txt        ← 串口下发用（增量，只有用户配置）
│   └── ...
└── manifest.txt           ← 清单
```

**文件编号就是配置顺序**（按依赖排序），从 01 开始依次导入。

---

# M3：txt 增量下发

## `.cfg` 和 `.txt` 的区别

| 文件 | 用途 | 内容 |
|---|---|---|
| `.cfg` | **导入 eNSP**（右键 → 导入设备配置） | **完整配置**，含系统默认段（snmp/clock/aaa/user-interface…） |
| `.txt` | **串口逐条下发**（粘贴或 M5 自动发） | **只有用户配置**，跳过系统默认段 |

**为什么两种格式内容不同：**

- **`.cfg` 必须完整** —— eNSP 导入是整体替换，缺了系统默认段可能出问题
- **`.txt` 必须精简** —— 逐条下发时，`[V200R003C00]` 这类版本头会直接报错，
  重复下发 `snmp-agent`/`clock timezone` 等还可能覆盖设备上已调好的值

## 增量规则（白名单）

**只有这些段会写进 `.txt`：**

```
sysname / vlan / interface / acl number / ip route-static / ip pool
nat / security-policy / firewall zone（除 Local）/ stp
dhcp / ospf / bgp
```

**明确排除：**

| 被排除的 | 原因 |
|---|---|
| `[V200R003C00]` | 版本头，不是命令 |
| `!Software Version` | 注释行 |
| `snmp-agent` / `clock timezone` / `portal` / `drop` / `set cpu-usage` | 系统默认 |
| `aaa` | 含默认账号 `local-user`，不下发 |
| `user-interface` | 系统默认 |
| `wlan` / `cluster` / `diffserv` / `drop-profile` | 系统默认 |
| `ike` / `pki` / `sa` / `l2tp` / `location` 等 | 系统默认或空段 |
| `firewall zone Local` | 系统默认域 |
| 空 `interface` 段（如 `NULL0`） | 没有子命令 |

## 压缩效果

| 设备 | cfg 行 | txt 行 | 压缩 |
|---|---|---|---|
| ACC1 | 68 | 30 | 56% |
| CORE1 | 96 | 61 | 36% |
| FW1 | 207 | 99 | 52% |
| R1 | 43 | 23 | 47% |
| **合计** | **724** | **350** | **52%** |

## 例子：R1 的下发内容

```
undo terminal monitor          ← 关日志
system-view
sysname R1
acl number 2000
rule 5 permit source 192.168.0.0 0.0.255.255
interface GigabitEthernet0/0/0
ip address 202.100.1.2 255.255.255.252
description to-ISP
nat outbound 2000
nat server protocol tcp global current-interface www inside 10.0.3.10 www
nat server protocol tcp global current-interface ftp inside 10.0.3.20 ftp
interface GigabitEthernet0/0/1
ip address 10.0.0.1 255.255.255.252
description to-FW1
interface LoopBack0
ip address 1.1.1.1 255.255.255.255
description R1-ID
ip route-static 0.0.0.0 0.0.0.0 202.100.1.1
ip route-static 192.168.0.0 255.255.0.0 10.0.0.2
ip route-static 10.0.3.0 255.255.255.0 10.0.0.2
return
save
y                              ← save 的确认
```

**每份 txt 都是这个结构：关日志 → system-view → 用户配置 → return → save → y**

## M3 验收

```bash
$PY tests/test_txt_push.py
```

**检查 5 类（75 项）：**

| 类别 | 检查内容 |
|---|---|
| 结构 | 首行 `undo terminal monitor`、有 `system-view`、结尾 `return`/`save`/`y` |
| 无多余行 | 38 条禁用模式（版本头、注释、13 类系统默认段、空行） |
| 必要命令 | 每台设备指定必须出现的命令 |
| 增量比例 | 每台 txt < cfg 的 85% |
| 总体 | 整体压缩率 < 65%（实际 52%） |


---

# M4：拓扑文件生成（.topo）

## 定位：AI 理解需求，程序计算坐标

```
用户描述需求
    ↓
【M8 AI 技能】引导追问 → 填成 Excel        ← 负责"理解"
    ↓
Excel（结构化数据）
    ↓
【M1】校验 →【M2】cfg →【M3】txt →【M4】.topo  ← 负责"计算"
```

**M4 不"理解"拓扑该怎么画，只做确定性计算：**
- 层级由设备角色决定（`isp/router/firewall/core/access/terminal/server`）
- 坐标由布局算法算（业务分层 + 层内重心排序）
- 分区/注释先自动推断，Excel 填了就覆盖

**为什么不交给 AI 直接画：**
| 项目 | 程序算 | AI 估 |
|---|---|---|
| 坐标 | 确定性，可复算 | 每次不同 |
| 分区避让 | 精确 0 重叠 | 可能画歪 |
| 50 台设备 | 与 8 台同质量 | 越复杂越易错 |
| 出问题 | 改一个参数重跑 | 只能"再改改" |

## 用法

```bash
# 只生成新拓扑图
$PY auto_all.py "cases/示例方案/测试数据.xlsx" \
    --make-topo "output/topo/网络拓扑.topo"

# 生成全部（cfg + txt + 在已有拓扑上改 IP + 新拓扑图）
$PY auto_all.py "cases/示例方案/测试数据.xlsx" \
    --topo "已有拓扑.topo" \
    --make-topo "output/topo/网络拓扑.topo"
```

**两个拓扑选项的区别：**

| 选项 | 作用 |
|---|---|
| `--topo` | 在**已有** `.topo` 上改 PC/服务器 IP（保留你手工摆的布局） |
| `--make-topo` | **从零生成**全新 `.topo`（自动布局 + 分区 + 注释） |

## 自动布局规则

**分层（自上而下）：**

```
Tier 0   isp        运营商
Tier 1   router     出口路由
Tier 2   firewall   防火墙
Tier 3   core       核心交换机
Tier 4   access     接入交换机
Tier 5   terminal   终端 PC
Tier 6   server     服务器（DMZ）
```

**层内排序**：按上层邻居的平均列号（重心法），减少连线交叉。

**DMZ 惯例**：服务器挂到上游（防火墙）下一层，并靠右独立成列。

**折行**：单层超过 8 台自动折行，避免画布无限变宽。

## 自动推断 vs Excel 覆盖

### 分区（Sheet「分区规划」，可选）

**留空整张表 = 按角色自动推断：**

| 分区 | 颜色 | 角色 |
|---|---|---|
| OUTSIDE / ISP | isp（黄） | isp |
| TRUST 核心 | trust（绿） | router / firewall / core |
| 接入层 | access（青） | access / terminal |
| DMZ | dmz（深黄） | server + 名字含 DMZ 的设备 |

**填了就按你填的来。**

### 注释（Sheet「拓扑注释」，可选）

**留空整张表 = 按数据自动生成：**

| 设备类型 | 注释内容 |
|---|---|
| 终端 | `IP: 192.168.20.10/24` + `GW: 192.168.20.254` |
| 有 VRRP | `VRRP Master` + `Priority 120` |
| 有 LoopBack | `LoopBack0: 3.3.3.3/32` |
| 其他三层设备 | 前 2 个业务口（自动排除管理口） |

**填了就以你填的为准，覆盖自动生成。换行写 `\n`。**

## 三个防重叠机制

| 机制 | 做法 |
|---|---|
| **分区避让** | 按 top 排序，冲突时比较垂直/水平重叠量，让小的那边；保底 180×150 |
| **注释避让** | 维护已占用矩形列表，冲突则下移，最多 200 次 |
| **注释避图标** | 先把每台设备的图标区（`x±35, y-35 ~ y+100`）标记为占用 |

> **`y+100` 这个数字来自实测**：eNSP 图标下方会自动渲染设备名 + 接口标签，
> 注释必须放在这之下，否则会和接口文字重叠。

## 关键格式规则（全部实测）

| 项目 | 值 |
|---|---|
| 编码 | **GBK**（UTF-8 会导致 eNSP 打开空白画布，且不报错） |
| 换行 | CRLF |
| `edit_left` | **cx + 27**（40 个官方样例无例外） |
| `edit_top` | **cy + 54** |
| 端口索引 | **扁平序号从 0 开始**，顺序 = slot 里 interface 的声明顺序 |
| 注释尺寸 | 宽 = 最长行显示宽度 × 7.9 + 8；高 = 行数 × 16 + 2 |

**端口索引映射表（实测）：**

| 型号 | 映射 |
|---|---|
| S3700 | `0~21` → Eth0/0/1~22，`22` → GE0/0/1，`23` → GE0/0/2 |
| S5700 | `0~23` → GE0/0/1~24 |
| AR2220 | `0` → GE0/0/0，`1` → GE0/0/1，`2` → GE0/0/2 |
| PC / Server | `0` → Ethernet0/0/1 |
| USG6000V | `0` → GE0/0/0，`1~7` → GE1/0/0~1/0/6 |

## M4 验收

```bash
$PY tests/test_topo_generator.py    # 端到端（97 项）
$PY tests/test_topo_layout.py       # 布局引擎（28 项）
```

## 各型号生成的配置

| 型号 | 生成内容 |
|---|---|
| **S5700 / S3700** | sysname、vlan batch、vlan 详细段、access/trunk 口、Vlanif、VRRP、静态路由、ACL |
| **AR2220** | sysname（带 1 空格）、接口 IP、静态路由、ACL、**nat outbound / nat server** |
| **USG6000V** | sysname、接口 IP、4 个安全域及成员、**security-policy**、静态路由、ACL |

## NAT 配置（Sheet 9）

| 类型 | 填什么 | 生成什么 |
|---|---|---|
| **easyip** | ACL 编号 + 出接口 | `nat outbound 2000` |
| **server** | 协议 + 公网端口 + 内网IP + 内网端口 | `nat server protocol tcp global current-interface 80 inside 10.0.3.10 80` |

## 强制规则

| 规则 | 原因 |
|---|---|
| **每台设备配置前关日志** | txt 文件第一行就是 `undo terminal monitor`，防火墙额外加 `undo info-center enable` |
| **保留骨架默认段** | 删了可能导入失败 |
| **清掉骨架测试数据** | 骨架里有 TEST-SW / 10.9.9.1 等，必须清 |
| **AR2220 的 sysname 带 1 空格** | 实测特性，不能统一处理 |
| **CRLF + 无 BOM** | eNSP 的要求，已实测 |

## 验收标准

- [x] 格式：9 个 cfg 全部 CRLF、无 BOM、开头空行、结尾 return
- [x] 内容：94 项静态检查全部通过
- [x] 污染清除：TEST-SW / TEST-AR / TEST-FW / 10.9.x.x 全部清掉
- [ ] **实际导入 eNSP 验证**（需要你操作）

---

## 完整流程

```
① 填 Excel
     ↓
② $PY main.py 你的表.xlsx       ← 读取 + 校验
     ↓
③ $PY generate_cfg.py 你的表.xlsx  ← 生成配置
     ↓
④ 导入 eNSP
     ↓
⑤ 按验证清单测试
```

---

---

# M2+：拓扑 IP 自动配置 + 一站式入口

## 新增能力

| 能力 | 说明 |
|---|---|
| **PC / 服务器 IP 自动配置** | 直接写入 .topo 的 `settings` 字段 |
| **一站式入口** | 一条命令完成：读表 → 校验 → 生成 cfg → 写拓扑 |
| **Excel 第 10 个 Sheet「终端配置」** | 专门管 PC/服务器的 IP/掩码/网关 |

## 核心发现：PC 的配置就在 .topo 里

实测发现（eNSP 1.3.00.100）：

```
<dev id="..." name="PC1" model="PC" settings=" -simpc_ip 192.168.20.10
     -simpc_mask 255.255.255.0  -simpc_gateway 192.168.20.254
     -simpc_mac 54-89-98-E8-68-B2 ... " />
```

**PC 的 IP 不是存在 PC.xml 里，而是存在 .topo 的 settings 属性里。**

**服务器用另一套参数名：**

```
<dev name="WEB" model="Server" settings="-domain 0 -eth 54-89-98-6B-07-3D
     -ipaddr 10.0.3.10 -ipmask 255.255.255.0 -gateway 10.0.3.254 ..." />
```

## 用法

```bash
PY="C:/Users/ZH/.workbuddy/binaries/python/envs/default/Scripts/python.exe"

# 一站式：生成 cfg + 写拓扑 IP
$PY auto_all.py tests/测试数据_示例.xlsx --topo "路径/拓扑.topo"

# 只生成 cfg
$PY auto_all.py tests/测试数据_示例.xlsx --gen-only

# 拓扑另存
$PY auto_all.py 表.xlsx --topo 原.topo --topo-out 新.topo
```

## 安全设计

| 原则 | 做法 |
|---|---|
| **只改 IP 三个字段** | `-simpc_ip` / `-simpc_mask` / `-simpc_gateway` |
| **MAC 绝对不动** | `-simpc_mac` / `-eth` 原样保留 |
| **其余字节不变** | 已验证：改 7 台只影响 14 行，25000+ 字节其余部分完全一致 |
| **编码保持 GBK** | 与 eNSP 一致 |
| **原子写入** | 先写 .tmp 再替换 |

## 手动 vs 自动边界

| 环节 | 谁做 | 可靠性 |
|---|---|---|
| 读表 + 校验 | 程序 | 100% |
| 生成 9 份 cfg | 程序 | 100% |
| 写 PC/服务器 IP | 程序 | 100% |
| **打开 .topo** | **人** | — |
| **点启动按钮** | **人** | — |
| **勾服务器 HTTP/FTP 服务** | **人** | — |
| **导入 cfg** | **人** | — |

**为什么点启动不自动**：eNSP 无 API，只能模拟点击；DPI 缩放/版本变化会失准；失败时无法定位。手动 3 秒，零风险。

## 新增文件

```
core/topo_editor.py          .topo 读写（改 PC/Server IP）
auto_all.py                  一站式入口
tests/test_topo_editor.py    26 项测试
output/全自动使用说明.txt      完整使用文档
```

**未修改任何 M1/M2 已有文件**（只新增了 Sheet 和独立模块）。

## 测试结果

| 测试 | 结果 |
|---|---|
| M1 正向（16 设备） | ✅ 0 错误 |
| M1 反向 | ✅ 16/16 |
| M2 生成 | ✅ 94 项通过 |
| **拓扑编辑器** | ✅ **26 项通过** |
| 字节完整性 | ✅ 只改 14 行，其余不变 |

---

# M2 验收（真机验证通过）

## 验收结果：全部通过（2026-12-13）

**9 份 cfg 导入 eNSP，配置全部生效，端到端全通。**

| 设备 | 关键验证项 | 结果 |
|---|---|---|
| **ACC1** | VLAN 描述 `RD-YanFa`/`OA-BanGong`（无乱码） | ✅ |
| | 边缘端口 + BPDU 保护（`Protection=BPDU`） | ✅ |
| **CORE1** | 心跳口 GE0/0/3 UP（46 万组播包） | ✅ |
| | STP 列表无 GE0/0/3（`stp disable` 生效） | ✅ |
| | VRRP 3 组全 Master | ✅ |
| **CORE2** | **VRRP 3 组全 Backup** | ✅ |
| **FW1** | 登录成功、三域成员正确、策略 8 条 + default | ✅ |
| **R1** | **NAT outbound Total:1** | ✅ |
| | NAT server Total:2 | ✅ |
| **ISP** | 回程路由、LoopBack0 | ✅ |
| **端到端** | PC1 ping 8.8.8.8（5/5，TTL=252） | ✅ |
| | PC5 → DMZ 不通（财务隔离） | ✅ |
| | 外网 telnet 202.100.1.2:21 → `220 FtpServerTry` | ✅ |

## 三个"看起来像问题"实际正常

| 现象 | 原因 |
|---|---|
| GE0/0/0 显示 `down/down` | 管理口未接线，正常。有 IP 就说明配置生效 |
| 策略 `Total:9` 而非 8 | 第 0 条 `default` 是系统自带缺省规则 |
| telnet 80 端口卡住 | HTTP 服务端等客户端先说话，`Connected to` 即证明通 |

## STP 列（v2 新增，通用化改造）

**接口配置 Sheet 新增第 10 列「STP」：**

| 值 | 生成 |
|---|---|
| 留空 | 不生成任何 stp 命令（保持默认，参与 STP） |
| `disable` | ` stp disable`（该口关闭 STP） |
| `enable` | 不生成（显式保持默认） |

**用途：** VRRP 心跳口必须填 `disable`。否则 STP 会阻塞心跳口导致双 Master。

> **兼容性：** 老表格没有这一列时，仍会按描述里含 `heartbeat` 自动推断。
> 新表格建议用 STP 列显式指定，不依赖描述文字。

## 测试情况（最终）

| 测试 | 结果 |
|---|---|
| M1 正向（16 设备 49 接口） | ✅ 0 错误 |
| M1 反向（含空表用例） | ✅ **25/25** |
| M2 生成 | ✅ **117 项** |
| M3 txt 增量下发 | ✅ **75 项** |
| M4 布局引擎 | ✅ **28 项** |
| M4 .topo 端到端 | ✅ **79 项** |
| 拓扑编辑器 | ✅ **27 项** |
| 架构约束（主程序独立性） | ✅ **22 项** |
| M9 端到端回归 | ✅ **44 项** |
| M10 GUI（含真实点击流程） | ✅ **86 项** |
| **M5 串口下发（模拟设备）** | 🟡 **43 项**（待实机验证） |
| 与示例对比 | ✅ 核心配置全对齐（差异仅时间戳/密码类型等无害项） |
| **合计** | **551 项全通过** |

---

*M1 完成于 2026-12-13*  
*M2 完成于 2026-12-13（真机验收通过）*  
*M2+ 拓扑配置完成于 2026-12-13*  
*通用化改造完成于 2026-12-13（STP 列 + 管理口自动识别 + cases 分离）*  
*M3 完成于 2026-12-13（txt 增量下发，压缩 52%）*  
*M4 完成于 2026-12-13（.topo 自动布局，GBK+CRLF，三重防重叠）*  
*M9 完成于 2026-12-13（端到端回归 + 确定性 UUID + 基准快照）*  
*M10 完成于 2026-12-13（Tkinter 界面，Apple HIG macOS 规范，人工验证通过）*  
*M5 完成于 2026-12-18（串口下发，TCP 承载，实机验证 9 台全部成功，51 项测试通过）*
*M9 完成于 2026-12-13（端到端回归 44 项 + 确定性 UUID + 基准快照）*  
*M10 于 2026-12-13 完成并通过人工验证（Tkinter 界面，参照 Apple HIG macOS 规范）*
