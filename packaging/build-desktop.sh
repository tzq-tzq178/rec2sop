#!/usr/bin/env bash
# Build the rec2sop desktop binary for the current OS.
# PyInstaller cannot cross-compile: run on Windows for .exe,
# macOS for .app, Linux for the ELF. Output: dist/rec2sop(.exe)
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -m pip install --quiet pyinstaller Pillow
python3 -m PyInstaller --noconfirm packaging/rec2sop.spec
echo "built: dist/rec2sop (ffmpeg must be on PATH at runtime)"
