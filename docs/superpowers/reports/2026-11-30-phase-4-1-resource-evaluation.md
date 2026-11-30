# Phase 4.1 Resource and Identity Evaluation

Date: 2026-11-30 UTC

Deployed source: `bcbd1976d4fde2e0f5232f78ebc54157dd967bb3` (`main`)
Prior VPS source for rollback: `aa9bc852efc1`

## Release verification

- Main CI passed for Bridge Python tests and Frontend typecheck, tests, and build.
- Local release checks passed: backend 223 tests, frontend typecheck, 99 Vitest tests, production build, 3 architecture boundary tests, and `npm audit --omit=dev` with zero vulnerabilities.
- `pip-audit` was unavailable in the local environment; no dependency was installed to run it.
- GitHub's VPS deploy job skipped because `VPS_SSH_KEY` is not configured. The reviewed `main` commit was deployed manually. `npm ci` and the production build completed, and `aoi` is active. The build reports the existing large-chunk advisory.

Rollback, if required:

```bash
sudo git -C /opt/aoi reset --hard aa9bc852efc1
sudo bash -lc 'cd /opt/aoi && npm ci --no-audit --no-fund && NODE_OPTIONS=--max-old-space-size=1024 npm run build'
sudo systemctl restart aoi
```

## Cgroup probe and deployment samples

The authenticated `/api/resources/admission` endpoint returned HTTP 200. Its stats showed no active workload and no denials at the check. The deployed `CgroupProbe`, reading the AOI service process, resolved `/sys/fs/cgroup/system.slice/aoi.service` and matched that cgroup's limits.

| Sample | Service current | Peak | `memory.high` | `memory.max` | `max` events | OOM kills |
| --- | ---: | ---: | --- | ---: | ---: | ---: |
| Predeploy, 06:51:06 UTC | 143,376,384 B | 1,006,632,960 B | unlimited | 1,006,632,960 B | 882 | 0 |
| Immediately after deploy, 06:57:14 UTC | 91,676,672 B | 103,641,088 B | unlimited | 1,006,632,960 B | 0 | 0 |
| Post-startup workload sample, 07:01:07 UTC | 359,866,368 B | 1,006,632,960 B | unlimited | 1,006,632,960 B | 141 | 0 |
| After bounded chat checks, 07:16:10 UTC | 360,353,792 B | 1,006,632,960 B | unlimited | 1,006,632,960 B | 141 | 0 |

At the 07:14:42 UTC probe, the service snapshot was: current 359,899,136 B; process RSS 82,657,280 B; host available memory 1,489,014,784 B; free swap 6,113,669,120 B; memory PSI `some avg10=0.00`, `full avg10=0.00`. The deployed admission thresholds would not deny work at that instant. Browser enablement remained unset.

## Live workload results

The coordinator recorded one admitted `vector_sync` during the deployment window:

- Before: cgroup current 92,073,984 B; process RSS 80,945,152 B; `memory.events max=0`.
- Recorded peak and after: cgroup current 1,006,587,904 B, within 45,056 B of the 1,006,632,960 B cap; process RSS stayed near 82 MB; the operation's `memory.events max` count reached 125. OOM and OOM-kill counters remained zero.
- The later cgroup sample showed 141 `max` events. Events after the coordinator record are not attributed to that sync.
- `aoi-sync.service` was inactive and its timer active at follow-up. No manual sync was run. The record does not distinguish the app's warm-up sync from a timer-triggered sync during deployment.

Because the observed sync reached the cgroup ceiling, no additional heavy live workloads were started. Production semantic retrieval, explicit embedding, reranking, cognitive processing, PDF conversion, OCR, and chat-with-heavy-workload concurrency remain unverified. The normal admission guard was not bypassed.

Two bounded `/api/chat/stream` checks ran with memory, pulse, graph, and task context disabled and one model call each. Both returned HTTP 200. The resumed-history check included an old assistant alias in its supplied history; neither reply repeated that alias or required a name. No response text was saved in this report. After the checks, the service remained active, memory pressure was zero, and OOM counters were unchanged.

No live vector worker remained after the idle interval. One direct child was visible as a zero-RSS zombie; its identity could not be conclusively attributed to the vector worker, so full child reaping is unverified.

## Browser state

- `AOI_BROWSER_ENABLED` was unset in the service process.
- No Chromium executable or package and no Python or Node Playwright package were found.
- Chromium was not launched and no browser package was installed.

## Production identity reconciliation

Only address guidance in the four approved files was changed. Same-directory backups were made at `2026-11-30T07:09:36Z`; their hashes match the inspected pre-edit files. Reversing the exact approved replacements reproduced each original file byte-for-byte. File modes were preserved.

| File | Backup | Backup SHA-256 | Updated SHA-256 |
| --- | --- | --- | --- |
| `IDENTITY.md` | `/home/openclaw/.openclaw/workspace/IDENTITY.md.phase4-1-20261130T070936Z.bak` | `cadf245d5131f89d95f1acb8d208d44c489a432c7992485c778e66c5580e7ce9` | `092dc54d9f99a68704d7522a766f895aac1bba961bec74d0fb2196a29c7c8b05` |
| `USER.md` | `/home/openclaw/.openclaw/workspace/USER.md.phase4-1-20261130T070936Z.bak` | `ee40d61c9210cbb87f70ffe0cc3d1a4a3af1c652aa2598764ca127d369e3eee2` | `2413b90bca6e88cb5e378eeb7c4e4aaac289ffd1cdb32273b6cd38c4771f4a61` |
| `SOUL.md` | `/home/openclaw/.openclaw/workspace/SOUL.md.phase4-1-20261130T070936Z.bak` | `b91eb414ecab3b29d755e5193c55e32460a2c52d7d03bbcf526fac9963fafc4a` | `c8c612a421d0345e7ea848111f97866a389f44de9b2bde8eca748ecde693f4c4` |
| `AGENTS.md` | `/home/openclaw/.openclaw/workspace/AGENTS.md.phase4-1-20261130T070936Z.bak` | `b1dac5932c0c5209aa2f46ea624240aad3535ce4646913cda5e73ccd502a6019` | `3b7889992b9d2ab29704d5a2159554431baf9b50bd0eea7928cc9d32808f6b23` |

Restore a file with `sudo -u openclaw cp -p <backup-path> /home/openclaw/.openclaw/workspace/<file>`; each backup path is listed above.

The expected local OpenClaw session store yielded zero `.jsonl` files in the before/after hashes; a later read-only inspection found its directory empty. The read-only session catalogue listed 15 entries after the chat checks; its pre-edit count was not captured. In `aoi_learning.db`, `personal_facts` remained at 5 rows with SHA-256 `f94f9b5e2948a6857f063d9ca96d3c45e680d9de77baa7864ad6a633cfbdf9bd`; `reflexion_lessons` remained at 0 rows and `personality_history` at 0 rows. Their before/after row hashes matched. No history, facts, or reflexion content was printed or edited.

Telegram's direct-message policy was allowlist-only and group messaging was disabled, but the peer directory could not map the allowlisted destination to the confirmed owner. No Telegram message was sent; that test remains unverified.
