#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
version=v1.22.1
case "$(uname -m)" in
  arm64) arch=arm64; digest=eb73011e3fc8ad2e709bf962e7101417cfcf700d465125d55686bbe6a50e85ce ;;
  x86_64) arch=amd64; digest=f6b1df4e97b18c1e0ca1a76e4f687c2afcb78b4c49521680565b28262204ad51 ;;
  *) echo "This build requires a Mac with an Apple or Intel processor." >&2; exit 1 ;;
esac
mkdir -p .tools
archive=".tools/mediamtx_${version}_darwin_${arch}.tar.gz"
verify() { echo "$digest  $archive" | shasum -a 256 --check --status; }
if ! [[ -e "$archive" ]] || ! verify; then
  curl -fsSL --retry 3 "https://github.com/bluenviron/mediamtx/releases/download/$version/$(basename "$archive")" -o "$archive"
  verify || { echo "MediaMTX archive checksum failed" >&2; exit 1; }
fi
tar -xzf "$archive" -C .tools mediamtx mediamtx.yml LICENSE
.tools/mediamtx --version
