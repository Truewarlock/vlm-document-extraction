"""Image cleanup. PDF text and page rendering follow in Milestone 2."""

from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps

from document_extractor import config


def prepare_image(path: Path) -> bytes:
    """Apply the EXIF rotation, limit the size and return a PNG."""
    with Image.open(path) as source:
        image = ImageOps.exif_transpose(source).convert("RGB")
    image.thumbnail((config.MAX_IMAGE_SIDE, config.MAX_IMAGE_SIDE))
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()
