import json
import threading
import time

import pytest
from PIL import Image

from document_extractor import config
from document_extractor.extract import Extraction, ModelUnavailable
from document_extractor.ingest import Inbox
from document_extractor.pipeline import Pipeline
from document_extractor.schema import Document
from document_extractor.storage import Status, Storage
from test_schema import VALID

GOOD = Extraction(Document.model_validate_json(json.dumps(VALID)), "{}", "m", "1", 1.0)
BAD = Extraction(None, "junk", "m", "1", 1.0, "not JSON")


class FakeModel:
    """Gives the answers in order, then repeats the last one."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.temperatures = []

    def __call__(self, prepared, temperature=0):
        self.temperatures.append(temperature)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(config, "FILE_SETTLE_SECONDS", 0.05)
    monkeypatch.setattr(config, "MODEL_RETRY_SECONDS", 1)


@pytest.fixture
def make(tmp_path):
    with Storage(tmp_path / "data" / "test.db") as storage:
        yield lambda *answers: Pipeline(
            storage,
            inbox=tmp_path / "inbox",
            data=tmp_path / "data",
            extract=FakeModel(*answers),
        )


def drop(pipeline, name="a.png", color="white"):
    path = pipeline.inbox.folder / name
    Image.new("RGB", (20, 20), color).save(path)
    return path


def names(folder):
    return sorted(p.name for p in folder.iterdir())


def test_file_goes_from_inbox_to_database(make):
    pipeline = make(GOOD)
    drop(pipeline)
    pipeline.run(once=True)
    (stored,) = pipeline.storage.search()
    assert stored.status is Status.ACCEPTED
    assert stored.document == GOOD.document
    assert stored.file_path.parent == pipeline.files and stored.file_path.exists()
    assert names(pipeline.inbox.folder) == []


def test_duplicates_are_set_aside_and_not_extracted(make):
    pipeline = make(GOOD)
    for _ in range(3):
        drop(pipeline)
        pipeline.run(once=True)
    assert len(pipeline.storage.search()) == 1
    assert names(pipeline.duplicates) == ["a (2).png", "a.png"]
    assert len(pipeline._extract.temperatures) == 1


def test_invalid_output_is_retried_once_with_another_temperature(make):
    pipeline = make(BAD, GOOD)
    drop(pipeline)
    pipeline.run(once=True)
    assert pipeline.storage.search()[0].status is Status.ACCEPTED
    assert pipeline._extract.temperatures == [0, config.RETRY_TEMPERATURE]


def test_document_fails_after_one_retry_and_can_be_tried_again(make):
    pipeline = make(BAD, BAD, GOOD)
    drop(pipeline)
    pipeline.run(once=True)
    assert pipeline.storage.search()[0].status is Status.FAILED
    assert len(pipeline._extract.temperatures) == 2
    pipeline.process_all(Status.FAILED)
    assert pipeline.storage.search()[0].status is Status.ACCEPTED


def test_damaged_file_does_not_stop_the_others(make):
    pipeline = make(GOOD)
    (pipeline.inbox.folder / "a.pdf").write_bytes(b"not a pdf")
    (pipeline.inbox.folder / "b.jpg").write_bytes(b"not an image")
    drop(pipeline, "c.png")
    pipeline.run(once=True)
    statuses = [d.status for d in pipeline.storage.search()]
    assert sorted(statuses) == [Status.ACCEPTED, Status.FAILED, Status.FAILED]


def test_document_stays_pending_while_ollama_is_down(make):
    pipeline = make(ModelUnavailable("down"), GOOD)
    drop(pipeline)
    with pytest.raises(ModelUnavailable):
        pipeline.run(once=True)
    assert pipeline.storage.search()[0].status is Status.PENDING
    pipeline.run(once=True)
    assert pipeline.storage.search()[0].status is Status.ACCEPTED


def test_review_during_extraction_wins(make):
    pipeline = make(BAD)
    drop(pipeline)
    pipeline.run(once=True)
    stored = pipeline.storage.search()[0]

    def review_meanwhile(prepared, temperature=0):
        pipeline.storage.save_review(stored.id, GOOD.document)
        return BAD

    pipeline._extract = review_meanwhile
    pipeline.process_all(Status.FAILED)
    assert pipeline.storage.get(stored.id).status is Status.REVIEWED


def test_interrupted_move_is_finished(make):
    pipeline = make(GOOD)
    path = drop(pipeline)
    document_id = pipeline.add(path)
    stored = pipeline.storage.get(document_id)
    stored.file_path.rename(path)  # as if the program stopped before moving it
    assert pipeline.add(path) == document_id
    assert stored.file_path.exists() and names(pipeline.duplicates) == []


def test_once_gives_up_on_a_locked_file(make, monkeypatch):
    monkeypatch.setattr(config, "LOCKED_FILE_SECONDS", 0.2)
    monkeypatch.setattr("document_extractor.ingest._can_open", lambda path: False)
    pipeline = make(GOOD)
    path = drop(pipeline)
    pipeline.run(once=True)
    assert path.exists() and pipeline.storage.search() == []


def test_growing_empty_and_unsupported_files_wait(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "FILE_SETTLE_SECONDS", 0.2)
    inbox = Inbox(tmp_path)
    growing = tmp_path / "a.pdf"
    growing.write_bytes(b"1")
    (tmp_path / "empty.pdf").touch()
    (tmp_path / "notes.txt").write_text("x")
    assert inbox.scan() == ([], True)
    time.sleep(0.25)
    growing.write_bytes(b"12")
    assert inbox.scan() == ([], True)
    time.sleep(0.25)
    assert inbox.scan() == ([growing], False)


def test_watching_picks_up_a_new_file(make, tmp_path):
    ready = make(GOOD)
    stop = threading.Event()

    def work():  # a connection belongs to one thread
        with Storage(tmp_path / "data" / "test.db") as storage:
            Pipeline(
                storage, inbox=tmp_path / "inbox", data=tmp_path / "data", extract=FakeModel(GOOD)
            ).run(stop)

    thread = threading.Thread(target=work)
    thread.start()
    try:
        time.sleep(0.5)  # let it go idle first, so that the folder event has to wake it
        drop(ready)
        deadline = time.monotonic() + 10
        while not ready.storage.search(status=Status.ACCEPTED) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert ready.storage.search(status=Status.ACCEPTED)
    finally:
        stop.set()
        thread.join(10)
    assert not thread.is_alive()
