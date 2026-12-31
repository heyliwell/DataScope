"""Launch page and file confirmation."""
import tkinter as tk
from tkinter import ttk
from .navigation import BG, INK, MUTED, TEAL, label, cover


class Welcome(tk.Frame):
    def __init__(self,parent,app):
        super().__init__(parent,bg=BG)
        self.app=app
        hero=tk.Frame(self,bg="white",padx=28,pady=24)
        hero.pack(fill="x",pady=(4,18))
        self.kicker=label(hero,"本地工作空间    /    图文数据",10,TEAL,True)
        self.kicker.pack(anchor="w")
        self.title=label(hero,"",22,INK,True)
        self.title.pack(anchor="w",pady=(6,4))
        self.copy=label(hero,"",11,MUTED)
        self.copy.pack(anchor="w")
        row=tk.Frame(hero,bg="white")
        row.pack(fill="x",pady=(18,0))
        self.primary=ttk.Button(row,style="Accent.TButton")
        self.primary.pack(side="left",ipady=3)
        self.secondary=ttk.Button(row)
        self.secondary.pack(side="left",padx=9,ipady=3)
        self.resume=ttk.Button(row,text="返回当前检查",command=app.nav.review)
        head=tk.Frame(self,bg=BG)
        head.pack(fill="x",pady=(0,10))
        label(head,"试用合成数据",14,INK,True).pack(side="left")
        tk.Button(head,text="全部示例  →",bg=BG,fg=TEAL,bd=0,cursor="hand2",
                  command=lambda:app.nav.run(app.nav.catalog)).pack(side="right")
        cards=tk.Frame(self,bg=BG)
        cards.pack(fill="both",expand=True)
        self.images=[]
        self.cards=[]
        for i,(key,name,caption,file) in enumerate([
            ("apple","苹果插画","24 张合成插画","sample-apple"),
            ("car","汽车插画","24 张合成插画","sample-car"),
            ("leakage","测试集泄漏","比对两份数据中的重叠图片",None)]):
            cards.columnconfigure(i,weight=1,uniform="home")
            card=tk.Frame(cards,bg="white")
            card.grid(row=0,column=i,sticky="nsew",padx=(0,10) if i!=2 else 0)
            card.pack_propagate(False)
            btn=tk.Button(card,borderwidth=0,bg="white",cursor="hand2",
                          command=lambda f=file:app.nav.run(lambda:app.nav.load(f)))
            btn.pack(fill="x")
            self.cards.append((key,btn))
            label(card,name,12,INK,True).pack(anchor="w",padx=12,pady=(6,0))
            label(card,caption,9,MUTED).pack(anchor="w",padx=12)
        cards.rowconfigure(0,weight=1)
        self.after_id=None
        cards.bind("<Configure>",self.layout)
        label(self,"文件保存在本机。支持含 id、text、image_base64 三列的 Parquet，最多 1,000 行、25 MiB。",9,MUTED).pack(anchor="w",pady=12)

    def layout(self,event):
        if self.after_id:
            self.after_cancel(self.after_id)
        def resize():
            self.after_id=None
            self.images.clear()
            for key,button in self.cards:
                pic=cover(key,max(10,event.width//3-6),max(30,event.height-78))
                self.images.append(pic)
                button.configure(image=pic)
        self.after_id=self.after(45,resize)

    def refresh(self,ready):
        a=self.app
        data=None if a.show_guide else a.dataset
        self.title.configure(text="文件已就绪" if data else "检查图文，修复有价值的样本")
        self.copy.configure(text=(f"{data.source_file[:46]}   ·   {data.source_rows} 行" if data else
                                  "从本地文件开始，或试用一份带有缺失文字、损坏图片和重复编号的练习数据。"))
        state="normal" if ready else "disabled"
        self.primary.configure(text="开始检查" if data else "选择文件",command=a.check_current if data else a.choose_source,state=state)
        self.secondary.configure(text="重新选择" if data else "体验拼花样例",command=a.choose_source if data else a.try_sample,state=state)
        if a.results:
            self.resume.pack(side="left")
        else:
            self.resume.pack_forget()
