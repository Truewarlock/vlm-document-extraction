"""Turn a file into model input: the text of a PDF, or images of its pages."""

import unicodedata
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image, ImageOps

from document_extractor import config

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png"}
SUPPORTED_SUFFIXES = IMAGE_SUFFIXES | {".pdf"}


class PrepareError(ValueError):
    """The file cannot be sent to the model."""


@dataclass(frozen=True)
class Prepared:
    """Either `text` or `images` is filled in."""

    text: str = ""
    images: tuple[bytes, ...] = ()


def prepare(path: Path) -> Prepared:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return _prepare_pdf(path)
    if suffix in IMAGE_SUFFIXES:
        with Image.open(path) as image:
            return Prepared(images=(_to_png(ImageOps.exif_transpose(image)),))
    raise PrepareError(f"Unsupported file type: {path.suffix}")


def render_pages(path: Path, limit: int) -> list[bytes]:
    """The first pages as images, for showing to a person."""
    if path.suffix.lower() == ".pdf":
        with pdfium.PdfDocument(path.read_bytes()) as pdf:
            return [_render(pdf[index]) for index in range(min(len(pdf), limit))]
    return list(prepare(path).images)


def _prepare_pdf(path: Path) -> Prepared:
    # Read first, so that no handle stays open on the file.
    with pdfium.PdfDocument(path.read_bytes()) as pdf:
        pages = [pdf[index].get_textpage().get_text_bounded() for index in range(len(pdf))]
        if pages and all(map(_is_usable, pages)):
            text = "\n\n".join(page.replace("\r\n", "\n").strip() for page in pages)
            if len(text) > config.MAX_TEXT_CHARS:
                raise PrepareError(f"The PDF has too much text: {len(text)} characters")
            return Prepared(text=text)
        # One page without text is enough to need images: it may hold the total.
        if len(pdf) > config.MAX_IMAGE_PAGES:
            raise PrepareError(f"The scanned PDF has too many pages: {len(pdf)}")
        return Prepared(images=tuple(_render(pdf[index]) for index in range(len(pdf))))


def _is_usable(text: str) -> bool:
    """False for scans, and for fonts that extract as meaningless symbols."""
    characters = [c for c in text if not c.isspace()]
    if len(characters) < config.MIN_PAGE_TEXT_CHARS:
        return False
    # Categories: control, private use, unassigned. U+FFFD marks an unknown character.
    broken = sum(c == "\ufffd" or unicodedata.category(c) in {"Cc", "Co", "Cn"} for c in characters)
    return broken / len(characters) < 0.05


def _render(page: pdfium.PdfPage) -> bytes:
    scale = config.MAX_IMAGE_SIDE / max(page.get_size())
    return _to_png(page.render(scale=scale).to_pil())


def _to_png(image: Image.Image) -> bytes:
    image = image.convert("RGB")
    image.thumbnail((config.MAX_IMAGE_SIDE, config.MAX_IMAGE_SIDE))
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()
