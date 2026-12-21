"""Private JSON-lines pipe between the Swift app and its bundled media helper."""

import argparse
import asyncio
import json
import signal
import sys
from pathlib import Path

from bridge import t3
from bridge.codex_client import CodexClient, account
from bridge.controller import Controller
from bridge.receiver import receive
from bridge.relay import Relay
from bridge.skydive import Skydive
from bridge.tailnet import incoming


def emit(event):
    try:
        print(json.dumps(event, separators=(",", ":")), flush=True)
    except BrokenPipeError:
        # The app closed. The input pipe will also reach EOF and trigger cleanup.
        pass


async def run(args):
    loop = asyncio.get_running_loop()
    done = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, done.set)
    reader = asyncio.StreamReader()
    transport, _ = await loop.connect_read_pipe(
        lambda: asyncio.StreamReaderProtocol(reader), sys.stdin
    )
    first = await reader.readline()
    if not first:
        return
    key = json.loads(first)["key"]
    url = f"rtmp://{args.host}:{args.port}/live/{key}"
    app = Controller(emit, url, args.notes, Skydive)
    relay = Relay(args.binary, url, emit)

    async def check_network():
        state = await asyncio.to_thread(incoming, args.host)
        emit({"type": "tailnet", "state": state})

    async def check_t3(command):
        def status(state, text="", url=None):
            emit(
                {
                    "type": "t3",
                    "request": command["request"],
                    "state": state,
                    "text": text,
                    "url": url,
                }
            )

        def progress(event):
            status(
                "authorizing" if event["type"] == "authorize" else "checking",
                event["text"],
                event.get("url"),
            )

        checker = CodexClient(True, progress, None, None)
        try:
            await checker.check_tools(command.get("url", ""))
            status("ready")
        except t3.T3Error as err:
            status("failed", str(err))
        except Exception:  # noqa: BLE001 - never relay credentials or provider output
            status("failed", "T3 could not start. Check the server address and your Codex sign-in.")

    async def commands():
        check = login = tools = None
        async with asyncio.TaskGroup() as group:
            while line := await reader.readline():
                command = json.loads(line)
                kind = command.get("type")
                if kind == "startRelay" and not app.test_task and not app.online:
                    relay.start()
                elif kind == "stopRelay":
                    relay.stop()
                elif kind in {"account", "signIn"}:
                    if not login or login.done():
                        login = group.create_task(account(emit, kind == "signIn"))
                elif kind == "cancelSignIn":
                    if login and not login.done():
                        login.cancel()
                    emit({"type": "account", "state": "signedOut"})
                elif kind in ("connectT3", "cancelT3"):
                    if tools and not tools.done():
                        tools.cancel()
                    if kind == "connectT3" and not app.session:
                        tools = group.create_task(check_t3(command))
                elif kind == "checkNetwork":
                    if check is None or check.done():
                        check = group.create_task(check_network())
                else:
                    app.command(command)
            for task in (check, login, tools):
                if task and not task.done():
                    task.cancel()

    receiver = asyncio.create_task(
        receive(
            args.binary,
            args.host,
            args.port,
            key,
            app.receiver_event,
            app.frame,
            lambda url: emit({"type": "obs", "text": url}),
        )
    )
    tasks = [receiver, asyncio.create_task(commands()), asyncio.create_task(done.wait())]
    try:
        finished, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in finished:
            task.result()
    finally:
        app.disable()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, app.close(), relay.close(), return_exceptions=True)
        transport.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", type=int, default=1935)
    parser.add_argument("--binary", required=True)
    parser.add_argument("--notes", type=Path, required=True)
    try:
        asyncio.run(run(parser.parse_args()))
    except RuntimeError as error:
        emit({"type": "fatal", "text": str(error)})
    except BrokenPipeError:
        sys.exit(0)
    except Exception:  # noqa: BLE001 - only send sanitized errors to the app
        emit({"type": "fatal", "text": "The media helper stopped. Restart the receiver."})
