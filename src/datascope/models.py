"""Shared value objects. The business layer has no GUI dependencies."""

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

MAX_ROWS = 1_000
MAX_SOURCE_BYTES = 25 * 1024**2
MAX_IMAGE_BYTES = 2 * 1024**2
MAX_IMAGE_PIXELS = 4_000_000
REQUIRED_COLUMNS = frozenset(("id", "text", "image_base64"))


class RuleCode(StrEnum):
    EMPTY_TEXT = "EMPTY_TEXT"
    INVALID_IMAGE = "INVALID_IMAGE"
    DUPLICATE_ID = "DUPLICATE_ID"


class ExtraRule(StrEnum):
    DUPLICATE_IMAGE = "DUPLICATE_IMAGE"
    MANUAL = "MANUAL"
    SIMILAR = "SIMILAR"


class ReviewState(StrEnum):
    PENDING = "pending"
    RETAINED = "retained"
    EXCLUDED = "excluded"


class ResultFilter(StrEnum):
    NORMAL = "normal"


@dataclass(frozen=True, slots=True)
class DatasetRef:
    dataset_id: str
    source_file: str
    source_sha256: str
    source_rows: int
    source_bytes: int


@dataclass(frozen=True, slots=True)
class SourceRow:
    source_row: int
    sample_id: str
    text: str | None
    image_base64: str | None


@dataclass(frozen=True, slots=True)
class ScanRef:
    scan_id: int
    dataset: DatasetRef
    rule_set_version: str
    completed_at: str


@dataclass(frozen=True, slots=True)
class Finding:
    source_row: int
    rule: RuleCode | ExtraRule
    reason: str


@dataclass(frozen=True, slots=True)
class ScanSummary:
    scan_id: int
    checked_rows: int
    counts_by_rule: dict[RuleCode | ExtraRule, int]
    finding_count: int
    issue_row_count: int


@dataclass(frozen=True, slots=True)
class IssueRow:
    source_row: int
    findings: tuple[Finding, ...]
    state: ReviewState
    reason: str | None
    updated_at: str | None


@dataclass(frozen=True, slots=True)
class NormalRow:
    source_row: int


@dataclass(frozen=True, slots=True)
class ReviewDecision:
    scan_id: int
    source_row: int
    state: ReviewState
    reason: str | None
    updated_at: str


@dataclass(frozen=True, slots=True)
class Results:
    scan: ScanRef
    summary: ScanSummary
    rows: tuple[IssueRow | NormalRow, ...]
    pending_count: int
    excluded_count: int


@dataclass(frozen=True, slots=True)
class RowDetail:
    source_row: int
    issue: IssueRow | None
    sample_id: str | None
    text: str | None
    preview_png: bytes | None
    preview_message: str
    snapshot_available: bool


@dataclass(frozen=True, slots=True)
class ExportPlan:
    export_id: str
    scan: ScanRef
    pending_rows: int
    exclusions: tuple[tuple[int, str], ...]
    pair_preview: str = ""

    @property
    def source_rows(self) -> int:
        return self.scan.dataset.source_rows

    @property
    def excluded_rows(self) -> int:
        return len(self.exclusions)

    @property
    def retained_rows(self) -> int:
        return self.source_rows - self.excluded_rows

    @property
    def directory_name(self) -> str:
        return f"DataScope-{self.export_id}"


@dataclass(frozen=True, slots=True)
class ExportReceipt:
    export_id: str
    parquet_path: Path
    manifest_path: Path
    log_pending: bool = False
