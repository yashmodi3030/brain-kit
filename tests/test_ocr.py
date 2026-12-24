import io

import pytest
import samples

from brain_kit.extract import ocr_engine

pytestmark = pytest.mark.skipif(ocr_engine() is None, reason="no OCR installed")


@pytest.mark.parametrize("name,fmt", [("photo.png", "PNG"), ("scan.pdf", "PDF")])
def test_text_in_pictures_is_read(world, name, fmt):
    world.drop(name, samples.picture(fmt=fmt))
    world.run()
    assert "PELICAN" in world.prompts() and world.item(name)["status"] == "done"


def test_password_in_a_picture_is_held(world):
    world.drop("shot.png", samples.picture(samples.PW))
    world.run()
    assert world.item("shot.png")["status"] == "held" and not world.prompts()
