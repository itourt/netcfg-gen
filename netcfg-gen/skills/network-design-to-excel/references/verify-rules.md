# 验证清单规则（AI 技能 · 自动 / 人工 严格判定）

> 配套技能：network-design-to-excel
> **每条验证项都要能回答：自动还是人工？没有模糊地带。**

## 一、判定标准（只有一条）

**设备有没有串口（eNSP 里的命令行控制台）**

| 型号 | 有串口？ | 能自动？ |
|---|---|---|
| S5700 交换机 | 有（2000-2099） | ✅ 自动 |
| S3700 交换机 | 有 | ✅ 自动 |
| AR2220 路由器 | 有 | ✅ 自动 |
| USG6000V 防火墙 | 有 | ✅ 自动 |
| **PC** | **没有** | ❌ 只能人工 |
| **Server（服务器）** | **没有** | ❌ 只能人工 |

**PC / 服务器在 eNSP 里是图形界面点出来的，没有命令行** —— 程序连不上去，替不了。

## 二、验证方式列（Excel 验证清单第 8 列）

| 值 | 含义 | 什么时候用 |
|---|---|---|
| `自动` | 程序通过串口下发命令 + 自动判定 | 有串口的设备 |
| `人工` | 人在 eNSP 里手动执行 | PC / 服务器，或用户要手测 |
| 留空 | 程序按设备串口号自动判断 | 有串口→自动，没串口→人工 |

**硬规则**：PC / 服务器那一行的「验证方式」**不能写「自动」**（校验会报错）。

## 三、判定规则语法（6 种，只能写这些）

```
contains: XXX        输出里要有 XXX
not_contains: XXX    输出里不能有 XXX
regex: 正则           正则匹配（不区分大小写）
packet_loss==0       丢包率 = 0
packet_loss==100     丢包率 = 100（完全不通）
equals: XXX          输出去掉首尾空白后完全相等
field: 列=值 列=值    按表格列名断言，锁定某一行（结构化）
```

### field: 怎么用（推荐用于表格类输出）

```
field: VRID=20 State=Master
→ 在 display vrrp brief 的表里找「VRID 列 == 20」的那一行，看 State 列 == Master

field: Destination/Mask=192.168.0.0/16 NextHop=202.100.1.2
→ 路由表里找目的网段那一行，看下一跳对不对
```

**为什么用 field 而不是 contains**：
`contains: Master` 只要输出里出现 Master 就过 —— 哪怕 VRID 20 是 Backup、
只是 VRID 30 是 Master，也会误过。`field:` 锁定 VRID=20 那一行，避免误判。

## 四、常见配置 → 该配什么验证项

### 自动（有串口设备）

| 配置 | 设备 | 命令 | 判定规则 |
|---|---|---|---|
| VRRP 主 | CORE1 | `display vrrp brief` | `field: VRID=20 State=Master` |
| VRRP 备 | CORE2 | `display vrrp brief` | `field: VRID=20 State=Backup` |
| NAT EasyIP | R1 | `display nat outbound` | `contains: easyip` |
| NAT Server（2 条） | R1 | `display nat server` | `contains: Total : 2` |
| 安全策略 | FW1 | `display security-policy rule all` | `regex: Total:\s*[1-9]` |
| 静态路由 | R1 | `display ip routing-table` | `field: Destination/Mask=192.168.0.0/16 NextHop=10.0.0.2` |
| 外网映射 | ISP | `telnet 202.100.1.2 21` | `contains: Connected` |
| STP 根桥 | CORE1 | `display stp` | `regex: Primary root` |
| MSTP 区域 | CORE1 | `display stp region-configuration` | `contains: MSTPREGION` |
| MSTP 实例映射 | CORE1 | `display stp region-configuration` | `contains: instance 1 vlan` |
| Eth-Trunk 成员 | CORE1 | `display eth-trunk` | `contains: Eth-Trunk1` |
| Eth-Trunk 成员数 | CORE1 | `display eth-trunk` | `field: Eth-Trunk1 ...` 或 `contains: 2`（看输出用 `contains:`/`regex:` 判成员 UP） |
| DHCP 地址池 | CORE1 | `display ip pool` | `contains: pool-110` |
| DHCP 生效 | CORE1 | `display current-configuration | include dhcp` | `contains: dhcp select global` |
| OSPF 邻居 | CORE1 | `display ospf peer brief` | `contains: Full`（或 `field: Full` 邻居表） |
| OSPF 路由 | R1 | `display ip routing-table protocol ospf` | `contains: OSPF` |

> ⚠️ 安全策略不要写死 `Total: 9` —— 设备有自带 default 规则，
> Excel 条数和设备条数差 1 是常态。用 `regex: Total:\s*[1-9]` 判「有规则」。

### 人工（PC / 服务器）

| 想验什么 | 在哪台 | 命令 | 判定规则 | 验证方式 |
|---|---|---|---|---|
| 内网能上外网 | PC1 | `ping 8.8.8.8` | `packet_loss==0` | 人工 |
| 内网能到 DMZ | PC1 | `ping 10.0.3.20` | `packet_loss==0` | 人工 |
| 财务隔离 | PC5 | `ping 10.0.3.10` | `packet_loss==100` | 人工 |
| 网关（VRRP VIP） | PC1 | `ping 192.168.20.254` | `packet_loss==0` | 人工 |

## 五、写验证清单时的三句话

1. 能自动的（有串口）→ 尽量写 `display ...` + `field:`/`contains:`，别只写配置不验证
2. 不能自动的（PC/服务器）→ 「验证方式」写 `人工`，期望里写清楚看到什么
3. 每条都要有「判定规则」和「验证方式」，缺一不可
