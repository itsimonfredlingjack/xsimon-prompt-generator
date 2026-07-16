"""Confirmation preview formatters and choice parsing (no terminal ownership).

Interactive/plain renderers own actual I/O via ConfirmationPort.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TextIO

from xsimon.editing import PreparedMutation
from xsimon.execution import PreparedCommand
from xsimon.permissions import PermissionDecision
from xsimon.ui.contracts import ConfirmationChoice


def format_command_preview(
    prepared: PreparedCommand,
    decision: PermissionDecision,
) -> str:
    lines = [
        "=== Command preview (requires approval) ===",
        f"argv:     {list(prepared.argv)!r}",
        f"command:  {prepared.display_command}",
        f"cwd:      {prepared.cwd_relative}",
        f"timeout:  {prepared.timeout_seconds}s",
        f"class:    {prepared.classification.category.value}",
        f"risk:     SHELL / {decision.mode.value} ({decision.reason_code})",
        f"reason:   {prepared.classification.reason}",
        f"env:      {prepared.env_summary}",
    ]
    # Sandbox policy (user-controlled; bound into fingerprint)
    for line in prepared.sandbox_plan.preview_lines():
        lines.append(line)
    if decision.confirmation_id:
        cid = decision.confirmation_id
        lines.append(f"confirm:  {cid[:8]}…{cid[-4:]}")
    lines.append(
        "Choose: [a]pprove once  [d]eny  [c]ancel"
        "  [g]rant this exact command"
    )
    return "\n".join(lines)


def format_mutation_preview(
    prepared: PreparedMutation,
    decision: PermissionDecision,
) -> str:
    lines = [
        "=== Mutation preview (requires approval) ===",
        f"operation: {prepared.operation.value}",
        f"target:    {prepared.path}",
        f"risk:      WRITE / {decision.mode.value} ({decision.reason_code})",
        f"before:    {prepared.original_hash or '(new file)'}",
        f"after:     {prepared.proposed_hash}",
    ]
    if decision.confirmation_id:
        cid = decision.confirmation_id
        lines.append(f"confirm:   {cid[:8]}…{cid[-4:]}")
    lines.append("--- diff ---")
    lines.append(prepared.preview_diff.rstrip("\n"))
    lines.append("--- end diff ---")
    lines.append(
        "Choose: [a]pprove once  [d]eny  [c]ancel"
        + ("  [g]rant this file (edits only)" if prepared.operation.value == "edit_file" else "")
    )
    return "\n".join(lines)


def parse_confirmation_choice(
    raw: str | None,
    *,
    allow_grant: bool = False,
) -> ConfirmationChoice:
    """Map user text to a logical confirmation choice.

    Empty input does not approve.
    """
    if raw is None:
        return "deny"
    text = raw.strip().lower()
    if not text:
        return "deny"
    if text in {"a", "approve", "y", "yes", "approve once"}:
        return "approve"
    if text in {"d", "deny", "n", "no"}:
        return "deny"
    if text in {"c", "cancel"}:
        return "cancel"
    if allow_grant and text in {"g", "grant"}:
        return "grant"
    return "deny"


def prompt_mutation_choice(
    *,
    input_fn: Callable[[str], str] | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    allow_grant: bool = False,
) -> str:
    """Legacy line-oriented confirmation helper.

    Prefer ConfirmationPort / presentation layer. Retained for compatibility
    with tests that call this directly.
    """
    import sys

    out = stdout or sys.stdout
    err = stderr or sys.stderr
    read = input_fn
    if read is None:

        def _read(prompt: str) -> str:
            out.write(prompt)
            out.flush()
            line = sys.stdin.readline()
            if line == "":
                raise EOFError
            return line.rstrip("\n")

        read = _read

    try:
        raw = read("confirm> ")
    except KeyboardInterrupt:
        err.write("\n(cancelled)\n")
        err.flush()
        return "cancel"
    except EOFError:
        return "cancel"

    if not (raw or "").strip():
        err.write("No choice entered; treating as deny.\n")
        err.flush()
        return "deny"
    choice = parse_confirmation_choice(raw, allow_grant=allow_grant)
    if choice == "deny" and raw.strip().lower() not in {
        "d",
        "deny",
        "n",
        "no",
        "",
    }:
        # Unrecognized
        if raw.strip().lower() not in {"a", "approve", "y", "yes", "approve once", "c", "cancel"}:
            if not (allow_grant and raw.strip().lower() in {"g", "grant"}):
                err.write(f"Unrecognized choice {raw!r}; treating as deny.\n")
                err.flush()
    return choice
