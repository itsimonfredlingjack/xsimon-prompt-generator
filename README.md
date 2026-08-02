# xsimon Agent

Local single-user desktop agent:

**Fedora Tauri app → SSH tunnel → Ubuntu backend (SQLite + Gemma + MCP)**

No cloud accounts. No Supabase.

## Architecture

| Layer | Role |
|-------|------|
| Fedora Tauri | Desktop UI; reads device credential from `~/.config/xsimon-agent/device-token` |
| SSH tunnel | `ssh -L 127.0.0.1:54321:127.0.0.1:54321 agenntserver` |
| Ubuntu backend | Deno server on `:54321` — REST `/api/v1/*`, streaming `/functions/v1/*` |
| SQLite | `~/.local/share/xsimon-agent/xsimon.db` (WAL) |
| Gemma | llama-server OpenAI-compatible API (e.g. `:8000`) |
| MCP | Optional toolbelt via `MCP_TOOLBELT_*` env |

## Setup

### 1. Shared device credential

On **one** machine:

```bash
node scripts/setup-device-credential.mjs
```

Copy `~/.config/xsimon-agent/device-token` to the other host (same path, mode `600`).

### 2. Ubuntu backend

```bash
cd backend
cp .env.example .env.local
# edit LM_STUDIO_BASE_URL, LM_STUDIO_MODEL, MCP_*, etc.
# ensure XSIMON_DEVICE_TOKEN or device-token file is present
deno task start
# or from repo root:
npm run backend:serve
```

### 3. Fedora desktop

```bash
# tunnel
ssh -N -L 127.0.0.1:54321:127.0.0.1:54321 agenntserver

# app
cp .env.example .env   # VITE_FUNCTIONS_URL / VITE_API_URL → 127.0.0.1:54321
npm install
npm run tauri:dev
```

## Scripts

| Command | Purpose |
|---------|---------|
| `npm run backend:serve` | Start Ubuntu/local Deno backend |
| `npm run functions:stop` | Stop backend processes |
| `npm run tauri:dev` | Fedora desktop shell |
| `npm test` | Frontend unit tests |
| `cd backend && deno task test` | Backend + migration tests |

## Security

- Device credential is **not** in Vite env, source, or the frontend bundle.
- Tauri reads it at runtime and attaches `Authorization: Bearer …`.
- Backend rejects unauthenticated requests.
- Never log the credential.
