"""主窗口

界面结构
========
按 Apple HIG 的「Visual hierarchy」原则：
    · 重要内容放上方/左侧
    · 用对齐和留白表达层级
    · 用细线分组，不套卡片框（HIG 明确反对「卡套卡」）
    · 渐进披露：可选项默认收起在下方，视觉上明确从属于主流程

    ┌────────────────────────────────────────────────┐
    │ 网络配置生成器                                  │  工具栏 52px
    ├────────────────────────────────────────────────┤
    │  Excel 文件                                     │
    │  [路径输入框                    ] [浏览…]        │
    │  [用模板新建]  [打开查看]                        │
    │  ──────────────────────────────────────────     │
    │  配置生成                                       │
    │  ①状态行：校验结果                [校验]        │
    │  ②状态行：生成结果           [打开文件夹]        │
    │  ──────────────────────────────────────────     │
    │  附加功能（可选）                                │
    │  ☐ 生成拓扑图（.topo）                          │
    │     说明文字…                                   │
    │                      [ 开始执行 ]               │
    └────────────────────────────────────────────────┘

独立性
======
本模块只 import gui.* 和 gui.workers（后者只调 core 公开函数）。
不含任何业务判断。
"""

from __future__ import annotations

import os
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox

# 允许直接运行 gui/app.py
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from gui import app_dir, resource_root  # noqa: E402
from gui.theme import SPACE, WINDOW, Theme, detect_system_dark  # noqa: E402
from gui.widgets import (  # noqa: E402
    CheckRow, Divider, FileField, PrimaryButton, SecondaryButton,
    SectionHeader, StatusLine,
)
from gui.workers import (  # noqa: E402
    TaskRunner, task_generate, task_retry_push, task_validate, task_verify,
    task_verify_retry,
)


ROOT = app_dir()


class App(tk.Tk):
    """主窗口"""


    def _set_window_icon(self):
        """窗口/任务栏图标（打包后 icon.ico 随 exe 同级；源码运行在 gui/ 下）"""
        import sys
        try:
            base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
            ico = base / "icon.ico"
            if not ico.exists():
                ico = base / "gui" / "icon.ico"
            if not ico.exists():
                ico = Path(__file__).resolve().parent / "icon.ico"
            if ico.exists():
                self.iconbitmap(str(ico))
        except Exception:
            pass

    def __init__(self):
        super().__init__()

# 主题
        mode = "dark" if detect_system_dark() else "light"
        self.theme = Theme(self, mode)
        self.theme.apply_to_root(self)

# 窗口
        self.title("网络配置生成器")
        self._set_window_icon()
        self.geometry(f"{WINDOW['width']}x{WINDOW['height']}")
        self.minsize(WINDOW["min_width"], WINDOW["min_height"])

# 状态
        self.runner = TaskRunner(self)
        self._last_finish_ts = 0.0        # 上次任务完成的时间戳
        self._closing = False             # 关闭确认框防重入
        self.excel_path: str = ""
        self.last_out_dir: str = ""
        self.last_topo: str = ""
        self._busy = False
        self._failed_devices: list = []          # 上次下发失败的设备（重试用）
        self._last_out_dir = ""

        self._build_ui()
        self._bind_keys()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # 构建界面

    def _build_ui(self) -> None:
        c = self.theme.color

# 工具栏
        toolbar = tk.Frame(self, bg=c("window"), height=WINDOW["toolbar_height"])
        toolbar.pack(fill="x")
        toolbar.pack_propagate(False)

        tk.Label(
            toolbar, text="网络配置生成器",
            font=self.theme.fonts.title3(),
            bg=c("window"), fg=c("label"),
            takefocus=0, bd=0, highlightthickness=0,
        ).pack(side="left", padx=SPACE["xl"])

        # 主题标签已移除：
        # · 用户不需要知道当前是深色还是浅色（界面本身就能看出来）
        # · 放在工具栏里反而容易误认成可点击的按钮
        # 如将来需要手动切换主题，改为菜单项 "视图 -> 外观"，而不是放个文字标签。

        Divider(self, self.theme).pack(fill="x")

# 底部操作区（先在窗口级占位，保证永远可见）
        # 顺序很重要：先 pack 到底部，再 pack content，
        # 这样窗口缩小时只会压缩 content，不会挤掉底部按钮。
        self.bottom = tk.Frame(self, bg=c("content"))
        self.bottom.pack(side="bottom", fill="x")

        Divider(self, self.theme).pack(side="bottom", fill="x")

# 内容区（带滚动）
        # 窗口缩小时内容可滚动，不会把东西挤没
        self.content = tk.Frame(self, bg=c("content"))
        self.content.pack(side="top", fill="both", expand=True)

        self._canvas = tk.Canvas(
            self.content, bg=c("content"), bd=0, highlightthickness=0)
        self._vbar = tk.Scrollbar(
            self.content, orient="vertical", command=self._canvas.yview,
            width=10, bd=0, relief="flat",
            troughcolor=c("content"), bg=c("separator"),
            activebackground=c("label3"), highlightthickness=0,
        )
        self._canvas.configure(yscrollcommand=self._vbar.set)
        self._canvas.pack(side="left", fill="both", expand=True)

        # 真正放内容的 frame
        self._scroll_frame = tk.Frame(self._canvas, bg=c("content"))
        self._scroll_window = self._canvas.create_window(
            (0, 0), window=self._scroll_frame, anchor="nw")

        def _on_frame_config(_=None):
            self._canvas.configure(scrollregion=self._canvas.bbox("all"))
            self._sync_scrollbar()

        def _on_canvas_config(event):
            self._canvas.itemconfigure(self._scroll_window, width=event.width)

        self._scroll_frame.bind("<Configure>", _on_frame_config)
        self._canvas.bind("<Configure>", _on_canvas_config)
        self._canvas.bind_all("<MouseWheel>", self._on_wheel)

        pad = SPACE["xl"]
        body = tk.Frame(self._scroll_frame, bg=c("content"))
        body.pack(side="top", fill="both", expand=True, padx=pad, pady=(pad, pad))

