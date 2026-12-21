#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ "${1:-}" != "--ui-only" ]]; then
  uv sync --frozen
  scripts/mediamtx.sh
  scripts/helper.sh
fi
swift build -c release
app="${OUTPUT_DIR:-$PWD/dist}/Open Glasses.app"
contents="$app/Contents"
mkdir -p "$contents"/{MacOS,Resources}
cp scripts/Info.plist "$contents/Info.plist"
cp .build/release/Glasses "$contents/MacOS/Glasses"
swift scripts/icon.swift "$contents/Resources/Glasses.icns"
if [[ "${1:-}" != "--ui-only" || ! -d "$contents/Resources/glasses-media" ]]; then
  rsync --archive --checksum .build/helper/bin/glasses-media/ "$contents/Resources/glasses-media/"
  cp .tools/mediamtx "$contents/Resources/"
  cp .tools/LICENSE "$contents/Resources/MediaMTX-LICENSE.txt"
fi
codesign --force --sign - "$app"
codesign --verify --deep --strict "$app"
echo "$app"
