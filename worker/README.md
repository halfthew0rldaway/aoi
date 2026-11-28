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
