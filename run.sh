#!/usr/bin/env bash
set -euo pipefail
here="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$here/batch.py" --remote "Meta to Google Drive:album/Meta Glasses" --delete-after-photos "$@"
