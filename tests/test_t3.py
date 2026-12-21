import asyncio
import json
import signal
import tomllib
from unittest.mock import AsyncMock, Mock
from urllib.parse import urlencode

import httpx
import pytest

from bridge import t3

ORIGIN = "http://127.0.0.1:3773"
RELAY = "https://prod-0011223344556677.t3coderelay.com"


@pytest.fixture
def runtime(monkeypatch, tmp_path):
    path = tmp_path / "server-runtime.json"
    path.write_text(json.dumps({"origin": ORIGIN, "port": 3773}))
    monkeypatch.setattr(t3, "RUNTIME", path)
    return path


@pytest.fixture
def metadata(monkeypatch, runtime, request):
    origin = getattr(request, "param", ORIGIN)
    resource = {
        "resource_name": "T3 Code",
        "resource": origin + "/mcp",
        "authorization_servers": [origin],
        "scopes_supported": list(t3.SCOPES),
    }
    server = {
        "issuer": origin,
        "authorization_endpoint": origin + "/oauth/mcp/authorize",
        "token_endpoint": origin + "/oauth/mcp/token",
        "registration_endpoint": origin + "/oauth/mcp/register",
        "code_challenge_methods_supported": ["S256"],
    }

    def get(request):
        assert request.method == "GET" and str(request.url).startswith(origin + "/.well-known/")
        assert "authorization" not in request.headers
        data = resource if "protected-resource" in request.url.path else server
        return httpx.Response(200, json=data)

    client = httpx.AsyncClient
    monkeypatch.setattr(
        t3.httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(get), **kw)
    )
    return resource, server


def listing(*servers):
    return json.dumps(
        [
            {"name": name, "enabled": status is not None, "auth_status": status}
            for name, status in servers
        ]
    ).encode()


@pytest.mark.parametrize(
    "origin",
    [
        "http://127.0.0.1:3773@example.org",
        "http://127.0.0.1:3773/not-t3",
        "http://192.168.1.2:3773",
        "https://example.org",
        "http://127.0.0.1:9999",
        "http://localhost.evil:3773",
    ],
)
async def test_reject_untrusted_origin_before_any_io(runtime, monkeypatch, origin):
    runtime.write_text(json.dumps({"origin": origin, "port": 3773}))
    forbidden = Mock(side_effect=AssertionError)
    monkeypatch.setattr(t3.httpx, "AsyncClient", forbidden)
    monkeypatch.setattr(t3, "_cli", forbidden)
    with pytest.raises(t3.T3Error, match="local server"):
        await t3.configure("codex")


async def test_reject_runtime_symlink_or_writable_by_others(runtime, monkeypatch):
    runtime.chmod(0o666)
    with pytest.raises(t3.T3Error):
        t3._origin()
    runtime.chmod(0o600)
    link = runtime.with_name("other")
    link.symlink_to(runtime)
    monkeypatch.setattr(t3, "RUNTIME", link)
    with pytest.raises(t3.T3Error):
        t3._origin()


@pytest.mark.parametrize(
    "index,key", [(0, "resource_name"), (0, "authorization_servers"), (1, "token_endpoint")]
)
async def test_unverified_server_never_reaches_codex(metadata, monkeypatch, index, key):
    metadata[index][key] = "https://other.example"
    forbidden = Mock(side_effect=AssertionError)
    monkeypatch.setattr(t3, "_cli", forbidden)
    with pytest.raises(t3.T3Error, match="verify"):
        await t3.configure("codex")


async def test_off_never_discovers_t3_or_opens_browser(monkeypatch):
    monkeypatch.setattr(t3, "_endpoint", Mock(side_effect=AssertionError))
    cli = AsyncMock(return_value=listing(("work", "o_auth"), ("spare", None)))
    monkeypatch.setattr(t3, "_cli", cli)
    args = await t3.isolated_args("codex")
    assert "mcp_servers.work.enabled=false" in args
    assert "features.apps=false" in args and "features.plugins=false" in args
    assert cli.await_count == 1 and cli.call_args.args[1] == "list"


