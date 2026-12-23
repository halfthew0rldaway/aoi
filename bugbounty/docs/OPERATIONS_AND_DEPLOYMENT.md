# Bug Bounty Engine — Operations, Env Vars & Deployment Guide

## Environment Variables (`bridge/.env` — never commit secrets)

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `AOI_BUGBOUNTY_ENABLED` | `true` | Enable/disable `/api/bugbounty/*` and background worker (`0` returns `503` cleanly). |
| `AOI_BB_WORKER_INTERVAL_SECONDS` | `60` | Worker tick interval (minimum `15`). |
| `AOI_BB_SCHEDULE_INTERVAL_SECONDS` | `1800` | Incremental scheduler check interval (minimum `300`). |
| `AOI_BB_LLM_DAILY_TOKEN_BUDGET` | `15000` | Daily token cap for optional Bug Bounty LLM summaries. |
| `AOI_BB_LLM_MONTHLY_TOKEN_BUDGET` | `200000` | Monthly token cap for optional Bug Bounty LLM summaries. |

LLM routing reuses AOI's existing `FRIDAY_LLM_BASE_URL`, `FRIDAY_LLM_API_KEY`, and `FRIDAY_LLM_MODEL` via `friday_chat.resolve_provider_config()`.

## Key API Endpoints (`/api/bugbounty/*`)

- `GET /overview`, `GET /friday-summary`, `GET /operations`
- `GET/POST /programs`, `POST /programs/{id}/authorization`, `GET /programs/{id}/policies`
- `POST /scope/check`, `GET /assets`, `POST /recon/passive`, `POST /surface/analyze`
- `GET /vuln-classes`, `GET /scans`, `POST /scans/controlled`
- `GET/POST /sessions`, `GET/POST /jobs`, `POST /worker/tick`
- `GET/POST /findings`, `GET/PATCH /findings/{id}`
- `GET/POST /evidence`, `POST /evidence/upload`, `GET /evidence/{id}/file`, `POST /evidence/{id}/verify`, `DELETE /evidence/{id}`
- `GET /reports`, `POST /reports/draft`, `PATCH /reports/{id}`
- `GET /learning`, `POST /learning/progress`
- `POST /notifications/{id}/ack`

## VPS Rollout & Instant Disable

- **Live Host:** `arm-free-1` (`100.103.133.90`, `/opt/aoi`, systemd `aoi.service` on `127.0.0.1:18895`).
- **Isolated DB:** `/home/openclaw/.openclaw/workspace/bugbounty/bugbounty.db`.
- **Pre-deploy backups:** `/home/openclaw/aoi_backups/20261223_pre_bb/` and `/home/openclaw/aoi_backups/20261223_pre_worker/`.
- **Instant disable (no code rollback required):**
  ```bash
  sudo -u openclaw sed -i "s/^AOI_BUGBOUNTY_ENABLED=.*/AOI_BUGBOUNTY_ENABLED=0/" /opt/aoi/bridge/.env
  sudo systemctl restart aoi
  ```
- **What remains intentionally disabled:**
  - External active vulnerability scanning (`ControlledScanner` stays safe plan-only).
  - Autonomous report submission (manual human confirmation always required).
  - Live Juice Shop container on the VPS (run locally via `cd bugbounty/labs && docker compose up -d`).
