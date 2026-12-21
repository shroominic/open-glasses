# Third-party software

The MIT license covers the project source. Third-party components keep their own licenses. This repository distributes source and build instructions. It does not include a prebuilt app or third-party executables.

| Component | Use in the project |
| --- | --- |
| [MediaMTX](https://github.com/bluenviron/mediamtx) | The build downloads a versioned macOS archive and checks its SHA-256 digest. The app includes the executable and its license in `Contents/Resources/MediaMTX-LICENSE.txt`. |
| [PyAV](https://pyav.org/) and [FFmpeg](https://ffmpeg.org/legal.html) | The Python helper decodes and encodes media. PyAV wheels can contain FFmpeg and codec libraries. The FFmpeg executable is also used in developer tests. |
| [aiortc](https://github.com/aiortc/aiortc) and [HTTPX](https://www.python-httpx.org/) | The helper uses these libraries for WebRTC and HTTP. |
| [Python](https://www.python.org/) and [PyInstaller](https://pyinstaller.org/) | PyInstaller packages the interpreter and the helper dependencies for local use. |

See [pyproject.toml](pyproject.toml) and [uv.lock](uv.lock) for direct dependencies and resolved versions. The installed Codex CLI, T3 Code, ngrok, Tailscale and OBS are optional external tools. Their software and service terms apply separately.

Before distributing **binaries**, inventory the actual libraries in the finished bundle, including codecs and transitive dependencies. Check their license, attribution, source and redistribution requirements for that build. The source license alone does not cover those components.