# ① Excel 文件
        SectionHeader(body, self.theme, "Excel 文件",
                      "选择填好的配置表，或先用模板新建一份").pack(anchor="w")

        self.file_field = FileField(
            body,
            self.theme,
            placeholder="尚未选择 Excel 文件",
            on_browse=self._browse_excel,
            on_change=self._on_path_change,
        )
        self.file_field.pack(fill="x", pady=(SPACE["md"], 0))

        file_actions = tk.Frame(body, bg=c("content"))
        file_actions.pack(fill="x", pady=(SPACE["md"], 0))

        self.btn_template = SecondaryButton(
            file_actions, self.theme, "用模板新建", command=self._create_template)
        self.btn_template.pack(side="left")

        self.btn_open_excel = SecondaryButton(
            file_actions, self.theme, "打开查看", command=self._open_excel)
        self.btn_open_excel.pack(side="left", padx=(SPACE["sm"], 0))
        self.btn_open_excel.set_enabled(False)

        Divider(body, self.theme).pack(fill="x", pady=SPACE["xl"])

# ② 配置生成
        SectionHeader(body, self.theme, "配置生成",
                      "生成可直接导入 eNSP 的 .cfg 和串口下发用的 .txt").pack(anchor="w")

        # 校验行
        validate_row = tk.Frame(body, bg=c("content"))
        validate_row.pack(fill="x", pady=(SPACE["lg"], 0))

        self.status_validate = StatusLine(
            validate_row, self.theme, "尚未校验", "info")
        self.status_validate.pack(side="left", fill="x", expand=True)

        self.btn_validate = SecondaryButton(
            validate_row, self.theme, "校验", command=self._do_validate)
        self.btn_validate.pack(side="right")

        # 生成行
        gen_row = tk.Frame(body, bg=c("content"))
        gen_row.pack(fill="x", pady=(SPACE["md"], 0))

        self.status_generate = StatusLine(
            gen_row, self.theme, "尚未生成", "info")
        self.status_generate.pack(side="left", fill="x", expand=True)

        self.btn_open_out = SecondaryButton(
            gen_row, self.theme, "打开文件夹", command=self._open_output)
        self.btn_open_out.pack(side="right")
        self.btn_open_out.set_enabled(False)

        # 错误详情
        self.detail_text = tk.Text(
            body, height=4, font=self.theme.fonts.subheadline(),
            bg=c("grouped"), fg=c("danger_text"),
            bd=0, relief="flat", wrap="word",
            padx=SPACE["sm"], pady=SPACE["sm"],
        )
        self.detail_text.bind("<Key>", lambda e: "break")   # 只读
        # 未出错时不显示

        # 重试按钮—— 只在「下发失败」时显示
        # 只对失败的设备重试（不动已成功的设备）
        self.retry_row = tk.Frame(body, bg=c("content"))
        self.btn_retry = SecondaryButton(
            self.retry_row, self.theme, "重试失败设备",
            command=self._do_retry)
        self.btn_retry.pack(side="right")
        # 初始不显示

# 设备实时状态面板
        # 用户要求：「使用自动下发时，应该能看到各个设备实时的情况」
        # 平时不显示；下发开始 -> 显示（每台设备一行：设备名 + 阶段）
        self.stage_panel = tk.Frame(body, bg=c("grouped"))
        self.stage_title = tk.Label(
            self.stage_panel, text="设备下发状态",
            font=self.theme.fonts.subheadline(),
            bg=c("grouped"), fg=c("label"), anchor="w")
        self.stage_title.pack(fill="x", padx=SPACE["sm"], pady=(4, 2))
        self.stage_rows = tk.Frame(self.stage_panel, bg=c("grouped"))
        self.stage_rows.pack(fill="x", padx=SPACE["sm"], pady=(0, 4))
        # 每台设备一行：{设备名: (Label, 状态文本)}
        self._stage_labels: dict = {}

        Divider(body, self.theme).pack(fill="x", pady=SPACE["xl"])

# ②.5 配置验证（M7，接入 GUI）
        SectionHeader(body, self.theme, "配置验证",
                      "配置下发后，按验证清单去设备上核对（只读，不改配置）").pack(anchor="w")

        # 来源选择：自动建议（从 Excel 配置推）或 Excel 手填的验证清单
        self.chk_verify_auto = CheckRow(
            body, self.theme,
            title="自动生成验证清单",
            desc="不填「验证清单」Sheet 也能跑：程序按配置推 VRRP / NAT / "
                 "安全策略 / 路由 / 终端网关，推不出来的项需手工在 Excel 里补",
        )
        self.chk_verify_auto.set(True)      # 默认用自动建议（省事）
        self.chk_verify_auto.pack(fill="x", pady=(SPACE["lg"], 0))

        verify_row = tk.Frame(body, bg=c("content"))
        verify_row.pack(fill="x", pady=(SPACE["md"], 0))

        self.status_verify = StatusLine(
            verify_row, self.theme, "尚未验证", "info")
        self.status_verify.pack(side="left", fill="x", expand=True)

        self.btn_open_verify = SecondaryButton(
            verify_row, self.theme, "打开报告", command=self._open_verify_report)
        self.btn_open_verify.pack(side="right")
        self.btn_open_verify.set_enabled(False)

        self.btn_verify = SecondaryButton(
            verify_row, self.theme, "验证", command=self._do_verify)
        self.btn_verify.pack(side="right", padx=(0, SPACE["sm"]))

        # 重试失败项：只重跑上一次失败的验证项
        self.verify_retry_row = tk.Frame(body, bg=c("content"))
        self.btn_verify_retry = SecondaryButton(
            self.verify_retry_row, self.theme, "重试失败项",
            command=self._do_verify_retry)
        self.btn_verify_retry.pack(side="right")
        # 初始不显示；有失败项时才出现

        # 逐项结果面板（跑完一次填充）
        self.verify_panel = tk.Frame(body, bg=c("grouped"))
        self.verify_rows = tk.Frame(self.verify_panel, bg=c("grouped"))
        self.verify_rows.pack(fill="x", padx=SPACE["sm"], pady=(4, 4))
        self._verify_labels: dict = {}
        self._verify_last = None          # 上次验证的 VerifyTaskResult（重试用）

        Divider(body, self.theme).pack(fill="x", pady=SPACE["xl"])

