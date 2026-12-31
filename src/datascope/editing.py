"""Versioned edits. Each working version is an independently verifiable snapshot."""
from base64 import b64encode
from contextlib import suppress
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

import pyarrow as pa
import pyarrow.parquet as pq

from .check_engine import CheckEngine
from .errors import DataScopeError
from .file_paths import native_path
from .images import ImageDecoder
from .models import ExtraRule, MAX_IMAGE_BYTES


def detect(rows, version):
    return CheckEngine(ImageDecoder()).evaluate(rows, version != "1.0", version == "3.0")


def comparison(repo, store, plan, issues):
    changes = repo.changes(plan.scan.scan_id)
    if repo.read_export_state(plan.scan.scan_id, plan.export_id).exclusions != plan.exclusions:
        raise DataScopeError("STALE_PLAN")
    original = repo.open_scan(changes[0]["parent_id"]) if changes else plan.scan
    excluded = {i for i, _ in plan.exclusions}
    rows = (r for r in store.iter_rows(plan.scan.dataset) if r.source_row not in excluded)
    count, findings = detect(rows, plan.scan.rule_set_version)
    def automatic(items):
        return sum(any(f.rule != ExtraRule.MANUAL for f in item.findings) for item in items)
    result = {"quality": {
        "original": [original.dataset.source_rows, automatic(repo.get_issues(original.scan_id))],
        "current": [plan.source_rows, automatic(issues)],
        "output": [count, len({f.source_row for f in findings})]}}
    if changes:
        result.update(source_sha256=original.dataset.source_sha256, original_scan_id=original.scan_id,
                      working_sha256=plan.scan.dataset.source_sha256, changes=changes)
    return result


def replacement_bytes(image):
    try:
        with native_path(Path(image)).open("rb") as source:
            data = source.read(MAX_IMAGE_BYTES + 1)
    except OSError as exc:
        raise DataScopeError("BAD_REPLACEMENT") from exc
    if ImageDecoder().check(b64encode(data).decode()):
        raise DataScopeError("BAD_REPLACEMENT")
    return data


def pending_edits(events):
    """Compute the undo stack for a single row without deleting its audit trail."""
    stack = []
    for event in events:
        if event["action"] == "restore":
            stack.clear()
        elif event["action"] == "undo":
            if stack:
                stack.pop()
        else:
            stack.append(event)
    return stack


class Editor:
    def __init__(self, store, repo):
        self.store = store
        self.repo = repo

    def row(self, scan, number):
        return self.store.read_row(self.repo.open_scan(scan).dataset, number)

    def edit(self, scan, number, sample_id, text, reason, image=None):
        before = self.row(scan, number)
        if not sample_id.strip():
            raise DataScopeError("ID_INVALID")
        payload = before.image_base64
        if image:
            payload = b64encode(replacement_bytes(image)).decode()
        after = replace(before, sample_id=sample_id, text=text, image_base64=payload)
        return self.commit(scan, before, after, reason)

    def undo(self, scan, number, original=False):
        events = [c for c in self.repo.changes(scan) if c["source_row"] == number]
        events = pending_edits(events)
        if not events:
            raise DataScopeError("NO_UNDO")
        parent = events[0 if original else -1]["parent_id"]
        return self.commit(scan, self.row(scan, number), self.row(parent, number), f"恢复本行至检查 #{parent}",
                           "restore" if original else "undo")

    def materialize(self, ref, row):
        with TemporaryDirectory(dir=self.repo.data_root) as folder:
            path = Path(folder) / "revision.parquet"
            with self.store.verified_reader(ref) as reader, native_path(path).open("xb") as stream:
                schema = reader.schema_arrow
                with pq.ParquetWriter(stream, schema) as writer:
                    start = 1
                    for batch in reader.iter_batches(batch_size=24):
                        if start <= row.source_row < start + batch.num_rows:
                            items = batch.to_pylist()
                            items[row.source_row-start] = dict(id=row.sample_id, text=row.text,
                                                               image_base64=row.image_base64)
                            batch = pa.RecordBatch.from_pylist(items, schema=schema)
                        writer.write_batch(batch)
                        start += batch.num_rows
            return replace(self.store.capture(path), source_file=ref.source_file)

    def commit(self, scan, before, after, reason, action="edit"):
        if not reason.strip():
            raise DataScopeError("EDIT_REASON")
        if before == after:
            raise DataScopeError("NO_CHANGE")
        parent = self.repo.open_scan(scan)
        number = before.source_row
        def fields(record):
            image = record.image_base64
            return {"id": record.sample_id, "text": record.text,
                    "image_base64_sha256": sha256(image.encode()).hexdigest() if image is not None else None}
        old = fields(before)
        delta = {k:[old[k],v] for k,v in fields(after).items() if old[k] != v}
        delta["_action"] = action
        with self.repo.operation("check") as op:
            ref = self.materialize(parent.dataset, after)
            try:
                version = parent.rule_set_version
                count, hits = detect(self.store.iter_rows(ref), version)
                hits = list(hits)
                previous = self.repo.get_issues(scan)
                automatic = {f.source_row for f in hits}
                for item in previous:
                    if item.source_row != number and item.source_row not in automatic:
                        hits.extend(f for f in item.findings if f.rule == ExtraRule.MANUAL)
                grouped = {}
                for f in hits:
                    grouped.setdefault(f.source_row, set()).add(f)
                carry = [r for r in previous if r.source_row != number and
                         set(r.findings) == grouped.get(r.source_row)]
                return self.repo.save_scan(ref, count, tuple(hits), version, op,
                                           revision=(scan, number, reason.strip(), delta, carry))
            except Exception:
                with suppress(OSError):
                    native_path(self.store.snapshot_path(ref)).unlink()
                raise
