"""Second Brain & Kuliah Notes FTS5 indexer for AOI."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import subprocess
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from runtime_resources import ResourceAdmissionDenied, ResourceCoordinator, resource_admission

WIB = timezone(timedelta(hours=7))

_TEXT_EXTS = {
    ".md",
    ".markdown",
    ".txt",
    ".csv",
    ".json",
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".sql",
    ".yaml",
    ".yml",
}
_IGNORED_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "dist",
    ".next",
    ".pytest_cache",
}
_FORBIDDEN_ROOTS = ("/etc", "/proc", "/sys", "/dev", "/boot", "/root", "/usr", "/var/lib")
_TAG_RE = re.compile(r"(?:^|\s)#([A-Za-z][A-Za-z0-9_-]{1,30})")
_FM_TAGS_RE = re.compile(r"^tags\s*:\s*\[?([^\]\n]+)\]?", re.IGNORECASE | re.MULTILINE)


def _now_wib_str() -> str:
    return datetime.now(WIB).strftime("%Y-%m-%d %H:%M:%S WIB")


def _extract_pdf_text_basic(raw_bytes: bytes) -> str:
    """Extract readable text from PDF bytes using system pdftotext safely."""
    if not raw_bytes:
        return ""
    try:
        proc = subprocess.run(
            ["pdftotext", "-enc", "UTF-8", "-", "-"],
            input=raw_bytes,
            capture_output=True,
            timeout=8.0,
        )
        if proc.returncode == 0 and proc.stdout:
            return proc.stdout.decode("utf-8", errors="replace").strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def extract_pdf_text(
    raw_bytes: bytes,
    *,
    resource_coordinator: ResourceCoordinator | None = None,
) -> str:
    """Extract PDF text with automatic PyMuPDF + RapidOCR fallback on scanned pages."""
    if not raw_bytes:
        return ""
    with resource_admission(resource_coordinator, "ocr_pdf"):
        try:
            from ocr_engine import extract_pdf_with_ocr

            res = extract_pdf_with_ocr(raw_bytes, resource_coordinator=resource_coordinator)
            txt = str(res.get("text") or "").strip()
            if txt:
                return txt
        except ResourceAdmissionDenied:
            raise
        except Exception:
            pass
        return _extract_pdf_text_basic(raw_bytes)


def _extract_title_and_tags(
    fallback_title: str,
    content: str,
    folder_label: str,
    extra_tags: list[str] | None = None,
) -> tuple[str, list[str]]:
    title = fallback_title
    for line in content.splitlines()[:12]:
        stripped = line.strip()
        if stripped.startswith("# "):
            cand = stripped[2:].strip()
            if cand:
                title = cand[:120]
                break

    tags: list[str] = []
    seen: set[str] = set()
    for t in extra_tags or []:
        clean = str(t).strip().lstrip("#").lower()
        if clean and clean not in seen:
            seen.add(clean)
            tags.append(clean)

    fm = _FM_TAGS_RE.search(content[:1200])
    if fm:
        for part in re.split(r"[,\s]+", fm.group(1)):
            clean = part.strip().strip("'\"").lstrip("#").lower()
            if clean and clean not in seen and len(clean) <= 32:
                seen.add(clean)
                tags.append(clean)

    for match in _TAG_RE.finditer(content[:4000]):
        clean = match.group(1).lower()
        if clean not in seen:
            seen.add(clean)
            tags.append(clean)
        if len(tags) >= 10:
            break

    fl_clean = re.sub(r"[^a-z0-9_-]+", "-", folder_label.lower()).strip("-")
    if fl_clean and fl_clean not in seen:
        tags.append(fl_clean)

    return title[:120], tags[:12]


class SecondBrainStore:
    """SQLite + FTS5 local study notes, Obsidian markdown, and uploaded PDF store."""

    def __init__(
        self,
        workspace_dir: Path | str,
        auto_init: bool = True,
        resource_coordinator: ResourceCoordinator | None = None,
    ) -> None:
        self.workspace_dir = Path(workspace_dir)
        self.resource_coordinator = resource_coordinator
        self.db_path = self.workspace_dir / "memory" / "second_brain.db"
        self.uploads_dir = self.workspace_dir / "memory" / "brain_uploads"
        self._lock = threading.Lock()
        self._schema_ready = False
        if auto_init:
            self.ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=8.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def ensure_schema(self) -> None:
        if self._schema_ready and self.db_path.is_file():
            return
        with self._lock:
            if self._schema_ready and self.db_path.is_file():
                return
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS note_folders (
                        path TEXT PRIMARY KEY,
                        label TEXT NOT NULL,
                        enabled INTEGER NOT NULL DEFAULT 1,
                        last_synced TEXT
                    );
                    CREATE TABLE IF NOT EXISTS notes (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        note_key TEXT UNIQUE NOT NULL,
                        source_type TEXT NOT NULL DEFAULT 'markdown',
                        title TEXT NOT NULL,
                        folder_label TEXT NOT NULL DEFAULT 'workspace',
                        file_path TEXT NOT NULL DEFAULT '',
                        tags_json TEXT NOT NULL DEFAULT '[]',
                        excerpt TEXT NOT NULL DEFAULT '',
                        content TEXT NOT NULL DEFAULT '',
                        word_count INTEGER NOT NULL DEFAULT 0,
                        content_hash TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5(
                        title,
                        tags,
                        folder_label,
                        content
                    );
                    """
                )
                for rel, label in (
                    ("notes", "Workspace Notes"),
                    ("kuliah", "Kuliah UNDIRA"),
                    ("docs", "Docs"),
                ):
                    target = (self.workspace_dir / rel).resolve()
                    if target.is_dir():
                        conn.execute(
                            "INSERT OR IGNORE INTO note_folders (path, label, enabled) VALUES (?, ?, 1)",
                            (str(target), label),
                        )
                conn.commit()
                self._schema_ready = True
            finally:
                conn.close()

    @staticmethod
    def _is_safe_folder(folder: Path) -> bool:
        try:
            resolved = str(folder.resolve())
        except OSError:
            return False
        if resolved == "/":
            return False
        for bad in _FORBIDDEN_ROOTS:
            if resolved == bad or resolved.startswith(bad + "/"):
                return False
        return folder.is_dir()

    def add_folder(self, folder_path: str, label: str | None = None) -> dict[str, Any]:
        self.ensure_schema()
        raw = os.path.expanduser(folder_path.strip())
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = self.workspace_dir / candidate
        resolved = candidate.resolve()
        if not self._is_safe_folder(resolved):
            raise ValueError(f"Directory does not exist or is outside allowed local paths: {folder_path}")

        clean_label = (label or resolved.name or "Notes Folder").strip()[:60]
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT OR REPLACE INTO note_folders (path, label, enabled) VALUES (?, ?, 1)",
                    (str(resolved), clean_label),
                )
                conn.commit()
            finally:
                conn.close()
        sync_res = self.sync_folders()
        return {"ok": True, "path": str(resolved), "label": clean_label, **sync_res}

    def list_folders(self) -> list[dict[str, Any]]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT * FROM note_folders ORDER BY label ASC").fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def upsert_note(
        self,
        *,
        note_key: str,
        source_type: str,
        title: str,
        folder_label: str,
        file_path: str,
        content: str,
        extra_tags: list[str] | None = None,
    ) -> dict[str, Any]:
        self.ensure_schema()
        trimmed = content.strip()
        resolved_title, tags = _extract_title_and_tags(
            title or Path(file_path).stem or "Untitled Note",
            trimmed,
            folder_label,
            extra_tags=extra_tags,
        )
        excerpt = re.sub(r"\s+", " ", trimmed)[:320]
        words = len(trimmed.split()) if trimmed else 0
        c_hash = hashlib.sha256(f"{resolved_title}\n{trimmed}".encode("utf-8", errors="ignore")).hexdigest()[:24]
        now_str = _now_wib_str()

        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute(
                    "SELECT id, content_hash FROM notes WHERE note_key = ?",
                    (note_key,),
                ).fetchone()
                if existing and str(existing["content_hash"]) == c_hash:
                    row = conn.execute("SELECT * FROM notes WHERE id = ?", (existing["id"],)).fetchone()
                    return self._row_to_dict(row) if row else {}

                if existing:
                    nid = int(existing["id"])
                    conn.execute(
                        """
                        UPDATE notes
                        SET source_type = ?, title = ?, folder_label = ?, file_path = ?,
                            tags_json = ?, excerpt = ?, content = ?, word_count = ?,
                            content_hash = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            source_type,
                            resolved_title,
                            folder_label,
                            file_path,
                            json.dumps(tags, ensure_ascii=False),
                            excerpt,
                            trimmed[:500_000],
                            words,
                            c_hash,
                            now_str,
                            nid,
                        ),
                    )
                    conn.execute("DELETE FROM notes_fts WHERE rowid = ?", (nid,))
                else:
                    cur = conn.execute(
                        """
                        INSERT INTO notes
                        (note_key, source_type, title, folder_label, file_path, tags_json, excerpt, content, word_count, content_hash, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            note_key,
                            source_type,
                            resolved_title,
                            folder_label,
                            file_path,
                            json.dumps(tags, ensure_ascii=False),
                            excerpt,
                            trimmed[:500_000],
                            words,
                            c_hash,
                            now_str,
                        ),
                    )
                    nid = int(cur.lastrowid)

                conn.execute(
                    "INSERT INTO notes_fts (rowid, title, tags, folder_label, content) VALUES (?, ?, ?, ?, ?)",
                    (nid, resolved_title, " ".join(tags), folder_label, trimmed[:500_000]),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM notes WHERE id = ?", (nid,)).fetchone()
                return self._row_to_dict(row) if row else {}
            finally:
                conn.close()

    def ingest_uploaded_file(
        self,
        filename: str,
        raw_bytes: bytes,
        folder_label: str = "Uploads & Kuliah",
        extra_tags: list[str] | None = None,
    ) -> dict[str, Any]:
        self.ensure_schema()
        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(filename).name or "note.txt")[:120]
        ext = Path(safe_name).suffix.lower()
        is_pdf = ext == ".pdf" or raw_bytes[:5] == b"%PDF-"
        if is_pdf:
            text = extract_pdf_text(raw_bytes, resource_coordinator=self.resource_coordinator)
            if not text:
                raise ValueError(f"Could not extract readable text from PDF '{safe_name}'.")
            source_type = "pdf"
        else:
            text = raw_bytes.decode("utf-8", errors="replace").strip()
            if not text:
                raise ValueError(f"File '{safe_name}' is empty.")
            source_type = "markdown" if ext in {".md", ".markdown"} else "text"

        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        dest = (self.uploads_dir / safe_name).resolve()
        if not dest.is_relative_to(self.uploads_dir.resolve()):
            raise ValueError("Invalid filename")
        dest.write_bytes(raw_bytes)

        note_key = f"upload:{safe_name}"
        return self.upsert_note(
            note_key=note_key,
            source_type=source_type,
            title=Path(safe_name).stem,
            folder_label=folder_label,
            file_path=str(dest),
            content=text,
            extra_tags=extra_tags,
        )

    def sync_folders(self) -> dict[str, int]:
        self.ensure_schema()
        folders = [f for f in self.list_folders() if f.get("enabled")]
        scanned = 0
        indexed = 0
        now_str = _now_wib_str()

        for folder in folders:
            root = Path(str(folder["path"]))
            if not self._is_safe_folder(root):
                continue
            label = str(folder["label"] or root.name)
            files_collected = 0
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if d not in _IGNORED_DIRS and not d.startswith(".")]
                rel_parts = Path(dirpath).relative_to(root).parts
                if len(rel_parts) > 4:
                    dirnames[:] = []
                    continue
                for fname in sorted(filenames):
                    fpath = Path(dirpath) / fname
                    ext = fpath.suffix.lower()
                    if ext not in _TEXT_EXTS and ext != ".pdf":
                        continue
                    try:
                        size = fpath.stat().st_size
                    except OSError:
                        continue
                    if size == 0 or (ext != ".pdf" and size > 2_000_000) or (ext == ".pdf" and size > 25_000_000):
                        continue
                    scanned += 1
                    files_collected += 1
                    try:
                        if ext == ".pdf":
                            text = extract_pdf_text(
                                fpath.read_bytes(), resource_coordinator=self.resource_coordinator
                            )
                            stype = "pdf"
                        else:
                            text = fpath.read_text(encoding="utf-8", errors="replace")
                            stype = "markdown" if ext in {".md", ".markdown"} else "text"
                    except OSError:
                        continue
                    if len(text.strip()) < 10:
                        continue
                    key = f"file:{hashlib.sha1(str(fpath.resolve()).encode('utf-8')).hexdigest()[:18]}"
                    self.upsert_note(
                        note_key=key,
                        source_type=stype,
                        title=fpath.stem,
                        folder_label=label,
                        file_path=str(fpath.resolve()),
                        content=text,
                    )
                    indexed += 1

            with self._lock:
                conn = self._connect()
                try:
                    conn.execute("UPDATE note_folders SET last_synced = ? WHERE path = ?", (now_str, str(root)))
                    conn.commit()
                finally:
                    conn.close()

        return {"scanned": scanned, "indexed": indexed}

    def list_notes(self, query: str = "", limit: int | None = None) -> list[dict[str, Any]]:
        if not self.db_path.is_file():
            return []
        self.ensure_schema()
        tokens = re.findall(r"[A-Za-z0-9_]+", query)
        limit_sql = " LIMIT ?" if limit is not None else ""
        safe_limit = max(1, int(limit)) if limit is not None else None
        with self._lock:
            conn = self._connect()
            try:
                if tokens:
                    fts_q = " OR ".join(f'"{tok}"' for tok in tokens[:8])
                    try:
                        fts_params: list[Any] = [fts_q]
                        if safe_limit is not None:
                            fts_params.append(safe_limit)
                        rows = conn.execute(
                            f"""
                            SELECT n.* FROM notes n
                            JOIN notes_fts f ON f.rowid = n.id
                            WHERE notes_fts MATCH ?
                            ORDER BY bm25(notes_fts) ASC, n.id DESC{limit_sql}
                            """,
                            fts_params,
                        ).fetchall()
                        if rows:
                            return [self._row_to_dict(r) for r in rows]
                    except sqlite3.OperationalError:
                        pass
                    like_pat = f"%{tokens[0]}%"
                    like_params: list[Any] = [like_pat, like_pat, like_pat]
                    if safe_limit is not None:
                        like_params.append(safe_limit)
                    rows = conn.execute(
                        f"SELECT * FROM notes WHERE title LIKE ? OR content LIKE ? OR tags_json LIKE ? ORDER BY id DESC{limit_sql}",
                        like_params,
                    ).fetchall()
                    return [self._row_to_dict(r) for r in rows]

                all_params: list[Any] = [safe_limit] if safe_limit is not None else []
                rows = conn.execute(
                    f"SELECT * FROM notes ORDER BY id DESC{limit_sql}",
                    all_params,
                ).fetchall()
                return [self._row_to_dict(r) for r in rows]
            finally:
                conn.close()

    def count_notes(self) -> int:
        """Return an exact note count without materializing note contents."""
        if not self.db_path.is_file():
            return 0
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                return int(conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0])
            finally:
                conn.close()

    def list_notes_page(
        self,
        *,
        after_id: int = 0,
        limit: int = 100,
        query: str = "",
        include_content: bool = True,
    ) -> dict[str, Any]:
        """Read a bounded, cursor-based note page without materializing the collection."""
        if not self.db_path.is_file():
            return {"items": [], "limit": 0, "total": 0, "has_more": False, "next_cursor": None}
        self.ensure_schema()
        bounded_limit = max(1, min(int(limit), 100))
        tokens = re.findall(r"[A-Za-z0-9_]+", query)
        fts_query = " OR ".join(f'"{token}"' for token in tokens[:8])
        content_select = ", substr(n.content, 1, 4000) AS content" if include_content else ""
        with self._lock:
            conn = self._connect()
            try:
                if fts_query:
                    where = "n.id > ? AND notes_fts MATCH ?"
                    base_params: list[Any] = [max(0, int(after_id)), fts_query]
                    count_where = "notes_fts MATCH ?"
                    count_params: list[Any] = [fts_query]
                    from_clause = "notes n JOIN notes_fts ON notes_fts.rowid = n.id"
                else:
                    where = "n.id > ?"
                    base_params = [max(0, int(after_id))]
                    count_where = "1 = 1"
                    count_params = []
                    from_clause = "notes n"

                try:
                    total = int(
                        conn.execute(
                            f"SELECT COUNT(*) FROM {from_clause} WHERE {count_where}",
                            count_params,
                        ).fetchone()[0]
                    )
                    rows = conn.execute(
                        f"""
                        SELECT n.id, n.note_key, n.source_type, n.title, n.folder_label,
                               n.file_path, n.tags_json, substr(n.excerpt, 1, 2000) AS excerpt,
                               {"" if not content_select else "substr(n.content, 1, 4000) AS content,"}
                               n.word_count, n.updated_at
                        FROM {from_clause} WHERE {where} ORDER BY n.id ASC LIMIT ?
                        """,
                        [*base_params, bounded_limit + 1],
                    ).fetchall()
                except sqlite3.OperationalError:
                    like = f"%{tokens[0]}%" if tokens else "%"
                    where = "n.id > ? AND (n.title LIKE ? OR n.content LIKE ? OR n.tags_json LIKE ?)"
                    base_params = [max(0, int(after_id)), like, like, like]
                    count_where = "n.title LIKE ? OR n.content LIKE ? OR n.tags_json LIKE ?"
                    count_params = [like, like, like]
                    from_clause = "notes n"
                    total = int(
                        conn.execute(
                            f"SELECT COUNT(*) FROM {from_clause} WHERE {count_where}", count_params
                        ).fetchone()[0]
                    )
                    rows = conn.execute(
                        f"""
                        SELECT n.id, n.note_key, n.source_type, n.title, n.folder_label,
                               n.file_path, n.tags_json, substr(n.excerpt, 1, 2000) AS excerpt,
                               {"" if not content_select else "substr(n.content, 1, 4000) AS content,"}
                               n.word_count, n.updated_at
                        FROM {from_clause} WHERE {where} ORDER BY n.id ASC LIMIT ?
                        """,
                        [*base_params, bounded_limit + 1],
                    ).fetchall()

                has_more = len(rows) > bounded_limit
                items = [self._row_to_dict(row) for row in rows[:bounded_limit]]
                return {
                    "items": items,
                    "limit": bounded_limit,
                    "total": total,
                    "has_more": has_more,
                    "next_cursor": items[-1]["id"] if has_more and items else None,
                }
            finally:
                conn.close()

    def get_note(self, note_id: int) -> dict[str, Any] | None:
        if not self.db_path.is_file():
            return None
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM notes WHERE id = ?", (int(note_id),)).fetchone()
                return self._row_to_dict(row) if row else None
            finally:
                conn.close()

    def delete_note(self, note_id: int) -> bool:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))
                conn.execute("DELETE FROM notes_fts WHERE rowid = ?", (note_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def get_status(self) -> dict[str, Any]:
        self.ensure_schema()
        folders = self.list_folders()
        notes = self.list_notes(limit=None)
        return {
            "ok": True,
            "total_notes": len(notes),
            "folders": folders,
            "notes": notes,
        }

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        try:
            tags = json.loads(str(row["tags_json"] or "[]"))
        except json.JSONDecodeError:
            tags = []
        return {
            "id": int(row["id"]),
            "note_key": str(row["note_key"]),
            "source_type": str(row["source_type"]),
            "title": str(row["title"]),
            "folder_label": str(row["folder_label"]),
            "file_path": str(row["file_path"]),
            "tags": tags if isinstance(tags, list) else [],
            "excerpt": str(row["excerpt"]),
            "content": str(row["content"])[:4000] if "content" in row.keys() else "",
            "word_count": int(row["word_count"] or 0),
            "updated_at": str(row["updated_at"]),
        }
