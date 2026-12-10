"""Domain APIRouter module: routes_vault (Encrypted Credentials Vault, Versioning, Audit & Backup)."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field

from api.context import AppContext
from vault_engine import generate_secure_secret


class VaultCustomField(BaseModel):
    label: str = Field(..., min_length=1, max_length=80)
    value: str = Field(default="", max_length=8192)
    is_secret: bool = False


class VaultSecretsPayload(BaseModel):
    password: str | None = None
    api_key: str | None = None
    token: str | None = None
    private_key: str | None = None
    recovery_codes: str | None = None
    totp_secret: str | None = None
    connection_string: str | None = None
    secret_notes: str | None = None


class VaultItemCreateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=160)
    category: str = Field(default="other", max_length=40)
    provider: str = Field(default="", max_length=120)
    environment: str = Field(default="personal", max_length=32)
    username: str = Field(default="", max_length=200)
    email: str = Field(default="", max_length=200)
    host: str = Field(default="", max_length=256)
    private_ip: str = Field(default="", max_length=64)
    tailscale_ip: str = Field(default="", max_length=64)
    port: str = Field(default="", max_length=16)
    url: str = Field(default="", max_length=512)
    tags: list[str] = Field(default_factory=list)
    notes: str = Field(default="", max_length=4096)
    pinned: bool = False
    expires_at: str = Field(default="", max_length=64)
    rotate_every_days: int = Field(default=0, ge=0, le=3650)
    custom_fields: list[VaultCustomField] = Field(default_factory=list)
    secrets: VaultSecretsPayload = Field(default_factory=VaultSecretsPayload)


class VaultItemUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=160)
    category: str | None = Field(default=None, max_length=40)
    provider: str | None = Field(default=None, max_length=120)
    environment: str | None = Field(default=None, max_length=32)
    username: str | None = Field(default=None, max_length=200)
    email: str | None = Field(default=None, max_length=200)
    host: str | None = Field(default=None, max_length=256)
    private_ip: str | None = Field(default=None, max_length=64)
    tailscale_ip: str | None = Field(default=None, max_length=64)
    port: str | None = Field(default=None, max_length=16)
    url: str | None = Field(default=None, max_length=512)
    tags: list[str] | None = None
    notes: str | None = Field(default=None, max_length=4096)
    pinned: bool | None = None
    expires_at: str | None = Field(default=None, max_length=64)
    rotate_every_days: int | None = Field(default=None, ge=0, le=3650)
    custom_fields: list[VaultCustomField] | None = None
    secrets: VaultSecretsPayload | None = None


class VaultGenerateRequest(BaseModel):
    length: int = Field(default=24, ge=8, le=128)
    mode: str = Field(default="password", max_length=20)
    include_symbols: bool = True


class VaultExportRequest(BaseModel):
    passphrase: str = Field(..., min_length=8, max_length=256)


class VaultImportRequest(BaseModel):
    passphrase: str = Field(..., min_length=8, max_length=256)
    bundle: dict[str, Any]


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    response.headers["Pragma"] = "no-cache"


def build_router(ctx: AppContext) -> APIRouter:
    router = APIRouter()
    require_auth = ctx.require_auth

    @router.get("/api/vault/status", dependencies=[Depends(require_auth)])
    async def get_vault_status(response: Response) -> dict[str, Any]:
        _no_store(response)
        assert ctx.vault_engine is not None
        return await asyncio.to_thread(ctx.vault_engine.get_status)

    @router.get("/api/vault/items", dependencies=[Depends(require_auth)])
    async def list_vault_items(
        response: Response,
        q: str = Query(default="", max_length=200),
        category: str = Query(default="", max_length=40),
        environment: str = Query(default="", max_length=32),
        trash: bool = Query(default=False),
        pinned: bool = Query(default=False),
    ) -> dict[str, Any]:
        _no_store(response)
        assert ctx.vault_engine is not None
        return await asyncio.to_thread(
            ctx.vault_engine.list_items,
            query=q,
            category=category,
            environment=environment,
            include_trash=trash,
            only_pinned=pinned,
        )

    @router.post("/api/vault/items", dependencies=[Depends(require_auth)])
    async def create_vault_item(body: VaultItemCreateRequest, response: Response) -> dict[str, Any]:
        _no_store(response)
        assert ctx.vault_engine is not None
        try:
            item = await asyncio.to_thread(ctx.vault_engine.create_item, body.model_dump())
            return {"ok": True, "item": item}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.patch("/api/vault/items/{item_id}", dependencies=[Depends(require_auth)])
    async def update_vault_item(
        item_id: str, body: VaultItemUpdateRequest, response: Response
    ) -> dict[str, Any]:
        _no_store(response)
        assert ctx.vault_engine is not None
        payload = body.model_dump(exclude_unset=True)
        try:
            item = await asyncio.to_thread(ctx.vault_engine.update_item, item_id, payload)
            return {"ok": True, "item": item}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/vault/items/{item_id}/reveal", dependencies=[Depends(require_auth)])
    async def reveal_vault_item(item_id: str, response: Response) -> dict[str, Any]:
        _no_store(response)
        assert ctx.vault_engine is not None
        try:
            return await asyncio.to_thread(ctx.vault_engine.reveal_item, item_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post(
        "/api/vault/items/{item_id}/history/{version_id}/reveal",
        dependencies=[Depends(require_auth)],
    )
    async def reveal_vault_history(
        item_id: str, version_id: int, response: Response
    ) -> dict[str, Any]:
        _no_store(response)
        assert ctx.vault_engine is not None
        try:
            return await asyncio.to_thread(
                ctx.vault_engine.reveal_history_version, item_id, version_id
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.delete("/api/vault/items/{item_id}", dependencies=[Depends(require_auth)])
    async def delete_vault_item(
        item_id: str,
        response: Response,
        permanent: bool = Query(default=False),
    ) -> dict[str, Any]:
        _no_store(response)
        assert ctx.vault_engine is not None
        try:
            return await asyncio.to_thread(
                ctx.vault_engine.delete_item, item_id, permanent=permanent
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/api/vault/items/{item_id}/restore", dependencies=[Depends(require_auth)])
    async def restore_vault_item(item_id: str, response: Response) -> dict[str, Any]:
        _no_store(response)
        assert ctx.vault_engine is not None
        try:
            item = await asyncio.to_thread(ctx.vault_engine.restore_item, item_id)
            return {"ok": True, "item": item}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/api/vault/audit", dependencies=[Depends(require_auth)])
    async def get_vault_audit(
        response: Response,
        limit: int = Query(default=80, ge=1, le=300),
    ) -> dict[str, Any]:
        _no_store(response)
        assert ctx.vault_engine is not None
        return await asyncio.to_thread(ctx.vault_engine.get_audit_log, limit=limit)

    @router.post("/api/vault/generate", dependencies=[Depends(require_auth)])
    async def generate_vault_secret(body: VaultGenerateRequest, response: Response) -> dict[str, Any]:
        _no_store(response)
        return generate_secure_secret(
            length=body.length,
            mode=body.mode,
            include_symbols=body.include_symbols,
        )

    @router.post("/api/vault/export", dependencies=[Depends(require_auth)])
    async def export_vault_bundle(body: VaultExportRequest, response: Response) -> dict[str, Any]:
        _no_store(response)
        assert ctx.vault_engine is not None
        try:
            return await asyncio.to_thread(ctx.vault_engine.export_encrypted_bundle, body.passphrase)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/vault/import", dependencies=[Depends(require_auth)])
    async def import_vault_bundle(body: VaultImportRequest, response: Response) -> dict[str, Any]:
        _no_store(response)
        assert ctx.vault_engine is not None
        try:
            return await asyncio.to_thread(
                ctx.vault_engine.import_encrypted_bundle, body.bundle, body.passphrase
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Import failed: {exc}") from exc

    return router
