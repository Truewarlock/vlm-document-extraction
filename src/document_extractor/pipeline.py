"""Connects ingest, prepare, extract, validate and store.

    uv run python -m document_extractor.pipeline                  watch the inbox
    uv run python -m document_extractor.pipeline --once           process what is there, then stop
    uv run python -m document_extractor.pipeline --retry-failed   also try failed documents again

New files move from the inbox to data/files, and copies of known files to data/duplicates.
"""

import argparse
import logging
import shutil
import sys
import threading
import time
from collections.abc import Callable
from contextlib import nullcontext
from pathlib import Path

from document_extractor import config
from document_extractor.extract import (
    PROMPT_VERSION,
    Extraction,
    ModelUnavailable,
    extract,
)
from document_extractor.ingest import Inbox, hash_file, watch
from document_extractor.prepare import Prepared, prepare
from document_extractor.storage import AlreadyReviewed, Status, Storage, StoredDocument
from document_extractor.validate import find_issues

log = logging.getLogger(__name__)


class Pipeline:
    def __init__(
        self,
        storage: Storage,
        *,
        inbox: Path = config.INBOX_DIR,
        data: Path = config.DATA_DIR,
        extract: Callable[..., Extraction] = extract,
    ) -> None:
        self.storage = storage
        self.files = data / "files"
        self.duplicates = data / "duplicates"
        for folder in (inbox, self.files, self.duplicates):
            folder.mkdir(parents=True, exist_ok=True)
        self.inbox = Inbox(inbox)
        self._extract = extract

    def add(self, path: Path) -> int | None:
        """Register a file and move it out of the inbox. Return None for a duplicate."""
        file_hash = hash_file(path)
        target = self.files / f"{file_hash}{path.suffix.lower()}"
        # Registered before moving: if the program stops in between, the file is still in
        # the inbox and the next run finishes the move below.
        document_id = self.storage.add_file(file_hash, target)
        if document_id is None:
            known = self.storage.find_by_hash(file_hash)
            if known.file_path.exists():
                shutil.move(path, _free_name(self.duplicates / path.name))
                log.info("%s: duplicate of document %d", path.name, known.id)
                return None
            document_id, target = known.id, known.file_path
        shutil.move(path, target)
        log.info("%s: added as document %d", path.name, document_id)
        return document_id

    def process(self, stored: StoredDocument) -> Status:
        """Extract, validate and store one document."""
        try:
            prepared = prepare(stored.file_path)
        except Exception as exc:  # a damaged file can raise anything, and must not stop the rest
            error = f"Cannot read the file: {exc}"
            result = Extraction(None, "", config.MODEL, PROMPT_VERSION, 0.0, error)
            return self._save(stored.id, result, Prepared())

        result = self._extract(prepared)
        status = self._save(stored.id, result, prepared)
        if status is Status.FAILED:
            # At temperature 0 the same input gives the same answer, so change it.
            result = self._extract(prepared, temperature=config.RETRY_TEMPERATURE)
            status = self._save(stored.id, result, prepared)
        return status

    def _save(self, document_id: int, result: Extraction, prepared: Prepared) -> Status:
        issues = find_issues(result.document) if result.document else []
        status = self.storage.save_extraction(document_id, result, issues, prepared.text)
        reason = result.error or ", ".join(issues)
        log.info(
            "document %d: %s in %.1f s%s",
            document_id,
            status,
            result.duration_seconds,
            f" ({reason})" if reason else "",
        )
        return status

    def process_all(self, status: Status = Status.PENDING) -> None:
        """Oldest first, one at a time: the GPU only fits one."""
        for stored in reversed(self.storage.search(status=status)):
            try:
                self.process(stored)
            except AlreadyReviewed:
                log.info("document %d: reviewed by hand in the meantime, kept", stored.id)

    def run(self, stop: threading.Event | None = None, *, once: bool = False) -> None:
        """Process the inbox until `stop` is set, or until it is empty with `once`."""
        stop = stop or threading.Event()
        changed = threading.Event()
        give_up = time.monotonic() + config.LOCKED_FILE_SECONDS
        with nullcontext() if once else watch(self.inbox.folder, changed):
            while not stop.is_set():
                changed.clear()  # before scanning, so that no change is missed
                ready, copying = self.inbox.scan()
                for path in ready:
                    try:
                        self.add(path)
                    except OSError as exc:
                        log.warning("%s: will try again: %s", path.name, exc)
                        copying = True
                wait = config.SCAN_SECONDS
                try:
                    self.process_all()
                except ModelUnavailable as exc:
                    if once:
                        raise
                    log.warning("%s. Trying again in %d s", exc, config.MODEL_RETRY_SECONDS)
                    wait = config.MODEL_RETRY_SECONDS
                if copying and once and time.monotonic() > give_up:
                    log.warning("Some files in the inbox are still in use, so they were skipped")
                    return
                if copying:
                    stop.wait(config.FILE_SETTLE_SECONDS / 2)
                elif once:
                    return
                else:
                    _wait(changed, stop, wait)


def _wait(changed: threading.Event, stop: threading.Event, seconds: float) -> None:
    """Wake up on a folder change, and check `stop` every second."""
    for _ in range(round(seconds)):
        if stop.is_set() or changed.wait(1):
            return


def _free_name(path: Path) -> Path:
    candidate, number = path, 2
    while candidate.exists():
        candidate = path.with_stem(f"{path.stem} ({number})")
        number += 1
    return candidate


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract the documents in the inbox.")
    parser.add_argument("--once", action="store_true", help="stop when the inbox is empty")
    parser.add_argument("--retry-failed", action="store_true", help="try failed ones again")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    with Storage() as storage:
        pipeline = Pipeline(storage)
        try:
            if args.retry_failed:
                pipeline.process_all(Status.FAILED)
            if not args.once:
                log.info("Watching %s. Press Ctrl+C to stop.", config.INBOX_DIR)
            pipeline.run(once=args.once)
        except ModelUnavailable as exc:
            print(exc, file=sys.stderr)
            return 1
        except KeyboardInterrupt:
            log.info("Stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
