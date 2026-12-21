import subprocess

import pytest

from bridge import tailnet


@pytest.mark.parametrize(
    ("prefs", "expected"),
    [
        (b'{"ShieldsUp":true,"private":"never forward"}', "blocked"),
        (b'{"ShieldsUp":false}', "allowed"),
        (b'{"ShieldsUp":"false"}', "unknown"),
        (b"{}", "unknown"),
        (b"invalid", "unknown"),
    ],
)
def test_local_setting_only(monkeypatch, prefs, expected):
    calls = []

    def read(_binary, *args):
        calls.append(args)
        return b"100.64.1.2\n" if args == ("ip", "-4") else prefs

    monkeypatch.setattr(tailnet.os, "access", lambda *_: True)
    monkeypatch.setattr(tailnet, "_read", read)
    assert tailnet.incoming("192.168.1.100") == "unknown"
    assert not calls
    assert tailnet.incoming("100.64.1.20") == "unknown"
    assert calls == [("ip", "-4")]
    assert tailnet.incoming("100.64.1.2") == expected
    assert calls[-2:] == [("ip", "-4"), ("debug", "prefs")]


def test_cli_missing_or_hanging(monkeypatch):
    def timeout(*_):
        raise subprocess.TimeoutExpired("tailscale", 3)

    monkeypatch.setattr(tailnet.os, "access", lambda *_: False)
    assert tailnet.incoming("100.64.1.2") == "unknown"
    monkeypatch.setattr(tailnet.os, "access", lambda *_: True)
    monkeypatch.setattr(tailnet, "_read", timeout)
    assert tailnet.incoming("100.64.1.2") == "unknown"
