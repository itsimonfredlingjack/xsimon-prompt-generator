# Changelog

## 0.10.6 — Operator micro few-shots (section 8)

Concrete task traces as **tiny** operator-only examples — not full multi-turn dumps:

* Operator system prompt: port `:8000` inspect + service restart→verify spine
  (tool name `shell`; harness owns will-change text)
* Same loop named for disk / docker / find / backup / update+restart
* `docs/AGENTS.example.md`: machine-specific recipes (compose path, tar backup,
  verify commands) so the global prompt stays short
* Coding profile unchanged (no host-ops few-shots)

## 0.10.5 — Compaction atom bias (section 7)

Section 7 production patterns are mostly already in place (single-threaded loop,
risk tiers, AGENTS.md, operator verify). This release steals the one missing
compressor habit:

* **High-value atoms** (`tool_atoms.py`): path, command, exit_code, error line
* **Tier-1 receipts** keep those atoms; drop raw stdout bodies
* **Observation collapse** builds atom-biased one-liners (not first stdout line)
* **Summaries** prefer Paths / Errors / Recent commands over dialogue prose
* **Capsule shrink** drops decisions and old reads before changed paths;
  never drops `unresolved_errors` for size

No subagents, no Aider-style git engine, no always-on unrestricted coding shell.

## 0.10.4 — Context header, observation collapse, run_log (section 5)

Wire section-5 memory engineering without a freestyle STATE.md brain:

* **Runtime context** always injected on the system message: workspace, profile,
  last 3 shell receipts from the ledger
* **Observation collapse**: every 5 tool turns (and pre-measure) long older
  tool payloads become `{"observation":"…","truncated_raw":true}`
* **run_log** on completed runs appended to session `state_capsule`
  (goal → tools → verified)
* Token-threshold compaction unchanged (still primary for 8K)

## 0.10.3 — Harness risk tiers (section 4)

Three tiers **inside the harness** (not the model):

| Tier | Examples | Behavior |
|------|----------|----------|
| **auto** | `ls`, `docker ps`, `systemctl status`, `git status`, `df` | Run immediately |
| **explain-and-execute** | restarts, installs, writes, `docker run` | Harness states consequence → run (operator AUTO) |
| **hard-confirm** | sudo, mkfs, reboot, `rm -rf /`, firewall flush | User CONFIRM |

* `risk.tier` / `risk.yolo` ledger events
* `--no-hard-confirm` / `XSIMON_HARD_CONFIRM=0` / `hard_confirm = false` disables only the nuclear tier (YOLO)
* Consequence lines skip pure auto inspection; prefix Explain-and-execute / HARD-CONFIRM
* Ops guidance remains docs-only (dedicated user, rootless Docker)

## 0.10.2 — Operator prompt skeleton + AGENTS.md injection

Section 3 (system prompt): copy-adapt, not wholesale paste.

* Operator system prompt: precise host agent, MANDATORY LOOP, no hedging;
  harness still owns consequence lines (no dual “Consequential:” ceremony)
* Real tool names only (`shell`, not `run_shell`); no fictional wrappers
* **Project rules injection**: `AGENTS.md`, `.xsimon/AGENTS.md`,
  `.xsimon/rules.md`, or `CLAUDE.md` (first hit), else
  `~/.config/xsimon/AGENTS.md` — truncated, text-only
* Operator `max_no_progress_rounds` raised to **8** (matches skeleton)
* Example: `cli/docs/AGENTS.example.md`

## 0.10.1 — Minimal tool surface polish (section 2)

Keep six tools; improve reliability for 12B-class models.

* **Shell receipt contract** — model JSON always includes `command`, `cwd`,
  `exit_code`, `duration_s`, `stdout`, `stderr`; summary has `exit=` / `duration_s=`
* **Short imperative tool descriptions** for coding + operator shell
* **`list_files`**: optional `recursive` and `max_depth` (token control)
* **`grep`**: optional `search_mode` `content` | `filename`
* No renames, no extra host tools (systemctl/docker/git stay shell-composed)

## 0.10.0 — Operator profile (Canonical Core Loop)

Opt-in **operator** profile for pure host execution power. Default **coding**
profile is unchanged (safe allowlist, confirm-on-write, hard blocks).

### Profile switch

