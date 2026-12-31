"""FR-002/003: rule semantics, evidence, completeness, AC-002 and image bounds."""

from base64 import b64encode
from io import BytesIO

from PIL import Image
import pytest

from datascope.check_engine import CheckEngine
from datascope.check_service import CheckService
from datascope.errors import DataScopeError
from datascope.images import ImageDecoder
from datascope.models import MAX_IMAGE_BYTES, NormalRow, ResultFilter, ReviewState, RuleCode, SourceRow


def test_full_summary_and_separate_filters(services, sample_file):
    db, parquet, importer = services
    checker = CheckService(parquet, db, ImageDecoder())
    summary = checker.run_checks(importer.import_file(sample_file).dataset_id)
    assert summary.checked_rows == 6
    assert summary.counts_by_rule == {rule: 2 for rule in RuleCode}
    assert summary.finding_count == 6
    assert summary.issue_row_count == 5
    all_issues = checker.get_results(summary.scan_id)
    assert [row.source_row for row in all_issues.rows] == [2, 3, 4, 5, 6]
    assert all_issues.summary == summary
    assert [row.source_row for row in checker.get_results(summary.scan_id, RuleCode.DUPLICATE_ID).rows] == [4, 5]
    assert len(checker.get_results(summary.scan_id, ReviewState.PENDING).rows) == 5
    assert checker.get_results(summary.scan_id, ReviewState.EXCLUDED).rows == ()
    duplicate = checker.get_row_detail(summary.scan_id, 4)
    assert duplicate.sample_id == "重复-ID" and duplicate.text == "重复组·保留"
    assert duplicate.preview_png.startswith(b"\x89PNG")
    last = checker.get_row_detail(summary.scan_id, 6)
    assert {item.rule for item in last.issue.findings} == {RuleCode.EMPTY_TEXT, RuleCode.INVALID_IMAGE}
    assert last.preview_png is None and "图片字段为空值" in last.preview_message
    normal = checker.get_results(summary.scan_id, ResultFilter.NORMAL)
    assert normal.summary == summary
    assert normal.rows == (NormalRow(1),)
    record = checker.get_row_detail(summary.scan_id, 1)
    assert record.source_row == 1 and record.issue is None
    assert record.sample_id and record.text and record.preview_png.startswith(b"\x89PNG")
    with pytest.raises(DataScopeError) as exc:
        checker.get_row_detail(summary.scan_id, 7)
    assert exc.value.code == "ROW_NOT_FOUND"


def test_exact_duplicate_comparison_includes_every_row(image_base64):
    ids = [" example", "Example", "example", "example", "example ", "example"]
    rows = [SourceRow(number, key, "text", image_base64) for number, key in enumerate(ids, 1)]
    count, findings = CheckEngine(ImageDecoder()).evaluate(rows)
    assert count == 6
    assert [(finding.source_row, finding.rule) for finding in findings] == [
        (3, RuleCode.DUPLICATE_ID), (4, RuleCode.DUPLICATE_ID), (6, RuleCode.DUPLICATE_ID),
    ]


def encode_image(fmt, size):
    output = BytesIO()
    with Image.new("RGB", size, "cyan") as image:
        image.save(output, fmt)
    return output.getvalue()


@pytest.mark.parametrize(("value", "reason"), [
    (None, "NULL"),
    ("", "EMPTY"),
    ("a===", "BASE64_INVALID"),
    ("a-a=", "BASE64_INVALID"),
    ("TWF u", "BASE64_INVALID"),
    ("TWE", "BASE64_INVALID"),
    ("data:image/png;base64,AA==", "BASE64_INVALID"),
    ("QQ==", "DECODE_FAILED"),
])
def test_invalid_image_cause(value, reason):
    assert ImageDecoder().check(value) == reason


def test_image_limits_and_bad_images_do_not_stop_following_rows(image_base64):
    payloads = [
        (b"x" * (MAX_IMAGE_BYTES + 1), "BYTE_LIMIT"),
        (encode_image("PNG", (2_001, 2_000)), "PIXEL_LIMIT"),
        (encode_image("GIF", (5, 5)), "FORMAT_UNSUPPORTED"),
        (encode_image("JPEG", (32, 32))[:-20], "DECODE_FAILED"),
    ]
    rows = [
        SourceRow(number, str(number), "valid", b64encode(payload).decode("ascii"))
        for number, (payload, _) in enumerate(payloads, 1)
    ]
    rows.append(SourceRow(5, "5", "valid", image_base64))
    checked, findings = CheckEngine(ImageDecoder()).evaluate(rows)
    assert checked == 5
    assert [(item.source_row, item.rule, item.reason) for item in findings] == [
        (number, RuleCode.INVALID_IMAGE, reason) for number, (_, reason) in enumerate(payloads, 1)
    ]


def test_interrupted_read_keeps_previous_complete_result(services, sample_file, monkeypatch):
    db, store, importer = services
    checker = CheckService(store, db, ImageDecoder())
    ref = importer.import_file(sample_file)
    prior = checker.run_checks(ref.dataset_id)

    def interrupted(dataset):
        yield SourceRow(1, "1", None, None)
        raise DataScopeError("SNAPSHOT_UNAVAILABLE")

    monkeypatch.setattr(store, "iter_rows", interrupted)
    with pytest.raises(DataScopeError, match="快照"):
        checker.run_checks(ref.dataset_id)
    assert [scan.scan_id for scan in db.list_scans()] == [prior.scan_id]
    assert db.list_operations()[0]["outcome"] == "failure"
    assert checker.get_results(prior.scan_id).summary == prior


def test_missing_snapshot_keeps_saved_statistics(services, sample_file):
    db, store, importer = services
    checker = CheckService(store, db, ImageDecoder())
    ref = importer.import_file(sample_file)
    summary = checker.run_checks(ref.dataset_id)
    store.snapshot_path(ref).unlink()
    assert checker.get_results(summary.scan_id).summary == summary
    detail = checker.get_row_detail(summary.scan_id, 2)
    assert not detail.snapshot_available
    assert "快照" in detail.preview_message
    normal = checker.get_row_detail(summary.scan_id, 1)
    assert normal.issue is None and not normal.snapshot_available
    assert "快照" in normal.preview_message


def test_bad_import_does_not_hide_a_previous_scan(services, sample_file, tmp_path):
    db, store, importer = services
    checker = CheckService(store, db, ImageDecoder())
    summary = checker.run_checks(importer.import_file(sample_file).dataset_id)
    broken = tmp_path / "broken.parquet"
    broken.write_bytes(b"invalid")
    with pytest.raises(DataScopeError) as exc:
        importer.import_file(broken)
    assert exc.value.code == "SOURCE_UNREADABLE"
    assert db.open_scan().scan_id == summary.scan_id
    assert checker.get_results(summary.scan_id).summary == summary
