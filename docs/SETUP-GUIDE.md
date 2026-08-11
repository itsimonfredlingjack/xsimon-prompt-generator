# xsimon Prompt Generator — desktop setup (Fedora + Ubuntu)

> **CLI:** see `cli/**` for the command-line surface. This guide is desktop-only.
> Phased product work: `docs/prompt-builder/`.

## Overview

```
Fedora Tauri
  → Rust exchanges device credential for short-lived session
  → SSH -L 127.0.0.1:54322:127.0.0.1:54322
  → Ubuntu Deno backend (:54322)
  → SQLite + Gemma via llama.cpp (+ optional MCP)
```

Isolated from the living `xsimon-agent` install (ports 54321/8080 and
`~/.config/xsimon-agent` / `~/.local/share/xsimon-agent`).

No Supabase. No cloud login.

## Device credential

```bash
node scripts/setup-device-credential.mjs
# → ~/.config/xsimon-prompt-generator/device-token (mode 600)
```

Install the **same** file on Fedora and Ubuntu under that path. Do not put it in the
agent’s config directory. The webview never reads this file.

## Ubuntu

```bash
export PATH="$HOME/.local/bin:$HOME/.nvm/versions/node/$(ls $HOME/.nvm/versions/node | tail -1)/bin:$PATH"
cd ~/xsimon-prompt-generator   # or your checkout path on Ubuntu
cp backend/.env.example backend/.env.local
# set LLAMA_SERVER_BASE_URL=http://127.0.0.1:8000/v1 and LLAMA_SERVER_MODEL=...
# PORT=54322
npm run backend:serve
```

## Fedora

```bash
ssh -N -L 127.0.0.1:54322:127.0.0.1:54322 agenntserver
cd ~/Projects/xsimon-prompt-generator
npm run tauri:dev
```

## Verify

1. `curl -s http://127.0.0.1:54322/health` → ok
2. `curl -s http://127.0.0.1:54322/api/v1/me` → 401
3. Device token is **rejected** on `/api/v1/me` (must use session)
4. Session mint (Rust does this; manual):
   `curl -s -H "Authorization: Bearer $(cat ~/.config/xsimon-prompt-generator/device-token)" -X POST http://127.0.0.1:54322/api/v1/session`
5. Create thread, chat, stop generation, reopen history, stop tunnel → connection error

## CORS / CSP

- CORS origins: `http://localhost:8081`, `http://127.0.0.1:8081`, `http://tauri.localhost`, `https://tauri.localhost`, `tauri://localhost` (extend with `XSIMON_CORS_ORIGINS`)
- Tauri CSP: self + local backend + Vite/ipc (see `src-tauri/tauri.conf.json`)
