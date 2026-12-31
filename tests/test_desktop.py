"""Actual Tk event-loop acceptance, including responsiveness and the six-row workflow."""

import json
import os
from pathlib import Path
import socket
from threading import Event, get_ident
from time import perf_counter, sleep
import tkinter as tk

import pyarrow.parquet as pq
import pytest

from datascope.desktop import Desktop
from datascope.file_paths import native_path
from datascope.models import ReviewState
from datascope.workspace import Workspace, workspace_lock

pytestmark = pytest.mark.desktop


def pump(root, predicate, timeout=10):
    expires = perf_counter() + timeout
    while perf_counter() < expires:
        root.update()
        if predicate():
            return
        sleep(0.007)
    pytest.fail("Tk event loop did not reach the expected state")


def desktop(data_root, visible=False):
    import gc
    gc.collect()  # Collect retired Tcl variables on the main thread.
    root = tk.Tk()
    if not visible:
        root.withdraw()
    failures = []
    root.report_callback_exception = lambda *details: failures.append(details)
    app = Desktop(root, lambda: Workspace(data_root))
    pump(root, lambda: app.pending is None)
    assert not failures
    assert app.workspace is not None
    return root, app, failures


def dashboard_values(app):
    from datascope.models import RuleCode
    s = app.results.summary
    labels = [app.chart.itemcget(item, "text") for item in app.chart.find_all() if app.chart.type(item) == "text"]
    assert f"共检查 {s.checked_rows} 行" in labels
    assert str(s.checked_rows - s.issue_row_count) in labels
    return [s.checked_rows, s.finding_count, s.issue_row_count, *(s.counts_by_rule[k] for k in RuleCode)]


def choose_row(root, app, row):
    app.table.selection_set(str(row))
    app.table.event_generate("<<TreeviewSelect>>")
    pump(root, lambda: app.detail is not None and app.detail.source_row == row and app.pending is None)


def save(root, app, row, state, reason=""):
    choose_row(root, app, row)
    app.review_state.set(state)
    app.review_reason.set(reason)
    app.save_button.invoke()
    pump(root, lambda: app.pending is None and "决定已保存" in app.status.get())


