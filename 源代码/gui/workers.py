"""后台任务封装

职责边界（重要）
================
本模块**只调用 core / generators 的公开函数**，不含任何业务逻辑。
所有业务判断都在 core 里，这里只负责：
    1. 把耗时操作放到后台线程（避免界面卡死）
    2. 把结果/进度/错误通过回调送回主线程

为什么必须后台执行
------------------
读 Excel + 校验 16 台设备 + 生成 9 份配置，视机器性能约 0.5~2 秒。
在 Tkinter 主线程里做这件事，界面会白屏卡住，用户以为程序死了。
"""

from __future__ import annotations

import queue
import threading
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, List, Optional

from gui import app_dir, resource_root


# 消息类型

@dataclass
class TaskMessage:
    """后台线程 → 主线程的一条消息"""
    kind: str                       # "progress" | "done" | "error" | "stage"
    text: str = ""
    payload: Any = None
    error: Optional[BaseException] = None


class TaskRunner:
    """在后台线程跑函数，结果通过队列送回主线程

    用法：
        runner = TaskRunner(root)
        runner.run(my_func, arg1, arg2, on_done=callback, on_error=callback)
        # 内部用 root.after 轮询队列，所有回调都在主线程执行
    """

    def __init__(self, root, interval_ms: int = 60):
        self.root = root
        self.interval = interval_ms
        self._queue: "queue.Queue[TaskMessage]" = queue.Queue()
        self._busy = False
        self._stopped = False
        self._after_id: Optional[str] = None
        self._on_progress: Optional[Callable[[str], None]] = None
        self._on_done: Optional[Callable[[Any], None]] = None
        self._on_error: Optional[Callable[[BaseException, str], None]] = None
        self._on_stage: Optional[Callable[[str, str], None]] = None
        self._poll()

# 对外

    @property
    def busy(self) -> bool:
        return self._busy

    def run(
        self,
        func: Callable[..., Any],
        *args,
        on_progress: Optional[Callable[[str], None]] = None,
        on_done: Optional[Callable[[Any], None]] = None,
        on_error: Optional[Callable[[BaseException, str], None]] = None,
        on_stage: Optional[Callable[[str, str], None]] = None,
        **kwargs,
    ) -> bool:
        """启动后台任务。若已有任务在跑，返回 False"""
        if self._busy:
            return False

        self._busy = True
        self._on_progress = on_progress
        self._on_done = on_done
        self._on_error = on_error
        self._on_stage = on_stage

        def report(text: str) -> None:
            """供被调用函数内部上报进度"""
            self._queue.put(TaskMessage(kind="progress", text=text))

        def stage_report(dev: str, st: str) -> None:
            """供被调用函数内部上报「设备阶段」（实时进度）"""
            self._queue.put(TaskMessage(kind="stage", text=f"{dev}|{st}"))

        def worker() -> None:
            try:
                result = func(*args, progress=report, push_stage=stage_report, **kwargs)
                self._queue.put(TaskMessage(kind="done", payload=result))
            except BaseException as exc:            # noqa: BLE001 后台线程必须兜住一切
                detail = traceback.format_exc()
                self._queue.put(TaskMessage(
                    kind="error", error=exc, text=detail))

        threading.Thread(target=worker, daemon=True).start()
        return True

# 内部

    def stop(self) -> None:
        """停止轮询（关窗时调用，避免访问已销毁的窗口导致崩溃）"""
        self._stopped = True
        if self._after_id is not None:
            try:
                self.root.after_cancel(self._after_id)
            except Exception:      # noqa: BLE001
                pass
            self._after_id = None

    def _poll(self) -> None:
        """在主线程轮询队列（Tk 的 after 保证在主线程执行）

        注意：窗口销毁后不能再调 after，否则会抛
        'invalid command name xxx_poll' 并导致 Tcl_AsyncDelete 崩溃。
        """
        if self._stopped:
            return

        # 窗口已销毁？直接退出循环
        try:
            if not self.root.winfo_exists():
                self._stopped = True
                return
        except Exception:          # noqa: BLE001
            self._stopped = True
            return

        try:
            while True:
                msg = self._queue.get_nowait()
                self._dispatch(msg)
        except queue.Empty:
            pass
        except Exception:          # noqa: BLE001
            pass

        if self._stopped:
            return
        try:
            self._after_id = self.root.after(self.interval, self._poll)
        except Exception:          # noqa: BLE001
            self._stopped = True

    def _dispatch(self, msg: TaskMessage) -> None:
        if msg.kind == "progress":
            if self._on_progress:
                self._on_progress(msg.text)
        elif msg.kind == "done":
            self._busy = False
            if self._on_done:
                self._on_done(msg.payload)
        elif msg.kind == "error":
            self._busy = False
            if self._on_error:
                self._on_error(msg.error, msg.text)
        elif msg.kind == "stage":
            if self._on_stage:
                try:
                    dev, st = msg.text.split("|", 1)
                except ValueError:
                    dev, st = msg.text, ""
                self._on_stage(dev, st)


