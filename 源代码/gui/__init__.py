"""M10：图形界面

定位与独立性
==============
本包是**外壳**，不含业务逻辑：
    · 只调用 core / generators / topo_generator 的公开函数
    · 删掉整个 gui/ 目录，命令行版本（main.py / generate_cfg.py / auto_all.py）照常运行
    · core / generators 里不允许出现 tkinter

为什么 GUI 很重要
================
核心流程（Excel → 校验 → cfg → txt）是程序的价值，
但非技术用户用不了纯命令行工具：
    · 要会开终端、敲命令、写路径
    · 校验报错是文字流，看不懂
    · 结果藏在文件夹里，不知道去哪找
GUI 解决这三件事。

模块
====
    theme.py    设计 token（字号/颜色/间距/尺寸），所有视觉规范的唯一来源
    widgets.py  自定义控件（按钮/状态行/复选框/文件选择）
    workers.py  后台线程封装（只调核心公开函数）
    app.py      主窗口

运行
====
    python -m gui.app
    # 或
    python gui/app.py

需要带 tkinter 的 Python。若当前环境没有 tkinter，
   请用系统 Python：
   C://Users//ZH//AppData//Local//Programs//Python//Python313//python.exe gui/app.py
"""

__all__ = ["app", "theme", "widgets", "workers"]

def resource_root() -> "Path":
    """项目根目录（兼容 PyInstaller 打包后的运行环境）。

    普通运行：gui/ 的上一级（= 项目根，含 skeletons/ templates/ 等）。
    打包运行（sys.frozen）：exe 所在目录（--add-data 把资源放在 exe 同级）。
    """
    import sys
    from pathlib import Path

    if getattr(sys, "frozen", False):
        # PyInstaller onedir：资源解压在 sys._MEIPASS（= <exe>/_internal）
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent.parent

def app_dir() -> "Path":
    """软件包目录（用户可见的一切都放这里）：exe 同目录 / 项目根。

    打包运行：exe 所在目录（dist/netcfg-gen/）
    普通运行：项目根（07_第二阶段代码/）
    """
    import sys
    from pathlib import Path

    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def app_output_dir() -> "Path":
    """产物输出目录：<exe 同目录>/output（自动创建）"""
    d = app_dir() / "output"
    d.mkdir(parents=True, exist_ok=True)
    return d


def app_cache_dir() -> "Path":
    """临时缓存目录（每次任务产生的中间文件，用户可随时删除）：<exe 同目录>/cache"""
    d = app_dir() / "cache"
    d.mkdir(parents=True, exist_ok=True)
    return d
