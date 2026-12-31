"""IF-06/07. Create, verify and publish a Parquet and JSON pair as one directory."""

from contextlib import suppress
from dataclasses import replace
from .similarity import preview_pairs
import json
import os
from pathlib import Path
import re
import stat
from tempfile import mkdtemp
from uuid import uuid4

from .errors import DataScopeError
from .file_paths import native_path
from .editing import comparison
from .report import render_report
from .models import ExtraRule, ExportPlan, ExportReceipt, RuleCode
from .parquet_store import ParquetStore, file_sha256
from .repository import SqliteRepository

EXPORT_ID = re.compile(r"[a-f0-9]{32}")
STAGE_SUFFIX = re.compile(r"[a-z0-9_]+")


def output_paths(directory: Path, export_id: str) -> tuple[Path, Path]:
    return directory / f"{export_id}.parquet", directory / f"{export_id}.json"


def _occupied(path: Path) -> bool:
    return os.path.lexists(native_path(path))


def _canonical(path: Path) -> Path:
    resolved = str(native_path(path).resolve(strict=True))
    if resolved.startswith("\\\\?\\UNC\\"):
        return Path("\\\\" + resolved[8:])
    if resolved.startswith("\\\\?\\"):
        return Path(resolved[4:])
    return Path(resolved)


