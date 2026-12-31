"""Read-only cross-split audit. Coordinates are always local to their own input."""
from base64 import b64decode
from dataclasses import dataclass
from hashlib import sha256
from html import escape
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps

from .file_paths import native_path
from .images import ImageDecoder
from .models import DatasetRef
from .parquet_store import ParquetStore
from .similarity import distance, signature, MAX_BITS, MAX_CHANNEL


@dataclass(frozen=True, slots=True)
class Match:
    train: int
    bits: int | None  # None means byte-identical, including when dHash would be zero.


@dataclass
class Audit:
    train: DatasetRef
    test: DatasetRef
    matches: dict[int, list[Match]]
    skipped_train: list[int]
    skipped_test: list[int]

    @property
    def exact(self):
        return sum(items[0].bits is None for items in self.matches.values())

    @property
    def rate(self):
        if len(self.skipped_train) == self.train.source_rows or len(self.skipped_test) == self.test.source_rows:
            return "—"
        return f"{len(self.matches)/self.test.source_rows:.1%}"

    @property
    def summary(self):
        if len(self.skipped_train) == self.train.source_rows or len(self.skipped_test) == self.test.source_rows:
            return "没有可供两边比较的有效图片，请检查图片字段。"
        if not self.matches:
            return "有效图片中未找到跨集合匹配。未检测到匹配不能证明没有泄漏。"
        return f"测试集有 {len(self.matches)} / {self.test.source_rows} 行需要核对，按测试行去重。相似匹配需人工确认。"

    def html(self):
        records = []
        for test, matches in self.matches.items():
            exact = [str(m.train) for m in matches if m.bits is None]
            near = [f"{m.train}（{m.bits}）" for m in matches if m.bits is not None]
            records.append(f"<tr><td>{test}</td><td>{'、'.join(exact) or '—'}</td><td>{'、'.join(near) or '—'}</td></tr>")
        return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>DataScope · 跨集合图片检查</title>
<style>body{{font:16px/1.75 "Microsoft YaHei",sans-serif;max-width:980px;margin:4% auto;padding:20px;color:#15334b;background:#f0f5f7}}
section,header{{background:white;padding:22px 30px;border-radius:14px;margin-bottom:16px;overflow-wrap:anywhere}}
header{{background:#112e46;color:white}}h1,h2,p{{margin:6px 0}}strong{{color:#08766d;font-size:24px}}
table{{width:100%;table-layout:fixed;border-collapse:collapse}}td,th{{text-align:left;padding:9px;border-bottom:1px solid #dfebef}}
small{{color:#51677c}}</style>
<header>DataScope　/　训练集与测试集<h1>跨集合图片检查</h1>{self.summary}</header>
<section><strong>完全重复 {self.exact} 行　仅相似 {len(self.matches)-self.exact} 行　待核对占比 {self.rate}</strong>
<p>分母为测试集全部行。若同一行同时命中两类，优先计为完全重复。占比不等于已证实的泄漏率。</p>
<table><tr><th>测试集行号</th><th>完全重复的训练行</th><th>相似训练行（差异位数）</th></tr>{''.join(records)}</table>
<p>对比有效图片的 SHA-256。不同文件继续比较 64 位 dHash（差异 ≤ {MAX_BITS} 位）、长宽比之比（≤ 1.05）和缩略图平均通道差（≤ {MAX_CHANNEL}）。图片相似不代表来自同一原图。</p></section>
<section><h2>来源与检查范围</h2>训练集　{escape(self.train.source_file)} · {self.train.source_rows} 行<br>
<small>SHA-256　{self.train.source_sha256}</small><p>无法检查的训练行　{self.skipped_train or '无'}</p>
测试集　{escape(self.test.source_file)} · {self.test.source_rows} 行<br><small>SHA-256　{self.test.source_sha256}</small>
<p>无法检查的测试行　{self.skipped_test or '无'}</p>仅检查图像重叠，不核实实际训练使用情况。</section></html>"""


class LeakageService:
    def __init__(self, root):
        self.store = ParquetStore(root)
        self.decoder = ImageDecoder()

    def _index(self, dataset, signatures):
        groups, skipped = {}, []
        for row in self.store.iter_rows(dataset):
            if self.decoder.check(row.image_base64):
                skipped.append(row.source_row)
                continue
            payload = b64decode(row.image_base64)
            digest = sha256(payload).digest()
            if digest not in signatures:
                signatures[digest] = signature(payload)
            groups.setdefault(digest, []).append(row.source_row)
        return groups, skipped

    def run(self, train_path, test_path):
        if native_path(Path(train_path)).samefile(native_path(Path(test_path))):
            raise ValueError("请选择两份不同的文件。")
        train = self.store.capture(Path(train_path))
        test = self.store.capture(Path(test_path))
        signatures = {}
        training, bad_train = self._index(train, signatures)
        testing, bad_test = self._index(test, signatures)
        matches = {}
        for digest, numbers in testing.items():
            pairs = [Match(row, None) for row in training.get(digest, ())]
            for key, rows in training.items():
                if digest == key:
                    continue
                score = distance(signatures[digest], signatures[key])
                if score is not None:
                    pairs.extend(Match(row, score) for row in rows)
            if pairs:
                pairs.sort(key=lambda m: (-1 if m.bits is None else m.bits, m.train))
                for row in numbers:
                    matches[row] = pairs
        return Audit(train, test, dict(sorted(matches.items())), bad_train, bad_test)

    def photos(self, audit, test_row, index):
        pair = audit.matches[test_row][index]
        photos = []
        for dataset, row in [(audit.train, pair.train), (audit.test, test_row)]:
            record = self.store.read_row(dataset, row)
            payload = b64decode(record.image_base64)
            with Image.open(BytesIO(payload)) as source:
                photos.append((record, ImageOps.exif_transpose(source).convert("RGBA"), len(payload), None))
        return photos

    @staticmethod
    def save(audit, dest):
        with native_path(Path(dest)).open("x", encoding="utf8") as stream:
            stream.write(audit.html())
