"""Opt-in, process-scoped access to the user-selected T3 Code MCP server."""

import asyncio
import json
import os
import re
import signal
import stat
from contextlib import suppress
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx

SERVER = "glasses_t3"
READ_TOOLS = (
    "t3_project_list",
    "t3_project_read",
    "t3_thread_list",
    "t3_thread_wait",
)
# T3 thread reads can mark a child result delivered. Ask before this side effect.
WRITE_TOOLS = ("t3_thread_read", "t3_thread_launch", "t3_thread_send")
# Some T3 clients expose wait only through a separate orchestration channel.
REQUIRED_TOOLS = set(READ_TOOLS + WRITE_TOOLS) - {"t3_thread_wait"}
SCOPES = ("orchestration:read", "orchestration:operate")
RUNTIME = Path.home() / ".t3/userdata/server-runtime.json"
PROBE_TIMEOUT = 12
LOGIN_TIMEOUT = 600
ENV = {
    "HOME": str(Path.home()),
    "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin",
    "LANG": "en_US.UTF-8",
}


class T3Error(RuntimeError):
    """A local message that can be displayed without exposing server output or credentials."""


def _origin() -> str:
    # T3's desktop server can change port at each launch. Only trust a private runtime
    # file belonging to this user. Never use config-supplied URLs, paths or credentials.
    try:
        fd = os.open(RUNTIME, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd) as source:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
                raise ValueError
            runtime = json.loads(source.read(65536))
        port = runtime["port"]
        if type(port) is int and 0 < port <= 65535:
            for host in ("127.0.0.1", "[::1]", "localhost"):
                if runtime["origin"] == f"http://{host}:{port}":
                    return f"http://{'127.0.0.1' if host == 'localhost' else host}:{port}"
    except (OSError, ValueError, TypeError, KeyError):
        pass
    raise T3Error("Open T3 Code on this Mac and check that its local server is running.")


async def _endpoint(relay_url: str = "") -> str:
    if relay_url:
        if not re.fullmatch(r"https://prod-[a-f0-9]{16}\.t3coderelay\.com/mcp", relay_url):
            raise T3Error("Paste the HTTPS /mcp URL from T3 Code’s Connect screen.")
        origin = relay_url.removesuffix("/mcp")
    else:
        origin = _origin()
    try:
        async with (
            asyncio.timeout(6),
            httpx.AsyncClient(timeout=3, trust_env=False, follow_redirects=False) as client,
        ):
            resource = await client.get(origin + "/.well-known/oauth-protected-resource/mcp")
            server = await client.get(origin + "/.well-known/oauth-authorization-server")
        data = resource.raise_for_status().json()
        metadata = server.raise_for_status().json()
        if (
            data["resource_name"] == "T3 Code"
            and data["resource"] == origin + "/mcp"
            and data["authorization_servers"] == [origin]
            and set(SCOPES) <= set(data["scopes_supported"])
            and metadata["issuer"] == origin
            and metadata["authorization_endpoint"] == origin + "/oauth/mcp/authorize"
            and metadata["token_endpoint"] == origin + "/oauth/mcp/token"
            and metadata["registration_endpoint"] == origin + "/oauth/mcp/register"
            and "S256" in metadata["code_challenge_methods_supported"]
        ):
            return origin + "/mcp"
    except (TimeoutError, httpx.HTTPError, KeyError, ValueError, TypeError):
        pass
    raise T3Error("Could not verify the selected T3 Code server. Check the address and retry.")


