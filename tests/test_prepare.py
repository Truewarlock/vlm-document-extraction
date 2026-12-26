from io import BytesIO

from PIL import Image

from document_extractor import config
from document_extractor.prepare import prepare_image


def test_photo_is_rotated_and_limited(tmp_path):
    path = tmp_path / "photo.jpg"
    exif = Image.Exif()
    exif[0x0112] = 6  # stored sideways, as phones do
    Image.new("RGB", (4000, 3000), "white").save(path, exif=exif)
    with Image.open(BytesIO(prepare_image(path))) as image:
        assert image.size == (config.MAX_IMAGE_SIDE * 3 // 4, config.MAX_IMAGE_SIDE)