# ③ 附加功能（可选）
        SectionHeader(body, self.theme, "附加功能（可选）",
                      "不使用这些功能也完全可以正常生成配置").pack(anchor="w")

        self.chk_topo = CheckRow(
            body, self.theme,
            title="同时生成拓扑图（.topo）",
            desc="如果你已经有了拓扑文件，不需要用这个功能。"
                 "只生成配置文件也完全可以正常使用。",
            command=self._on_topo_toggle,
        )
        self.chk_topo.pack(fill="x", pady=(SPACE["lg"], 0))

        # -- 使用已有拓扑--
        # 用户已有 .topo：导入后用这个拓扑来校验下发（设备名/串口号）
        self.chk_existing_topo = CheckRow(
            body, self.theme,
            title="使用已有的拓扑文件（.topo）",
            desc="已手工做好拓扑时勾选，选择 .topo 文件；自动下发会对照它检查设备",
            command=self._on_existing_topo_toggle,
        )
        self.chk_existing_topo.pack(fill="x", pady=(SPACE["md"], 0))

        self.existing_topo_frame = tk.Frame(body, bg=c("content"))
        self.existing_topo_field = FileField(
            self.existing_topo_frame,
            self.theme,
            placeholder=r"D://你的拓扑.topo",
            on_browse=self._browse_existing_topo,
            on_change=lambda _p: self._refresh_push_enabled(),
        )
        self.existing_topo_field.pack(fill="x")

        # -- 自动下发（M5，新增）--
        # 勾上 = 生成完自动通过串口把配置发到已启动的 eNSP 设备
        # 必须先有拓扑（自动生成 or 已有拓扑导入）才能勾选
        self.chk_push = CheckRow(
            body, self.theme,
            title="生成后自动下发到 eNSP 设备",
            desc="生成后自动通过串口下发到已启动的 eNSP 设备并保存"
                 "（需先在 eNSP 启动全部设备，Excel 已填串口号；"
                 "且必须先生成或导入拓扑）",
        )
        self.chk_push.pack(fill="x", pady=(SPACE["md"], 0))

        # 拓扑输出路径（勾选后才显示）
        self.topo_path_frame = tk.Frame(body, bg=c("content"))
        self.topo_field = FileField(
            self.topo_path_frame,
            self.theme,
            placeholder=str(ROOT / "output" / "topo" / "网络拓扑" / "网络拓扑.topo"),
            on_browse=self._browse_topo_out,
        )
        self.topo_field.pack(fill="x")
        self.topo_field.set(str(ROOT / "output" / "topo" / "网络拓扑" / "网络拓扑.topo"))
        # 初始不显示

        # 没有拓扑来源时，自动下发不可选
        self.chk_push.set_enabled(False)


        inner_bottom = tk.Frame(self.bottom, bg=c("content"))
        inner_bottom.pack(fill="x", padx=SPACE["xl"], pady=SPACE["md"])

        self.btn_run = PrimaryButton(
            inner_bottom, self.theme, "开始执行", command=self._do_run, width=14)
        self.btn_run.pack(side="right")

        self.status_hint = tk.Label(
            inner_bottom, text="",
            font=self.theme.fonts.footnote(),
            bg=c("content"), fg=c("label3"), anchor="w",
        )
        self.status_hint.pack(side="left", fill="x", expand=True, padx=(0, SPACE["md"]))

    # 滚动

    def _sync_scrollbar(self) -> None:
        """内容高度超过可视区时才显示滚动条"""
        need = self._scroll_frame.winfo_reqheight() > self._canvas.winfo_height() + 2
        if need and not self._vbar.winfo_ismapped():
            self._vbar.pack(side="right", fill="y")
        elif not need and self._vbar.winfo_ismapped():
            self._vbar.pack_forget()
            self._canvas.yview_moveto(0)

    def _on_wheel(self, event) -> None:
        """鼠标滚轮滚动（仅当指针在内容区上）"""
        try:
            widget = self.winfo_containing(event.x_root, event.y_root)
        except (KeyError, tk.TclError):
            return
        if widget is None:
            return
        # 判断是否在 content 内
        w = widget
        while w is not None:
            if w is self.content:
                break
            w = getattr(w, "master", None)
        if w is not self.content:
            return

        if self._vbar.winfo_ismapped():
            self._canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    # 快捷键

    def _bind_keys(self) -> None:
        self.bind("<Control-o>", lambda e: self._browse_excel())
        self.bind("<Control-r>", lambda e: self._do_run())
        self.bind("<Return>", self._on_enter)

    def _on_enter(self, event=None):
        """回车触发主操作 —— 但输入框里回车不该触发"""
        if isinstance(event.widget, (tk.Entry, tk.Text)):
            return
        self._do_run()

    # 文件操作

    def _browse_excel(self) -> None:
        path = filedialog.askopenfilename(
            title="选择 Excel 配置文件",
            filetypes=[("Excel 工作簿", "*.xlsx"), ("所有文件", "*.*")],
            initialdir=str(ROOT / "方案" if (ROOT / "方案").exists() else ROOT / "cases"),
        )
        if path:
            self.file_field.set(path)
            self._on_path_change(path)

    def _on_path_change(self, path: str) -> None:
        self.excel_path = (path or "").strip().strip('"')
        exists = bool(self.excel_path) and Path(self.excel_path).exists()
        self.btn_open_excel.set_enabled(exists)

        # 换了文件，清空之前的结果
        if path:
            self.status_validate.set("尚未校验", "info")
            self.status_generate.set("尚未生成", "info")
            self._hide_detail()
            self.btn_open_out.set_enabled(False)
            # 换文件 -> 验证结果作废（）
            self.status_verify.set("尚未验证", "info")
            self._clear_verify_panel()
            self.btn_open_verify.set_enabled(False)

            # 修正：不再自动把拓扑路径改成「方案名」——
            # 拓扑名是用户自己的命名（如 示例方案_网络拓扑），
            # 程序只保证「同名文件夹」（task_generate 的 guard 处理）。

    def _create_template(self) -> None:
        from tkinter import messagebox as mb
        try:
            from gui.workers import task_open_template
            path = task_open_template()
            self.status_hint.configure(
                text=f"模板已生成：{Path(path).name}", fg=self.theme.color("success_text"))
            if mb.askyesno("模板已生成",
                           f"空白模板已保存到：\n{path}\n\n现在打开它吗？"):
                self._open_path(path)
            # 顺便填进输入框
            self.file_field.set(path)
            self._on_path_change(path)
        except Exception as exc:      # noqa: BLE001
            mb.showerror("生成模板失败", str(exc))

    def _open_excel(self) -> None:
        if self.excel_path and Path(self.excel_path).exists():
            self._open_path(self.excel_path)

    def _open_output(self) -> None:
        target = self.last_out_dir or str(ROOT / "output")
        if Path(target).exists():
            self._open_path(target)

    def _open_topo_folder(self) -> None:
        if self.last_topo:
            self._open_path(str(Path(self.last_topo).parent))

    @staticmethod
    def _open_path(path: str) -> None:
        """用系统默认程序打开文件或文件夹"""
        try:
            if sys.platform == "win32":
                os.startfile(path)      # noqa: S606
            elif sys.platform == "darwin":
                subprocess.run(["open", path], check=False)
            else:
                subprocess.run(["xdg-open", path], check=False)
        except Exception:              # noqa: BLE001
            pass

    def _browse_topo_out(self) -> None:
        path = filedialog.asksaveasfilename(
            title="拓扑图保存位置",
            defaultextension=".topo",
            filetypes=[("eNSP 拓扑", "*.topo")],
            initialfile="网络拓扑.topo",
        )
        if path:
            self.topo_field.set(path)

    # 可选项

    def _on_topo_toggle(self, checked: bool) -> None:
        if checked:
            self.topo_path_frame.pack(fill="x", pady=(SPACE["sm"], 0), padx=(28, 0))
            self.status_hint.configure(
                text="已启用拓扑生成（可选功能）",
                fg=self.theme.color("label3"))
        else:
            self.topo_path_frame.pack_forget()
            self.status_hint.configure(text="", fg=self.theme.color("label3"))
        # 拓扑来源变化 -> 刷新「自动下发」是否可选
        self._refresh_push_enabled()

