"""AC-007 desktop timing from trigger to visible result, with one warm-up."""

import base64
from io import BytesIO
import json
import os
from pathlib import Path
import platform
from statistics import median
from time import perf_counter
from tkinter import filedialog, messagebox

from PIL import Image, __version__ as pillow_version
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from test_desktop import desktop, pump


@pytest.mark.desktop
@pytest.mark.parametrize("exact_images", [True, False])
def test_1000_row_gui_performance(tmp_path, monkeypatch, exact_images):
    image_buffer = BytesIO()
    with Image.new("RGB", (128, 128), "#1d7799") as picture:
        picture.save(image_buffer, "PNG")
    image = base64.b64encode(image_buffer.getvalue()).decode("ascii")
    source = tmp_path / "perf1000.parquet"
    pq.write_table(pa.table({
        "id": [f"sample-{row:04d}" for row in range(1000)],
        "text": [f"DataScope synthetic row {row}" for row in range(1000)],
        "image_base64": [image] * 1000,
    }), source)
    assert source.stat().st_size <= 10 * 1024**2
    target = tmp_path / "out"
    target.mkdir()
    monkeypatch.setattr(filedialog, "askopenfilename", lambda **kwargs: str(source))
    monkeypatch.setattr(filedialog, "askdirectory", lambda **kwargs: str(target))
    monkeypatch.setattr(messagebox, "showinfo", lambda *args, **kwargs: None)
    errors = []
    monkeypatch.setattr(messagebox, "showerror", lambda title, text, **kwargs: errors.append(text))
    export_starts = []

    def confirm(*args, **kwargs):
        export_starts.append(perf_counter())
        return True

    monkeypatch.setattr(messagebox, "askokcancel", confirm)
    root, app, callbacks = desktop(tmp_path / "app", visible=bool(os.getenv("DATASCOPE_PERFORMANCE_JSON")))
    checks, exports = [], []
    try:
        app.mode.current(int(exact_images))
        app.import_button.invoke()
        pump(root, lambda: app.dataset is not None and app.pending is None)
        for _ in range(4):
            start = perf_counter()
            app.check_button.invoke()
            pump(root, lambda: app.pending is None)
            checks.append(perf_counter() - start)
            assert app.results.summary.checked_rows == 1000 and app.results.summary.issue_row_count == (1000 if exact_images else 0)
            app.export_button.invoke()
            pump(root, lambda: app.pending is None)
            assert app.output_directory is not None and "已生成" in app.status.get()
            exports.append(perf_counter() - export_starts[-1])
        assert not callbacks and not errors
        assert len(list(target.iterdir())) == 4
    finally:
        app.close()
    record = {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "logical_processors": os.cpu_count(),
        "pillow": pillow_version,
        "pyarrow": pa.__version__,
        "synthetic_rows": 1000, "exact_images": exact_images,
        "source_bytes": source.stat().st_size,
        "max_image_dimensions": [128, 128],
        "check_warmup_seconds": round(checks[0], 4),
        "export_warmup_seconds": round(exports[0], 4),
        "check_seconds": [round(value, 4) for value in checks[1:]],
        "export_seconds": [round(value, 4) for value in exports[1:]],
        "check_median_seconds": round(median(checks[1:]), 4),
        "export_median_seconds": round(median(exports[1:]), 4),
    }
    print(json.dumps(record, ensure_ascii=False))
    output = os.getenv("DATASCOPE_PERFORMANCE_JSON")
    if output and exact_images:
        output = str(Path(output).with_suffix(".exact.json"))
    if output:
        Path(output).write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    assert median(checks[1:]) <= 8 and median(exports[1:]) <= 8

