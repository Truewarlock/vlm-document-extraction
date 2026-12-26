import subprocess
import sys

import pytest

from document_extractor import config
from document_extractor.presence import is_pipeline_running, pipeline_running

HOLD_LOCK = """
import sys, time
from pathlib import Path
from document_extractor import config
from document_extractor.presence import pipeline_running
config.DB_PATH = Path(sys.argv[1])
with pipeline_running():
    print("locked", flush=True)
    time.sleep(60)
"""


@pytest.fixture(autouse=True)
def database(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "data" / "test.db")


def test_running_until_the_last_pipeline_stops():
    assert not is_pipeline_running()
    with pipeline_running():
        with pipeline_running():
            assert is_pipeline_running()
        assert is_pipeline_running()
    assert not is_pipeline_running()


def test_killed_pipeline_counts_as_stopped():
    command = [sys.executable, "-c", HOLD_LOCK, str(config.DB_PATH)]
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as process:
        try:
            assert process.stdout.readline() == "locked\n"
            assert is_pipeline_running()
        finally:
            if sys.platform == "win32":  # the venv's python.exe starts a second process
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], check=True)
            else:
                process.kill()
    assert not is_pipeline_running()
