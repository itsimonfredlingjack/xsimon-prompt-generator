# xsimon Agent

Two surfaces share this repository:

| Surface | Purpose |
|---------|---------|
| **Desktop** (this branch’s focus) | Single-user Fedora Tauri app ↔ Ubuntu private backend |
| **CLI** (`cli/**`) | Separate command-line tooling — see `cli/` for its own docs and layout |

Do not conflate them: desktop no longer uses Supabase; the CLI is unchanged by the desktop architecture work.

---

## Desktop architecture

```
Fedora Tauri (webview + Rust shell)
  │  short-lived session token only (never the device credential)
  ▼
SSH tunnel  127.0.0.1:54321 → Ubuntu :54321
  ▼
Ubuntu Deno backend
  ├── /api/v1/*            REST (SQLite)
  ├── /api/v1/session      device credential → session (Rust only)
  ├── /functions/v1/chat   streaming UI messages → Gemma
  └── SQLite WAL + optional MCP + llama-server
```

### Credentials

| Secret | Where it lives |
|--------|----------------|
| **Device credential** | `~/.config/xsimon-agent/device-token` on Fedora **and** Ubuntu (mode `600`). Read only by Rust (desktop) and the Deno backend. **Never** returned to or stored in the webview/JS. |
| **Session token** | Short-lived; minted via `POST /api/v1/session` using the device credential. Webview uses only this for API and stream calls. |

Generate once:

```bash
node scripts/setup-device-credential.mjs
# copy the same file to the other host, chmod 600
```

### Ubuntu backend

```bash
cd backend
cp .env.example .env.local
# LM_STUDIO_BASE_URL, LM_STUDIO_MODEL, optional MCP_TOOLBELT_*
# Device token: file or XSIMON_DEVICE_TOKEN
npm run backend:serve   # from repo root
# or: cd backend && deno task start
```

Database: `~/.local/share/xsimon-agent/xsimon.db` (override with `XSIMON_DB_PATH`).

### Fedora desktop

```bash
ssh -N -L 127.0.0.1:54321:127.0.0.1:54321 agenntserver
cp .env.example .env   # VITE_API_URL / VITE_FUNCTIONS_URL → http://127.0.0.1:54321
npm install
npm run tauri:dev
```

App opens the workspace when a session can be minted (no cloud login).

### Security notes (desktop)

- Tauri CSP restricts script/connect targets to self + local backend + Vite/ipc.
- Backend CORS allows only localhost Vite ports and Tauri origins (no `*`).
- Session tokens always include an accurate `expires_at`. On any **401**, the shell remints once via Rust and retries the request (no retry loops). Backend restart / webview reload recover without restarting the OS app.
- REST filters, order, and body keys are allowlisted per resource (unknown identifiers → 400).
- UI **Stop** aborts the client stream and calls `/api/v1/chat/cancel` so upstream Gemma generation is aborted (registered before MCP setup).
- MCP: if `MCP_TOOLBELT_URL` is unset and no user MCP servers exist, the UI reports that tools are unavailable (no fake tools).

### Desktop scripts

| Command | Purpose |
|---------|---------|
| `npm run backend:serve` | Start Deno backend |
| `npm run functions:stop` | Stop backend processes |
| `npm run tauri:dev` | Native desktop shell |
| `npm test` | Frontend unit tests |
| `cd backend && deno task test` | Backend unit + contract tests |

---

## CLI surface

The `cli/**` tree is a separate product surface. This desktop refactor does **not** modify CLI code or its dependencies. Refer to files under `cli/` for CLI setup, commands, and documentation.
