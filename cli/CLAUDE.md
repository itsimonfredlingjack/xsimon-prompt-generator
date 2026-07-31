# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

`cli/` is **xsimon Signal Console** — a self-contained Python 3.12 package (`xsimon`,
entry point `xsimon.cli:main`) that drives a local llama.cpp OpenAI-compatible
server as a coding/ops agent with a prompt_toolkit terminal UI. ~27k lines of
`src/`, 750+ tests, no runtime dependency on the rest of the repo.

**This subtree is not the Tauri app.** The parent `../CLAUDE.md` (bun, ESLint,
shadcn, Supabase reviewers) describes `../src/` and does not apply here. The
repo's PostToolUse ESLint hook only matches `.ts`/`.tsx`, so it no-ops on Python.

Dependencies are deliberately tiny: `httpx`, `prompt_toolkit`, `pygments`,
`wcwidth`, `platformdirs`. No LLM SDK, no MCP, no subagents, no cloud.

## Commands

```bash
cd cli
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"     # uv works too, but uv.lock is untracked — pip is the documented path

pytest -q                                  # full suite, ~25s
pytest tests/test_permissions.py -q        # one file
pytest tests/test_agent.py::test_name -q   # one test
pytest -q -k "sandbox and not docker"      # by expression
ruff check . && ruff check . --fix
python -m compileall src
```

`pyproject.toml` sets `pythonpath = ["src", "."]`, so `import xsimon` and
`import evals` work without installing.

### Evals and release gates

Evals are a separate harness from pytest — they produce release evidence, not
unit assertions. Reports land in `.artifacts/evals/` (gitignored).

```bash
python evals/runner.py --suite deterministic   # offline, always runnable
python evals/runner.py --suite live --runs 5   # needs a running llama.cpp server
python evals/runner.py --suite terminal        # PTY acceptance
python evals/runner.py --suite sandbox         # needs bwrap or docker
python evals/runner.py --suite all --runs 5 --fail-on-gate
```

`RELEASE_CHECKLIST.md` is the authority: implementation-complete ≠
release-qualified. A gate that was never run counts as failing.

### Running it

```bash
xsimon --health                  # probe server, context budget, sandbox status
xsimon -p "..."                  # one-shot, plain rendering
xsimon                           # interactive Signal Console (coding profile)
xsimon --profile operator        # host shell + inspect→act→verify loop
xsimon --ui plain                # bypass prompt_toolkit when debugging
xsimon sessions / --resume sess_…
```

Default endpoint `http://localhost:8000/v1`. The local `~/llama-cpp` docker
stack is the intended target.

## Architecture

### Execution pipeline

```
cli.py         argparse → load_config → LlamaClient → one-shot | run_repl
repl.py        REPL + slash commands; owns the interactive/plain fork
agent.py       bounded multi-round loop: model call → tool calls → results
tools/         registry.py dispatches the six model-visible tools
editing.py     MutationService — prepare/apply/journal/undo for edit_file, write_file
execution.py   ExecutionService — prepare/classify/run for shell
permissions.py PermissionEngine — AUTO | CONFIRM | BLOCK, grants, confirmation IDs
sandbox.py     optional bwrap/docker isolation for approved commands
```

**The key non-obvious design: tool dispatch is two-stage.**
`ToolRegistry.execute()` returns `ToolResult | PreparedMutation | PreparedCommand`.
Read tools (`list_files`, `read_file`, `grep`) return a finished `ToolResult`.
Writes and shell return a *prepared, not-yet-applied* object; `Agent` then runs
permission evaluation → risk tiering → confirmation → apply/run. A prepared
object carries a fingerprint, and confirmation IDs bind to that fingerprint, so
a preview can never silently execute something else. When adding behavior to
writes or shell, put it in the prepare/apply split — not in the tool module.

### Layered gating on a shell command

Four independent layers, each of which can stop execution:

1. `command_policy.py` — deterministic argv classification (`CommandClass`,
   allowlists, blocked execs, argv shape/timeout limits). Never model-supplied.
   `strict` mode (coding) vs `host` mode (operator).
2. `risk.py` — harness-owned tiers: `auto` (inspection) / `explain_execute`
   (writes, restarts, installs) / `hard_confirm` (sudo, mkfs, reboot, `rm -rf /`).
   `--no-hard-confirm` downgrades only the nuclear tier and still logs `risk.yolo`.
3. `permissions.py` — category policy (`DEFAULT_POLICY` vs `OPERATOR_POLICY`)
   plus hard blocks that config, grants, and confirmations cannot weaken.
4. `sandbox.py` — bwrap/docker plan for approved commands; `required` fails
   closed, `auto` falls back to honest non-isolated host execution.

### Profiles

`profile.py` resolves `coding` (default) or `operator` into a `ProfilePresets`
bundle that seeds agent limits, permission policy, hard-block set, shell policy,
and sandbox default in one place. Adding a profile-dependent behavior almost
always means adding a field to `ProfilePresets`, not branching on the profile
enum at the call site.

