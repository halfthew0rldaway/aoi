# AOI Hybrid Compute Mesh — Optional Companion Worker

Runs on your personal Desktop (e.g., Ryzen 5 2600 + RTX 2060) or Laptop (Fedora/Hyprland) as an **opt-in**, **lease-secured** accelerator. AOI never requires personal devices to stay powered on.

## Installation (Reversible)

```bash
python -m venv .venv
# Linux: source .venv/bin/activate | Windows: .venv\Scripts\activate
pip install httpx psutil
```

## Running in Standby Mode

```bash
python worker/aoi_worker.py --server http://100.111.24.88:18895 --worker-id desktop-rtx2060 --token "$AOI_API_TOKEN"
```

- Starts in **Standby (`Disabled`)** — zero computation runs until you click **Enable Local Compute** in AOI's Situation HUD.
- Automatically pauses on gaming processes (`valorant`, `dota2`, `thefinals`, `cs2`, etc.), GPU temp `>= 78°C`, tight system RAM, or laptop battery power.
- Removal: stop the process (`Ctrl+C`) and delete the `.venv` folder.

## Campus worker

The campus worker shares the mesh queue and existing worker authorization controls. It uses the deployed Python Moodle crawler as a local dependency. The worker invokes its read-only `scrape_kulon` function through a hash-verified adapter. Credentials stay in Windows Credential Manager or Fedora Secret Service. The adapter publishes the snapshot through AOI and rejects network requests outside the campus HTTPS origin.

### Windows installation

Run the following in PowerShell as your usual Windows user. The repository is assumed to be at `D:\dev\aoi\aoi`. The worker venv and crawler are installed outside the checkout, under `D:\dev\aoi\kulon-worker`.

```powershell
Set-Location D:\dev\aoi\aoi
$install = 'D:\dev\aoi\kulon-worker'
New-Item -ItemType Directory -Force -Path $install | Out-Null
$env:UV_CACHE_DIR = "$install\uv-cache"
$env:UV_PYTHON_INSTALL_DIR = "$install\python"
uv python install 3.12
uv venv --python 3.12 "$install\runtime"
uv pip install --python "$install\runtime\Scripts\python.exe" httpx psutil keyring requests beautifulsoup4
scp -o StrictHostKeyChecking=yes -o HostKeyAlias=43.134.84.144 ubuntu@100.111.24.88:/usr/local/bin/kulon "$install\kulon.py"
(Get-FileHash "$install\kulon.py" -Algorithm SHA256).Hash.ToLowerInvariant()
```

The deployed crawler requires Python 3.12 or later and was observed at SHA-256 `bc56a261fe8a65cb39cea8af1b8604759f97c7c5888f7d28f1839e6c5137f9dd`. Confirm a changed hash against `sha256sum /usr/local/bin/kulon` over the trusted VPS SSH connection before using it. This crawler uses HTTP requests and HTML parsing, so the worker needs no Chromium installation or imported browser profile.

Issue a device-only token on the VPS through `POST http://127.0.0.1:18895/api/mesh/campus/devices/campus-windows` using the existing operator Bearer token. Run the following from a private VPS terminal where `FRIDAY_API_TOKEN` is already available from the operator configuration. The response contains the device token once. Keep it out of chat, screenshots and shell history. Reissuing it revokes the previous token and lease.

```bash
printf 'header = "Authorization: Bearer %s"\n' "${FRIDAY_API_TOKEN}" |
  curl --config - --fail --silent --show-error -X POST \
    http://127.0.0.1:18895/api/mesh/campus/devices/campus-windows
```

Enter the device token and your current KULON login at the hidden prompts. Stop and restart the worker after changing either vault entry.

```powershell
$python = 'D:\dev\aoi\kulon-worker\runtime\Scripts\python.exe'
$crawler = 'D:\dev\aoi\kulon-worker\kulon.py'
$hash = 'bc56a261fe8a65cb39cea8af1b8604759f97c7c5888f7d28f1839e6c5137f9dd'
& $python worker\kulon_worker.py pair --worker-id campus-windows
& $python worker\kulon_worker.py login --worker-id campus-windows
& $python worker\kulon_worker.py run --worker-id campus-windows --crawler $crawler --sha256 $hash
```

Open AOI through its verified owner access. In **Situation → Compute Mesh**, choose an authorization duration and enable the campus worker. Use **Campus Schedule & Tasks → Sync KULON** and check **Worker Activity**. A successful run shows a completed job, the execution device, and a newer campus snapshot. Check that an assignment reference opens the intended item.

An online worker can be in standby, ready to try its stored login, or authenticated after a real sync. If it reports `reauth_required`, verify your current credentials on the official KULON login page and rerun the local `login` command. The current worker checks for changes to the vault entry on its next heartbeat. Restart a worker launched before the login recovery update. After a worker revision changes, restart any running process to load the new main loop. A network failure leaves the previous snapshot available while the queue waits for a retry or another authorized device.

On December 9, 2026, the Windows worker completed a live sync and AOI's campus briefing read the published snapshot. The first lease of that job ended when the desktop hit its memory guard. The job waited through the worker's five-minute recovery interval and completed on the next lease. If you see a memory pause, leave the worker running and free RAM if convenient. The existing authorization must still be active when the worker retries.

To opt in to sign-in startup after a successful foreground run, create a shortcut in `shell:startup`. Set the target to the venv's `pythonw.exe`, with arguments `"D:\dev\aoi\aoi\worker\kulon_worker.py" run --worker-id campus-windows --crawler "D:\dev\aoi\kulon-worker\kulon.py" --sha256 <verified-sha256>`. Set **Start in** to `D:\dev\aoi\aoi`. Remove the shortcut to disable startup. Startup registers the worker in standby until AOI authorizes execution.

### Fedora and routing

Keep the existing systemd user timer and OpenClaw action in place while verifying the mesh path. To enroll Fedora, use the same Python adapter, a separate `campus-fedora` token, the same trusted crawler revision and the same dependencies in a Fedora venv. Use an unlocked Secret Service session for the `pair`, `login` and `run` commands. The adapter uses that system vault for credentials. Once both devices pass an authorized sync, decide when to retire the legacy timer. The existing timer publishes independently of the mesh and is outside mesh fencing.

The default sync waits for either eligible device. A manual request can target a worker via `POST /api/mesh/campus/sync?worker_id=campus-windows`. Friday's existing campus tool also recognizes explicit sync commands with a Windows or Fedora preference. A device lease expires after missed renewals and the job is requeued, up to its attempt limit. Only the device holding the current lease can publish. **Cancel sync** stops an outstanding job and invalidates its lease. Permanent credential revocation uses the same operator endpoint with `DELETE`.

Optional scheduling runs in the existing Personal OS cycle when `AOI_KULON_AUTO_SYNC=1` is configured on the bridge. It queues at most once per four-hour slot between 07:00 and 21:00 Jakarta time when a campus device is paired. Device authorization and local resource safeguards still apply.
