"""Shared theme, workspace navigation and image-first browsing pages."""
from io import BytesIO
from math import ceil
import tkinter as tk
from tkinter import ttk, messagebox
from PIL import Image, ImageTk, ImageOps

from .catalog import CATALOG, DEMO, OPTIONS, page

INK="#172C43"
MUTED="#53697E"
NAVY="#11263B"
TEAL="#08796F"
BG="#F1F5F8"
FONT="Microsoft YaHei UI"


def label(parent, title, size=10, color=INK, bold=False, **kw):
    return tk.Label(parent, text=title, font=(FONT,size,"bold" if bold else "normal"),
                    fg=color, bg=parent.cget("bg"), anchor="w", **kw)


def cover(key, width, height):
    with Image.open(DEMO/"covers"/(key+".img")) as source:
        return ImageTk.PhotoImage(ImageOps.fit(source.convert("RGB"),(width,height),Image.Resampling.LANCZOS))


class Navigation:
    def __init__(self, app):
        self.app = app
        self.active = ""
        self.buttons = {}
        self.images = []
        self.key = tk.StringVar(app.root)
        self.filter = tk.StringVar(app.root,"全部记录")
        self.list_mode = False
        self.number = 0
        bar = tk.Frame(app.root,bg=NAVY,width=158)
        bar.pack(side="left",fill="y")
        bar.pack_propagate(False)
        label(bar,"DataScope",17,"#FAFCFF",True).pack(anchor="w",padx=14,pady=(14,0))
        label(bar,"图文质检    /    0.4",9,"#81CFC4").pack(anchor="w",padx=15,pady=(0,10))
        def group(title):
            label(bar,title,9,"#91A7BB").pack(anchor="w",padx=16,pady=(14,5))
        def item(title,fn):
            b=tk.Button(bar,text=title,anchor="w",bg=NAVY,fg="#D8E6EF",
                        activebackground="#22465C",activeforeground="white",relief="flat",
                        borderwidth=0,padx=12,pady=4,font=(FONT,10),cursor="hand2",
                        command=lambda: self.run(fn))
            b.pack(fill="x",padx=8,pady=1)
            self.buttons[title]=b
            return b
        group("工作空间")
        self.home_button=item("首页",self.home)
        self.samples_button=item("示例中心",self.catalog)
        from .studio import Studio
        self.studio=Studio(self)
        item("质量分析",self.studio.open)
        item("图文语义",lambda:self.studio.open("图文语义"))
        item("导入向导",lambda:self.studio.open("导入向导"))
        self.gallery_button=item("数据画廊",self.gallery)
        self.review_button=item("质量检查与复核",self.review)
        app.leak_button=item("泄漏检测",app.open_leakage)
        item("导出中心",self.studio.exports)
        group("管理")
        item("检查历史",self.history)
        app.log_button=item("操作日志",app.show_operations)
        app.guide_button=item("使用帮助",app.toggle_guide)
        label(bar,"●  本地运行",9,"#86D4BC").pack(side="bottom",anchor="w",padx=17,pady=4)

    def run(self, callback):
        if self.app.pending or not self.app.workspace:
            return
        callback()

    def mount(self, content):
        self.panel=tk.Frame(content,bg=BG)

    def sync(self):
        a=self.app
        key = self.active or ("首页" if a.results is None or a.show_guide else "质量检查与复核")
        for title,b in self.buttons.items():
            b.configure(bg="#136D6A" if title==key else NAVY,
                        fg="white" if title==key else "#D8E6EF")
        if self.active:
            a.start_page.pack_forget()
            a.work_area.pack_forget()
            self.panel.pack(fill="both",expand=True)
        else:
            self.panel.pack_forget()

    def clear(self):
        self.active=""
        self.panel.pack_forget()
        for child in self.panel.winfo_children():
            child.destroy()
        self.images.clear()

    def home(self):
        if self.app.pending:
            return
        self.clear()
        self.app.show_guide=bool(self.app.results)
        self.app._sync_controls()

    def review(self):
        if self.app.pending:
            return
        self.clear()
        self.app.show_guide=False
        self.app._sync_controls()
        if not self.app.results:
            self.app.status.set("请先选择数据文件并开始检查，或从示例中心载入一份数据。")

    def start(self,title,subtitle):
        self.clear()
        self.active=title
        self.app.show_guide=False
        head=tk.Frame(self.panel,bg=BG)
        head.pack(fill="x",pady=(5,14))
        label(head,title,18,INK,True).pack(side="left")
        label(head,subtitle,10,MUTED).pack(side="left",padx=15)
        self.app._sync_controls()
        self.app.root.update_idletasks()
        return head

    def catalog(self):
        a=self.app
        head=self.start("示例中心","选择一份本地数据，自动开始检查")
        ttk.Button(head,text="导入自己的文件",command=a.choose_source).pack(side="right")
        grid=tk.Frame(self.panel,bg=BG)
        grid.pack(fill="both",expand=True)
        h=min(164,max(85,(self.panel.winfo_height()-70)//2-112))
        width=max(130,(self.panel.winfo_width()-56)//4)
        for i,(key,title,note,file) in enumerate(CATALOG):
            card=self.card(grid,i)
            pic=cover(key,width,h)
            self.images.append(pic)
            fn=lambda f=file:self.run(lambda:self.load(f))
            action=tk.Button(card,image=pic,borderwidth=0,background="white",cursor="hand2",command=fn)
            action.pack(fill="x")
            if key=="compare":
                self.compare_demo=action
            label(card,title,12,INK,True).pack(anchor="w",padx=10,pady=(7,0))
            label(card,note,9,MUTED).pack(anchor="w",padx=10)
            ttk.Button(card,text="打开检测" if not file else "载入样例",command=fn).pack(anchor="w",padx=10,pady=8)
        a.status.set("样例均由程序绘制。综合练习、拼花、对比和泄漏案例含人为设置的问题。")

    def load(self,file):
        a=self.app
        if not file:
            a.open_leakage()
            a.leak_window.demo.invoke()
            return
        if file=="grid-compare":
            a.try_sample(True)
            return
        a.mode.current(1)
        def start(dataset):
            a._on_imported(dataset)
            a.check_current(semantic_demo=file=="semantic")
        a._submit(lambda:a.workspace.importer.import_file(DEMO/(file+".parquet")),start,"读取样例")

    def card(self,grid,i):
        r,c=divmod(i,4)
        grid.columnconfigure(c,weight=1,uniform="cards")
        grid.rowconfigure(r,weight=1,uniform="rows")
        item=tk.Frame(grid,bg="white",highlightthickness=1,highlightbackground="#DBE5ED")
        item.grid(row=r,column=c,padx=5,pady=5,sticky="nsew")
        item.grid_propagate(False)
        item.pack_propagate(False)
        return item

    def history(self):
        a=self.app
        self.start("检查历史","每次检查和修正都会留下独立版本。双击打开。")
        table=ttk.Treeview(self.panel,columns=("num","name","rows","date"),show="headings",selectmode="browse")
        for col,name,w in zip(table["columns"],["版本","文件","行数","时间"],[72,320,70,150]):
            table.heading(col,text=name)
            table.column(col,width=w)
        for i,scan in enumerate(a.scans):
            table.insert("","end",str(i),values=(f"#{scan.scan_id}",scan.dataset.source_file,
                                                 scan.dataset.source_rows,scan.completed_at[:19]+" UTC"))
        def open_selected(event=None):
            if table.selection() and not a.pending:
                a.open_history(int(table.selection()[0]))
        table.bind("<Double-Button-1>",open_selected)
        table.bind("<Return>",open_selected)
        ttk.Button(self.panel,text="打开选中版本",command=open_selected).pack(side="bottom",anchor="e",pady=8)
        self.scroll(table,self.panel)
        a.status.set(f"共 {len(a.scans)} 个版本。打开旧版本不会删除其他检查。")

    @staticmethod
    def scroll(table,frame):
        sb=ttk.Scrollbar(frame,command=table.yview)
        table.configure(yscrollcommand=sb.set)
        sb.pack(side="right",fill="y")
        table.pack(fill="both",expand=True)

    def gallery(self):
        a=self.app
        if not a.results:
            self.catalog()
            a.status.set("先载入示例或自己的文件，检查后即可浏览画廊。")
            return
        scan=a.results.scan
        if getattr(self,"last_scan",None)!=scan.scan_id:
            self.key.set("")
            self.filter.set("全部记录")
            self.number=0
        self.last_scan=scan.scan_id
        head=self.start("数据画廊",f"#{scan.scan_id}    {scan.dataset.source_file[:35]}")
        ttk.Button(head,text="返回复核",command=self.review).pack(side="right")
        tools=tk.Frame(self.panel,bg=BG)
        tools.pack(fill="x",pady=(0,8))
        label(tools,"ID 或文字",10,MUTED).pack(side="left",padx=(0,8))
        search=ttk.Entry(tools,textvariable=self.key,width=22)
        search.pack(side="left",fill="x",expand=True,ipady=4)
        search.bind("<Return>",lambda _:self.refresh(0))
        options=ttk.Combobox(tools,textvariable=self.filter,state="readonly",width=13,values=OPTIONS)
        options.pack(side="left",padx=8)
        options.bind("<<ComboboxSelected>>",lambda _:self.refresh(0))
        ttk.Button(tools,text="搜索",width=6,style="Accent.TButton",command=lambda:self.refresh(0)).pack(side="left")
        def reset():
            self.key.set("")
            self.filter.set("全部记录")
            self.refresh(0)
        ttk.Button(tools,text="重置",width=5,command=reset).pack(side="left",padx=5)
        def switch():
            self.list_mode=not self.list_mode
            self.number=0
            self.gallery()
        ttk.Button(tools,text="网格" if self.list_mode else "列表",width=6,command=lambda:self.run(switch)).pack(side="right")
        foot=tk.Frame(self.panel,bg=BG)
        foot.pack(side="bottom",fill="x",pady=(8,0))
        self.total=label(foot,"",10,MUTED)
        self.total.pack(side="left")
        self.next=ttk.Button(foot,text="下一页",command=lambda:self.refresh(self.number+1))
        self.next.pack(side="right")
        self.prev=ttk.Button(foot,text="上一页",command=lambda:self.refresh(self.number-1))
        self.prev.pack(side="right",padx=6)
        self.grid=tk.Frame(self.panel,bg=BG)
        self.grid.pack(fill="both",expand=True)
        self.refresh(self.number)

    def refresh(self,number):
        a=self.app
        if a.pending:
            return
        params=a.results.scan,self.key.get(),self.filter.get(),number,25 if self.list_mode else 8
        a._submit(lambda:page(a.workspace,*params),self.render,"读取画廊")

    def render(self,data):
        count,self.number,last,rows,thumbs=data
        a=self.app
        for child in self.grid.winfo_children():
            child.destroy()
        self.images.clear()
        self.total.configure(text=f"共 {count} 行     ·     第 {self.number+1} / {last+1} 页")
        self.prev.configure(state="normal" if self.number else "disabled")
        self.next.configure(state="normal" if self.number<last else "disabled")
        a.status.set("点击图片或双击列表可编辑。点击「复核」查看大图或处理异常。")
        if not rows:
            label(self.grid,"没有符合条件的记录，请重置筛选。",13,MUTED).pack(pady=80)
            return
        if self.list_mode:
            table=ttk.Treeview(self.grid,columns=("row","id","text","state","rules"),show="headings",selectmode="browse")
            for col,name,w in zip(table["columns"],["行号","ID","文字","状态","问题"],[52,140,200,80,150]):
                table.heading(col,text=name)
                table.column(col,width=w)
            for r in rows:
                table.insert("","end",str(r[0]),values=[str(v).replace("\n"," ") for v in r])
            def edit(_):
                if table.selection():
                    a.edit_record(int(table.selection()[0]))
            table.bind("<Double-Button-1>",edit)
            table.bind("<Return>",edit)
            self.scroll(table,self.grid)
            return
        a.root.update_idletasks()
        height=max(69,min(163,self.grid.winfo_height()//2-110))
        for i,(num,ident,text,state,rules) in enumerate(rows):
            card=self.card(self.grid,i)
            img=None
            if thumbs[num]:
                with Image.open(BytesIO(thumbs[num])) as source:
                    scale=min(height/source.height,(self.grid.winfo_width()/4-18)/source.width)
                    img=ImageTk.PhotoImage(source.resize((int(source.width*scale) or 1,int(source.height*scale) or 1)))
                    self.images.append(img)
            fn=lambda n=num:a.edit_record(n)
            preview=tk.Frame(card,bg="#E5EEF3",height=height)
            preview.pack(fill="x")
            preview.pack_propagate(False)
            tk.Button(preview,image=img,text="" if img else "图片无法读取",bg="#E5EEF3",
                      fg="#B34C28",bd=0,command=fn,cursor="hand2").pack(fill="both",expand=True)
            label(card,f"{num}   ·   {ident[:18]}",10,INK,True).pack(anchor="w",padx=8,pady=(4,0))
            label(card,(text or "缺少文字").replace("\n"," ")[:22],9,MUTED).pack(anchor="w",padx=8)
            actions=tk.Frame(card,bg="white")
            actions.pack(fill="x",padx=6,pady=3)
            label(actions,state,9,"#AF5028" if state in ("排除","待定") else TEAL,True).pack(side="left")
            for title,command in [("编辑",fn),("复核",lambda n=num:a.locate(n))]:
                tk.Button(actions,text=title,fg=TEAL,bd=0,bg="#EDF6F6",command=command,cursor="hand2").pack(side="right",padx=2)