| | coding | operator |
|---|---|---|
| shell | argv array, `shell=False`, allowlist | full host, `bash -lc` via `command` |
| writes | CONFIRM | AUTO |
| hard blocks | delete/network/install/docker/privilege/secrets | secrets only |
| limits | 8 rounds / 12 tools / 300s | 32 / 48 / 1800s |
| sandbox default | auto | off |

Operator is opt-in only (`--profile operator`, `XSIMON_PROFILE`, or `profile` in TOML).

### Presentation boundary

This is the invariant the UI layer is built around: **core emits semantic facts;
renderers own all terminal I/O; presentation state is never authority.**

```
core → EventLedger (append-only, redacted, authoritative)
     → PresentationSink protocol  (ui/contracts.py)
     → InteractivePresentation | PlainPresentation
       → ui/queue.py   worker threads enqueue, UI thread coalesces
       → ui/state.py   reduce_event() → UIState { committed_cells, active_cell }
       → ui/cells.py   Cell view models — plain Python, no ANSI
       → ui/presentation.py → infer PresentationKind
       → ui/cell_renderers.py + renderables.py + theme.py → style fragments
       → ui/wrap.py       word-aware prose wrap; char-level code wrap
       → ui/markdown.py   headings / lists / strong / inline code → styled spans
       → ui/codeframe.py  contained code block (rail + tint + language chip)
```

Text is pre-wrapped rather than left to `Window(wrap_lines=True)`, which breaks
at the character boundary and splits words. `width` is resolved live from
`app.output.get_size()` by `_refresh_terminal_width()` each render pass, then
threads → `format_*_fragments` → `RenderContext.width`. **`width=0` means
"don't wrap"** and is the default, so plain renderers and tests are unaffected.

Four rules that are easy to break:

- **Streaming and finalized renders must emit identical text.** `render_assistant_streaming`
  and `finalize_markdown_fragments` both frame code and both shape prose through
  `ui/markdown.py`; if they disagree by one column the transcript reflows the
  instant a response completes. An in-progress fence gets the rail only — the
  chip and rule shrink to content, so emitting them mid-stream would make them
  jitter on every longer line.
- **Colour is never the sole carrier of meaning.** At `DEPTH_4_BIT` prompt_toolkit
  collapses a subtle tint to flat black; at `DEPTH_1_BIT` it strips colour. The
  rail glyph, indent, and the diff's `[+]`/`[-]` badges are load-bearing; the
  tint is enhancement. `code.*` tokens carry `bg:` in the theme values rather
  than composing a second class at render time, so fragments keep plain class
  names that callers can match on.
- **A markdown marker may only be dropped when something else carries it.**
  `###` and `**` go, because `md.heading` / `md.strong` are bold and bold is an
  SGR attribute that survives every colour depth (a theme test enforces this).
  Inline code keeps its backticks: its tint is the only other signal and it
  vanishes at low depth. Single `*`/`_` emphasis is not parsed at all — `_`
  occurs inside ordinary identifiers.
- **Never add a bare style key that is also a namespace prefix.** prompt_toolkit
  resolves `class:` names hierarchically, so a rule for `status` also applies to
  `status.success` / `.warning` / `.error`. A legacy `"status": footer` alias
  (`footer` is `"reverse"`) silently rendered every ✓ / ◆ / ✗ row in the
  transcript as a reversed slab of solid colour. `test_theme_fragments.py`
  enforces this for all three themes; the same trap exists for `code`, `text`,
  `diff`, `border`, `surface` and `md`.
- **The transcript is exchanges, not events.** `renderables.is_turn_cell()`
  splits speaker cells (user / assistant / system notice) from the work a turn
  produced. Speakers hold column 0; work is indented `TURN_WORK_INDENT` and
  packed with a single newline so a turn reads as one block. Cell headers all go
  through `cell_renderers._header()` — «mark noun · subject · evidence» — so a
  new renderer cannot invent a sixth header shape. The mark carries the status:
  `_evidence()` drops a success word the ✓ already delivered, while `✗` is shared
  by failed/cancelled/stale and those keep their word.

Only `active_cell` mutates during streaming; committed cells are immutable and
render-cached (`ui/cache.py`). Cells may hold semantic *refs* but never ANSI,
`FormattedText`, or model authority. Reporting (`reporting.py`) derives change
and validation reports from the ledger, not from what the model claimed.

`ConfirmationPort` is separate from `PresentationSink` — a renderer answering a
confirmation must never reconstruct the action, only choose approve/deny/cancel/grant.

### Context and sessions

Built for an 8K context window; that constraint drives most of `context.py`.

