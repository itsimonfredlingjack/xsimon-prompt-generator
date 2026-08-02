# xsimon Agent — desktop setup (Fedora + Ubuntu)

> **CLI:** see `cli/**` for the command-line surface. This guide is desktop-only.

## Overview

```
Fedora Tauri
  → Rust exchanges device credential for short-lived session
  → SSH -L 127.0.0.1:54321:127.0.0.1:54321
  → Ubuntu Deno backend
  → SQLite + Gemma (+ optional MCP)
```

No Supabase. No cloud login.

## Device credential

```bash
node scripts/setup-device-credential.mjs
# → ~/.config/xsimon-agent/device-token (mode 600)
```

Install the **same** file on Fedora and Ubuntu. The webview never reads this file.

## Ubuntu

```bash
export PATH="$HOME/.local/bin:$HOME/.nvm/versions/node/$(ls $HOME/.nvm/versions/node | tail -1)/bin:$PATH"
cd ~/xsimon-agent
cp backend/.env.example backend/.env.local
# set LM_STUDIO_BASE_URL=http://127.0.0.1:8000/v1 and LM_STUDIO_MODEL=...
npm run backend:serve
```

## Fedora

```bash
ssh -N -L 127.0.0.1:54321:127.0.0.1:54321 agenntserver
cd ~/Projects/xsimon-agent
npm run tauri:dev
```

## Verify

1. `curl -s http://127.0.0.1:54321/health` → ok
2. `curl -s http://127.0.0.1:54321/api/v1/me` → 401
3. Device token is **rejected** on `/api/v1/me` (must use session)
4. Session mint (Rust does this; manual):
   `curl -s -H "Authorization: Bearer $(cat ~/.config/xsimon-agent/device-token)" -X POST http://127.0.0.1:54321/api/v1/session`
5. Create thread, chat, stop generation, reopen history, stop tunnel → connection error

## CORS / CSP

- CORS origins: `http://localhost:8080`, `http://127.0.0.1:8080`, `http://tauri.localhost`, `https://tauri.localhost`, `tauri://localhost` (extend with `XSIMON_CORS_ORIGINS`)
- Tauri CSP: self + local backend + Vite/ipc (see `src-tauri/tauri.conf.json`)
