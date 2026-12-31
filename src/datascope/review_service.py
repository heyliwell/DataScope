"""IF-04 and IF-05. Review decisions are attached to an anomalous source row."""

from .similarity import peers
from .errors import DataScopeError
from .models import ReviewDecision, ReviewState, ScanRef
from .repository import SqliteRepository


class ReviewService:
    def __init__(self, repository: SqliteRepository):
        self.repository = repository

    def save_decision(self, scan_id: int, source_row: int, state: ReviewState | str,
                      reason: str | None = None) -> ReviewDecision:
        try:
            state = ReviewState(state)
        except ValueError as exc:
            raise DataScopeError("STATE_INVALID") from exc
        if state is ReviewState.EXCLUDED:
            if not reason or not reason.strip():
                raise DataScopeError("REASON_REQUIRED")
        else:
            reason = None
        return self.repository.save_decision(scan_id, source_row, state, reason)

    def save_pair(self, scan_id, rows, keep, reason):
        if len(rows) != 2 or rows[0] == rows[1] or keep not in (0, 1, None):
            raise DataScopeError("STATE_INVALID")
        issues = self.repository.get_issues(scan_id, rows[0])
        if not issues or rows[1] not in dict(peers(issues[0])):
            raise DataScopeError("ROW_NOT_FOUND")
        if keep is not None and not (reason or "").strip():
            raise DataScopeError("REASON_REQUIRED")
        decisions = [(row, ReviewState.RETAINED, None) if keep is None or i == keep
                     else (row, ReviewState.EXCLUDED, reason.strip()) for i, row in enumerate(rows)]
        self.repository.save_pair(scan_id, decisions)

    def flag_normal(self, scan_id: int, source_row: int, reason: str):
        if not reason or not reason.strip():
            raise DataScopeError("REASON_REQUIRED")
        self.repository.manual_flag(scan_id, source_row, reason)

    def undo_flag(self, scan_id: int, source_row: int):
        self.repository.manual_flag(scan_id, source_row, None)

    def open_scan(self, scan_id: int | None = None) -> ScanRef | None:
        return self.repository.open_scan(scan_id)

    def list_scans(self) -> list[ScanRef]:
        return self.repository.list_scans()
