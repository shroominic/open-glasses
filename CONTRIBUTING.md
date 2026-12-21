# Contributing to Open Glasses

You can test the receiver, video, audio and memory without glasses or an AI account. Start with the built-in **Test stream** or the loopback tests below.

## Set up a checkout

1. Fork [Open Glasses](https://github.com/shroominic/open-glasses) and clone your fork.
2. Install the prerequisites in the [build instructions](README.md#build-and-try-it). Install FFmpeg for the RTMP integration tests.
3. Create a branch from the latest `main`. Run `make check` before making changes so you can identify existing failures.

The first build downloads dependencies. Keep `uv.lock` in sync with intentional changes to `pyproject.toml`. Do not commit downloaded tools, built apps or local settings.

## Developer commands

| Command | Result |
| --- | --- |
| `make setup` | Check the lockfile and prepare the local Python 3.12 environment. |
| `make format` | Format Swift and Python. Use `make format-check` for a read-only check. |
| `make lint typecheck` | Check Python and shell syntax, then compile Swift and its tests. |
| `make test-unit` | Run Swift and Python tests without the external RTMP server. |
| `make test-integration` | Exercise the loopback receiver and relay with MediaMTX and FFmpeg. |
| `make build` | Create the ad hoc signed app under `dist/`. |
| `make check` | Run all checks, package the app and test the packaged helper with generated media. |

After a full build, use `./scripts/build.sh --ui-only` for Swift changes. For optional staged checks, inspect `.githooks/pre-commit` and run `git config --local core.hooksPath .githooks` if you have no existing hook configuration.

The public ngrok test is opt-in and excluded from CI. Running it opens a public TCP endpoint with synthetic media and can count against your ngrok limits. Standard tests use mocked external services and local peers.

## Ideas for a first contribution

- Add a synthetic audio device to `ReplyOutputTests.swift` for a localized glasses name. Check that similar headphones do not match.
- Add a visual memory test with a short scene change near the five-minute cutoff. Use generated frames and a controlled clock.
- Try the built-in test stream with VoiceOver. Improve the description of an ambiguous control and describe the keyboard path in the pull request.

## Find the code

| Change | Start here | Focused check |
| --- | --- | --- |
| Mac UI, playback or device selection | `Sources/Glasses/` | `swift test` |
| Commands and events between Swift and Python | `MediaHelper.swift` and `bridge/main.py` | `uv run --frozen pytest -q tests/test_controller.py` |
| Local RTMP or temporary relay | `bridge/receiver.py` and `bridge/relay.py` | `uv run --frozen pytest -q tests/test_receiver.py tests/test_relay.py` |
| Media sharing or recall | `bridge/skydive.py` and `bridge/memory.py` | `uv run --frozen pytest -q tests/test_skydive.py tests/test_memory.py` |
| T3 permissions and tool calls | `bridge/t3.py`, `bridge/codex_client.py` and `bridge/task_agent.py` | `uv run --frozen pytest -q tests/test_t3.py tests/test_codex_client.py tests/test_task_agent.py` |

If you change the Swift and Python message format, update both ends and test the packaged app. After a full build, run `uv run --frozen python scripts/smoke.py` to send generated video and audio through the bundled helper on loopback.

## Propose a change

- Search [existing issues](https://github.com/shroominic/open-glasses/issues) first. For a large change, describe the user need and proposed behavior before implementation.
- Keep each pull request focused. Add a regression test for a bug or a test for the new behavior. Cover disconnects, cancellation and denied permissions where applicable.
- Use generated media, dummy credentials and mocked services. Keep live accounts, hardware and public tunnels optional. Never include a real stream URL, login callback, chat, voice sample or camera frame in a fixture or a public report.
- Run `make check` again. For UI changes, also inspect the app with **Test stream**. Check keyboard access, readable status messages and what happens when the stream ends.
- Open a pull request against `main`. Describe the result, the tests you ran and anything you could not verify. Explain changes to data sharing, retention, external access or approvals. Update the README when setup or behavior changes.

For a possible vulnerability, follow the [security reporting instructions](SECURITY.md).

## Review and conduct

A maintainer reviews changes to `main`. Follow the [code of conduct](CODE_OF_CONDUCT.md) in issues, reviews and discussions.

Changes should preserve local viewing without sign-in and require an explicit choice before sharing media. If a service changes, fail clearly and keep local viewing available. Document any new permissions, external services or compatibility limits. By submitting a contribution, you agree to license it under this project's [MIT License](LICENSE).
