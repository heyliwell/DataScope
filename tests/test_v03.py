import os
from pathlib import Path
import pytest
from datascope.catalog import DEMO
from datascope.formats import convert
from datascope.workspace import Workspace
from datascope.analysis import stages,batch,groups
from datascope.models import ReviewState as State
from datascope.semantics import rank,MODELS


@pytest.mark.parametrize("ext",["csv","jsonl"])
def test_map(tmp_path,ext):
    ws=Workspace(tmp_path)
    d=convert(DEMO/"formats"/("labels."+ext),["key","caption","photo"],ws.importer)
    assert d.source_rows==24
    assert ws.checker.run_checks(d.dataset_id).issue_row_count==0


def test_batch(tmp_path):
    ws=Workspace(tmp_path)
    d=ws.importer.import_file(DEMO/"sample-practice.parquet")
    sid=ws.checker.run_checks(d.dataset_id,True).scan_id
    repo=ws.repository
    scan=repo.open_scan(sid)
    assert list(groups(list(ws.parquet.iter_rows(d)),repo.get_issues(sid)))
    undo=batch(repo,sid,[(i,State.EXCLUDED,"缺失") for i in [1,3]])
    assert [s[:2] for s in stages(ws,scan)[0]]==[[200,8],[200,8],[198,6]]
    batch(repo,sid,*undo)
    assert stages(ws,scan)[0][-1][:2]==[200,8]
    with pytest.raises(ValueError):
        batch(repo,sid,*undo)


@pytest.mark.skipif(not (MODELS/"tokenizer.json").exists(),reason="optional local model")
def test_clip(tmp_path):
    ws=Workspace(tmp_path)
    d=ws.importer.import_file(DEMO/"semantic.parquet")
    scores=rank(list(ws.parquet.iter_rows(d)))
    assert len(scores)==24
    assert {i for delta,i,*_ in scores if delta>=.02}=={3,9,18,24}


@pytest.mark.desktop
def test_workspace_views(tmp_path,monkeypatch):
    from test_desktop import desktop,pump
    from PIL import ImageGrab
    from tkinter import messagebox
    errors=[]
    monkeypatch.setattr(messagebox,"showwarning",lambda *args,**kw:errors.append(args))
    root,a,failures=desktop(tmp_path,True)
    root.geometry("1190x780")
    studio=a.nav.studio
    def wait(name):
        pump(root,lambda:a.pending is None,40)
        root.update()
        assert not failures and not errors,(failures,errors)
        if os.getenv("V03") and name:
            ImageGrab.grab(window=root.winfo_id()).save("results/V03_"+name+".png")
    try:
        a.nav.load("sample-practice")
        wait("")
        for title,name in zip(["质量概览","清洗对比","重复分组","类别分布","批量复核","导入向导"],["overview","compare","groups","","",""]):
            studio.open(title)
            wait(name)
        studio.drill("重复图片")
        wait("")
        assert len(a.results.rows)==2
        ws=a.workspace
        sid=a.results.scan.scan_id
        for i,text in [(1,"几何拼花"),(3,None),(6,None),(15,"拼花 · mosaic")]:
            r=ws.editor.row(sid,i)
            sid=ws.editor.edit(sid,i,"R206" if i==6 else r.sample_id,text or r.text,"校正",
                               DEMO/"covers"/"replace-row-3.jpg" if i==3 else None).scan_id
        batch(ws.repository,sid,[(5,State.RETAINED,None),(9,State.EXCLUDED,"重复"),(22,State.EXCLUDED,"缺图")])
        assert stages(ws,ws.repository.open_scan(sid))[0][-1][:2]==[198,0]
        a._show_new_result(ws.checker.get_results(sid))
        root.geometry("990x660")
        studio.open("清洗对比")
        wait("clean")
        studio.exports()
        wait("export")
        assert a.nav.active=="导出中心"
        target=tmp_path.parent/(tmp_path.name+"-export")
        target.mkdir(exist_ok=True)
        monkeypatch.setattr("tkinter.filedialog.askdirectory",lambda **kw:str(target))
        monkeypatch.setattr(messagebox,"askokcancel",lambda *args,**kw:True)
        monkeypatch.setattr(messagebox,"showinfo",lambda *args,**kw:None)
        def buttons(parent):
            for w in parent.winfo_children():
                if w.winfo_class()=="TButton":
                    yield w
                yield from buttons(w)
        next(w for w in buttons(a.nav.panel) if w.cget("text")=="选择文件夹并导出").invoke()
        wait("export_done")
        assert {"查看报告","打开输出目录"} <= {w.cget("text") for w in buttons(a.nav.panel)}
        assert {p.suffix for p in a.output_directory.iterdir()}=={".parquet",".json",".html"}
        fresh=ws.importer.import_file(next(a.output_directory.glob("*.parquet")))
        assert fresh.source_rows==198 and ws.checker.run_checks(fresh.dataset_id,True).issue_row_count==0
        if not (MODELS/"tokenizer.json").exists():
            return
        a.nav.load("semantic")
        wait("clip")
    finally:
        a.close()


def test_directory_and_parquet_mapping(tmp_path):
    import pyarrow as pa
    import pyarrow.parquet as pq
    ws=Workspace(tmp_path/"state")
    photo=(DEMO/"formats"/"01.jpg").read_bytes()
    folder=tmp_path/"folder"/"pet"
    folder.mkdir(parents=True)
    (folder/"a.jpg").write_bytes(photo)
    parquet=tmp_path/"nested.parquet"
    pq.write_table(pa.Table.from_pylist([dict(label="pet",image=dict(bytes=photo))]),parquet)
    for path in (folder.parent,parquet):
        d=convert(path,[None,"label","image"],ws.importer)
        assert list(ws.parquet.iter_rows(d))[0].text=="pet"
        assert ws.checker.run_checks(d.dataset_id).issue_row_count==0


def test_no_escape(tmp_path):
    f=tmp_path/"bad.csv"
    f.write_text("label,image\npet,../bad.jpg")
    with pytest.raises(ValueError):
        convert(f,[None,"label","image"],None)


