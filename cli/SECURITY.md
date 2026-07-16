# Security

## Trust model

`xsimon` is a **local, single-user** CLI. The operator is assumed to control:

* the machine;
* the selected workspace;
* the local llama.cpp server.

It is **not** a multi-tenant service and is **not** a kernel sandbox.

## Hard blocks (product)

The following are never exposed as model-visible tools and cannot be enabled by
configuration:

* unrestricted OS shell (`shell=True`, pipelines, redirection);
* package installation tools;
* network fetch tools (`curl`, `wget`, …) as allowed executables;
* Docker / container control;
* privilege escalation (`sudo`, …);
* destructive Git mutation as allowed policy;
* MCP, subagents, cloud persistence.

The model-facing tool named `shell` accepts structured `argv` only and runs
with `subprocess` **`shell=False`**.

## Confirmation

* Mutations (`edit_file`, `write_file`) require explicit user approval.
* Commands require explicit user approval unless a narrow process-lifetime grant matches.
* There is **no** production `--yes` / `--force` / accept-all bypass.
* After session resume, pending actions require **fresh** confirmation; old confirmation IDs and grants are not restored as authority.

## Data handling

* Secrets are redacted before event storage and session persistence.
* Sessions are stored under the user state directory (not the repo) with restrictive POSIX permissions when supported.
* Sessions do not persist API keys, process grants, or presentation/ANSI state.

## Residual risks

1. **Approved repository commands run project code** that may open network connections, spawn processes, or write files within the workspace.
2. **TOCTOU** races with concurrent local processes.
3. **Redaction is pattern-based** — arbitrary secrets in source may still appear if they do not match high-confidence patterns.
4. **No kernel isolation** — process-group kill and environment isolation are best-effort.

See [THREAT_MODEL.md](THREAT_MODEL.md).

## Reporting issues

Report security issues privately to the repository maintainers. Do not file public issues that include secrets or exploit payloads for third-party systems.
