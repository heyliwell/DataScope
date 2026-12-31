"""Independent, read-only comparison of training and test snapshots."""
from pathlib import Path
from tempfile import TemporaryDirectory
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .errors import DataScopeError
from .leakage import LeakageService
from .viewer import Viewer


class LeakageWindow(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app.root)
        self.root = self
        self.app = app
        self.paths = [None, None]
        self.audit = self.temp = self.job = None
        self.title("DataScope · 数据泄漏检测")
        self.transient(app.root)
        self.geometry(f"1030x{min(730, self.winfo_screenheight()-92)}+60+32")
        self.minsize(870, 605)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Destroy>", self.release)
        self.bind("<Escape>", lambda e: self.close())
        header = tk.Frame(self, bg="#132D44", padx=22, pady=14)
        header.pack(fill="x")
        tk.Label(header, text="训练集与测试集", font=("Microsoft YaHei UI", 17, "bold"),
                 bg="#132D44", fg="white").pack(side="left")
        tk.Label(header, text="检查图片是否跨集合重复", bg="#132D44", fg="#BDDFE4").pack(side="left", padx=12)
        self.demo = ttk.Button(header, text="一键体验样例", command=self.example, style="Accent.TButton")
        self.demo.pack(side="right")
        main = ttk.Frame(self, padding=15)
        main.pack(fill="both", expand=True)
        files = ttk.Frame(main, style="Panel.TFrame", padding=12)
        files.pack(fill="x")
        files.columnconfigure((0,1), weight=1, uniform="sets")
        self.pickers = []
        for i, name in enumerate(("训练集", "测试集")):
            btn = ttk.Button(files, command=lambda index=i: self.choose(index))
            btn.grid(row=0, column=i, padx=(0,8), sticky="ew")
            self.pickers.append(btn)
        self.start = ttk.Button(files, text="开始检测", style="Accent.TButton", command=self.scan)
        self.start.grid(row=0, column=2)
        self.notice = tk.StringVar(value="选择两个 Parquet 文件，或点击右上角体验样例。只读检查，不修改原文件。")
        ttk.Label(files, textvariable=self.notice, style="PanelMuted.TLabel", wraplength=815).grid(
            row=1,column=0,columnspan=3,sticky="w",pady=(9,0))
        stats = ttk.Frame(main)
        stats.pack(fill="x", pady=10)
        self.numbers = []
        for i, (title, ink) in enumerate([("训练集 / 测试集", "#163550"), ("完全重复", "#AE431C"),
                                          ("仅相似", "#5746AF"), ("待核对占比", "#087B78")]):
            stats.columnconfigure(i, weight=1, uniform="stats")
            block = tk.Frame(stats, bg="white", padx=15, pady=8)
            block.grid(row=0, column=i, sticky="ew", padx=(0,7 if i<3 else 0))
            tk.Label(block, text=title, bg="white", fg="#51677C").pack(anchor="w")
            value = tk.Label(block, text="—", bg="white", fg=ink, font=("Segoe UI", 19, "bold"))
            value.pack(anchor="w")
            self.numbers.append(value)
        body = ttk.Frame(main, style="Panel.TFrame", padding=14)
        body.pack(fill="both", expand=True)
        self.summary = tk.StringVar()
        ttk.Label(body, textvariable=self.summary, style="Panel.TLabel", wraplength=805).pack(anchor="w", pady=(0,9))
        bottom = ttk.Frame(body, style="Panel.TFrame")
        bottom.pack(side="bottom", fill="x", pady=(12,0))
        self.inspect = ttk.Button(bottom, text="并排核对", style="Accent.TButton", command=self.compare)
        self.inspect.pack(side="left")
        self.save = ttk.Button(bottom, text="保存 HTML 报告", command=self.export)
        self.save.pack(side="right")
        self.status = tk.StringVar()
        ttk.Label(bottom, textvariable=self.status, style="PanelMuted.TLabel", wraplength=475).pack(side="left", padx=10)
        self.table = ttk.Treeview(body, columns=("row","type","train","count","bits"), height=6,
                                  selectmode="browse", show="headings")
        for key, title, width in zip(self.table["columns"],
                ("测试行", "匹配类型", "训练行", "匹配数量", "指纹差异"), (95,165,220,100,135)):
            self.table.heading(key, text=title)
            self.table.column(key, width=width, anchor="center")
        self.table.tag_configure("near", foreground="#5443A1", background="#F5F3FF")
        self.table.tag_configure("exact", foreground="#963919", background="#FFF5EA")
        scroll = ttk.Scrollbar(body, command=self.table.yview)
        self.table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.table.pack(fill="both", expand=True)
        self.table.bind("<<TreeviewSelect>>", lambda e: self.controls())
        self.table.bind("<Double-Button-1>", lambda e: self.compare())
        self.table.bind("<Return>", lambda e: self.compare())
        self.clear()
        self.grab_set()

    def release(self, event):
        if event.widget is self and self.temp:
            folder, self.temp = self.temp, None
            if self.job:
                self.job.add_done_callback(lambda _: folder.cleanup())
            else:
                folder.cleanup()

    def clear(self):
        if self.temp:
            self.temp.cleanup()
        self.audit = self.temp = None
        self.table.delete(*self.table.get_children())
        for number in self.numbers:
            number.configure(text="—")
        self.summary.set("每行代表一个测试样本。相同 ID 或同类标签不会单独触发提示。")
        self.status.set("可双击结果查看原图。")
        self.controls()

    def controls(self):
        for i, btn in enumerate(self.pickers):
            label = ("训练集", "测试集")[i]
            path = self.paths[i]
            btn.configure(text=f"{label}    {path.name[:30]}" if path else f"选择{label}")
        for btn, active in [(self.demo, True), (self.start, all(self.paths)), (self.save, self.audit),
                            (self.inspect, self.table.selection()), *((b, True) for b in self.pickers)]:
            btn.configure(state="normal" if active and self.job is None else "disabled")

    def choose(self, index):
        name = filedialog.askopenfilename(parent=self, title="选择训练集" if index==0 else "选择测试集",
                                          filetypes=[("Parquet","*.parquet")])
        if name:
            self.paths[index] = Path(name)
            self.clear()
            self.notice.set("两份文件各需 id、text、image_base64 三列，每份最多 1,000 行、25 MiB。")

    def example(self):
        folder = Path(__file__).resolve().parents[2] / "demo"
        self.paths = [folder / "leakage-train.parquet", folder / "leakage-test.parquet"]
        self.notice.set("几何拼花练习版 · 人为加入 2 张原图、2 张压缩图和 2 张缩放图。请尝试双击第 6 行。")
        self.scan()

    def submit(self, task, done, status):
        self.status.set(status)
        self.job = self.app.pool.submit(task)
        self.controls()

        def poll():
            if not self.job.done():
                self.after(25, poll)
                return
            job, self.job = self.job, None
            try:
                result = job.result()
            except Exception as exc:
                note = str(exc) if isinstance(exc, (DataScopeError, ValueError)) else "请检查文件及目录权限。"
                if isinstance(exc, FileExistsError):
                    note = "为保护已有文件，请使用新文件名。"
                self.status.set("未完成，可重试。")
                messagebox.showerror("操作未完成", note, parent=self)
            else:
                done(result)
            self.controls()
        self.after(25, poll)

    def scan(self):
        if self.job:
            return
        self.clear()
        try:
            self.temp = TemporaryDirectory(prefix="split-", dir=self.app.workspace.repository.data_root)
        except OSError:
            messagebox.showerror("无法开始检测", "请检查本地临时目录的空间和权限。", parent=self)
            return
        self.service = LeakageService(Path(self.temp.name))
        paths = tuple(self.paths)
        self.submit(lambda: self.service.run(*paths), self.display, "正在比对两份文件中的图片…")

    def display(self, audit):
        self.audit = audit
        for label, val in zip(self.numbers, [f"{audit.train.source_rows} / {audit.test.source_rows}",
                                             audit.exact, len(audit.matches)-audit.exact, audit.rate]):
            label.configure(text=str(val))
        self.summary.set(audit.summary)
        for row, pairs in audit.matches.items():
            exact = pairs[0].bits is None
            kind = ("完全重复 + 相似" if pairs[-1].bits is not None else "完全重复") if exact else "仅相似"
            refs = "、".join(str(p.train) for p in pairs[:5]) + (" 等" if len(pairs)>5 else "")
            evidence = "字节相同" if exact else f"{pairs[0].bits} / 64 位"
            self.table.insert("", "end", str(row), values=(row, kind, refs, len(pairs), evidence),
                              tags=("exact" if exact else "near",))
        if audit.matches:
            self.table.selection_set(str(next(iter(audit.matches))))
        self.status.set(f"未能比对的图片：训练集 {len(audit.skipped_train)} 张，测试集 {len(audit.skipped_test)} 张。")

    def compare(self, index=0):
        if self.job or not self.table.selection():
            return
        row = int(self.table.selection()[0])
        matches = [(m.train, m.bits) for m in self.audit.matches[row]]

        def show(photos):
            self.status.set(f"测试第 {row} 行，左侧为训练图。")
            self.viewer = Viewer(self, photos, matches, index, split=True)
            self.viewer.bind("<Destroy>", lambda e: self.grab_set() if e.widget is self.viewer else None)

        self.submit(lambda: self.service.photos(self.audit, row, index), show, "读取两份快照…")

    def open_image(self, compare, index):
        self.compare(index)

    def export(self):
        path = filedialog.asksaveasfilename(parent=self, title="另存为新报告", defaultextension=".html",
                                            initialfile="DataScope-跨集合检查.html", filetypes=[("HTML","*.html")])
        if path:
            self.submit(lambda: self.service.save(self.audit, path),
                        lambda _: self.status.set("已保存报告：" + Path(path).name), "生成报告…")

    def close(self):
        if self.job:
            return
        self.clear()
        self.destroy()