# 已有的 .topo 导入

    def _browse_existing_topo(self) -> None:
        path = filedialog.askopenfilename(
            title="选择已有的 eNSP 拓扑文件",
            filetypes=[("eNSP 拓扑", "*.topo")],
        )
        if path:
            self.existing_topo_field.set(path)
            self._refresh_push_enabled()

    def _on_existing_topo_toggle(self, checked: bool) -> None:
        if checked:
            self.existing_topo_frame.pack(fill="x", pady=(SPACE["sm"], 0), padx=(28, 0))
        else:
            self.existing_topo_frame.pack_forget()
        self._refresh_push_enabled()

    def _has_topo_source(self) -> bool:
        """是否有拓扑来源（自动生成 或 已有拓扑）"""
        if self.chk_topo.get():
            return True
        if self.chk_existing_topo.get():
            p = self.existing_topo_field.get().strip()
            return bool(p)
        return False

    def _refresh_push_enabled(self) -> None:
        """没有拓扑来源 → 自动下发不可选（2026-12-18 新增）

        用户做拓扑有两种方式：① 自动生成 ② 手工做并导入。
        串口下发要先有拓扑（用来校验设备名/串口号），所以没拓扑就禁用。
        """
        has = self._has_topo_source()
        self.chk_push.set_enabled(has and not self._busy)
        if not has and self.chk_push.get():
            self.chk_push.set(False)

    # 校验

    def _do_validate(self) -> None:
        if self._busy:
            return
        if not self._check_excel():
            return

        self._set_busy(True)
        self.status_validate.set("正在校验…", "busy")
        self._hide_detail()

        self.runner.run(
            task_validate,
            self.excel_path,
            on_done=self._on_validate_done,
            on_error=self._on_task_error,
        )

    def _on_validate_done(self, res) -> None:
        import time as _time
        self._last_finish_ts = _time.monotonic()
        self._set_busy(False)

        if res.ok:
            self.status_validate.set(
                f"校验通过 · {res.device_count} 台设备 · "
                f"{res.interface_count} 个接口 · {res.vlan_count} 个 VLAN "
                f"（{res.elapsed:.2f}s）",
                "ok")
            self._hide_detail()
        else:
            self.status_validate.set(
                f"发现 {len(res.errors)} 个问题，需要修正后才能生成", "error")
            self._show_detail(res.errors)

    # 执行

    def _do_verify(self) -> None:
        """按验证清单去设备上核对（M7，2026-12-18 接入 GUI）"""
        if self._busy:
            return
        if not self._check_excel():
            return

        self._set_busy(True)
        self.status_verify.set("正在验证…", "busy")
        self._hide_detail()
        self._clear_verify_panel()

        self.runner.run(
            task_verify,
            self.excel_path,
            self.last_out_dir or "",
            self.chk_verify_auto.get(),
            on_done=self._on_verify_done,
            on_error=self._on_task_error,
            on_stage=self._on_verify_stage,
        )

    def _on_verify_stage(self, dev: str, st: str) -> None:
        """验证过程中的设备阶段（connecting / verifying / done）"""
        lbl = self._verify_labels.get(dev)
        if lbl is None:
            row = tk.Frame(self.verify_rows, bg=self.theme.color("grouped"))
            row.pack(fill="x", pady=1)
            tk.Label(row, text=dev, width=12, anchor="w",
                     font=self.theme.fonts.subheadline(),
                     bg=self.theme.color("grouped"),
                     fg=self.theme.color("label")).pack(side="left")
            lbl = tk.Label(row, text="", anchor="w",
                           font=self.theme.fonts.footnote(),
                           bg=self.theme.color("grouped"),
                           fg=self.theme.color("label3"))
            lbl.pack(side="left")
            self._verify_labels[dev] = lbl
        text = {"connecting": "连接中…", "verifying": "验证中…",
                "done": "完成"}.get(st, st)
        lbl.configure(text=text)

    def _clear_verify_panel(self) -> None:
        for w in self.verify_rows.winfo_children():
            w.destroy()
        self.verify_panel.pack_forget()
        self._verify_labels = {}
        self._verify_last = None
        try:
            self.verify_retry_row.pack_forget()
        except Exception:      # noqa: BLE001
            pass

    def _on_verify_done(self, res) -> None:
        self._set_busy(False)

        if res.errors and not res.ok:
            self.status_verify.set("验证未执行", "warn")
            self._show_detail(res.errors, level="warn")
            return

        # 逐项结果面板（设备状态面板的变体：直接一行一台设备 + 结果态）
        self._clear_verify_panel()
        for it in res.items:
            row = tk.Frame(self.verify_rows, bg=self.theme.color("grouped"))
            row.pack(fill="x", pady=1)
            tk.Label(row, text=it.get("device", ""), width=12, anchor="w",
                     font=self.theme.fonts.subheadline(),
                     bg=self.theme.color("grouped"),
                     fg=self.theme.color("label")).pack(side="left")
            mark = {"pass": "✓", "fail": "✗", "manual": "·", "error": "!"}.get(
                it.get("status"), "?")
            color = {"pass": "success_text", "fail": "danger_text",
                     "manual": "label3", "error": "warning_text"}.get(
                it.get("status"), "label")
            # 验证方式：manual 项 = 人工；其余 = 自动（严格标注）
            how = "人工" if it.get("status") == "manual" else "自动"
            tk.Label(row, text=f"{mark} {it.get('name', '')}  —  {it.get('actual', '')}",
                     anchor="w", font=self.theme.fonts.footnote(),
                     bg=self.theme.color("grouped"),
                     fg=self.theme.color(color)).pack(side="left")
            tk.Label(row, text=how, anchor="e",
                     font=self.theme.fonts.footnote(),
                     bg=self.theme.color("grouped"),
                     fg=self.theme.color("label3")).pack(side="right")
        self.verify_panel.pack(fill="x", pady=(SPACE["sm"], 0))

        state = "ok" if (res.n_fail == 0 and res.n_error == 0) else "error"
        if res.n_manual and res.n_fail == 0 and res.n_error == 0:
            state = "warn"
        self.status_verify.set(
            f"{res.verdict} · 共 {res.total} 项（通过 {res.n_pass} / 失败 {res.n_fail} "
            f"/ 需人工 {res.n_manual} / 无法执行 {res.n_error}）",
            state)
        self._last_verify_report = res.report_path
        self.btn_open_verify.set_enabled(bool(res.report_path))

        # 重试失败项按钮：有失败/无法执行才显示
        self._verify_last = res
        if res.n_fail or res.n_error:
            self.verify_retry_row.pack(fill="x", pady=(SPACE["sm"], 0))
        else:
            self.verify_retry_row.pack_forget()

    def _open_verify_report(self) -> None:
        p = getattr(self, "_last_verify_report", "")
        if p and Path(p).exists():
            self._open_path(p)