def test_desktop_end_to_end_background_checks_and_restart(tmp_path, monkeypatch):
    from tkinter import filedialog, messagebox

    demo = Path(__file__).resolve().parents[1] / "demo" / "datascope-demo.parquet"
    sample_table = pq.read_table(demo)
    sample_file = tmp_path / "本地样例.parquet"
    sample_file.write_bytes(demo.read_bytes())
    target = tmp_path / "output"
    target.mkdir()
    errors, infos = [], []
    allowed, started = Event(), Event()
    main_thread = get_ident()
    heartbeat = []

    def disallow_network(*args, **kwargs):
        pytest.fail("The local GUI workflow attempted a network connection")

    monkeypatch.setattr(socket.socket, "connect", disallow_network)
    monkeypatch.setattr(socket, "create_connection", disallow_network)
    monkeypatch.setattr(filedialog, "askopenfilename", lambda **kwargs: str(sample_file))
    monkeypatch.setattr(filedialog, "askdirectory", lambda **kwargs: str(target))
    monkeypatch.setattr(messagebox, "showerror", lambda title, text, **kwargs: errors.append(text))
    monkeypatch.setattr(messagebox, "showinfo", lambda title, text, **kwargs: infos.append(text))
    answer = iter((False, True))
    monkeypatch.setattr(messagebox, "askokcancel", lambda *args, **kwargs: next(answer))

    screenshot = os.getenv("DATASCOPE_SCREENSHOT")
    root, app, callbacks = desktop(tmp_path / "app", visible=bool(screenshot))
    start = perf_counter()
    try:
        app.import_button.invoke()
        pump(root, lambda: app.dataset is not None and app.pending is None)
        app.mode.current(0)  # Preserve the original three-rule acceptance case.
        original_check = app.workspace.checker.run_checks

        def delayed_check(dataset_id):
            assert get_ident() != main_thread
            started.set()
            assert allowed.wait(5), "Tk did not advance while the worker was pending"
            return original_check(dataset_id)

        monkeypatch.setattr(app.workspace.checker, "run_checks", delayed_check)
        app.check_button.invoke()
        pump(root, started.is_set)
        root.after(15, lambda: heartbeat.append("GUI responded"))
        pump(root, lambda: bool(heartbeat))
        assert app.pending is not None and not app.pending.done()
        allowed.set()
        pump(root, lambda: app.results is not None and app.pending is None)
        assert dashboard_values(app) == [6, 6, 5, 2, 2, 2]
        assert app.table.get_children() == ("2", "3", "4", "5", "6")
        assert app.reason_entry.instate(("disabled",))
        assert "选择异常行" in app.reason_help.get()
        choose_row(root, app, 5)
        assert app.photo is not None
        assert app.reason_entry.instate(("disabled",))
        assert "选择「排除」" in app.reason_help.get()
        exclude = next(radio for radio in app.radios if radio.cget("value") == ReviewState.EXCLUDED)
        exclude.invoke()
        assert app.reason_entry.instate(("!disabled",))
        assert "保存决定" in app.reason_help.get()
        app.reason_entry.insert(0, "　 ")
        assert app.review_reason.get() == "　 "
        app.save_button.invoke()
        pump(root, lambda: bool(errors) and app.pending is None)
        assert "非空白理由" in errors[0]
        app.filter_choice.set("状态 · 待定")
        app.apply_filter()
        pump(root, lambda: app.pending is None)
        save(root, app, 3, ReviewState.EXCLUDED, "图片无法打开")
        assert not app.table.exists("3")
        app.filter_choice.set("全部异常")
        app.apply_filter()
        pump(root, lambda: app.pending is None)
        choose_row(root, app, 5)
        exclude.invoke()
        app.reason_entry.insert(0, "重复组保留第 4 行")
        app.save_button.invoke()
        pump(root, lambda: app.pending is None and "源行 5 的决定已保存" in app.status.get())
        save(root, app, 6, ReviewState.EXCLUDED, "文本与图片缺失")
        save(root, app, 4, ReviewState.RETAINED)
        if screenshot:
            from PIL import ImageGrab

            choose_row(root, app, 5)
            exclude.invoke()
            root.update_idletasks()
            ImageGrab.grab(window=root.winfo_id()).save(screenshot)
        app.export_button.invoke()
        pump(root, lambda: app.pending is None and app.status.get() == "已取消导出。")
        assert not list(target.iterdir())
        app.export_button.invoke()
        pump(root, lambda: app.output_directory is not None and app.pending is None)
        assert len(infos) == 1 and "两份" not in errors[0]
        outputs = sorted(app.output_directory.iterdir(), key=lambda path: path.suffix)
        assert [path.suffix for path in outputs] == [".html", ".json", ".parquet"]
        outputs = outputs[1:]
        audit = json.loads(native_path(outputs[0]).read_text(encoding="utf-8"))
        assert (audit["retained_rows"], audit["excluded_rows"], audit["pending_rows"]) == (3, 3, 1)
        with native_path(outputs[1]).open("rb") as stream:
            assert pq.read_table(stream).equals(sample_table.take([0, 1, 3]))
        elapsed = perf_counter() - start
        assert sample_file.read_bytes() == demo.read_bytes()
        app.log_button.invoke()
        pump(root, lambda: "条本地日志" in app.status.get())
        assert any(isinstance(child, tk.Toplevel) for child in root.winfo_children())
        assert not callbacks
    finally:
        allowed.set()
        app.close()
        if app.pending is not None:
            pump(root, lambda: app.pending is None)

    restarted, app2, callbacks2 = desktop(tmp_path / "app")
    try:
        assert app2.status.get().startswith("已恢复最近一次完整检查")
        choose_row(restarted, app2, 5)
        assert app2.review_state.get() == ReviewState.EXCLUDED
        assert app2.review_reason.get() == "重复组保留第 4 行"
        assert not callbacks2
    finally:
        app2.close()
    print(f"AC-008 Windows automated desktop elapsed: {elapsed:.3f} s (network connections blocked; no human pauses)")


