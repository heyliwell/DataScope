"""Tkinter desktop. The background worker owns every repository and file operation."""

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime
from io import BytesIO
import os
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from PIL import Image, ImageTk

from .check_engine import ALL_NAMES, finding_message
from .errors import DataScopeError, MESSAGES
from .models import ExtraRule, NormalRow, ResultFilter, ReviewState
from .workspace import Workspace
from .welcome import Welcome
from .navigation import Navigation
from .edit_ui import EditDialog
from .viewer import Viewer
from .leakage_ui import LeakageWindow
from .similarity import peers, has_mismatch

BACKGROUND = "#EEF3F8"
PANEL = "#FFFFFF"
INK = "#182D43"
MUTED = "#51677C"
NAVY = "#142D47"
TEAL = "#087B78"
TEAL_DARK = "#076965"
OUTLINE = "#D8E3ED"
FONT = "Microsoft YaHei UI"

STATE_NAMES = {
    ReviewState.PENDING: "待定",
    ReviewState.RETAINED: "保留",
    ReviewState.EXCLUDED: "排除",
}
FILTERS = {
    "全部异常": None,
    "正常样本": ResultFilter.NORMAL,
    **{name: rule for rule, name in ALL_NAMES.items()},
    **{f"状态 · {name}": state for state, name in STATE_NAMES.items()},
}


def local_time(value: str | None) -> str:
    return datetime.fromisoformat(value).astimezone().strftime("%m-%d %H:%M:%S") if value else "—"