@pytest.mark.parametrize("status", ["not_logged_in", "o_auth", "oauth"])
async def test_scoped_t3_config_and_login_only_when_required(metadata, monkeypatch, status):
    cli = AsyncMock(
        side_effect=[
            listing(("other", "o_auth")),
            listing(("other", None), (t3.SERVER, status)),
            b"",
        ]
    )
    monkeypatch.setattr(t3, "_cli", cli)
    args, login_endpoint = await t3.configure("codex")
    assert "mcp_servers.other.enabled=false" in args
    config = tomllib.loads(args[-1])["mcp_servers"][t3.SERVER]
    assert config["url"] == ORIGIN + "/mcp" and config["required"]
    assert set(config["enabled_tools"]) == {
        "t3_project_list",
        "t3_project_read",
        "t3_thread_list",
        "t3_thread_read",
        "t3_thread_wait",
        "t3_thread_launch",
        "t3_thread_send",
    }
    assert config["tools"] == {
        "t3_thread_read": {"approval_mode": "prompt"},
        "t3_thread_launch": {"approval_mode": "prompt"},
        "t3_thread_send": {"approval_mode": "prompt"},
    }
    assert login_endpoint == (ORIGIN + "/mcp" if status == "not_logged_in" else None)
    assert cli.await_count == 2
    assert {call.args[1] for call in cli.await_args_list} == {"list"}


@pytest.mark.parametrize(
    "steps",
    [
        [listing((t3.SERVER, None))],
        [listing(("untrusted.name", "o_auth"))],
        [listing(), listing((t3.SERVER, "unknown"))],
        [listing(), listing((t3.SERVER, "o_auth"), ("other", "o_auth"))],
        [b"invalid token information"],
    ],
)
async def test_ambiguous_or_unisolated_config_fails_closed(metadata, monkeypatch, steps):
    monkeypatch.setattr(t3, "_cli", AsyncMock(side_effect=steps))
    with pytest.raises(t3.T3Error) as error:
        await t3.configure("codex")
    assert "token information" not in str(error.value)


@pytest.mark.parametrize("cancel", [False, True])
async def test_timeout_or_cancel_stops_cli_group(monkeypatch, cancel):
    started = asyncio.Event()
    killed = Mock()

    async def communicate():
        if started.is_set():
            return None, None
        started.set()
        await asyncio.Event().wait()

    proc = Mock(returncode=None, pid=777, communicate=communicate)
    spawn = AsyncMock(return_value=proc)
    monkeypatch.setattr(t3.asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(t3.os, "killpg", killed)
    monkeypatch.setattr(t3, "PROBE_TIMEOUT", 1 if cancel else 0.01)
    task = asyncio.create_task(t3._cli("codex", "list", "--json"))
    await asyncio.wait_for(started.wait(), 1)
    if cancel:
        task.cancel()
    with pytest.raises(asyncio.CancelledError if cancel else t3.T3Error):
        await asyncio.wait_for(task, 1)
    assert spawn.call_args.kwargs["start_new_session"]
    assert spawn.call_args.kwargs["stderr"] == asyncio.subprocess.DEVNULL
    killed.assert_called_once_with(777, signal.SIGKILL)


@pytest.mark.parametrize("metadata", [RELAY], indirect=True)
async def test_remote_server_uses_exact_relay_and_requires_matching_metadata(metadata, monkeypatch):
    monkeypatch.setattr(t3, "_origin", Mock(side_effect=AssertionError))
    assert await t3._endpoint(RELAY + "/mcp") == RELAY + "/mcp"
    metadata[1]["registration_endpoint"] = ORIGIN + "/oauth/mcp/register"
    with pytest.raises(t3.T3Error, match="verify"):
        await t3._endpoint(RELAY + "/mcp")


@pytest.mark.parametrize(
    "url",
    [
        RELAY + "/mcp?auth=secret",
        RELAY + "/mcp#fragment",
        RELAY + "/other",
        RELAY + ".attacker.example/mcp",
        RELAY.replace("https:", "http:") + "/mcp",
        RELAY.replace("prod-", "user@prod-") + "/mcp",
        "https://example.com/mcp",
    ],
)
async def test_invalid_remote_url_never_reaches_network(monkeypatch, url):
    monkeypatch.setattr(t3.httpx, "AsyncClient", Mock(side_effect=AssertionError))
    with pytest.raises(t3.T3Error, match="HTTPS"):
        await t3._endpoint(url)


def test_oauth_link_must_target_verified_server_and_local_callback():
    fields = {
        "response_type": "code",
        "client_id": "client",
        "state": "state",
        "code_challenge": "challenge",
        "code_challenge_method": "S256",
        "redirect_uri": "http://127.0.0.1:4321/callback",
        "resource": RELAY + "/mcp",
        "scope": " ".join(t3.SCOPES),
    }

    def valid(origin=RELAY, **changes):
        return t3.valid_login_url(
            origin + "/oauth/mcp/authorize?" + urlencode(fields | changes), RELAY + "/mcp"
        )

    assert valid()
    assert not valid("https://example.com")
    assert not valid(resource=ORIGIN + "/mcp")
    assert not valid(redirect_uri="http://127.0.0.1:4321@other.example/callback")
    assert not valid(redirect_uri="http://localhost:bad/callback")
    assert not valid(code_challenge_method="plain")
    assert not valid(scope="admin")
    assert not valid(state="")
