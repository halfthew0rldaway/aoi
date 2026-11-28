"""Isolated on-demand ONNX inference worker subprocess for AOI VectorRecallEngine.

Runs FastEmbed and FlashRank in a separate OS process with:
- Mutually exclusive model residency (embedder and reranker are never kept
  simultaneously resident, preventing dual-model RSS spikes)
- Idle self-termination (default 60s) so 100% of ONNX Runtime & glibc arenas
  are reclaimed by the Linux kernel when idle
- Bounded single-request-at-a-time stdin/stdout JSON protocol
"""

from __future__ import annotations

import ctypes
import gc
import json
import os
import select
import sys
import time
from pathlib import Path
from typing import Any


def _malloc_trim() -> None:
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except Exception:
        pass


def _rss_mb() -> float:
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmRSS:"):
                return round(int(line.split()[1]) / 1024.0, 2)
    except Exception:
        pass
    return 0.0


def main() -> None:
    idle_sec = max(10.0, float(os.getenv("AOI_WORKER_IDLE_SEC", "60")))
    cache_dir = Path(os.getenv("AOI_VECTOR_CACHE_DIR", str(Path.home() / ".cache" / "aoi")))

    embedder: Any = None
    embedder_name: str = ""
    reranker: Any = None
    reranker_name: str = ""

    while True:
        # Wait for input up to idle_sec; exit cleanly when idle
        if hasattr(select, "select") and sys.platform != "win32":
            ready, _, _ = select.select([sys.stdin], [], [], idle_sec)
            if not ready:
                break

        raw = sys.stdin.readline()
        if not raw:
            break
        raw = raw.strip()
        if not raw:
            continue

        try:
            req = json.loads(raw)
        except Exception as exc:
            sys.stdout.write(json.dumps({"ok": False, "error": f"bad_json: {exc}"}) + "\n")
            sys.stdout.flush()
            continue

        op = str(req.get("op") or "")
        t0 = time.monotonic()

        if op == "exit":
            sys.stdout.write(json.dumps({"ok": True, "exiting": True}) + "\n")
            sys.stdout.flush()
            break

        if op == "ping":
            sys.stdout.write(json.dumps({"ok": True, "rss_mb": _rss_mb(), "embedder": bool(embedder), "reranker": bool(reranker)}) + "\n")
            sys.stdout.flush()
            continue

        if op == "embed":
            model_name = str(req.get("embed_model") or "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")
            texts = list(req.get("texts") or [])
            is_query = bool(req.get("is_query", False))
            # Mutually exclusive residency: unload reranker before loading embedder
            if reranker is not None:
                reranker = None
                reranker_name = ""
                gc.collect()
                _malloc_trim()

            try:
                if embedder is None or embedder_name != model_name:
                    embedder = None
                    gc.collect()
                    from fastembed import TextEmbedding

                    cache_dir.mkdir(parents=True, exist_ok=True)
                    embedder = TextEmbedding(
                        model_name=model_name,
                        cache_dir=str(cache_dir / "fastembed"),
                        threads=2,
                    )
                    embedder_name = model_name

                is_e5 = "e5" in model_name.lower()
                prefixed = [
                    (f"query: {t}" if is_query else f"passage: {t}") if is_e5 else t
                    for t in texts
                ]
                vectors = [v.tolist() if hasattr(v, "tolist") else list(v) for v in embedder.embed(prefixed)]
                sys.stdout.write(
                    json.dumps(
                        {
                            "ok": True,
                            "vectors": vectors,
                            "elapsed_ms": round((time.monotonic() - t0) * 1000, 1),
                            "rss_mb": _rss_mb(),
                        }
                    )
                    + "\n"
                )
            except Exception as exc:
                sys.stdout.write(json.dumps({"ok": False, "error": str(exc)[:240]}) + "\n")
            sys.stdout.flush()
            continue

        if op == "rerank":
            model_name = str(req.get("rerank_model") or "ms-marco-MultiBERT-L-12")
            query = str(req.get("query") or "")
            passages = list(req.get("passages") or [])
            # Mutually exclusive residency: unload embedder before loading reranker
            if embedder is not None:
                embedder = None
                embedder_name = ""
                gc.collect()
                _malloc_trim()

            try:
                if reranker is None or reranker_name != model_name:
                    reranker = None
                    gc.collect()
                    from flashrank import Ranker

                    cache_dir.mkdir(parents=True, exist_ok=True)
                    reranker = Ranker(model_name=model_name, cache_dir=str(cache_dir / "flashrank"))
                    reranker_name = model_name

                from flashrank import RerankRequest

                ranked = reranker.rerank(RerankRequest(query=query, passages=passages))
                out = [{"id": r.get("id"), "score": float(r.get("score") or 0.0)} for r in ranked]
                sys.stdout.write(
                    json.dumps(
                        {
                            "ok": True,
                            "results": out,
                            "elapsed_ms": round((time.monotonic() - t0) * 1000, 1),
                            "rss_mb": _rss_mb(),
                        }
                    )
                    + "\n"
                )
            except Exception as exc:
                sys.stdout.write(json.dumps({"ok": False, "error": str(exc)[:240]}) + "\n")
            sys.stdout.flush()
            continue

        sys.stdout.write(json.dumps({"ok": False, "error": f"unknown_op: {op}"}) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