class Desktop:
    def __init__(self, root: tk.Tk, workspace_factory: Callable[[], Workspace]):
        self.root = root
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="datascope")
        self.pending: Future | None = None
        self.closing = False
        self.workspace = None
        self.dataset = None
        self.results = None
        self.detail = None
        self.scans = []
        self.output_directory = None
        self.snapshot_available = True
        self.photo = None
        self.status = tk.StringVar(root, "正在打开本地工作区…")
        self.source = tk.StringVar(root, "请选择要检查的文件")
        self.filter_choice = tk.StringVar(root, "全部异常")
        self.review_state = tk.StringVar(root, ReviewState.PENDING)
        self.review_reason = tk.StringVar(root)
        self.reason_help = tk.StringVar(root, "先从左侧选择异常行，再决定是否保留。")
        self.list_label = tk.StringVar(root, "检查完成后在此选择异常行。")
        self.detail_heading = tk.StringVar(root, "选择一条异常行")
        self.finding_reasons = tk.StringVar(root)
        self.stored_state = tk.StringVar(root)
        self._build()
        self._submit(lambda: self._start_workspace(workspace_factory), self._on_started, "恢复本地工作区")

    @staticmethod
    def _start_workspace(factory):
        workspace = factory()
        workspace.recover()
        scans = workspace.reviewer.list_scans()
        recent = workspace.checker.get_results(scans[0].scan_id) if scans else None
        return workspace, scans, recent

    def _build(self):
        root = self.root
        root.title("DataScope 0.4 · 图文质量工作空间")
        root.geometry(f"1200x{min(806, max(690, root.winfo_screenheight()-85))}")
        root.minsize(990, 660)
        root.configure(background=BACKGROUND)
        root.protocol("WM_DELETE_WINDOW", self.close)
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure(".", font=(FONT, 10), foreground=INK)
        style.configure("TFrame", background=BACKGROUND)
        style.configure("Panel.TFrame", background=PANEL)
        style.configure("TLabel", background=BACKGROUND, foreground=INK)
        style.configure("Panel.TLabel", background=PANEL, foreground=INK)
        style.configure("PanelMuted.TLabel", background=PANEL, foreground=MUTED)
        style.configure("Section.TLabel", background=PANEL, font=(FONT, 13, "bold"))
        style.configure("Metric.TLabel", background=PANEL, foreground=NAVY, font=(FONT, 21, "bold"))
        style.configure("TButton", padding=(8, 6), background="#EAF2F6", bordercolor=OUTLINE,
                        lightcolor="#EAF2F6", darkcolor="#EAF2F6", relief="flat", focuscolor=TEAL)
        style.map("TButton", background=[("active", "#E5F2F1")])
        style.configure("Accent.TButton", background=TEAL, foreground=PANEL, bordercolor=TEAL, lightcolor=TEAL, darkcolor=TEAL)
        style.map("Accent.TButton", background=[("disabled", "#DCE7EA"), ("active", TEAL_DARK)],
                  foreground=[("disabled", "#506777")])
        style.configure("Treeview", rowheight=31, background=PANEL, fieldbackground=PANEL, bordercolor=OUTLINE)
        style.configure("Treeview.Heading", background="#E5EDF4", padding=(6, 6), font=(FONT, 10, "bold"))
        style.map("Treeview", background=[("selected", "#D2ECEB")],
                  foreground=[("selected", "#0E4044")])
        style.map("TCombobox", fieldbackground=[("readonly", "#F4F8FB"), ("disabled", "#E6EDF3")])
        style.map("TEntry", fieldbackground=[("disabled", "#F0F4F8")])
        style.configure("TRadiobutton", background=PANEL)
        style.configure("Horizontal.TProgressbar", background=TEAL, troughcolor="#E0E9F0", bordercolor=OUTLINE)

        self.nav = Navigation(self)
        header = tk.Frame(root, bg=BACKGROUND, padx=18, pady=8)
        header.pack(fill="x")
        self.breadcrumb = tk.Label(header, text="工作空间", bg=BACKGROUND, fg=NAVY, font=(FONT,11,"bold"))
        self.breadcrumb.pack(side="left")
        self.mode = ttk.Combobox(header, width=20, state="readonly",
                                 values=("仅基础检查", "基础 + 重复图片", "基础 + 重复与相似图"))
        self.mode.current(1)
        self.mode.pack(side="right", padx=(8,0))
        self.mode.bind("<<ComboboxSelected>>", lambda _: self.status.set("下次检查将使用所选规则。"))
        tk.Label(header, text="检查范围", bg=BACKGROUND, fg=MUTED).pack(side="right")
        content = ttk.Frame(root, padding=(18, 11, 18, 10))
        content.pack(fill="both", expand=True)
        self.show_guide = False
        self.start_page = Welcome(content, self)
        self.start_page.pack(fill="both", expand=True)
        self.work_area = ttk.Frame(content)
        content = self.work_area
        self.nav.mount(content.master)
        self._build_actions(content)
        self._build_metrics(content)

        panes = ttk.Panedwindow(content, orient="horizontal")
        panes.pack(fill="both", expand=True, pady=(10, 0))
        self._build_issue_list(panes)
        self._build_detail(panes)

        footer = ttk.Frame(content.master)
        footer.pack(before=self.start_page, side="bottom", fill="x", pady=(5, 0))
        ttk.Label(footer, textvariable=self.status, foreground=MUTED).pack(side="left", fill="x", expand=True)
        self.progress = ttk.Progressbar(footer, mode="indeterminate", length=130)

    def _build_actions(self, parent):
        controls = ttk.Frame(parent, style="Panel.TFrame", padding=(12, 9))
        controls.pack(fill="x")
        self.import_button = ttk.Button(controls, text="选择新文件", command=self.choose_source)
        self.import_button.grid(row=0, column=0, padx=(0, 6), sticky="w")
        self.check_button = ttk.Button(controls, text="重新检查", command=self.check_current)
        self.check_button.grid(row=0, column=1, padx=(0, 6), sticky="w")
        self.export_button = ttk.Button(controls, text="导出清洗副本", command=self.choose_export)
        self.export_button.grid(row=0, column=2, padx=(0, 6), sticky="w")
        self.output_button = ttk.Button(controls, text="打开输出目录", command=self.open_output)
        self.output_button.grid(row=0, column=3, sticky="w")
        self.gallery_button = ttk.Button(controls, text="打开画廊", command=self.nav.gallery)
        self.gallery_button.grid(row=0, column=4)
        self.report_button = ttk.Button(controls, text="查看报告", command=self.open_report)
        self.report_button.grid(row=0, column=4)
        controls.columnconfigure(4, weight=1)
        ttk.Label(controls, textvariable=self.source, style="PanelMuted.TLabel").grid(
            row=1, column=0, columnspan=7, sticky="w", pady=(7, 0)
        )

    def _build_metrics(self, parent):
        self.chart = tk.Canvas(parent, bg=PANEL, height=106, highlightthickness=0)
        self.chart.pack(fill="x", pady=(10, 0))
        self.chart.bind("<Configure>", self._dashboard)

    def _dashboard(self, event=None):
        c = self.chart
        c.delete("all")
        width = c.winfo_width()
        if not self.results:
            c.create_text(width/2, 48, text="导入 Parquet 并开始检查，查看正常占比和问题分布",
                          font=(FONT, 12), fill=MUTED)
            return
        s = self.results.summary
        normal = s.checked_rows - s.issue_row_count
        ratio = normal / s.checked_rows
        c.create_oval(18, 12, 94, 88, outline="", fill="#EA9354")
        if ratio == 1:
            c.create_oval(18, 12, 94, 88, outline="", fill=TEAL)
        elif ratio:
            c.create_arc(18, 12, 94, 88, start=90, extent=-360*ratio, outline="", fill=TEAL)
        c.create_oval(26, 20, 86, 80, outline="", fill=PANEL)
        c.create_text(56, 50, text=f"{ratio:.1%}", font=("Segoe UI", 9, "bold"), fill=TEAL_DARK)
        for i, (name, number, color) in enumerate([
            ("正常行", normal, TEAL_DARK), ("异常行", s.issue_row_count, "#B45023"),
            ("异常项", s.finding_count, NAVY)]):
            x = 112 + i * (width*.31 / 3)
            c.create_text(x, 30, text=name, anchor="w", font=(FONT, 10), fill=MUTED)
            c.create_text(x, 64, text=str(number), anchor="w", font=("Segoe UI", 18, "bold"), fill=color)
        for i, (rule, label) in enumerate(ALL_NAMES.items()):
            x = width*.45 + (i % 2)*width*.27
            y = 20 + (i//2)*30
            count = s.counts_by_rule.get(rule, 0)
            length = max(20, width*.26-138)
            c.create_text(x, y, text=label, anchor="w", fill=INK, font=(FONT, 10))
            c.create_line(x+84, y, x+84+length, y, fill=BACKGROUND, width=8)
            if count:
                c.create_line(x+84, y, x+84+length*count/max(s.counts_by_rule.values()), y,
                              fill=TEAL if i < 3 else "#576DC3", width=8)
            omitted = rule in (ExtraRule.DUPLICATE_IMAGE, ExtraRule.SIMILAR) and rule not in s.counts_by_rule
            c.create_text(x+94+length, y, text="未查" if omitted else str(count), anchor="w",
                          fill=INK, font=(FONT, 10, "bold"))
        c.create_text(112, 87, text=f"共检查 {s.checked_rows} 行", anchor="w", font=(FONT, 9), fill=MUTED)

    def _build_issue_list(self, panes):
        panel = ttk.Frame(panes, style="Panel.TFrame", padding=12)
        panes.add(panel, weight=5)
        header = ttk.Frame(panel, style="Panel.TFrame")
        header.pack(fill="x", pady=(0, 6))
        ttk.Label(header, text="检查结果", style="Section.TLabel").pack(side="left")
        self.filter = ttk.Combobox(header, textvariable=self.filter_choice, width=15, values=tuple(FILTERS))
        self.filter.pack(side="right")
        self.filter.bind("<<ComboboxSelected>>", lambda _: self.apply_filter())
        self.next_button = ttk.Button(header, text="下一条待处理", width=11, style="Accent.TButton", command=self.next_pending)
        self.next_button.pack(side="right", padx=8)
        ttk.Label(panel, textvariable=self.list_label, style="PanelMuted.TLabel").pack(anchor="w", pady=(0, 6))
        self.balance = tk.StringVar(self.root)
        ttk.Label(panel, textvariable=self.balance, background=PANEL, foreground=TEAL_DARK,
                  font=(FONT, 10, "bold")).pack(anchor="w", pady=(0, 4))
        self.completion = ttk.Progressbar(panel, mode="determinate")
        self.completion.pack(fill="x", pady=(0, 9))
        table_frame = ttk.Frame(panel, style="Panel.TFrame")
        table_frame.pack(fill="both", expand=True)
        self.table = ttk.Treeview(table_frame, columns=("row", "findings", "state"),
                                  show="headings", selectmode="browse")
        for name, label, width, stretch, anchor in (
            ("row", "原行号", 73, False, "center"),
            ("findings", "发现的问题", 220, True, "w"),
            ("state", "复核状态", 90, False, "center"),
        ):
            self.table.heading(name, text=label, anchor=anchor)
            self.table.column(name, width=width, stretch=stretch, anchor=anchor)
        self.table.tag_configure("mismatch", foreground="#A3441D", background="#FFF2DF")
        self.table.tag_configure("similar", foreground="#5246A8")
        self.table.tag_configure("even", background="#F5F9FC")
        self.table.tag_configure("retained", foreground="#176859")
        self.table.tag_configure("excluded", foreground="#9C482C")
        scrollbar = ttk.Scrollbar(table_frame, command=self.table.yview)
        self.table.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.table.pack(side="left", fill="both", expand=True)
        self.table.bind("<<TreeviewSelect>>", lambda _: self.select_sample())
        self.table.bind("<Button-1>", self._guard_table)
        self.table.bind("<KeyPress>", self._guard_table)

    def _guard_table(self, _event):
        if self.pending is not None:
            return "break"

    def _build_detail(self, panes):
        panel = ttk.Frame(panes, style="Panel.TFrame", padding=12)
        panes.add(panel, weight=6)
        heading = ttk.Frame(panel, style="Panel.TFrame")
        heading.pack(fill="x")
        ttk.Label(heading, text="核对图文", style="Section.TLabel").pack(side="left")
        self.edit_button = ttk.Button(heading, text="编辑", width=5,command=lambda:self.edit_record(self.detail.source_row))
        self.edit_button.pack(side="right",padx=3)
        self.flag_button = ttk.Button(heading, text="人工标错",width=7, command=self.manual_flag)
        self.flag_button.pack(side="right")
        self.zoom_button = ttk.Button(heading, text="查看大图", width=7, command=self.open_image)
        self.zoom_button.pack(side="right", padx=5)
        self.compare_button = ttk.Button(heading, text="并排对比", style="Accent.TButton", width=7,
                                         command=lambda: self.open_image(True))
        self.compare_button.pack(side="right")
        ttk.Label(panel, textvariable=self.detail_heading, style="PanelMuted.TLabel",
                  wraplength=365, justify="left").pack(anchor="w", pady=(2, 7))

        evidence = ttk.Frame(panel, style="Panel.TFrame")
        evidence.pack(fill="both", expand=True)
        evidence.columnconfigure(0, weight=2, uniform="evidence")
        evidence.columnconfigure(1, weight=2, uniform="evidence")
        evidence.rowconfigure(1, weight=1)
        ttk.Label(evidence, text="原始文字", style="Panel.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 3))
        ttk.Label(evidence, text="原图预览", style="Panel.TLabel").grid(row=0, column=1, sticky="w",
                                                                       padx=(8, 0), pady=(0, 3))
        text_frame = ttk.Frame(evidence, style="Panel.TFrame")
        text_frame.grid(row=1, column=0, sticky="nsew")
        self.raw_text = tk.Text(text_frame, height=2, width=16, wrap="word", borderwidth=0,
                                relief="flat", padx=7, pady=5, font=(FONT, 10), bg="#F3F7FA", fg=INK)
        text_scroll = ttk.Scrollbar(text_frame, command=self.raw_text.yview)
        self.raw_text.configure(yscrollcommand=text_scroll.set, state="disabled")
        text_scroll.pack(side="right", fill="y")
        self.raw_text.pack(fill="both", expand=True)
        self.image = ttk.Label(evidence, text="—", anchor="center", justify="center", wraplength=180,
                               background="#F3F7FA", foreground=MUTED)
        self.image.grid(row=1, column=1, sticky="nsew", padx=(8, 0))
        self.image.bind("<Double-Button-1>", lambda e: self.open_image())
        self.image.bind("<Configure>", lambda _: self._fit_image_preview())
        ttk.Label(panel, textvariable=self.finding_reasons, style="Panel.TLabel",
                  wraplength=365, justify="left").pack(anchor="w", pady=(8, 7))
        ttk.Separator(panel).pack(fill="x", pady=(0, 6))

        choices = ttk.Frame(panel, style="Panel.TFrame")
        choices.pack(fill="x")
        self.radios = []
        for state, label in STATE_NAMES.items():
            radio = ttk.Radiobutton(choices, text=label, variable=self.review_state, value=state,
                                    command=self._on_review_state_changed)
            radio.pack(side="left", padx=(0, 11))
            self.radios.append(radio)
        ttk.Label(choices, textvariable=self.stored_state, style="PanelMuted.TLabel").pack(side="right")
        reason_row = ttk.Frame(panel, style="Panel.TFrame")
        reason_row.pack(fill="x", pady=(7, 0))
        self.reason_label = ttk.Label(reason_row, text="排除理由", style="Panel.TLabel")
        self.decision_hint = ttk.Label(reason_row, text="", style="PanelMuted.TLabel")
        self.reason_entry = ttk.Entry(reason_row, textvariable=self.review_reason)
        self.reason_entry.bind("<Return>", lambda _: self.save_review())
        self.save_button = ttk.Button(reason_row, text="保存决定", style="Accent.TButton", command=self.save_review)
        self.save_button.pack(side="right")
        ttk.Label(panel, textvariable=self.reason_help, style="PanelMuted.TLabel").pack(
            anchor="w", pady=(5, 0)
        )

    def _submit(self, task, accepted, status: str, rejected=None):
        if self.pending is not None or self.closing:
            return
        self.status.set(f"{status}…")
        self.progress.pack(side="right")
        self.progress.start(13)
        self.pending = self.pool.submit(task)
        self._sync_controls()
        self.root.after(20, self._poll, accepted, rejected)

    def _poll(self, accepted, rejected):
        if not self.pending.done():
            self.root.after(20, self._poll, accepted, rejected)
            return
        completed, self.pending = self.pending, None
        self.progress.stop()
        self.progress.pack_forget()
        if self.closing:
            self.close()
            return
        try:
            value = completed.result()
        except DataScopeError as exc:
            if rejected:
                rejected()
            self.status.set(str(exc))
            messagebox.showerror("操作未完成", str(exc), parent=self.root)
        except Exception:
            if rejected:
                rejected()
            self.status.set("本次操作未完成，请重试。")
            messagebox.showerror("操作未完成", self.status.get(), parent=self.root)
        else:
            accepted(value)
        self._sync_controls()

    def _sync_controls(self):
        ready = self.workspace is not None and self.pending is None and not self.closing
        has_selected_row = (
            self.detail is not None and self.table.selection() == (str(self.detail.source_row),)
        )
        editable = ready and has_selected_row and self.detail.issue is not None
        self.guide_button.configure(text="返回检查" if self.show_guide and self.results else "使用帮助",
                                    state="normal" if ready else "disabled")
        self.breadcrumb.configure(text="工作空间    /    " + (self.nav.active or ("开始" if not self.results or self.show_guide else "检查结果")))
        if self.results is None or self.show_guide:
            self.work_area.pack_forget()
            self.start_page.pack(fill="both", expand=True)
            self.start_page.refresh(ready)
        elif not self.work_area.winfo_manager():
            self.start_page.pack_forget()
            self.work_area.pack(fill="both", expand=True)
        self.nav.sync()
        if self.output_directory:
            self.gallery_button.grid_remove()
            self.report_button.grid()
            self.output_button.grid()
        else:
            self.report_button.grid_remove()
            self.output_button.grid_remove()
            self.gallery_button.grid()
        if self.dataset:
            self.check_button.grid()
        else:
            self.check_button.grid_remove()
        manual = editable and self.detail.issue.findings[0].rule == ExtraRule.MANUAL
        if has_selected_row and peers(self.detail.issue):
            self.flag_button.pack_forget()
            self.compare_button.pack(side="right")
        else:
            self.compare_button.pack_forget()
            self.flag_button.pack(side="right")
        self.flag_button.configure(text="撤销标错" if manual else "人工标错")
        controls = {

            self.edit_button: ready and has_selected_row and self.detail.snapshot_available,

            self.leak_button: ready,
            self.zoom_button: ready and has_selected_row and bool(self.detail.preview_png),
            self.compare_button: ready and has_selected_row and bool(self.detail.preview_png) and bool(peers(self.detail.issue)),
            self.next_button: ready and self.results is not None and self.results.pending_count > 0,
            self.gallery_button: ready,
            self.report_button: ready and self.output_directory is not None,
            self.flag_button: ready and has_selected_row and self.detail.snapshot_available
                              and (manual or not self.detail.issue),
            self.import_button: ready,
            self.check_button: ready and self.dataset is not None,
            self.export_button: ready and self.results is not None and self.snapshot_available,
            self.output_button: ready and self.output_directory is not None,

            self.log_button: ready,
            self.save_button: editable,
        }
        for widget, enabled in controls.items():
            widget.configure(state="normal" if enabled else "disabled")
        self.mode.configure(state="readonly" if ready else "disabled")

        self.filter.configure(state="readonly" if ready and self.results else "disabled")
        for radio in self.radios:
            radio.configure(state="normal" if editable else "disabled")
        excluding = self.review_state.get() == ReviewState.EXCLUDED
        if excluding and has_selected_row:
            self.decision_hint.pack_forget()
            self.reason_label.pack(side="left", padx=(0, 8))
            self.reason_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        else:
            self.reason_entry.pack_forget()
            self.reason_label.pack_forget()
            self.decision_hint.configure(text=("这条记录会保留在副本里。" if has_selected_row else ""))
            self.decision_hint.pack(side="left")
        self.reason_entry.configure(state="normal" if editable and excluding else "disabled")
        if FILTERS[self.filter_choice.get()] is ResultFilter.NORMAL:
            self.reason_help.set("发现图文不符？点击「人工标错」并说明原因。")
        elif not has_selected_row:
            self.reason_help.set("先从左侧选择异常行，再决定是否保留。")
        elif excluding:
            self.reason_help.set("填写排除理由后，点击「保存决定」或按 Enter。")
        else:
            self.reason_help.set("待定也会导出。选择「排除」并保存，才会从副本移除。")

    def _on_review_state_changed(self):
        self._sync_controls()
        if not self.reason_entry.instate(("disabled",)):
            self.reason_entry.focus_set()

    def _on_started(self, startup):
        self.workspace, scans, latest = startup
        self._history(scans)
        if latest:
            self._show_new_result(latest)
            self.source.set(f"上次检查 · {latest.scan.dataset.source_file}　已恢复保存的决定。")
            self.status.set(f"已恢复最近一次完整检查，源文件 {latest.scan.dataset.source_file}。")
        else:
            self.status.set("请选择一个 Parquet 文件。")

    def _history(self, scans):
        self.scans = scans

    def toggle_guide(self):
        if not self.show_guide:
            messagebox.showinfo("使用帮助","① 选择文件或进入示例中心。\n② 在数据画廊浏览、搜索、编辑。\n③ 在质量检查与复核中选择保留或排除。\n④ 导出新副本并查看报告。\n\n检查训练集与测试集的重叠，请打开泄漏检测。",parent=self.root)
            return
        self.nav.clear()
        self.show_guide = not self.show_guide
        self._sync_controls()

    def open_leakage(self):
        self.leak_window = LeakageWindow(self)

    def try_sample(self, compare=False):
        name = "grid-compare.parquet" if compare else "grid-practice.parquet"
        sample = Path(__file__).resolve().parents[2] / "demo" / name
        self.mode.current(2 if compare else 1)

        def start(dataset):
            self._on_imported(dataset)
            self.check_current()

        self._submit(lambda: self.workspace.importer.import_file(sample), start, "正在载入拼花练习数据")

    def next_pending(self):
        scan_id = self.results.scan.scan_id
        current = self.detail.source_row if self.detail else 0
        if self.unsaved_decision():
            if not messagebox.askyesno("尚未保存", "放弃这次修改并继续查看下一条？", parent=self.root):
                return

        def show(results):
            self.filter_choice.set("全部异常")
            self._set_detail(None)
            pending = [r.source_row for r in results.rows if r.state == ReviewState.PENDING]
            selected = next((row for row in pending if row > current), pending[0] if pending else None)
            self._render(results, selected=selected)

        self._submit(lambda: self.workspace.checker.get_results(scan_id), show, "查找待处理的记录")

    def choose_source(self):
        path = filedialog.askopenfilename(title="选择源 Parquet", parent=self.root,
                                          filetypes=[("Parquet 文件", "*.parquet"), ("所有文件", "*.*")])
        if path:
            self._submit(lambda: self.workspace.importer.import_file(Path(path)), self._on_imported,
                         "校验文件并创建只读快照", self._on_import_failed)

    def _on_imported(self, dataset):
        self.nav.clear()
        self.show_guide = False
        self.dataset = dataset
        self.results = None
        self.output_directory = None
        self.filter_choice.set("全部异常")
        self.table.delete(*self.table.get_children())
        self._set_detail(None)
        self.list_label.set("文件已受理，点击「开始检查」。")
        self.balance.set("")
        self.completion.configure(value=0)
        self._dashboard()
        self.source.set(f"已受理 · {dataset.source_file} · {dataset.source_rows:,} 行")
        self.status.set("导入成功，可以开始检查。")

    def _on_import_failed(self):
        self.dataset = None
        self.source.set("本次文件未受理，仍可打开已有检查。")

    def check_current(self, semantic_demo=False):
        dataset_id = self.dataset.dataset_id

        exact = self.mode.current() >= 1
        similar = self.mode.current() == 2

        def check():
            run = self.workspace.checker.run_checks
            summary = run(dataset_id, similar=True) if similar else run(dataset_id, True) if exact else run(dataset_id)
            return self.workspace.checker.get_results(summary.scan_id), self.workspace.reviewer.list_scans()

        def show(result):
            results, scans = result
            self._history(scans)
            self._show_new_result(results)
            count = results.summary.issue_row_count
            self.source.set(f"{results.scan.dataset.source_file[:42]}    ·    " + (
                f"有 {count} 行需要核对。点击「下一条待处理」开始。" if count else
                "未发现问题。可在「正常样本」抽查，或直接导出副本。"))
            self.status.set("只有选择排除并保存的记录才会从副本移除。")

            if similar and count and results.scan.dataset.source_file == "grid-compare.parquet" and self.table.exists("3"):
                self.source.set("选第 3 行，点「并排对比」核对两张图片的文字。相似图片不会自动删除。")
                self.table.selection_set("3")

            if semantic_demo:
                self.nav.studio.open("图文语义")
                self.nav.studio.infer()
            elif not count and results.scan.dataset.source_file.startswith("sample-"):
                self.nav.gallery()

        self._submit(check, show, "正在查找相似图片" if similar else "正在检查图文")

    def _show_new_result(self, results):
        self.nav.clear()
        self.show_guide = False
        self.filter_choice.set("全部异常")
        self.output_directory = None
        self.snapshot_available = True
        self._set_detail(None)
        self._render(results)

    def open_history(self,selection):
        if selection == -1:
            return
        scan = self.scans[selection]

        def show(results):
            self._show_new_result(results)
            self.dataset = None
            self.source.set(f"历史检查 · {scan.dataset.source_file} · 规则 {scan.rule_set_version}")
            self.status.set(f"已打开检查 #{scan.scan_id}。")

        self._submit(lambda: self.workspace.checker.get_results(scan.scan_id), show, "读取历史检查")

    def apply_filter(self):
        if self.results:
            scan_id = self.results.scan.scan_id
            chosen = FILTERS[self.filter_choice.get()]

            def show(results):
                self._set_detail(None)
                self._render(results)
                self.status.set(f"筛选后显示 {len(results.rows)} 行。")

            self._submit(lambda: self.workspace.checker.get_results(scan_id, chosen), show, "更新结果列表")

    def _render(self, results, selected=None):
        self.results = results
        self._dashboard()
        summary = results.summary
        total = summary.issue_row_count
        resolved = total - results.pending_count
        self.completion.configure(maximum=total or 1, value=resolved if total else 1)
        progress = f"已复核 {resolved}/{total}" if total else "无需复核"
        self.balance.set(f"{progress}    待定 {results.pending_count}    排除 {results.excluded_count}"
                         f"    预计导出 {summary.checked_rows - results.excluded_count} 行")
        self.table.delete(*self.table.get_children())
        for index, row in enumerate(results.rows):
            stripe = "even" if index % 2 == 0 else "odd"
            if isinstance(row, NormalRow):
                values = (row.source_row, "未命中检查规则", "—")
                tags = (stripe,)
            else:
                rules = "、".join(ALL_NAMES[item.rule] for item in row.findings)
                mismatch = any(has_mismatch(f) for f in row.findings)
                if mismatch:
                    rules = "相似图文字不同" + (" · " + rules if len(row.findings) > 1 else "")
                values = (row.source_row, rules, STATE_NAMES[row.state])
                is_similar = any(f.rule == ExtraRule.SIMILAR for f in row.findings)
                tags = (stripe, str(row.state))
                if is_similar and row.state == ReviewState.PENDING:
                    tags = ("mismatch",) if mismatch else (stripe, "similar")
            self.table.insert("", "end", str(row.source_row), values=values, tags=tags)
        if selected is not None and self.table.exists(str(selected)):
            self.table.selection_set(str(selected))
            self.table.see(str(selected))
        if FILTERS[self.filter_choice.get()] is ResultFilter.NORMAL:
            result_label = f"正常样本 {len(results.rows)} 行"
        elif summary.issue_row_count == 0:
            result_label = "零异常，可切换到「正常样本」或直接导出。"
        else:
            result_label = f"显示 {len(results.rows)} 行"
        self.list_label.set(f"检查 #{summary.scan_id}    ·    {result_label}    ·    原行号对应源文件中的位置")
        self.export_button.configure(style="TButton" if results.pending_count else "Accent.TButton")
        if results.pending_count and not self.output_directory:
            self.source.set(f"{results.scan.dataset.source_file[:42]}    ·    还有 {results.pending_count} 行待处理，待定记录会保留在副本里。")
        if results.pending_count == 0:
            self.source.set(f"{results.scan.dataset.source_file[:42]}    ·    可以导出副本，也可以切换到「正常样本」抽查。")

    def select_sample(self):
        selected = self.table.selection()
        if not self.results or not selected or self.pending is not None:
            self._sync_controls()
            return
        scan_id = self.results.scan.scan_id
        source_row = int(selected[0])
        if self.detail and self.detail.source_row == source_row:
            return

        def show(detail):
            if self.table.selection() != (str(source_row),):
                self.select_sample()
                return
            self._set_detail(detail)
            self.status.set(f"正在查看源行 {source_row}。" if detail.snapshot_available else detail.preview_message)

        self._submit(lambda: self.workspace.checker.get_row_detail(scan_id, source_row), show, "读取样本详情")

    def _set_detail(self, detail):
        self.detail = detail
        self.photo = None
        original = ""
        if detail is None:
            normal_view = FILTERS[self.filter_choice.get()] is ResultFilter.NORMAL
            self.detail_heading.set("点左侧任意一行，对照文字和图片。" if normal_view else "点左侧记录，或用「下一条待处理」开始核对。")
            self.finding_reasons.set("")
            self.image.configure(image="", text="—")
        else:
            issue = detail.issue
            if not detail.snapshot_available:
                self.snapshot_available = False
            sample_id = detail.sample_id if detail.snapshot_available else "不可读取"
            self.detail_heading.set(f"源行 {detail.source_row} · ID {sample_id}")
            if detail.snapshot_available:
                original = "[没有填写文字]" if detail.text is None else (detail.text or "[空字符串]")
                if detail.text and not detail.text.strip():
                    original = "[只有空白字符]"
            else:
                original = "[快照不可读取]"
            if issue is None:
                self.finding_reasons.set("本次检查未命中规则。")
            else:
                self.finding_reasons.set("\n".join(
                    f"{ALL_NAMES[item.rule]} · {finding_message(item)}" for item in issue.findings
                ))
            self.image.configure(image="", text=detail.preview_message)
            self._fit_image_preview()
        self.raw_text.configure(state="normal")
        self.raw_text.delete("1.0", "end")
        self.raw_text.insert("1.0", original)
        self.raw_text.configure(state="disabled")
        self._restore_form()

    def locate(self, number):
        if self.pending:
            return
        scan_id = self.results.scan.scan_id
        def load():
            checker = self.workspace.checker
            detail = checker.get_row_detail(scan_id,number)
            results = checker.get_results(scan_id,None if detail.issue else ResultFilter.NORMAL)
            return results,detail
        def show(value):
            results,detail=value
            self.nav.review()
            self.filter_choice.set("全部异常" if detail.issue else "正常样本")
            self._render(results,selected=number)
            self._set_detail(detail)
            self.status.set(f"第 {number} 行 · 可编辑内容或查看图片。")
        self._submit(load,show,"定位样本")

    def edit_record(self,number):
        if self.pending or not self.results:
            return
        if self.unsaved_decision():
            messagebox.showinfo("请先保存决定","请先保存或还原尚未提交的复核决定。",parent=self.root)
            return
        sid=self.results.scan.scan_id
        def load():
            ws=self.workspace
            row=ws.editor.row(sid,number)
            photo=None if ws.checker.decoder.check(row.image_base64) else ws.checker.photos(sid,[number])[0][1]
            return row,photo,[e for e in ws.repository.changes(sid) if e["source_row"]==number]
        def show(values):
            self.editor_window=EditDialog(self,*values)
            self.status.set("修改将在新版本中保存。")
        self._submit(load,show,"读取样本和修改记录")

    def open_image(self, compare=False, index=0):
        if self.pending or not self.detail or not self.detail.preview_png:
            return
        if compare and self.unsaved_decision():
            messagebox.showinfo("尚未保存", "请先保存本行决定，再进入并排对比。", parent=self.root)
            return
        candidates = peers(self.detail.issue) if compare else []
        numbers = [self.detail.source_row]
        if candidates:
            numbers.append(candidates[index][0])
        scan_id = self.results.scan.scan_id

        def show(photos):
            self.viewer = Viewer(self, photos, candidates, index)
            self.status.set("可用滚轮放大图片，按 Esc 返回。")

        self._submit(lambda: self.workspace.checker.photos(scan_id, numbers), show, "正在读取原图")

    def save_pair(self, rows, keep, reason):
        scan_id = self.results.scan.scan_id

        def save():
            self.workspace.reviewer.save_pair(scan_id, rows, keep, reason)
            return self.workspace.checker.get_results(scan_id)

        def show(results):
            self.output_directory = None
            self.filter_choice.set("全部异常")
            self._set_detail(None)
            self._render(results, selected=rows[0])
            self.status.set(f"第 {rows[0]}、{rows[1]} 行的决定已保存。")

        self._submit(save, show, "保存两条决定")

    def _fit_image_preview(self):
        if self.detail is None or self.detail.preview_png is None:
            return
        bounds = (max(1, self.image.winfo_width() - 12), max(1, self.image.winfo_height() - 12))
        with Image.open(BytesIO(self.detail.preview_png)) as preview:
            preview.thumbnail(bounds, Image.Resampling.LANCZOS)
            self.photo = ImageTk.PhotoImage(preview, master=self.root)
        self.image.configure(image=self.photo)

    def _restore_form(self):
        issue = self.detail.issue if self.detail else None
        if issue is not None:
            self.review_state.set(issue.state)
            self.review_reason.set(issue.reason or "")
            saved = f"已保存 · {STATE_NAMES[issue.state]}" if issue.updated_at else "尚未保存决定"
            self.stored_state.set(saved)
        else:
            self.review_state.set("")
            self.review_reason.set("")
            self.stored_state.set("")
        self._sync_controls()

    def manual_flag(self):
        row = self.detail.source_row
        scan = self.results.scan.scan_id
        undo = self.detail.issue is not None
        if undo:
            if not messagebox.askyesno("撤销人工标错", f"源行 {row} 将恢复正常，同时清除其复核决定。", parent=self.root):
                return
        else:
            note = simpledialog.askstring("人工标错", f"源行 {row} · 请说明问题（最多 80 字）", parent=self.root)
            if note is None:
                return
            if not 1 <= len(note.strip()) <= 80:
                messagebox.showerror("无法标错", "请填写 1 至 80 字的问题说明。", parent=self.root)
                return

        def update():
            if undo:
                self.workspace.reviewer.undo_flag(scan, row)
            else:
                self.workspace.reviewer.flag_normal(scan, row, note)
            return self.workspace.checker.get_results(scan, ResultFilter.NORMAL if undo else ExtraRule.MANUAL)

        def show(results):
            self.output_directory = None
            self.filter_choice.set("正常样本" if undo else "人工标错")
            self._set_detail(None)
            self._render(results, selected=row)
            self.status.set("已恢复为正常样本。" if undo else "已加入人工标错列表，选择排除并保存后才会移出副本。")

        self._submit(update, show, "更新人工标错")

    def save_review(self):
        if (not self.detail or self.detail.issue is None or self.pending is not None
                or self.table.selection() != (str(self.detail.source_row),)):
            return
        scan_id = self.results.scan.scan_id
        source_row = self.detail.source_row
        state, reason = self.review_state.get(), self.review_reason.get()
        active_filter = FILTERS[self.filter_choice.get()]

        def save():
            decision = self.workspace.reviewer.save_decision(scan_id, source_row, state, reason)
            return decision, self.workspace.checker.get_results(scan_id, active_filter)

        def show(saved):
            decision, results = saved
            issue = replace(self.detail.issue, state=decision.state, reason=decision.reason,
                            updated_at=decision.updated_at)
            visible = any(row.source_row == source_row for row in results.rows)
            self._render(results, selected=source_row)
            self._set_detail(replace(self.detail, issue=issue) if visible else None)
            self.output_directory = None
            self.status.set(f"源行 {source_row} 的决定已保存。")
            if results.pending_count:
                self.source.set(f"还有 {results.pending_count} 行待处理。可继续核对，也可将待定行一起导出。")

        self._submit(save, show, "正在保存复核决定", self._restore_form)

    def unsaved_decision(self):
        issue = self.detail.issue if self.detail else None
        return bool(issue and (self.review_state.get() != issue.state or (
            issue.state == ReviewState.EXCLUDED and self.review_reason.get() != issue.reason
        )))

    def choose_export(self):
        if self.pending or not self.results:
            return
        if self.unsaved_decision():
            messagebox.showinfo("请先保存决定", "这条记录还有修改，点击「保存决定」后再导出。", parent=self.root)
            return
        selected = filedialog.askdirectory(title="选择导出目标父目录", parent=self.root, mustexist=True)
        if not selected:
            return
        directory = Path(selected)
        scan_id = self.results.scan.scan_id
        self._submit(lambda: self.workspace.exporter.prepare_export(scan_id),
                     lambda plan: self._confirm_export(plan, directory), "计算导出行数")

    def _confirm_export(self, plan, directory):
        forecast = ("重复与相似图片去向（按图片对统计）\n" + plan.pair_preview + "\n\n") if plan.pair_preview else ""
        ready = messagebox.askokcancel(
            "确认导出",
            f"源数据 {plan.source_rows:,} 行\n"
            f"新副本将保留 {plan.retained_rows:,} 行，排除 {plan.excluded_rows:,} 行。原文件不会改变。\n"
            f"待定 {plan.pending_rows:,} 行，计入保留。\n\n"
            f"{forecast}生成 Parquet、JSON 与 audit.html\n输出位置\n{directory / plan.directory_name}",
            parent=self.root,
        )
        if not ready:
            self.status.set("已取消导出。")
            return
        self._submit(lambda: self.workspace.exporter.confirm_export(plan, directory, include_html=True),
                     lambda receipt: self._on_exported(receipt, plan),
                     "正在校验副本、清单和 HTML 报告")

    def _on_exported(self, receipt, plan):
        self.output_directory = receipt.parquet_path.parent
        if self.nav.active=="导出中心":
            self.nav.studio.exports()
        elif self.nav.active=="质量分析":
            self.nav.review()
        self.source.set("导出完成。点击「查看报告」核对处理结果，或「打开输出目录」查看文件。")
        note = MESSAGES["LOG_PENDING"] if receipt.log_pending else "副本、清单与 HTML 报告已生成。"
        summary = (f"源数据 {plan.source_rows} 行 → 副本 {plan.retained_rows} 行"
                   f"    排除 {plan.excluded_rows} 行 · 待定 {plan.pending_rows} 行已计入副本")
        self.status.set(f"{note}  {summary}")
        messagebox.showinfo(
            "导出结果",
            f"{note}\n{summary}\n\n点击「查看报告」了解详情。原文件没有改动。"
            f"\n当前版本指纹（SHA-256 前 16 位）  {plan.scan.dataset.source_sha256[:16]}",
            parent=self.root,
        )

    def open_report(self):
        if self.output_directory:
            try:
                os.startfile(self.output_directory / "audit.html")
            except OSError:
                messagebox.showerror("无法打开报告", "请在输出目录中查找 audit.html。", parent=self.root)

    def open_output(self):
        if self.output_directory:
            try:
                os.startfile(self.output_directory)
            except OSError:
                messagebox.showerror("无法打开目录", str(self.output_directory), parent=self.root)

    def show_operations(self):
        self._submit(self.workspace.repository.list_operations, self._show_operations, "加载本地操作日志")

    def _show_operations(self, records):
        self.status.set(f"已读取 {len(records)} 条本地日志。")
        dialog = tk.Toplevel(self.root)
        dialog.title("DataScope · 操作日志")
        dialog.geometry("820x375")
        container = ttk.Frame(dialog, padding=12)
        container.pack(fill="both", expand=True)
        table = ttk.Treeview(container, columns=("type", "started", "finished", "outcome", "reason"), show="headings")
        for name, label, width in (("type", "任务", 70), ("started", "开始时间", 118), ("finished", "结束时间", 118),
                                   ("outcome", "结果", 68), ("reason", "失败原因", 380)):
            table.heading(name, text=label)
            table.column(name, width=width, stretch=name == "reason")
        tasks = {"import": "导入", "check": "检查", "export": "导出"}
        outcomes = {"running": "进行中", "success": "成功", "failure": "失败", "cancelled": "取消"}
        for row in records:
            table.insert("", "end", values=(tasks[row["task_type"]], local_time(row["started_at"]),
                                            local_time(row["finished_at"]), outcomes[row["outcome"]],
                                            MESSAGES.get(row["error_code"], "")))
        scrollbar = ttk.Scrollbar(container, command=table.yview)
        table.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        table.pack(fill="both", expand=True)

    def close(self):
        self.closing = True
        if self.pending is not None:
            self.status.set("等待当前操作结束后关闭。")
            self._sync_controls()
            return
        if self.start_page.after_id:
            self.start_page.after_cancel(self.start_page.after_id)
        self.pool.shutdown(wait=True, cancel_futures=True)
        self.root.destroy()


