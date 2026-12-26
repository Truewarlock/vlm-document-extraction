import json
from types import SimpleNamespace

import pytest

from document_extractor.extract import extract_image
from test_schema import VALID


class FakeClient:
    def __init__(self, content, done_reason="stop"):
        self.response = SimpleNamespace(
            message=SimpleNamespace(content=content), done_reason=done_reason
        )

    def show(self, model):
        return SimpleNamespace(capabilities=["vision"])

    def chat(self, **kwargs):
        self.request = kwargs
        return self.response


def test_valid_output_is_parsed():
    client = FakeClient(json.dumps(VALID))
    result = extract_image(b"image", client=client)
    assert result.error is None
    assert result.document.vendor == "MAGAZIN EXEMPLU SRL"
    assert client.request["options"]["temperature"] == 0


@pytest.mark.parametrize(
    ("content", "done_reason"), [("not json", "stop"), ("", "length"), ("{}", "stop")]
)
def test_bad_output_is_reported_and_kept(content, done_reason):
    result = extract_image(b"image", client=FakeClient(content, done_reason))
    assert result.document is None
    assert result.error
    assert result.raw_output == content
