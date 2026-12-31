"""Analytics workspace. Rendering stays on Tk's thread."""
from collections import Counter
from io import BytesIO
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog
from PIL import Image,ImageTk
from .navigation import label, BG, TEAL, INK, MUTED, NAVY, FONT, DEMO
from .analysis import distribution_hint, stages, groups, batch, RULES
from .formats import records,convert
from .models import ReviewState as State
from .images import ImageDecoder
from .semantics import rank,MODELS,suggestions

AMBER="#B45624"


def button(p,t,f):
    b=ttk.Button(p,text=t,command=f)
    b.pack(side="left",padx=(0,6))
    return b


def tile(p,bg="white"):
    return tk.Frame(p,bg=bg,padx=15,pady=10)


def rate(data):
    n,bad=data[:2]
    return f"{100*(n-bad)/n:.1f}%" if n else "—"


def bars(p,title,data,total,color=TEAL,select=None):
    label(p,title,11,INK,True).pack(fill="x",pady=(0,6))
    for name,num in data:
        line=tk.Frame(p,bg="white")
        line.pack(fill="x",expand=True)
        label(line,name,9,MUTED,width=10).pack(side="left")
        label(line,str(num),10,INK,True,width=4).pack(side="right",padx=(10,0))
        track=tk.Frame(line,bg="#E9F0F4",height=9)
        track.pack(fill="x",expand=True,side="left")
        if num: tk.Frame(track,bg=color).place(relwidth=num/max(total,1),relheight=1)


        if select:
            for widget in [line,*line.winfo_children(),*track.winfo_children()]:
                widget.configure(cursor="hand2")
                widget.bind("<Button-1>",lambda e,k=name:select(k))


