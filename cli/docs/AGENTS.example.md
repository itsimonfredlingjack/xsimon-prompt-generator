# Project rules for xsimon (example)

Copy to the workspace root as `AGENTS.md` (or `.xsimon/rules.md`).
xsimon injects this into the system prompt (truncated if huge).

Machine-specific names live here so the global operator prompt stays short.

## Preferred restarts

- llama.cpp / Gemma: `cd /home/simon/llama-cpp && docker compose restart`
  (or `systemctl --user restart llama-server` if you run a user unit)
- Never reboot the host unless the user explicitly asks

## Project roots

- xsimon agent: `/home/simon/xsimon-agent`
- CLI package: `/home/simon/xsimon-agent/cli`
- Local llama stack: `/home/simon/llama-cpp`

## Concrete ops recipes (inspect → act → verify)

Use the `shell` tool (`command` for pipes). One call per turn. Report from receipts only.

### What is using port 8000?

```bash
ss -tlnp | grep -E ':8000\b' || true
# fallback: lsof -i :8000
```

Stop after reporting PID, process name, and cmdline from the receipt.

### Restart Gemma / llama server

1. Inspect: `docker compose -f /home/simon/llama-cpp/docker-compose.yml ps`  
   or `systemctl --user status llama-server --no-pager`
2. Act (harness prints will-change): restart via compose or systemctl
3. Verify: `docker compose ps` / `systemctl is-active …` and  
   `ss -tlnp | grep -E ':8000\b' || true`  
   optional: `curl -sf http://127.0.0.1:8000/v1/models | head -c 200`

### Find / open a project

1. Prefer roots listed above (do not invent paths)
2. If workspace is already the project: `list_files` / `ls -la` / `rg --files | head`
3. Key files: README, pyproject.toml, package.json, docker-compose.yml, AGENTS.md

### Docker / disk / backup / update+restart

| Goal | Inspect | Act | Verify |
|------|---------|-----|--------|
| Docker running? | `docker info` / `docker ps` | — | report from receipt |
| Disk pressure | `df -h /` `df -h /home` | — | report avail % |
| Backup folder | `ls -la <src>` | `tar -czf backup-<ts>.tgz -C <parent> <name>` or rsync | `ls -lh backup-…` size > 0 |
| Update repo + restart | `git status` / `git pull --ff-only` (when allowed) | restart service | health + port as above |

Backup names: include UTC timestamp; never overwrite the only copy without asking.

## Risk model (harness)

- **Auto:** ls, ps, df, systemctl status, docker ps, git status, rg, cat, ss
- **Explain-and-execute:** writes, restarts, apt/pip, docker run/stop, tar backups
- **Hard-confirm:** sudo, mkfs, reboot, `rm -rf /`, firewall flush  
  (disable only with `xsimon --no-hard-confirm` if you accept YOLO)

## Ops isolation (recommended)

- Dedicated user with passwordless sudo limited to systemctl / docker / apt
- Prefer rootless Docker when possible
- Prefer git/snapshots for rollback of intentional changes

## Never-do

- Never `rm -rf /` or wipe `/home` / system disks
- Never wipe Docker volumes without an explicit user flag
- Never disable the firewall or open 0.0.0.0 on production ports without asking
- Prefer harness hard-confirm for sudo / mkfs / reboot

## Ops preferences

- Package manager: apt (Ubuntu)
- Logs: `journalctl -u <unit> -n 100 --no-pager` or `docker compose logs --tail 100`
- Docker: prefer `docker compose` in project dirs
- After deploy: verify with `systemctl status` / `docker ps` / health URL

## Verify after change

- Services: `systemctl is-active <unit>` + recent journal
- HTTP: curl health endpoint and report exit + body snippet
- Code: `pytest -q` in the relevant package
