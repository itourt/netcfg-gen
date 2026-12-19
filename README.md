# 网络配置生成器 netcfg-gen

[![Python](https://img.shields.io/badge/Python-3.13-blue)](https://www.python.org/)
[![Platform](https://img.shields.io/badge/platform-Windows-lightgrey)](https://learn.microsoft.com/windows/)
[![eNSP](https://img.shields.io/badge/Huawei-eNSP-red)]()
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Version](https://img.shields.io/badge/version-2.0-orange)]()

一个把「Excel 里的网络方案」变成「华为 eNSP 可用的设备配置」的桌面工具。

**填一张 Excel，剩下的配置生成、下发、验证交给它。**

![界面截图](docs/screenshot-gui.png)

---

## 这个仓库里有什么

| 目录 | 内容 |
|---|---|
| [`源代码/`](源代码/) | 程序的全部源代码（Python），附完整说明文档 `源代码/README.md` |
| [`netcfg-gen/`](netcfg-gen/) | 绿色版软件包：双击 `netcfg-gen.exe` 即用（免安装、不写注册表） |

## 它能做什么

**核心流程**：Excel 校验 → 生成 cfg/txt（必做）；**可选**：拓扑图、串口下发、配置验证、AI 技能。

| 能力 | 说明 |
|---|---|
| Excel → 校验 | 字段格式、引用完整性、连线对称、型号能力、VLAN 定义等；错误定位到「哪个 Sheet / 第几行 / 第几列 + 修复建议」 |
| Excel → 配置 | 按 S5700 / AR2220 / USG6000V 骨架生成 `.cfg` 与 `.txt`（可导入 eNSP 或逐条下发） |
| 拓扑图 (.topo) | 自动分层布局（ISP→路由→防火墙→核心→接入→终端）、分区框、注释、连线，可直接在 eNSP 打开 |
| 串口下发 | TCP 连 eNSP 串口（2000-2099），按依赖逐台下发，回读核验、失败重试 |
| 配置验证 | 从配置自动推验证清单，自动/人工严格区分，出报告 |
| AI 技能 | `skills/network-design-to-excel`：把自然语言需求多轮追问成一份填好的 Excel |

**支持型号**：S5700 / S3700（交换机）、AR2220（路由器）、USG6000V（防火墙）、PC / Server  
**支持能力**：VLAN、接口、VRRP、静态路由、ACL、安全策略、安全域、NAT、STP / **MSTP**、**DHCP**、**OSPF**、**链路聚合 Eth-Trunk**、终端配置

## 快速开始

1. 下载/进入 [`netcfg-gen/`](netcfg-gen/)，双击 **`netcfg-gen.exe`**
2. 在 `方案/` 里选一份 Excel（示例 `方案E_四项全开_21台.xlsx` 或空白模板 `网络配置模板.xlsx`）
3. 按界面提示：校验 → 生成 cfg/txt（可选 .topo / 串口下发 / 验证）
4. 产物在 `output/`；验证原始输出在 `cache/`（可随时全删）

> Windows 绿色版，免安装、不写注册表；串口下发需本机装 eNSP。

## 文档

- 完整使用说明与开发文档：[`源代码/README.md`](源代码/README.md)
- 界面操作教程：`源代码/界面验证教程.md`
- 许可证：[LICENSE](LICENSE)（MIT）
