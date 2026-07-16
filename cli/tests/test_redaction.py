"""Redaction component tests."""

from __future__ import annotations

import json
from dataclasses import dataclass

from xsimon.events import EventLedger
from xsimon.redaction import redact, redact_string


def test_nested_mapping_and_sequence():
    data = {
        "user": "alice",
        "api_key": "sk-super-secret-key",
        "items": [{"token": "abc123tokenxyz"}, {"ok": True}],
    }
    out = redact(data)
    assert out["user"] == "alice"
    assert "sk-super-secret" not in json.dumps(out)
    assert "redacted" in out["api_key"]
    assert "redacted" in out["items"][0]["token"]
    assert out["items"][1]["ok"] is True


def test_dataclass():
    @dataclass
    class Row:
        name: str
        password: str

    out = redact(Row(name="bob", password="hunter2secret"))
    assert out["name"] == "bob"
    assert "hunter2" not in json.dumps(out)


def test_case_insensitive_field_names():
    out = redact({"Authorization": "Bearer xyz", "PASSWORD": "p"})
    assert "xyz" not in json.dumps(out)
    assert "redacted" in out["Authorization"].lower() or "redacted" in str(out["Authorization"])


def test_bearer_and_private_key():
    text = "Authorization: Bearer supersecrettokenvalue\n"
    text += "-----BEGIN PRIVATE KEY-----\nABCDEF\n-----END PRIVATE KEY-----\n"
    out = redact_string(text)
    assert "supersecrettokenvalue" not in out
    assert "ABCDEF" not in out
    assert "redacted" in out


def test_query_parameter():
    url = "https://example.com/x?access_token=sekritvalue&q=1"
    out = redact_string(url)
    assert "sekritvalue" not in out


def test_event_serialization_redacted():
    ledger = EventLedger()
    ledger.append("test.event", api_key="sk-live-abcdef", path="src/a.py")
    line = ledger.all()[0].to_jsonl()
    assert "sk-live-abcdef" not in line
    obj = json.loads(line)
    assert obj["sequence"] == 1
    assert obj["event_type"] == "test.event"
    assert "safe_payload" in obj
    # one JSON object
    assert "\n" not in line


def test_idempotent():
    once = redact({"secret": "abc"})
    twice = redact(once)
    assert once == twice


def test_non_secret_preserved():
    out = redact({"path": "src/keyboard.py", "monkey": "see", "key_points": [1, 2]})
    assert out["path"] == "src/keyboard.py"
    assert out["monkey"] == "see"
    assert out["key_points"] == [1, 2]


def test_no_loose_substring_false_positives():
    # "key" alone in key_points should not redact the list
    out = redact({"key_points": "important", "monkey": "business"})
    assert out["key_points"] == "important"
    assert out["monkey"] == "business"


def test_original_secret_absent_from_repr_json():
    secret = "very-long-secret-value-xyz"
    out = redact({"access_token": secret})
    assert secret not in repr(out)
    assert secret not in json.dumps(out)


def test_immutable_event_payload_copy():
    ledger = EventLedger()
    payload = {"token": "abc", "n": 1}
    ledger.append("e", **payload)
    payload["token"] = "changed"
    payload["n"] = 99
    stored = ledger.all()[0].data
    assert stored["n"] == 1
    assert "abc" not in json.dumps(stored) or "redacted" in str(stored.get("token", ""))