- `context.py` — `ContextBudget` (configured) reconciled against llama.cpp
  `/props` and `/slots` into an `EffectiveBudget`; runtime wins. Compaction is
  tiered by token thresholds: receipts → summary → collapse. The **state capsule**
  is authoritative; the narrative summary is not, and is validated against the
  capsule.
- `tool_atoms.py` — extracts high-value atoms (path, command, exit_code, first
  error line) so compaction keeps evidence and drops stdout bodies.
- `runtime_context.py` — injects cwd/profile/recent-shell-receipts into the
  system message; collapses fat old tool payloads every N turns.
- `session.py` / `session_runtime.py` — durable JSON in the user state dir
  (`platformdirs` / `XSIMON_SESSIONS_DIR`), schema-versioned, atomic, private
  perms. Sessions store **semantic history only** — never API keys, grants,
  confirmation authority, themes, or render caches. On resume, pending actions
  are revalidation-only.
- `prompts.py` + `project_rules.py` — system prompt per profile, plus workspace
  `AGENTS.md` (or `.xsimon/AGENTS.md`, `.xsimon/rules.md`, `CLAUDE.md`; else
  `~/.config/xsimon/AGENTS.md`) injected truncated and text-only.

### Configuration

`config.py` precedence, highest first: CLI → `XSIMON_*` env → workspace
`.xsimon.toml` → `~/.config/xsimon/config.toml` → defaults. Config objects are
frozen dataclasses; overrides go through `replace()`.

Adding a setting means touching all of: the `Config` sub-dataclass, its
`VALID_*` frozenset, `_parse_*_section`, `load_env_overrides`, the argparse flag
in `cli.py`, and the `_cli_overrides` mapping. `allow_external_reads` is forced
`False` regardless of input — that is a hard invariant, not a default.

## Invariants — do not break these

These are enforced by tests, by `RELEASE_CHECKLIST.md`, and by
`SECURITY.md`/`THREAT_MODEL.md`. Changing one is a product decision, not a refactor.

- **Six model-visible tools**, frozen: `list_files`, `read_file`, `grep`,
  `edit_file`, `write_file`, `shell`. `registry.FORBIDDEN_TOOL_NAMES` rejects
  registering `bash`, `delete_file`, `docker`, `git`, `install`, `sudo`, etc. at
  construction time. `--tool-exposure` shrinks what the *model* sees; the backend
  registry never changes.
- **No `--yes` / `--force` / accept-all bypass** in production paths. Test
  confirmation adapters live in `evals/isolation.py` and must not become one.
- **Hard blocks cannot be weakened** by config, grants, or confirmation IDs.
- **File tools stay workspace-scoped in both profiles.** `workspace.py` is the
  sole authority for repository-content access (traversal, symlink escape,
  sensitive-path denial). Operator widens *shell*, never file tools.
- **Presentation is never authority** for permissions, validation, or reporting.
- **Sessions never persist** ANSI, API keys, grants, or presentation state.
- **Secrets are redacted at ledger-append time** (`redaction.py`), not at print time.
- Validation/success claims must come from tool receipts and exit codes.

## Conventions

- Python 3.12 only. `from __future__ import annotations` at the top of every
  module; `X | None` unions; `StrEnum` for closed vocabularies;
  `@dataclass(frozen=True, slots=True)` for value objects and `@dataclass` for
  mutable state.
- ruff: line length 100, rules `E,F,I,W,UP`, `target-version = py312`.
- Module docstrings carry the design contract and a phase tag (`Phase 5`,
  `section 4`). The phase numbers are historical build order — useful for
  reading `CHANGELOG.md` alongside a module, not a live roadmap.
- Errors subclass `XsimonError` and carry a class-level `exit_code` mirroring the
  constants in `exit_codes.py`; `cli.main` is the single place that translates
  them to a process exit status.
- Tests use `pytest-httpserver` with SSE builders in `tests/helpers.py`
  (`sse_chat_body`, `sse_tool_call_body`, `expect_chat_stream`) — a fake
  local OpenAI-compatible server, so agent tests are deterministic and need no
  llama.cpp server or outbound network.

## Gotchas

- `ruff check .` is **clean — keep it that way.** Note that `prompts.py` and the
  `description` fields in `tools/*.py` are model-facing text: wrap long lines
  with a trailing `\` inside the prompt templates, or implicit string
  concatenation inside schema dicts, so the rendered string stays byte-identical.
  Reflowing them as if they were ordinary code silently changes the prompt.
- `live`, `terminal`, and `sandbox` eval suites need external state (a running
  server, a PTY, bwrap/docker). Only `deterministic` is unconditionally runnable.
- `xsimon --ui plain` is the fastest way to debug agent behavior without the
  prompt_toolkit render loop in the way.
- The interactive UI runs the agent on a worker thread and marshals updates
  through `ui/queue.py`. Anything touching `UIState` from a non-UI thread is a bug.
- `dist/`, `.artifacts/`, `.venv/` are gitignored; `uv.lock` is untracked.
