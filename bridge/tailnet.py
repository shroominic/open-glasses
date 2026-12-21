"""Check the local Tailscale setting without changing any network preference."""

import ipaddress
import json
import os
import subprocess

_CLIENTS = (
    "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
    "/opt/homebrew/bin/tailscale",
    "/usr/local/bin/tailscale",
)


def _read(binary, *args):
    return subprocess.run(
        [binary, *args],
        check=True,
        timeout=3,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env={
            "HOME": os.path.expanduser("~"),
            "PATH": "/usr/bin:/bin",
            # The macOS GUI and CLI can share the same executable.
            "TAILSCALE_BE_CLI": "1",
        },
    ).stdout


def incoming(host: str) -> str:
    """Only report a preference for the exact Tailscale interface in use."""
    try:
        if ipaddress.ip_address(host) not in ipaddress.ip_network("100.64.0.0/10"):
            return "unknown"
        client = next((p for p in _CLIENTS if os.access(p, os.X_OK)), None)
        if not client or host.encode() not in _read(client, "ip", "-4").splitlines():
            return "unknown"
        # Preferences can include private account details. Never log or forward them.
        prefs = json.loads(_read(client, "debug", "prefs"))
        if isinstance(prefs, dict) and isinstance(prefs.get("ShieldsUp"), bool):
            return "blocked" if prefs["ShieldsUp"] else "allowed"
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return "unknown"
