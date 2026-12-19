"""自定义控件

为什么不用原生 ttk 控件
=======================
ttk 在 Windows 上受系统主题限制：
    · 无法改变按钮背景色（只改配置不生效）
    · 无法精确控制高度（padding 会被系统接管）
    · 焦点环样式固定

所以按钮、复选框都用 tk.Frame + tk.Label 自绘，换来：
    · 颜色、高度、圆角完全可控
    · 一致的跨平台外观
代价是：
    · 需要自己处理 hover / press / disabled 状态
    · 需要绑键盘事件（Tab 焦点、Enter 触发）

控件清单
========
    PrimaryButton    主按钮（强调色实心）
    SecondaryButton  次要按钮（白底描边）
    StatusLine       状态行（图标 + 文字，三色）
    CheckRow         带说明文字的可选复选框
    FileField        文件选择行（输入框 + 浏览按钮）
    Divider          细分隔线
"""

from __future__ import annotations

import tkinter as tk
from typing import Callable, Optional

from .theme import CTRL_H, HIT, SPACE, Theme


# 按钮

class _BaseButton(tk.Frame):
    """按钮基类：处理 hover / press / disabled / 键盘焦点"""

    def __init__(
        self,
        master,
        theme: Theme,
        text: str,
        command: Optional[Callable[[], None]] = None,
        width: Optional[int] = None,
        height: int = CTRL_H["regular"],
    ):
        super().__init__(master, bd=0, highlightthickness=0)
        self.theme = theme
        self.command = command
        self._enabled = True
        self._hover = False
        self._pressed = False

        # 点击区高度不低于 HIT["default"]（28pt）
        h = max(height, HIT["default"])

        # 字号 13pt 的一行文字约 20px 高，剩余高度用 pady 补齐到目标高度。
        # 不用 pack_propagate(False)：Tk 的 Frame height 会被子控件请求尺寸覆盖，
        # 用 pady 把 Label 撑到位是最稳的做法。
        text_h = 20
        pad_y = max((h - text_h) // 2, 2)

        self.label = tk.Label(
            self,
            text=text,
            font=theme.fonts.body(),
            bd=0,
            padx=SPACE["lg"] if not width else SPACE["md"],
            pady=pad_y,
            cursor="hand2",
        )
        self.label.pack(fill="both", expand=True, padx=2, pady=2)

        if width:
            # 用字符宽度近似（Tk Label 的 width 单位是字符数）
            self.label.configure(width=width)

        # 事件绑定
        for widget in (self, self.label):
            widget.bind("<Enter>", self._on_enter)
            widget.bind("<Leave>", self._on_leave)
            widget.bind("<Button-1>", self._on_press)
            widget.bind("<ButtonRelease-1>", self._on_release)

        # 键盘可达性：Tab 能聚焦，空格/回车能触发
        self.label.configure(takefocus=True)
        self.label.bind("<FocusIn>", self._on_focus_in)
        self.label.bind("<FocusOut>", self._on_focus_out)
        self.label.bind("<Return>", self._on_key)
        self.label.bind("<space>", self._on_key)

        self._render()

# 状态

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        self.label.configure(cursor="hand2" if enabled else "arrow")
        self._render()

    def set_text(self, text: str) -> None:
        self.label.configure(text=text)

    def _on_enter(self, _=None):
        if self._enabled:
            self._hover = True
            self._render()

    def _on_leave(self, _=None):
        self._hover = False
        self._pressed = False
        self._render()

    def _on_press(self, _=None):
        if self._enabled:
            self._pressed = True
            self._render()

    def _on_release(self, _=None):
        was_pressed = self._pressed
        self._pressed = False
        self._render()
        if was_pressed and self._enabled and self.command:
            self.command()

    def _on_key(self, _=None):
        if self._enabled and self.command:
            self.command()
        return "break"

    def _on_focus_in(self, _=None):
        self._render()

    def _on_focus_out(self, _=None):
        self._render()

# 子类实现

    def _render(self) -> None:
        raise NotImplementedError


class PrimaryButton(_BaseButton):
    """主按钮：强调色实心 + 白字

    对比度：#0071EC + #FFFFFF = 4.59:1  [Computed]
    （不用 #007AFF，那个只有 4.02:1，不达标）
    """

    def _render(self) -> None:
        c = self.theme.color
        if not self._enabled:
            bg, fg = c("disabled_bg"), c("disabled_fg")
        elif self._pressed:
            bg, fg = c("accent_fill_pressed"), "#FFFFFF"
        elif self._hover:
            bg, fg = c("accent_fill_hover"), "#FFFFFF"
        else:
            bg, fg = c("accent_fill"), "#FFFFFF"

        # 焦点环：用外层 bg 模拟（Tk Label 没有 outline）
        focus = self.label.focus_get() is self.label
        ring = c("border_focus") if focus else bg
        self.configure(bg=ring, bd=0, highlightthickness=0)
        self.label.configure(bg=bg, fg=fg, activebackground=bg, activeforeground=fg)


class SecondaryButton(_BaseButton):
    """次要按钮：白底 + 细描边"""

    def _render(self) -> None:
        c = self.theme.color
        if not self._enabled:
            bg, fg, bd = c("disabled_bg"), c("disabled_fg"), c("border")
        elif self._pressed:
            bg, fg, bd = c("btn_bg_hover"), c("label"), c("border_focus")
        elif self._hover:
            bg, fg, bd = c("btn_bg_hover"), c("label"), c("border")
        else:
            bg, fg, bd = c("btn_bg"), c("label"), c("btn_border")

        # 外层 bg 当描边色，label 四周留 2px 露出边框
        self.configure(bg=bd, bd=0, highlightthickness=0)
        self.label.configure(bg=bg, fg=fg, activebackground=bg, activeforeground=fg)


# 状态行

class StatusLine(tk.Frame):
    """一行状态提示

    三种状态：
        ok     绿色 ✓   （成功色文字版 #0F7B32，5.39:1）
        warn   橙色 !   （#9A5B00，5.43:1）
        error  红色 ✕   （#D32F2F，4.98:1）
        info   灰色 ·   （次要文字色）
        busy   蓝色 ○   （运行中）

    注意：**不只靠颜色传达状态**，每行都有符号，符合
    references/hig/color.md › "Avoid relying solely on color"
    """

    ICONS = {
        "ok": "✓",
        "warn": "!",
        "error": "✕",
        "info": "·",
        "busy": "◌",
    }

    def __init__(self, master, theme: Theme, text: str = "", state: str = "info"):
        super().__init__(master, bg=theme.color("content"), bd=0, highlightthickness=0)
        self.theme = theme

        self.icon = tk.Label(
            self, text=self.ICONS.get(state, "·"),
            font=theme.fonts.body_bold(), anchor="w",
            bg=theme.color("content"),
        )
        self.icon.pack(side="left", anchor="n", padx=(0, SPACE["sm"]))

        self.text = tk.Label(
            self, text=text, font=theme.fonts.body(),
            anchor="w", justify="left",
            bg=theme.color("content"),
        )
        self.text.pack(side="left", fill="x", expand=True, anchor="w")

        self.set(text, state)

    def set(self, text: str, state: str = "info") -> None:
        c = self.theme.color
        color_map = {
            "ok": c("success_text"),
            "warn": c("warning_text"),
            "error": c("danger_text"),
            "info": c("label2"),
            "busy": c("accent_text"),
        }
        fg = color_map.get(state, c("label2"))
        self.icon.configure(text=self.ICONS.get(state, "·"), fg=fg)
        self.text.configure(text=text, fg=fg if state != "busy" else c("label"))

    def set_bg(self, bg: str) -> None:
        self.configure(bg=bg)
        self.icon.configure(bg=bg)
        self.text.configure(bg=bg)


# 带说明的复选框

class CheckRow(tk.Frame):
    """可选功能复选框：标题 + 说明文字

    设计依据
    --------
    · 点击区 ≥ 28pt（HIT["default"]）
    · **整行可点**：点标题、点说明、点方框都能切换（比只有小方框好点得多）
    · 说明文字用 footnote（10pt）+ 次要色，形成明确的视觉从属关系
    · 默认不勾选（可选项不该默认打开）
    """

    def __init__(
        self,
        master,
        theme: Theme,
        title: str,
        desc: str = "",
        command: Optional[Callable[[bool], None]] = None,
        checked: bool = False,
    ):
        super().__init__(master, bg=theme.color("content"), bd=0, highlightthickness=0)
        self.theme = theme
        self.command = command
        self.var = tk.BooleanVar(value=checked)
        self._enabled = True

        inner = tk.Frame(self, bg=theme.color("content"))
        inner.pack(fill="x", anchor="w")

        self.box = tk.Label(
            inner, text="", width=2, height=1,
            font=theme.fonts.body(),
            bd=0, relief="flat",
            cursor="hand2",
        )
        self.box.pack(side="left", anchor="n", pady=2)

        textbox = tk.Frame(inner, bg=theme.color("content"))
        textbox.pack(side="left", fill="x", expand=True, padx=(SPACE["sm"], 0))

        self.title = tk.Label(
            textbox, text=title, font=theme.fonts.body(),
            anchor="w", bg=theme.color("content"), cursor="hand2",
        )
        self.title.pack(anchor="w")

        self.desc = None
        if desc:
            self.desc = tk.Label(
                textbox, text=desc, font=theme.fonts.footnote(),
                anchor="w", justify="left",
                bg=theme.color("content"), fg=theme.color("label3"),
                wraplength=560,
            )
            self.desc.pack(anchor="w", pady=(2, 0))

        # 整行可点
        for w in (inner, self.box, textbox, self.title):
            w.bind("<Button-1>", self._toggle)
        if self.desc:
            self.desc.bind("<Button-1>", self._toggle)

        self._render()

    def get(self) -> bool:
        return bool(self.var.get())

    def set(self, value: bool) -> None:
        self.var.set(value)
        self._render()

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        cursor = "hand2" if enabled else "arrow"
        self.title.configure(cursor=cursor)
        self.box.configure(cursor=cursor)
        self._render()

    def _toggle(self, _=None):
        if not self._enabled:
            return
        self.var.set(not self.var.get())
        self._render()
        if self.command:
            self.command(self.var.get())

    def _render(self) -> None:
        c = self.theme.color
        checked = self.var.get()
        if not self._enabled:
            fg, box_fg = c("disabled_fg"), c("disabled_fg")
        elif checked:
            fg, box_fg = c("accent_text"), c("accent_fill")
        else:
            fg, box_fg = c("label"), c("label3")

        # 用 ☑ / ☐ 字符画方框（Tk 没有原生圆角复选框）
        self.box.configure(text="☑" if checked else "☐", fg=box_fg)
        self.title.configure(fg=c("label") if self._enabled else c("disabled_fg"))
        if self.desc:
            self.desc.configure(fg=c("label3") if self._enabled else c("disabled_fg"))


# 文件选择行

class FileField(tk.Frame):
    """输入框 + 浏览按钮

    路径用等宽字体显示（便于辨认反斜杠与正斜杠），过长时自动截断中间。
    """

    def __init__(
        self,
        master,
        theme: Theme,
        placeholder: str = "尚未选择文件",
        on_browse: Optional[Callable[[], None]] = None,
        on_change: Optional[Callable[[str], None]] = None,
    ):
        super().__init__(master, bg=theme.color("content"), bd=0, highlightthickness=0)
        self.theme = theme
        self.on_browse = on_browse
        self.on_change = on_change
        self._value = ""

        row = tk.Frame(self, bg=theme.color("content"))
        row.pack(fill="x")

        # 输入框（用 Entry 让用户可以手输/粘贴路径）
        box = tk.Frame(row, bg=theme.color("border"), bd=0)
        box.pack(side="left", fill="x", expand=True)
        inner = tk.Frame(box, bg=theme.color("field"))
        inner.pack(fill="both", expand=True, padx=1, pady=1)

        self.entry = tk.Entry(
            inner,
            font=theme.fonts.mono_body(),
            bd=0, relief="flat",
            bg=theme.color("field"),
            fg=theme.color("label"),
            insertbackground=theme.color("accent"),
            highlightthickness=0,
        )
        self.entry.pack(fill="both", expand=True, padx=SPACE["sm"],
                        pady=max((HIT["default"] - 20) // 2, 3))
        self.entry.bind("<KeyRelease>", self._on_key)
        self.entry.bind("<FocusIn>", self._on_focus_in)
        self.entry.bind("<FocusOut>", self._on_focus_out)

        self.browse_btn = SecondaryButton(
            row, theme, "浏览…", command=self._browse, height=HIT["default"])
        self.browse_btn.pack(side="left", padx=(SPACE["sm"], 0))

        self._box = box
        self._placeholder = placeholder
        # 关键：用独立标志位记录「当前显示的是不是占位文字」。
        # 不能靠 entry.get() == placeholder 判断 —— 如果 placeholder 本身
        # 就是一个合法的默认路径（如拓扑输出路径），用户填入同一路径时
        # 会被误判成"未填"，导致 get() 返回空串。
        self._showing_placeholder = False
        self._show_placeholder()

# 值

    def get(self) -> str:
        if self._showing_placeholder:
            return ""
        return self.entry.get().strip()

    def set(self, path: str) -> None:
        self.entry.delete(0, "end")
        if path:
            self.entry.insert(0, path)
            self.entry.configure(fg=self.theme.color("label"))
            self._showing_placeholder = False
        else:
            self._show_placeholder()

    def _show_placeholder(self) -> None:
        self.entry.delete(0, "end")
        self.entry.insert(0, self._placeholder)
        self.entry.configure(fg=self.theme.color("placeholder"))
        self._showing_placeholder = True

# 事件

    def _on_key(self, _=None):
        # 用户开始打字就不再是占位文字
        if self._showing_placeholder and self.entry.get() != self._placeholder:
            self._showing_placeholder = False
            self.entry.configure(fg=self.theme.color("label"))
        if self.on_change:
            self.on_change(self.get())

    def _on_focus_in(self, _=None):
        self._box.configure(bg=self.theme.color("border_focus"))

    def _on_focus_out(self, _=None):
        self._box.configure(bg=self.theme.color("border"))
        if not self._showing_placeholder and not self.entry.get().strip():
            self._show_placeholder()

    def _browse(self):
        if self.on_browse:
            self.on_browse()


# 分隔线

class Divider(tk.Frame):
    """1px 细分隔线（HIG 推荐用细线分组，而不是卡片框）"""

    def __init__(self, master, theme: Theme):
        super().__init__(master, height=1, bg=theme.color("separator"), bd=0)
        self.pack_propagate(False)


# 区块标题

class SectionHeader(tk.Frame):
    """区块标题 + 可选副标题

    高度控制：标题用 title3（15pt，行高约 22），副标题用 subheadline（11pt）。
    两者间距 2px，整体约 46px —— 之前用 height=1 的 Label 会撑到 85px。
    """

    def __init__(self, master, theme: Theme, title: str, subtitle: str = ""):
        super().__init__(master, bg=theme.color("content"), bd=0)
        self.title = tk.Label(
            self, text=title, font=theme.fonts.title3(),
            anchor="w", justify="left",
            bg=theme.color("content"), fg=theme.color("label"),
            bd=0, pady=0,
        )
        self.title.pack(anchor="w")

        self.subtitle = None
        if subtitle:
            self.subtitle = tk.Label(
                self, text=subtitle, font=theme.fonts.subheadline(),
                anchor="w", justify="left",
                bg=theme.color("content"), fg=theme.color("label3"),
                bd=0, pady=0,
            )
            self.subtitle.pack(anchor="w", pady=(1, 0))

    def set_bg(self, bg: str) -> None:
        self.configure(bg=bg)
        self.title.configure(bg=bg)
        if self.subtitle:
            self.subtitle.configure(bg=bg)