# 重试失败项

    def _do_verify_retry(self) -> None:
        """只重跑上次「失败」的验证项（失败/无法执行），通过和需人工的不动

        跟配置下发那个「重试失败设备」一个思路：不推翻已经过的东西。
        """
        if self._busy:
            return
        if not self._check_excel():
            return
        last = self._verify_last
        failed = []
        if last is not None:
            failed = [it for it in (last.items or [])
                      if it.get("status") in ("fail", "error")]
        if not failed:
            return

        self._set_busy(True)
        self.status_verify.set(
            f"正在重试 {len(failed)} 条失败项…", "busy")
        self._hide_detail()

        self.runner.run(
            task_verify_retry,
            self.excel_path,
            self.last_out_dir or "",
            self.chk_verify_auto.get(),
            [it.get("seq") for it in failed],
            on_done=self._on_verify_retry_done,
            on_error=self._on_task_error,
            on_stage=self._on_verify_stage,
        )

    def _on_verify_retry_done(self, res) -> None:
        """重试完成：把重试结果并回上次的结果集，再走同一套渲染"""
        self._set_busy(False)

        last = self._verify_last
        if last is None:
            self._on_verify_done(res)
            return

        # 用 retry 的新结果替换旧结果里同 seq 的项
        by_seq = {it.get("seq"): it for it in res.items}
        merged = []
        for it in last.items:
            merged.append(by_seq.get(it.get("seq"), it))
        last.items = merged
        last.n_pass = sum(1 for it in merged if it.get("status") == "pass")
        last.n_fail = sum(1 for it in merged if it.get("status") == "fail")
        last.n_manual = sum(1 for it in merged if it.get("status") == "manual")
        last.n_error = sum(1 for it in merged if it.get("status") == "error")
        if last.n_fail or last.n_error:
            last.verdict = f"未通过（{last.n_fail} 失败 / {last.n_error} 无法执行）"
        elif last.n_manual:
            last.verdict = f"自动部分通过（{last.n_manual} 条需人工）"
        else:
            last.verdict = "全部通过"
        last.report_path = res.report_path
        self._on_verify_done(last)

    def _do_run(self) -> None:
        if self._busy:
            return
        if not self._check_excel():
            return

        make_topo = self.chk_topo.get()
        topo_path = self.topo_field.get() if make_topo else ""
        push = self.chk_push.get()
        existing_topo = (self.existing_topo_field.get().strip()
                         if self.chk_existing_topo.get() else "")

        self._set_busy(True)
        self.status_validate.set("处理中…", "busy")
        self.status_generate.set("处理中…", "busy")
        self._hide_detail()
        if push:
            self._show_stage_panel()

        out_dir = str(ROOT / "output")
        self.runner.run(
            task_generate,
            self.excel_path,
            out_dir,
            make_topo,
            topo_path,
            push,
            existing_topo,
            on_progress=self._on_progress,
            on_done=self._on_generate_done,
            on_error=self._on_task_error,
            on_stage=self._on_stage,
        )

    def _do_retry(self) -> None:
        """只重试下发失败的设备（2026-12-18 新增）"""
        if self._busy:
            return
        if not self._failed_devices:
            return
        if not self.last_out_dir:
            return

        devices = list(self._failed_devices)
        self._set_busy(True)
        self.status_hint.configure(
            text="正在重试失败的设备…", fg=self.theme.color("label3"))
        self._hide_detail()
        self._show_stage_panel()

        self.runner.run(
            task_retry_push,
            self.excel_path,
            self.last_out_dir,
            devices,
            on_progress=self._on_progress,
            on_done=self._on_retry_done,
            on_error=self._on_task_error,
            on_stage=self._on_stage,
        )

    def _on_retry_done(self, res) -> None:
        """重试完成后的处理"""
        self._set_busy(False)

        self._apply_stage_results(res)

        # 修：之前先 pack retry_row 再 _show_detail，会 TclError
        # (detail_text 还没 pack -> "isn't packed") -> 详情显示不出来，
        # 用户看不到是哪个设备报错。改成先显示详情，再 pack 重试按钮。
        if res.push_errors:
            self._show_detail(res.push_errors, level="warn")

        if res.push_fail == 0 and res.push_ok > 0:
            self.status_hint.configure(
                text=f"✓ 重试成功：{res.push_ok} 台设备",
                fg=self.theme.color("success_text"))
            self._failed_devices = []
            self.retry_row.pack_forget()
        else:
            self.status_hint.configure(
                text=f"✗ 重试后仍有 {res.push_fail} 台失败",
                fg=self.theme.color("danger_text"))
            self._failed_devices = list(res.push_failed_devices)
            self.retry_row.pack(fill="x", pady=(SPACE["sm"], 0), before=self.detail_text)

