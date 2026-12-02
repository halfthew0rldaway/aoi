"""One task-source adapter shared by AOI HTTP routes and Friday tools."""

from __future__ import annotations

from typing import Any

import httpx


class PocketDockRepository:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        store: Any,
        ops_engine: Any,
        live_mode: bool,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = str(base_url or "http://127.0.0.1:18880").rstrip("/")
        self.api_key = str(api_key or "")
        self.store = store
        self.ops_engine = ops_engine
        self.live_mode = bool(live_mode)
        self.transport = transport

    def _client(self, timeout: float) -> httpx.AsyncClient:
        kwargs: dict[str, Any] = {"timeout": timeout}
        if self.transport is not None:
            kwargs["transport"] = self.transport
        return httpx.AsyncClient(**kwargs)

    def _headers(self) -> dict[str, str]:
        return {"X-API-Key": self.api_key} if self.api_key else {}

    def _fallback_list(self) -> list[dict[str, Any]]:
        return (
            self.ops_engine.list_pocketdock_tasks()
            if self.live_mode
            else self.store.list_ephemeral_tasks()
        )

    def _fallback_push(self, tasks: list[dict[str, Any]]) -> tuple[int, list[dict[str, Any]]]:
        return (
            self.ops_engine.upsert_pocketdock_tasks(tasks)
            if self.live_mode
            else self.store.upsert_ephemeral_tasks(tasks)
        )

    @staticmethod
    def _extract_tasks(payload: Any) -> list[dict[str, Any]]:
        tasks = payload.get("tasks", payload) if isinstance(payload, dict) else payload
        if not isinstance(tasks, list) or any(not isinstance(task, dict) for task in tasks):
            raise ValueError("PocketDock returned an invalid task list")
        return tasks

    async def list_tasks(self) -> dict[str, Any]:
        try:
            async with self._client(3.0) as client:
                response = await client.get(
                    f"{self.base_url}/api/v1/tasks",
                    headers=self._headers(),
                )
                response.raise_for_status()
                return {"reachable": True, "source": "pocketdock", "tasks": self._extract_tasks(response.json())}
        except (httpx.RequestError, httpx.HTTPStatusError, ValueError):
            return {"reachable": False, "source": "local_overlay", "tasks": self._fallback_list()}

    async def push_tasks(self, incoming: list[dict[str, Any]]) -> dict[str, Any]:
        normalized = self.store.normalize_ephemeral_tasks(incoming)
        try:
            async with self._client(5.0) as client:
                response = await client.post(
                    f"{self.base_url}/api/v1/sync/push",
                    headers=self._headers(),
                    json={"tasks": normalized},
                )
                response.raise_for_status()
                listing = await client.get(
                    f"{self.base_url}/api/v1/tasks",
                    headers=self._headers(),
                )
                listing.raise_for_status()
                return {
                    "reachable": True,
                    "source": "pocketdock",
                    "applied": len(normalized),
                    "tasks": self._extract_tasks(listing.json()),
                }
        except (httpx.RequestError, httpx.HTTPStatusError, ValueError):
            applied, tasks = self._fallback_push(normalized)
            return {
                "reachable": False,
                "source": "local_overlay",
                "applied": applied,
                "tasks": tasks,
            }