class Studio:
    def __init__(self,nav):
        self.nav=nav
        self.a=nav.app
        self.undo={}

    def task(self,fn,show):
        def run():
            try:
                return fn(),None
            except Exception as exc:
                return None,str(exc) or "请检查文件、模型和运行依赖。"
        def done(pair):
            value,error=pair
            self.a.status.set(error or "分析完成")
            if error:
                messagebox.showwarning("无法完成",error,parent=self.a.root)
            else:
                show(value)
        self.a._submit(run,done,"正在本机处理，请稍候")

    def open(self,page="质量概览"):
        a=self.a
        if a.pending:
            return
        if a.unsaved_decision():
            return messagebox.showinfo("先保存决定","当前行有未保存的决定。")
        if not a.results and page not in ("导入向导","类别分布"):
            page="图文语义" if page=="图文语义" else "质量概览"
        self.scan=a.results.scan if a.results else None
        self.ws=a.workspace
        self.page=page
        standalone=page in ("图文语义","导入向导")
        title=page if standalone else "质量分析"
        head=self.nav.start(title,f"#{self.scan.scan_id}   {self.scan.dataset.source_file[:32]}" if self.scan and page!="导入向导" else "选择练习或导入文件")
        if self.scan and not standalone:
            ttk.Button(head,text="导出中心  →",command=self.exports,style="Accent.TButton").pack(side="right")
        p=self.nav.panel
        tabs=tk.Frame(p,bg=BG)
        if not standalone:
            tabs.pack(fill="x",pady=(0,10))
        for name in ("质量概览","清洗对比","重复分组","类别分布","批量复核"):
            tk.Button(tabs,text=name,command=lambda n=name:self.open(n),relief="flat",bd=0,
                      bg=TEAL if page==name else "white",fg="white" if page==name else INK,
                      padx=10,pady=6,font=(FONT,10),cursor="hand2").pack(side="left",padx=(0,4))
        self.body=tk.Frame(p,bg=BG)
        self.body.pack(fill="both",expand=True)
        if page=="导入向导":
            return self.wizard()
        if page=="类别分布":
            return self.classes()
        if page=="图文语义":
            return self.semantic()
        if not self.scan:
            return self.examples()
        if page in ("质量概览","清洗对比"):
            self.task(lambda:stages(self.ws,self.scan),self.dashboard)
        elif page=="重复分组":
            self.task(lambda:(self.rows(),self.issues()),self.duplicates)
        else:
            self.task(self.issues,self.bulk)

    def rows(self):
        return list(self.ws.parquet.iter_rows(self.scan.dataset))

    def issues(self):
        return self.ws.repository.get_issues(self.scan.scan_id)

    def strip(self,text):
        p=tile(self.body)
        p.pack(fill="x",pady=(0,9))
        label(p,text,10,MUTED).pack(side="left",padx=(0,12))
        return p

    def examples(self):
        p=self.strip("加载练习后，回到「质量分析」")
        button(p,"综合修复  ·  200 行",lambda:self.nav.run(lambda:self.nav.load("sample-practice")))
        button(p,"图文错配  ·  24 行",lambda:self.nav.run(lambda:self.nav.load("semantic")))

    def drill(self,name):
        from .desktop import FILTERS
        if self.a.pending:
            return
        key=next(k for k,v in RULES.items() if v==name)
        self.nav.review()
        self.a.filter_choice.set(next(k for k,v in FILTERS.items() if v==key))
        self.a.apply_filter()

    def dashboard(self,value):
        data,dist,edits=value
        before,now,out=data
        rules=list(RULES.values())[:{"1.0":3,"2.0":4,"3.0":5}[self.scan.rule_set_version]]
        compare=self.page=="清洗对比"
        row=tk.Frame(self.body,bg=BG)
        row.pack(fill="x",pady=(0,10))
        results=self.a.results
        total=results.summary.issue_row_count
        cards=([(t,rate(d),f"{d[0]} 行    /    {d[1]} 行异常") for t,d in zip(("01    原始通过率","02    当前通过率","03    预计导出通过率"),data)] if compare else
               [("规则通过率",rate(now),f"{now[0]-now[1]} 行通过"),("自动异常行",now[1],f"共 {now[0]} 行"),
                ("已复核",f"{total-results.pending_count} / {total}","含人工标记"),("预计导出",out[0],f"排除 {now[0]-out[0]} 行")])
        for i,(title,num,note) in enumerate(cards):
            row.columnconfigure(i,weight=1,uniform="cards")
            c=tile(row,NAVY if not i else "white")
            c.grid(row=0,column=i,sticky="nsew",padx=(0,7))
            label(c,title,10,"#B5DCD9" if not i else MUTED).pack(fill="x")
            label(c,str(num),21,"white" if not i else TEAL,True).pack(fill="x")
            label(c,note,9,"#B5DCD9" if not i else MUTED).pack(fill="x")
        actions=self.strip(f"同规则复查   ·   {edits} 次编辑   ·   待定 {results.pending_count} 行将保留")
        button(actions,"复核样本",self.nav.review)
        if compare:
            button(actions,"导出副本与报告",self.a.choose_export)
            if self.a.output_directory:
                button(actions,"查看报告",self.a.open_report)
            t=self.table(["指标","原始","当前","预计导出","较原始变化"])
            for i,title in enumerate(["样本总数","自动异常行",*rules]):
                delta=out[i]-before[i]
                t.tag_configure("gain",foreground=TEAL,background="#E7F5F0")
                t.tag_configure("risk",foreground=AMBER,background="#FFF3E8")
                t.insert("","end",tags=(("gain" if delta<0 else "risk"),) if i and delta else (),values=(title,*[d[i] for d in data],f"{delta:+}" if delta else "—"))
        else:
            button(actions,"查看清洗对比",lambda:self.open("清洗对比"))
            grid=tk.Frame(self.body,bg=BG)
            grid.pack(fill="both",expand=True)
            for i,(title,items) in enumerate([("命中规则   ·   点击查看样本",zip(rules,now[2:])),
                    ("图片长边   /   像素",dist[0].items()),("文本长度   /   字符",dist[1].items()),
                    ("有效图片   /   格式与方向",(dist[2]+dist[3]).items())]):
                r,c=divmod(i,2)
                grid.rowconfigure(r,weight=1,uniform="r")
                grid.columnconfigure(c,weight=1,uniform="c")
                box=tile(grid)
                box.grid(row=r,column=c,sticky="nsew",padx=(0,7),pady=(0,7))
                pairs=list(items)
                bars(box,title,pairs,max((n for _,n in pairs),default=1),AMBER if not i else TEAL,self.drill if not i else None)

    def table(self,titles,parent=None):
        frame=tk.Frame(parent or self.body,bg="white")
        frame.pack(fill="both",expand=True)
        t=ttk.Treeview(frame,columns=titles,show="headings",height=4)
        scroll=ttk.Scrollbar(frame,command=t.yview)
        scroll.pack(side="right",fill="y")
        t.configure(yscrollcommand=scroll.set)
        for title in titles:
            t.heading(title,text=title)
            t.column(title,width=80,minwidth=35,anchor="center")
        t.pack(fill="both",expand=True)
        return t

    def semantic(self):
        p=self.strip("本地 CLIP    /    英文或双语标签")
        button(p,"载入错配练习",lambda:self.nav.run(lambda:self.nav.load("semantic")))
        if self.scan:
            button(p,"开始语义核对",self.infer)
        label(self.body,"从本集已有标签中推荐，缺失标签优先显示。请核对后再采纳，分数不是概率。",10,MUTED).pack(anchor="w")
        label(self.body,"练习含 24 张合成图片，人工调换了 4 条标签。载入后自动开始核对。",10,MUTED).pack(anchor="w")

    def infer(self):
        if self.a.pending:
            return
        if not (MODELS/"tokenizer.json").is_file():
            return messagebox.showinfo("缺少本地模型","请按 README.md 安装语义模块，基础检查可继续使用。")
        def work():
            rows=self.rows()
            return rows,rank(rows)
        self.task(work,self.ranking)

    def ranking(self,value):
        rows,scores=value
        for c in self.body.winfo_children():
            c.destroy()
        proposed = suggestions(rows, scores)
        sid = self.scan.scan_id
        self.strip(f"待核对 {len(proposed)} 行（含缺失 {sum(s[0] is None for s in scores)} 行）    /    已评分 {len(scores)}    /    跳过 {len(rows)-len(scores)}    ·    余弦分差 ≥ 0.02，仅供参考")
        side=tile(self.body)
        side.pack(side="right",fill="y",padx=(8,0))
        img=label(side,"")
        img.pack()
        info=label(side,"",10,INK,True,wraplength=220,justify="left")
        info.pack(pady=8)
        t=self.table(["源行","原文","候选","原分","最高分","分差"])
        t.tag_configure("risk",foreground=AMBER,background="#FFF4E9")
        for d,n,key,x,y in scores:
            t.insert("","end",iid=str(n),values=(n,(rows[n-1].text or "").strip()[:25] or "〔缺失〕",key[:25], "—" if x is None else f"{x:.3f}",f"{y:.3f}", "待补" if d is None else f"{d:.3f}"),tags=("risk" if n in proposed else "ok",))
        def preview(event):
            if t.selection():
                n=int(t.selection()[0])
                png,_=ImageDecoder().thumbnail(rows[n-1].image_base64)
                im=Image.open(BytesIO(png))
                im.thumbnail((218,180))
                img.photo=ImageTk.PhotoImage(im)
                img.configure(image=img.photo)
                old = (rows[n-1].text or "").strip() or "〔缺失〕"
                candidate = proposed.get(n, "无需变更")
                info.configure(text=f"第 {n} 行    {old[:50]}\n建议    {candidate[:60]}")
                accept.configure(state="normal" if n in proposed else "disabled")

        def adopt():
            app = self.a
            if app.pending or not t.selection() or not app.results or app.results.scan.scan_id != sid:
                return
            n = int(t.selection()[0])
            if n not in proposed or app.unsaved_decision():
                return
            row = rows[n-1]
            new = proposed[n]
            action = "补全" if not (row.text or "").strip() else "修正"
            note = f"人工采纳 CLIP 建议（{action}标签）"
            if not messagebox.askokcancel("确认采纳", f"第 {n} 行将改为「{new}」。\n保存到新版本并重查，本行原复核决定将重置。", parent=app.root):
                return

            def save():
                ref = self.ws.editor.edit(sid, n, row.sample_id, new, note)
                return self.ws.checker.get_results(ref.scan_id), self.ws.reviewer.list_scans()

            def done(value):
                app.dataset = None
                app._history(value[1])
                app._show_new_result(value[0])
                app.locate(n)
                app.source.set(f"已{action}第 {n} 行。原件保留，可在检查历史查看旧版。")

            app._submit(save, done, "保存建议并重新检查")

        accept = ttk.Button(side,text="采纳建议",command=adopt,state="disabled",style="Accent.TButton")
        accept.pack(pady=6)
        t.bind("<<TreeviewSelect>>",preview)
        ttk.Button(side,text="核对并修改",command=lambda:t.selection() and self.a.edit_record(int(t.selection()[0]))).pack()
        if scores:
            t.selection_set(str(scores[0][1]))

    def duplicates(self,value):
        rows,issues=value
        sets=list(groups(rows,issues))
        self.strip(f"{len(sets)} 组直接匹配   ·   优先文本非空、像素较多的行，同分取首行。相似组可能重叠。")
        if not sets:
            button(self.strip("体验相似图片与文字冲突"),"载入拼花练习",lambda:self.nav.load("grid-compare"))
            return
        t=self.table(["组","源行","建议","分辨率","文本","提示"])
        members={}
        for j,(nums,sizes,conflict) in enumerate(sets,1):
            for n in nums:
                w,h=sizes[n]
                k=t.insert("","end",values=(j,n,"优先保留" if n==nums[0] else "核对",f"{w}×{h}",
                                    (rows[n-1].text or "")[:18],"文字不同" if conflict else ""))
                members[k]=nums
        p=self.strip("双击查看图片")
        t.bind("<Double-1>",lambda e:t.selection() and self.a.locate(int(t.item(t.selection()[0],"values")[1])))
        def accept():
            if t.selection():
                nums=members[t.selection()[0]]
                self.apply([(nums[0],State.RETAINED,None)])
        button(p,"保留所选组的推荐行",accept)
        button(p,"批量复核其他行",lambda:self.open("批量复核"))

    def bulk(self,issues):
        p=self.strip("按 Ctrl 或 Shift 多选")
        t=self.table(["源行","命中规则","决定","理由"])
        for i in issues:
            t.insert("","end",iid=str(i.source_row),values=(i.source_row,
                "、".join(RULES.get(f.rule,"人工") for f in i.findings),
                dict(pending="待定",retained="保留",excluded="排除")[i.state],i.reason or ""))
        def choose(state):
            if not t.selection():
                return
            reason=None
            if state==State.EXCLUDED:
                reason=simpledialog.askstring("排除理由","为本批记录填写理由",parent=self.a.root)
                if not reason or not reason.strip():
                    return
            self.apply([(int(n),state,reason) for n in t.selection()])
        button(p,"保留",lambda:choose(State.RETAINED))
        button(p,"排除",lambda:choose(State.EXCLUDED))
        if self.scan.scan_id in self.undo:
            button(p,"撤销上批",lambda:self.apply(*self.undo[self.scan.scan_id]))

    def apply(self,decisions,expected=None):
        sid=self.scan.scan_id
        if self.a.pending or not messagebox.askokcancel("确认更新",f"将更新 {len(decisions)} 行的复核决定，覆盖已有决定。"):
            return
        def save():
            previous=batch(self.ws.repository,sid,decisions,expected)
            return previous,self.ws.checker.get_results(sid)
        def done(pair):
            previous,results=pair
            if expected:
                self.undo.pop(sid,None)
            else:
                self.undo[sid]=previous
            self.a.output_directory=None
            self.a.filter_choice.set("全部异常")
            self.a._set_detail(None)
            self.a._render(results)
            self.open("批量复核")
        self.task(save,done)

    def classes(self):
        p=self.strip("按 text 整列作为类别")
        def analyze(paths):
            def count(rows):
                return Counter((s or "").strip() or "〔空〕" for s in rows)
            if paths:
                return [count(r["text"] for r in records(path)) for path in paths]
            return [count(r.text for r in self.rows())]
        def show(counters):
            for c in self.body.winfo_children()[1:]:
                c.destroy()
            one=counters[0]
            two=counters[-1]
            both=len(counters)>1
            def ratio(counter):
                return f"{max(counter.values())/min(counter.values()):.1f}×" if counter else "—"
            self.strip(f"共 {len(one.keys()|two.keys())} 类    /    最大与最小样本数之比   {ratio(one)}"+
                       (f"    ·    测试集 {ratio(two)}" if both else "    ·    分布差异仅作提示"))
            t=self.table(["类别","训练集","测试集","占比变化","提示"] if both else ["类别","行数","占比"])
            for k in sorted(one.keys()|two.keys(),key=lambda k:(-one[k],k)):
                x,y=one[k]/max(one.total(),1),two[k]/max(two.total(),1)
                hint=distribution_hint(one[k], one.total(), two[k], two.total())
                t.insert("","end",values=(k,f"{one[k]}   {x:.1%}",f"{two[k]}   {y:.1%}",f"{(y-x)*100:+.1f} pp",hint)
                         if both else (k,one[k],f"{x:.1%}"))
        def run(paths):
            self.task(lambda:analyze(paths),show)
        def select():
            paths=[]
            for title in ("训练集","测试集"):
                file=filedialog.askopenfilename(title=title+" · 选择含 text 列的 Parquet",filetypes=[("Parquet","*.parquet")])
                if not file:
                    return
                paths.append(Path(file))
            run(paths)
        if self.scan:
            button(p,"当前数据",lambda:run(None))
        button(p,"对比两份文件",select)
        button(p,"体验分布偏移",lambda:run([DEMO/"classes-train.parquet",DEMO/"classes-test.parquet"]))
        label(self.body,"请仅对分类标签使用此分析。两份文件按训练集、测试集顺序选择。",10,MUTED).pack(anchor="w")

    def exports(self):
        a=self.a
        if a.pending:
            return
        if a.unsaved_decision():
            return messagebox.showinfo("请先保存决定","保存当前行的决定后再查看导出预览。",parent=a.root)
        result=a.results
        subtitle=f"#{result.scan.scan_id}    {result.scan.dataset.source_file[:35]}" if result else "尚未选择检查记录"
        head=self.nav.start("导出中心",subtitle)
        self.body=tk.Frame(self.nav.panel,bg=BG)
        self.body.pack(fill="both",expand=True)
        if not result:
            p=self.strip("请先完成检查，或打开一份历史记录。")
            button(p,"示例中心",self.nav.catalog)
            button(p,"检查历史",self.nav.history)
            return
        ttk.Button(head,text="选择文件夹并导出",style="Accent.TButton",command=a.choose_export).pack(side="right")
        n=result.scan.dataset.source_rows
        summary=tile(self.body,NAVY)
        summary.pack(fill="x",pady=(0,12))
        for i,(name,count) in enumerate([("当前样本",n),("已排除",result.excluded_count),
                                        ("待定 · 计入副本",result.pending_count),("预计导出",n-result.excluded_count)]):
            summary.columnconfigure(i,weight=1,uniform="counts")
            label(summary,name,10,"#B5DCD9").grid(row=0,column=i,sticky="w")
            label(summary,str(count),21,"#82E4CD" if i==3 else "white",True).grid(row=1,column=i,sticky="w")
        box=tile(self.body)
        box.pack(fill="x")
        label(box,"一次生成三份文件",12,INK,True).pack(anchor="w")
        for ext,name,desc in [
            ("PARQUET","清洗副本","继续训练或分析。保留 ID、文字和图片三列，包含已保存的修正。"),
            ("JSON","审计清单","核对文件指纹、检查规则、排除理由和修改记录。"),
            ("HTML","可视化报告","用浏览器打开 audit.html，查看质量变化和复核情况。")]:
            row=tk.Frame(box,bg="white")
            row.pack(fill="x",pady=8)
            tag=label(row,ext,9,TEAL,True,width=10,padx=8,pady=4)
            tag.configure(bg="#E4F5F1")
            tag.pack(side="left")
            label(row,name,10,INK,True,width=11).pack(side="left",padx=(14,0))
            label(row,desc,10,MUTED,wraplength=455,justify="left").pack(side="left")
        label(self.body,"只移除已保存为排除的行。导出会新建文件夹，原件保持不变。",10,MUTED).pack(anchor="w",pady=9)
        if a.output_directory:
            p=self.strip("本次检查已导出")
            button(p,"查看报告",a.open_report)
            button(p,"打开输出目录",a.open_output)
        else:
            p=self.strip("导出前还可以")
            button(p,"查看清洗对比",lambda:self.open("清洗对比"))
            button(p,"继续复核",self.nav.review)
        label(self.body,"语义评分和类别分布仅在界面展示。跨集合报告请在「泄漏检测」中单独保存。",9,MUTED).pack(anchor="w")

    def wizard(self):
        p=self.strip("选择来源")
        def pick(folder=False):
            path=filedialog.askdirectory() if folder else filedialog.askopenfilename(filetypes=[("数据","*.csv *.jsonl *.parquet")])
            if path:
                inspect(Path(path))
        def inspect(path):
            self.task(lambda:list(next(records(path)).keys()),lambda keys:self.map(path,keys))
        button(p,"CSV / JSONL / Parquet",pick)
        button(p,"分类图片目录",lambda:pick(True))
        button(p,"体验 CSV",lambda:inspect(DEMO/"formats"/"labels.csv"))
        label(self.body,"图片可用相对路径、二进制或 Base64。目录结构为「类别名 / 图片」。",10,MUTED).pack(anchor="w")

    def map(self,path,keys):
        for child in self.body.winfo_children()[1:]:
            child.destroy()
        box=tile(self.body)
        box.pack(fill="both",expand=True)
        label(box,path.name,14,INK,True).pack(anchor="w",pady=10)
        fields=[]
        for name,options in [("样本编号",["id","key"]),("文字或类别",["text","caption","label"]),("图片",["image_base64","photo","image"])]:
            line=tk.Frame(box,bg="white")
            line.pack(anchor="w",pady=6)
            label(line,name,width=14).pack(side="left")
            choices=keys if fields else ["自动编号",*keys]
            b=ttk.Combobox(line,state="readonly",values=choices,width=32)
            b.set(next((k for k in options if k in keys),choices[0]))
            b.pack(side="left")
            fields.append(b)
        label(box,"仅导入所选字段。导出为三列 Parquet，审计指纹对应转换后的工作副本。",10,MUTED).pack(anchor="w",pady=12)
        def start():
            keys=[b.get() for b in fields]
            if fields[0].current()==0:
                keys[0]=None
            def done(dataset):
                self.a._on_imported(dataset)
                self.a.check_current()
            self.task(lambda:convert(path,keys,self.ws.importer),done)
        ttk.Button(box,text="转换并检查",command=start).pack(anchor="w")

