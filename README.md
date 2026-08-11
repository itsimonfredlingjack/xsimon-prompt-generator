# xsimon Prompt Generator

Desktop app that takes unstructured text and half-formed ideas — notes, dictated
speech, rough sketches of intent — and turns them into well-formed AI prompts.

It structures content into **role**, **context**, **instructions**, **examples**, and
**output format**; suggests missing terminology (especially for **code** and **visual
design**); lets you edit sections independently; and keeps nondestructive **versions**.
Creative suggestions are always shown for accept/reject — never applied silently.

This is a **standalone sibling** of `xsimon-agent`, not a fork you keep in sync. Same
general stack pattern, separate product: own config paths, own ports, own database.

More design notes and the phased plan live in `docs/prompt-builder/` if you want
background; you do not need that folder to run the app.

## How the pieces connect

```
Fedora desktop                     Ubuntu server
─────────────────                  ──────────────────────────────
Tauri shell                        Deno backend  (:54322)
  Rust + React webview               REST + SQLite
  reads device credential            mints short session tokens
         │                           │
         │  SSH tunnel               │
         └─ 127.0.0.1:54322 ─────────┘
                                     │
                                     ▼
                                   llama-server (:8000)
                                   Gemma 4 12B, n_ctx 16384
```

| Thing | This app | xsimon-agent (do not collide) |
|-------|----------|-------------------------------|
| Backend port | **54322** | 54321 |
| Vite / Tauri dev | **8081** | 8080 |
| Config | `~/.config/xsimon-prompt-generator/` | `~/.config/xsimon-agent/` |
| Database | `~/.local/share/xsimon-prompt-generator/xsimon.db` | agent share dir |

The webview never sees the long-lived device credential — only short session tokens
from `POST /api/v1/session`.

## Getting started

### 1. Device credential (both machines)

```bash
node scripts/setup-device-credential.mjs
# install the same file on Fedora and Ubuntu:
#   ~/.config/xsimon-prompt-generator/device-token
# chmod 600
```

### 2. llama-server on Ubuntu (port 8000)

Gemma 4 12B GGUF via llama.cpp. Model id is discovered from `GET /v1/models`.

```bash
llama-server \
  -m /path/to/gemma-4-12b-it-UD-Q4_K_XL.gguf \
  --host 127.0.0.1 --port 8000 \
  -c 16384 -ngl 99 --cache-type-k q8_0 --cache-type-v q8_0
```

(`--mmproj` is omitted so 16k context fits in ~12 GB VRAM.)

### 3. Deno backend on Ubuntu (port 54322)

```bash
cd backend
cp .env.example .env.local
# PORT=54322
# LLAMA_SERVER_BASE_URL=http://127.0.0.1:8000/v1
# device token file or XSIMON_DEVICE_TOKEN
```

From repo root: `npm run backend:serve`  
Or: `cd backend && deno task start`

### 4. Fedora desktop

```bash
# one-time build dependencies
npm run fedora:setup          # scripts/fedora-setup.sh
# or: bash scripts/fedora-setup.sh

ssh -N -L 127.0.0.1:54322:127.0.0.1:54322 <ubuntu-host>

cp .env.example .env          # VITE_API_URL / VITE_FUNCTIONS_URL → http://127.0.0.1:54322
npm install
npm run tauri:dev             # WEBKIT_DISABLE_DMABUF_RENDERER=1
```

Packages: `npm run tauri:build` → deb / rpm / appimage.

## Using the app

1. Paste or dictate raw notes → **Build** (intent + compose).
2. Edit any section; lock ones you do not want rewritten.
3. **Suggest** for terminology/style proposals — accept or reject each.
4. **Library** — search/tag saved prompts; **Copy clean** / **Export .md** give plain
   markdown without UI chrome.
5. **Stop** aborts the in-flight generation on the backend.

## Useful commands

| Command | Purpose |
|---------|---------|
| `npm run fedora:setup` | Install Fedora Tauri build deps |
| `npm run backend:serve` | Start Deno backend |
| `npm run tauri:dev` | Run desktop shell |
| `npm run tauri:build` | Build deb/rpm/appimage |
| `npm run llama:server` | Check llama-server reachability |
| `npm test` | Frontend unit tests |
| `cd backend && deno task test` | Backend tests |

## Further reading

- `docs/prompt-builder/` — product brief and phase decisions  
- `docs/SETUP-GUIDE.md` — longer desktop setup / verify checklist  
- `cli/` — separate CLI surface; not part of this desktop app