@pytest.mark.parametrize(("filename", "row_count", "anomalies", "sample_id"), [
    ("datascope-clean-24.parquet", 24, [], "C001"),
    ("datascope-mixed-60.parquet", 60, [7, 14, 21, 28, 35, 36, 42, 56, 59, 60], "M001"),
])
def test_browse_normal_samples_in_saved_scan(tmp_path, filename, row_count, anomalies, sample_id):
    demo = Path(__file__).resolve().parents[1] / "demo" / filename
    data_root = tmp_path / "app"
    workspace = Workspace(data_root)
    dataset = workspace.importer.import_file(demo)
    summary = workspace.checker.run_checks(dataset.dataset_id)
    original_export = workspace.exporter.prepare_export(summary.scan_id)
    screenshot = os.getenv("DATASCOPE_NORMAL_SCREENSHOT") if not anomalies else None
    root, app, callbacks = desktop(data_root, visible=bool(screenshot))
    try:
        assert app.dataset is None
        assert app.results.summary.scan_id == summary.scan_id
        assert app.table.get_children() == tuple(map(str, anomalies))
        index = tuple(app.filter.cget("values")).index("正常样本")
        app.filter.current(index)
        app.filter.event_generate("<<ComboboxSelected>>")
        pump(root, lambda: app.pending is None and "正常样本" in app.list_label.get())
        expected = tuple(str(row) for row in range(1, row_count + 1) if row not in anomalies)
        assert app.table.get_children() == expected
        choose_row(root, app, 1)
        assert app.detail.issue is None
        assert app.detail.sample_id == sample_id and sample_id in app.detail_heading.get()
        assert "彩色几何拼花" in app.raw_text.get("1.0", "end")
        assert app.photo is not None
        assert app.save_button.instate(("disabled",))
        assert app.reason_entry.instate(("disabled",))
        assert all(radio.instate(("disabled",)) for radio in app.radios)
        if screenshot:
            from PIL import ImageGrab

            root.update_idletasks()
            assert app.photo.width() <= app.image.winfo_width()
            assert app.photo.height() <= app.image.winfo_height()
            ImageGrab.grab(window=root.winfo_id()).save(screenshot)
        app.filter.current(0)
        app.filter.event_generate("<<ComboboxSelected>>")
        pump(root, lambda: app.pending is None)
        assert app.table.get_children() == tuple(map(str, anomalies))
        assert app.detail is None and not callbacks
        plan = workspace.exporter.prepare_export(summary.scan_id)
        assert plan.exclusions == original_export.exclusions
        assert plan.pending_rows == original_export.pending_rows
    finally:
        app.close()


def test_workspace_prevents_second_instance(tmp_path):
    from datascope.errors import DataScopeError

    with workspace_lock(tmp_path):
        with pytest.raises(DataScopeError) as exc:
            with workspace_lock(tmp_path):
                pytest.fail("A second workspace unexpectedly acquired the same lock")
        assert exc.value.code == "APP_IN_USE"
    with workspace_lock(tmp_path):
        pass


