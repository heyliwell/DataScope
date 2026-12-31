"""AC-004/005/006/009: source preservation, paired output and failure recovery."""

from hashlib import sha256
import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from datascope.check_service import CheckService
from datascope.errors import DataScopeError
from datascope.export_service import ExportPublisher, ExportService
from datascope.file_paths import native_path
from datascope.images import ImageDecoder
from datascope.models import RuleCode
from datascope.repository import SqliteRepository
from datascope.review_service import ReviewService


def read_parquet(path):
    with native_path(path).open("rb") as stream:
        return pq.read_table(stream)


@pytest.fixture
def export_flow(services, sample_file, tmp_path):
    db, parquet, importer = services
    checker = CheckService(parquet, db, ImageDecoder())
    publisher = ExportPublisher(db.data_root)
    exporter = ExportService(parquet, db, publisher)
    reviewer = ReviewService(db)
    scan = checker.run_checks(importer.import_file(sample_file).dataset_id)
    target = tmp_path / "输出"
    target.mkdir()
    return db, scan, checker, reviewer, exporter, target


def test_export_original_rows_and_audit_manifest(export_flow, sample_file, sample_table):
    db, scan, _, review, export, target = export_flow
    exact_source = sample_file.read_bytes()
    review.save_decision(scan.scan_id, 4, "retained")
    exclusions = {3: "无法读取", 5: "重复 ID 保留第4行", 6: "两项异常"}
    for row, reason in exclusions.items():
        review.save_decision(scan.scan_id, row, "excluded", reason)
    plan = export.prepare_export(scan.scan_id)
    assert (plan.source_rows, plan.retained_rows, plan.excluded_rows, plan.pending_rows) == (6, 3, 3, 1)
    receipt = export.confirm_export(plan, target)
    assert receipt.parquet_path.parent == receipt.manifest_path.parent == target / plan.directory_name
    assert receipt.parquet_path.stem == receipt.manifest_path.stem == plan.export_id
    actual = read_parquet(receipt.parquet_path)
    assert actual.equals(sample_table.take([0, 1, 3]))
    assert actual.schema.equals(sample_table.schema)
    assert json.loads(native_path(receipt.manifest_path).read_text(encoding="utf-8")) == {
        "export_id": plan.export_id, "source_file": sample_file.name,
        "source_sha256": sha256(exact_source).hexdigest(),
        "rules": [{"code": rule, "version": plan.scan.rule_set_version} for rule in RuleCode],
        "source_rows": 6, "retained_rows": 3, "excluded_rows": 3, "pending_rows": 1,
        "exclusions": [
            {"source_row": row, "id": sample_table["id"][row - 1].as_py(), "reason": reason}
            for row, reason in exclusions.items()
        ],
    }
    assert sample_file.read_bytes() == exact_source
    assert db.list_operations()[0]["outcome"] == "success"


@pytest.mark.parametrize("exclude_all", [False, True])
def test_zero_anomalies_and_all_excluded(services, image_base64, tmp_path, exclude_all):
    db, parquet, importer = services
    source = tmp_path / "zero_edges.parquet"
    table = pa.table({
        "text": pa.array(["", ""] if exclude_all else ["A", "B"], type=pa.large_string()),
        "id": ["A", "B"], "image_base64": [image_base64, image_base64],
    })
    pq.write_table(table, source)
    dataset = importer.import_file(source)
    checker = CheckService(parquet, db, ImageDecoder())
    summary = checker.run_checks(dataset.dataset_id)
    if exclude_all:
        for number in (1, 2):
            ReviewService(db).save_decision(summary.scan_id, number, "excluded", "空文本")
    else:
        assert summary.issue_row_count == summary.finding_count == 0
        assert all(count == 0 for count in summary.counts_by_rule.values())
    service = ExportService(parquet, db, ExportPublisher(db.data_root))
    receipt = service.confirm_export(service.prepare_export(summary.scan_id), tmp_path)
    result = read_parquet(receipt.parquet_path)
    assert result.schema.equals(table.schema)
    assert result.equals(table.slice(0, 0) if exclude_all else table)


def test_cancel_and_existing_target_never_write_output(export_flow, sample_file):
    db, scan, _, _, export, target = export_flow
    unused = export.prepare_export(scan.scan_id)
    assert not list(target.iterdir())
    assert not any(log["task_type"] == "export" for log in db.list_operations())
    conflict = target / unused.directory_name
    conflict.mkdir()
    sentinel = conflict / f"{unused.export_id}.parquet"
    original = sample_file.read_bytes()
    native_path(sentinel).write_bytes(original)
    with pytest.raises(DataScopeError) as exc:
        export.confirm_export(unused, target)
    assert exc.value.code == "PATH_CONFLICT"
    assert native_path(sentinel).read_bytes() == original and list(conflict.iterdir()) == [sentinel]
    assert sample_file.read_bytes() == original
    assert db.list_operations()[0]["error_code"] == "PATH_CONFLICT"