* `--profile coding|operator`, `XSIMON_PROFILE`, or top-level `profile` in TOML
* Operator banner: unrestricted host shell risk notice
* Working chrome shows `OPERATOR · HOST` (warning color)

### Host shell (operator only)

* Shell policy `host`: docker, network, installers, git mutation, bash `-lc`
* `command` string argument → `bash -lc` (pipelines/redirects)
* Short high-risk list still **CONFIRM**: sudo/privilege, mkfs/wipefs, reboot,
  `dd` to `/dev/*`, `rm -rf /`
* File tools remain workspace-scoped; shell can affect the whole machine
* Sandbox defaults to `off` under operator (user may still force `required`)
* Higher limits: 32 rounds, 48 tools, 1800s wall / shell timeout

### Harness-owned loop

* Goal open with success criteria seed
* Inspect-first nudge for actionable goals when environment unknown
* Explicit `will change:` consequence lines before auto execute
* Verify-after-act nudge after consequential tools
* Operator delta report (goal, criteria, receipts, next/done)

### Coding isolation

* Existing hard blocks, confirmations, and argv-only shell unchanged by default

## 0.9.2 — Semantic color in Signal Console

Transcript, home shell, and working header now use **prompt_toolkit style
fragments** mapped to the existing theme tokens (cyan brand, green success,
amber approval, coral error, muted labels). Content is no longer unstyled
default white in interactive mode.

* `format_cell_fragments` — single source for plain + colored cell render
* Diff `+`/`-` lines use `diff.added` / `diff.removed`
* `/theme xsimon|system|mono` still applies; `NO_COLOR` forces mono
* Sessions/events never store ANSI or FormattedText

## 0.9.1 — 1.0 research follow-through

Polish and reliability work derived from the 1.0 research pass. Default
behavior stays compatible (`tool_exposure=full`); architecture unchanged.

### Dynamic tool exposure (8K-friendly)

* Model-facing schemas filter by mode: `full` (default), `explore`, `edit`,
  `write`, `verify`, `read_only`.
* Backend registry always keeps all six tools; only the OpenAI tool list and
  system prompt list shrink.
* Config: `tool_exposure` / `XSIMON_TOOL_EXPOSURE` / `--tool-exposure`.
* Event `tools.exposure` records mode, count, and rough token estimate.
* Hidden-but-registered tools return `tool_not_exposed` without executing.

### Transcript grammar

* Semantic cell labels: `user task`, `tool timeline`, `proposed edit`,
  `proposed command`, `validation receipt`, `completion receipt`,
  `failure receipt`.
