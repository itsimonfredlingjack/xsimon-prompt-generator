"""Session lifecycle helpers for REPL/CLI (Phase 6)."""

from __future__ import annotations

import time
from typing import Any

from xsimon.agent import Agent
from xsimon.context import (
    ContextBudget,
    TokenCounter,
    build_state_capsule,
    compact_working_context,
    deterministic_summary,
    validate_summary_against_capsule,
)
from xsimon.events import EventLedger
from xsimon.session import (
    SessionDocument,
    SessionStore,
    create_session,
    reconstruct_committed_cells,
    reconstruct_scrollback_items,
)


class SessionController:
    """Owns a SessionDocument, store, and checkpoint saves."""

    def __init__(
        self,
        store: SessionStore,
        doc: SessionDocument,
        *,
        autosave: bool = True,
        budget: ContextBudget | None = None,
        token_counter: TokenCounter | None = None,
    ) -> None:
        self.store = store
        self.doc = doc
        self.autosave = autosave
        self.budget = budget or ContextBudget()
        self.counter = token_counter or TokenCounter()
        self._busy = False

    @property
    def session_id(self) -> str:
        return self.doc.session_id

    def set_busy(self, busy: bool) -> None:
        self._busy = busy

    def mark_dirty(self) -> None:
        self.doc.dirty = True

    def save(self, *, ledger: EventLedger | None = None, force: bool = False) -> SessionDocument:
        if self._busy and not force:
            raise RuntimeError("Save unavailable while an operation is in progress")
        if ledger is not None:
            self.sync_from_ledger(ledger)
        def sink(kind: str, **data: Any) -> None:
            if ledger is not None:
                ledger.append(kind, **data)

        saved = self.store.save(self.doc, events_sink=sink)
        self.doc = saved
        return saved

    def maybe_autosave(self, *, ledger: EventLedger | None = None) -> SessionDocument | None:
        if not self.autosave or not self.doc.dirty:
            return None
        if self._busy:
            return None
        return self.save(ledger=ledger)

    def sync_from_agent_result(
        self,
        *,
        messages: list[dict[str, Any]],
        agent: Agent,
        mode: str,
        user_text: str = "",
    ) -> None:
        """Update full transcript + receipts after a completed agent/chat turn."""
        self.doc.full_transcript = list(messages)
        # Working context starts as full transcript until compaction
        if not self.doc.working_context or len(self.doc.working_context) < len(messages):
            self.doc.working_context = list(messages)

        # Mutation receipts from journal (reporting only; no undo bytes)
        mut_receipts: list[dict[str, Any]] = []
        for tx in agent.mutations.journal:
            p = tx.applied.prepared
            mut_receipts.append(
                {
                    "status": "undone" if tx.undone else "applied",
                    "operation": p.operation.value,
                    "path": p.path,
                    "before_hash": p.original_hash,
                    "after_hash": tx.applied.after_hash,
                    "lines_added": p.changed_lines_added,
                    "lines_removed": p.changed_lines_removed,
                    "undone": tx.undone,
                    # Prefer smaller contract: no original_bytes across restart
                }
            )
        if mut_receipts:
            self.doc.mutation_receipts = mut_receipts

        # Events
        self.doc.semantic_events = [e.to_dict() for e in agent.ledger.all()]

        # Command / validation from events
        cmd_receipts: list[dict[str, Any]] = []
        val_receipts: list[dict[str, Any]] = []
        for ev in agent.ledger.all():
            if ev.kind in {
                "command.completed",
                "command.failed",
                "command.timed_out",
                "command.denied",
                "command.cancelled",
                "command.blocked",
            }:
                cmd_receipts.append(
                    {
                        "status": ev.kind.split(".", 1)[-1],
                        "argv": ev.data.get("argv"),
                        "exit_code": ev.data.get("exit_code"),
                        "cwd": ev.data.get("cwd"),
                        "error_code": ev.data.get("error_code"),
                    }
                )
            if ev.kind == "validation.completed":
                val_receipts.append(
                    {
                        "result": ev.data.get("result"),
                        "exit_code": ev.data.get("exit_code"),
                        "command": ev.data.get("command") or ev.data.get("argv"),
                    }
                )
        if cmd_receipts:
            self.doc.command_receipts = cmd_receipts
        if val_receipts:
            self.doc.validation_receipts = val_receipts

        # Pending action semantic record (no authority)
        pending = agent.mutations.latest_pending()
        if pending is not None and pending.status == "pending":
            prep = pending.prepared
            self.doc.pending_action = {
                "kind": "mutation",
                "operation": prep.operation.value,
                "path": prep.path,
                "fingerprint": prep.fingerprint,
                "summary": f"{prep.operation.value} {prep.path}",
                "requires_revalidation": True,
            }
        else:
            # Clear pending if resolved
            if self.doc.pending_action and self.doc.pending_action.get("kind") == "mutation":
                self.doc.pending_action = None

        objective = str(self.doc.state_capsule.get("objective") or "")
        if not objective and user_text:
            objective = user_text[:500]

        self.doc.state_capsule = build_state_capsule(
            session_id=self.doc.session_id,
            mode=mode,
            workspace=str(self.doc.workspace.get("path") or ""),
            workspace_identity=str(self.doc.workspace.get("identity") or ""),
            objective=objective,
            constraints=list(self.doc.state_capsule.get("constraints") or []),
            messages=messages,
            events=agent.ledger.all(),
            mutation_receipts=self.doc.mutation_receipts,
            command_receipts=self.doc.command_receipts,
            validation_receipts=self.doc.validation_receipts,
            pending_action=self.doc.pending_action,
            rounds_used=int(self.doc.state_capsule.get("rounds_used") or 0),
            tool_calls_used=int(self.doc.state_capsule.get("tool_calls_used") or 0),
            compaction_tier=int(
                (self.doc.compaction_state or {}).get("tier")
                or self.doc.state_capsule.get("current_compaction_tier")
                or 0
            ),
        )
        self.doc.mode = mode
        self.doc.updated_at = time.time()
        self.doc.dirty = True

    def sync_chat_messages(self, messages: list[dict[str, Any]], *, mode: str = "chat") -> None:
        self.doc.full_transcript = list(messages)
        self.doc.working_context = list(messages)
        if not self.doc.state_capsule.get("objective"):
            for m in messages:
                if m.get("role") == "user" and isinstance(m.get("content"), str):
                    self.doc.state_capsule["objective"] = m["content"][:500]
                    break
        self.doc.mode = mode
        self.doc.dirty = True

    def sync_from_ledger(self, ledger: EventLedger) -> None:
        self.doc.semantic_events = [e.to_dict() for e in ledger.all()]

    def compact(self, *, tools: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """Run compaction on working context; full transcript unchanged."""
        full_before = list(self.doc.full_transcript)
        result = compact_working_context(
            list(self.doc.working_context or self.doc.full_transcript),
            capsule=self.doc.state_capsule,
            counter=self.counter,
            tools=tools,
            budget=self.budget,
            existing_summary=self.doc.summary,
        )
        self.doc.working_context = result.working_context
        self.doc.summary = result.summary or self.doc.summary
        if not self.doc.summary:
            self.doc.summary = validate_summary_against_capsule(
                deterministic_summary(self.doc.full_transcript, self.doc.state_capsule),
                self.doc.state_capsule,
            )
        self.doc.compaction_state = {"tier": result.tier}
        self.doc.state_capsule["current_compaction_tier"] = result.tier
        self.doc.state_capsule["token_estimate"] = result.after_tokens
        self.doc.token_accounting = {
            "before": result.before_tokens,
            "after": result.after_tokens,
            "method": "mixed",
        }
        self.doc.dirty = True
        # Invariant: full transcript untouched
        assert self.doc.full_transcript == full_before
        return {
            "tier": result.tier,
            "before_tokens": result.before_tokens,
            "after_tokens": result.after_tokens,
            "summary_len": len(self.doc.summary or ""),
        }

    def apply_to_ui(self, presentation: Any) -> None:
        """Reconstruct committed cells from semantic session state."""
        state = getattr(presentation, "state", None)
        if state is None:
            # Legacy plain-UI fallback — flat scrollback items only
            items = reconstruct_scrollback_items(self.doc)
            for it in items:
                presentation.show_info(f"{it.get('kind')}: {it.get('body', '')[:200]}")
            return

        # New path: reconstruct semantic committed cells, which drive rendering
        # through RENDERER_REGISTRY (FILE_LIST, TOOL_STEP, etc.).  Scrollback
        # items are derived from cells for backward compatibility.
        from xsimon.ui.state import _cell_to_scroll

        cells = reconstruct_committed_cells(self.doc)
        state.committed_cells = cells
        # Mirror to scrollback for compatibility with plain formatters
        state.scrollback = [_cell_to_scroll(c) for c in cells]
        if cells:
            state.selected_cell_id = cells[-1].cell_id

        presentation.show_info(
            f"Resumed session {self.doc.session_id} "
            f"({len(self.doc.full_transcript)} transcript messages, "
            f"{len(cells)} cells)"
        )
        if self.doc.pending_action:
            summary = (
                self.doc.pending_action.get("summary")
                or self.doc.pending_action.get("kind")
            )
            presentation.show_info(
                "Pending action requires fresh confirmation after resume "
                f"({summary}). Nothing will execute until you approve a new preview."
            )


def bind_agent_context(
    agent: Agent,
    controller: SessionController,
    *,
    client_tokenize: Any = None,
) -> None:
    counter = TokenCounter(tokenize_fn=client_tokenize or agent.client.tokenize)
    controller.counter = counter
    agent.configure_context(
        token_counter=counter,
        budget=controller.budget,
        session_doc=controller.doc,
    )


def new_controller_for_workspace(
    *,
    workspace_path: str,
    workspace_identity: str,
    mode: str,
    model_id: str,
    context_window: int,
    tool_mode: str,
    store: SessionStore | None = None,
    autosave: bool = True,
    budget: ContextBudget | None = None,
    objective: str = "",
) -> SessionController:
    store = store or SessionStore()
    doc = create_session(
        workspace_path=workspace_path,
        workspace_identity=workspace_identity,
        mode=mode,
        model_id=model_id,
        context_window=context_window,
        tool_mode=tool_mode,
        objective=objective,
    )
    return SessionController(store, doc, autosave=autosave, budget=budget)
