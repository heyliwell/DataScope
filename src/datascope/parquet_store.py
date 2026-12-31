"""Read-only source capture, Parquet validation, and consistent source coordinates."""

from contextlib import contextmanager, suppress
from hashlib import file_digest, sha256
from itertools import zip_longest
import os
from pathlib import Path
from stat import S_ISREG
from uuid import uuid4

import pyarrow as pa
import pyarrow.parquet as pq

from .errors import DataScopeError
from .file_paths import native_path
from .models import DatasetRef, MAX_ROWS, MAX_SOURCE_BYTES, REQUIRED_COLUMNS, SourceRow

BATCH_SIZE = 24
COPY_BLOCK_SIZE = 1024 * 1024
PARQUET_ERRORS = (OSError, pa.ArrowException, ValueError, OverflowError, MemoryError)


def file_sha256(path: Path) -> str:
    with native_path(path).open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _signature(stat_result):
    return (stat_result.st_dev, stat_result.st_ino, stat_result.st_size, stat_result.st_mtime_ns)


class ParquetStore:
    def __init__(self, data_root: Path):
        self.snapshots = Path(data_root) / "snapshots"

    def snapshot_path(self, dataset: DatasetRef) -> Path:
        return self.snapshots / f"{dataset.dataset_id}.parquet"

    def capture(self, source_path: Path) -> DatasetRef:
        source_path = Path(source_path)
        snapshot_id = uuid4().hex
        stage = self.snapshots / f".capture-{snapshot_id}.tmp"
        final = self.snapshots / f"{snapshot_id}.parquet"
        try:
            native_path(self.snapshots).mkdir(parents=True, exist_ok=True)
            output = native_path(stage).open("xb")
        except OSError as exc:
            raise DataScopeError("SNAPSHOT_WRITE_FAILED") from exc
        try:
            try:
                with output:
                    size, digest = self._copy_source(native_path(source_path), output)
                    output.flush()
                    os.fsync(output.fileno())
            except OSError as exc:
                raise DataScopeError("SNAPSHOT_WRITE_FAILED") from exc
            count = self._validate(stage)
            try:
                native_path(stage).rename(native_path(final))
            except OSError as exc:
                raise DataScopeError("SNAPSHOT_WRITE_FAILED") from exc
        finally:
            with suppress(OSError):
                native_path(stage).unlink(missing_ok=True)
        return DatasetRef(snapshot_id, source_path.name, digest, count, size)

    def _copy_source(self, path: Path, output) -> tuple[int, str]:
        try:
            if not path.is_file():
                raise DataScopeError("SOURCE_UNREADABLE")
            source = path.open("rb")
        except OSError as exc:
            raise DataScopeError("SOURCE_UNREADABLE") from exc
        with source:
            try:
                first = os.fstat(source.fileno())
            except OSError as exc:
                raise DataScopeError("SOURCE_UNREADABLE") from exc
            if not S_ISREG(first.st_mode):
                raise DataScopeError("SOURCE_UNREADABLE")
            if first.st_size > MAX_SOURCE_BYTES:
                raise DataScopeError("FILE_TOO_LARGE")
            count, digest = 0, sha256()
            while True:
                try:
                    chunk = source.read(COPY_BLOCK_SIZE)
                except OSError as exc:
                    raise DataScopeError("SOURCE_UNREADABLE") from exc
                if not chunk:
                    break
                count += len(chunk)
                if count > MAX_SOURCE_BYTES:
                    raise DataScopeError("FILE_TOO_LARGE")
                output.write(chunk)
                digest.update(chunk)
            try:
                if _signature(os.fstat(source.fileno())) != _signature(first):
                    raise DataScopeError("SOURCE_CHANGED")
                source.seek(0)
                verify = sha256()
                remaining = count
                while remaining:
                    block = source.read(min(COPY_BLOCK_SIZE, remaining))
                    if not block:
                        raise DataScopeError("SOURCE_CHANGED")
                    verify.update(block)
                    remaining -= len(block)
                if source.read(1):
                    raise DataScopeError("SOURCE_CHANGED")
                second = verify.hexdigest()
                end = os.fstat(source.fileno())
                at_path = path.stat()
            except OSError as exc:
                raise DataScopeError("SOURCE_CHANGED") from exc
            if (count != first.st_size or _signature(first) != _signature(end)
                    or _signature(first) != _signature(at_path) or digest.hexdigest() != second):
                raise DataScopeError("SOURCE_CHANGED")
            return count, second

    def _validate(self, path: Path) -> int:
        try:
            with native_path(path).open("rb") as stream:
                reader = pq.ParquetFile(stream)
                schema = reader.schema_arrow
                names = schema.names
                if len(names) != len(REQUIRED_COLUMNS) or set(names) != REQUIRED_COLUMNS:
                    raise DataScopeError("SCHEMA_INVALID")
                for index, field in enumerate(schema):
                    data_type = field.type
                    if pa.types.is_dictionary(data_type):
                        data_type = data_type.value_type
                    if not (pa.types.is_string(data_type) or pa.types.is_large_string(data_type)
                            or pa.types.is_string_view(data_type)):
                        raise DataScopeError("COLUMN_TYPE_INVALID", f"字段 {field.name}。")
                    if reader.schema.column(index).logical_type.type != "STRING":
                        raise DataScopeError("COLUMN_TYPE_INVALID", f"字段 {field.name}。")
                total = reader.metadata.num_rows
                if not 1 <= total <= MAX_ROWS:
                    raise DataScopeError("ROW_COUNT_INVALID")
                found = 0
                for batch in reader.iter_batches(batch_size=BATCH_SIZE):
                    batch.validate(full=True)
                    for sample_id in batch.column(names.index("id")):
                        found += 1
                        value = sample_id.as_py()
                        if value is None or not value.strip():
                            raise DataScopeError("ID_INVALID", f"源行 {found}。")
                if found != total:
                    raise DataScopeError("ROW_COUNT_INVALID")
                return found
        except PARQUET_ERRORS as exc:
            raise DataScopeError("SOURCE_UNREADABLE") from exc

    @contextmanager
    def verified_reader(self, dataset: DatasetRef):
        try:
            stream = native_path(self.snapshot_path(dataset)).open("rb")
        except OSError as exc:
            raise DataScopeError("SNAPSHOT_UNAVAILABLE") from exc
        with stream:
            try:
                if (os.fstat(stream.fileno()).st_size != dataset.source_bytes
                        or file_digest(stream, "sha256").hexdigest() != dataset.source_sha256):
                    raise DataScopeError("SNAPSHOT_UNAVAILABLE")
                stream.seek(0)
                reader = pq.ParquetFile(stream)
            except PARQUET_ERRORS as exc:
                raise DataScopeError("SNAPSHOT_UNAVAILABLE") from exc
            yield reader

    @staticmethod
    def _source_rows(batches, names, first_row=1):
        id_index = names.index("id")
        text_index = names.index("text")
        image_index = names.index("image_base64")
        source_row = first_row
        for batch in batches:
            ids, texts, images = batch.column(id_index), batch.column(text_index), batch.column(image_index)
            for index in range(batch.num_rows):
                yield SourceRow(source_row, ids[index].as_py(), texts[index].as_py(), images[index].as_py())
                source_row += 1

    def iter_rows(self, dataset: DatasetRef):
        with self.verified_reader(dataset) as reader:
            try:
                yield from self._source_rows(reader.iter_batches(batch_size=BATCH_SIZE), reader.schema_arrow.names)
            except PARQUET_ERRORS as exc:
                raise DataScopeError("SNAPSHOT_UNAVAILABLE") from exc

    def read_row(self, dataset: DatasetRef, source_row: int) -> SourceRow:
        if not 1 <= source_row <= dataset.source_rows:
            raise DataScopeError("ROW_NOT_FOUND")
        with self.verified_reader(dataset) as reader:
            try:
                first = 1
                for group in range(reader.num_row_groups):
                    count = reader.metadata.row_group(group).num_rows
                    if first <= source_row < first + count:
                        batches = reader.iter_batches(batch_size=BATCH_SIZE, row_groups=[group])
                        return next(row for row in self._source_rows(batches, reader.schema_arrow.names, first)
                                    if row.source_row == source_row)
                    first += count
            except (*PARQUET_ERRORS, StopIteration) as exc:
                raise DataScopeError("SNAPSHOT_UNAVAILABLE") from exc
        raise DataScopeError("SNAPSHOT_UNAVAILABLE")

    @staticmethod
    def _export_batches(reader):
        try:
            yield from reader.iter_batches(batch_size=BATCH_SIZE)
        except PARQUET_ERRORS as exc:
            raise DataScopeError("SNAPSHOT_UNAVAILABLE") from exc

    def write_filtered(self, dataset: DatasetRef, exclusions: set[int], target: Path) -> dict[int, str]:
        excluded_ids = {}
        with self.verified_reader(dataset) as source:
            try:
                with native_path(target).open("xb") as output:
                    with pq.ParquetWriter(output, source.schema_arrow) as writer:
                        first = 1
                        id_column = source.schema_arrow.get_field_index("id")
                        for batch in self._export_batches(source):
                            keep = []
                            for index in range(batch.num_rows):
                                number = first + index
                                if number in exclusions:
                                    excluded_ids[number] = batch.column(id_column)[index].as_py()
                                else:
                                    keep.append(index)
                            if keep:
                                writer.write_batch(batch.take(pa.array(keep, type=pa.int32())))
                            first += batch.num_rows
                    output.flush()
                    os.fsync(output.fileno())
            except PARQUET_ERRORS as exc:
                raise DataScopeError("PARQUET_WRITE_FAILED") from exc
        if excluded_ids.keys() != exclusions or first != dataset.source_rows + 1:
            raise DataScopeError("SNAPSHOT_UNAVAILABLE")
        return excluded_ids

    def verify_filtered(self, dataset: DatasetRef, exclusions: set[int], output: Path):
        with self.verified_reader(dataset) as source:
            try:
                with native_path(output).open("rb") as stream:
                    reader = pq.ParquetFile(stream)
                    if (not reader.schema_arrow.equals(source.schema_arrow)
                            or reader.metadata.num_rows != dataset.source_rows - len(exclusions)):
                        raise DataScopeError("OUTPUT_VERIFY_FAILED")
                    names = source.schema_arrow.names
                    src = self._source_rows(self._export_batches(source), names)
                    retained = (row for row in src if row.source_row not in exclusions)
                    written = self._source_rows(reader.iter_batches(batch_size=BATCH_SIZE), names)
                    for expected, actual in zip_longest(retained, written):
                        if (expected is None or actual is None
                                or (expected.sample_id, expected.text, expected.image_base64)
                                != (actual.sample_id, actual.text, actual.image_base64)):
                            raise DataScopeError("OUTPUT_VERIFY_FAILED")
            except (*PARQUET_ERRORS, UnicodeError) as exc:
                raise DataScopeError("OUTPUT_VERIFY_FAILED") from exc