* Streaming assistant cells stay plain; incomplete fences do not show dangling
  ``` markers; closed fences still style on commit.

### Operator status line

* Working header carries dense truth: LOCAL · model · ctx · repo · branch ·
  approval · session state (width-adaptive).

### History sanitizer

* `sanitize_tool_history` repairs llama.cpp edge cases before model turns and
  on resume: empty names, non-string arguments, orphan results, unpaired
  calls (cancelled only — never success). Emits `session.history_sanitized`.

### Metrics

* `RedrawMetrics` records render / event-to-visible / input / resize samples
  with p50/p95 summaries for CI and debugging.

## 0.9.0 — xsimon Signal Console

### Presentation (Phase 9)

Transform the interactive terminal into a coherent **Signal Console** identity
without changing agent semantics, tools, permissions, sandbox, or sessions.

### Application shell (identity fix)

Empty startup is no longer a void conversation list. Before the first user
message the interactive UI shows a designed **home / idle workspace**:

* permanent top chrome (`xsimon / WORKSPACE` · LOCAL/OFFLINE);
* brand lockup mark `▰ ▱ ▰` with product name, version, and tagline;
* model · runtime · hardened workspace line;
* workspace path and optional git branch;
* starter tasks and a short tip;
* workspace context bar above the composer;
* product command footer (`/ commands · Ctrl+X actions`).

After the first real task the home surface collapses to a compact working
header with the same brand mark. System notices alone do not leave home
(no more lone `◇ ready` filling the screen).

### Visual polish

* LOCAL chip once (top chrome only); no double status.
* Section labels as `WORKSPACE` / `START A TASK` / `TIP`.
* Starters use `›` affordance — not `◇` signal grammar.
* Soft `YOU` cells (no heavy box); assistant says `xsimon`, not brand bars.
* Brand lockup reserved for home + working header.
* Single separator above composer; placeholder same-row (no layout jump).
* Human tool-group titles (`Inspecting workspace`); aligned tool verbs.
* **Tethered Relay** mascot (Phase 9.1): approved 6×13 Unicode / 6×15 ASCII
  silhouette on home; states idle / working / approval_required; measured
  terminal-cell layout (wcwidth); charset `auto|unicode|ascii`
  (`--charset`, `XSIMON_CHARSET`, `[ui] charset`); compact indicators during
  work; presentation-only (never in sessions/events/model context).

* **Signal-flow grammar** — `◇` ready · `✦` active · `├─` step · `◆` decision ·
  `✓` verified · `!` failed (ASCII fallbacks when Unicode disabled).
* **Cell model** — `committed_cells` + `active_cell` + composer + footer; only
  the active cell mutates during streaming/tool/command activity.
* **Render cache** — bounded LRU cache for committed cell fragments keyed by
  cell revision, width, theme, density, color depth, expansion, renderer version.
* **UI event queue** — worker threads enqueue lightweight updates; coalescing
  (~50 ms / ~20 redraws/s) bounds fragment-driven redraws; priority path for
  confirmations, errors, completion, and cancellation.
* **Masthead** — two-line identity (version · LOCAL · model · runtime · workspace · mode).
* **Tool timeline** — consecutive tools group into one expandable cell.
* **Transcript overlay** — `Ctrl+T` / `Ctrl+X T` for full semantic history beyond
  the live viewport bound (~1000 lines).
* **Themes** — `xsimon` (default), `system`, `mono`; honor `NO_COLOR`.
* **Density** — `comfortable` | `compact` via config and `/density`.
* **Alternate screen** — `--alternate-screen auto|always|never`.
* **Terminal title** — dynamic OSC title from semantic status (not per-token).
* **Syntax-aware finalize** — Pygments for completed fences/diffs only; streaming
  stays cheap plain text; control characters sanitized.
* **Slash commands** — `/theme`, `/density`, `/status` (local only).
* **Keyboard** — `Ctrl+X E/J/K` expand and select expandable cells.

### Unchanged

* Package name `xsimon`, command `xsimon`, six tools and schemas, confirmation
  binding, sandbox, sessions (semantic only), context budgets, plain UI path,
  release evaluation suites.

## 0.8.1 — Docker sandbox least-privilege trust boundary

### Security (PRODUCT_SECURITY_DEFECT corrections)

Phase 8.0 marked hardened mode qualified while several Docker properties were
unverified. This release hardens the Docker backend and re-qualifies only with
measured evidence:

* **Local daemon only** — remote TCP/SSH Docker contexts denied
  (`SANDBOX_REMOTE_DAEMON_DENIED`); endpoint must be a verified local unix socket.
* **Daemon trust classification** — `rootless` / `userns_remapped` / `rootful`
  reported in health, preview, receipts, and evaluation evidence (this host: rootful).
* **Non-root container user** — `--user <host_uid>:<host_gid>`; refuse UID 0.
* **Read-only rootfs** — `--read-only` plus bounded `/tmp` tmpfs.
* **No host `/etc`** — removed whole-host `/etc`, `/opt`, `/snap` binds; retain
  only toolchain RO mounts (`/usr`, `/bin`, `/sbin`, `/lib*`).
* **Pinned image identity** — resolve local image ID/digest; run with ID and
  `--pull=never`; fingerprint binds image + daemon identity + security profile.
* **Resource limits** — `pids_limit`, `memory`, `cpus`, `nofile` (defaults 256 /
  2048MiB / 2.0 / 1024).
* **Workspace ownership** — artifacts owned by invoking host UID, never root.
* Default seccomp/AppArmor retained; never `seccomp=unconfined` / privileged /
  host network / docker.sock mounts.

### Unchanged

* Six tools and schemas; confirmation; `shell=False`; release gates still apply.

## 0.8.0 — Optional OS isolation for approved shell commands

### Added

* User-controlled sandbox modes: `auto` | `required` | `off` via config, env
  (`XSIMON_SANDBOX_MODE`), and CLI (`--sandbox`).
* Backend preference: `auto` | `bwrap` | `docker` | `none` (`--sandbox-backend`,
  `XSIMON_SANDBOX_BACKEND`).
* Evidence-driven hardened backends: Bubblewrap when usable; otherwise Docker with
  `--network=none`, capability drop, selective read-only host binds, private HOME,
  and workspace bind (no image pull by product code).
* Prepared-command fingerprints bind sandbox mode, backend identity, and isolation
  policy; host vs sandboxed approvals are not interchangeable.
* Command receipts and events report whether execution was sandboxed and isolation
  capabilities; `required` fails closed with `SANDBOX_UNAVAILABLE`.
* Health/status lines summarize sandbox availability without failing llama.cpp health
  when optional auto sandbox is unavailable.
* Evaluation suite `--suite sandbox` with isolation proofs when a backend is present.

### Unchanged

* Exactly six model-visible tools and schemas (`shell` still `argv`/`cwd`/`timeout_seconds`).
* `shell=False`, classification, confirmation, workspace confinement, sessions, context.

## 0.7.3 — Runtime-aware context budgets

### Fixed

* **PRODUCT_DEFECT:** Static 8192/6400 context thresholds could classify a request
  as safe while exceeding the active llama.cpp slot context (measured 4096).
* Discover runtime context from `/slots` and `/props`; configured context is an
  upper bound only.
* Resolve effective input/output/reserve budgets so
  `max_input + max_output + emergency <= effective_context`.
* Always enforce the effective budget before model requests (not only when a
  session is bound); compact or refuse with `CONTEXT_EXHAUSTED`.
* Scale compaction thresholds to the effective max input.
* Health output reports configured / runtime / effective context safely.
* Live case `live.runtime_context_alignment` verifies clamping on the active server.

## 0.7.2 — Live evaluation harness completion

### Fixed

* Live evaluation suite no longer returns blanket `INCONCLUSIVE` when llama.cpp
  is ready; it exercises the real package against disposable workspaces with
  fingerprint/expected-action confirmation adapters.
* `ExpectedActionConfirm` eval-only adapter approves only expected mutation/command
  shapes (never a production bypass).

### Unchanged

* Six production tools and schemas; confirmation requirements; `shell=False`.

## 0.7.1 — Phase 7.1 qualification fixes

### Fixed

* Pytest `pythonpath` includes project root so `import evals` works in release tests.
* Terminal evaluation suite uses automated PTY mechanics when `openpty` is available
  even if parent stdin/stdout are not TTYs; human visual inspection remains separately
  annotated and is never implied by automated passes.
* No product tool, schema, or confirmation-bypass changes.

## 0.7.0 — Phase 7 release candidate

### Added

* Deterministic evaluation harness (`evals/`) with structured JSON/Markdown reports.
* Live and terminal evaluation suites that report `NOT_RUN` when llama.cpp or a PTY is unavailable (never fabricate pass).
* Automatic release-gate scoring (`RELEASE_QUALIFIED` / `RELEASE_NOT_QUALIFIED`).
* Packaging classifiers, sdist contents, release documentation (`SECURITY.md`, `RELEASE_CHECKLIST.md`, `THIRD_PARTY_NOTICES.md`).
* Artifact directory `.artifacts/evals/` (gitignored).

### Unchanged

* Six model-visible tools and schemas.
* Workspace security, confirmation gates, `shell=False`, sessions, compaction.

### Release status note

Package maturity is phase-aligned as **0.7.0** (not 1.0.0). Live-model and PTY
gates may remain unpassed until environmental evidence is collected.

## 0.6.0 — Phase 6 sessions & context

* Durable schema-versioned sessions with atomic save/load.
* State capsule, working context compaction, 6400-token hard input limit.
* `/save`, `/sessions`, `/compact`, `xsimon sessions`, `--resume`.

## 0.5.5 — Phase 5.5 terminal workspace

* Presentation boundary; interactive + plain renderers; composer/status/scrollback.

## 0.5.0 — Phase 5 controlled execution

* Structured `argv` tool (`shell` name, not OS shell).

## 0.4.0 — Phase 4 mutations

* `edit_file` / `write_file` with confirmation, `/diff`, `/undo`.

## Earlier

* Phases 1–3: chat, read tools, workspace security.