class ExportPublisher:
    def __init__(self, data_root: Path):
        self.data_root = Path(data_root).resolve()

    def location(self, target: Path) -> Path:
        try:
            resolved = _canonical(Path(target))
            if resolved.is_relative_to(self.data_root) or not native_path(resolved).is_dir():
                raise DataScopeError("PATH_CONFLICT")
            return resolved
        except (OSError, RuntimeError, ValueError) as exc:
            raise DataScopeError("PUBLISH_FAILED") from exc

    def make_stage(self, parent: Path, final: Path, export_id: str) -> Path:
        if _occupied(final):
            raise DataScopeError("PATH_CONFLICT")
        try:
            result = mkdtemp(prefix=f".datascope-stage-{export_id}-", dir=native_path(parent, reserve=64))
            return parent / Path(result).name
        except OSError as exc:
            raise DataScopeError("PUBLISH_FAILED") from exc

    @staticmethod
    def write_manifest(path: Path, manifest: dict):
        try:
            with native_path(path).open("x", encoding="utf-8", newline="\n") as stream:
                json.dump(manifest, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
        except (OSError, UnicodeError) as exc:
            raise DataScopeError("MANIFEST_WRITE_FAILED") from exc

    @staticmethod
    def verify_and_hash(parquet: Path, manifest_path: Path, expected: dict) -> tuple[str, str]:
        try:
            with native_path(manifest_path).open("r", encoding="utf-8") as stream:
                if json.load(stream) != expected:
                    raise DataScopeError("OUTPUT_VERIFY_FAILED")
            return file_sha256(parquet), file_sha256(manifest_path)
        except (OSError, ValueError) as exc:
            raise DataScopeError("OUTPUT_VERIFY_FAILED") from exc

    @staticmethod
    def publish(stage: Path, final: Path):
        try:
            if _occupied(final):
                raise DataScopeError("PATH_CONFLICT")
            native_path(stage).rename(native_path(final))
        except OSError as exc:
            if _occupied(final) or isinstance(exc, FileExistsError):
                raise DataScopeError("PATH_CONFLICT") from exc
            raise DataScopeError("PUBLISH_FAILED") from exc

    @staticmethod
    def cleanup_stage(parent: Path, name: str, export_id: str) -> bool:
        prefix = f".datascope-stage-{export_id}-"
        if not name.startswith(prefix) or not STAGE_SUFFIX.fullmatch(name[len(prefix):]):
            return False
        stage = native_path(parent / name, reserve=48)
        allowed = {path.name for path in output_paths(stage, export_id)} | {"audit.html"}
        try:
            if _canonical(parent) != parent:
                return False
            configured = stage.lstat()
            if (not stat.S_ISDIR(configured.st_mode)
                    or getattr(configured, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                return False
            entries = list(stage.iterdir())
            if any(entry.name not in allowed or entry.is_dir() for entry in entries):
                return False
            for entry in entries:
                entry.unlink()
            stage.rmdir()
            return True
        except FileNotFoundError:
            return not _occupied(stage)
        except OSError:
            return False


class ExportService:
    def __init__(self, parquet: ParquetStore, repository: SqliteRepository, publisher: ExportPublisher):
        self.parquet = parquet
        self.repository = repository
        self.publisher = publisher

    def prepare_export(self, scan_id: int) -> ExportPlan:
        plan = self.repository.read_export_state(scan_id, uuid4().hex)
        if plan.scan.rule_set_version != "3.0":
            return plan
        return replace(plan, pair_preview=preview_pairs(self.repository.get_issues(scan_id), plan.exclusions))

    def confirm_export(self, plan: ExportPlan, target_parent: Path, include_html: bool = False) -> ExportReceipt:
        export_id = plan.export_id
        if not EXPORT_ID.fullmatch(export_id):
            raise DataScopeError("PATH_CONFLICT")
        with self.repository.operation("export", export_id):
            parent = self.publisher.location(target_parent)
            final = parent / plan.directory_name
            self.repository.register_export(export_id, parent)
            stage = self.publisher.make_stage(parent, final, export_id)
            published = False
            try:
                self.repository.record_export_stage(export_id, stage.name)
                parquet, manifest = output_paths(stage, export_id)
                dataset = plan.scan.dataset
                excluded = {row for row, _ in plan.exclusions}
                ids = self.parquet.write_filtered(dataset, excluded, parquet)
                report = self._manifest(plan, ids)
                issues = self.repository.get_issues(plan.scan.scan_id)
                manual = [{"source_row": row.source_row, "reason": f.reason, "state": row.state}
                          for row in issues for f in row.findings if f.rule == ExtraRule.MANUAL]
                if manual:
                    report["manual_flags"] = manual
                if plan.scan.rule_set_version in ("2.0", "3.0"):
                    report["rules"].append({"code": "DUPLICATE_IMAGE", "version": plan.scan.rule_set_version})
                if plan.scan.rule_set_version == "3.0":
                    report["rules"].append({"code": "SIMILAR", "version": "3.0"})
                    report["pair_preview"] = plan.pair_preview
                    report["similar_pairs"] = [
                        {"rows": [row.source_row, other], "different_bits": score,
                         "text_differs": bool(diff[0]) if diff else None}
                        for row in issues for f in row.findings if f.rule == ExtraRule.SIMILAR
                        for score, other, *diff in json.loads(f.reason) if other > row.source_row]
                if include_html or self.repository.changes(plan.scan.scan_id):
                    report.update(comparison(self.repository, self.parquet, plan, issues))
                if include_html:
                    html = native_path(stage / "audit.html")
                    payload = render_report(plan, issues, report).encode("utf-8")
                    try:
                        with html.open("xb") as stream:
                            stream.write(payload)
                            stream.flush()
                            os.fsync(stream.fileno())
                        if html.read_bytes() != payload:
                            raise DataScopeError("REPORT_FAILED")
                        report["html_sha256"] = file_sha256(html)
                    except OSError as exc:
                        raise DataScopeError("REPORT_FAILED") from exc
                self.publisher.write_manifest(manifest, report)
                self.parquet.verify_filtered(dataset, excluded, parquet)
                hashes = self.publisher.verify_and_hash(parquet, manifest, report)
                self.repository.mark_export_ready(export_id, *hashes)
                self.publisher.publish(stage, final)
                published = True
            finally:
                if not published and self.publisher.cleanup_stage(parent, stage.name, export_id):
                    with suppress(DataScopeError):
                        self.repository.record_export_stage(export_id, None)
            log_pending = False
            try:
                self.repository.finish_export(export_id, "success", stage_removed=True)
            except DataScopeError:
                log_pending = True
            paths = output_paths(final, export_id)
            return ExportReceipt(export_id, *paths, log_pending=log_pending)

    @staticmethod
    def _manifest(plan: ExportPlan, ids: dict[int, str]) -> dict:
        dataset = plan.scan.dataset
        return {
            "export_id": plan.export_id,
            "source_file": dataset.source_file,
            "source_sha256": dataset.source_sha256,
            "rules": [{"code": rule, "version": plan.scan.rule_set_version} for rule in RuleCode],
            "source_rows": plan.source_rows,
            "retained_rows": plan.retained_rows,
            "excluded_rows": plan.excluded_rows,
            "pending_rows": plan.pending_rows,
            "exclusions": [{"source_row": row, "id": ids[row], "reason": reason} for row, reason in plan.exclusions],
        }

    def recover_interrupted(self):
        self.repository.interrupt_non_export_operations()
        for job in self.repository.pending_export_recovery():
            self._recover_job(job)

    def _recover_job(self, job: dict):
        export_id = job["operation_id"]
        if not job["target_parent"] or not EXPORT_ID.fullmatch(export_id):
            self.repository.finish_operation(export_id, "failure", "TASK_INTERRUPTED")
            return
        parent = Path(job["target_parent"])
        stage_name = job["stage_name"]
        cleaned = not stage_name or self.publisher.cleanup_stage(parent, stage_name, export_id)
        if job["outcome"] != "running":
            if cleaned:
                self.repository.record_export_stage(export_id, None)
            return
        final = parent / f"DataScope-{export_id}"
        verified = False
        with suppress(OSError, RuntimeError):
            if job["parquet_sha256"] and _canonical(final) == final:
                parquet, manifest = output_paths(final, export_id)
                verified = (_canonical(parquet) == parquet and _canonical(manifest) == manifest
                            and file_sha256(parquet) == job["parquet_sha256"]
                            and file_sha256(manifest) == job["manifest_sha256"])
                if verified:
                    verified = False
                    digest = json.loads(native_path(manifest).read_text(encoding="utf8")).get("html_sha256")
                    html = final / "audit.html"
                    verified = not digest or (_canonical(html) == html and file_sha256(html) == digest)
        if verified:
            self.repository.finish_export(export_id, "success", stage_removed=cleaned)
        else:
            code = "PATH_CONFLICT" if _occupied(final) else "TASK_INTERRUPTED"
            self.repository.finish_export(export_id, "failure", code, stage_removed=cleaned)
