from hashlib import sha256
import json
import os
from pathlib import Path
from tkinter import filedialog

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from datascope.leakage import LeakageService
from test_desktop import desktop, pump, sleep

DEMO = Path(__file__).resolve().parents[1] / "demo"
TRAIN = DEMO / "leakage-train.parquet"
TEST = DEMO / "leakage-test.parquet"


def test_known_overlap(tmp_path):
    svc = LeakageService(tmp_path)
    before = [sha256(p.read_bytes()).digest() for p in (TRAIN,TEST)]
    audit = svc.run(TRAIN, TEST)
    assert (audit.train.source_rows, audit.test.source_rows, audit.exact, audit.rate) == (60,24,2,"25.0%")
    truth = json.loads((DEMO / "leakage-truth.json").read_text(encoding="utf8"))
    assert [(row, p.train, p.bits is None) for row, matches in audit.matches.items() for p in matches] == [
        (r["row"], r["training_row"], r["transformation"] == "exact") for r in truth if r["training_row"]]
    assert [sha256(p.read_bytes()).digest() for p in (TRAIN,TEST)] == before
    assert "25.0%" in audit.html()
    with pytest.raises(ValueError):
        svc.run(TEST, TEST)
    dest = tmp_path / "report.html"
    svc.save(audit, dest)
    assert "25.0%" in dest.read_text(encoding="utf8")
    with pytest.raises(FileExistsError):
        svc.save(audit, dest)


def test_test_rows_not_pairs(tmp_path):
    svc = LeakageService(tmp_path / "cache")
    rows = pq.read_table(TEST).to_pylist()
    a,b = tmp_path / "train.parquet", tmp_path / "test.parquet"
    bad = dict(rows[0], image_base64="!")
    pq.write_table(pa.Table.from_pylist([rows[0], rows[0], bad]),a)
    pq.write_table(pa.Table.from_pylist([rows[0], rows[2], rows[2], bad]),b)
    audit = svc.run(a,b)
    assert list(audit.matches) == [1] and len(audit.matches[1]) == 2
    assert audit.exact == 1 and audit.rate == "25.0%"
    assert audit.skipped_train == [3] and audit.skipped_test == [4]
    pq.write_table(pa.Table.from_pylist([bad]),a)
    assert svc.run(a,b).rate == "—"


@pytest.mark.desktop
def test_leakage_window(tmp_path,monkeypatch):
    from PIL import ImageGrab
    frames = os.getenv("DATASCOPE_LEAK")
    root, app, errors = desktop(tmp_path / "home", visible=bool(frames))

    def capture(widget, name):
        if frames:
            root.update()
            sleep(.25)
            ImageGrab.grab(window=widget.winfo_id()).save(Path(frames) / f"{name}.png")
    try:
        app.leak_button.invoke()
        win = app.leak_window
        win.demo.invoke()
        pump(root, lambda: win.job is None)
        assert win.table.get_children() == ("2","4","6","11","16","21")
        win.table.selection_set("6")
        capture(win,"SPLIT")
        win.inspect.invoke()
        pump(root, lambda: win.job is None)
        assert [row.source_row for row,*_ in win.viewer.photos] == [21,6]
        capture(win.viewer,"SPLIT_PAIR")
        win.viewer.destroy()
        report = tmp_path / "split.html"
        monkeypatch.setattr(filedialog,"asksaveasfilename",lambda **kwargs:str(report))
        win.save.invoke()
        pump(root, lambda: win.job is None)
        assert report.is_file()
        paths = iter([str(TEST), str(TRAIN)])
        monkeypatch.setattr(filedialog,"askopenfilename",lambda **kwargs:next(paths))
        for btn in win.pickers:
            btn.invoke()
        win.start.invoke()
        pump(root, lambda: win.job is None)
        assert win.audit.rate == "10.0%"
        win.close()
        assert not errors and app.results is None
        assert not list((tmp_path / "home").glob("split-*"))
    finally:
        app.close()