@pytest.mark.parametrize(("suffix", "code"), [
    (".json", "MANIFEST_WRITE_FAILED"), (".parquet", "PARQUET_WRITE_FAILED"),
])
def test_one_write_fails_without_partial_delivery_then_retries(export_flow, monkeypatch, suffix, code):
    db, scan, checker, review, export, target = export_flow
    review.save_decision(scan.scan_id, 3, "excluded", "隐私理由不写日志")
    original_open = Path.open

    def failing_open(path, mode="r", *args, **kwargs):
        if path.parent.name.startswith(".datascope-stage-") and path.suffix == suffix and mode.startswith("x"):
            assert (suffix == ".parquet" or path.with_suffix(".parquet").is_file())
            raise PermissionError("private error")
        return original_open(path, mode, *args, **kwargs)

    with monkeypatch.context() as scope:
        scope.setattr(Path, "open", failing_open)
        first = export.prepare_export(scan.scan_id)
        with pytest.raises(DataScopeError) as exc:
            export.confirm_export(first, target)
        assert exc.value.code == code
    assert list(target.iterdir()) == []
    assert checker.get_row_detail(scan.scan_id, 3).issue.reason == "隐私理由不写日志"
    retry = export.prepare_export(scan.scan_id)
    assert retry.exclusions == first.exclusions and retry.export_id != first.export_id
    assert native_path(export.confirm_export(retry, target).manifest_path).is_file()
    logs = db.list_operations()
    assert {(item["task_type"], item["outcome"]) for item in logs} == {
        ("import", "success"), ("check", "success"), ("export", "failure"), ("export", "success"),
    }
    assert all(item["started_at"] and item["finished_at"] for item in logs)
    output = repr(logs)
    for secret in ("隐私理由不写日志", "private error", "无法解析的图片", "!bad!"):
        assert secret not in output
    assert next(item for item in logs if item["outcome"] == "failure")["error_code"] == code


def test_no_overwrite_if_target_created_after_temporary_writes(export_flow, monkeypatch):
    _, scan, _, _, export, target = export_flow
    plan = export.prepare_export(scan.scan_id)
    original = export.publisher.publish

    def conflict_during_publish(stage, final):
        final.mkdir()
        (final / "existing.txt").write_bytes(b"keep")
        original(stage, final)

    monkeypatch.setattr(export.publisher, "publish", conflict_during_publish)
    with pytest.raises(DataScopeError) as exc:
        export.confirm_export(plan, target)
    assert exc.value.code == "PATH_CONFLICT"
    final = target / plan.directory_name
    assert list(target.iterdir()) == [final]
    assert list(final.iterdir()) == [final / "existing.txt"]
    assert (final / "existing.txt").read_bytes() == b"keep"


def test_publish_then_recover_log_after_restart(export_flow, monkeypatch):
    db, scan, _, _, export, target = export_flow
    plan = export.prepare_export(scan.scan_id)
    with monkeypatch.context() as scope:
        def unavailable(*args, **kwargs):
            raise DataScopeError("STORAGE_FAILED")

        scope.setattr(db, "finish_export", unavailable)
        receipt = export.confirm_export(plan, target)
    assert receipt.log_pending and native_path(receipt.parquet_path).is_file()
    assert native_path(receipt.manifest_path).is_file()
    reopened = SqliteRepository(db.data_root)
    ExportService(export.parquet, reopened, ExportPublisher(db.data_root)).recover_interrupted()
    assert reopened.list_operations()[0]["outcome"] == "success"
    assert reopened.pending_export_recovery() == []


def test_recovery_cleans_only_the_registered_interrupted_stage(export_flow):
    db, scan, _, _, export, target = export_flow
    plan = export.prepare_export(scan.scan_id)
    with db.operation("export", plan.export_id):
        db.register_export(plan.export_id, target.resolve())
        stage = export.publisher.make_stage(target, target / plan.directory_name, plan.export_id)
        db.record_export_stage(plan.export_id, stage.name)
        native_path(stage / f"{plan.export_id}.parquet").write_bytes(b"incomplete")
    untouched = target / "existing"
    untouched.mkdir()
    export.recover_interrupted()
    assert list(target.iterdir()) == [untouched]
    assert db.list_operations()[0]["error_code"] == "TASK_INTERRUPTED"


def test_dictionary_encoded_string_fields_keep_their_logical_values(services, image_base64, tmp_path):
    db, parquet, importer = services
    source = tmp_path / "dictionary.parquet"
    write_arrow = pa.table({
        "text": ["first", "second", "third"],
        "id": pa.array(["duplicate", "unique", "duplicate"]).dictionary_encode(),
        "image_base64": [image_base64] * 3,
    })
    pq.write_table(write_arrow, source)
    ref = importer.import_file(source)
    summary = CheckService(parquet, db, ImageDecoder()).run_checks(ref.dataset_id)
    ReviewService(db).save_decision(summary.scan_id, 3, "excluded", "重复")
    export = ExportService(parquet, db, ExportPublisher(db.data_root))
    receipt = export.confirm_export(export.prepare_export(summary.scan_id), tmp_path)
    exported = read_parquet(receipt.parquet_path)
    assert exported.schema.equals(read_parquet(source).schema)
    assert exported.to_pylist() == write_arrow.slice(0, 2).to_pylist()


def test_report_failure_rolls_back_and_retries(export_flow, monkeypatch):
    db, scan, checker, reviewer, export, target = export_flow
    plan = export.prepare_export(scan.scan_id)
    original = Path.open

    def deny_report(self, *args, **kwargs):
        if self.name == "audit.html":
            raise PermissionError
        return original(self, *args, **kwargs)

    with monkeypatch.context() as scoped:
        scoped.setattr(Path, "open", deny_report)
        with pytest.raises(DataScopeError) as exc:
            export.confirm_export(plan, target, include_html=True)
        assert exc.value.code == "REPORT_FAILED"
    assert not list(target.iterdir())
    receipt = export.confirm_export(export.prepare_export(scan.scan_id), target, include_html=True)
    assert native_path(receipt.parquet_path.parent / "audit.html").is_file()