# 具体任务（只调核心公开函数）

@dataclass
class ValidateResult:
    """校验结果"""
    ok: bool = False
    device_count: int = 0
    interface_count: int = 0
    vlan_count: int = 0
    terminal_count: int = 0
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    elapsed: float = 0.0


@dataclass
class GenerateResult:
    """生成结果"""
    ok: bool = False
    out_dir: str = ""
    cfg_count: int = 0
    txt_count: int = 0
    topo_path: str = ""
    warnings: List[str] = field(default_factory=list)
    elapsed: float = 0.0
# 自动下发（M5，新增）
    push_enabled: bool = False
    push_ok: int = 0
    push_fail: int = 0
    push_skip: int = 0
    push_errors: List[str] = field(default_factory=list)
    push_failed_devices: List[str] = field(default_factory=list)   # 失败的设备名（重试用）
    push_out_dir: str = ""                                        # txt 所在目录（重试用）
    push_results: List[dict] = field(default_factory=list)        # [{device, ok, error, elapsed}] 面板用


def task_open_template(template_name: str = "") -> str:
    """用模板新建：把「空白模板」生成到 <包>/方案/ 下并返回路径。

    模板来自 make_template.create_workbook（18 Sheet，带下拉/示例/说明）。
    文件名默认「网络配置模板_<时间>.xlsx」，避免覆盖已有文件。
    """
    import time

    from make_template import create_workbook

    out_dir = app_dir() / "方案"
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = template_name or time.strftime("网络配置模板_%Y%m%d_%H%M%S")
    out = out_dir / f"{stem}.xlsx"
    create_workbook(out)
    return str(out)


def task_validate(excel_path: str, progress: Callable[[str], None],
                  push_stage: Callable[[str, str], None] = lambda dev, st: None) -> ValidateResult:
    """读取 + 校验（M1）

    只调用：
        core.excel_reader.read_excel()
        core.validator.validate()
    """
    import time

    from core.excel_reader import read_excel
    from core.validator import validate

    res = ValidateResult()
    t0 = time.time()

    progress("正在读取 Excel…")
    model = read_excel(excel_path)

    progress("正在校验…")
    validate(model)

    res.device_count = len(model.devices)
    res.interface_count = len(model.interfaces)
    res.vlan_count = len(model.vlans)
    res.terminal_count = len(model.terminals)
    res.errors = [
        f"【{e.sheet}】第 {e.row} 行 {e.column}：{e.message}"
        + (f"\n    建议：{e.suggestion}" if getattr(e, "suggestion", "") else "")
        for e in model.errors
    ]
    res.ok = len(res.errors) == 0
    res.elapsed = time.time() - t0
    return res


def task_generate(
    excel_path: str,
    out_dir: str,
    make_topo: bool = False,
    topo_path: str = "",
    push: bool = False,
    existing_topo: str = "",
    progress: Callable[[str], None] = lambda s: None,
    push_stage: Callable[[str, str], None] = lambda dev, st: None,
) -> GenerateResult:
    """生成配置（M2 + M3，可选 M4）

    只调用：
        core.excel_reader.read_excel()
        core.validator.validate()
        generators.registry.generate_all() / write_outputs()
        topo_generator.generate_topo()           ← 可选，懒加载
    """
    import time

    from core.excel_reader import read_excel
    from core.validator import validate
    from generators.registry import generate_all, write_outputs

    res = GenerateResult()
    t0 = time.time()

    progress("读取 Excel…")
    model = read_excel(excel_path)

    progress("校验…")
    validate(model)
    if model.errors:
        res.warnings = [f"{e.sheet} 第{e.row}行：{e.message}" for e in model.errors[:5]]
        res.elapsed = time.time() - t0
        return res

    # 用户指出：每套配置方案应该有自己的文件夹（避免多方案混在一起）
    # -> 方案名 = Excel 文件名去扩展名（如 测试数据.xlsx -> 测试数据）
    # -> output/cfg/<方案名>/、output/txt/<方案名>/
    plan_name = Path(excel_path).stem

    progress("生成网络设备配置…")
    results = generate_all(model, str(resource_root()))

    progress("写出 cfg / txt…")
    written = write_outputs(results, out_dir, plan_name=plan_name)
    res.cfg_count = len(written)
    res.txt_count = len(written)
    res.out_dir = str(Path(out_dir).resolve())

    # 收集生成期警告
    for r in results:
        for w in r.warnings:
            res.warnings.append(f"{r.device}: {w}")

