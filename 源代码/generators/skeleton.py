"""骨架引擎：把 eNSP 导出的原始 cfg 拆成结构化段落，再按需重组。

设计原则（来自实测）：
1. 骨架来自真实设备导出，所有"系统默认段"原样保留 → 100% 可导入
2. 只替换"用户数据段"（sysname / vlan / interface / route / policy ...）
3. 保持原始字节格式：CRLF 换行、无 BOM、开头空行、段间 # 分隔

核心概念：
    一个 cfg 文件 = 若干 Block
    每个 Block = (head, body_lines)
        head      = 头部标识，如 "sysname"、"interface GigabitEthernet0/0/1"、"vlan"、"#"
        body_lines= 该段的行（不含 head）
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional


CRLF = "\r\n"


@dataclass
class Block:
    """配置骨架中的一个段落。

    text 是完整的段落文本（不含结尾的 # 分隔符）。
    """

    text: str

    @property
    def head(self) -> str:
        """段落第一行（去掉首尾空白）"""
        if not self.text:
            return ""
        return self.text.split("\n")[0].strip()

    @property
    def head_no_space(self) -> str:
        return self.head

    def is_empty_marker(self) -> bool:
        return self.head == "#" or self.text.strip() == ""

    def matches(self, prefix: str) -> bool:
        """段落头部是否以某前缀开头（忽略缩进）"""
        return self.head.startswith(prefix)

    def get_child_lines(self) -> List[str]:
        """返回除第一行以外的行（保留原缩进）"""
        lines = self.text.split("\n")
        return lines[1:] if len(lines) > 1 else []


@dataclass
class Skeleton:
    """一个完整的配置骨架。"""

    path: str
    blocks: List[Block] = field(default_factory=list)
    trailing_nul: bool = False     # 原始文件结尾是否有 \x00

    @classmethod
    def load(cls, path: str) -> "Skeleton":
        """从文件加载骨架。

        处理要点：
        - 按 CRLF 切行（骨架统一是 CRLF）
        - 以单独一行的 # 作为段分隔符
        - 记录结尾的 \\x00（原文件有，但我们生成时不写）
        """
        raw = open(path, "rb").read()

        # 去掉结尾的 \x00（实测不是必需，生成时不带）
        has_nul = raw.endswith(b"\x00")
        if has_nul:
            raw = raw[:-1]

        text = raw.decode("utf-8", errors="replace")
        # 统一成 \n 处理，最后再转回 CRLF
        text = text.replace("\r\n", "\n").replace("\r", "\n")

        blocks: List[Block] = []
        current: List[str] = []

        for line in text.split("\n"):
            if line.strip() == "#":
                # 段分隔符：把当前累积的行作为一个 Block
                if current:
                    blocks.append(Block(text="\n".join(current)))
                    current = []
                # # 本身也作为一个 Block，便于原样还原
                blocks.append(Block(text="#"))
            else:
                current.append(line)

        if current:
            blocks.append(Block(text="\n".join(current)))

        return cls(path=path, blocks=blocks, trailing_nul=has_nul)

    # ---------- 查找与替换 ----------

    def find(self, prefix: str) -> Optional[Block]:
        """找第一个头部匹配 prefix 的段落"""
        for b in self.blocks:
            if b.matches(prefix):
                return b
        return None

    def find_all(self, prefix: str) -> List[Block]:
        return [b for b in self.blocks if b.matches(prefix)]

    def replace_text(self, prefix: str, new_text: str) -> bool:
        """把第一个匹配 prefix 的段落整体替换为 new_text（不含结尾 #）"""
        for i, b in enumerate(self.blocks):
            if b.matches(prefix):
                self.blocks[i] = Block(text=new_text)
                return True
        return False

    def replace_children(self, prefix: str, new_children: List[str],
                         head_override: Optional[str] = None) -> bool:
        """替换某段落的子行，保留（或覆盖）头部。

        - head_override 为 None 时保留原头部（含原缩进）
        - new_children 是新的子行列表（不含缩进，会自动统一加 prefix_indent）
        """
        for i, b in enumerate(self.blocks):
            if b.matches(prefix):
                if head_override is not None:
                    head = head_override
                else:
                    head = b.text.split("\n")[0]
                if new_children:
                    text = "\n".join([head] + new_children)
                else:
                    text = head
                self.blocks[i] = Block(text=text)
                return True
        return False

    def remove(self, prefix: str) -> int:
        """删除所有头部匹配 prefix 的段落（连同相邻的 # 一起清理）"""
        removed = 0
        new_blocks: List[Block] = []
        skip_next_hash = False
        for b in self.blocks:
            if b.matches(prefix):
                removed += 1
                skip_next_hash = True
                continue
            if skip_next_hash and b.text.strip() == "#":
                skip_next_hash = False
                continue
            skip_next_hash = False
            new_blocks.append(b)
        self.blocks = new_blocks
        return removed

    def insert_after(self, prefix: str, new_text: str) -> bool:
        """在匹配 prefix 的段落后插入新段落（自动补 # 分隔）"""
        for i, b in enumerate(self.blocks):
            if b.matches(prefix):
                self.blocks.insert(i + 1, Block(text=new_text))
                self.blocks.insert(i + 2, Block(text="#"))
                return True
        return False

    def insert_before(self, prefix: str, new_text: str) -> bool:
        for i, b in enumerate(self.blocks):
            if b.matches(prefix):
                self.blocks.insert(i, Block(text=new_text))
                self.blocks.insert(i + 1, Block(text="#"))
                return True
        return False

    # ---------- 输出 ----------

    def render(self) -> str:
        """渲染成最终 cfg 文本（CRLF 换行，无结尾 \\x00）"""
        parts: List[str] = []
        for b in self.blocks:
            parts.append(b.text)
        text = "\n".join(parts)
        # 转回 CRLF
        text = text.replace("\r\n", "\n").replace("\n", CRLF)
        return text

    def render_bytes(self) -> bytes:
        return self.render().encode("utf-8")

    def to_push_commands(self) -> List[str]:
        """把 cfg 转成可逐条下发的命令行（去掉 # 和 return）"""
        cmds: List[str] = []
        for line in self.render().split(CRLF):
            s = line.rstrip()
            if not s or s == "#":
                continue
            if s.strip() == "return":
                continue
            cmds.append(s)
        return cmds


# ---------- 辅助工具 ----------

def indent_of(line: str) -> str:
    """返回行首空白"""
    m = re.match(r"^(\s*)", line)
    return m.group(1) if m else ""


def set_first_line_indent_kept(block: Block, new_first: str) -> str:
    """替换段落第一行的内容，但保留原缩进"""
    lines = block.text.split("\n")
    ind = indent_of(lines[0])
    lines[0] = ind + new_first
    return "\n".join(lines)
