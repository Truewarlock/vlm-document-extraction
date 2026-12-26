import subprocess

from document_extractor import config


def test_private_paths_are_ignored_by_git():
    for path in (config.INBOX_DIR / "receipt.jpg", config.DB_PATH):
        result = subprocess.run(
            ["git", "check-ignore", "-q", str(path)], cwd=config.PROJECT_ROOT
        )
        assert result.returncode == 0, f"{path} is not ignored"
