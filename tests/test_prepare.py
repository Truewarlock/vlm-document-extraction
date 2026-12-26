from io import BytesIO

import pytest
from PIL import Image

from document_extractor import config
from document_extractor.prepare import PrepareError, _is_usable, prepare
from pdf_files import write_scanned_pdf, write_text_pdf

LINES = ["ENERGIE DEMO SA", "Data emiterii: 05.02.2026", "Total factura curenta 107,89 lei"]


def test_photo_is_rotated_and_limited(tmp_path):
    path = tmp_path / "photo.JPG"
    exif = Image.Exif()
    exif[0x0112] = 6  # stored sideways, as phones do
    Image.new("RGB", (4000, 3000), "white").save(path, exif=exif)
    (png,) = prepare(path).images
    with Image.open(BytesIO(png)) as image:
        assert image.size == (config.MAX_IMAGE_SIDE * 3 // 4, config.MAX_IMAGE_SIDE)


def test_pdf_text_is_used_directly(tmp_path):
    path = tmp_path / "bill.pdf"
    write_text_pdf(path, [LINES, ["Page two " + "x" * 60]])
    prepared = prepare(path)
    assert prepared.images == ()
    assert "Total factura curenta 107,89 lei" in prepared.text
    assert prepared.text.index("ENERGIE") < prepared.text.index("Page two")


def test_scanned_pdf_is_rendered(tmp_path):
    path = tmp_path / "scan.pdf"
    write_scanned_pdf(path, 2)
    prepared = prepare(path)
    assert prepared.text == ""
    assert len(prepared.images) == 2
    with Image.open(BytesIO(prepared.images[0])) as image:
        assert max(image.size) == config.MAX_IMAGE_SIDE


def test_one_page_without_text_renders_the_whole_pdf(tmp_path):
    path = tmp_path / "mixed.pdf"
    write_text_pdf(path, [LINES, []])
    prepared = prepare(path)
    assert (prepared.text, len(prepared.images)) == ("", 2)


def test_too_long_pdfs_are_refused_instead_of_cut(tmp_path):
    scan, text = tmp_path / "scan.pdf", tmp_path / "text.pdf"
    write_scanned_pdf(scan, config.MAX_IMAGE_PAGES + 1)
    with pytest.raises(PrepareError, match="pages"):
        prepare(scan)
    write_text_pdf(text, [["x" * 60] * 40] * 10)
    with pytest.raises(PrepareError, match="text"):
        prepare(text)


def test_symbols_from_broken_fonts_are_not_text():
    assert _is_usable("Total de plată: 107,89 lei " * 3)
    assert not _is_usable("\ue001\ue002\ue003 " * 40)
    assert not _is_usable("Scanned by X")