# 可选：生成拓扑图
    if make_topo:
        progress("生成拓扑图（可选）…")
        try:
            from topo_generator import generate_topo

            # 用户指出：每个拓扑应有与其同名的文件夹 ——
            # output/topo/<拓扑名>/<拓扑名>.topo
            # （eNSP 打开 .topo 时会在同目录建 UUID 文件夹存设备配置；
            # 有了同名文件夹，eNSP 产生的那些 UUID 目录就不会和其它拓扑混在一起）
            if topo_path:
                target = Path(topo_path)
                # 用户指定路径：如果是文件 -> 在它旁边建同名文件夹
                # （但如果已经在同名文件夹里，不要嵌套：网络拓扑/网络拓扑.topo）
                if (target.suffix.lower() == ".topo"
                        and target.parent.name != target.stem):
                    target = target.parent / target.stem / target.name
            else:
                # 修正：默认拓扑名回到「网络拓扑」（不是方案名）
                # -> output/topo/网络拓扑/网络拓扑.topo（与拓扑同名的文件夹）
                # 用户若在 GUI 里填了自定义路径（如 示例方案_网络拓扑\...），
                # 上面的 topo_path 分支会用它，不覆盖用户命名。
                stem = "网络拓扑"
                target = Path(out_dir) / "topo" / stem / f"{stem}.topo"
            path, plan, warns = generate_topo(model, str(target))
            res.topo_path = str(Path(path).resolve())
            res.warnings.extend(warns)
        except Exception as exc:                     # noqa: BLE001
            # 拓扑是可选功能，失败不影响 cfg/txt
            res.warnings.append(f"拓扑生成失败（不影响配置文件）：{exc}")

# 可选：自动下发（M5，新增）
    if push:
        res.push_enabled = True

        # 校验已有拓扑：设备名在 Excel 和 .topo 里必须对得上（提示不一致）
        if existing_topo:
            try:
                from core.topo_editor import TopoEditor
                ed = TopoEditor(existing_topo).load()
                topo_names = set(ed.devices.keys())
                excel_net = {d.name for d in model.devices if d.model not in ("PC", "Server")}
                missing = sorted(excel_net - topo_names)
                if missing:
                    msg = f"拓扑里缺少这些设备：{', '.join(missing)}"
                    res.push_errors.append(msg)
                    progress(msg)
            except Exception as exc:                 # noqa: BLE001
                res.push_errors.append(f"拓扑文件读取失败：{exc}")

        progress("自动下发到 eNSP 设备…")
        try:
            from pusher.pusher import push_all

            txt_dir = Path(out_dir) / "txt" / plan_name
            # 不再硬编码密码 —— push_all 会优先用
            # Excel「设备清单」里每台设备的「登录账号 / 登录密码」。
            # 这里只把全局参数留空。
            rep = push_all(
                model, txt_dir,
                max_workers=4,
                log=progress,
                on_stage=push_stage,
            )
            res.push_ok = rep.n_ok
            res.push_fail = rep.n_fail
            res.push_skip = len(rep.skipped)
            res.push_out_dir = str(txt_dir)
            for r in rep.results:
                res.push_results.append({
                    "device": r.device, "ok": r.ok,
                    "error": r.error or "", "elapsed": r.elapsed,
                })
                if not r.ok:
                    res.push_errors.append(f"{r.device}: {r.error}")
                    res.push_failed_devices.append(r.device)
            for name, reason in rep.skipped:
                res.push_errors.append(f"{name}: 跳过（{reason}）")
        except Exception as exc:                     # noqa: BLE001
            res.push_errors.append(f"下发异常：{exc}")

    res.ok = res.cfg_count > 0
    res.elapsed = time.time() - t0
    return res


