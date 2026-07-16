# Changelog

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
