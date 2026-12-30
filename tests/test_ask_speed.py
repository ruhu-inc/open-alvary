"""Stream timing uses only completed answers and never writes session or answer content."""

import argparse
import json

import httpx
import pytest

from scripts import ask_speed


def run(monkeypatch, done=True):
    tick = iter(range(100))
    monkeypatch.setattr(ask_speed, "time", type("Clock", (), {"monotonic": lambda: next(tick)}))
    calls = []

    def reply(request):
        assert request.url.path == ask_speed.PATH
        if request.method == "GET":
            org = {"id": "test", "usage": {"state": "ok"}, "paused": False}
            return httpx.Response(200, json={"csrf": "private", "organisations": [org]})
        assert request.headers["x-csrf-token"] == "private"
        data = json.loads(request.content)
        assert data["organisation"] == "test" and data["history"] == []
        calls.append(data["question"])
        events = [{"type": "step"}, {"type": "text", "text": "**"}, {"type": "text", "text": "private"}]
        if done:
            events.append({"type": "done", "status": "ok"})
        return httpx.Response(200, text="".join(json.dumps(item) + "\n" for item in events))

    with httpx.Client(base_url="http://localhost", transport=httpx.MockTransport(reply)) as client:
        return ask_speed.measure(client, None), calls


def test_twenty_complete_requests(monkeypatch, capsys):
    result, calls = run(monkeypatch)
    assert result == 0 and len(set(calls)) == 20
    out = capsys.readouterr().out
    assert "First word  median 1.000s  slowest 1.000s" in out
    assert "End  median 2.000s  slowest 2.000s" in out
    assert "private" not in out and calls[0] not in out


def test_a_partial_response_stops_the_test(monkeypatch, capsys):
    result, calls = run(monkeypatch, False)
    assert result == 1 and len(calls) == 1
    assert "median" not in capsys.readouterr().out


def test_session_is_only_for_the_named_origin():
    assert ask_speed.origin("http://127.0.0.1:8130/") == "http://127.0.0.1:8130"
    assert ask_speed.origin("https://example.org") == "https://example.org"
    for value in ["http://example.org", "https://person@example.org", "https://example.org/console"]:
        with pytest.raises(argparse.ArgumentTypeError):
            ask_speed.origin(value)
