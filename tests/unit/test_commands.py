import json
from types import SimpleNamespace

import pytest

from app.handlers import commands, extract_calls, refresh_marts


def message(data: bytes) -> SimpleNamespace:
    return SimpleNamespace(data=data, message_id="m-1")


@pytest.fixture
def called(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []
    monkeypatch.setattr(refresh_marts, "refresh_marts", lambda: calls.append("refresh_marts"))
    monkeypatch.setattr(extract_calls, "extract_calls", lambda: calls.append("extract_calls"))
    return calls


@pytest.mark.parametrize("command", ["refresh_marts", "extract_calls"])
def test_known_command_runs_its_handler(called: list[str], command: str) -> None:
    commands.handle_command(message(json.dumps({"cmd": command}).encode()))
    assert called == [command]


@pytest.mark.parametrize(
    "data", [b'{"cmd": "drop_everything"}', b'{"cmd": ["refresh_marts"]}', b"not json", b"[]", b"{}", b""]
)
def test_anything_else_is_ignored(called: list[str], data: bytes) -> None:
    commands.handle_command(message(data))
    assert called == []