def valid_login_url(url: str, endpoint: str) -> bool:
    """Only open an S256 code flow on the verified server, returning to Codex locally."""
    try:
        if not url.startswith(endpoint.removesuffix("/mcp") + "/oauth/mcp/authorize?"):
            return False
        parts = urlsplit(url)
        query = parse_qs(parts.query, strict_parsing=True, keep_blank_values=True)
        callback = urlsplit(query["redirect_uri"][0])
        return (
            not parts.fragment
            and all(len(values) == 1 and values[0] for values in query.values())
            and query["response_type"] == ["code"]
            and query["code_challenge_method"] == ["S256"]
            and {"state", "code_challenge", "client_id"}.issubset(query)
            and query["resource"] == [endpoint]
            and set(query["scope"][0].split()) == set(SCOPES)
            and callback.scheme == "http"
            and callback.hostname in {"127.0.0.1", "::1", "localhost"}
            and callback.username is None
            and bool(callback.port)
        )
    except (KeyError, ValueError, TypeError, AttributeError):
        return False


async def _cli(codex: str, *args: str) -> bytes:
    # Codex owns the OAuth browser, callback and credential storage. Its diagnostics
    # can contain login links and environment values, so never forward either stream.
    process = None
    try:
        async with asyncio.timeout(PROBE_TIMEOUT):
            process = await asyncio.create_subprocess_exec(
                codex,
                "mcp",
                *args,
                cwd="/",
                env=ENV,
                start_new_session=True,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            output, _ = await process.communicate()
        if process.returncode == 0:
            return output or b""
    except TimeoutError:
        raise T3Error("Codex tools timed out.") from None
    except OSError:
        pass
    finally:
        if process is not None and process.returncode is None:
            # The npm CLI launches a second, native process that also needs cleanup.
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            await process.communicate()
    raise T3Error("Could not check Codex tools. Check the Codex CLI installation.")


async def _servers(codex: str, args: list[str]) -> dict[str, str | None]:
    # Use names and auth states only. Never log the CLI's transport or environment fields.
    try:
        entries = json.loads(await _cli(codex, "list", "--json", *args))
        if not isinstance(entries, list):
            raise TypeError
        result = {}
        for entry in entries:
            name = entry["name"]
            if (
                not re.fullmatch(r"[a-zA-Z0-9_-]+", name)
                or name in result
                or not isinstance(entry["enabled"], bool)
                or (entry["enabled"] and not isinstance(entry["auth_status"], str))
            ):
                raise ValueError
            result[name] = entry["auth_status"] if entry["enabled"] else None
        return result
    except (ValueError, TypeError, KeyError):
        raise T3Error("Could not isolate the configured Codex tools.") from None


async def isolated_args(codex: str) -> list[str]:
    # Codex merges MCP tables from different configuration layers. An empty table
    # alone does not remove inherited servers. Disable each by name for this run.
    args = [
        "-c",
        "features.plugins=false",
        "-c",
        "features.apps=false",
        "-c",
        "features.hooks=false",
    ]
    for name in await _servers(codex, args):
        args += ["-c", f"mcp_servers.{name}.enabled=false"]
    return args


async def configure(codex: str, relay_url: str = "") -> tuple[list[str], str | None]:
    """Return temporary app-server CLI overrides after a user explicitly enables T3."""
    url = await _endpoint(relay_url)
    args = await isolated_args(codex)
    if f"mcp_servers.{SERVER}.enabled=false" in args:
        raise T3Error("The glasses_t3 server name is already in use in Codex.")
    approvals = ",".join(f'{name}={{approval_mode="prompt"}}' for name in WRITE_TOOLS)
    args += [
        "-c",
        "features.tool_call_mcp_elicitation=true",
        "-c",
        (
            f'mcp_servers.{SERVER}={{url="{url}",enabled=true,required=true,'
            f"enabled_tools={json.dumps(READ_TOOLS + WRITE_TOOLS)},"
            f"scopes={json.dumps(SCOPES)},tools={{{approvals}}}}}"
        ),
    ]
    servers = await _servers(codex, args)
    if {name for name, status in servers.items() if status is not None} != {SERVER}:
        raise T3Error("Codex could not isolate the T3 Code server.")
    status = servers[SERVER]
    if status not in ("not_logged_in", "o_auth", "oauth"):
        raise T3Error("Could not verify T3 Code authorization. Check the selected T3 Code server.")
    return args, url if status == "not_logged_in" else None
