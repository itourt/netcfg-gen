"""设计 Token：所有视觉规范的唯一来源

设计依据
========
参照 Apple Human Interface Guidelines 的 **macOS 桌面端**规范
（不是 iOS；两者字号和点击区差很多）。

数值来源标注规则（沿用 apple-design-skill 的诚实标注法）：
    [Apple]      Apple HIG 官方页面明文规定
    [Computed]   由 Apple 值计算得出（如对比度修正）
    [Suggested]  社区实践建议，Apple 未规定（论文中须如此标注）

关键参考：
    references/hig/typography.md › macOS built-in text styles   → 字号表
    references/hig/accessibility.md › Mobility                  → 点击区 28pt
    references/tokens.md › Color                                → 颜色与其对比度
    D:\\AI_skill\\apple-design-skill                            → 本地副本

本模块不含任何业务逻辑，只定义"长什么样"。
"""

from __future__ import annotations

import sys
from typing import Dict, Tuple

# tkinter 按需导入：这样不装 tkinter 的环境也能 import 本模块来读 token
# （测试和文档生成需要在无 GUI 环境下拿到颜色/字号定义）
try:
    import tkinter as tk
    from tkinter import font as tkfont
    TK_AVAILABLE = True
except ImportError:            # pragma: no cover
    tk = None                  # type: ignore[assignment]
    tkfont = None              # type: ignore[assignment]
    TK_AVAILABLE = False


# 字体

# : 字体选择顺序（第一个系统里有的就用）。
# : SF Pro 是 macOS 系统字体，Windows 上不存在；
# : Segoe UI 是 Windows 原生的最接近替代（同为无衬线、字距收紧、几何感强）。
# : 注意：Tk 遇到不存在的字体族不会回退，会直接丢掉字号，
# : 所以必须先探测再使用。
LATIN_FONT_CANDIDATES = (
    "SF Pro Text",          # macOS
    "SF Pro",
    "Segoe UI Variable Text",
    "Segoe UI",             # Windows 10/11
    "Helvetica Neue",
    "Arial",
)

# : 中文字体候选（西文缺字时由 Tk 自动回退，但显式指定更稳）
CJK_FONT_CANDIDATES = (
    "PingFang SC",          # macOS
    "Microsoft YaHei UI",   # Windows
    "Microsoft YaHei",
    "Noto Sans SC",
    "SimHei",
)

# : 等宽字体（显示路径、文件名、日志）
MONO_FONT_CANDIDATES = (
    "SF Mono",
    "Consolas",
    "Cascadia Mono",
    "Courier New",
)


def _pick_font(candidates: Tuple[str, ...], available: set, fallback: str) -> str:
    """从候选里挑第一个系统已安装的"""
    for name in candidates:
        if name.lower() in available:
            return name
    return fallback


class Fonts:
    """字号表 + 实际字体族探测

    字号依据：references/hig/typography.md › macOS built-in text styles  [Apple]
    macOS 正文是 13pt（iOS 是 17pt），最小 10pt。
    Tk 的字号单位默认是 point，与 HIG 的 pt 一致，无需换算。
    """

    def __init__(self, root=None):
        if not TK_AVAILABLE:
            # 无 tkinter 时用兜底名，仅用于生成文档
            self.latin = LATIN_FONT_CANDIDATES[0]
            self.cjk = CJK_FONT_CANDIDATES[0]
            self.mono = MONO_FONT_CANDIDATES[0]
            return
        available = {f.lower() for f in tkfont.families(root)}
        self.latin = _pick_font(LATIN_FONT_CANDIDATES, available, "TkDefaultFont")
        self.cjk = _pick_font(CJK_FONT_CANDIDATES, available, self.latin)
        self.mono = _pick_font(MONO_FONT_CANDIDATES, available, "TkFixedFont")

# 文字样式：返回 (family, size, weight)

    def title1(self) -> Tuple[str, int, str]:
        """22pt / 行高26 — 窗口主标题  [Apple]"""
        return (self.latin, 22, "normal")

    def title2(self) -> Tuple[str, int, str]:
        """17pt / 行高22  [Apple]"""
        return (self.latin, 17, "normal")

    def title3(self) -> Tuple[str, int, str]:
        """15pt / 行高20 — 区块标题  [Apple]"""
        return (self.latin, 15, "normal")

    def headline(self) -> Tuple[str, int, str]:
        """13pt Bold — 分组标题  [Apple]"""
        return (self.latin, 13, "bold")

    def body(self) -> Tuple[str, int, str]:
        """13pt — 正文（macOS 默认字号）  [Apple]"""
        return (self.latin, 13, "normal")

    def body_bold(self) -> Tuple[str, int, str]:
        return (self.latin, 13, "bold")

    def callout(self) -> Tuple[str, int, str]:
        """12pt  [Apple]"""
        return (self.latin, 12, "normal")

    def subheadline(self) -> Tuple[str, int, str]:
        """11pt  [Apple]"""
        return (self.latin, 11, "normal")

    def footnote(self) -> Tuple[str, int, str]:
        """10pt（最小字号）  [Apple]"""
        return (self.latin, 10, "normal")

    def mono_body(self) -> Tuple[str, int, str]:
        """等宽 11pt — 路径/文件名/日志"""
        return (self.mono, 11, "normal")


