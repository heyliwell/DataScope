"""SQLite persistence for completed scans, reviews and local operation logs."""

from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import json
import sqlite3
from uuid import uuid4

from .errors import DataScopeError
from .models import ExtraRule, DatasetRef, ExportPlan, Finding, IssueRow, ReviewDecision, ReviewState, RuleCode, ScanRef

SCHEMA = """
CREATE TABLE IF NOT EXISTS dataset (
    dataset_id TEXT PRIMARY KEY NOT NULL,
    source_file TEXT NOT NULL,
    source_sha256 TEXT NOT NULL CHECK(length(source_sha256)=64 AND source_sha256 NOT GLOB '*[^0-9a-f]*'),
    source_rows INTEGER NOT NULL CHECK(source_rows BETWEEN 1 AND 1000),
    source_bytes INTEGER NOT NULL CHECK(source_bytes BETWEEN 1 AND 26214400),
    imported_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS scan_run (
    scan_id INTEGER PRIMARY KEY,
    dataset_id TEXT NOT NULL REFERENCES dataset(dataset_id),
    rule_set_version TEXT NOT NULL,
    completed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS revision (
    scan_id INTEGER PRIMARY KEY REFERENCES scan_run(scan_id),
    parent_id INTEGER NOT NULL REFERENCES scan_run(scan_id),
    source_row INTEGER NOT NULL CHECK(source_row BETWEEN 1 AND 1000),
    reason TEXT NOT NULL CHECK(length(reason)>0),
    delta TEXT NOT NULL,
    CHECK(parent_id < scan_id)
);
CREATE TABLE IF NOT EXISTS issue_row (
    scan_id INTEGER NOT NULL REFERENCES scan_run(scan_id),
    source_row INTEGER NOT NULL CHECK(source_row BETWEEN 1 AND 1000),
    PRIMARY KEY(scan_id, source_row)
);
CREATE TABLE IF NOT EXISTS finding (
    scan_id INTEGER NOT NULL,
    source_row INTEGER NOT NULL,
    rule_code TEXT NOT NULL,
    reason_code TEXT NOT NULL,
    PRIMARY KEY(scan_id, source_row, rule_code),
    FOREIGN KEY(scan_id, source_row) REFERENCES issue_row(scan_id, source_row),
    CHECK(
        (rule_code='EMPTY_TEXT' AND reason_code IN ('NULL','EMPTY','WHITESPACE'))
        OR (rule_code='INVALID_IMAGE' AND reason_code IN
            ('NULL','EMPTY','BASE64_INVALID','BYTE_LIMIT','FORMAT_UNSUPPORTED','DECODE_FAILED','PIXEL_LIMIT'))
        OR (rule_code='DUPLICATE_ID' AND reason_code='EXACT_MATCH')
    )
);
CREATE TABLE IF NOT EXISTS visual_finding (
    scan_id INTEGER NOT NULL,
    source_row INTEGER NOT NULL,
    rule_code TEXT NOT NULL CHECK(rule_code='SIMILAR'),
    reason_code TEXT NOT NULL,
    PRIMARY KEY(scan_id, source_row),
    FOREIGN KEY(scan_id, source_row) REFERENCES issue_row(scan_id, source_row)
);
CREATE TABLE IF NOT EXISTS extra_finding (
    scan_id INTEGER NOT NULL,
    source_row INTEGER NOT NULL,
    rule_code TEXT NOT NULL CHECK(rule_code IN ('DUPLICATE_IMAGE','MANUAL')),
    reason_code TEXT NOT NULL CHECK(length(reason_code)>0),
    PRIMARY KEY(scan_id, source_row, rule_code),
    FOREIGN KEY(scan_id, source_row) REFERENCES issue_row(scan_id, source_row)
);
CREATE TABLE IF NOT EXISTS review_decision (
    scan_id INTEGER NOT NULL,
    source_row INTEGER NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('pending','retained','excluded')),
    reason TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(scan_id, source_row),
    FOREIGN KEY(scan_id, source_row) REFERENCES issue_row(scan_id, source_row),
    CHECK((state='excluded' AND reason IS NOT NULL AND length(CAST(reason AS BLOB))>0)
        OR (state<>'excluded' AND reason IS NULL))
);
CREATE TABLE IF NOT EXISTS operation_log (
    operation_id TEXT PRIMARY KEY NOT NULL,
    task_type TEXT NOT NULL CHECK(task_type IN ('import','check','export')),
    started_at TEXT NOT NULL,
    finished_at TEXT,
    outcome TEXT NOT NULL CHECK(outcome IN ('running','success','failure','cancelled')),
    error_code TEXT,
    CHECK((outcome='running') = (finished_at IS NULL)),
    CHECK((outcome='failure') = (error_code IS NOT NULL))
);
CREATE TABLE IF NOT EXISTS export_job (
    operation_id TEXT PRIMARY KEY NOT NULL REFERENCES operation_log(operation_id),
    target_parent TEXT NOT NULL,
    stage_name TEXT,
    parquet_sha256 TEXT,
    manifest_sha256 TEXT,
    CHECK((parquet_sha256 IS NULL) = (manifest_sha256 IS NULL)),
    CHECK(parquet_sha256 IS NULL OR
        (length(parquet_sha256)=64 AND parquet_sha256 NOT GLOB '*[^0-9a-f]*'
         AND length(manifest_sha256)=64 AND manifest_sha256 NOT GLOB '*[^0-9a-f]*'))
);
CREATE INDEX IF NOT EXISTS scan_recent ON scan_run(completed_at, scan_id);
CREATE INDEX IF NOT EXISTS scan_dataset ON scan_run(dataset_id);
CREATE INDEX IF NOT EXISTS operation_time ON operation_log(started_at);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


class SqliteRepository:
    def __init__(self, data_root: Path):
        self.data_root = Path(data_root).resolve()
        self.path = self.data_root / "datascope.sqlite3"
        try:
            self.data_root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise DataScopeError("STORAGE_FAILED") from exc
        with self.transaction() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def transaction(self):
        db = None
        try:
            db = sqlite3.connect(self.path)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                db.execute("BEGIN")
                yield db
        except sqlite3.Error as exc:
            raise DataScopeError("STORAGE_FAILED") from exc
        finally:
            if db is not None:
                db.close()

    @contextmanager
    def operation(self, task_type: str, operation_id: str | None = None):
        operation_id = operation_id or uuid4().hex
        with self.transaction() as db:
            db.execute(
                "INSERT INTO operation_log(operation_id, task_type, started_at, outcome) VALUES (?,?,?,'running')",
                (operation_id, task_type, now()),
            )
        try:
            yield operation_id
        except DataScopeError as exc:
            self.finish_operation(operation_id, "failure", exc.code)
            raise

    @staticmethod
    def finish_in(db, operation_id: str, outcome: str, error_code: str | None = None):
        db.execute(
            """UPDATE operation_log SET finished_at=?, outcome=?, error_code=?
               WHERE operation_id=? AND outcome='running'""",
            (now(), outcome, error_code, operation_id),
        )

    def finish_operation(self, operation_id: str, outcome: str, error_code: str | None = None):
        with self.transaction() as db:
            self.finish_in(db, operation_id, outcome, error_code)

    def list_operations(self) -> list[dict]:
        with self.transaction() as db:
            rows = db.execute("SELECT * FROM operation_log ORDER BY started_at DESC, operation_id DESC")
            return [dict(row) for row in rows]

    def save_dataset(self, dataset: DatasetRef, operation_id: str):
        with self.transaction() as db:
            db.execute(
                "INSERT INTO dataset VALUES (?,?,?,?,?,?)",
                (dataset.dataset_id, dataset.source_file, dataset.source_sha256,
                 dataset.source_rows, dataset.source_bytes, now()),
            )
            self.finish_in(db, operation_id, "success")

    @staticmethod
    def _dataset(row: sqlite3.Row) -> DatasetRef:
        return DatasetRef(row["dataset_id"], row["source_file"], row["source_sha256"],
                          row["source_rows"], row["source_bytes"])

    def get_dataset(self, dataset_id: str) -> DatasetRef:
        with self.transaction() as db:
            row = db.execute("SELECT * FROM dataset WHERE dataset_id=?", (dataset_id,)).fetchone()
        if row is None:
            raise DataScopeError("DATASET_NOT_FOUND")
        return self._dataset(row)

    def save_scan(self, dataset: DatasetRef, checked_rows: int, findings: tuple[Finding, ...],
                  rule_set_version: str, operation_id: str, revision=None) -> ScanRef:
        issue_rows = sorted({finding.source_row for finding in findings})
        if checked_rows != dataset.source_rows or any(not 1 <= row <= checked_rows for row in issue_rows):
            raise DataScopeError("CHECK_FAILED")
        completed_at = now()
        with self.transaction() as db:
            if revision:
                db.execute("INSERT INTO dataset VALUES (?,?,?,?,?,?)",
                           (dataset.dataset_id, dataset.source_file, dataset.source_sha256,
                            dataset.source_rows, dataset.source_bytes, completed_at))
            scan_id = db.execute(
                "INSERT INTO scan_run(dataset_id, rule_set_version, completed_at) VALUES (?,?,?)",
                (dataset.dataset_id, rule_set_version, completed_at),
            ).lastrowid
            db.executemany("INSERT INTO issue_row VALUES (?,?)", ((scan_id, row) for row in issue_rows))
            db.executemany(
                "INSERT INTO finding VALUES (?,?,?,?)",
                ((scan_id, item.source_row, item.rule, item.reason) for item in findings
                 if isinstance(item.rule, RuleCode)),
            )
            db.executemany(
                "INSERT INTO extra_finding VALUES (?,?,?,?)",
                ((scan_id, item.source_row, item.rule, item.reason) for item in findings
                 if isinstance(item.rule, ExtraRule) and item.rule != ExtraRule.SIMILAR),
            )
            db.executemany(
                "INSERT INTO visual_finding VALUES (?,?,?,?)",
                ((scan_id, item.source_row, item.rule, item.reason) for item in findings
                 if item.rule == ExtraRule.SIMILAR),
            )
            if revision:
                parent, row, reason, delta, carry = revision
                db.execute("INSERT INTO revision VALUES (?,?,?,?,?)",
                           (scan_id, parent, row, reason, json.dumps(delta, ensure_ascii=False)))
                db.executemany("INSERT INTO review_decision VALUES(?,?,?,?,?)",
                               [(scan_id, item.source_row, item.state, item.reason, item.updated_at)
                                for item in carry if item.updated_at])
            self.finish_in(db, operation_id, "success")
        return ScanRef(scan_id, dataset, rule_set_version, completed_at)

    @classmethod
    def _scan(cls, row: sqlite3.Row) -> ScanRef:
        return ScanRef(row["scan_id"], cls._dataset(row), row["rule_set_version"], row["completed_at"])

    def changes(self, scan_id):
        with self.transaction() as db:
            rows = db.execute("""WITH RECURSIVE history AS (
                SELECT * FROM revision WHERE scan_id=?
                UNION ALL SELECT r.* FROM revision r JOIN history h ON r.scan_id=h.parent_id)
                SELECT h.*, s.completed_at FROM history h JOIN scan_run s USING(scan_id)
                ORDER BY h.scan_id""", (scan_id,)).fetchall()
        history = []
        for record in rows:
            delta = json.loads(record["delta"])
            action = delta.pop("_action", "edit")
            history.append(dict(dict(record), delta=delta, action=action))
        return history

    def list_scans(self) -> list[ScanRef]:
        with self.transaction() as db:
            rows = db.execute(
                """SELECT s.*, d.* FROM scan_run s JOIN dataset d USING(dataset_id)
                   ORDER BY s.completed_at DESC, s.scan_id DESC"""
            )
            return [self._scan(row) for row in rows]

    def open_scan(self, scan_id: int | None = None) -> ScanRef | None:
        query = "SELECT s.*, d.* FROM scan_run s JOIN dataset d USING(dataset_id)"
        with self.transaction() as db:
            if scan_id is None:
                row = db.execute(query + " ORDER BY s.completed_at DESC, s.scan_id DESC LIMIT 1").fetchone()
            else:
                row = db.execute(query + " WHERE s.scan_id=?", (scan_id,)).fetchone()
        if row is not None:
            return self._scan(row)
        if scan_id is not None:
            raise DataScopeError("SCAN_NOT_FOUND")
        return None

    def get_issues(self, scan_id: int, source_row: int | None = None) -> tuple[IssueRow, ...]:
        query = """SELECT f.source_row, f.rule_code, f.reason_code,
                          COALESCE(d.state, 'pending') AS state, d.reason, d.updated_at
                   FROM (SELECT * FROM finding UNION ALL SELECT * FROM extra_finding UNION ALL SELECT * FROM visual_finding) f LEFT JOIN review_decision d USING(scan_id, source_row)
                   WHERE f.scan_id=?"""
        params = (scan_id,)
        if source_row is not None:
            query += " AND f.source_row=?"
            params += (source_row,)
        with self.transaction() as db:
            records = list(db.execute(query + " ORDER BY f.source_row, f.rule_code", params))
        groupings = {}
        info = {}
        for row in records:
            number = row["source_row"]
            code = row["rule_code"]
            rule = ExtraRule(code) if code in ExtraRule else RuleCode(code)
            groupings.setdefault(number, []).append(Finding(number, rule, row["reason_code"]))
            info[number] = (ReviewState(row["state"]), row["reason"], row["updated_at"])
        return tuple(IssueRow(number, tuple(items), *info[number]) for number, items in groupings.items())

    def manual_flag(self, scan_id: int, source_row: int, reason: str | None):
        key = (scan_id, source_row)
        with self.transaction() as db:
            if reason is None:
                removed = db.execute("DELETE FROM extra_finding WHERE scan_id=? AND source_row=? "
                                     "AND rule_code='MANUAL'", key)
                if not removed.rowcount:
                    raise DataScopeError("ROW_NOT_FOUND")
                db.execute("DELETE FROM review_decision WHERE scan_id=? AND source_row=?", key)
                db.execute("DELETE FROM issue_row WHERE scan_id=? AND source_row=?", key)
                return
            if not reason.strip():
                raise DataScopeError("REASON_REQUIRED")
            inserted = db.execute("""INSERT OR IGNORE INTO issue_row
                SELECT scan_id, ? FROM scan_run JOIN dataset USING(dataset_id)
                WHERE scan_id=? AND ? BETWEEN 1 AND source_rows""", (source_row, scan_id, source_row))
            if not inserted.rowcount:
                raise DataScopeError("ROW_NOT_FOUND")
            db.execute("INSERT INTO extra_finding VALUES (?,?,'MANUAL',?)", (*key, reason.strip()))

    def save_decision(self, scan_id: int, source_row: int, state: ReviewState,
                      reason: str | None) -> ReviewDecision:
        with self.transaction() as db:
            if db.execute("SELECT 1 FROM scan_run WHERE scan_id=?", (scan_id,)).fetchone() is None:
                raise DataScopeError("SCAN_NOT_FOUND")
            if db.execute("SELECT 1 FROM issue_row WHERE scan_id=? AND source_row=?",
                          (scan_id, source_row)).fetchone() is None:
                raise DataScopeError("ROW_NOT_FOUND")
            updated_at = now()
            db.execute(
                """INSERT INTO review_decision VALUES(?,?,?,?,?)
                   ON CONFLICT(scan_id, source_row) DO UPDATE SET
                   state=excluded.state, reason=excluded.reason, updated_at=excluded.updated_at""",
                (scan_id, source_row, state, reason, updated_at),
            )
        return ReviewDecision(scan_id, source_row, state, reason, updated_at)

    def save_pair(self, scan_id, decisions):
        with self.transaction() as db:
            saved = now()
            db.executemany("""INSERT INTO review_decision VALUES(?,?,?,?,?)
                ON CONFLICT(scan_id, source_row) DO UPDATE SET
                state=excluded.state, reason=excluded.reason, updated_at=excluded.updated_at""",
                [(scan_id, row, state, reason, saved) for row, state, reason in decisions])

    def read_export_state(self, scan_id: int, export_id: str) -> ExportPlan:
        with self.transaction() as db:
            scan_row = db.execute(
                "SELECT s.*, d.* FROM scan_run s JOIN dataset d USING(dataset_id) WHERE s.scan_id=?",
                (scan_id,),
            ).fetchone()
            if scan_row is None:
                raise DataScopeError("SCAN_NOT_FOUND")
            decisions = list(db.execute(
                """SELECT i.source_row, COALESCE(d.state,'pending') AS state, d.reason
                   FROM issue_row i LEFT JOIN review_decision d USING(scan_id, source_row)
                   WHERE i.scan_id=? ORDER BY i.source_row""",
                (scan_id,),
            ))
        pending = sum(row["state"] == ReviewState.PENDING for row in decisions)
        exclusions = tuple((row["source_row"], row["reason"]) for row in decisions
                           if row["state"] == ReviewState.EXCLUDED)
        return ExportPlan(export_id, self._scan(scan_row), pending, exclusions)

    def register_export(self, operation_id: str, target_parent: Path):
        with self.transaction() as db:
            inserted = db.execute(
                """INSERT INTO export_job(operation_id,target_parent)
                   SELECT operation_id, ? FROM operation_log
                   WHERE operation_id=? AND task_type='export' AND outcome='running'""",
                (str(target_parent), operation_id),
            )
            if inserted.rowcount != 1:
                raise DataScopeError("STORAGE_FAILED")

    def record_export_stage(self, operation_id: str, stage_name: str | None):
        with self.transaction() as db:
            db.execute("UPDATE export_job SET stage_name=? WHERE operation_id=?", (stage_name, operation_id))

    def mark_export_ready(self, operation_id: str, parquet_hash: str, manifest_hash: str):
        with self.transaction() as db:
            db.execute(
                "UPDATE export_job SET parquet_sha256=?, manifest_sha256=? WHERE operation_id=?",
                (parquet_hash, manifest_hash, operation_id),
            )

    def finish_export(self, operation_id: str, outcome: str, error_code: str | None = None,
                      *, stage_removed: bool):
        with self.transaction() as db:
            if stage_removed:
                db.execute("UPDATE export_job SET stage_name=NULL WHERE operation_id=?", (operation_id,))
            self.finish_in(db, operation_id, outcome, error_code)

    def interrupt_non_export_operations(self):
        with self.transaction() as db:
            db.execute(
                """UPDATE operation_log SET finished_at=?, outcome='failure', error_code='TASK_INTERRUPTED'
                   WHERE task_type IN ('import','check') AND outcome='running'""",
                (now(),),
            )

    def pending_export_recovery(self) -> list[dict]:
        with self.transaction() as db:
            rows = db.execute(
                """SELECT l.operation_id, l.outcome, e.target_parent, e.stage_name, e.parquet_sha256, e.manifest_sha256
                   FROM operation_log l LEFT JOIN export_job e USING(operation_id)
                   WHERE l.task_type='export' AND (l.outcome='running' OR e.stage_name IS NOT NULL)"""
            )
            return [dict(row) for row in rows]
