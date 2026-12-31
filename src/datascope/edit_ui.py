"""Edit a working copy, leaving the input and earlier scans untouched."""
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from PIL import ImageTk, ImageOps
from .editing import pending_edits
from .navigation import label, INK, MUTED, TEAL, BG


class EditDialog(tk.Toplevel):
    def __init__(self,app,record,image,events):
        super().__init__(app.root)
        self.app,self.row,self.replacement=app,record,None
        self.title(f"编辑第 {record.source_row} 行")
        self.transient(app.root)
        self.configure(bg=BG)
        self.geometry("850x590")
        self.minsize(790,555)
        self.bind("<Escape>",lambda _:self.destroy())
        top=tk.Frame(self,bg=BG,padx=20,pady=13)
        top.pack(fill="x")
        label(top,f"编辑第 {record.source_row} 行",16,INK,True).pack(side="left")
        label(top,"保存到新版本，原文件不变",10,TEAL).pack(side="right")
        footer=tk.Frame(self,bg=BG,padx=18,pady=12)
        footer.pack(side="bottom",fill="x")
        self.save_button=ttk.Button(footer,text="保存并重新检查",style="Accent.TButton",command=self.save)
        self.save_button.pack(side="right")
        ttk.Button(footer,text="取消",command=self.destroy).pack(side="right",padx=9)
        for title,original in [("撤销上次修改",False),("恢复原始行",True)]:
            ttk.Button(footer,text=title,state="normal" if pending_edits(events) else "disabled",
                       command=lambda v=original:self.undo(v)).pack(side="left",padx=3)
        left=tk.Frame(self,bg="white",padx=14,pady=14,width=318)
        left.pack(side="left",fill="y",padx=(18,10))
        left.pack_propagate(False)
        label(left,"图片",11,INK,True).pack(anchor="w")
        self.preview=tk.Label(left,bg="#EDF2F5",fg=MUTED)
        self.preview.pack(fill="both",expand=True,pady=8)
        self.show_image(image)
        self.filename=label(left,"当前版本",9,MUTED)
        self.filename.pack(anchor="w")
        ttk.Button(left,text="替换图片",command=self.pick).pack(fill="x",pady=8)
        label(left,"PNG / JPEG    ·    ≤ 2 MiB，400 万像素",9,MUTED).pack(anchor="w")
        right=tk.Frame(self,bg="white",padx=18,pady=12)
        right.pack(side="left",expand=True,fill="both",padx=(0,18))
        label(right,"样本 ID",10,INK,True).pack(anchor="w")
        self.ident=ttk.Entry(right)
        self.ident.insert(0,record.sample_id)
        self.ident.pack(fill="x",pady=(3,10),ipady=4)
        label(right,"文字与标注",10,INK,True).pack(anchor="w")
        self.text=tk.Text(right,height=4,wrap="word",bg=BG,fg=INK,relief="flat",pady=8,padx=9,font=("Microsoft YaHei UI",10))
        self.text.insert("1.0",record.text or "")
        self.text.pack(fill="x",pady=(3,8))
        label(right,"修改原因（必填）",10,INK,True).pack(anchor="w")
        self.reason=ttk.Entry(right)
        self.reason.pack(fill="x",pady=(3,8),ipady=4)
        label(right,"修改后会重算关联问题。本行原复核决定及人工标错将重置。",9,MUTED,wraplength=405,justify="left").pack(anchor="w")
        label(right,"本行修改记录",10,INK,True).pack(anchor="w",pady=(8,3))
        log=tk.Text(right,height=3,wrap="word",bg=BG,relief="flat",fg=MUTED,font=("Microsoft YaHei UI",9))
        for event in reversed(events):
            log.insert("end",f"#{event['scan_id']}   {event['reason']}\n")
            for field,(x,y) in event["delta"].items():
                log.insert("end",f"{field}   {x} → {y}\n")
        if not events:
            log.insert("end","还没有修改记录")
        log.configure(state="disabled")
        log.pack(fill="both",expand=True)
        self.grab_set()

    def show_image(self,image):
        self.photo=ImageTk.PhotoImage(ImageOps.contain(image,(282,282)),master=self) if image else None
        self.preview.configure(image=self.photo or "",text="" if image else "图片缺失或损坏")

    def pick(self):
        name=filedialog.askopenfilename(parent=self,filetypes=[("PNG / JPEG","*.png *.jpg *.jpeg")])
        if not name:
            return
        from .editing import replacement_bytes
        from .errors import DataScopeError
        from io import BytesIO
        from PIL import Image
        try:
            with Image.open(BytesIO(replacement_bytes(name))) as im:
                self.show_image(ImageOps.exif_transpose(im))
        except DataScopeError as exc:
            messagebox.showerror("未替换",str(exc),parent=self)
            return
        self.replacement=Path(name)
        self.filename.configure(text=self.replacement.name[:35])

    def save(self):
        ident=self.ident.get()
        text=self.text.get("1.0","end-1c")
        if not text and self.row.text is None:
            text=None
        reason=self.reason.get().strip()
        if not ident.strip() or not reason:
            messagebox.showinfo("请补充信息","样本 ID 和修改原因不能为空。",parent=self)
            return
        self.commit("edit",ident,text,reason,self.replacement)

    def undo(self,original):
        if messagebox.askyesno("恢复此行","只恢复本行内容，并保存为新的检查版本。是否继续？",parent=self):
            self.commit("undo",original)

    def commit(self,method,*args):
        app=self.app
        scan=app.results.scan.scan_id
        num=self.row.source_row
        self.withdraw()
        def task():
            ref=getattr(app.workspace.editor,method)(scan,num,*args)
            return app.workspace.checker.get_results(ref.scan_id),app.workspace.reviewer.list_scans()
        def saved(result):
            self.destroy()
            app.dataset=None
            app._history(result[1])
            app._show_new_result(result[0])
            app.locate(num)
            app.source.set(f"已生成版本 #{result[0].scan.scan_id}，第 {num} 行已重新检查。旧版可在检查历史中查看。")
        def failed():
            self.deiconify()
            self.grab_set()
        app._submit(task,saved,"正在保存新版本并重新验证",failed)
