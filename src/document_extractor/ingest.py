"""File hashing and folder watching."""

import hashlib
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from document_extractor import config
from document_extractor.prepare import SUPPORTED_SUFFIXES


def hash_file(path: Path) -> str:
    """Identify a file by its content, whatever its name."""
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


class Inbox:
    """Finds files that have finished copying.

    It scans the folder instead of trusting individual events, so files that were dropped
    while the program was closed are found too.
    """

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self._seen: dict[Path, tuple[tuple[int, int], float]] = {}

    def scan(self) -> tuple[list[Path], bool]:
        """Return the finished files, and whether others are still being copied."""
        now = time.monotonic()
        seen, ready = {}, []
        for path in sorted(self.folder.iterdir()):
            if path.suffix.lower() not in SUPPORTED_SUFFIXES or not path.is_file():
                continue
            try:
                stat = path.stat()
            except FileNotFoundError:
                continue
            if stat.st_size == 0:  # a copy that has just started, or nothing to extract
                continue
            state = (stat.st_size, stat.st_mtime_ns)
            old_state, since = self._seen.get(path, (None, now))
            if state != old_state:
                since = now
            seen[path] = (state, since)
            if now - since >= config.FILE_SETTLE_SECONDS and _can_open(path):
                ready.append(path)
        self._seen = seen
        return ready, len(ready) < len(seen)


def _can_open(path: Path) -> bool:
    """Windows refuses to open a file while another program is still writing it."""
    try:
        with path.open("rb"):
            return True
    except OSError:
        return False


def free_name(path: Path) -> Path:
    candidate, number = path, 2
    while candidate.exists():
        candidate = path.with_stem(f"{path.stem} ({number})")
        number += 1
    return candidate


def save_to_folder(folder: Path, name: str, content: bytes) -> Path:
    """Write a file under a name that is ignored until it is complete, then rename it."""
    folder.mkdir(parents=True, exist_ok=True)
    target = free_name(folder / Path(name).name)
    partial = target.with_name(target.name + ".part")
    partial.write_bytes(content)
    return partial.rename(target)


@contextmanager
def watch(folder: Path, changed: threading.Event) -> Iterator[None]:
    """Set `changed` whenever something happens in the folder."""

    class Handler(FileSystemEventHandler):
        def on_any_event(self, event: FileSystemEvent) -> None:
            changed.set()

    observer = Observer()
    observer.schedule(Handler(), str(folder))
    observer.start()
    try:
        yield
    finally:
        observer.stop()
        observer.join()
