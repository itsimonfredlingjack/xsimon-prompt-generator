"""Permission policy, confirmations, and grants tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from xsimon.events import EventLedger
from xsimon.permissions import (
    DEFAULT_POLICY,
    HARD_BLOCK_CATEGORIES,
    ActionCategory,
    FakeClock,
    PermissionAuthError,
    PermissionEngine,
    PermissionMode,
    PermissionRequest,
    map_user_mode,
)
from xsimon.workspace import Workspace


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    return Workspace(tmp_path)


@pytest.fixture
def engine(ws: Workspace) -> PermissionEngine:
    clock = FakeClock()
    ledger = EventLedger(clock=clock)
    return PermissionEngine(ws, ledger=ledger, clock=clock)


def test_ordinary_read_auto(engine: PermissionEngine):
    d = engine.evaluate_read("read_file", "src/app.py")
    assert d.mode is PermissionMode.AUTO
    assert "permission.evaluated" in engine.ledger.kinds()


def test_secret_access_block(engine: PermissionEngine):
    d = engine.evaluate_read("read_file", ".env", denial_code="SENSITIVE_PATH")
    assert d.mode is PermissionMode.BLOCK
    assert d.request is not None
    assert d.request.category is ActionCategory.SECRET_ACCESS


def test_external_read_block(engine: PermissionEngine):
    d = engine.evaluate_read(
        "read_file",
        "x",
        denial_code="OUTSIDE_WORKSPACE",
    )
    assert d.mode is PermissionMode.BLOCK


def test_write_confirm(engine: PermissionEngine):
    d = engine.evaluate(ActionCategory.WRITE, "write_file", "a.py")
    assert d.mode is PermissionMode.CONFIRM
    assert d.confirmation_id is not None


def test_shell_confirm(engine: PermissionEngine):
    d = engine.evaluate(ActionCategory.SHELL, "shell", ".")
    assert d.mode is PermissionMode.CONFIRM


def test_network_install_docker_priv_block(engine: PermissionEngine):
    for cat in (
        ActionCategory.NETWORK,
        ActionCategory.INSTALL,
        ActionCategory.DOCKER,
        ActionCategory.PRIVILEGE_ESCALATION,
        ActionCategory.DELETE,
    ):
        d = engine.evaluate(cat, cat.value.lower(), ".")
        assert d.mode is PermissionMode.BLOCK


def test_hard_blocks_cannot_weaken(ws: Workspace):
    # Attempt to set NETWORK to AUTO via policy constructor
    clock = FakeClock()
    eng = PermissionEngine(
        ws,
        clock=clock,
        policy={ActionCategory.NETWORK: PermissionMode.AUTO},
    )
    d = eng.evaluate(ActionCategory.NETWORK, "http", ".")
    assert d.mode is PermissionMode.BLOCK


def test_map_ask_to_confirm():
    assert map_user_mode("ask") is PermissionMode.CONFIRM
    assert map_user_mode("confirm") is PermissionMode.CONFIRM
    assert map_user_mode("auto") is PermissionMode.AUTO
    assert map_user_mode("block") is PermissionMode.BLOCK


def test_action_fingerprints(ws: Workspace):
    r1 = PermissionRequest(
        category=ActionCategory.WRITE,
        operation="write_file",
        workspace_identity=ws.identity,
        target="a.py",
        metadata={"bytes": 10},
    )
    r2 = PermissionRequest(
        category=ActionCategory.WRITE,
        operation="write_file",
        workspace_identity=ws.identity,
        target="a.py",
        metadata={"bytes": 10},
    )
    r3 = PermissionRequest(
        category=ActionCategory.WRITE,
        operation="write_file",
        workspace_identity=ws.identity,
        target="b.py",
        metadata={"bytes": 10},
    )
    assert r1.fingerprint() == r2.fingerprint()
    assert r1.fingerprint() != r3.fingerprint()


def test_confirmation_secure_id(engine: PermissionEngine):
    d = engine.evaluate(ActionCategory.WRITE, "write_file", "a.py")
    assert d.confirmation_id is not None
    assert len(d.confirmation_id) >= 16


def test_confirmation_approval(engine: PermissionEngine):
    d = engine.evaluate(ActionCategory.WRITE, "write_file", "a.py")
    assert d.confirmation_id and d.request
    approved = engine.approve_confirmation(
        d.confirmation_id,
        expected_fingerprint=d.request.fingerprint(),
        expected_workspace=engine.workspace.identity,
    )
    assert approved.used is True
    assert "permission.approved" in engine.ledger.kinds()


def test_confirmation_unknown(engine: PermissionEngine):
    with pytest.raises(PermissionAuthError) as ei:
        engine.approve_confirmation("this_id_does_not_exist_zzzz")
    assert ei.value.code == "confirmation_unknown"


def test_confirmation_malformed(engine: PermissionEngine):
    with pytest.raises(PermissionAuthError) as ei:
        engine.approve_confirmation("short")
    assert ei.value.code == "confirmation_malformed"


def test_confirmation_expired(engine: PermissionEngine):
    d = engine.evaluate(ActionCategory.WRITE, "write_file", "a.py")
    assert d.confirmation_id
    assert isinstance(engine.clock, FakeClock)
    engine.clock.advance(10_000)
    with pytest.raises(PermissionAuthError) as ei:
        engine.approve_confirmation(d.confirmation_id)
    assert ei.value.code == "confirmation_expired"


def test_confirmation_reuse(engine: PermissionEngine):
    d = engine.evaluate(ActionCategory.WRITE, "write_file", "a.py")
    assert d.confirmation_id and d.request
    engine.approve_confirmation(
        d.confirmation_id,
        expected_fingerprint=d.request.fingerprint(),
    )
    with pytest.raises(PermissionAuthError) as ei:
        engine.approve_confirmation(d.confirmation_id)
    assert ei.value.code == "confirmation_already_used"


def test_confirmation_denied(engine: PermissionEngine):
    d = engine.evaluate(ActionCategory.WRITE, "write_file", "a.py")
    assert d.confirmation_id
    engine.deny_confirmation(d.confirmation_id)
    with pytest.raises(PermissionAuthError) as ei:
        engine.approve_confirmation(d.confirmation_id)
    assert ei.value.code in {"confirmation_denied", "confirmation_already_used"}


def test_confirmation_wrong_workspace(tmp_path: Path):
    a = tmp_path / "a"
    b = tmp_path / "b"
    a.mkdir()
    b.mkdir()
    clock = FakeClock()
    eng_a = PermissionEngine(Workspace(a), clock=clock)
    eng_b = PermissionEngine(Workspace(b), clock=clock)
    d = eng_a.evaluate(ActionCategory.WRITE, "write_file", "x.py")
    assert d.confirmation_id
    # transplant pending into B's store won't happen; approve on A with wrong ws
    with pytest.raises(PermissionAuthError):
        eng_a.approve_confirmation(
            d.confirmation_id,
            expected_workspace=eng_b.workspace.identity,
        )


def test_confirmation_fingerprint_mismatch(engine: PermissionEngine):
    d = engine.evaluate(ActionCategory.WRITE, "write_file", "a.py")
    assert d.confirmation_id
    with pytest.raises(PermissionAuthError) as ei:
        engine.approve_confirmation(
            d.confirmation_id,
            expected_fingerprint="0" * 64,
        )
    assert ei.value.code == "confirmation_fingerprint_mismatch"


def test_confirmations_in_memory_only(engine: PermissionEngine, tmp_path: Path):
    engine.evaluate(ActionCategory.WRITE, "write_file", "a.py")
    # no audit files created under workspace
    assert list(tmp_path.rglob("*.jsonl")) == []
    assert list(tmp_path.rglob("*audit*")) == []


def test_exact_file_grant(engine: PermissionEngine):
    engine.create_grant(ActionCategory.WRITE, "a.py", subtree=False, ttl_seconds=60)
    d = engine.evaluate(ActionCategory.WRITE, "write_file", "a.py")
    assert d.mode is PermissionMode.AUTO
    assert d.matched_grant_id is not None


def test_subtree_grant(engine: PermissionEngine):
    engine.create_grant(ActionCategory.WRITE, "src", subtree=True, ttl_seconds=60)
    d = engine.evaluate(ActionCategory.WRITE, "write_file", "src/pkg/a.py")
    assert d.mode is PermissionMode.AUTO


def test_sibling_prefix_mismatch(engine: PermissionEngine):
    engine.create_grant(ActionCategory.WRITE, "src", subtree=True, ttl_seconds=60)
    d = engine.evaluate(ActionCategory.WRITE, "write_file", "src2/a.py")
    assert d.mode is PermissionMode.CONFIRM


def test_category_mismatch(engine: PermissionEngine):
    engine.create_grant(ActionCategory.WRITE, "a.py", subtree=False, ttl_seconds=60)
    d = engine.evaluate(ActionCategory.SHELL, "shell", "a.py")
    assert d.mode is PermissionMode.CONFIRM


def test_grant_expiry(engine: PermissionEngine):
    engine.create_grant(ActionCategory.WRITE, "a.py", subtree=False, ttl_seconds=10)
    assert isinstance(engine.clock, FakeClock)
    engine.clock.advance(11)
    d = engine.evaluate(ActionCategory.WRITE, "write_file", "a.py")
    assert d.mode is PermissionMode.CONFIRM


def test_grant_revocation(engine: PermissionEngine):
    g = engine.create_grant(ActionCategory.WRITE, "a.py", subtree=False, ttl_seconds=60)
    engine.revoke_grant(g.grant_id)
    d = engine.evaluate(ActionCategory.WRITE, "write_file", "a.py")
    assert d.mode is PermissionMode.CONFIRM


def test_cannot_grant_hard_block(engine: PermissionEngine):
    with pytest.raises(PermissionAuthError):
        engine.create_grant(ActionCategory.DOCKER, ".", subtree=True)


def test_cannot_grant_sensitive(engine: PermissionEngine):
    with pytest.raises(PermissionAuthError):
        engine.create_grant(ActionCategory.WRITE, ".env")


def test_grant_does_not_persist_across_engines(ws: Workspace):
    clock = FakeClock()
    e1 = PermissionEngine(ws, clock=clock)
    e1.create_grant(ActionCategory.WRITE, "a.py", ttl_seconds=60)
    e2 = PermissionEngine(ws, clock=clock)
    d = e2.evaluate(ActionCategory.WRITE, "write_file", "a.py")
    assert d.mode is PermissionMode.CONFIRM


def test_default_policy_table():
    assert DEFAULT_POLICY[ActionCategory.READ] is PermissionMode.AUTO
    assert DEFAULT_POLICY[ActionCategory.WRITE] is PermissionMode.CONFIRM
    assert DEFAULT_POLICY[ActionCategory.SHELL] is PermissionMode.CONFIRM
    for cat in HARD_BLOCK_CATEGORIES:
        assert DEFAULT_POLICY[cat] is PermissionMode.BLOCK
