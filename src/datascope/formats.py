"""Map external formats into a separate, bounded three-column working copy."""
import base64
import csv

import json
from pathlib import Path
from tempfile import TemporaryDirectory

import pyarrow as pa
import pyarrow.parquet as pq
from .models import MAX_IMAGE_BYTES, MAX_SOURCE_BYTES, MAX_ROWS


def records(path):
    if path.is_dir():
        for f in sorted(path.glob("*/*")):
            if f.is_symlink() or f.parent.is_symlink():
                raise ValueError("目录中不支持链接。")
            if f.suffix.lower() in (".jpg",".jpeg",".png") and f.is_file():
                yield dict(label=f.parent.name,image=f.relative_to(path).as_posix())
        return
    if path.stat().st_size>MAX_SOURCE_BYTES:
        raise ValueError("文件超过 25 MiB。")
    if path.suffix.lower()==".parquet":
        src = pq.ParquetFile(path)
        if src.metadata.num_rows>MAX_ROWS:
            raise ValueError("最多支持 1000 行。")
        for chunk in src.iter_batches(16):
            yield from chunk.to_pylist()
    else:
        with path.open(encoding="utf-8-sig",newline="") as f:
            if path.suffix.lower()==".csv":
                csv.field_size_limit(MAX_SOURCE_BYTES)
                yield from csv.DictReader(f)
            else:
                for line in f:
                    if line.strip():
                        yield json.loads(line)


def convert(path, keys, importer):
    id_key,text_key,image_key = keys
    root = (path if path.is_dir() else path.parent).resolve()
    rows = []
    size = 0
    if text_key==image_key or id_key in (text_key,image_key):
        raise ValueError("各字段请分别指定。")
    for n,r in enumerate(records(path),1):
        if n>MAX_ROWS:
            raise ValueError("最多支持 1000 行。")
        raw = r[image_key]
        if isinstance(raw,dict):
            raw = raw.get("bytes") or raw.get("path")
        if isinstance(raw,str) and image_key!="image_base64" and raw.lower().endswith((".jpg",".jpeg",".png")):
            if Path(raw).anchor or ":" in raw or ".." in Path(raw).parts:
                raise ValueError("图片须位于数据目录内。")
            file = (root/raw).resolve()
            if not file.is_relative_to(root) or not file.is_file():
                raise ValueError(f"第 {n} 行的图片路径不可用。")
            with file.open("rb") as f:
                raw = f.read(MAX_IMAGE_BYTES+1)
            if len(raw)>MAX_IMAGE_BYTES:
                raise ValueError(f"第 {n} 行图片超过 2 MiB。")
        if isinstance(raw,bytes):
            raw = base64.b64encode(raw).decode()
        row = dict(id=str(r[id_key] if id_key else n),text=None if r[text_key] is None else str(r[text_key]),
                   image_base64=raw)
        size += sum(len((v or "").encode()) for v in row.values())
        if size>MAX_SOURCE_BYTES:
            raise ValueError("转换后超过 25 MiB，请缩小样本。")
        rows.append(row)
    if not rows:
        raise ValueError("没有记录。")
    with TemporaryDirectory() as tmp:
        dest = Path(tmp)/(path.stem+"-mapped.parquet")
        schema = pa.schema([(k,pa.string()) for k in rows[0]])
        pq.write_table(pa.Table.from_pylist(rows,schema=schema),dest)
        return importer.import_file(dest)

