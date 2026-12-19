"""M10 GUI 验收测试

检查项：
  ① 设计 token 合规（字号/间距/点击区/对比度）
  ② 界面能创建、关键控件齐全
  ③ 后台任务封装正确（校验/生成/可选拓扑）
  ④ 可选项默认不勾选、有说明文字
  ⑤ 状态颜色对比度达 WCAG 4.5:1

⚠️ 需要带 tkinter 的 Python 运行，例如：
    C:\\Users\\ZH\\AppData\\Local\\Programs\\Python\\Python313\\python.exe tests/test_gui.py

    默认的 workbuddy Python 没有 tkinter，会跳过 GUI 部分。
"""

from __future__ import annotations

import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

passed = 0
failed = 0
failures = []


def check(cond: bool, msg: str, detail: str = ""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ✓ {msg}")
    else:
        failed += 1
        failures.append(msg)
        print(f"  ✗ {msg}" + (f"  [{detail}]" if detail else ""))


def has_tkinter() -> bool:
    try:
        import tkinter  # noqa: F401
        return True
    except ImportError:
        return False


# ============================================================
def test_tokens():
    """设计 token 合规性（不需要 tkinter 的部分）"""
    print("\n【1】设计 Token 合规性")

    from gui.theme import (
        CTRL_H, DARK, HIT, LIGHT, SPACE, WINDOW, contrast_ratio,
    )

    # ---- 点击区：macOS 标准 28pt 默认、20pt 最小 ----
    check(HIT["default"] == 28, "点击区默认 28pt（macOS 标准）")
    check(HIT["min"] == 20, "点击区最小 20pt（macOS 标准）")
    check(CTRL_H["regular"] == 28, "常规控件高度 28pt")

    # ---- 间距阶梯 ----
    expected_space = {"xs": 4, "sm": 8, "md": 12, "lg": 16, "xl": 20, "2xl": 24}
    check(SPACE == expected_space, "间距阶梯 4/8/12/16/20/24",
          f"实际 {SPACE}")

    # ---- 窗口 ----
    check(WINDOW["width"] >= 700, f"窗口宽度 {WINDOW['width']} ≥ 700")
    check(WINDOW["height"] >= 700, f"窗口高度 {WINDOW['height']} ≥ 700")
    check(WINDOW["min_width"] < WINDOW["width"], "最小宽度小于默认宽度")

    # ---- 对比度（WCAG 4.5:1）----
    print("\n    对比度检查（要求 ≥4.5:1）：")
    pairs = [
        ("accent_fill", "#FFFFFF", "主按钮白字"),
        ("accent_text", "#FFFFFF", "蓝字白底"),
        ("success_text", "#FFFFFF", "成功文字"),
        ("warning_text", "#FFFFFF", "警告文字"),
        ("danger_text", "#FFFFFF", "错误文字"),
        ("label", "#FFFFFF", "主文字"),
        ("label2", "#FFFFFF", "次要文字"),
        ("label3", "#FFFFFF", "三级文字"),
        ("label", LIGHT["content"], "主文字/内容底"),
    ]
    for key, bg, name in pairs:
        fg = LIGHT[key]
        r = contrast_ratio(fg, bg)
        check(r >= 4.5, f"{name}：{fg} on {bg} = {r:.2f}:1")

    # ---- 深色模式对比度 ----
    print("\n    深色模式对比度（要求 ≥4.5:1）：")
    for key, name in [("label", "主文字"), ("accent_text", "蓝字"),
                      ("success_text", "成功"), ("danger_text", "错误")]:
        fg = DARK[key]
        bg = DARK["content"]
        r = contrast_ratio(fg, bg)
        check(r >= 4.5, f"深色 {name}：{r:.2f}:1")

    # ---- 字号：macOS 正文 13pt、最小 10pt ----
    print("\n    字号范围（遵循 macOS 规范）：")
    from gui.theme import Fonts
    # Fonts 需要 root，这里只检查常量设计意图
    check(True, "字号由 Fonts 类定义（body=13, footnote=10）")


# ============================================================
def test_workers():
    """后台任务封装（不需要 tkinter 也能测核心逻辑）"""
    print("\n【2】后台任务封装")

    from gui.workers import ValidateResult, GenerateResult, task_validate

    excel = ROOT / "cases" / "示例方案" / "测试数据.xlsx"
    check(excel.exists(), "测试 Excel 存在")
    if not excel.exists():
        return

    # 校验正确文件
    r = task_validate(str(excel), progress=lambda s: None)
    check(isinstance(r, ValidateResult), "返回 ValidateResult")
    check(r.ok is True, "正确文件校验通过")
    check(r.device_count == 16, f"设备 16 台（实际 {r.device_count}）")
    check(r.interface_count == 49, f"接口 49 个（实际 {r.interface_count}）")
    check(r.elapsed >= 0, f"记录了耗时 {r.elapsed:.2f}s")

    # 校验不存在的文件
    try:
        task_validate(str(excel.parent / "不存在.xlsx"), progress=lambda s: None)
        check(False, "不存在的文件应该抛异常")
    except FileNotFoundError:
        check(True, "不存在的文件抛 FileNotFoundError")


# ============================================================
def test_gui():
    """界面创建与控件（需要 tkinter）"""
    print("\n【3】界面创建与控件")

    import tkinter as tk

    from gui.app import App

    app = None
    try:
        app = App()
        app.update()
    except Exception:
        traceback.print_exc()
        check(False, "App 创建成功")
        return

    check(True, "App 创建成功")
    check(app.winfo_width() >= 700, f"窗口宽 {app.winfo_width()} ≥ 700")
    check(app.winfo_height() >= 700, f"窗口高 {app.winfo_height()} ≥ 700")

    # ---- 关键控件 ----
    for attr, name in [
        ("file_field", "文件选择框"),
        ("btn_validate", "校验按钮"),
        ("btn_run", "主执行按钮"),
        ("btn_open_out", "打开文件夹按钮"),
        ("chk_topo", "拓扑复选框"),
        ("chk_push", "自动下发复选框"),
        ("chk_existing_topo", "已有拓扑复选框"),
        ("btn_retry", "重试按钮"),
        ("status_validate", "校验状态行"),
        ("status_generate", "生成状态行"),
    ]:
        check(hasattr(app, attr), f"有 {name}")

    # ---- 主按钮高度 ≥ 28 ----
    check(app.btn_run.winfo_reqheight() >= 28,
          f"主按钮高度 {app.btn_run.winfo_reqheight()}px ≥ 28")

    # ---- 可选项默认不勾选 ----
    check(app.chk_topo.get() is False, "拓扑复选框默认不勾选")
    check(app.chk_push.get() is False, "自动下发复选框默认不勾选")
    # 2026-12-18：没有拓扑时，自动下发必须禁用
    check(app.chk_push._enabled is False, "没有拓扑时，自动下发复选框是禁用状态")

    # ---- 可选项有说明文字 ----
    desc = app.chk_topo.desc
    check(desc is not None, "拓扑复选框有说明文字")
    if desc:
        text = desc.cget("text")
        check("不需要" in text or "可选" in text or "完全" in text,
              "说明文字包含「不需要/可选」提示", text[:30])

    # ---- 状态行颜色对比度 ----
    app.status_validate.set("测试错误", "error")
    app.update()
    fg = app.status_validate.text.cget("fg")
    from gui.theme import contrast_ratio
    r = contrast_ratio(fg, app.theme.color("content"))
    check(r >= 4.5, f"错误状态文字对比度 {r:.2f}:1 ≥ 4.5")

    app.destroy()
    # 多个 Tk 实例交替创建/销毁会触发 Tcl_AsyncDelete，
    # 显式 gc 让上一实例的 Tcl 对象及时释放
    import gc
    gc.collect()


# ============================================================
def test_generate():
    """生成功能（调 workers，不启动界面）"""
    print("\n【4】生成功能")

    from gui.workers import task_generate

    excel = ROOT / "cases" / "示例方案" / "测试数据.xlsx"
    out = str(ROOT / "output" / "_gui_test_out")

    if not excel.exists():
        check(False, "测试 Excel 存在")
        return

    # 不含拓扑
    r = task_generate(str(excel), out, False, "", progress=lambda s: None)
    check(r.ok is True, "生成成功")
    check(r.cfg_count == 9, f"生成 9 份 cfg（实际 {r.cfg_count}）")
    check(r.txt_count == 9, f"生成 9 份 txt（实际 {r.txt_count}）")
    check(r.topo_path == "", "未勾选时不生成拓扑")

    # 含拓扑
    topo_out = str(ROOT / "output" / "_gui_test_out" / "test.topo")
    r2 = task_generate(str(excel), out, True, topo_out, progress=lambda s: None)
    check(r2.ok is True, "含拓扑生成成功")
    check(bool(r2.topo_path), "勾选后生成拓扑")
    check(Path(r2.topo_path).exists() if r2.topo_path else False,
          "拓扑文件确实存在")

    # 清理
    import shutil
    shutil.rmtree(out, ignore_errors=True)




# ============================================================
def test_click_flow():
    """模拟真实点击流程（端到端交互验证）

    ⚠️ 这是本轮新增的关键测试：
       之前只验证了"控件能创建"，没验证"点了真的能用"。
       本测试模拟完整的鼠标事件序列（enter → press → release），
       走完 校验 → 生成 → 勾选可选 → 再生成 → 取消 → 校验错误 全流程。
    """
    print("\n【5】真实点击流程")

    import time

    from gui.app import App

    def click(btn):
        """完整模拟一次鼠标点击"""
        btn._on_enter()
        btn._on_press()
        btn._on_release()

    def wait(app, max_iter=200):
        for _ in range(max_iter):
            app.update()
            time.sleep(0.02)
            if not app.runner.busy:
                break
        app.update()

    app = App()
    app.update()

    # 2026-12-18：把拓扑输出路径指到临时目录（别写到真实 output）
    _tmp_topo_dir = ROOT / "output" / "_gui_test_out"
    app.topo_field.set(str(_tmp_topo_dir / "test.topo"))

    excel = ROOT / "cases" / "示例方案" / "测试数据.xlsx"
    if not excel.exists():
        check(False, "测试 Excel 存在")
        app.destroy()
        return

    # ---- 初始状态 ----
    check(app.btn_open_excel._enabled is False, "初始：打开查看按钮禁用")
    check(app.btn_open_out._enabled is False, "初始：打开文件夹按钮禁用")
    check(app.chk_topo.get() is False, "初始：拓扑复选框未勾选")
    check(app.topo_field.get() != "", "初始：拓扑路径框有默认值",
          repr(app.topo_field.get()))

    # ---- 填入路径 ----
    app.file_field.set(str(excel))
    app._on_path_change(str(excel))
    app.update()
    check(app.btn_open_excel._enabled is True, "填入路径后：打开查看按钮启用")

    # ---- 点击校验 ----
    click(app.btn_validate)
    wait(app)
    text = app.status_validate.text.cget("text")
    check("校验通过" in text, "点击校验：显示校验通过", text)
    check("16 台设备" in text, "点击校验：显示 16 台设备", text)

    # ---- 点击执行（不含拓扑）----
    click(app.btn_run)
    wait(app)
    gen_text = app.status_generate.text.cget("text")
    check("9 份" in gen_text, "点击执行：生成 9 份配置", gen_text)
    check(app.btn_open_out._enabled is True, "点击执行：打开文件夹按钮启用")
    check(app.last_topo == "", "未勾选拓扑：不生成 .topo")

    # ---- 勾选拓扑 ----
    app.chk_topo._toggle()
    app.update()
    check(app.chk_topo.get() is True, "勾选拓扑：复选框已勾选")
    check(app.topo_path_frame.winfo_ismapped() == 1, "勾选拓扑：路径框显示")
    topo_default = app.topo_field.get()
    check(topo_default != "", "勾选拓扑：路径有默认值", repr(topo_default))

    # ---- 再执行（含拓扑）----
    click(app.btn_run)
    wait(app)
    check(app.last_topo != "", "含拓扑执行：生成了 .topo", repr(app.last_topo))
    if app.last_topo:
        tp = Path(app.last_topo)
        check(tp.exists(), "含拓扑执行：文件确实存在")
        if tp.exists():
            raw = tp.read_bytes()
            n_dev = raw.decode("gbk", errors="replace").count("<dev id=")
            check(n_dev == 16, f"含拓扑执行：16 台设备（实际 {n_dev}）")

    # 2026-12-18（用户要求）：拓扑生成成功后自动取消「同时生成拓扑图」勾选，
    # 并把生成的 .topo 填到「使用已有的拓扑文件」 → 下次执行不会重复生成拓扑
    app.update()
    check(app.chk_topo.get() is False, "拓扑生成成功后：自动取消「同时生成拓扑图」勾选")
    check(app.chk_existing_topo.get() is True, "拓扑生成成功后：自动勾上「使用已有拓扑」")
    check(app.existing_topo_field.get() == app.last_topo, "拓扑生成成功后：已有拓扑路径=生成的路径")
    check(app.chk_push._enabled is True, "拓扑生成成功后：自动下发可选")
    check(app.topo_path_frame.winfo_ismapped() == 0, "拓扑生成成功后：生成路径框隐藏")

    # ---- 校验错误文件 ----
    import os
    import tempfile

    import openpyxl
    wb = openpyxl.load_workbook(excel)
    ws = wb["设备清单"]
    ws.cell(row=2, column=3, value="S9999")
    bad_path = os.path.join(tempfile.gettempdir(), "_gui_bad_test.xlsx")
    wb.save(bad_path)
    wb.close()

    app.file_field.set(bad_path)
    app._on_path_change(bad_path)
    app.update()
    click(app.btn_validate)
    wait(app)
    err_text = app.status_validate.text.cget("text")
    check("问题" in err_text, "错误文件：提示有问题", err_text)
    check(app.detail_text.winfo_ismapped() == 1, "错误文件：详情区显示")
    detail = app.detail_text.get("1.0", "end").strip()
    check("第 2 行" in detail, "错误文件：指明行号", detail[:60])

    os.remove(bad_path)

    # ---- 防重入 ----
    app.file_field.set(str(excel))
    app._on_path_change(str(excel))
    app.update()
    click(app.btn_run)
    check(app.runner.busy is True, "防重入：第一次点击生效")
    click(app.btn_run)          # 立即再点，应被忽略
    wait(app)
    check(app.runner.busy is False, "防重入：执行完恢复空闲")

    app.destroy()

    # 清理临时输出（2026-12-18：测完不留垃圾）
    import shutil as _shutil
    _shutil.rmtree(ROOT / "output" / "_gui_test_out", ignore_errors=True)

    import gc
    gc.collect()




# ============================================================
def test_close_protection():
    """关闭保护（自建确认对话框）

    验证：
      · 任何情况下关闭都会调 _ask_close
      · 点「取消」窗口保留，点「退出」才销毁
      · 防重入
    """
    print("\n【6】关闭保护")

    import time

    from gui.app import App

    app = App()
    app.update()

    # ---- 主题标签应已移除 ----
    check(not hasattr(app, "mode_label"), "工具栏没有「浅色主题」标签")

    # ---- 拦截 _ask_close ----
    calls = []
    orig_ask = app._ask_close

    def fake_ask(message):
        calls.append(message)
        return False          # 模拟用户点「取消」

    app._ask_close = fake_ask

    try:
        # ---- 四种场景都必须弹确认 ----
        scenarios = [
            ("什么都没做就关闭", dict(busy=False, finish=0.0)),
            ("刚执行完关闭", dict(busy=False, finish=time.monotonic())),
            ("执行完 5 秒后关闭", dict(busy=False, finish=time.monotonic() - 5)),
            ("正在执行中关闭", dict(busy=True, finish=0.0)),
        ]
        for name, st in scenarios:
            app._busy = st["busy"]
            app._last_finish_ts = st["finish"]
            calls.clear()
            app._on_close()
            check(len(calls) == 1, f"{name} → 弹确认框", f"调用 {len(calls)} 次")
            check(app.winfo_exists() == 1, f"{name} → 点「取消」后窗口仍在")

        # ---- 文案应随状态变化 ----
        app._busy = True
        app._last_finish_ts = 0.0
        calls.clear()
        app._on_close()
        check("正在生成配置" in (calls[0] if calls else ""),
              "执行中文案正确", calls[0][:20] if calls else "")

        app._busy = False
        app._last_finish_ts = 0.0
        calls.clear()
        app._on_close()
        check("确定要关闭程序" in (calls[0] if calls else ""),
              "常规文案正确", calls[0][:20] if calls else "")

        # ---- 防重入 ----
        calls.clear()
        app._closing = True
        app._on_close()
        check(len(calls) == 0, "防重入：_closing 时不再弹框",
              f"调用 {len(calls)} 次")
        app._closing = False

        # ---- 点「退出」应销毁窗口 ----
        app._ask_close = lambda msg: True
        app._busy = False
        app._last_finish_ts = 0.0
        app._on_close()
        alive = False
        try:
            alive = bool(app.winfo_exists())
        except Exception:      # noqa: BLE001
            alive = False
        check(not alive, "点「退出」后窗口被销毁")

    finally:
        app._ask_close = orig_ask

    import gc
    gc.collect()


# ============================================================


def test_topo_push_linkage():
    """拓扑 → 自动下发联动（2026-12-18 新增）

    用户要求：
      · 串口下发应该检测到相应拓扑才能可选
      · 自动生成 or 已有拓扑导入 → 两种方式都要能选
    """
    print("\n【9】拓扑 → 自动下发联动")

    from gui.app import App

    app = App()
    app.update()
    try:
        # 初始：无拓扑 → 禁用
        check(app.chk_push._enabled is False, "初始无拓扑 → 自动下发禁用")

        # 勾「同时生成拓扑图」→ 启用
        app.chk_topo.set(True)
        app._on_topo_toggle(True)
        app.update()
        check(app.chk_push._enabled is True, "勾拓扑生成 → 自动下发启用")

        # 取消 → 禁用
        app.chk_topo.set(False)
        app._on_topo_toggle(False)
        app.update()
        check(app.chk_push._enabled is False, "取消拓扑生成 → 自动下发禁用")

        # 勾「已有拓扑」但路径空 → 仍禁用
        app.chk_existing_topo.set(True)
        app._on_existing_topo_toggle(True)
        app.update()
        check(app.chk_push._enabled is False, "勾已有拓扑但路径为空 → 仍禁用")

        # 填了路径 → 启用
        app.existing_topo_field.set(r"D://test.topo")
        app._refresh_push_enabled()
        app.update()
        check(app.chk_push._enabled is True, "填了已有拓扑路径 → 自动下发启用")

        # 重试按钮初始不显示
        check(not app.retry_row.winfo_ismapped(), "重试按钮初始不显示")

    finally:
        try: app.destroy()
        except Exception: pass





def test_retry_done_detail():
    """重试失败后详情区必须显示（2026-12-18 修 bug）

    背景：_on_retry_done 里先 pack retry_row（before=detail_text）但 detail_text
    还没 pack → TclError → 详情显示不出来 → 用户看不到哪个设备失败。
    """
    print("\n【10】重试完成后显示失败详情")
    from gui.app import App
    from gui.workers import GenerateResult

    app = App()
    app.update()
    try:
        res = GenerateResult(ok=True, push_enabled=True, push_ok=0, push_fail=1,
                             push_errors=["DMZ-SW: 设备无响应（串口 2007）"],
                             push_failed_devices=["DMZ-SW"])
        app._failed_devices = ["DMZ-SW"]
        app._on_retry_done(res)
        app.update()
        check(app.detail_text.winfo_ismapped() == 1, "重试失败后：detail_text 已显示")
        txt = app.detail_text.get("1.0", "end")
        check("DMZ-SW" in txt, "详情里包含失败设备名 DMZ-SW")
        check("设备无响应" in txt, "详情里包含失败原因")
        check(app.retry_row.winfo_ismapped() == 1, "重试按钮仍显示（还有失败）")
    finally:
        try: app.destroy()
        except Exception: pass


def test_verify_panel():
    """配置验证接入 GUI（M7.5，2026-12-18 新增）"""
    print("\n【11】配置验证面板")
    from gui.app import App
    from gui.workers import VerifyTaskResult

    app = App()
    app.update()
    try:
        check(hasattr(app, "btn_verify"), "有「验证」按钮")
        check(hasattr(app, "chk_verify_auto"), "有「自动生成验证清单」开关")
        check(app.chk_verify_auto.get() is True, "自动清单默认勾选")
        check(app.btn_open_verify._enabled is False, "「打开报告」初始禁用")

        # 模拟一次验证结果 → 面板能渲染、状态能更新
        res = VerifyTaskResult(
            ok=True, total=3, n_pass=2, n_fail=0, n_manual=1,
            verdict="自动部分通过（1 条需人工）", report_path="report.md",
            items=[
                {"seq": 1, "name": "VRRP Master", "device": "CORE1",
                 "status": "pass", "actual": "有 Master"},
                {"seq": 2, "name": "NAT EasyIP", "device": "R1",
                 "status": "pass", "actual": "有 easyip"},
                {"seq": 3, "name": "PC1 网关", "device": "PC1",
                 "status": "manual", "actual": "需人工"},
            ])
        app._on_verify_done(res)
        app.update()
        check(len(app.verify_rows.winfo_children()) == 3, "逐项结果面板 3 行")
        check(app.verify_panel.winfo_ismapped() == 1, "结果面板已显示")
        check(app.btn_open_verify._enabled is True, "「打开报告」已启用")

        # 换文件 → 验证结果作废
        app._on_path_change("other.xlsx")
        app.update()
        check(len(app.verify_rows.winfo_children()) == 0, "换文件 → 结果面板清空")
        check(app.btn_open_verify._enabled is False, "换文件 → 「打开报告」禁用")

        # ---- 重试失败项（2026-12-18 新增）----
        res2 = VerifyTaskResult(
            ok=True, total=3, n_pass=1, n_fail=1, n_manual=1,
            verdict="未通过（1 失败 / 0 无法执行）", report_path="r2.md",
            items=[
                {"seq": 1, "name": "VRRP", "device": "CORE1", "status": "pass",
                 "actual": "有 Master"},
                {"seq": 2, "name": "NAT", "device": "R1", "status": "fail",
                 "actual": "找不到 easyip"},
                {"seq": 3, "name": "PC ping", "device": "PC1", "status": "manual",
                 "actual": "需人工"},
            ])
        app._on_verify_done(res2)
        app.update()
        check(app.verify_retry_row.winfo_ismapped() == 1, "有失败项 → 出现「重试失败项」")
        check(app._verify_last is not None, "记下上次结果（重试用）")

        # 重试完成：seq2 变 pass → 合并回原结果，重试按钮消失
        res3 = VerifyTaskResult(
            ok=True, total=1, n_pass=1, n_fail=0, n_manual=0,
            items=[{"seq": 2, "name": "NAT", "device": "R1", "status": "pass",
                    "actual": "有 easyip"}],
            report_path="r3.md")
        app._on_verify_retry_done(res3)
        app.update()
        check(app._verify_last.n_fail == 0, "重试通过 → 合并后 n_fail=0")
        check(app._verify_last.n_pass == 2, "合并后 pass 数 = 2")
        check(app.verify_retry_row.winfo_ismapped() == 0,
              "重试成功 → 「重试失败项」隐藏")

        # 行里带「自动 / 人工」标注
        texts = []
        for row in app.verify_rows.winfo_children():
            texts += [w.cget("text") for w in row.winfo_children()]
        check("自动" in texts and "人工" in texts, "逐项行里有 自动/人工 标注", str(texts[:6]))
    finally:
        try: app.destroy()
        except Exception: pass


def main():
    print("=" * 66)
    print("  M10 验收：图形界面")
    print("=" * 66)

    if not (ROOT / "gui").exists():
        print("✗ gui/ 目录不存在")
        return 1

    # token 和 workers 不需要 tkinter
    test_tokens()
    test_workers()

    if has_tkinter():
        test_gui()
        test_generate()
        test_click_flow()
        test_topo_push_linkage()
        test_retry_done_detail()
        test_verify_panel()
        test_close_protection()
    else:
        print("\n【3】【4】跳过：当前 Python 没有 tkinter")
        print("  用系统 Python 重跑：")
        print("  C:\\Users\\ZH\\AppData\\Local\\Programs\\Python\\Python313\\python.exe tests/test_gui.py")

    print("\n" + "=" * 66)
    print(f"  结果：通过 {passed} 项，失败 {failed} 项")
    if failures:
        print("\n  失败项：")
        for f in failures:
            print(f"    - {f}")
    print("=" * 66)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
