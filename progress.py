"""Single-line terminal progress for local and rclone transfers."""

import json
import os
import shutil
import subprocess
import sys
from threading import Event, Lock, Timer

MIB = 1024 * 1024


class ProgressLine:
    def __init__(self):
        self.lock = Lock()
        self.visible = False

    @property
    def live(self):
        if not sys.stdout.isatty() or os.environ.get("TERM") == "dumb":
            return False
        if os.name == "nt":
            return any(os.environ.get(name) for name in ("WT_SESSION", "TERM", "TERM_PROGRAM", "ANSICON"))
        return True

    def _clear(self):
        if self.visible:
            sys.stdout.write("\r\x1b[2K")
            sys.stdout.flush()
            self.visible = False

    def clear(self):
        with self.lock:
            self._clear()

    def show(self, label, value=None, total=None, *, detail="", log=None):
        if not self.live:
            if log is not None:
                print(log, flush=True)
            return
        width = max(12, shutil.get_terminal_size((80, 24)).columns - 1)
        slots = min(20, max(6, width // 4))
        if total:
            fraction = min(1.0, max(0.0, value / total))
            filled = int(slots * fraction)
            bar = "#" * filled + "-" * (slots - filled)
            status = f"[{bar}] {fraction:.0%}"
        elif value is not None:
            # With a chunked request the total is unknown, so show bytes and activity.
            head = int(value / (64 * 1024)) % slots
            bar = "-" * head + ">" + "-" * (slots - head - 1)
            status = f"[{bar}]"
        else:
            status = ""
        tail = " ".join(part for part in (status, detail) if part)
        label_space = max(0, width - len(tail) - 1)
        if len(label) > label_space and label_space >= 4:
            label = label[:label_space - 3] + "..."
        else:
            label = label[:label_space]
        rendered = " ".join(part for part in (label, tail) if part)[:width]
        with self.lock:
            sys.stdout.write("\r\x1b[2K" + rendered)
            sys.stdout.flush()
            self.visible = True

    def note(self, message, *, file=None):
        with self.lock:
            self._clear()
            print(message, file=file, flush=True)


screen = ProgressLine()


def cloud_copy(command, timeout, label, size):
    if not screen.live:
        subprocess.run([*command, "--stats", "0"], check=True, timeout=timeout)
        return

    command = [*command, "--use-json-log", "--stats", "500ms", "--stats-log-level", "NOTICE"]
    screen.show(label, 0, size, detail=f"0.0/{size / MIB:.1f} MiB")
    expired = Event()
    with subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                          encoding="utf-8", errors="replace") as process:
        def stop_on_timeout():
            if process.poll() is None:
                expired.set()
                process.kill()

        timer = Timer(timeout, stop_on_timeout)
        timer.daemon = True
        timer.start()
        try:
            for line in process.stderr:
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    screen.note(line.rstrip(), file=sys.stderr)
                    continue
                stats = record.get("stats")
                if stats is None:
                    if record.get("msg"):
                        screen.note(record["msg"].rstrip(), file=sys.stderr)
                    continue
                transfers = stats.get("transferring") or []
                done = transfers[0].get("bytes", 0) if transfers else stats.get("bytes", 0)
                if isinstance(done, (int, float)):
                    done = min(size, max(0, done))
                    screen.show(label, done, size, detail=f"{done / MIB:.1f}/{size / MIB:.1f} MiB")
            status = process.wait()
        except BaseException:
            process.kill()
            raise
        finally:
            timer.cancel()
    if expired.is_set():
        raise subprocess.TimeoutExpired(command, timeout)
    if status:
        raise subprocess.CalledProcessError(status, command)