# 设备实时状态

    _STAGE_TEXT = {
        "connecting": "连接中…",
        "login": "登录中…",
        "ready": "已连接，准备下发",
        "pushing": "下发中…（批量）",
        "pushing-slow": "下发中…（逐条）",
        "verifying": "核验配置…",
        "saving": "保存中…",
    }

    def _show_stage_panel(self) -> None:
        """显示设备状态面板（下发开始时调用）"""
        self.stage_panel.pack(fill="x", pady=(SPACE["sm"], 0))
        # 清空旧的行
        for w in self.stage_rows.winfo_children():
            w.destroy()
        self._stage_labels = {}

    def _hide_stage_panel(self) -> None:
        self.stage_panel.pack_forget()

    def _on_stage(self, dev: str, st: str) -> None:
        """收到一台设备的阶段更新（主线程回调）"""
        lbl = self._stage_labels.get(dev)
        if lbl is None:
            # 新设备 -> 建一行
            row = tk.Frame(self.stage_rows, bg=self.theme.color("grouped"))
            row.pack(fill="x", pady=1)
            name_lbl = tk.Label(row, text=dev, width=12, anchor="w",
                                font=self.theme.fonts.subheadline(),
                                bg=self.theme.color("grouped"),
                                fg=self.theme.color("label"))
            name_lbl.pack(side="left")
            state_lbl = tk.Label(row, text="等待中…", anchor="w",
                                 font=self.theme.fonts.footnote(),
                                 bg=self.theme.color("grouped"),
                                 fg=self.theme.color("label3"))
            state_lbl.pack(side="left")
            self._stage_labels[dev] = state_lbl
            lbl = state_lbl
        lbl.configure(text=self._STAGE_TEXT.get(st, st))

    def _apply_stage_results(self, res) -> None:
        """把每台设备的最终结果写进设备状态面板（2026-12-18）"""
        for item in getattr(res, "push_results", []) or []:
            dev = item.get("device")
            if dev in self._stage_labels:
                lbl = self._stage_labels[dev]
                if item.get("ok"):
                    lbl.configure(text=f"✓ 成功（{item.get('elapsed', 0):.1f}s）",
                                  fg=self.theme.color("success_text"))
                else:
                    lbl.configure(text=f"✗ 失败：{item.get('error', '')[:60]}",
                                  fg=self.theme.color("danger_text"))

    def _on_progress(self, text: str) -> None:
        self.status_hint.configure(text=text, fg=self.theme.color("label3"))

    def _on_generate_done(self, res) -> None:
        import time as _time
        self._last_finish_ts = _time.monotonic()
        self._set_busy(False)
        self.status_hint.configure(text="", fg=self.theme.color("label3"))

        if not res.ok:
            self.status_validate.set("生成失败", "error")
            self.status_generate.set("生成失败", "error")
            self._show_detail(res.warnings or ["未知错误"])
            return

        self.status_validate.set(
            f"校验通过 · 已生成 {res.cfg_count} 份配置", "ok")

        msg = (f"已生成 {res.cfg_count} 份 cfg、{res.txt_count} 份 txt"
               f"（{res.elapsed:.2f}s）")
        self.status_generate.set(msg, "ok")

