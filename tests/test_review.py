"""AC-003: decisions follow source rows and survive reopening the application storage."""

import pytest

from datascope.check_service import CheckService
from datascope.errors import DataScopeError
from datascope.images import ImageDecoder
from datascope.models import ReviewState
from datascope.parquet_store import ParquetStore
from datascope.repository import SqliteRepository
from datascope.review_service import ReviewService


def test_reviews_reopen_independently_even_for_duplicate_ids(services, sample_file):
    db, store, importer = services
    dataset = importer.import_file(sample_file)
    scan = CheckService(store, db, ImageDecoder()).run_checks(dataset.dataset_id)
    reviewer = ReviewService(db)
    for row, reason in [(3, "图片损坏"), (5, "重复项"), (6, "缺少数据")]:
        reviewer.save_decision(scan.scan_id, row, ReviewState.EXCLUDED, reason)
    reviewer.save_decision(scan.scan_id, 4, ReviewState.RETAINED)

    reopened = SqliteRepository(db.data_root)
    restored = ReviewService(reopened).open_scan()
    assert restored.scan_id == scan.scan_id
    results = CheckService(ParquetStore(db.data_root), reopened, ImageDecoder()).get_results(restored.scan_id)
    assert [(row.source_row, row.state, row.reason) for row in results.rows] == [
        (2, ReviewState.PENDING, None),
        (3, ReviewState.EXCLUDED, "图片损坏"),
        (4, ReviewState.RETAINED, None),
        (5, ReviewState.EXCLUDED, "重复项"),
        (6, ReviewState.EXCLUDED, "缺少数据"),
    ]


def test_last_successful_decision_wins_and_new_scans_start_pending(services, sample_file):
    db, store, importer = services
    dataset = importer.import_file(sample_file)
    check = CheckService(store, db, ImageDecoder())
    old = check.run_checks(dataset.dataset_id)
    review = ReviewService(db)
    review.save_decision(old.scan_id, 2, "excluded", "第一次")
    with pytest.raises(DataScopeError) as exc:
        review.save_decision(old.scan_id, 2, "excluded", "　\t")
    assert exc.value.code == "REASON_REQUIRED"
    assert check.get_results(old.scan_id, ReviewState.EXCLUDED).rows[0].reason == "第一次"
    review.save_decision(old.scan_id, 2, "pending", "清掉旧理由")
    assert check.get_row_detail(old.scan_id, 2).issue.reason is None
    review.save_decision(old.scan_id, 2, "retained")
    new = check.run_checks(dataset.dataset_id)
    assert review.open_scan().scan_id == new.scan_id
    assert [scan.scan_id for scan in review.list_scans()] == [new.scan_id, old.scan_id]
    assert check.get_row_detail(old.scan_id, 2).issue.state is ReviewState.RETAINED
    assert check.get_row_detail(new.scan_id, 2).issue.state is ReviewState.PENDING


def test_invalid_review_requests_are_rejected(services, sample_file):
    db, store, importer = services
    review = ReviewService(db)
    assert review.open_scan() is None
    scan = CheckService(store, db, ImageDecoder()).run_checks(importer.import_file(sample_file).dataset_id)
    for scan_id, row, state, code in [
        (scan.scan_id + 1, 2, "retained", "SCAN_NOT_FOUND"),
        (scan.scan_id, 1, "excluded", "REASON_REQUIRED"),
        (scan.scan_id, 1, "retained", "ROW_NOT_FOUND"),
        (scan.scan_id, 2, "invalid", "STATE_INVALID"),
    ]:
        with pytest.raises(DataScopeError) as exc:
            review.save_decision(scan_id, row, state)
        assert exc.value.code == code