def task_retry_push(
    excel_path: str,
    out_dir: str,
    devices: List[str],
    progress: Callable[[str], None] = lambda s: None,
    push_stage: Callable[[str, str], None] = lambda dev, st: None,
) -> GenerateResult:
    """只对**下发失败的设备**重新下发（2026-12-18 新增）

    用户要求：「配置下发失败后，要有操作空间 —— 加重试按钮，只对下发失败的重试」

    重试策略（“先清除已成功的部分，再重新下发”）：
      · 设备在下发时机里失败了（可能已配了一半）→ 配置状态是「半成品」
      · VRP 没有"一键清空当前配置"的命令（reset saved-configuration 只是清下次启动的）
      · 所以用「**幂等重发**」：从用户视图重新发一遍全部命令
        - ip address 报 already exists → 自动 undo ip address + 重发（已实现）
        - add interface 报 has been added → 自动 undo add interface + 重发（已实现）
      · 之前成功的设备**不动**
    """
    import time

    from core.excel_reader import read_excel

    res = GenerateResult()
    res.push_enabled = True
    t0 = time.time()

    progress("读取 Excel…")
    model = read_excel(excel_path)

    # txt 在 output/txt/<方案名>/ 下（方案名 = Excel 文件名去扩展名）
    txt_dir = Path(out_dir) / "txt" / Path(excel_path).stem
    res.push_out_dir = str(txt_dir)
    if not txt_dir.exists():
        res.push_errors.append(f"找不到 txt 目录：{txt_dir}")
        res.elapsed = time.time() - t0
        return res

    progress(f"重试下发：{', '.join(devices)}…")
    try:
        from pusher.pusher import push_all

        rep = push_all(
            model, txt_dir,
            only=list(devices),
            max_workers=4,
            log=progress,
            on_stage=push_stage,
        )
        res.push_ok = rep.n_ok
        res.push_fail = rep.n_fail
        res.push_skip = len(rep.skipped)
        for r in rep.results:
            res.push_results.append({
                "device": r.device, "ok": r.ok,
                "error": r.error or "", "elapsed": r.elapsed,
            })
            if not r.ok:
                # 失败的详细原因写进 push_errors（含 error_detail）
                msg = f"{r.device}: {r.error}"
                if getattr(r, "error_detail", ""):
                    msg += f" —— {r.error_detail}"
                res.push_errors.append(msg)
                res.push_failed_devices.append(r.device)
            # 成功的不放进 push_errors（详情区只显示失败原因）
    except Exception as exc:                     # noqa: BLE001
        res.push_errors.append(f"重试异常：{exc}")

    res.ok = True
    res.elapsed = time.time() - t0
    return res




def _filter_verifies(model, seqs=None):
    """只留下指定 seq 的验证项（重试失败项用）；seqs=None 则不变"""
    if not seqs:
        return model.verifies
    want = set(seqs)
    return [v for v in model.verifies if getattr(v, "seq", None) in want]


