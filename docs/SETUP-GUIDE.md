# xsimon Agent — local desktop setup (Fedora + Ubuntu)

## Overview

Single-user local app. Cloud Supabase is **not** used.

```
Fedora Tauri
  → SSH -L 127.0.0.1:54321:127.0.0.1:54321
  → Ubuntu Deno backend (:54321)
  → SQLite (~/.local/share/xsimon-agent/xsimon.db)
  → Gemma (llama-server) + MCP
```

## Device credential

```bash
node scripts/setup-device-credential.mjs
# → ~/.config/xsimon-agent/device-token (mode 600)
```

Install the **same** file on Fedora and Ubuntu.

## Ubuntu

```bash
export PATH="$HOME/.local/bin:$HOME/.nvm/versions/node/$(ls $HOME/.nvm/versions/node | tail -1)/bin:$PATH"
cd ~/xsimon-agent/backend
cp .env.example .env.local
# set LM_STUDIO_BASE_URL=http://127.0.0.1:8000/v1 and LM_STUDIO_MODEL=...
npm run backend:serve   # from repo root, or: deno task start
```

Database path: `$XDG_DATA_HOME/xsimon-agent/xsimon.db` (default `~/.local/share/xsimon-agent/xsimon.db`).

## Fedora

```bash
ssh -N -L 127.0.0.1:54321:127.0.0.1:54321 agenntserver
cd ~/Projects/xsimon-agent
npm run tauri:dev
```

App opens straight into the workspace (no login screen).

## Verify

1. `curl -s http://127.0.0.1:54321/health` → ok
2. `curl -s http://127.0.0.1:54321/api/v1/me` → 401
3. `curl -s -H "Authorization: Bearer $(cat ~/.config/xsimon-agent/device-token)" http://127.0.0.1:54321/api/v1/me` → user
4. Create thread, chat, cancel, reopen history, stop tunnel → connection error
