# xsimon CLI threat model

## Trust model

The CLI operates under a **trusted single-user** local model. The operator is
assumed to control the machine, the active workspace, and the local llama.cpp
server.

### Profiles (0.10+)

| Profile | Trust assumption |
|---------|------------------|
| **coding** (default) | Same as prior releases: confined workspace tools, allowlisted shell, hard blocks for network/install/docker/privilege, confirm on write/shell. |
| **operator** (opt-in) | Full host trust. Shell may run arbitrary host commands (`bash -lc`, docker, package installers, network tools). Only a short high-risk list requires confirmation. File tools remain workspace-scoped; shell is the escape hatch. **Never enable by default.** |

Selecting operator is an explicit acceptance of machine-wide blast radius. The
harness shows a risk banner and `OPERATOR · HOST` chrome so the mode is never silent.

## Application controls

### Workspace (Phase 3+)

* one canonical workspace root and stable identity;
* rejection of absolute paths and parent-traversal components from tools;
* component-aware containment (not string-prefix matching);
* ignored-directory omission (e.g. `.git`, `node_modules`, `.venv`);
* sensitive-path hard blocks (e.g. `.env`, keys, cloud credential dirs);
* external symlink targets blocked;
* optional internal symlink following (`follow_internal_symlinks`);
* typed permission decisions: `AUTO` / `CONFIRM` / `BLOCK`;
* process-lifetime grants and pending confirmation IDs;
* secret redaction before events, model-visible errors, tool content, and sessions;
* append-only **in-memory** semantic events (JSONL-compatible).

### Mutations (Phase 4)

* `edit_file` / `write_file` prepare then apply only after CLI approval;
* atomic replace/create via `Workspace` only;
* hash-protected **process-lifetime** undo (not durable across restart).

### Commands (Phase 5 / operator host policy)

**Coding (default):**

* Model-facing name `shell`, execution with `shell=False` and structured `argv`;
* deterministic classification; hard-blocked families cannot be approved;
* confirmation-gated by default; narrow grants bind fingerprints;
* minimized child environment; isolated temporary HOME;
* cwd and path arguments workspace-confined;
* bounded output and timeouts; process-group termination best-effort;
* **Confirmed** repo tests still execute **repository-controlled code**.

**Operator (`--profile operator`):**

* Host policy allows shell interpreters, network, install, docker, git mutation;
* optional `command` string runs as `bash -lc` (still subprocess argv, not Python `shell=True`);
* **Risk tiers (harness):** auto inspection; explain-and-execute for state changes;
  hard-confirm for sudo/wipe/reboot/firewall flush (`--no-hard-confirm` = YOLO that tier only);
* sandbox defaults to `off` (user may set `required`);
* harness loop: inspect-first, consequence line, verify-after-act, delta report.

### Command isolation (Phase 8 / 8.1)

* User-controlled `sandbox.mode`: `auto` | `required` | `off` (never model-selected);
* hardened backend when available (preference: Bubblewrap, then **local** Docker only);
* Docker hardened profile (Phase 8.1):
  * local unix daemon only (`SANDBOX_REMOTE_DAEMON_DENIED` otherwise);
  * daemon trust class reported (`rootless` / `userns_remapped` / `rootful`);
  * non-root `--user host_uid:host_gid`;
  * `--read-only` rootfs + bounded `/tmp` tmpfs;
  * **no host `/etc`** (or `/home`, `/run`, docker.sock, session/credential sockets);
  * toolchain RO mounts only (`/usr`, `/bin`, `/sbin`, `/lib*`) when needed;
  * image resolved by ID/digest with `--pull=never`;
  * `--cap-drop ALL`, `no-new-privileges`, default seccomp/AppArmor retained;
  * resource limits: pids / memory / cpus / nofile;
* fingerprints bind daemon identity, image ID/digest, user, rootfs mode, mounts,
  network mode, caps, security opts, limits, and sandbox mode;
* `required` fails closed (`SANDBOX_UNAVAILABLE` / remote denied); `auto` host fallback
  is explicit and never labeled sandboxed.

### Presentation (Phase 5.5)

* Core modules do not own terminal I/O;
* semantic events never store ANSI or renderer state.

### Sessions & context (Phase 6)

* durable sessions in user state directory; atomic save; schema versioning;
* no API keys, grants, or presentation state in session files;
* pending actions revalidated after resume; no auto-execution;
* state capsule authoritative over narrative summary;
* hard composed input budget (6400 tokens) with `CONTEXT_EXHAUSTED`.

### Evaluation (Phase 7)

* disposable workspaces for mutating evals;
* test-only confirmation adapters that cannot become production bypasses;
* missing live/PTY evidence → not release-qualified.

## What this is **not**

* a multi-tenant cloud agent platform;
* coding-mode unrestricted shell (that requires explicit `--profile operator`);
* MCP, subagents, RAG, or unattended automation;
* a complete LSM/seccomp profile for every host syscall;
* a safe default for shared or multi-user machines when operator is enabled.

## Residual risks

1. Filesystem races (TOCTOU) against concurrent local processes.
2. Pattern-based redaction gaps for high-entropy secrets in ordinary source.
3. Approved project commands may still perform arbitrary code **inside** the sandbox
   view (workspace + private temp + required system libraries).
4. Process-group kill is OS-dependent; Docker backend additionally uses
   `docker kill` for container teardown.
5. When `sandbox.mode=auto` and no backend is available, host execution remains
   possible after confirmation (honest non-isolation).
6. Docker backend mounts selected host system paths read-only so approved toolchains
   can start (`/usr`, `/bin`, `/sbin`, `/lib*`). Residual disclosure: files under
   image `/etc` that symlink into `/usr` (e.g. `/etc/os-release` → `/usr/lib/os-release`)
   may resolve to host OS identity. Host `/etc` is not bound; host SSH config, shadow
   databases, and docker.sock remain absent.

## Configuration invariants

```toml
[workspace]
follow_internal_symlinks = true
allow_external_reads = false   # always forced false

[sandbox]
mode = "auto"       # auto | required | off
backend = "auto"    # auto | bwrap | docker | none
```

Hard blocks cannot be weakened by configuration, grants, or confirmation IDs.
Sandbox mode cannot be set by the model.
