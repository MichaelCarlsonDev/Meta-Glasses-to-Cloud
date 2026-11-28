#!/bin/bash
set -euo pipefail

if [[ "$(uname -s)" != "Darwin" ]]; then
    printf 'Build the Mac app on macOS. The folder relay can run directly with Python.\n' >&2
    exit 1
fi

project_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
python_path="$(command -v python3)" || { printf 'Install Python 3.10+ first.\n' >&2; exit 1; }
rclone_path="$(command -v rclone)" || { printf 'Install rclone first.\n' >&2; exit 1; }
xcode-select -p >/dev/null 2>&1 || { printf 'Install Apple Command Line Tools with xcode-select --install.\n' >&2; exit 1; }
"$python_path" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else "Python 3.10+ is required")'
destination="${1:-$HOME/Applications/Glasses Relay.app}"
if [[ "$destination" != /* || "$destination" != *.app ]]; then
    printf 'Pass an absolute destination ending in .app.\n' >&2
    exit 1
fi
if [[ -e "$destination" || -L "$destination" ]]; then
    printf 'The app already exists at %s. Quit it and move it aside before rebuilding.\n' "$destination" >&2
    exit 1
fi

build_dir="$(mktemp -d)"
trap 'rm -rf -- "$build_dir"' EXIT
bundle="$build_dir/Glasses Relay.app"
mkdir -p "$bundle/Contents/MacOS" "$bundle/Contents/Resources"
cp "$project_dir/macos/Info.plist" "$bundle/Contents/"
cp "$project_dir/relay.py" "$bundle/Contents/Resources/"
cp "$project_dir/progress.py" "$bundle/Contents/Resources/"
cp "$project_dir/host.py" "$bundle/Contents/Resources/"
"$python_path" - "$bundle/Contents/Resources/runtime.json" "$python_path" "$rclone_path" <<'PY'
import json
from pathlib import Path
import sys
Path(sys.argv[1]).write_text(json.dumps(dict(python=sys.argv[2], rclone=sys.argv[3])))
PY
xcrun --sdk macosx swiftc -parse-as-library -swift-version 5 -O \
    -target "$(uname -m)-apple-macosx13.0" "$project_dir/macos/GlassesRelay.swift" \
    -o "$bundle/Contents/MacOS/GlassesRelay"
codesign --force --sign - "$bundle"
codesign --verify --strict "$bundle"
mkdir -p "$(dirname "$destination")"
ditto "$bundle" "$destination"
open "$destination"
printf 'Installed %s\n' "$destination"