# 自动下发结果
        self._failed_devices = []
        self.retry_row.pack_forget()
        if res.push_enabled:
            self._apply_stage_results(res)
            if res.push_fail == 0 and res.push_ok > 0:
                self.status_hint.configure(
                    text=f"✓ 自动下发成功：{res.push_ok} 台设备",
                    fg=self.theme.color("success_text"))
            elif res.push_fail > 0:
                self.status_hint.configure(
                    text=f"✗ 自动下发：成功 {res.push_ok} 台 / 失败 {res.push_fail} 台",
                    fg=self.theme.color("danger_text"))
            else:
                self.status_hint.configure(
                    text="自动下发未执行（没有可下发的设备）",
                    fg=self.theme.color("warning_text"))
            if res.push_errors:
                self._show_detail(res.push_errors, level="warn")
            if res.push_failed_devices:
                self._failed_devices = list(res.push_failed_devices)
                self.retry_row.pack(fill="x", pady=(SPACE["sm"], 0), before=self.detail_text)

        self.last_out_dir = res.out_dir
        self.btn_open_out.set_enabled(True)

        if res.topo_path:
            self.last_topo = res.topo_path
            self.status_hint.configure(
                text=f"拓扑图：{Path(res.topo_path).name}（可选功能，已生成）",
                fg=self.theme.color("success_text"))

            # （用户要求）：
            # 生成成功后 -> 自动取消「同时生成拓扑图」勾选；
            # 把生成出来的 .topo 路径填到「使用已有的拓扑文件」并勾上
            # -> 这时「自动下发」可选，且下次执行不会再生成拓扑。
            self.chk_topo.set(False)
            self._on_topo_toggle(False)
            self.chk_existing_topo.set(True)
            self._on_existing_topo_toggle(True)
            self.existing_topo_field.set(res.topo_path)
            self._refresh_push_enabled()
        else:
            self.status_hint.configure(
                text="配置文件已就绪，可右键导入 eNSP 使用",
                fg=self.theme.color("label3"))

        if res.warnings:
            self._show_detail(res.warnings, level="warn")

    # 错误处理

    def _on_task_error(self, exc, detail: str) -> None:
        self._set_busy(False)
        self.status_validate.set("执行出错", "error")
        self._show_detail([f"{type(exc).__name__}: {exc}"])
        messagebox.showerror("执行出错", f"{type(exc).__name__}: {exc}")

    def _check_excel(self) -> bool:
        if not self.excel_path:
            self.status_validate.set("请先选择 Excel 文件", "warn")
            return False
        if not Path(self.excel_path).exists():
            self.status_validate.set("文件不存在，请重新选择", "error")
            return False
        return True

    def _show_detail(self, lines, level: str = "error") -> None:
        c = self.theme.color
        fg = c("danger_text") if level == "error" else c("warning_text")
        self.detail_text.configure(fg=fg, height=min(max(len(lines), 2), 6))
        self.detail_text.pack(fill="x", pady=(SPACE["sm"], 0))
        self.detail_text.configure(state="normal")
        self.detail_text.delete("1.0", "end")
        for i, line in enumerate(lines, 1):
            self.detail_text.insert("end", f"{i}. {line}\n")
        self.detail_text.configure(state="disabled")

    def _hide_detail(self) -> None:
        self.detail_text.pack_forget()

    # 忙碌状态

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        state = not busy
        self.btn_run.set_enabled(state)
        self.btn_validate.set_enabled(state)
        self.btn_template.set_enabled(state)
        self.chk_topo.set_enabled(state)
        self.chk_existing_topo.set_enabled(state)
        # 没有拓扑来源时 chk_push 始终禁用
        self.chk_push.set_enabled(state and self._has_topo_source())
        if hasattr(self, "btn_retry"):
            self.btn_retry.set_enabled(state)
        if hasattr(self, "btn_verify"):
            self.btn_verify.set_enabled(state)
        if hasattr(self, "chk_verify_auto"):
            self.chk_verify_auto.set_enabled(state)
        self.btn_run.set_text("执行中…" if busy else "开始执行")
        self.configure(cursor="watch" if busy else "")
        self.update_idletasks()

    # 关闭

    def destroy(self) -> None:
        """覆写 destroy：先停轮询再销毁，避免 after 回调访问已销毁窗口

        这样无论调用方是点击关闭按钮、还是测试里直接 destroy()，
        都不会出现 'invalid command name xxx_poll' 崩溃。
        """
        try:
            self.runner.stop()
        except Exception:      # noqa: BLE001
            pass

        # 显式释放所有 StringVar/BooleanVar，避免解释器退出时
        # Tk 变量析构报 "main thread is not in main loop"
        try:
            if hasattr(self, "chk_topo") and self.chk_topo is not None:
                self.chk_topo.var = None       # type: ignore[assignment]
            if hasattr(self, "chk_push") and self.chk_push is not None:
                self.chk_push.var = None       # type: ignore[assignment]
            if hasattr(self, "chk_existing_topo") and self.chk_existing_topo is not None:
                self.chk_existing_topo.var = None       # type: ignore[assignment]
        except Exception:      # noqa: BLE001
            pass

        super().destroy()

    def _ask_close(self, message: str) -> bool:
        """自建确认对话框（替代 messagebox.askyesno）

        为什么自己画
        ------------
        Windows 上 `messagebox.askyesno(parent=self)` 的对话框仍是系统窗口，
        会被其他置顶窗口遮挡，用户看不到 → 看起来"关闭时没有提示"。
        自建 Toplevel 可以做三件事：
            1. `attributes("-topmost", True)` 强制置顶
            2. `grab_set()` 模态，阻止操作主窗口
            3. 居中显示在主窗口上，视觉上明确是"确认框"

        Returns:
            True  = 用户点「退出」
            False = 用户点「取消」或直接关掉弹窗
        """
        c = self.theme.color
        dlg = tk.Toplevel(self)
        dlg.withdraw()                          # 先隐藏，摆好位置再显示
        dlg.title("确认退出")
        dlg.configure(bg=c("content"))
        dlg.resizable(False, False)
        dlg.transient(self)                     # 依附主窗口
        dlg.attributes("-topmost", True)        # ★ 强制置顶

        result = {"ok": False}

