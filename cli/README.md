# xsimon Signal Console (0.10.3)

Local llama.cpp agent CLI for a single operator: chat, read tools, approval-gated
edits, controlled validation commands, sessions, context compaction, optional
Docker sandbox isolation, and a high-performance **Signal Console** terminal UI.

**Package version `0.10.3`**: six-tool surface, operator host loop, shell receipts,
AGENTS.md injection, and harness **risk tiers** (auto / explain-and-execute /
hard-confirm). Opt-in `--profile operator`. Default **coding**. Themes: `/theme`.

```bash
xsimon --profile operator                 # hard-confirm ON for nuclear ops
xsimon --profile operator --no-hard-confirm   # YOLO nuclear tier only
```

Put project ops rules in workspace `AGENTS.md` (see `docs/AGENTS.example.md`).

## Features

* **Signal Console** interactive workspace (`--ui auto|interactive|plain`)
* signal-flow grammar: ready · active · step · decision · verified · failed
* tools: `list_files`, `read_file`, `grep`, `edit_file`, `write_file`, `shell`
* **profiles**: `--profile coding` (default) | `operator` (host power + core loop)
* **tool exposure modes** for 8K budgets: `--tool-exposure full|explore|edit|write|verify|read_only`
* coding: `shell` is **structured argv**, `shell=False` — not an OS shell
* operator: host shell via `argv` or `command` (`bash -lc`); high-risk still confirms
* workspace confinement and sensitive-path blocks (file tools always workspace-scoped)
* mutation and command confirmation in coding mode (no production `--yes`)
* sessions: `/save`, `/sessions`, `--resume`, `xsimon sessions`
* context compaction: `/compact` (full transcript preserved)
* optional least-privilege Docker / bwrap sandbox for approved shell commands
* evaluation harness: `python evals/runner.py`

## Install (development)

```bash
cd cli
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

## Install (wheel)

```bash
cd cli
python -m build
python3.12 -m venv /tmp/xsimon-clean
/tmp/xsimon-clean/bin/pip install dist/xsimon-*.whl
/tmp/xsimon-clean/bin/xsimon --version
```

## Usage

```bash
xsimon --help
xsimon --version
xsimon --health
xsimon -p "Hello"                    # agent one-shot (plain UI)
xsimon --no-agent -p "Hello"         # plain chat
xsimon                               # interactive Signal Console (coding profile)
xsimon --profile operator            # host shell + inspect→act→verify loop
xsimon --ui plain
xsimon --theme mono --density compact
xsimon --alternate-screen never
xsimon --animations off
xsimon sessions
xsimon --resume sess_…
```

### Profiles

| Profile | When | Shell | Approvals |
|---------|------|-------|-----------|
| `coding` (default) | Everyday repo work | Argv allowlist only | Writes/shell confirm |
| `operator` | Trusted host ops | Full host (`bash -lc`, docker, install, network) | Auto except high-risk (sudo, disk wipe, reboot, …) |

Operator is **opt-in only**. Env: `XSIMON_PROFILE=operator`. Config: `profile = "operator"`.

### Slash commands

`/help` `/health` `/status` `/diff` `/undo` `/mode [agent|chat]`  
`/theme [list|xsimon|system|mono]` `/density compact|comfortable`  
`/save` `/sessions` `/compact` `/quit`

### Keyboard (Signal Console)

| Binding | Action |
|---------|--------|
| Ctrl+C | Cancel / idle exit |
| Ctrl+T | Transcript overlay |
| Ctrl+X H | Help |
| Ctrl+X M | Toggle agent/chat |
| Ctrl+X D | Diff |
| Ctrl+X U | Undo |
| Ctrl+X E | Expand/collapse selected cell |
| Ctrl+X J / K | Next / previous expandable cell |
| Ctrl+X T | Transcript overlay |
| Ctrl+X Q | Quit while idle |

### Presentation model

```text
HOME / IDLE WORKSPACE   → designed product shell before first task
committed_cells         → immutable semantic view models (cached render)
active_cell             → only this mutates during streaming/tools/commands
workspace bar           → path · branch · mode above composer
composer                → branded input (stable under stream)
footer                  → / commands · Ctrl+X · mode · status
```

On first open, xsimon shows a **home shell** with brand lockup, model,
workspace, starter tasks, and the **Tethered Relay** mascot — not an empty
transcript. After the first real user task it collapses to a compact working
header; the full mascot stays on home only.

Charset: `--charset auto|unicode|ascii` or `[ui] charset` / `XSIMON_CHARSET`.
See [docs/tethered-relay.md](docs/tethered-relay.md).

## Configuration

Precedence: CLI → `XSIMON_*` env → workspace `.xsimon.toml` → user config → defaults.

Default endpoint: `http://localhost:8000/v1`

```toml
[model]
tool_mode = "native_with_fallback"
tool_exposure = "full"  # full | explore | edit | write | verify | read_only
context_window = 8192
max_output_tokens = 768

[workspace]
follow_internal_symlinks = true
allow_external_reads = false

[ui]
mode = "auto"
theme = "xsimon"
density = "comfortable"
animations = "auto"
alternate_screen = "auto"
terminal_title = true
live_history_lines = 1000
redraw_interval_ms = 50

[session]
autosave = true

[context]
max_input_tokens = 6400
target_input_tokens = 5800

[sandbox]
mode = "auto"
backend = "auto"
```

Sessions: user state directory (`platformdirs` / `XDG_STATE_HOME` / `XSIMON_SESSIONS_DIR`).
Sessions store **semantic** history only — never render caches, themes, or spinners.

## Evaluation & release gates

```bash
python evals/runner.py --suite deterministic
python evals/runner.py --suite live --runs 5
python evals/runner.py --suite terminal
python evals/runner.py --suite sandbox
python evals/runner.py --suite all --runs 5
```

Reports: `cli/.artifacts/evals/` (gitignored).

See [RELEASE_CHECKLIST.md](RELEASE_CHECKLIST.md), [SECURITY.md](SECURITY.md),
[THREAT_MODEL.md](THREAT_MODEL.md).

## Safety boundaries (short)

* No unrestricted shell, install, Docker, or network tools as product capabilities.
* Confirmed `shell` commands may still run **project code**.
* Not a kernel sandbox.
* No cloud defaults; no auto-start of Docker or Whisper management.
* Presentation state is never authority for permissions or validation.

## Development

```bash
pytest -q
ruff check .
python -m compileall src
```
