# AOI — Access, Login & Security Operations Guide

> **Credentials Notice:** Actual login passwords are stored locally in `ACCESS_CREDENTIALS.local.md` (gitignored, never pushed to GitHub).

---

## Architecture Overview

```
Public Internet (HTTPS)
 ├── Cloudflare Tunnel (aoi-tunnel.service) ──► Caddy Auth Gateway (127.0.0.1:18896)
 ├── Direct HTTPS (43-134-84-144.sslip.io:443) ─► Caddy Auth Gateway (Let's Encrypt TLS)
 └── Optional Tailscale Funnel (ts.net:443) ────► Caddy Auth Gateway (127.0.0.1:18896)
                                                        │
                                                        ▼ (bcrypt Basic Auth + Security Headers)
                                                AOI FastAPI Bridge (127.0.0.1:18895)
                                                        │
                                                        ▼
                                            /home/openclaw/.openclaw/workspace

Private Tailscale Mesh (WireGuard)
 └── http://100.111.24.88:18895 ──► Caddy Tailscale Proxy ──► 127.0.0.1:18895
```

---

## All Ways to Access & Log In

### 1. Public Internet via Cloudflare Tunnel (Works Immediately, No Tailscale Needed)
- Runs as systemd service `aoi-tunnel.service` (`cloudflared` → `http://127.0.0.1:18896`).
- Protected by Cloudflare edge TLS + DDoS protection + Caddy bcrypt HTTP Basic Auth.
- Because Quick Tunnels don't require a custom domain, the `*.trycloudflare.com` subdomain rotates if the VPS reboots or `aoi-tunnel` restarts.
- **Check current live URL anytime from the VPS:**
  ```bash
  aoi-url
  ```
- **Login:** Browser prompts for HTTP Basic Auth (`Username: aoi` + password from `ACCESS_CREDENTIALS.local.md`). Save it in your browser password manager on desktop & phone.

### 2. Permanent Direct HTTPS — No Domain Purchase (`https://43-134-84-144.sslip.io`)
- Caddy has already obtained and auto-renews a real **Let's Encrypt TLS certificate** for `43-134-84-144.sslip.io`.
- Uses the exact same Caddy bcrypt Basic Auth credentials (`aoi` + password).
- **One-time activation:** Allow inbound **TCP `443`** in your **Tencent Cloud Lighthouse Firewall** console. (UFW on the VPS already permits `443/tcp`.)

### 3. Permanent Zero-Open-Port HTTPS via Tailscale Funnel (`https://vm-0-4-ubuntu.taila787fd.ts.net`)
- Works from any browser/device on the public internet **without** Tailscale installed on the client and **without** opening port 443 on Tencent Cloud.
- Uses the exact same Caddy bcrypt Basic Auth credentials (`aoi` + password).
- **One-time activation:**
  1. Enable Funnel on your tailnet in the Tailscale Admin Console.
  2. On the VPS, run:
     ```bash
     sudo tailscale funnel --bg http://127.0.0.1:18896
     ```

### 4. Private Tailscale Mesh Access (No Basic Auth Friction)
- When connected to Tailscale, visit:
  ```
  http://100.111.24.88:18895
  ```
- Strictly bound to `100.111.24.88` and restricted by UFW to `tailscale0` — completely unreachable from the public internet.

### 5. Local Development Access (Workstation)
```bash
# Terminal 1 — FastAPI bridge
cd bridge
.venv/bin/python friday_api.py

# Terminal 2 — Vite dev server
npm run dev
```

---

## Rotating the Login Password

SSH into the VPS and run:
```bash
# 1. Generate a new bcrypt hash
caddy hash-password --plaintext 'YOUR_NEW_STRONG_PASSWORD'

# 2. Replace the hash under `basicauth /*` in /etc/caddy/Caddyfile
sudo nano /etc/caddy/Caddyfile

# 3. Validate & reload Caddy (zero downtime)
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl reload caddy
```
Then update your local `ACCESS_CREDENTIALS.local.md`.

---

## Security Hardening Summary

- **Loopback Isolation:** AOI (`127.0.0.1:18895`) and Caddy auth gateway (`127.0.0.1:18896`) never bind to public interfaces; OpenClaw (`18789`) is strictly Tailscale/loopback only.
- **Full Auth Coverage:** Caddy Basic Auth gates `/*` (both static SPA HTML and all `GET`/`POST`/`DELETE` `/api/*` endpoints) and strips `Authorization` upstream (`header_up -Authorization`).
- **Headers & Limits:** `HSTS` (1y), `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `X-Robots-Tag: noindex, nofollow, noarchive`, `Permissions-Policy`, 15 MB request body cap, and raw-IP HTTP probes aborted.
- **UFW Firewall:** Default deny incoming; allows `tailscale0`, rate-limits `22/tcp`, allows `80/tcp` & `443/tcp`.
- **SSH Hardening (`/etc/ssh/sshd_config.d/00-aoi-hardening.conf`):** `PermitRootLogin no`, `PasswordAuthentication no`, `PubkeyAuthentication yes`, `MaxAuthTries 3`.
- **Fail2ban:** Active jails `sshd` and `caddy-aoi` (6× HTTP `401` in 10m → 24h ban; `ignoreip` protects `127.0.0.1/8` and `100.64.0.0/10`).
- **Systemd Sandboxing:** `NoNewPrivileges=true`, `PrivateTmp=true`, `ProtectSystem=strict`, memory caps (`aoi`: 768M, `aoi-tunnel`: 128M).

---

## Common VPS Maintenance Commands

```bash
# SSH into VPS (pubkey only)
ssh ubuntu@100.111.24.88        # via Tailscale
ssh ubuntu@43.134.84.144        # via Public IP

# Print active Cloudflare Tunnel URL
aoi-url

# Check all services
sudo systemctl status aoi caddy aoi-tunnel

# Tail live logs
sudo journalctl -u aoi -f
sudo journalctl -u caddy -f
sudo journalctl -u aoi-tunnel -f

# Check Fail2ban bans
sudo fail2ban-client status caddy-aoi
sudo fail2ban-client status sshd

# Pull latest GitHub changes, rebuild frontend, and restart AOI
sudo -u openclaw bash -lc 'cd /opt/aoi && git pull --ff-only && npm ci --no-audit --no-fund && NODE_OPTIONS=--max-old-space-size=1024 npm run build' && sudo systemctl restart aoi
```
