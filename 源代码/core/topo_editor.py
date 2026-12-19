"""eNSP .topo 文件编辑器。

职责：读取 .topo，修改 PC / Server 的 IP 配置，原样写回。

实测得到的格式规格（eNSP 1.3.00.100）：
- 编码：GBK（UTF-8 解码会失败）
- 换行：CRLF
- 根元素：<topo version="1.3.00.100">
- 设备：<dev id="UUID" name="PC1" poe="0" model="PC" settings="..." system_mac="..." com_port="0" ...>

PC 的 settings（注意开头有空格）：
    " -simpc_ip 0.0.0.0  -simpc_mask 0.0.0.0  -simpc_gateway 0.0.0.0
       -simpc_mac 54-89-98-E8-68-B2  ...  -simpc_type MODE_IS_INCLUDE "

Server 的 settings（开头无空格）：
    "-domain 0 -eth 54-89-98-6B-07-3D -ipaddr 0.0.0.0 -ipmask 255.255.255.0
       -gateway 0.0.0.0 ... -dnslist NULL"

关键原则：
1. 只改 ipaddr / ipmask / gateway（或 -simpc_* 对应项）
2. MAC（-simpc_mac / -eth）绝对不动
3. 其他字段原样保留
4. 其余内容（连线、坐标、其他设备）一个字节都不动
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple


@dataclass
class TopoDevice:
    """从 .topo 里解析出的一台设备"""

    name: str
    model: str
    uuid: str
    com_port: str
    settings: str
    raw_tag: str        # 完整的 <dev ...> 原始文本（用于替换）


class TopoEditor:
    """.topo 文件编辑器

    用法：
        ed = TopoEditor("xxx.topo")
        ed.load()
        ed.set_pc_ip("PC1", "192.168.20.10", "255.255.255.0", "192.168.20.254")
        ed.set_server_ip("WEB", "10.0.3.10", "255.255.255.0", "10.0.3.254")
        ed.save("yyy.topo")
    """

    def __init__(self, path: str):
        self.path = Path(path)
        self.text: str = ""
        self.devices: Dict[str, TopoDevice] = {}
        self._modified: List[str] = []   # 记录改过哪些设备

    # ---------- 读取 ----------

    def load(self) -> "TopoEditor":
        if not self.path.exists():
            raise FileNotFoundError(f"拓扑文件不存在：{self.path}")

        raw = self.path.read_bytes()

        # 编码判定：先试 GBK，不行再试 UTF-8
        try:
            self.text = raw.decode("gbk")
            self._encoding = "gbk"
        except UnicodeDecodeError:
            self.text = raw.decode("utf-8")
            self._encoding = "utf-8"

        self._parse_devices()
        return self

    def _parse_devices(self):
        self.devices = {}
        # 只匹配 <dev ...> （不匹配 </dev>）
        for m in re.finditer(r"<dev\s+([^>]*?)/?>", self.text):
            tag = m.group(0)
            attrs = m.group(1)

            def attr(key: str) -> str:
                mm = re.search(key + r'="([^"]*)"', attrs)
                return mm.group(1) if mm else ""

            name = attr("name")
            if not name:
                continue

            self.devices[name] = TopoDevice(
                name=name,
                model=attr("model"),
                uuid=attr("id"),
                com_port=attr("com_port"),
                settings=attr("settings"),
                raw_tag=tag,
            )

    # ---------- 查询 ----------

    def list_devices(self) -> List[TopoDevice]:
        return list(self.devices.values())

    def get_settings(self, name: str) -> str:
        dev = self.devices.get(name)
        return dev.settings if dev else ""

    def get_pc_ip(self, name: str) -> Tuple[str, str, str]:
        """返回 (ip, mask, gateway)"""
        s = self.get_settings(name)
        def pick(k):
            mm = re.search(k + r"\s+(\S+)", s)
            return mm.group(1) if mm else ""
        return (pick("-simpc_ip"), pick("-simpc_mask"), pick("-simpc_gateway"))

    # ---------- 修改：PC ----------

    def set_pc_ip(self, name: str, ip: str, mask: str, gateway: str,
                  hostname: str = "") -> bool:
        """设置 PC 的 IP 和主机名。只影响 PC 型号。

        hostname 为空时按设备名小写（与示例一致：PC1 → pc1）。
        骨架里可能没有 -simpc_hostname 字段，此时插入到 settings 最前面。
        """
        dev = self.devices.get(name)
        if dev is None:
            raise KeyError(f"拓扑里没有设备 {name}")
        if dev.model != "PC":
            raise ValueError(f"{name} 是 {dev.model}，不是 PC")

        new_settings = self._replace_param(dev.settings, "-simpc_ip", ip)
        new_settings = self._replace_param(new_settings, "-simpc_mask", mask)
        new_settings = self._replace_param(new_settings, "-simpc_gateway", gateway)

        # 用户指出：PC 主机名严格区分大小写 -> 用 Excel 里的原名，不改大小写
        hn = hostname or name
        if "-simpc_hostname" in new_settings:
            new_settings = self._replace_param(new_settings, "-simpc_hostname", hn)
        else:
            new_settings = f" -simpc_hostname {hn}" + new_settings

        return self._apply_settings(dev, new_settings)

    # ---------- 修改：Server ----------

    def set_server_ip(self, name: str, ip: str, mask: str, gateway: str) -> bool:
        """设置 Server 的 IP。只影响 Server 型号。"""
        dev = self.devices.get(name)
        if dev is None:
            raise KeyError(f"拓扑里没有设备 {name}")
        if dev.model != "Server":
            raise ValueError(f"{name} 是 {dev.model}，不是 Server")

        new_settings = self._replace_param(dev.settings, "-ipaddr", ip)
        new_settings = self._replace_param(new_settings, "-ipmask", mask)
        new_settings = self._replace_param(new_settings, "-gateway", gateway)

        return self._apply_settings(dev, new_settings)

    # ---------- 内部工具 ----------

    @staticmethod
    def _replace_param(settings: str, key: str, value: str) -> str:
        """在 settings 串里替换某个参数的值。

        参数格式：-key <value>（空格分隔）
        """
        # 用负向断言，避免 -gateway 匹配到 -simpc_gateway
        pattern = re.compile(r"(" + re.escape(key) + r"\s+)(\S+)")
        if not pattern.search(settings):
            # 参数不存在，说明格式不符合预期，不硬塞
            return settings
        return pattern.sub(lambda m: m.group(1) + value, settings, count=1)

    def _apply_settings(self, dev: TopoDevice, new_settings: str) -> bool:
        if new_settings == dev.settings:
            return False

        # 只替换这台设备 raw_tag 里的 settings="..." 部分
        old = dev.raw_tag
        new_tag = re.sub(
            r'(settings=")[^"]*(")',
            lambda m: m.group(1) + new_settings + m.group(2),
            old,
            count=1,
        )
        if new_tag == old:
            raise RuntimeError(f"{dev.name} 的 settings 替换失败")

        # 替换到全文
        if old not in self.text:
            raise RuntimeError(f"{dev.name} 的原始标签在文中找不到，可能已重复替换")

        self.text = self.text.replace(old, new_tag, 1)

        # 更新内存中的对象
        dev.settings = new_settings
        dev.raw_tag = new_tag
        if dev.name not in self._modified:
            self._modified.append(dev.name)
        return True

    # ---------- 保存 ----------

    def save(self, target: Optional[str] = None) -> Path:
        """写回文件。target 为空则覆盖原文件。

        始终使用 GBK + 原换行风格。
        """
        out = Path(target) if target else self.path

        # 统一用 GBK 编码（与 eNSP 一致）
        data = self.text.encode("gbk", errors="replace")

        # 原子写：先写临时文件再替换
        tmp = out.with_suffix(out.suffix + ".tmp")
        tmp.write_bytes(data)
        if out.exists():
            out.unlink()
        tmp.rename(out)

        return out

    # ---------- 报告 ----------

    def summary(self) -> str:
        lines = [f"拓扑文件：{self.path}", f"设备数：{len(self.devices)}", ""]

        pcs = [d for d in self.devices.values() if d.model == "PC"]
        servers = [d for d in self.devices.values() if d.model == "Server"]
        others = [d for d in self.devices.values() if d.model not in ("PC", "Server")]

        lines.append(f"PC（{len(pcs)} 台）：")
        for d in sorted(pcs, key=lambda x: x.name):
            ip, mask, gw = self.get_pc_ip(d.name)
            lines.append(f"  {d.name:10s} ip={ip or '(空)':16s} mask={mask or '-':16s} gw={gw or '-'}")

        lines.append("")
        lines.append(f"Server（{len(servers)} 台）：")
        for d in sorted(servers, key=lambda x: x.name):
            s = d.settings
            def pick(k):
                mm = re.search(k + r"\s+(\S+)", s)
                return mm.group(1) if mm else ""
            lines.append(f"  {d.name:10s} ip={pick('-ipaddr') or '(空)':16s} "
                         f"mask={pick('-ipmask') or '-':16s} gw={pick('-gateway') or '-'}")

        lines.append("")
        lines.append(f"网络设备（{len(others)} 台，串口用于下发）：")
        for d in sorted(others, key=lambda x: x.name):
            lines.append(f"  {d.name:10s} {d.model:10s} com_port={d.com_port}")

        return "\n".join(lines)