# 间距 [Suggested] Apple 未规定间距标尺
# : 来源：references/tokens.md › Spacing, radii, and motion
# : 原文："Spacing scale: 4, 8, 12, 16, 20, 24, 32 px — Skill suggestion.
# : Apple gives no spacing scale."
# : 论文引用时须写「社区实践」，不可写成「Apple 规定」。
SPACE = {
    "xs": 4,      # 紧密相关元素
    "sm": 8,      # 按钮组、字段之间
    "md": 12,     # 功能区块之间（下沿）
    "lg": 16,     # 功能区块之间
    "xl": 20,     # 页面 section、窗口内边距
    "2xl": 24,    # 大区块
}


# 控件尺寸
# : 点击区。来源：references/hig/accessibility.md › Mobility [Apple]
# : macOS: 28×28 pt 默认，20×20 pt 最小
# : （iOS 是 44×44，不要照搬——那是给手指的，我们是鼠标）
HIT = {
    "default": 28,
    "min": 20,
}

# : 控件高度
CTRL_H = {
    "small": 20,      # [Apple] macOS Small
    "regular": 28,    # [Apple] macOS Regular（我们默认用这个）
    "large": 36,      # [Apple] macOS Large
}

# : 窗口 [Suggested] 工具类桌面应用常见尺寸
WINDOW = {
    "width": 820,
    "height": 880,      # 内容约 700 + 工具栏 48 + 底部 60 + 自动下发选项 56
    "min_width": 700,
    "min_height": 600,
    "toolbar_height": 48,   # [Suggested] macOS 工具栏高度
}

# : 圆角 [Suggested]
RADIUS = {
    "sm": 4,
    "md": 6,
}


# 颜色
# : 浅色主题
# :
# : 数值来源与对比度（实测 WCAG）：
# : accent_fill #0071EC + 白字 = 4.59:1 [Computed]
# : （系统蓝 #007AFF + 白字只有 4.02:1，不达标，所以按钮背景不能直接用 #007AFF）
# : accent_text #0062CE + 白底 = 5.77:1 [Computed]
# : （#007AFF 在白底上只有 4.02:1，蓝字要用深一档）
# : success_text #0F7B32 + 白底 = 5.39:1 [Computed]
# : （系统绿 #34C759 只有 2.22:1，只能用于图标填充，不能用于文字）
# : warning_text #9A5B00 + 白底 = 5.43:1 [Computed]
# : （系统橙 #FF9500 只有 2.20:1）
# : danger_text #D32F2F + 白底 = 4.98:1 [Computed]
# : （系统红 #FF3B30 只有 3.55:1）
LIGHT: Dict[str, str] = {
# 背景
    "window":     "#ECECEC",   # 窗口底色（工具栏/页脚）
    "content":    "#FFFFFF",   # 内容区
    "grouped":    "#F5F5F7",   # 分组块背景
    "field":      "#FFFFFF",   # 输入框背景

# 文字 ---- [Not verifiable] Apple 语义名，值为社区通行值
    "label":      "#000000",   # 主文字      21.00:1
    "label2":     "#3C3C43",   # 次要文字    10.94:1
    "label3":     "#6E6E73",   # 三级文字     5.07:1  [Computed] 原 #8E8E93 只有 3.26:1
    "placeholder": "#8A8A8E",  # 占位文字（不承载信息，可低于 4.5）

# 强调色
    "accent":      "#007AFF",  # 边框/图标/焦点环，不用于正文  [Suggested]
    "accent_fill": "#0071EC",  # 主按钮背景（白字 4.59:1）      [Computed]
    "accent_fill_hover":   "#0062D6",
    "accent_fill_pressed": "#0059CC",
    "accent_text": "#0062CE",  # 白底上的蓝字（5.77:1）         [Computed]
    "accent_soft": "#E8F1FD",  # 强调色淡背景

# 状态色：填充用原值，文字用达标版
    "success":       "#34C759",  # 图标/圆点填充
    "success_text":  "#0F7B32",  # 文字（5.39:1）  [Computed]
    "success_soft":  "#E7F6EC",

    "warning":       "#FF9500",
    "warning_text":  "#9A5B00",  # 文字（5.43:1）  [Computed]
    "warning_soft":  "#FFF4E5",

    "danger":        "#FF3B30",
    "danger_text":   "#D32F2F",  # 文字（4.98:1）  [Computed]
    "danger_soft":   "#FDECEA",

# 线条
    "separator":  "#D1D1D6",   # 分隔线
    "border":     "#C6C6C8",   # 输入框描边
    "border_focus": "#007AFF", # 焦点描边

# 控件
    "btn_bg":      "#FFFFFF",  # 次要按钮背景
    "btn_bg_hover": "#F2F2F7",
    "btn_border":  "#C6C6C8",
    "disabled_bg": "#E5E5EA",
    "disabled_fg": "#AEAEB2",
}

