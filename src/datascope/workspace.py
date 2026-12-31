"""Composition of the local services, shared by the desktop and acceptance tests."""

from contextlib import contextmanager, suppress
import os
from pathlib import Path
import re

from .check_service import CheckService
from .editing import Editor
from .errors import DataScopeError
from .export_service import ExportPublisher, ExportService
from .file_paths import native_path
from .images import ImageDecoder
from .import_service import ImportService
from .parquet_store import ParquetStore
from .repository import SqliteRepository
from .review_service import ReviewService

ORPHAN_CAPTURE = re.compile(r"\.capture-[a-f0-9]{32}\.tmp")


def default_data_root() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "DataScopePublic"


@contextmanager
def workspace_lock(root: Path):
    try:
        native_path(root).mkdir(parents=True, exist_ok=True)
        lease = native_path(root / "workspace.lock").open("a+b")
    except OSError as exc:
        raise DataScopeError("STORAGE_FAILED") from exc
    with lease:
        try:
            lease.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lease.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lease.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise DataScopeError("APP_IN_USE") from exc
        yield


class Workspace:
    def __init__(self, data_root: Path):
        self.repository = SqliteRepository(data_root)
        self.parquet = ParquetStore(self.repository.data_root)
        self.importer = ImportService(self.parquet, self.repository)
        self.checker = CheckService(self.parquet, self.repository, ImageDecoder())
        self.editor = Editor(self.parquet, self.repository)
        self.reviewer = ReviewService(self.repository)
        self.exporter = ExportService(self.parquet, self.repository, ExportPublisher(self.repository.data_root))

    def recover(self):
        self.exporter.recover_interrupted()
        snapshots = native_path(self.parquet.snapshots)
        if snapshots.is_dir():
            with suppress(OSError):
                for entry in snapshots.iterdir():
                    if ORPHAN_CAPTURE.fullmatch(entry.name) and not entry.is_dir():
                        with suppress(OSError):
                            entry.unlink()
