"""AOI Hybrid Semantic Memory Engine (Qdrant + Multilingual ONNX Embeddings + Cross-Encoder Reranker).

Architecture designed for 2-vCPU / 1.4 GB free RAM VPS reliability:
- Qdrant via lightweight httpx REST API (no heavy grpcio/protobuf wheel overhead)
- Circuit breaker (3 failures -> 60s cooldown) with silent SQLite FTS5 fallback
- Multilingual FastEmbed ONNX (`intfloat/multilingual-e5-small`, 384-dim, Indo+English)
- Proper E5 passage/query prefixing + 256-entry LRU query embedding cache
- Sliding-window chunking with deterministic UUIDv5 point IDs (idempotent upserts & clean pruning)
- Reciprocal Rank Fusion (RRF, k=60) combining Qdrant semantic + SQLite FTS5 BM25 candidates
- Multilingual FlashRank ONNX cross-encoder reranker (`ms-marco-MultiBERT-L-12`) with latency guard
- Incremental hash-based sync ledger (`vector_sync.db`) so unchanged docs are never re-embedded
"""

from __future__ import annotations

import ctypes
import gc
import hashlib
import json
import os
import re
import selectors
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from collections import OrderedDict
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import httpx

WIB = timezone(timedelta(hours=7))
_POINT_NAMESPACE = uuid.UUID("7f3c9d10-8e42-4b61-9a14-2c8a0f3b1e90")

DEFAULT_QDRANT_URL = "http://127.0.0.1:6333"
DEFAULT_COLLECTION = "aoi_memory"
DEFAULT_EMBED_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
DEFAULT_RERANK_MODEL = "ms-marco-MultiBERT-L-12"
DEFAULT_VECTOR_SIZE = 384

_CHUNK_MAX_CHARS = 900
_CHUNK_OVERLAP = 150
_MAX_CHUNKS_PER_DOC = 12
_SYNC_UPSERT_BATCH_SIZE = 24


def _malloc_trim() -> None:
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except Exception:
        pass


