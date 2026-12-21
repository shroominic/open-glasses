#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p .build/helper
.venv/bin/pyinstaller --noconfirm --log-level WARN --onedir --name glasses-media \
  --specpath .build/helper --workpath .build/helper/cache --distpath .build/helper/bin \
  --paths "$PWD" --collect-submodules av --collect-submodules aiortc \
  --copy-metadata aiortc --copy-metadata av bridge/main.py
