"""Photo size boundaries, including multipart overhead and real image decoding."""

import io
import random

import pytest
from PIL import Image
from test_accounts import clients as clients
from test_accounts import login, upload

from poidem.services.media import prepare_photo
from poidem.settings import Settings

LIMIT = 10 * 1024 * 1024


@pytest.fixture(scope="module")
def ten_mib_png():
    # Incompressible synthetic pixels produce a genuine PNG larger than 3 MiB.
    pixels = random.Random(42).randbytes(2048 * 1700 * 3)
    stream = io.BytesIO()
    Image.frombytes("RGB", (2048, 1700), pixels).save(stream, "PNG")
    image = stream.getvalue()
    assert 3 * 1024 * 1024 < len(image) <= LIMIT
    # Valid trailing padding makes the exact byte boundary deterministic.
    return image + bytes(LIMIT - len(image))


def test_default_photo_limit_is_ten_mib():
    assert Settings.model_fields["photo_max_bytes"].default == LIMIT


@pytest.mark.parametrize(
    ("mode", "format_name", "color", "expected"),
    [
        ("RGB", "JPEG", (48, 80, 120), (48, 80, 120)),
        ("RGBA", "PNG", (48, 80, 120, 0), (255, 255, 255)),
    ],
)
def test_prepared_photo_keeps_orientation_and_drops_source_metadata(
    mode, format_name, color, expected
):
    source = Image.new(mode, (16, 32), color)
    exif = Image.Exif()
    exif[274] = 6
    exif[270] = "synthetic description"
    stream = io.BytesIO()
    source.save(stream, format_name, exif=exif, icc_profile=b"synthetic profile")
    prepared = prepare_photo(
        stream.getvalue(), f"image/{format_name.lower()}", Settings.model_construct()
    )
    with Image.open(io.BytesIO(prepared.content)) as result:
        assert result.size == (32, 16)
        assert not result.getexif()
        assert "icc_profile" not in result.info
        assert all(abs(a - b) <= 2 for a, b in zip(result.getpixel((8, 8)), expected, strict=True))


@pytest.mark.database
def test_exact_ten_mib_photo_passes_multipart_and_image_validation(clients, ten_mib_png):
    client = clients()
    account = login(client)
    response = upload(client, account, content=ten_mib_png)
    assert response.status_code == 201, response.text
    stored = client.get(response.json()["url"])
    assert stored.status_code == 200
    with Image.open(io.BytesIO(stored.content)) as image:
        assert image.size == (2048, 1700)
        assert image.format == "JPEG"


@pytest.mark.database
def test_photo_one_byte_over_limit_has_correct_message(clients, ten_mib_png):
    client = clients()
    account = login(client)
    response = upload(client, account, content=ten_mib_png + b"\x00")
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "PHOTO_TOO_LARGE"
    assert "10 МБ" in response.json()["error"]["message"]
