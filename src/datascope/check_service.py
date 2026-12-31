"""IF-02 and IF-03, coordinating headless checking and presenting saved results."""

from collections import Counter
from base64 import b64decode
from io import BytesIO
from PIL import Image, ImageOps

from .check_engine import CheckEngine, RULE_SET_VERSION
from .errors import DataScopeError, MESSAGES
from .images import IMAGE_REASONS, ImageDecoder
from .models import (
    ExtraRule, IssueRow, NormalRow, ResultFilter, Results, ReviewState, RowDetail, RuleCode, ScanRef, ScanSummary,
)
from .parquet_store import ParquetStore
from .repository import SqliteRepository


def counts_for(counts, version):
    result = {rule: counts[rule] for rule in RuleCode}
    if version == "3.0":
        result[ExtraRule.SIMILAR] = counts[ExtraRule.SIMILAR]
    if version in ("2.0", "3.0"):
        result[ExtraRule.DUPLICATE_IMAGE] = counts[ExtraRule.DUPLICATE_IMAGE]
    if counts[ExtraRule.MANUAL]:
        result[ExtraRule.MANUAL] = counts[ExtraRule.MANUAL]
    return result




def summarize(scan: ScanRef, rows: tuple[IssueRow, ...]) -> ScanSummary:
    counts = Counter(item.rule for row in rows for item in row.findings)
    return ScanSummary(scan.scan_id, scan.dataset.source_rows,
                       counts_for(counts, scan.rule_set_version), sum(counts.values()), len(rows))


class CheckService:
    def __init__(self, parquet: ParquetStore, repository: SqliteRepository, decoder: ImageDecoder):
        self.parquet = parquet
        self.repository = repository
        self.decoder = decoder
        self.engine = CheckEngine(decoder)

    def run_checks(self, dataset_id: str, exact_images: bool = False, similar: bool = False) -> ScanSummary:
        with self.repository.operation("check") as operation_id:
            dataset = self.repository.get_dataset(dataset_id)
            with_rows = self.parquet.iter_rows(dataset)
            try:
                if similar:
                    checked, findings = self.engine.evaluate(with_rows, True, True)
                elif exact_images:
                    checked, findings = self.engine.evaluate(with_rows, True)
                else:
                    checked, findings = self.engine.evaluate(with_rows)
            except (MemoryError, OSError, RuntimeError) as exc:
                raise DataScopeError("CHECK_FAILED") from exc
            finally:
                with_rows.close()
            version = "3.0" if similar else "2.0" if exact_images else RULE_SET_VERSION
            scan = self.repository.save_scan(dataset, checked, findings, version, operation_id)
            counts = Counter(item.rule for item in findings)
            return ScanSummary(scan.scan_id, checked, counts_for(counts, version),
                               len(findings), len({item.source_row for item in findings}))

    def get_results(self, scan_id: int, filter_by: ExtraRule | RuleCode | ReviewState | ResultFilter | None = None) -> Results:
        scan = self.repository.open_scan(scan_id)
        rows = self.repository.get_issues(scan_id)
        summary = summarize(scan, rows)
        states = Counter(row.state for row in rows)
        pending, excluded = states[ReviewState.PENDING], states[ReviewState.EXCLUDED]
        if filter_by is ResultFilter.NORMAL:
            issue_sources = {row.source_row for row in rows}
            return Results(scan, summary, tuple(
                NormalRow(number) for number in range(1, summary.checked_rows + 1) if number not in issue_sources
            ), pending, excluded)
        if isinstance(filter_by, (RuleCode, ExtraRule)):
            rows = tuple(row for row in rows if any(item.rule == filter_by for item in row.findings))
        elif isinstance(filter_by, ReviewState):
            rows = tuple(row for row in rows if row.state == filter_by)
        return Results(scan, summary, rows, pending, excluded)

    def photos(self, scan_id, rows):
        scan = self.repository.open_scan(scan_id)
        photos = []
        for number in rows:
            record = self.parquet.read_row(scan.dataset, number)
            if self.decoder.check(record.image_base64):
                raise DataScopeError("CHECK_FAILED")
            data = b64decode(record.image_base64)
            issues = self.repository.get_issues(scan_id, number)
            with Image.open(BytesIO(data)) as im:
                display = ImageOps.exif_transpose(im).convert("RGBA")
                photos.append((record, display, len(data), issues[0].state if issues else None))
        return photos

    def get_row_detail(self, scan_id: int, source_row: int) -> RowDetail:
        scan = self.repository.open_scan(scan_id)
        issues = self.repository.get_issues(scan_id, source_row)
        issue = issues[0] if issues else None
        try:
            record = self.parquet.read_row(scan.dataset, source_row)
        except DataScopeError as exc:
            if exc.code != "SNAPSHOT_UNAVAILABLE":
                raise
            return RowDetail(
                source_row, issue, sample_id=None, text=None, preview_png=None,
                preview_message=MESSAGES[exc.code], snapshot_available=False,
            )
        findings = issue.findings if issue else ()
        image_issue = next((item for item in findings if item.rule is RuleCode.INVALID_IMAGE), None)
        if image_issue is not None:
            return RowDetail(source_row, issue, record.sample_id, record.text, None, IMAGE_REASONS[image_issue.reason], True)
        preview, reason = self.decoder.thumbnail(record.image_base64)
        return RowDetail(source_row, issue, record.sample_id, record.text, preview, reason, True)
