import os
from tkinter import messagebox, ttk
from pathlib import Path
import pytest
import pyarrow as pa
import pyarrow.parquet as pq
from datascope.catalog import DEMO
from datascope.semantics import MODELS, suggestions, rank
from datascope.models import SourceRow


def test_threshold_and_full_text():
    rows = [SourceRow(1,"a","宠物 · pet",""),SourceRow(2,"b",None,"")]
    assert suggestions(rows,[(None,2,"pet",None,.25),(.0199,1,"pet",.2,.2199)]) == {2:"宠物 · pet"}


def widgets(parent):
    for w in parent.winfo_children():
        yield w
        yield from widgets(w)


@pytest.mark.desktop
@pytest.mark.skipif(not (MODELS/"tokenizer.json").exists(),reason="local CLIP required")
def test_accept_and_restore(tmp_path,monkeypatch):
    from test_desktop import desktop,pump
    from PIL import ImageGrab
    data=pq.read_table(DEMO/"semantic.parquet").to_pylist()[:6]
    data[0]["text"]=None
    data[1]["text"]="  "
    file=tmp_path/"input.parquet"
    pq.write_table(pa.Table.from_pylist(data),file)
    before=file.read_bytes()
    root,a,failures=desktop(tmp_path/"ws",True)
    root.geometry("1190x780")
    errors=[]
    monkeypatch.setattr(messagebox,"showwarning",lambda *args,**kw:errors.append(args))
    def wait():
        pump(root,lambda:a.pending is None,60)
        root.update()
        assert not failures and not errors,(failures,errors)
    try:
        ws=a.workspace
        d=ws.importer.import_file(file)
        ref=ws.checker.run_checks(d.dataset_id)
        a._show_new_result(ws.checker.get_results(ref.scan_id))
        s=a.nav.studio
        s.open("图文语义")
        s.infer()
        wait()
        tree=next(w for w in widgets(s.body) if isinstance(w,ttk.Treeview))
        assert list(tree.get_children())[:2]==['1','2']
        assert tree.item('1','values')[2]=='apple'
        btn=next(w for w in widgets(s.body) if isinstance(w,ttk.Button) and w.cget('text')=='采纳建议')
        if os.getenv("DS_SCREEN"):
            ImageGrab.grab(window=root.winfo_id()).save(os.environ["DS_SCREEN"])
        monkeypatch.setattr(messagebox,'askokcancel',lambda *args,**kw:False)
        btn.invoke()
        assert not a.pending and a.results.scan.scan_id==ref.scan_id
        monkeypatch.setattr(messagebox,'askokcancel',lambda *args,**kw:True)
        btn.invoke()
        wait()
        sid=a.results.scan.scan_id
        assert sid!=ref.scan_id and ws.editor.row(sid,1).text=='苹果 · apple'
        assert 'CLIP' in ws.repository.changes(sid)[-1]['reason']
        assert ws.editor.row(ws.editor.undo(sid,1).scan_id,1).text is None
        assert before==file.read_bytes()
    finally:
        a.close()


def test_suggested_label_trims_outer_spaces():
    rows = [SourceRow(1, "a", "  食物 · food  ", ""), SourceRow(2, "b", " ", "")]
    assert suggestions(rows, [(None, 2, "food", None, .25)]) == {2: "食物 · food"}