# : 深色主题
# :
# : 实测对比度（在 #1E1E1E 上）：
# : #FFFFFF = 16.67:1 #0A84FF = 4.57:1
# : #30D158 = 8.25:1 #FF453A = 4.89:1
DARK: Dict[str, str] = {
    "window":     "#1E1E1E",
    "content":    "#2A2A2A",
    "grouped":    "#242424",
    "field":      "#1C1C1E",

    "label":      "#FFFFFF",
    "label2":     "#EBEBF5",
    "label3":     "#98989D",
    "placeholder": "#7A7A80",

    "accent":      "#0A84FF",
    "accent_fill": "#0974DF",
    "accent_fill_hover":   "#0A84FF",
    "accent_fill_pressed": "#3F9EFF",
    "accent_text": "#3F9EFF",
    "accent_soft": "#1B3A5C",

    "success":       "#30D158",
    "success_text":  "#30D158",
    "success_soft":  "#1B3A24",

    "warning":       "#FF9F0A",
    "warning_text":  "#FFB340",
    "warning_soft":  "#3D2E12",

    "danger":        "#FF453A",
    "danger_text":   "#FF6961",
    "danger_soft":   "#3D1B19",

    "separator":  "#3A3A3C",
    "border":     "#48484A",
    "border_focus": "#0A84FF",

    "btn_bg":      "#3A3A3C",
    "btn_bg_hover": "#48484A",
    "btn_border":  "#48484A",
    "disabled_bg": "#2C2C2E",
    "disabled_fg": "#6C6C70",
}


# 主题对象

class Theme:
    """一个主题实例（浅色或深色）"""

    def __init__(self, root=None, mode: str = "light"):
        self.mode = mode if mode in ("light", "dark") else "light"
        self.fonts = Fonts(root)
        self.c: Dict[str, str] = LIGHT if self.mode == "light" else DARK

    def color(self, key: str) -> str:
        """取颜色，未知 key 返回洋红以便立刻发现"""
        return self.c.get(key, "#FF00FF")

    def apply_to_root(self, root) -> None:
        """设置根窗口背景"""
        root.configure(bg=self.color("window"))


# 系统深色模式探测

def detect_system_dark() -> bool:
    """探测系统是否处于深色模式

    优先用 darkdetect（若已安装），否则用 Windows 注册表。
    Windows 注册表路径：
        HKEY_CURRENT_USER\\Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize
        AppsUseLightTheme = 0 表示深色
    """
    try:
        import darkdetect  # type: ignore
        return bool(darkdetect.isDark())
    except Exception:
        pass

    if sys.platform == "win32":
        try:
            import winreg
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            )
            try:
                value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                return value == 0
            finally:
                winreg.CloseKey(key)
        except OSError:
            pass

    return False


# 对比度计算（供测试与调试用）

def _relative_luminance(hex_color: str) -> float:
    """WCAG 相对亮度"""
    h = hex_color.lstrip("#")
    if len(h) != 6:
        raise ValueError(f"颜色格式不对：{hex_color}")
    channels = [int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]

    def linear(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (linear(c) for c in channels)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(fg: str, bg: str) -> float:
    """WCAG 对比度：1.0 ~ 21.0

    要求（references/hig/accessibility.md › Vision）：
        · 17pt 及以下文字 ≥ 4.5:1
        · 18pt 以上或粗体   ≥ 3:1
    """
    l1 = _relative_luminance(fg)
    l2 = _relative_luminance(bg)
    if l1 < l2:
        l1, l2 = l2, l1
    return (l1 + 0.05) / (l2 + 0.05)