def _run_verify_task(model, excel_path, plan_dir, plan_name, seqs,
                     progress, push_stage, on_item, res):
    """task_verify / task_verify_retry 共用的一轮执行"""
    import time

    from verifier.report import build_checklist_md, build_report_md
    from verifier.runner import run_verifies

    items = _filter_verifies(model, seqs)
    model.verifies = items

    res.total = len(items)
    if not items:
        res.errors.append("没有可验证的项（Excel 验证清单为空，自动建议也推不出来）")
        return res

    plan_dir.mkdir(parents=True, exist_ok=True)
    (plan_dir / "验证清单.md").write_text(
        build_checklist_md(model, plan_name), encoding="utf-8")

    progress(f"共 {len(items)} 项，开始验证…")

    def _item_cb(r):
        d = {"seq": r.seq, "name": r.name, "device": r.device,
             "status": r.status, "actual": r.actual}
        res.items.append(d)
        try:
            on_item(d)
        except Exception:      # noqa: BLE001
            pass

    results = run_verifies(model, progress=progress,
                           on_item=_item_cb, on_stage=push_stage)

    # 证据存档（每条结果一个 txt）—— 放「缓存」目录（可删，不占 output 产物区）
    from gui import app_cache_dir
    ev_dir = app_cache_dir() / f"{plan_name}_evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)
    for r in results:
        safe_dev = r.device.replace("/", "_").replace("\\", "_")
        ev_name = f"#{r.seq}_{r.name}_{safe_dev}.txt".replace(" ", "_").replace("/", "_")
        head = (f"# #{r.seq} {r.name}\n# 设备：{r.device}\n# 命令：{r.command}\n"
                f"# 判定规则：{r.rule}\n# 结果：{r.status}\n# 说明：{r.actual}\n"
                f"{'='*60}\n")
        (ev_dir / ev_name).write_text(head + (r.output or ""), encoding="utf-8")

    report_path = plan_dir / "验证报告.md"
    report_path.write_text(build_report_md(results, plan_name), encoding="utf-8")

    res.n_pass = sum(1 for r in results if r.status == "pass")
    res.n_fail = sum(1 for r in results if r.status == "fail")
    res.n_manual = sum(1 for r in results if r.status == "manual")
    res.n_error = sum(1 for r in results if r.status == "error")
    res.report_path = str(report_path)
    res.checklist_path = str(plan_dir / "验证清单.md")

    if res.n_fail or res.n_error:
        res.verdict = f"未通过（{res.n_fail} 失败 / {res.n_error} 无法执行）"
    elif res.n_manual:
        res.verdict = f"自动部分通过（{res.n_manual} 条需人工）"
    else:
        res.verdict = "全部通过"
    res.ok = True
    return res


# M7.5 验证

@dataclass
class VerifyTaskResult:
    """验证任务结果（GUI 用）"""
    ok: bool = False
    total: int = 0
    n_pass: int = 0
    n_fail: int = 0
    n_manual: int = 0
    n_error: int = 0
    verdict: str = ""
    report_path: str = ""
    checklist_path: str = ""
    items: List[dict] = field(default_factory=list)   # [{seq,name,device,status,actual}]
    errors: List[str] = field(default_factory=list)
    elapsed: float = 0.0


def task_verify(
    excel_path: str,
    out_dir: str = "",
    auto: bool = True,
    progress: Callable[[str], None] = lambda s: None,
    push_stage: Callable[[str, str], None] = lambda dev, st: None,
    on_item: Callable[[dict], None] = lambda it: None,
) -> VerifyTaskResult:
    """跑 M7 验证（M7.5：支持从 Excel 自动推清单）

    auto=True  → 用 suggest_verifies(model) 从配置推清单
                 （Excel 的验证清单 Sheet 为空时也能跑）
    auto=False → 用 Excel 里手填的验证清单
    """
    import time

    from core.excel_reader import read_excel
    from verifier.suggest import suggest_verifies

    res = VerifyTaskResult()
    t0 = time.time()

    progress("读取 Excel…")
    model = read_excel(excel_path)

    if auto:
        model.verifies = suggest_verifies(model)

    plan_name = Path(excel_path).stem
    plan_dir = (Path(out_dir) if out_dir else
                app_dir() / "output") / plan_name

    _run_verify_task(model, excel_path, plan_dir, plan_name, None,
                     progress, push_stage, on_item, res)
    res.elapsed = time.time() - t0
    return res


def task_verify_retry(
    excel_path: str,
    out_dir: str = "",
    auto: bool = True,
    seqs: List[int] = None,
    progress: Callable[[str], None] = lambda s: None,
    push_stage: Callable[[str, str], None] = lambda dev, st: None,
    on_item: Callable[[dict], None] = lambda it: None,
) -> VerifyTaskResult:
    """只重跑指定 seq 的验证项（2026-12-18 新增）

    跟「重试失败设备」一个思路：不推翻已经过的项，只把上次失败
    的那几条再跑一遍。
    """
    import time

    from core.excel_reader import read_excel
    from verifier.suggest import suggest_verifies

    res = VerifyTaskResult()
    t0 = time.time()

    progress("读取 Excel…")
    model = read_excel(excel_path)

    if auto:
        model.verifies = suggest_verifies(model)

    plan_name = Path(excel_path).stem
    plan_dir = (Path(out_dir) if out_dir else
                app_dir() / "output") / plan_name

    _run_verify_task(model, excel_path, plan_dir, plan_name, seqs,
                     progress, push_stage, on_item, res)
    res.elapsed = time.time() - t0
    return res
