# Project rules for xsimon (example)

Copy to the workspace root as `AGENTS.md` (or `.xsimon/rules.md`).
xsimon injects this into the system prompt (truncated if huge).

## Preferred restarts

- llama.cpp / Gemma: `systemctl --user restart llama-server` or project docker compose
- Never reboot the host unless the user explicitly asks

## Project roots

- xsimon agent: `/home/simon/xsimon-agent`
- CLI package: `/home/simon/xsimon-agent/cli`
- Local llama stack: `/home/simon/llama-cpp`

## Risk model (harness)

- **Auto:** ls, ps, df, systemctl status, docker ps, git status, rg, cat
- **Explain-and-execute:** writes, restarts, apt/pip, docker run/stop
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
- Logs: `journalctl -u <unit> -n 100 --no-pager`
- Docker: prefer `docker compose` in project dirs
- After deploy: verify with `systemctl status` / `docker ps` / health URL

## Verify after change

- Services: `systemctl is-active <unit>` + recent journal
- HTTP: curl health endpoint and report exit + body snippet
- Code: `pytest -q` in the relevant package