class _SubprocessInferenceClient:
    """Bounded single-flight client for isolated vector_worker.py ONNX inference."""

    def __init__(self, cache_dir: Path) -> None:
        self.cache_dir = cache_dir
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._stdout_buffer = bytearray()
        self._worker_path = Path(__file__).resolve().parent / "vector_worker.py"

    def _ensure_proc(self) -> subprocess.Popen[str] | None:
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        if not self._worker_path.is_file():
            return None
        env = dict(os.environ)
        env["AOI_VECTOR_CACHE_DIR"] = str(self.cache_dir)
        env.setdefault("AOI_WORKER_IDLE_SEC", "60")
        self._proc = subprocess.Popen(
            [sys.executable, str(self._worker_path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
            env=env,
        )
        return self._proc

    def call(self, payload: dict[str, Any], timeout: float = 45.0) -> dict[str, Any] | None:
        deadline = time.monotonic() + max(0.0, float(timeout))
        lock_wait = max(0.0, deadline - time.monotonic())
        if not self._lock.acquire(timeout=lock_wait):
            return None
        try:
            request = (json.dumps(payload) + "\n").encode("utf-8")
            if time.monotonic() >= deadline:
                raise TimeoutError("Vector worker request preparation timed out")
            for attempt in range(2):
                proc = self._ensure_proc()
                if proc is None or proc.stdin is None or proc.stdout is None:
                    return None
                try:
                    self._write_with_timeout(proc, request, deadline)
                    line = self._readline_with_timeout(proc, deadline)
                    if not line:
                        self.terminate()
                        if time.monotonic() >= deadline:
                            return None
                        continue
                    data = json.loads(line)
                    if isinstance(data, dict) and data.get("ok"):
                        return data
                    return None
                except TimeoutError:
                    self.terminate()
                    return None
                except Exception:
                    self.terminate()
                    if attempt == 1 or time.monotonic() >= deadline:
                        return None
            return None
        except TimeoutError:
            self.terminate()
            return None
        except Exception:
            self.terminate()
            return None
        finally:
            self._lock.release()

    @staticmethod
    def _write_with_timeout(proc: subprocess.Popen[str], payload: bytes, deadline: float) -> None:
        if proc.stdin is None:
            raise BrokenPipeError("Vector worker stdin is unavailable")
        fd = proc.stdin.fileno()
        os.set_blocking(fd, False)
        offset = 0
        while offset < len(payload):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Vector worker request write timed out")
            try:
                offset += os.write(fd, payload[offset : offset + 64 * 1024])
            except BlockingIOError:
                with selectors.DefaultSelector() as selector:
                    selector.register(fd, selectors.EVENT_WRITE)
                    if not selector.select(remaining):
                        raise TimeoutError("Vector worker request write timed out")

    def _readline_with_timeout(self, proc: subprocess.Popen[str], deadline: float) -> str | None:
        if proc.stdout is None:
            return None
        while True:
            newline = self._stdout_buffer.find(b"\n")
            if newline >= 0:
                line = bytes(self._stdout_buffer[:newline])
                del self._stdout_buffer[: newline + 1]
                return line.decode("utf-8")

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Vector worker response timed out")
            with selectors.DefaultSelector() as selector:
                selector.register(proc.stdout.fileno(), selectors.EVENT_READ)
                if not selector.select(remaining):
                    raise TimeoutError("Vector worker response timed out")
            chunk = os.read(proc.stdout.fileno(), 4096)
            if not chunk:
                if not self._stdout_buffer:
                    return None
                line = bytes(self._stdout_buffer)
                self._stdout_buffer.clear()
                return line.decode("utf-8")
            self._stdout_buffer.extend(chunk)

    def is_alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def terminate(self) -> None:
        proc = self._proc
        self._proc = None
        self._stdout_buffer.clear()
        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.terminate()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            except Exception:
                try:
                    if proc.poll() is None:
                        proc.kill()
                    proc.wait()
                except Exception:
                    pass
            finally:
                for stream in (proc.stdin, proc.stdout):
                    if stream is not None:
                        try:
                            stream.close()
                        except Exception:
                            pass


def _now_wib_str() -> str:
    return datetime.now(WIB).strftime("%Y-%m-%d %H:%M:%S WIB")


def _point_uuid(doc_key: str, chunk_idx: int = 0) -> str:
    return str(uuid.uuid5(_POINT_NAMESPACE, f"{doc_key}#chunk:{chunk_idx}"))


def _content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()[:24]


def chunk_text(text: str, max_chars: int = _CHUNK_MAX_CHARS, overlap: int = _CHUNK_OVERLAP) -> list[str]:
    """Split long text into overlapping chunks along paragraph/sentence boundaries."""
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned:
        return []
    if len(cleaned) <= max_chars:
        return [cleaned]

    chunks: list[str] = []
    start = 0
    n = len(cleaned)
    while start < n and len(chunks) < _MAX_CHUNKS_PER_DOC:
        end = min(n, start + max_chars)
        if end < n:
            # Prefer breaking on sentence/word boundary near the end
            cut = cleaned.rfind(". ", start + int(max_chars * 0.6), end)
            if cut == -1:
                cut = cleaned.rfind(" ", start + int(max_chars * 0.7), end)
            if cut != -1 and cut > start + 80:
                end = cut + 1
        piece = cleaned[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= n:
            break
        start = max(end - overlap, start + 1)
    return chunks


def reciprocal_rank_fusion(
    semantic_hits: list[dict[str, Any]],
    fts_hits: list[dict[str, Any]],
    *,
    k: int = 60,
    semantic_weight: float = 1.0,
    fts_weight: float = 1.0,
) -> list[dict[str, Any]]:
    """Fuse semantic (Qdrant) and lexical (SQLite FTS5) ranked lists via RRF."""
    by_key: dict[str, dict[str, Any]] = {}
    scores: dict[str, float] = {}

    for rank, item in enumerate(semantic_hits, start=1):
        dkey = str(item.get("doc_key") or "")
        if not dkey:
            continue
        scores[dkey] = scores.get(dkey, 0.0) + semantic_weight / (k + rank)
        if dkey not in by_key:
            by_key[dkey] = {**item, "sources": ["qdrant"]}
        else:
            if "qdrant" not in by_key[dkey]["sources"]:
                by_key[dkey]["sources"].append("qdrant")
            if float(item.get("semantic_score") or 0.0) > float(by_key[dkey].get("semantic_score") or 0.0):
                by_key[dkey]["semantic_score"] = item.get("semantic_score")

    for rank, item in enumerate(fts_hits, start=1):
        dkey = str(item.get("doc_key") or "")
        if not dkey:
            continue
        scores[dkey] = scores.get(dkey, 0.0) + fts_weight / (k + rank)
        if dkey not in by_key:
            by_key[dkey] = {**item, "sources": ["fts5"]}
        else:
            if "fts5" not in by_key[dkey]["sources"]:
                by_key[dkey]["sources"].append("fts5")
            # Preserve richer metadata from FTS5 if present
            if item.get("meta") and not by_key[dkey].get("meta"):
                by_key[dkey]["meta"] = item["meta"]

    fused: list[dict[str, Any]] = []
    for dkey, item in by_key.items():
        # Small boost when both semantic & lexical agree + slight priority for active deadlines/verified items
        both_bonus = 0.004 if len(item.get("sources") or []) >= 2 else 0.0
        kind = str(item.get("kind") or "")
        meta = item.get("meta") if isinstance(item.get("meta"), dict) else {}
        priority_bonus = 0.002 if (kind == "personal_fact" and meta.get("category") in {"deadline", "goal", "preference"}) else 0.0
        rrf_score = round(scores[dkey] + both_bonus + priority_bonus, 6)
        fused.append({**item, "rrf_score": rrf_score})

    fused.sort(key=lambda x: x["rrf_score"], reverse=True)
    return fused


class VectorRecallEngine:
    """Qdrant + Multilingual ONNX Embedder + Cross-Encoder Reranker with FTS5 fallback."""

    def __init__(
        self,
        workspace_dir: Path | str,
        *,
        qdrant_url: str | None = None,
        collection: str | None = None,
        embed_model: str | None = None,
        rerank_model: str | None = None,
        embed_fn: Callable[[list[str], bool], list[list[float]]] | None = None,
        rerank_fn: Callable[[str, list[dict[str, Any]]], list[dict[str, Any]]] | None = None,
        resource_coordinator: Any | None = None,
        auto_init: bool = False,
    ) -> None:
        self.workspace_dir = Path(workspace_dir)
        self.qdrant_url = (qdrant_url or os.getenv("AOI_QDRANT_URL", DEFAULT_QDRANT_URL)).rstrip("/")
        self.collection = collection or os.getenv("AOI_QDRANT_COLLECTION", DEFAULT_COLLECTION)
        self.embed_model_name = embed_model or os.getenv("AOI_EMBED_MODEL", DEFAULT_EMBED_MODEL)
        self.rerank_model_name = rerank_model or os.getenv("AOI_RERANK_MODEL", DEFAULT_RERANK_MODEL)
        self.enabled = os.getenv("AOI_VECTOR_ENABLED", "1").strip().lower() not in {"0", "false", "no", "off"}

        # Writable ONNX cache inside OpenClaw workspace (compatible with systemd ProtectSystem=strict)
        self.cache_dir = Path(
            os.getenv("AOI_ONNX_CACHE_DIR", str(self.workspace_dir / "cache" / "onnx"))
        )
        self.sync_db_path = self.workspace_dir / "memory" / "vector_sync.db"

        self._custom_embed_fn = embed_fn
        self._custom_rerank_fn = rerank_fn
        self.resource_coordinator = resource_coordinator
        self._embedder: Any = None
        self._embedder_error: str | None = None
        self._reranker: Any = None
        self._reranker_error: str | None = None
        self._collection_ready = False

        self._lock = threading.Lock()
        self._model_lock = threading.Lock()
        self._idle_release_lock = threading.Lock()
        self._idle_release_timer: threading.Timer | None = None
        self._last_model_use = time.monotonic()
        self._schema_ready = False
        self._use_subprocess = (
            os.getenv("AOI_VECTOR_SUBPROCESS", "1").strip().lower() not in {"0", "false", "no"}
            and not os.getenv("PYTEST_CURRENT_TEST")
            and embed_fn is None
            and rerank_fn is None
        )
        self._worker_client = _SubprocessInferenceClient(self.cache_dir)

        # Circuit breaker for Qdrant HTTP
        self._consecutive_failures = 0
        self._circuit_open_until = 0.0
        self._last_error: str | None = None

        # 256-entry LRU cache for query embeddings
        self._query_cache: OrderedDict[str, list[float]] = OrderedDict()
        self._cache_hits = 0
        self._cache_misses = 0

        self._client = httpx.Client(
            base_url=self.qdrant_url,
            timeout=httpx.Timeout(4.0, connect=1.0),
        )
        if auto_init:
            self.ensure_sync_schema()

    def close(self) -> None:
        with self._idle_release_lock:
            if self._idle_release_timer is not None:
                self._idle_release_timer.cancel()
                self._idle_release_timer = None
        self.release_models()
        try:
            self._client.close()
        except Exception:
            pass

    # ── Sync Ledger SQLite ────────────────────────────────────────────────────

    def _connect_sync(self) -> sqlite3.Connection:
        self.sync_db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.sync_db_path, timeout=8.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def ensure_sync_schema(self) -> None:
        if self._schema_ready and self.sync_db_path.is_file():
            return
        with self._lock:
            if self._schema_ready and self.sync_db_path.is_file():
                return
            conn = self._connect_sync()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS vector_sync_state (
                        doc_key TEXT PRIMARY KEY,
                        kind TEXT NOT NULL,
                        content_hash TEXT NOT NULL,
                        chunk_count INTEGER NOT NULL DEFAULT 1,
                        updated_at TEXT NOT NULL
                    );
                    """
                )
                conn.commit()
                self._schema_ready = True
            finally:
                conn.close()

    # ── Circuit Breaker & Qdrant HTTP Helpers ─────────────────────────────────

    def _circuit_is_open(self) -> bool:
        return time.monotonic() < self._circuit_open_until

    def _record_qdrant_ok(self) -> None:
        self._consecutive_failures = 0
        self._circuit_open_until = 0.0
        self._last_error = None

    def _record_qdrant_failure(self, err: str) -> None:
        self._consecutive_failures += 1
        self._last_error = err[:200]
        if self._consecutive_failures >= 3:
            self._circuit_open_until = time.monotonic() + 60.0

    def is_qdrant_healthy(self, *, bypass_circuit: bool = False) -> bool:
        if not self.enabled:
            return False
        if not bypass_circuit and self._circuit_is_open():
            return False
        try:
            resp = self._client.get("/healthz", timeout=1.5)
            if resp.status_code == 200:
                self._record_qdrant_ok()
                return True
            self._record_qdrant_failure(f"HTTP {resp.status_code}")
            return False
        except Exception as exc:
            self._record_qdrant_failure(str(exc))
            return False

    def ensure_collection(self, vector_size: int = DEFAULT_VECTOR_SIZE) -> bool:
        if self._collection_ready and not self._circuit_is_open():
            return True
        if not self.enabled or self._circuit_is_open():
            return False
        try:
            r = self._client.get(f"/collections/{self.collection}", timeout=2.0)
            if r.status_code == 200:
                self._collection_ready = True
                self._record_qdrant_ok()
                return True
            create_payload = {
                "vectors": {
                    "size": vector_size,
                    "distance": "Cosine",
                },
                "optimizers_config": {
                    "default_segment_number": 2,
                },
            }
            cr = self._client.put(f"/collections/{self.collection}", json=create_payload, timeout=4.0)
            if cr.status_code in (200, 201):
                # Create payload index on `kind` and `doc_key` for fast filtered retrieval & deletes
                for field in ("kind", "doc_key"):
                    try:
                        self._client.put(
                            f"/collections/{self.collection}/index",
                            json={"field_name": field, "field_schema": "keyword"},
                            timeout=2.5,
                        )
                    except Exception:
                        pass
                self._collection_ready = True
                self._record_qdrant_ok()
                return True
            self._record_qdrant_failure(f"Create collection HTTP {cr.status_code}: {cr.text[:120]}")
            return False
        except Exception as exc:
            self._record_qdrant_failure(str(exc))
            return False

    # ── Lazy ONNX Embedder & Reranker with Cgroup Memory Guard ────────────────

    def _is_memory_tight(self) -> bool:
        if self.resource_coordinator is not None:
            try:
                return bool(self.resource_coordinator.memory_tight())
            except Exception:
                return True
        try:
            meminfo = Path("/proc/meminfo")
            if meminfo.is_file():
                for line in meminfo.read_text(encoding="utf-8").splitlines():
                    if line.startswith("MemAvailable:"):
                        avail_mb = int(line.split()[1]) / 1024.0
                        if avail_mb < 420.0:
                            return True
                        break
            cg_cur = Path("/sys/fs/cgroup/memory.current")
            cg_max = Path("/sys/fs/cgroup/memory.max")
            if cg_cur.is_file() and cg_max.is_file():
                cur = int(cg_cur.read_text().strip())
                raw_max = cg_max.read_text().strip()
                if raw_max.isdigit():
                    lim = int(raw_max)
                    if lim > 0 and (cur / lim) >= 0.78:
                        return True
        except Exception:
            pass
        return False

    @contextmanager
    def _resource_admission(self, workload: str):
        coordinator = self.resource_coordinator
        if coordinator is None or coordinator.has_current_lease():
            yield True, {}
            return
        lease, decision = coordinator.try_acquire_with_decision(workload)
        if lease is None:
            yield False, decision
            return
        with lease:
            yield True, decision

    def _resource_denied(self, workload: str, decision: dict[str, Any] | None = None) -> dict[str, Any]:
        decision = decision or {}
        return {
            "ok": False,
            "error": "resource_admission_denied",
            "resource_denied": True,
            "workload": workload,
            "reason": decision.get("reason"),
            "cgroup_observed": decision.get("cgroup_observed", False),
            "fallback": "fts5",
        }

    def release_models(self, *, reranker_only: bool = False) -> None:
        """Unload idle ONNX models / terminate isolated worker so OS reclaims native heap."""
        if not reranker_only:
            self._worker_client.terminate()
        with self._model_lock:
            self._reranker = None
            if not reranker_only:
                self._embedder = None
        gc.collect()
        _malloc_trim()

    @staticmethod
    def _decode_background_refresh_seconds() -> float:
        """How long ONNX models may stay resident after the last recall."""
        try:
            value = float(os.getenv("AOI_VECTOR_IDLE_RELEASE_SECONDS", "300"))
        except ValueError:
            return 300.0
        return value if value > 0 else 300.0

    def mark_model_activity(self) -> None:
        """Cancel a pending idle release because a recall is about to use the models."""
        with self._idle_release_lock:
            if self._idle_release_timer is not None:
                self._idle_release_timer.cancel()
                self._idle_release_timer = None

    def release_models_after_idle(self, delay_seconds: float | None = None) -> None:
        """Drop heavyweight models once no query has needed them for a while.

        Chat recall loads the embedding and reranking ONNX models inside the service
        process and they never unload, which pins ~450 MB indefinitely against a 960 MB
        cgroup. Releasing on idle keeps recall fast during active conversation while
        returning the native heap between sessions. A subsequent recall simply reloads.
        """
        delay = self._decode_background_refresh_seconds() if delay_seconds is None else delay_seconds
        with self._model_lock:
            if self._embedder is None and self._reranker is None:
                return
        idle_since = time.monotonic()

        def _timer() -> None:
            # Compare against the moment the release was scheduled, not "now", otherwise
            # the check can never be satisfied and the models stay resident forever.
            if time.monotonic() - idle_since < delay:
                return
            self.release_models()

        handle = threading.Timer(delay, _timer)
        handle.daemon = True
        with self._idle_release_lock:
            if self._idle_release_timer is not None:
                self._idle_release_timer.cancel()
            self._idle_release_timer = handle
        handle.start()

    def _get_embedder(self) -> Any:
        if self._embedder is not None:
            return self._embedder
        if self._embedder_error is not None:
            return None
        with self._model_lock:
            if self._embedder is not None:
                return self._embedder
            if self._embedder_error is not None:
                return None
            try:
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                from fastembed import TextEmbedding

                self._embedder = TextEmbedding(
                    model_name=self.embed_model_name,
                    cache_dir=str(self.cache_dir / "fastembed"),
                    threads=2,
                )
                return self._embedder
            except Exception as exc:
                self._embedder_error = str(exc)[:200]
                return None

    def _get_reranker(self) -> Any:
        if self._reranker is not None:
            return self._reranker
        if self._reranker_error is not None or self._is_memory_tight():
            return None
        with self._model_lock:
            if self._reranker is not None:
                return self._reranker
            if self._reranker_error is not None:
                return None
            try:
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                from flashrank import Ranker

                self._reranker = Ranker(
                    model_name=self.rerank_model_name,
                    cache_dir=str(self.cache_dir / "flashrank"),
                )
                return self._reranker
            except Exception as exc:
                self._reranker_error = str(exc)[:200]
                return None

    def embed_texts(self, texts: list[str], *, is_query: bool = False) -> list[list[float]] | None:
        if not texts:
            return []
        if self._custom_embed_fn is not None:
            return self._custom_embed_fn(texts, is_query)

        # Single-query LRU cache
        if is_query and len(texts) == 1:
            qkey = texts[0].strip().lower()
            with self._lock:
                cached = self._query_cache.get(qkey)
                if cached is not None:
                    self._query_cache.move_to_end(qkey)
                    self._cache_hits += 1
                    return [cached]
                self._cache_misses += 1

        if self._use_subprocess:
            res = self._worker_client.call(
                {"op": "embed", "texts": texts, "is_query": is_query, "embed_model": self.embed_model_name}
            )
            if res and isinstance(res.get("vectors"), list):
                vectors = res["vectors"]
                if is_query and len(texts) == 1 and vectors:
                    qkey = texts[0].strip().lower()
                    with self._lock:
                        self._query_cache[qkey] = vectors[0]
                        if len(self._query_cache) > 256:
                            self._query_cache.popitem(last=False)
                return vectors

        embedder = self._get_embedder()
        if embedder is None:
            return None

        # Multilingual E5 models require explicit query/passage prefixes for best recall
        is_e5 = "e5" in self.embed_model_name.lower()
        prefixed = [
            (f"query: {t}" if is_query else f"passage: {t}") if is_e5 else t
            for t in texts
        ]
        try:
            vectors = [vec.tolist() if hasattr(vec, "tolist") else list(vec) for vec in embedder.embed(prefixed)]
            if is_query and len(texts) == 1 and vectors:
                qkey = texts[0].strip().lower()
                with self._lock:
                    self._query_cache[qkey] = vectors[0]
                    if len(self._query_cache) > 256:
                        self._query_cache.popitem(last=False)
            return vectors
        except Exception as exc:
            self._embedder_error = str(exc)[:200]
            return None

    def rerank_candidates(
        self,
        query: str,
        candidates: list[dict[str, Any]],
        *,
        top_k: int = 5,
        budget_sec: float = 1.5,
    ) -> tuple[list[dict[str, Any]], bool]:
        """Cross-encoder rerank fused candidates with a strict latency guard."""
        if not candidates:
            return [], False
        if len(candidates) <= 1:
            return candidates[:top_k], False

        if self._custom_rerank_fn is not None:
            try:
                ranked = self._custom_rerank_fn(query, candidates)
                return ranked[:top_k], True
            except Exception:
                return candidates[:top_k], False

        if self._use_subprocess:
            passages = [
                {
                    "id": idx,
                    "text": f"{c.get('title') or ''}. {c.get('text') or ''}".strip()[:700],
                }
                for idx, c in enumerate(candidates[:15])
            ]
            res = self._worker_client.call(
                {
                    "op": "rerank",
                    "query": query[:300],
                    "passages": passages,
                    "rerank_model": self.rerank_model_name,
                },
                timeout=max(5.0, budget_sec + 4.0),
            )
            if res and isinstance(res.get("results"), list):
                reranked = []
                seen_idx: set[int] = set()
                for r in res["results"]:
                    idx = int(r["id"])
                    if 0 <= idx < len(candidates) and idx not in seen_idx:
                        seen_idx.add(idx)
                        reranked.append(
                            {
                                **candidates[idx],
                                "rerank_score": round(float(r.get("score") or 0.0), 4),
                            }
                        )
                return reranked[:top_k], True

        ranker = self._get_reranker()
        if ranker is None:
            return candidates[:top_k], False

        t0 = time.monotonic()
        try:
            from flashrank import RerankRequest

            passages = [
                {
                    "id": idx,
                    "text": f"{c.get('title') or ''}. {c.get('text') or ''}".strip()[:700],
                }
                for idx, c in enumerate(candidates[:15])
            ]
            results = ranker.rerank(RerankRequest(query=query[:300], passages=passages))
            if (time.monotonic() - t0) > budget_sec and not results:
                return candidates[:top_k], False

            reranked: list[dict[str, Any]] = []
            seen_idx: set[int] = set()
            for r in results:
                idx = int(r["id"])
                if 0 <= idx < len(candidates) and idx not in seen_idx:
                    seen_idx.add(idx)
                    reranked.append(
                        {
                            **candidates[idx],
                            "rerank_score": round(float(r.get("score") or 0.0), 4),
                        }
                    )
            return reranked[:top_k], True
        except Exception as exc:
            self._reranker_error = str(exc)[:200]
            return candidates[:top_k], False

    # ── Document Upsert / Delete / Semantic Search ────────────────────────────

    def upsert_document(
        self,
        *,
        doc_key: str,
        kind: str,
        title: str,
        text: str,
        meta: dict[str, Any] | None = None,
        force: bool = False,
    ) -> bool:
        with self._resource_admission("vector_embedding") as (admitted, _decision):
            if not admitted:
                return False
            changed = self._upsert_document_admitted(
                doc_key=doc_key,
                kind=kind,
                title=title,
                text=text,
                meta=meta,
                force=force,
            )
            full_body = f"{title.strip()}\n{text.strip()}".strip()
            if not changed and self.enabled and len(full_body) >= 8:
                expected_hash = _content_hash(full_body)
                self.ensure_sync_schema()
                with self._lock:
                    conn = self._connect_sync()
                    try:
                        row = conn.execute(
                            "SELECT content_hash FROM vector_sync_state WHERE doc_key=?",
                            (doc_key,),
                        ).fetchone()
                        if not row or str(row["content_hash"]) != expected_hash:
                            conn.execute(
                                "INSERT INTO vector_sync_state(doc_key, kind, content_hash, chunk_count, updated_at) VALUES (?, ?, ?, 0, ?) "
                                "ON CONFLICT(doc_key) DO UPDATE SET kind=excluded.kind, content_hash=excluded.content_hash, updated_at=excluded.updated_at",
                                (doc_key, kind, f"__pending_upsert__:{expected_hash}", _now_wib_str()),
                            )
                            conn.commit()
                    finally:
                        conn.close()
            return changed

    def _upsert_document_admitted(
        self,
        *,
        doc_key: str,
        kind: str,
        title: str,
        text: str,
        meta: dict[str, Any] | None = None,
        force: bool = False,
    ) -> bool:
        """Chunk, embed, and upsert one logical document into Qdrant (skips if hash unchanged)."""
        if not self.enabled or self._circuit_is_open():
            return False
        full_body = f"{title.strip()}\n{text.strip()}".strip()
        if len(full_body) < 8:
            return False

        chash = _content_hash(full_body)
        self.ensure_sync_schema()
        if not force:
            with self._lock:
                conn = self._connect_sync()
                try:
                    row = conn.execute(
                        "SELECT content_hash FROM vector_sync_state WHERE doc_key = ?",
                        (doc_key,),
                    ).fetchone()
                    if row and str(row["content_hash"]) == chash:
                        return False
                finally:
                    conn.close()

        chunks = chunk_text(full_body)
        if not chunks:
            return False

        vectors = self.embed_texts(chunks, is_query=False)
        if not vectors or len(vectors) != len(chunks):
            return False

        if not self.ensure_collection(vector_size=len(vectors[0])):
            return False

        # Replace the complete logical document as one recoverable operation.
        # If removing old chunks fails, leave the prior payload intact and let
        # sync_all retry instead of mixing stale and new chunks.
        if not self._delete_qdrant_points_for_doc(doc_key):
            return False

        now_str = _now_wib_str()
        points = [
            {
                "id": _point_uuid(doc_key, idx),
                "vector": vec,
                "payload": {
                    "doc_key": doc_key,
                    "kind": kind,
                    "title": title[:180],
                    "text": chunk,
                    "chunk_idx": idx,
                    "meta": meta or {},
                    "updated_at": now_str,
                },
            }
            for idx, (chunk, vec) in enumerate(zip(chunks, vectors))
        ]
        try:
            resp = self._client.put(
                f"/collections/{self.collection}/points?wait=false",
                json={"points": points},
                timeout=4.0,
            )
            if resp.status_code not in (200, 201):
                self._record_qdrant_failure(f"Upsert HTTP {resp.status_code}")
                return False
            self._record_qdrant_ok()
        except Exception as exc:
            self._record_qdrant_failure(str(exc))
            return False

        with self._lock:
            conn = self._connect_sync()
            try:
                conn.execute(
                    """
                    INSERT INTO vector_sync_state (doc_key, kind, content_hash, chunk_count, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(doc_key) DO UPDATE SET
                        kind = excluded.kind,
                        content_hash = excluded.content_hash,
                        chunk_count = excluded.chunk_count,
                        updated_at = excluded.updated_at
                    """,
                    (doc_key, kind, chash, len(chunks), now_str),
                )
                conn.commit()
            finally:
                conn.close()
        return True

    def _delete_qdrant_points_for_doc(self, doc_key: str) -> bool:
        if not self.enabled or self._circuit_is_open() or not self._collection_ready:
            return False
        try:
            resp = self._client.post(
                f"/collections/{self.collection}/points/delete?wait=false",
                json={"filter": {"must": [{"key": "doc_key", "match": {"value": doc_key}}]}},
                timeout=2.5,
            )
            if resp.status_code not in (200, 201):
                self._record_qdrant_failure(f"Delete HTTP {resp.status_code}")
                return False
            self._record_qdrant_ok()
            return True
        except Exception as exc:
            self._record_qdrant_failure(str(exc))
            return False

    def delete_document(self, doc_key: str) -> bool:
        deleted = self._delete_qdrant_points_for_doc(doc_key)
        if self.sync_db_path.is_file():
            self.ensure_sync_schema()
            with self._lock:
                conn = self._connect_sync()
                try:
                    if deleted:
                        conn.execute("DELETE FROM vector_sync_state WHERE doc_key = ?", (doc_key,))
                    else:
                        row = conn.execute("SELECT kind FROM vector_sync_state WHERE doc_key = ?", (doc_key,)).fetchone()
                        kind = str(row["kind"]) if row else ("personal_fact" if doc_key.startswith("personal_fact:") else "unknown")
                        conn.execute(
                            "INSERT INTO vector_sync_state(doc_key, kind, content_hash, chunk_count, updated_at) VALUES (?, ?, '__pending_delete__', 0, ?) "
                            "ON CONFLICT(doc_key) DO UPDATE SET content_hash='__pending_delete__', updated_at=excluded.updated_at",
                            (doc_key, kind, _now_wib_str()),
                        )
                    conn.commit()
                finally:
                    conn.close()
        return deleted

    def semantic_search(
        self,
        query: str,
        *,
        kinds: list[str] | None = None,
        limit: int = 15,
        score_threshold: float = 0.25,
    ) -> list[dict[str, Any]]:
        if not self.enabled or self._circuit_is_open():
            return []
        clean_q = (query or "").strip()
        if len(clean_q) < 3:
            return []
        if not self.ensure_collection():
            return []

        vecs = self.embed_texts([clean_q], is_query=True)
        if not vecs:
            return []

        body: dict[str, Any] = {
            "vector": vecs[0],
            "limit": max(limit, 12),
            "with_payload": True,
            "score_threshold": score_threshold,
        }
        if kinds:
            if len(kinds) == 1:
                body["filter"] = {"must": [{"key": "kind", "match": {"value": kinds[0]}}]}
            else:
                body["filter"] = {"must": [{"key": "kind", "match": {"any": kinds}}]}

        try:
            resp = self._client.post(
                f"/collections/{self.collection}/points/search",
                json=body,
                timeout=3.0,
            )
            if resp.status_code != 200:
                self._record_qdrant_failure(f"Search HTTP {resp.status_code}")
                return []
            self._record_qdrant_ok()
            raw_hits = resp.json().get("result") or []
        except Exception as exc:
            self._record_qdrant_failure(str(exc))
            return []

        # Deduplicate multi-chunk hits by doc_key (keep best scoring chunk per logical doc)
        dedup: dict[str, dict[str, Any]] = {}
        for hit in raw_hits:
            payload = hit.get("payload") or {}
            dkey = str(payload.get("doc_key") or "")
            if not dkey:
                continue
            sc = round(float(hit.get("score") or 0.0), 4)
            if dkey not in dedup or sc > dedup[dkey]["semantic_score"]:
                dedup[dkey] = {
                    "doc_key": dkey,
                    "kind": str(payload.get("kind") or "unknown"),
                    "title": str(payload.get("title") or ""),
                    "text": str(payload.get("text") or ""),
                    "meta": payload.get("meta") if isinstance(payload.get("meta"), dict) else {},
                    "semantic_score": sc,
                }
        ranked = sorted(dedup.values(), key=lambda x: x["semantic_score"], reverse=True)
        return ranked[:limit]

    def hybrid_search(
        self,
        query: str,
        *,
        kinds: list[str] | None = None,
        fts_candidates: list[dict[str, Any]] | None = None,
        top_k: int = 5,
        use_reranker: bool = True,
    ) -> tuple[list[dict[str, Any]], str]:
        # A recall in progress must never race a scheduled idle release.
        self.mark_model_activity()
        with self._resource_admission("vector_search") as (admitted, _decision):
            if not admitted:
                fts_hits = reciprocal_rank_fusion([], fts_candidates or [])[:top_k]
                return fts_hits, "fts5_admission_denied" if fts_hits else "empty_admission_denied"
            try:
                return self._hybrid_search_admitted(
                    query,
                    kinds=kinds,
                    fts_candidates=fts_candidates,
                    top_k=top_k,
                    use_reranker=use_reranker,
                )
            finally:
                # Models stay warm during active use but are not pinned forever.
                self.release_models_after_idle()

    def _hybrid_search_admitted(
        self,
        query: str,
        *,
        kinds: list[str] | None = None,
        fts_candidates: list[dict[str, Any]] | None = None,
        top_k: int = 5,
        use_reranker: bool = True,
    ) -> tuple[list[dict[str, Any]], str]:
        """Full Hybrid Retrieval: Qdrant Semantic + SQLite FTS5 -> RRF -> Cross-Encoder Rerank."""
        fts_list = fts_candidates or []
        sem_list = self.semantic_search(query, kinds=kinds, limit=max(16, top_k * 3))

        if not sem_list and not fts_list:
            return [], "empty"

        fused = reciprocal_rank_fusion(sem_list, fts_list)
        reranked = False
        if use_reranker and len(fused) > 1:
            final_hits, reranked = self.rerank_candidates(query, fused, top_k=top_k)
        else:
            final_hits = fused[:top_k]

        if sem_list and reranked:
            mode = "hybrid_qdrant_reranked"
        elif sem_list:
            mode = "hybrid_qdrant_rrf"
        elif reranked:
            mode = "fts5_reranked"
        else:
            mode = "fts5_fallback"
        return final_hits, mode

    # ── Incremental Multi-Store Sync ──────────────────────────────────────────

    def sync_all(
        self,
        *,
        learning_engine: Any | None = None,
        second_brain: Any | None = None,
        intel_engine: Any | None = None,
        store: Any | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        with self._resource_admission("vector_sync") as (admitted, decision):
            if not admitted:
                return self._resource_denied("vector_sync", decision)
            return self._sync_all_admitted(
                learning_engine=learning_engine,
                second_brain=second_brain,
                intel_engine=intel_engine,
                store=store,
                force=force,
            )

    def _sync_all_admitted(
        self,
        *,
        learning_engine: Any | None = None,
        second_brain: Any | None = None,
        intel_engine: Any | None = None,
        store: Any | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Incrementally sync stores; prune only after a complete authoritative scan."""
        t0 = time.monotonic()
        if not self.enabled:
            return {"ok": False, "error": "Vector engine disabled via AOI_VECTOR_ENABLED=0"}
        if not self.is_qdrant_healthy(bypass_circuit=True):
            return {
                "ok": False,
                "error": f"Qdrant unreachable at {self.qdrant_url} ({self._last_error or 'offline'})",
                "fallback": "fts5",
            }

        self.ensure_sync_schema()
        pending_docs: list[dict[str, Any]] = []
        active_keys: set[str] = set()
        scanned_docs = 0
        upserted = 0
        skipped = 0
        complete_kinds: set[str] = set()
        incomplete_sources: set[str] = set()

        def flush_docs() -> None:
            nonlocal upserted, skipped
            batch = pending_docs[:]
            pending_docs.clear()
            for doc in batch:
                changed = self.upsert_document(
                    doc_key=doc["doc_key"],
                    kind=doc["kind"],
                    title=doc["title"],
                    text=doc["text"],
                    meta=doc["meta"],
                    force=force,
                )
                if changed:
                    upserted += 1
                else:
                    skipped += 1
                    if self._document_index_pending(str(doc["doc_key"])):
                        incomplete_sources.add(str(doc["kind"]))

        def queue_doc(doc: dict[str, Any]) -> None:
            nonlocal scanned_docs
            active_keys.add(str(doc["doc_key"]))
            pending_docs.append(doc)
            scanned_docs += 1
            if len(pending_docs) >= _SYNC_UPSERT_BATCH_SIZE:
                flush_docs()

        def iter_id_pages(source: Any, *, page_method: str, legacy_method: str, legacy_limit: int, safe_limit: int):
            pager = getattr(source, page_method, None)
            if callable(pager):
                after_id = 0
                while True:
                    page = pager(after_id=after_id, limit=100)
                    items = page.get("items") or []
                    has_more = bool(page.get("has_more"))
                    yield items, not has_more
                    if not has_more:
                        return
                    next_cursor = page.get("next_cursor")
                    if next_cursor is None or int(next_cursor) <= after_id:
                        raise RuntimeError(f"{page_method} cursor did not advance")
                    after_id = int(next_cursor)
                return
            items = getattr(source, legacy_method)(limit=legacy_limit)
            yield items[:safe_limit], len(items) < legacy_limit

        # 1. Personal Memory facts + Reflexion guardrails
        if learning_engine is not None:
            try:
                facts_complete = False
                for facts, facts_complete in iter_id_pages(
                    learning_engine,
                    page_method="list_personal_facts_page",
                    legacy_method="list_personal_facts",
                    legacy_limit=501,
                    safe_limit=500,
                ):
                    for fact in facts:
                        queue_doc(
                            {
                                "doc_key": f"personal_fact:{fact['id']}",
                                "kind": "personal_fact",
                                "title": f"Personal ({fact.get('category', 'context')})",
                                "text": str(fact.get("fact") or ""),
                                "meta": {
                                    "id": fact["id"],
                                    "category": fact.get("category", "context"),
                                    "updated_at": fact.get("updated_at", ""),
                                    "first_mentioned_at": fact.get("first_mentioned_at"),
                                    "valid_from": fact.get("valid_from"),
                                    "tier": fact.get("tier", 2),
                                    "status": fact.get("status", "active"),
                                },
                            }
                        )
                    flush_docs()
                if facts_complete:
                    complete_kinds.add("personal_fact")
                else:
                    incomplete_sources.add("personal_fact")
                reflexions_complete = False
                for reflexions, reflexions_complete in iter_id_pages(
                    learning_engine,
                    page_method="list_reflexions_page",
                    legacy_method="list_reflexions",
                    legacy_limit=201,
                    safe_limit=200,
                ):
                    for ref in reflexions:
                        queue_doc(
                            {
                                "doc_key": f"reflexion:{ref['id']}",
                                "kind": "reflexion",
                                "title": f"Guardrail: {str(ref.get('preventive_rule') or '')[:80]}",
                                "text": f"{ref.get('preventive_rule', '')} Avoid: {ref.get('symptom', '')} Cause: {ref.get('root_cause', '')}",
                                "meta": {
                                    "id": ref["id"],
                                    "symptom": ref.get("symptom", ""),
                                    "preventive_rule": ref.get("preventive_rule", ""),
                                },
                            }
                        )
                    flush_docs()
                if reflexions_complete:
                    complete_kinds.add("reflexion")
                else:
                    incomplete_sources.add("reflexion")
            except Exception:
                incomplete_sources.update({"personal_fact", "reflexion"})

        # 2. Second Brain Notes (includes Kuliah PDFs, Saved Live Web Knowledge, Quick Drops, Telegram)
        if second_brain is not None and getattr(second_brain, "db_path", None) and second_brain.db_path.is_file():
            try:
                notes_complete = False
                for notes, notes_complete in iter_id_pages(
                    second_brain,
                    page_method="list_notes_page",
                    legacy_method="list_notes",
                    legacy_limit=1001,
                    safe_limit=1000,
                ):
                    for note in notes:
                        content = str(note.get("content") or note.get("excerpt") or "")
                        queue_doc(
                            {
                                "doc_key": f"brain_note:{note['note_key']}",
                                "kind": "brain_note",
                                "title": str(note.get("title") or "Note"),
                                "text": content,
                                "meta": {
                                    "note_key": note.get("note_key"),
                                    "folder_label": note.get("folder_label", ""),
                                    "source_type": note.get("source_type", ""),
                                    "tags": note.get("tags", []),
                                },
                            }
                        )
                    flush_docs()
                if notes_complete:
                    complete_kinds.add("brain_note")
                else:
                    incomplete_sources.add("brain_note")
            except Exception:
                incomplete_sources.add("brain_note")

        # 3. Canonical Intel Nodes
        if intel_engine is not None and getattr(intel_engine, "db_path", None) and intel_engine.db_path.is_file():
            try:
                after_id = 0
                page_count = 0
                while True:
                    page_count += 1
                    if page_count > 10000:
                        raise RuntimeError("Intel pagination safety limit reached")
                    page = intel_engine.browse_nodes(
                        after_id=after_id,
                        limit=100,
                        include_archived=False,
                        include_expired=False,
                    )
                    nodes = page["items"]
                    for node in nodes:
                        if str(node.get("status") or "") == "quarantined":
                            continue
                        queue_doc(
                            {
                                "doc_key": f"intel_node:{node['id']}",
                                "kind": "intel_node",
                                "title": str(node.get("title") or ""),
                                "text": f"{node.get('summary') or ''} {node.get('personal_relevance') or ''}".strip(),
                                "meta": {
                                    "id": node["id"],
                                    "category": node.get("category", ""),
                                    "status": node.get("status", ""),
                                    "confidence": node.get("confidence", 0.7),
                                    "last_updated": node.get("last_updated", ""),
                                    "ttl_expires_at": node.get("ttl_expires_at"),
                                },
                            }
                        )
                    flush_docs()
                    if not page.get("has_more"):
                        complete_kinds.add("intel_node")
                        break
                    next_cursor = page.get("next_cursor")
                    if next_cursor is None or int(next_cursor) <= after_id:
                        raise RuntimeError("Intel pagination cursor did not advance")
                    after_id = int(next_cursor)
            except Exception:
                incomplete_sources.add("intel_node")

        # 4. Hermes Learned Rules
        if store is not None:
            try:
                g = store.get_memory_graph()
                rules = g.get("rules") or []
                for r in rules:
                    queue_doc(
                        {
                            "doc_key": f"rule:{r['id']}",
                            "kind": "rule",
                            "title": f"Rule ({r.get('category', 'general')})",
                            "text": str(r.get("lesson") or ""),
                            "meta": {"id": r["id"], "category": r.get("category", "general")},
                        }
                    )
                flush_docs()
                complete_kinds.add("rule")
            except Exception:
                incomplete_sources.add("rule")

        flush_docs()

        # A missing store is unknown, not an empty store. Only prune kinds whose
        # authoritative source was fully enumerated during this sync.
        # Do not prune a source's remaining index if any document upsert failed.
        complete_kinds.difference_update(incomplete_sources)
        pruned = 0
        with self._lock:
            conn = self._connect_sync()
            try:
                existing_keys = [
                    (str(r["doc_key"]), str(r["kind"]))
                    for r in conn.execute("SELECT doc_key, kind FROM vector_sync_state").fetchall()
                ]
            finally:
                conn.close()
        for old_key, kind in existing_keys:
            if kind in complete_kinds and old_key not in active_keys:
                if self.delete_document(old_key):
                    pruned += 1

        dur_ms = int((time.monotonic() - t0) * 1000)
        return {
            "ok": True,
            "scanned": scanned_docs,
            "upserted": upserted,
            "skipped": skipped,
            "pruned": pruned,
            "incomplete_sources": sorted(incomplete_sources),
            "duration_ms": dur_ms,
            "synced_at": _now_wib_str(),
            **self._pending_vector_operation_counts(),
        }

    def _document_index_pending(self, doc_key: str) -> bool:
        if not self.sync_db_path.is_file():
            return False
        self.ensure_sync_schema()
        with self._lock:
            conn = self._connect_sync()
            try:
                row = conn.execute("SELECT content_hash FROM vector_sync_state WHERE doc_key=?", (doc_key,)).fetchone()
                return bool(row and str(row["content_hash"]).startswith("__pending_"))
            finally:
                conn.close()

    def _pending_vector_deletion_count(self) -> int:
        if not self.sync_db_path.is_file():
            return 0
        self.ensure_sync_schema()
        with self._lock:
            conn = self._connect_sync()
            try:
                row = conn.execute("SELECT COUNT(*) AS count FROM vector_sync_state WHERE content_hash='__pending_delete__'").fetchone()
                return int(row["count"] if row else 0)
            finally:
                conn.close()

    def _pending_vector_operation_counts(self) -> dict[str, int]:
        if not self.sync_db_path.is_file():
            return {"pending_upserts": 0, "pending_deletions": 0}
        self.ensure_sync_schema()
        with self._lock:
            conn = self._connect_sync()
            try:
                rows = conn.execute(
                    "SELECT content_hash, COUNT(*) AS count FROM vector_sync_state WHERE content_hash LIKE '__pending_%' GROUP BY content_hash"
                ).fetchall()
                result = {"pending_upserts": 0, "pending_deletions": 0}
                for row in rows:
                    value, count = str(row["content_hash"]), int(row["count"])
                    if value == "__pending_delete__":
                        result["pending_deletions"] += count
                    elif value.startswith("__pending_upsert__:"):
                        result["pending_upserts"] += count
                return result
            finally:
                conn.close()

    # ── Status & Diagnostics ──────────────────────────────────────────────────

    def get_status(self) -> dict[str, Any]:
        healthy = self.is_qdrant_healthy(bypass_circuit=False)
        points_count = 0
        if healthy:
            try:
                r = self._client.get(f"/collections/{self.collection}", timeout=1.5)
                if r.status_code == 200:
                    points_count = int((r.json().get("result") or {}).get("points_count") or 0)
            except Exception:
                pass

        by_kind: dict[str, int] = {}
        if self.sync_db_path.is_file():
            try:
                self.ensure_sync_schema()
                with self._lock:
                    conn = self._connect_sync()
                    try:
                        for row in conn.execute(
                            "SELECT kind, COUNT(*) AS cnt FROM vector_sync_state GROUP BY kind"
                        ).fetchall():
                            by_kind[str(row["kind"])] = int(row["cnt"])
                    finally:
                        conn.close()
            except Exception:
                pass

        return {
            "ok": True,
            "enabled": self.enabled,
            "qdrant_reachable": healthy,
            "qdrant_url": self.qdrant_url,
            "collection": self.collection,
            "points_count": points_count if healthy else None,
            "indexed_docs_by_kind": by_kind,
            "embed_model": self.embed_model_name,
            "embedder_loaded": self._embedder is not None or self._custom_embed_fn is not None,
            "embedder_error": self._embedder_error,
            "rerank_model": self.rerank_model_name,
            "reranker_loaded": self._reranker is not None or self._custom_rerank_fn is not None,
            "reranker_error": self._reranker_error,
            "circuit_open": self._circuit_is_open(),
            "last_error": self._last_error,
            "query_cache_size": len(self._query_cache),
            "query_cache_hits": self._cache_hits,
            "query_cache_misses": self._cache_misses,
            "checked_at": _now_wib_str(),
            **self._pending_vector_operation_counts(),
        }