# 内容
        body = tk.Frame(dlg, bg=c("content"))
        body.pack(fill="both", expand=True, padx=SPACE["xl"], pady=SPACE["lg"])

        tk.Label(
            body, text=message,
            font=self.theme.fonts.body(),
            bg=c("content"), fg=c("label"),
            justify="left", anchor="w", wraplength=340,
        ).pack(anchor="w")

# 按钮
        btns = tk.Frame(dlg, bg=c("content"))
        btns.pack(fill="x", padx=SPACE["xl"], pady=(0, SPACE["lg"]))

        def choose(ok: bool):
            result["ok"] = ok
            try:
                dlg.grab_release()
            except tk.TclError:
                pass
            dlg.destroy()

        # 取消在左，退出在右（macOS 惯例：取消在左）
        SecondaryButton(btns, self.theme, "取消",
                        command=lambda: choose(False)).pack(side="left")
        PrimaryButton(btns, self.theme, "退出",
                      command=lambda: choose(True)).pack(side="right")

# 键盘
        dlg.bind("<Escape>", lambda e: choose(False))
        dlg.bind("<Return>", lambda e: choose(False))   # 回车默认不退出（安全）
        dlg.protocol("WM_DELETE_WINDOW", lambda: choose(False))

# 居中到主窗口
        dlg.update_idletasks()
        dw, dh = dlg.winfo_reqwidth(), dlg.winfo_reqheight()
        dw = max(dw, 380)
        dh = max(dh, 170)
        dlg.geometry(f"{dw}x{dh}")
        dlg.update_idletasks()

        px, py = self.winfo_rootx(), self.winfo_rooty()
        pw, ph = self.winfo_width(), self.winfo_height()
        x = px + (pw - dw) // 2
        y = py + (ph - dh) // 2
        dlg.geometry(f"{dw}x{dh}+{x}+{y}")

# 显示并抢焦点
        dlg.deiconify()
        dlg.lift()
        dlg.focus_force()
        try:
            dlg.grab_set()                      # 模态
        except tk.TclError:
            pass

        self.wait_window(dlg)                   # 阻塞直到关闭
        return result["ok"]

    def _on_close(self) -> None:
        """关闭窗口前的确认

        设计原则（2026-12-13 修正）
        --------------------------
        **每次点 × 都弹确认框，没有任何例外。**

        之前的设计有漏洞：
            只在「正在执行」或「刚执行完 3 秒内」才弹窗。
            但用户如果什么都没做就直接关，两个条件都不成立 → 直接关。
            用户看到的现象就是"关闭时没有提示"。

        现在改为无条件确认，并根据状态给出不同文案。

        技术要点（踩过的坑）
        ------------------
        · 必须用 `messagebox.askyesno(..., parent=self)` 指定父窗口，
          否则在 Windows 上对话框可能弹到主窗口后面，看起来"没弹"。
        · 用户点「否」后**什么都不做**，窗口自然保持打开
          （WM_DELETE_WINDOW 注册后 Tk 不再自动 destroy）。
        · 加 _closing 防重入：狂点 × 只会弹一次框。
        """
        if self._closing:
            return
        self._closing = True
        try:
            import time as _time

            running = self._busy or self.runner.busy
            just_finished = (
                self._last_finish_ts > 0
                and (_time.monotonic() - self._last_finish_ts) < 3.0
            )

            if running:
                msg = "程序正在生成配置，现在退出会中断。\n\n确定要退出吗？"
            elif just_finished:
                msg = "配置刚生成完成，还没确认结果。\n\n确定要退出吗？"
            else:
                msg = "确定要关闭程序吗？"

# 自定义确认对话框
            # 为什么不用 messagebox.askyesno：
            # 在 Windows 上会被其他置顶窗口（如 WorkBuddy）遮挡，
            # 用户看不到 -> 表现为"关闭时没弹提示"。
            # 自建 Toplevel 可以强制置顶 + 居中 + 抢焦点。
            ok = self._ask_close(msg)
        finally:
            self._closing = False

        if not ok:
            return                        # 什么都不做 → 窗口保持打开

        # 用户确认，先停轮询再销毁（顺序不能反）
        self.runner.stop()
        self.destroy()


def main() -> int:
    """程序入口。任何启动期异常都打印到 stdout，便于 .bat 捕获展示。"""
    try:
        app = App()
        app.mainloop()
        return 0
    except Exception as exc:                      # noqa: BLE001
        import traceback
        print()
        print("=" * 50)
        print("  启动失败")
        print("=" * 50)
        print(f"  {type(exc).__name__}: {exc}")
        print()
        print("  详细信息：")
        for line in traceback.format_exc().splitlines():
            print(f"    {line}")
        print("=" * 50)
        return 1


if __name__ == "__main__":
    sys.exit(main())
