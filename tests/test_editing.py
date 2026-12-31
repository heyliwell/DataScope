from base64 import b64decode
from hashlib import sha256
import json
from pathlib import Path

import pyarrow.parquet as pq
import pytest
from datascope.errors import DataScopeError
from datascope.file_paths import native_path
from datascope.workspace import Workspace


def test_revision_roundtrip(tmp_path,sample_file,sample_table):
    home = tmp_path / "data"
    original = sha256(sample_file.read_bytes()).hexdigest()
    ws = Workspace(home)
    s = ws.checker.run_checks(ws.importer.import_file(sample_file).dataset_id).scan_id
    ws.reviewer.save_decision(s, 6, "excluded","bad")
    first = ws.editor.edit(s, 5, "distinct", "修正 ID", "去重").scan_id
    assert [r.source_row for r in ws.repository.get_issues(first)] == [2,3,6]
    assert ws.editor.row(s, 5).sample_id == "重复-ID"
    second = ws.editor.edit(first, 2, "r2", "修复", "<script>修正").scan_id
    pic = tmp_path/"image.png"
    pic.write_bytes(b64decode(sample_table["image_base64"][0].as_py()))
    last = ws.editor.edit(second,3,"r3","图文", "修复图片", pic).scan_id
    ws = Workspace(home)
    assert ws.repository.open_scan().scan_id == last
    assert len(ws.repository.changes(last)) == 3
    plan = ws.exporter.prepare_export(last)
    assert plan.exclusions == ((6,"bad"),)
    receipt = ws.exporter.confirm_export(plan,tmp_path,include_html=True)
    audit = json.loads(native_path(receipt.manifest_path).read_text(encoding="utf8"))
    assert audit["source_sha256"] == original == sha256(sample_file.read_bytes()).hexdigest()
    assert audit["quality"] == {"original":[6,5],"current":[6,1],"output":[5,0]}
    html = native_path(receipt.parquet_path.parent/"audit.html").read_text(encoding="utf8")
    assert "&lt;script&gt;" in html and "<script>" not in html
    with native_path(receipt.parquet_path).open("rb") as data:
        result = pq.read_table(data)
        assert result["id"][4].as_py()=="distinct"
        assert result["text"][1].as_py()=="修复"
        assert result["image_base64"][2].as_py()==sample_table["image_base64"][0].as_py()
    back = ws.editor.undo(last,5,True)
    assert [r.source_row for r in ws.repository.get_issues(back.scan_id)] == [4,5,6]
    assert ws.editor.row(back.scan_id,2).text=="修复"


def test_reject_edit(tmp_path,sample_file):
    ws=Workspace(tmp_path/"app")
    s=ws.checker.run_checks(ws.importer.import_file(sample_file).dataset_id).scan_id
    for args in [("  ","hi","ok"),("abc","hello"," "),("abc","hi","ok",sample_file)]:
        with pytest.raises(DataScopeError):
            ws.editor.edit(s,1,*args)
    assert len(ws.repository.list_scans())==1


@pytest.mark.desktop
def test_studio(tmp_path,monkeypatch):
    import os
    from tkinter import messagebox
    from PIL import ImageGrab
    from test_desktop import desktop,pump,sleep
    frames=os.getenv("V02_FRAMES")
    root,app,errors=desktop(tmp_path/"work",visible=bool(frames))
    def capture(name,widget=root):
        if frames:
            root.update()
            sleep(.25)
            root.update()
            ImageGrab.grab(window=widget.winfo_id()).save(Path(frames)/f"V02_{name}.png")
    problems=[]
    monkeypatch.setattr(messagebox,"showerror",lambda *args,**kw:problems.append(args))
    try:
        capture("HOME")
        app.nav.samples_button.invoke()
        capture("SAMPLES")
        app.nav.load("sample-apple")
        pump(root,lambda:app.pending is None and app.results)
        assert app.nav.active=="数据画廊"
        pump(root,lambda:app.pending is None)
        assert len(app.nav.images)==8
        capture("GALLERY")
        app.nav.next.invoke()
        pump(root,lambda:app.pending is None)
        assert app.nav.number==1
        app.nav.key.set("apple")
        app.nav.refresh(0)
        pump(root,lambda:app.pending is None)
        assert 0 < len(app.nav.images) <= 8
        app.edit_record(1)
        pump(root,lambda:app.pending is None)
        dialog=app.editor_window
        dialog.text.insert("end"," · 苹果")
        dialog.reason.insert(0,"补充中文标注")
        capture("EDIT",dialog)
        dialog.save_button.invoke()
        pump(root,lambda:app.pending is None and app.detail is not None)
        assert "苹果" in app.detail.text
        capture("REVIEW")
        app.nav.history()
        assert len(app.scans)==2
        app.nav.load("sample-practice")
        pump(root,lambda:app.pending is None)
        assert app.results.summary.checked_rows==200
        assert 3 in [r.source_row for r in app.results.rows]
        app.nav.gallery()
        pump(root,lambda:app.pending is None)
        app.nav.filter.set("异常")
        app.nav.refresh(0)
        pump(root,lambda:app.pending is None)
        capture("PRACTICE")
        assert not errors and not problems
    finally:
        app.close()


def test_undo_stack_and_branch(tmp_path,sample_file):
    ws=Workspace(tmp_path/"app")
    start=ws.checker.run_checks(ws.importer.import_file(sample_file).dataset_id).scan_id
    first=ws.editor.edit(start,1,"alpha","初稿","第一次").scan_id
    second=ws.editor.edit(first,1,"beta","二稿","第二次").scan_id
    third=ws.editor.edit(second,2,"other","其他行","第三次").scan_id
    undo1=ws.editor.undo(third,1).scan_id
    undo2=ws.editor.undo(undo1,1).scan_id
    assert ws.editor.row(undo1,1).sample_id=="alpha"
    assert ws.editor.row(undo2,1)==ws.editor.row(start,1)
    assert ws.editor.row(undo2,2).sample_id=="other"
    assert ws.editor.row(second,1).sample_id=="beta"
    with pytest.raises(DataScopeError):
        ws.editor.undo(undo2,1)
    branch=ws.editor.undo(second,1,True)
    assert ws.editor.row(branch.scan_id,1)==ws.editor.row(start,1)
    assert ws.editor.row(branch.scan_id,2)==ws.editor.row(start,2)
