"""File-backed parameter backup and append-only JSONL audit log."""

import json
import threading
from dataclasses import asdict
from pathlib import Path
from typing import Final

from real_time_cam.domain.params import ParamAuditRecord

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[4]
DEFAULT_AUDIT_LOG_PATH: Final[Path] = REPO_ROOT / "logs" / "param_audit.jsonl"
DEFAULT_BACKUP_PATH: Final[Path] = (
    REPO_ROOT / "configs" / "params" / "pre_write_backup.local.json"
)


class FileParamAuditLog:
    """Thread-safe JSONL audit trail and pre-write backup writer."""

    def __init__(
        self,
        audit_path: Path = DEFAULT_AUDIT_LOG_PATH,
        backup_path: Path = DEFAULT_BACKUP_PATH,
    ) -> None:
        """Create an audit writer targeting ``audit_path`` and ``backup_path``."""
        self._audit_path = audit_path
        self._backup_path = backup_path
        self._lock = threading.Lock()

    def save_backup(
        self,
        values: tuple[tuple[str, float], ...],
        timestamp_iso: str,
    ) -> None:
        """Write an atomic JSON snapshot of known parameter values."""
        payload = {
            "saved_at_utc": timestamp_iso,
            "parameters": {param_id: val for param_id, val in values},
        }
        serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        with self._lock:
            self._backup_path.parent.mkdir(parents=True, exist_ok=True)
            temp_path = self._backup_path.with_suffix(".tmp")
            temp_path.write_text(serialized, encoding="utf-8")
            temp_path.replace(self._backup_path)

    def append_record(self, record: ParamAuditRecord) -> None:
        """Append one JSONL audit line describing a parameter write attempt."""
        line = json.dumps(asdict(record), ensure_ascii=False) + "\n"
        with self._lock:
            self._audit_path.parent.mkdir(parents=True, exist_ok=True)
            with self._audit_path.open("a", encoding="utf-8") as handle:
                handle.write(line)


class InMemoryParamAuditLog:
    """In-memory ``ParamAuditPort`` double for unit tests."""

    def __init__(self) -> None:
        """Create empty backup and audit lists."""
        self.backups: list[tuple[str, tuple[tuple[str, float], ...]]] = []
        self.records: list[ParamAuditRecord] = []

    def save_backup(
        self,
        values: tuple[tuple[str, float], ...],
        timestamp_iso: str,
    ) -> None:
        """Record backup snapshot in memory."""
        self.backups.append((timestamp_iso, values))

    def append_record(self, record: ParamAuditRecord) -> None:
        """Record audit entry in memory."""
        self.records.append(record)
