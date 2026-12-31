"""IF-01 accepts a validated snapshot and registers it atomically with its log."""

from contextlib import suppress
from pathlib import Path

from .file_paths import native_path
from .models import DatasetRef
from .parquet_store import ParquetStore
from .repository import SqliteRepository


class ImportService:
    def __init__(self, parquet: ParquetStore, repository: SqliteRepository):
        self.parquet = parquet
        self.repository = repository

    def import_file(self, path: Path) -> DatasetRef:
        with self.repository.operation("import") as operation_id:
            dataset = self.parquet.capture(path)
            try:
                self.repository.save_dataset(dataset, operation_id)
            except Exception:
                with suppress(OSError):
                    native_path(self.parquet.snapshot_path(dataset)).unlink(missing_ok=True)
                raise
            return dataset