def test_classroom_audit(tmp_path, monkeypatch):
    from hashlib import sha256
    from tkinter import filedialog, messagebox
    from PIL import ImageGrab

    source = Path(__file__).resolve().parents[1] / "demo" / "class-100.parquet"
    digest = sha256(source.read_bytes()).hexdigest()
    output = tmp_path / "class"
    output.mkdir()
    frames = os.getenv("DATASCOPE_CLASS")
    infos = []
    monkeypatch.setattr(filedialog, "askopenfilename", lambda **kw: str(source))
    monkeypatch.setattr(filedialog, "askdirectory", lambda **kw: str(output))
    monkeypatch.setattr(messagebox, "askokcancel", lambda *a, **kw: True)
    monkeypatch.setattr(messagebox, "showinfo", lambda title, text, **kw: infos.append(text))
    root, app, errors = desktop(tmp_path / "app", visible=bool(frames))

    def capture(name):
        if frames:
            root.update()
            sleep(.18)
            root.update()
            ImageGrab.grab(window=root.winfo_id()).save(Path(frames) / f"{name}.png")

    try:
        app.import_button.invoke()
        pump(root, lambda: app.pending is None)
        capture("import")
        app.check_button.invoke()
        pump(root, lambda: app.pending is None)
        assert dashboard_values(app) == [100, 4, 2, 1, 1, 2]
        capture("scan")
        app.filter_choice.set("正常样本")
        app.apply_filter()
        pump(root, lambda: app.pending is None)
        assert len(app.table.get_children()) == 98
        choose_row(root, app, 1)
        capture("normal")
        app.filter_choice.set("重复 ID")
        app.apply_filter()
        pump(root, lambda: app.pending is None)
        choose_row(root, app, 36)
        assert app.detail.sample_id == "D036" and app.photo
        capture("good")
        save(root, app, 36, ReviewState.RETAINED)
        choose_row(root, app, 37)
        assert app.detail.sample_id == "D036" and not app.photo
        assert "已复核 1/2" in app.balance.get()
        capture("bad")
        reason = "同 ID 的第 36 行图文完整，本行缺文本且图片损坏"
        next(r for r in app.radios if r.cget("value") == ReviewState.EXCLUDED).invoke()
        app.reason_entry.insert(0, reason)
        capture("reason")
        app.save_button.invoke()
        pump(root, lambda: app.pending is None)
        assert "预计导出 99 行" in app.balance.get()
        capture("saved")
        app.filter_choice.set("状态 · 排除")
        app.apply_filter()
        pump(root, lambda: app.pending is None)
        assert app.table.get_children() == ("37",) and "已复核 2/2" in app.balance.get()
        choose_row(root, app, 37)
        capture("filtered")
        app.export_button.invoke()
        pump(root, lambda: app.output_directory is not None and app.pending is None)
        report = json.loads(next(app.output_directory.glob("*.json")).read_text(encoding="utf8"))
        assert report["exclusions"] == [{"source_row": 37, "id": "D036", "reason": reason}]
        assert report["source_sha256"] == digest == sha256(source.read_bytes()).hexdigest()
        assert digest[:16] in infos[0] and report["pending_rows"] == 0
        expected = pq.read_table(source).take([i for i in range(100) if i != 36])
        with native_path(next(app.output_directory.glob("*.parquet"))).open("rb") as stream:
            assert pq.read_table(stream).equals(expected)
        assert not errors
        capture("export")
        if frames:
            (Path(frames) / "audit.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
    finally:
        app.close()



def test_grid_upgrade(tmp_path, monkeypatch):
    from tkinter import filedialog, messagebox, simpledialog
    from PIL import ImageGrab
    from datascope.models import ExtraRule
    from hashlib import sha256

    source = Path(__file__).resolve().parents[1] / "demo/grid-practice.parquet"
    target = tmp_path / "out"
    target.mkdir()
    capture = os.getenv("DATASCOPE_BEANS")
    note = "图片是拼花，描述为汽车 <script>x</script>"
    monkeypatch.setattr(filedialog, "askopenfilename", lambda **kw: str(source))
    monkeypatch.setattr(filedialog, "askdirectory", lambda **kw: str(target))
    monkeypatch.setattr(messagebox, "askokcancel", lambda *a, **kw: True)
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **kw: True)
    monkeypatch.setattr(messagebox, "showinfo", lambda *a, **kw: None)
    monkeypatch.setattr(simpledialog, "askstring", lambda *a, **kw: note)
    root, app, errors = desktop(tmp_path / "work", visible=bool(capture))
    try:
        app.import_button.invoke()
        pump(root, lambda: app.pending is None)
        app.check_button.invoke()
        pump(root, lambda: app.pending is None)
        s = app.results.summary
        assert (s.checked_rows, s.issue_row_count, s.finding_count) == (128, 9, 11)
        assert s.counts_by_rule[ExtraRule.DUPLICATE_IMAGE] == 4
        choose_row(root, app, 23)
        assert "23、24" in app.finding_reasons.get()
        if capture:
            root.update()
            sleep(.25)
            ImageGrab.grab(window=root.winfo_id()).save(Path(capture) / "grid.png")
        app.filter_choice.set("正常样本")
        app.apply_filter()
        pump(root, lambda: app.pending is None)
        choose_row(root, app, 1)
        assert app.flag_button.instate(("!disabled",))
        app.flag_button.invoke()
        pump(root, lambda: app.pending is None and app.detail and app.detail.issue)
        assert app.results.summary.issue_row_count == 10
        save(root, app, 1, ReviewState.EXCLUDED, "图文不符")
        other = Workspace(tmp_path / "work")
        assert other.checker.get_row_detail(s.scan_id, 1).issue.reason == "图文不符"
        app.export_button.invoke()
        pump(root, lambda: app.pending is None and app.output_directory is not None)
        directory = app.output_directory
        audit = json.loads(native_path(next(directory.glob("*.json"))).read_text(encoding="utf8"))
        html = native_path(directory / "audit.html").read_bytes()
        assert audit["html_sha256"] == sha256(html).hexdigest()
        assert audit["manual_flags"][0]["reason"] == note and audit["retained_rows"] == 127
        assert b"<script>" not in html and b"&lt;script&gt;" in html
        assert len(audit["rules"]) == 4
        app.flag_button.invoke()
        pump(root, lambda: app.pending is None and app.detail and not app.detail.issue)
        assert app.results.summary.issue_row_count == 9
        assert other.exporter.prepare_export(s.scan_id).excluded_rows == 0
        assert not errors
    finally:
        app.close()


