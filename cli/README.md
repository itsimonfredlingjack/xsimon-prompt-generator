# xsimon CLI (Phase 7 — 0.7.0)

Local llama.cpp agent CLI for a single operator: chat, read tools, approval-gated
edits, controlled validation commands, sessions, and context compaction.

**Package version `0.8.0` adds optional OS isolation for approved shell commands.**
Release qualification requires evidence from deterministic, live, terminal, and
packaging gates. Missing live llama.cpp or PTY evidence means
`RELEASE_NOT_QUALIFIED` even when implementation is complete.

## Features

* one-shot and interactive modes (`--ui auto|interactive|plain`)
* tools: `list_files`, `read_file`, `grep`, `edit_file`, `write_file`, `shell`
* `shell` is **structured argv**, `shell=False` — not an OS shell
* workspace confinement and sensitive-path blocks
* mutation and command confirmation (no production `--yes`)
* sessions: `/save`, `/sessions`, `--resume`, `xsimon sessions`
* context compaction: `/compact` (full transcript preserved)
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
xsimon                               # interactive REPL
xsimon --ui plain
xsimon sessions
xsimon --resume sess_…
```

### Slash commands

`/help` `/health` `/diff` `/undo` `/mode [agent|chat]` `/save` `/sessions` `/compact` `/quit`

### Keyboard (interactive UI)

| Binding | Action |
|---------|--------|
| Ctrl+C | Cancel / idle exit |
| Ctrl+X H | Help |
| Ctrl+X M | Toggle agent/chat |
| Ctrl+X D | Diff |
| Ctrl+X U | Undo |
| Ctrl+X Q | Quit while idle |

## Configuration

Precedence: CLI → `XSIMON_*` env → workspace `.xsimon.toml` → user config → defaults.

Default endpoint: `http://localhost:8000/v1`

```toml
[model]
tool_mode = "native_with_fallback"
context_window = 8192
max_output_tokens = 768

[workspace]
follow_internal_symlinks = true
allow_external_reads = false

[ui]
mode = "auto"

[session]
autosave = true

[context]
max_input_tokens = 6400
target_input_tokens = 5800
```

Sessions: user state directory (`platformdirs` / `XDG_STATE_HOME` / `XSIMON_SESSIONS_DIR`).

## Evaluation & release gates

```bash
python evals/runner.py --suite deterministic
python evals/runner.py --suite live --runs 5
python evals/runner.py --suite terminal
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

## Development

```bash
pytest -q
ruff check .
python -m compileall src
python evals/runner.py --suite deterministic
```

## License

MIT. Third-party notices: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
