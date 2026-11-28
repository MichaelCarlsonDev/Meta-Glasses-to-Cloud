#!/bin/bash
set -euo pipefail
umask 077

if [[ "$(uname -s)" != Darwin ]]; then
    printf 'Use receive.py directly on Linux.\n' >&2
    exit 1
fi
if [[ "$#" -ne 1 ]]; then
    printf 'Usage: bash macos/install-receiver.sh MAC_HOME_WIFI_IPV4\n' >&2
    exit 2
fi
python_path="$(command -v python3)" || { printf 'Install Python 3.10+ first.\n' >&2; exit 1; }
project_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
agent="$HOME/Library/LaunchAgents/org.glassesrelay.receiver.plist"
domain="gui/$(id -u)"
if [[ -e "$agent" ]]; then
    printf 'A receiver is already installed. See the README to stop or reconfigure it.\n' >&2
    exit 1
fi
if ! launchctl print "$domain" >/dev/null 2>&1; then
    printf 'Run this from Terminal while logged into your Mac desktop.\n' >&2
    exit 1
fi
"$python_path" - "$project_dir" "$agent" "$python_path" "$1" <<'PY'
import ipaddress
from pathlib import Path
import plistlib
import shutil
import sys

if sys.version_info < (3, 10):
    sys.exit("Install Python 3.10+ first.")
project, agent, python, bind = sys.argv[1:]
try:
    address = ipaddress.IPv4Address(bind)
except ValueError:
    sys.exit("Pass your Mac's numeric local IPv4 address.")
private = ("192.168.0.0/16", "172.16.0.0/12", "10.0.0.0/8")
if not any(address in ipaddress.IPv4Network(block) for block in private):
    sys.exit("Use the Mac's private home-network address.")
app = Path.home() / "Library/Application Support/GlassesRelay/Receiver"
app.mkdir(parents=True, mode=0o700, exist_ok=True)
Path(agent).parent.mkdir(parents=True, mode=0o700, exist_ok=True)
for filename in ("relay.py", "receive.py", "progress.py", "host.py"):
    shutil.copyfile(Path(project) / filename, app / filename)
job = {
    "Label": "org.glassesrelay.receiver",
    "ProgramArguments": [python, str(app / "receive.py"), "--bind", str(address)],
    "RunAtLoad": True,
    "KeepAlive": True,
    "ThrottleInterval": 30,
    "StandardOutPath": str(app / "receiver.log"),
    "StandardErrorPath": str(app / "receiver.log"),
}
with open(agent, "xb") as file:
    plistlib.dump(job, file)
PY
if ! launchctl bootstrap "$domain" "$agent"; then
    mv "$agent" "$agent.failed"
    printf 'The receiver could not start. The plist was moved aside for inspection.\n' >&2
    exit 1
fi
printf 'Receiver installed for http://%s:8788\n' "$1"
printf 'Once it starts, find the upload token at %s/.config/glasses-relay/upload-token\n' "$HOME"
