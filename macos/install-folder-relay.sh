#!/bin/bash
set -euo pipefail
umask 077

if [[ "$(uname -s)" != Darwin ]]; then
    printf 'This installer is for macOS. Use relay.py directly on Linux.\n' >&2
    exit 1
fi
if [[ "$#" -lt 1 || "$#" -gt 2 ]]; then
    printf 'Usage: bash macos/install-folder-relay.sh "archive:Meta Glasses" [absolute-inbox-path]\n' >&2
    exit 2
fi
python_path="$(command -v python3)" || { printf 'Install Python 3.10+ first.\n' >&2; exit 1; }
rclone_path="$(command -v rclone)" || { printf 'Install rclone first.\n' >&2; exit 1; }
config="$("$rclone_path" config file | tail -n 1)"
project_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
agent="$HOME/Library/LaunchAgents/org.glassesrelay.folder.plist"
domain="gui/$(id -u)"
if [[ -e "$agent" ]]; then
    printf 'A folder relay is already installed. See the README to stop or reconfigure it.\n' >&2
    exit 1
fi
if ! launchctl print "$domain" >/dev/null 2>&1; then
    printf 'Run this from Terminal while logged into your Mac desktop.\n' >&2
    exit 1
fi
inbox="${2:-$HOME/GlassesInbox}"
"$python_path" - "$project_dir/relay.py" "$agent" "$python_path" "$rclone_path" "$config" "$1" "$inbox" <<'PY'
import hashlib
import os
from pathlib import Path
import plistlib
import re
import shutil
import sys

if sys.version_info < (3, 10):
    sys.exit("Install Python 3.10+ first.")

source, agent, python, rclone, config, remote, inbox_arg = sys.argv[1:]
name, separator, folder = remote.partition(":")
if (not separator or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_. -]*", name)
        or "\n" in folder or "\r" in folder or "\\" in folder or folder.startswith("/")
        or {".", ".."}.intersection(folder.split("/"))):
    sys.exit("Use a named rclone remote and a relative path, for example archive:Meta Glasses.")
if not Path(config).is_file():
    sys.exit("Run rclone config first to set up your cloud storage.")
home = Path.home()
inbox = Path(inbox_arg)
if not inbox.is_absolute():
    sys.exit("Pass an absolute inbox path.")
inbox = inbox.resolve()
app = home / "Library/Application Support/GlassesRelay/FolderRelay"
# Keep credentials and state outside the shared media folder.
state_name = name + ":" + folder.rstrip("/")
state = (app / hashlib.sha256(state_name.encode()).hexdigest() / "state").resolve()
if state.is_relative_to(inbox) or inbox.is_relative_to(state):
    sys.exit("Use a dedicated inbox separate from the relay's state directory.")
for directory in (inbox, app, state, Path(agent).parent):
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
script = app / "relay.py"
shutil.copyfile(source, script)
shutil.copyfile(Path(source).with_name("progress.py"), app / "progress.py")
shutil.copyfile(Path(source).with_name("host.py"), app / "host.py")
job = {
    "Label": "org.glassesrelay.folder",
    "ProgramArguments": [python, str(script), "once", "--source", str(inbox),
                         "--state", str(state), "--remote", state_name, "--rclone", rclone,
                         "--settle-seconds", "30"],
    "EnvironmentVariables": {"RCLONE_CONFIG": os.path.abspath(config), "PYTHONUNBUFFERED": "1"},
    "RunAtLoad": True,
    "StartInterval": 60,
    "StandardOutPath": "/dev/null",
    "StandardErrorPath": str(app / "errors.log"),
}
with open(agent, "xb") as file:
    plistlib.dump(job, file)
PY
if ! launchctl bootstrap "$domain" "$agent"; then
    mv "$agent" "$agent.failed"
    printf 'The relay could not start. The generated plist was moved aside for inspection.\n' >&2
    exit 1
fi
printf 'Watching %s for uploads to %s\n' "$inbox" "$1"
