"""Full-resolution view and synchronized comparison of two source rows."""
from tkinter import ttk, messagebox, simpledialog
import tkinter as tk

from PIL import Image, ImageTk

from .models import ReviewState

NAVY = "#132D44"
MINT = "#86E0D0"
WHITE = "#FFFFFF"
STATES = {ReviewState.RETAINED: "保留", ReviewState.PENDING: "待定", ReviewState.EXCLUDED: "排除"}


class Viewer(tk.Toplevel):
    def __init__(self, app, photos, candidates, index, split=False):
        super().__init__(app.root)
        self.app, self.photos, self.candidates, self.index = app, photos, candidates, index
        self.factor = 1.0
        self.cx = self.cy = .5
        self.panes = []
        self.transient(app.root)
        self.configure(bg="#EDF2F6")
        self.title("DataScope   /   图片工作台")
        w, h = min(1160, self.winfo_screenwidth()-40), min(780, self.winfo_screenheight()-90)
        self.geometry(f"{w}x{h}+{(self.winfo_screenwidth()-w)//2}+30")
        self.minsize(860, 560)
        self.bind("<Escape>", lambda e: self.destroy())
        self.bind("<MouseWheel>", lambda e: self.zoom(1.25 if e.delta > 0 else .8))
        header = tk.Frame(self, bg=NAVY, padx=18, pady=10)
        header.pack(fill="x")
        title = "跨集合核对" if split else "并排对比" if candidates else "查看原图"
        tk.Label(header, text=title, font=("Microsoft YaHei UI", 16, "bold"),
                 bg=NAVY, fg=WHITE).pack(side="left")
        self.level = tk.Label(header, bg=NAVY, fg=MINT, font=("Segoe UI", 12, "bold"), width=7)
        self.level.pack(side="left", padx=12)
        for text, action in [("−", lambda: self.zoom(.8)), ("＋", lambda: self.zoom(1.25)), ("适应窗口", self.reset)]:
            ttk.Button(header, text=text, width=8 if len(text)>1 else 3, command=action).pack(side="left", padx=2)
        ttk.Button(header, text="返回列表" if split else "返回复核", command=self.destroy).pack(side="right")
        tk.Label(header, text="滚轮缩放   /   拖动平移   /   Esc 返回", fg="#C4DBEA",
                 bg=NAVY).pack(side="right", padx=15)
        if candidates:
            score = candidates[index][1]
            evidence = "文件完全相同" if score is None else f"相似候选   ·   64 位图像指纹相差 {score} 位，文件字节不同"
            self.different = (photos[0][0].text or "").strip() != (photos[1][0].text or "").strip()
            self.warning = "文字不同，请核对标注" if self.different else "两条文字相同"
            strip = tk.Frame(self, bg=WHITE, padx=18, pady=9)
            strip.pack(fill="x")
            tk.Label(strip, text=evidence, bg=WHITE, fg=NAVY).pack(side="left")
            tk.Label(strip, text=self.warning, bg=WHITE, fg="#AC481D" if self.different else "#087B78",
                     font=("Microsoft YaHei UI", 10, "bold")).pack(side="left", padx=20)
            if len(candidates)>1:
                chooser = ttk.Combobox(strip, width=19, state="readonly",
                                       values=[f"训练集第 {row} 行" if split else f"对比第 {row} 行" for row, _ in candidates])
                chooser.current(index)
                chooser.pack(side="right")
                chooser.bind("<<ComboboxSelected>>", lambda e: self.switch(chooser.current()))
        if split:
            tk.Label(self, text="左侧为训练集，右侧为测试集。仅供核对，不会修改数据或复核决定。",
                     bg=WHITE, fg=NAVY, pady=10).pack(side="bottom", fill="x")
        elif candidates:
            actions = tk.Frame(self, bg=WHITE, pady=10)
            actions.pack(side="bottom", fill="x")
            for label, keep in [("只保留左图", 0), ("只保留右图", 1), ("两条都保留", None)]:
                ttk.Button(actions, text=label, style="Accent.TButton" if keep is not None else "TButton",
                           command=lambda k=keep: self.decide(k)).pack(side="left", padx=10)
            tk.Label(actions, text="仅更新这两行的决定，原文件不变", bg=WHITE, fg="#526979").pack(side="right", padx=18)
        body = tk.Frame(self, bg="#EDF2F6")
        body.pack(fill="both", expand=True, padx=10, pady=12)
        body.rowconfigure(0, weight=1)
        for idx, (record, im, size, state) in enumerate(photos):
            body.columnconfigure(idx, weight=1, uniform="images")
            panel = tk.Frame(body, bg=WHITE)
            panel.grid(row=0, column=idx, sticky="nsew", padx=6)
            mark = (("训练集", "测试集")[idx] if split else STATES[state] if state else "正常样本")
            tk.Label(panel, text=f"第 {record.source_row} 行    ·    {mark}      {im.width} × {im.height} px    /    {size/1024:.1f} KiB",
                     font=("Microsoft YaHei UI", 11, "bold"), bg=WHITE, fg=NAVY).pack(anchor="w", padx=14, pady=8)
            tk.Label(panel, text=str(record.sample_id)[:56], bg=WHITE, fg="#51677C").pack(anchor="w", padx=14, pady=(0,8))
            caption = tk.Text(panel, wrap="word", height=3, width=10, relief="flat", padx=12, pady=10,
                              bg=WHITE, fg=NAVY, font=("Microsoft YaHei UI", 11))
            caption.insert("1.0", (record.text or "").strip() or "未提供文字")
            caption.configure(state="disabled")
            caption.pack(side="bottom", fill="x")
            c = tk.Canvas(panel, width=100, height=80, bg="#0D1F2D", cursor="fleur", highlightthickness=0)
            c.pack(fill="both", expand=True)
            self.panes.append((c, im))
            c.bind("<Configure>", lambda e: self.draw())
            c.bind("<ButtonPress-1>", self.press)
            c.bind("<B1-Motion>", self.drag)
            c.bind("<Double-Button-1>", lambda e: self.reset())
        self.grab_set()
        self.focus_set()

    def switch(self, index):
        self.destroy()
        self.app.open_image(True, index)

    def decide(self, keep):
        rows = [p[0].source_row for p in self.photos]
        reason = None
        if keep is None:
            if not messagebox.askyesno("保存两条决定", "将两条都标为保留，覆盖这两条原有决定？", parent=self):
                return
        else:
            reason = simpledialog.askstring("确认排除理由",
                f"{self.warning}。\n保留第 {rows[keep]} 行，排除第 {rows[1-keep]} 行。\n将覆盖两条原有决定，请写下排除理由。",
                parent=self)
            if reason is None:
                return
            if not reason.strip():
                messagebox.showinfo("未保存", "排除前请填写理由。", parent=self)
                return
        self.destroy()
        self.app.save_pair(rows, keep, reason)

    def press(self, event):
        self.anchor = event.x, event.y, self.cx, self.cy

    def drag(self, event):
        x, y, cx, cy = self.anchor
        c = event.widget
        self.cx = cx - (event.x-x)/(c.winfo_width()*self.factor)
        self.cy = cy - (event.y-y)/(c.winfo_height()*self.factor)
        self.draw()

    def reset(self):
        self.factor = 1
        self.draw()

    def zoom(self, step):
        self.factor = min(12, max(1, self.factor*step))
        self.draw()

    def draw(self):
        self.level.configure(text=f"{self.factor:.0%}")
        edge = .5/self.factor
        self.cx = max(edge, min(1-edge, self.cx))
        self.cy = max(edge, min(1-edge, self.cy))
        for c, im in self.panes:
            w, h = c.winfo_width(), c.winfo_height()
            scale = min(w/im.width, h/im.height)*self.factor
            dx, dy = min(w/scale, im.width), min(h/scale, im.height)
            x = min(im.width-dx, max(0, im.width*self.cx - dx/2))
            y = min(im.height-dy, max(0, im.height*self.cy - dy/2))
            preview = im.resize((max(1,round(dx*scale)), max(1,round(dy*scale))),
                                Image.Resampling.BILINEAR, box=(x,y,x+dx,y+dy))
            c.photo = ImageTk.PhotoImage(preview, master=c)
            c.delete("all")
            c.create_image(w/2, h/2, image=c.photo)
