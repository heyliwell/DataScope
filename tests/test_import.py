"""FR-001, AC-001 and the file limits in AC-007."""

from hashlib import sha256

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from datascope.errors import DataScopeError
from datascope.models import MAX_SOURCE_BYTES


def test_import_accepts_ordered_snapshot_and_never_changes_source(services, sample_file):
    db, store, importer = services
    before = sample_file.read_bytes()
    dataset = importer.import_file(sample_file)
    assert dataset.source_file == sample_file.name
    assert dataset.source_rows == 6
    assert dataset.source_sha256 == sha256(before).hexdigest()
    assert db.get_dataset(dataset.dataset_id) == dataset
    assert sample_file.read_bytes() == store.snapshot_path(dataset).read_bytes() == before
    rows = list(store.iter_rows(dataset))
    assert [row.source_row for row in rows] == list(range(1, 7))
    assert rows[3].sample_id == rows[4].sample_id and rows[3].text != rows[4].text
    assert store.read_row(dataset, 5) == rows[4]
    assert db.list_operations()[0]["outcome"] == "success"


@pytest.mark.parametrize(("variant", "code"), [
    ("missing_column", "SCHEMA_INVALID"),
    ("extra_column", "SCHEMA_INVALID"),
    ("duplicate_column", "SCHEMA_INVALID"),
    ("integer_id", "COLUMN_TYPE_INVALID"),
    ("binary_image", "COLUMN_TYPE_INVALID"),
    ("blank_id", "ID_INVALID"),
    ("null_id", "ID_INVALID"),
    ("empty", "ROW_COUNT_INVALID"),
    ("broken", "SOURCE_UNREADABLE"),
    ("missing_file", "SOURCE_UNREADABLE"),
])
def test_import_rejects_invalid_sources_without_registering_them(services, tmp_path, sample_table, variant, code):
    db, store, importer = services
    path = tmp_path / f"{variant}.parquet"
    variants = {
        "missing_column": sample_table.drop(["text"]),
        "extra_column": sample_table.append_column("extra", pa.array(["x"] * 6)),
        "duplicate_column": sample_table.append_column("id", pa.array(["x"] * 6)),
        "integer_id": sample_table.set_column(2, "id", pa.array(range(6))),
        "binary_image": sample_table.set_column(0, "image_base64", pa.array([b"x"] * 6)),
        "blank_id": sample_table.set_column(2, "id", pa.array(["　 ", "1", "2", "3", "4", "5"])),
        "null_id": sample_table.set_column(2, "id", pa.array(["1", None, "2", "3", "4", "5"])),
        "empty": sample_table.slice(0, 0),
    }
    if variant == "broken":
        path.write_bytes(b"not a parquet file")
    elif variant != "missing_file":
        pq.write_table(variants[variant], path)
    with pytest.raises(DataScopeError) as exc:
        importer.import_file(path)
    assert exc.value.code == code
    assert list(store.snapshots.iterdir()) == []
    assert db.list_operations()[0]["error_code"] == code
    with db.transaction() as connection:
        assert connection.execute("SELECT count(*) FROM dataset").fetchone()[0] == 0


@pytest.mark.parametrize(("rows", "accepted"), [(1000, True), (1001, False)])
def test_input_row_capacity(services, tmp_path, rows, accepted):
    _, _, importer = services
    path = tmp_path / "limit.parquet"
    pq.write_table(pa.table({
        "id": [str(row) for row in range(rows)], "text": [""] * rows, "image_base64": [""] * rows,
    }), path)
    if accepted:
        assert importer.import_file(path).source_rows == rows
    else:
        with pytest.raises(DataScopeError, match="1–1,000"):
            importer.import_file(path)


def test_rejects_file_over_25_mib_before_parquet_decode(services, tmp_path):
    _, _, importer = services
    path = tmp_path / "oversized.parquet"
    with path.open("wb") as stream:
        stream.truncate(MAX_SOURCE_BYTES + 1)
    with pytest.raises(DataScopeError) as exc:
        importer.import_file(path)
    assert exc.value.code == "FILE_TOO_LARGE"
