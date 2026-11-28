"""Operating-system paths and local concurrency for Glasses Relay."""

from contextlib import contextmanager
import ipaddress
import os
from pathlib import Path
import socket
import sys


@contextmanager
def file_lock(path):
    """Hold a nonblocking process lock. The lock file itself is kept in place."""
    with path.open("a+b") as handle:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def data_home():
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/GlassesRelay"
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "GlassesRelay"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "glasses-relay"


def token_path():
    # Preserve the default token location used by previous releases.
    return Path.home() / ".config/glasses-relay/upload-token"


def lan_address():
    """Get the default-route IPv4 address without sending a packet."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))
            address = ipaddress.IPv4Address(probe.getsockname()[0])
            if not (address.is_loopback or address.is_unspecified or address.is_link_local):
                return str(address)
    except OSError:
        pass
    return ""
