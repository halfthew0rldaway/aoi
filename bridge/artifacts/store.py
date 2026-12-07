from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sqlite3
import tempfile
import threading
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from .models import ArtifactFormat, ArtifactRecord, ArtifactStatus

DEFAULT_QUOTA_BYTES = 10 * 1024 * 1024 * 1024
MAX_ARTIFACT_BYTES = 100 * 1024 * 1024


class ArtifactQuotaExceeded(RuntimeError):
    """Raised when saving another unique artifact would exceed the configured quota."""


class ArtifactStoreError(RuntimeError):
    """Raised when private artifact storage cannot safely complete an operation."""


def _safe_filename(filename: str, file_format: ArtifactFormat) -> str:
    raw = unicodedata.normalize("NFC", str(filename)).replace("\\", "/")
    name = raw.rsplit("/", 1)[-1]
    name = "".join(char if char.isalnum() or char in " ._()-" else "_" for char in name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    name = re.sub(r"\.{2,}", ".", name)
    if not name or name in {".", ".."}:
        name = f"artifact.{file_format.value}"
    return name[:180].rstrip(" .") or f"artifact.{file_format.value}"


class ArtifactStore:
    """Private content-addressed byte storage with a durable SQLite catalogue."""

    def __init__(
        self,
        root: Path,
        db_path: Path,
        *,
        quota_bytes: int | None = None,
        max_artifact_bytes: int = MAX_ARTIFACT_BYTES,
    ) -> None:
        self.root = Path(root).expanduser()
        self.db_path = Path(db_path).expanduser()
        configured_quota = os.environ.get("AOI_ARTIFACT_QUOTA_BYTES")
        self.quota_bytes = quota_bytes if quota_bytes is not None else int(configured_quota or DEFAULT_QUOTA_BYTES)
        if self.quota_bytes < 0:
            raise ValueError("artifact quota cannot be negative")
        if max_artifact_bytes < 1:
            raise ValueError("max_artifact_bytes must be positive")
        self.max_artifact_bytes = max_artifact_bytes
        self._lock = threading.RLock()
        self.blob_root = self.root / "blobs"
        self.staging_root = self.root / ".staging"
        self._prepare_private_directories()
        self._initialize_catalogue()

    def _prepare_private_directories(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.root.chmod(0o700)
        self.blob_root.mkdir(mode=0o700, exist_ok=True)
        self.blob_root.chmod(0o700)
        self.staging_root.mkdir(mode=0o700, exist_ok=True)
        self.staging_root.chmod(0o700)
        self.db_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.db_path.is_symlink():
            raise ArtifactStoreError("catalogue path cannot be a symbolic link")

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _initialize_catalogue(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS artifacts (
                    id TEXT PRIMARY KEY,
                    filename TEXT NOT NULL,
                    format TEXT NOT NULL,
                    mime_type TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL CHECK (size_bytes >= 0),
                    sha256 TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    conversation_id TEXT NOT NULL,
                    turn_id TEXT NOT NULL,
                    parent_id TEXT REFERENCES artifacts(id),
                    version INTEGER NOT NULL CHECK (version >= 1),
                    status TEXT NOT NULL,
                    renderer TEXT,
                    renderer_version TEXT,
                    validation_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS artifacts_turn_id_idx ON artifacts(turn_id, created_at, id);
                CREATE INDEX IF NOT EXISTS artifacts_conversation_id_idx ON artifacts(conversation_id, created_at);
                CREATE INDEX IF NOT EXISTS artifacts_sha256_idx ON artifacts(sha256);
                """
            )
        self.db_path.chmod(0o600)

    @staticmethod
    def _blob_name(sha256: str) -> str:
        return f"{sha256}.blob"

    def _blob_path(self, sha256: str) -> Path:
        return self.blob_root / sha256[:2] / self._blob_name(sha256)

    def _stage_source(self, source: Path) -> tuple[Path, str, int]:
        source = Path(source)
        if not source.is_file():
            raise ArtifactStoreError("artifact source must be a regular file")

        descriptor, staging_name = tempfile.mkstemp(prefix="stage-", suffix=".tmp", dir=self.staging_root)
        staging_path = Path(staging_name)
        digest = hashlib.sha256()
        size_bytes = 0
        try:
            with source.open("rb") as input_file, os.fdopen(descriptor, "wb") as output_file:
                os.chmod(staging_path, 0o600)
                while chunk := input_file.read(1024 * 1024):
                    size_bytes += len(chunk)
                    if size_bytes > self.max_artifact_bytes:
                        raise ArtifactStoreError("artifact exceeds the configured per-file size limit")
                    digest.update(chunk)
                    output_file.write(chunk)
                output_file.flush()
                os.fsync(output_file.fileno())
            return staging_path, digest.hexdigest(), size_bytes
        except Exception:
            staging_path.unlink(missing_ok=True)
            raise

    def save_file(
        self,
        path: Path,
        *,
        filename: str,
        mime_type: str,
        format: str,
        conversation_id: str,
        turn_id: str,
        parent_id: str | None = None,
        renderer: str | None = None,
        renderer_version: str | None = None,
        validation: dict[str, object] | None = None,
    ) -> ArtifactRecord:
        try:
            file_format = ArtifactFormat(format)
        except ValueError as exc:
            raise ValueError(f"unsupported artifact format: {format}") from exc
        if not mime_type or len(mime_type) > 200 or "\r" in mime_type or "\n" in mime_type:
            raise ValueError("invalid MIME type")
        if not conversation_id or len(conversation_id) > 256 or not turn_id or len(turn_id) > 256:
            raise ValueError("conversation_id and turn_id must be non-empty and bounded")

        safe_name = _safe_filename(filename, file_format)
        staging_path, sha256, size_bytes = self._stage_source(Path(path))
        destination = self._blob_path(sha256)
        blob_created = False
        artifact_id = secrets.token_urlsafe(18)
        created_at = datetime.now(timezone.utc)
        validation_data = validation or {}
        try:
            with self._lock, self._connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                usage_row = connection.execute(
                    "SELECT COALESCE(SUM(unique_blobs.size_bytes), 0) AS usage_bytes "
                    "FROM (SELECT sha256, MAX(size_bytes) AS size_bytes FROM artifacts "
                    "WHERE status = ? GROUP BY sha256) AS unique_blobs",
                    (ArtifactStatus.COMPLETE.value,),
                ).fetchone()
                usage_bytes = int(usage_row["usage_bytes"] or 0)
                blob_already_catalogued = connection.execute(
                    "SELECT 1 FROM artifacts WHERE sha256 = ? AND status = ? LIMIT 1",
                    (sha256, ArtifactStatus.COMPLETE.value),
                ).fetchone() is not None
                if not blob_already_catalogued and usage_bytes + size_bytes > self.quota_bytes:
                    raise ArtifactQuotaExceeded(
                        f"artifact storage quota exceeded ({usage_bytes}/{self.quota_bytes} bytes used)"
                    )

                if destination.exists() or destination.is_symlink():
                    if destination.is_symlink() or not destination.is_file():
                        raise ArtifactStoreError("artifact blob path is not a regular file")
                    if destination.stat().st_size != size_bytes:
                        raise ArtifactStoreError("existing content-addressed artifact has an unexpected size")
                    existing_hash = hashlib.sha256(destination.read_bytes()).hexdigest()
                    if existing_hash != sha256:
                        raise ArtifactStoreError("existing content-addressed artifact failed hash verification")
                else:
                    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                    destination.parent.chmod(0o700)
                    os.replace(staging_path, destination)
                    destination.chmod(0o600)
                    blob_created = True

                version = 1
                if parent_id is not None:
                    parent = connection.execute(
                        "SELECT version, conversation_id FROM artifacts WHERE id = ? AND status = ?",
                        (parent_id, ArtifactStatus.COMPLETE.value),
                    ).fetchone()
                    if parent is None:
                        raise ValueError("parent artifact does not exist")
                    if parent["conversation_id"] != conversation_id:
                        raise ValueError("parent artifact belongs to another conversation")
                    version = int(parent["version"]) + 1

                connection.execute(
                    "INSERT INTO artifacts (id, filename, format, mime_type, size_bytes, sha256, created_at, "
                    "conversation_id, turn_id, parent_id, version, status, renderer, renderer_version, validation_json) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        artifact_id,
                        safe_name,
                        file_format.value,
                        mime_type,
                        size_bytes,
                        sha256,
                        created_at.isoformat(),
                        conversation_id,
                        turn_id,
                        parent_id,
                        version,
                        ArtifactStatus.COMPLETE.value,
                        renderer,
                        renderer_version,
                        json.dumps(validation_data, ensure_ascii=False, separators=(",", ":")),
                    ),
                )
                connection.commit()
        except Exception:
            if blob_created:
                try:
                    with self._connect() as cleanup_connection:
                        reference = cleanup_connection.execute(
                            "SELECT 1 FROM artifacts WHERE sha256 = ? LIMIT 1", (sha256,)
                        ).fetchone()
                    if reference is None:
                        destination.unlink(missing_ok=True)
                        try:
                            destination.parent.rmdir()
                        except OSError:
                            pass
                except sqlite3.Error:
                    pass
            raise
        finally:
            staging_path.unlink(missing_ok=True)

        record = self.get(artifact_id)
        if record is None:
            raise ArtifactStoreError("artifact was saved but its catalogue record could not be read")
        return record

    def _record_from_row(self, row: sqlite3.Row) -> ArtifactRecord:
        return ArtifactRecord(
            id=row["id"],
            filename=row["filename"],
            format=ArtifactFormat(row["format"]),
            mime_type=row["mime_type"],
            size_bytes=row["size_bytes"],
            sha256=row["sha256"],
            created_at=datetime.fromisoformat(row["created_at"]),
            conversation_id=row["conversation_id"],
            turn_id=row["turn_id"],
            parent_id=row["parent_id"],
            version=row["version"],
            status=ArtifactStatus(row["status"]),
            renderer=row["renderer"],
            renderer_version=row["renderer_version"],
            validation=json.loads(row["validation_json"]),
        )

    @staticmethod
    def _valid_id(artifact_id: str) -> bool:
        return bool(re.fullmatch(r"[A-Za-z0-9_-]{24}", artifact_id or ""))

    def get(self, artifact_id: str) -> ArtifactRecord | None:
        if not self._valid_id(artifact_id):
            return None
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM artifacts WHERE id = ?", (artifact_id,)).fetchone()
        return self._record_from_row(row) if row is not None else None

    def resolve_path(self, artifact_id: str) -> Path | None:
        record = self.get(artifact_id)
        if record is None or record.status != ArtifactStatus.COMPLETE:
            return None
        path = self._blob_path(record.sha256)
        try:
            if path.is_symlink() or not path.is_file():
                return None
            path.resolve(strict=True).relative_to(self.root.resolve(strict=True))
        except (OSError, ValueError):
            return None
        if path.stat().st_size != record.size_bytes:
            return None
        return path

    def list_turn(self, turn_id: str) -> list[ArtifactRecord]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM artifacts WHERE turn_id = ? AND status = ? ORDER BY created_at, id",
                (turn_id, ArtifactStatus.COMPLETE.value),
            ).fetchall()
        return [self._record_from_row(row) for row in rows]

    def search(
        self,
        *,
        query: str = "",
        file_format: str = "",
        conversation_id: str = "",
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[ArtifactRecord], int]:
        """Return a bounded private artifact catalogue page and its total match count."""
        filters = ["status = ?"]
        parameters: list[object] = [ArtifactStatus.COMPLETE.value]
        clean_query = str(query or "").strip()[:120]
        clean_format = str(file_format or "").strip().lower()[:16]
        clean_conversation = str(conversation_id or "").strip()[:256]
        if clean_query:
            filters.append(
                "(instr(lower(filename), lower(?)) > 0 OR instr(lower(format), lower(?)) > 0 "
                "OR instr(lower(conversation_id), lower(?)) > 0 OR instr(lower(turn_id), lower(?)) > 0)"
            )
            parameters.extend([clean_query] * 4)
        if clean_format:
            filters.append("format = ?")
            parameters.append(clean_format)
        if clean_conversation:
            filters.append("conversation_id = ?")
            parameters.append(clean_conversation)
        where_clause = " AND ".join(filters)
        page_limit = max(1, min(100, int(limit)))
        page_offset = max(0, min(100_000, int(offset)))
        with self._connect() as connection:
            count_row = connection.execute(
                f"SELECT COUNT(*) AS total FROM artifacts WHERE {where_clause}", parameters
            ).fetchone()
            rows = connection.execute(
                f"SELECT * FROM artifacts WHERE {where_clause} ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                [*parameters, page_limit, page_offset],
            ).fetchall()
        return [self._record_from_row(row) for row in rows], int(count_row["total"] if count_row else 0)

    def list_versions(self, artifact_id: str) -> list[ArtifactRecord]:
        """Return one artifact's complete ancestry and all revisions derived from it."""
        if not self._valid_id(artifact_id):
            return []
        with self._connect() as connection:
            current = connection.execute("SELECT id, parent_id FROM artifacts WHERE id = ?", (artifact_id,)).fetchone()
            if current is None:
                return []
            root_id = str(current["id"])
            while current["parent_id"]:
                parent_id = str(current["parent_id"])
                parent = connection.execute("SELECT id, parent_id FROM artifacts WHERE id = ?", (parent_id,)).fetchone()
                if parent is None:
                    break
                root_id = str(parent["id"])
                current = parent
            rows = connection.execute(
                """
                WITH RECURSIVE versions(id) AS (
                    SELECT id FROM artifacts WHERE id = ?
                    UNION
                    SELECT artifact.id FROM artifacts AS artifact
                    JOIN versions ON artifact.parent_id = versions.id
                )
                SELECT artifact.* FROM artifacts AS artifact
                JOIN versions ON versions.id = artifact.id
                WHERE artifact.status = ?
                ORDER BY artifact.version ASC, artifact.created_at ASC, artifact.id ASC
                """,
                (root_id, ArtifactStatus.COMPLETE.value),
            ).fetchall()
        return [self._record_from_row(row) for row in rows]

    def delete_temporary(self, path: Path) -> None:
        candidate = Path(path)
        try:
            if candidate.parent.resolve(strict=True) != self.staging_root.resolve(strict=True):
                raise ValueError("temporary artifact path is outside the staging directory")
            if not candidate.name.startswith("stage-") or not candidate.name.endswith(".tmp"):
                raise ValueError("temporary artifact path is not a staging file")
            candidate.unlink(missing_ok=True)
        except FileNotFoundError:
            return

    @classmethod
    def from_environment(cls) -> "ArtifactStore":
        root_value = os.environ.get("AOI_ARTIFACT_ROOT")
        if root_value:
            root = Path(root_value).expanduser()
        else:
            service_root = Path("/opt/aoi")
            if service_root.is_dir() and os.access(service_root, os.W_OK):
                root = service_root / "data" / "artifacts"
            else:
                root = Path.home() / ".local" / "share" / "aoi" / "artifacts"
        database_path = Path(os.environ.get("AOI_ARTIFACT_DB", str(root / "catalogue.sqlite3"))).expanduser()
        return cls(root, database_path)
