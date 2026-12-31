from pathlib import Path
import pytest

from datascope.errors import DataScopeError
from datascope.models import ReviewState
from datascope.similarity import Signature, distance, peers
from datascope.workspace import Workspace

DEMO = Path(__file__).resolve().parents[1] / "demo"


def test_signature_guards_and_threshold():
    a = Signature(0, bytes(192), 1.0)
    assert distance(a, Signature(63, bytes([18])*192, 1.0)) == 6
    assert distance(a, Signature(127, bytes(192), 1.0)) is None
    assert distance(a, Signature(0, bytes([90])*192, 1.0)) is None
    assert distance(a, Signature(0, bytes(192), 1.1)) is None


def test_pair_preview_and_persistence(tmp_path):
    w = Workspace(tmp_path)
    ds = w.importer.import_file(DEMO / "grid-compare.parquet")
    sid = w.checker.run_checks(ds.dataset_id, similar=True).scan_id
    w = Workspace(tmp_path)
    issues = w.repository.get_issues(sid)
    assert [row.source_row for row in issues] == [1,2,3,4,5,6]
    assert [p[0] for p in peers(issues[0])] == [2]
    assert peers(issues[-1]) == [(5, None)]
    with pytest.raises(DataScopeError):
        w.reviewer.save_pair(sid, (1,3), 0, "无关联")
    with pytest.raises(DataScopeError):
        w.reviewer.save_pair(sid, (1,2), 1, "   ")
    assert w.exporter.prepare_export(sid).pending_rows == 6
    w.reviewer.save_pair(sid, (1,2), 1, "保留另一张")
    w.reviewer.save_pair(sid, (3,4), None, None)
    for row in (5,6):
        w.reviewer.save_decision(sid, row, ReviewState.EXCLUDED, "两条均排除")
    plan = w.exporter.prepare_export(sid)
    assert plan.retained_rows == 9
    assert all(label in plan.pair_preview for label in ["两张都排除 1 对", "两张都保留 1 对", "保留其中一张 1 对"])


def test_unmodified_grid_no_visual_candidates(tmp_path):
    w = Workspace(tmp_path)
    ds = w.importer.import_file(DEMO / "grid-original.parquet")
    assert w.checker.run_checks(ds.dataset_id, similar=True).finding_count == 0