def test_first_time_route(tmp_path, monkeypatch):
    from PIL import ImageGrab
    from tkinter import filedialog
    frames = os.getenv("DATASCOPE_FIRST")
    root, app, errors = desktop(tmp_path / "workspace", visible=bool(frames))

    def screenshot(name):
        if frames:
            root.update()
            sleep(.18)
            ImageGrab.grab(window=root.winfo_id()).save(Path(frames) / f"{name}.png")

    try:
        assert app.start_page.winfo_manager() and not app.work_area.winfo_manager()
        screenshot("WELCOME")
        app.start_page.secondary.invoke()
        pump(root, lambda: app.results is not None and app.pending is None)
        assert app.results.summary.checked_rows == 128
        assert app.work_area.winfo_manager() and not app.start_page.winfo_manager()
        app.next_button.invoke()
        pump(root, lambda: app.detail is not None and app.pending is None)
        assert app.detail.source_row == 6
        assert "只有空白字符" in app.raw_text.get("1.0", "end")
        screenshot("REVIEW")
        app.nav.home_button.invoke()
        assert app.start_page.winfo_manager()
        app.guide_button.invoke()
        assert app.work_area.winfo_manager() and app.detail.source_row == 6
        assert not app.reason_entry.winfo_manager()
        next(r for r in app.radios if r.cget("value") == ReviewState.EXCLUDED).invoke()
        assert app.reason_entry.winfo_manager()
        if frames:
            root.geometry("990x660")
            root.update()
            screenshot("SMALL_REVIEW")
            assert app.save_button.winfo_rooty() + app.save_button.winfo_height() <= root.winfo_rooty() + 660
        from tkinter import messagebox
        messages = []
        monkeypatch.setattr(messagebox, "showinfo", lambda title, text, **kw: messages.append(title))
        app.export_button.invoke()
        assert messages == ["请先保存决定"]
        save(root, app, 6, ReviewState.EXCLUDED, "文本为空")
        app.next_button.invoke()
        pump(root, lambda: app.detail is not None and app.detail.source_row == 11 and app.pending is None)
        source = Path(__file__).resolve().parents[1] / "demo/datascope-clean-24.parquet"
        monkeypatch.setattr(filedialog, "askopenfilename", lambda **kw: str(source))
        app.import_button.invoke()
        pump(root, lambda: app.pending is None)
        assert app.start_page.primary.cget("text") == "开始检查"
        app.start_page.primary.invoke()
        pump(root, lambda: app.pending is None)
        assert app.next_button.instate(("disabled",))
        assert app.results.summary.issue_row_count == 0
        assert not errors
    finally:
        app.close()


def test_visual_review(tmp_path, monkeypatch):
    from PIL import ImageGrab
    from tkinter import simpledialog
    from datascope.models import ExtraRule
    frames = os.getenv("DATASCOPE_COMPARE")
    root, app, errors = desktop(tmp_path / "visual", visible=bool(frames))
    def capture(widget, name):
        if frames:
            root.update()
            sleep(.2)
            ImageGrab.grab(window=widget.winfo_id()).save(Path(frames) / f"{name}.png")
    try:
        app.nav.samples_button.invoke()
        app.nav.compare_demo.invoke()
        pump(root, lambda: app.pending is None and app.detail and app.detail.source_row == 3)
        scan = app.results.summary
        assert scan.counts_by_rule[ExtraRule.SIMILAR] == 4
        assert scan.counts_by_rule[ExtraRule.DUPLICATE_IMAGE] == 2
        assert "文字不同" in app.table.item("3", "values")[1]
        capture(root, "COMPARE_HOME")
        app.compare_button.invoke()
        pump(root, lambda: app.pending is None)
        viewer = app.viewer
        assert viewer.different and viewer.photos[1][0].source_row == 4
        capture(viewer, "COMPARE_PAIR")
        viewer.zoom(2)
        assert viewer.factor == 2
        capture(viewer, "COMPARE_ZOOM")
        monkeypatch.setattr(simpledialog, "askstring", lambda *a, **kw: "比对原始标签，右图标注错误")
        viewer.decide(0)
        pump(root, lambda: app.pending is None and app.detail and app.detail.issue.state == ReviewState.RETAINED)
        ws = Workspace(tmp_path / "visual")
        plan = ws.exporter.prepare_export(scan.scan_id)
        assert plan.exclusions == ((4, "比对原始标签，右图标注错误"),)
        receipt = ws.exporter.confirm_export(plan, tmp_path, include_html=True)
        report = json.loads(native_path(receipt.manifest_path).read_text(encoding="utf8"))
        assert [p["rows"] for p in report["similar_pairs"]] == [[1,2],[3,4]]
        assert [p["text_differs"] for p in report["similar_pairs"]] == [False, True]
        assert report["retained_rows"] == 11
        choose_row(root, app, 5)
        app.compare_button.invoke()
        pump(root, lambda: app.pending is None)
        assert app.viewer.candidates == [(6, None)]
        app.viewer.destroy()
        app.zoom_button.invoke()
        pump(root, lambda: app.pending is None)
        assert len(app.viewer.photos) == 1
        app.viewer.zoom(3)
        app.viewer.reset()
        assert app.viewer.factor == 1
        app.viewer.destroy()
        assert not errors
    finally:
        app.close()
