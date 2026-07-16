"""Deterministic Phase 6 save / resume / compact smoke."""

from __future__ import annotations

import io
import json
from pathlib import Path

from pytest_httpserver import HTTPServer

from helpers import (
    expect_chat_sequence,
    expect_health,
    expect_models,
    sse_chat_body,
)
from xsimon import __version__
from xsimon.agent import Agent
from xsimon.client import LlamaClient
from xsimon.config import Config, ModelConfig
from xsimon.context import ContextBudget, TokenCounter
from xsimon.protocol import ToolMode
from xsimon.session import SessionStore, create_session
from xsimon.session_runtime import SessionController, bind_agent_context
from xsimon.tools.registry import default_registry
from xsimon.ui.plain import PlainPresentation
from xsimon.workspace import Workspace


def test_version_at_least_0_6():
    parts = [int(p) for p in __version__.split(".")[:3]]
    assert parts >= [0, 6, 0]


def test_tools_unchanged():
    assert set(default_registry().names()) == {
        "list_files",
        "read_file",
        "grep",
        "edit_file",
        "write_file",
        "shell",
    }


def test_save_resume_compact_smoke(tmp_path: Path, httpserver: HTTPServer):
    store = SessionStore(root=tmp_path / "sessions")
    doc = create_session(
        workspace_path=str(tmp_path),
        workspace_identity=Workspace(tmp_path).identity,
        mode="agent",
        model_id="m",
        objective="Say hello",
    )
    budget = ContextBudget()
    ctrl = SessionController(
        store, doc, autosave=True, budget=budget, token_counter=TokenCounter()
    )

    expect_health(httpserver)
    expect_models(httpserver, ["m"])
    final = sse_chat_body(["Hello from model"], model="m")
    expect_chat_sequence(httpserver, [final])

    base = f"http://{httpserver.host}:{httpserver.port}/v1"
    cfg = Config(
        model=ModelConfig(
            base_url=base, max_retries=0, request_timeout_seconds=30, tool_mode="native"
        )
    )
    out, err = io.StringIO(), io.StringIO()
    ui = PlainPresentation(stdout=out, stderr=err)
    with LlamaClient(cfg) as client:
        client.set_native_tools_supported(True)
        agent = Agent(
            client,
            Workspace(tmp_path),
            tool_mode=ToolMode.NATIVE,
            interactive=False,
            presentation=ui,
        )
        bind_agent_context(agent, ctrl)
        result = agent.run("Say hello")
        ctrl.sync_from_agent_result(
            messages=result.messages,
            agent=agent,
            mode="agent",
            user_text="Say hello",
        )
        saved = ctrl.save(ledger=agent.ledger)

    assert saved.session_id
    raw = store.path_for(saved.session_id).read_text(encoding="utf-8")
    assert "\x1b[" not in raw
    assert "api_key" not in raw
    data = json.loads(raw)
    assert data["schema_version"] == 1
    assert data["full_transcript"]
    assert data["state_capsule"]["objective"]

    # Resume
    loaded = store.load(saved.session_id)
    ctrl2 = SessionController(store, loaded, budget=budget, token_counter=TokenCounter())
    assert ctrl2.doc.state_capsule["objective"]
    full_len = len(ctrl2.doc.full_transcript)
    # Compact
    ctrl2.doc.working_context = list(ctrl2.doc.full_transcript)
    ctrl2.compact()
    assert len(ctrl2.doc.full_transcript) == full_len
    ctrl2.save()
    again = store.load(saved.session_id)
    assert len(again.full_transcript) == full_len
    assert again.compaction_state.get("tier", 0) >= 0

    # Reconstruct UI
    ui2 = PlainPresentation(stdout=io.StringIO(), stderr=io.StringIO())
    ctrl2.apply_to_ui(ui2)
    assert ui2.state.scrollback


def test_cli_sessions_subcommand(tmp_path: Path, monkeypatch):
    from xsimon.cli import main
    from xsimon.exit_codes import SUCCESS

    monkeypatch.setenv("XSIMON_SESSIONS_DIR", str(tmp_path / "sess"))
    store = SessionStore(root=tmp_path / "sess")
    doc = create_session(workspace_path=str(tmp_path), workspace_identity="x")
    doc.full_transcript = [{"role": "user", "content": "hi"}]
    doc.working_context = list(doc.full_transcript)
    store.save(doc)
    code = main(["sessions"])
    assert code == SUCCESS
