import json
from types import SimpleNamespace

import ollama
import pytest

from document_extractor.extract import ModelUnavailable, extract
from document_extractor.prepare import Prepared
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
    result = extract(Prepared(images=(b"image",)), client=client)
    assert result.error is None
    assert result.document.vendor == "MAGAZIN EXEMPLU SRL"
    assert client.request["options"]["temperature"] == 0


@pytest.mark.parametrize(
    ("content", "done_reason"), [("not json", "stop"), ("", "length"), ("{}", "stop")]
)
def test_bad_output_is_reported_and_kept(content, done_reason):
    result = extract(Prepared(text="x"), client=FakeClient(content, done_reason))
    assert result.document is None
    assert result.error
    assert result.raw_output == content


def test_pdf_text_is_sent_without_images():
    client = FakeClient(json.dumps(VALID))
    extract(Prepared(text="Total factura 12,50"), client=client)
    message = client.request["messages"][0]
    assert message["content"].endswith("Total factura 12,50")
    assert message["images"] == []


def test_stopped_ollama_is_not_a_document_error():
    # Port 9 (discard) has no server.
    with pytest.raises(ModelUnavailable, match="not running"):
        extract(Prepared(text="x"), client=ollama.Client("http://127.0.0.1:9", timeout=5))


def test_failed_request_is_a_document_error():
    client = FakeClient("")

    def chat(**kwargs):
        raise ollama.ResponseError("bad image", 400)

    client.chat = chat
    assert "bad image" in extract(Prepared(text="x"), client=client).error
