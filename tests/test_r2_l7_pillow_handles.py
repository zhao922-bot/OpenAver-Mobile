import io
from unittest.mock import Mock

from PIL import Image
import pytest

from core import actress_photo
from core.focal import detector


@pytest.fixture
def cover(tmp_path, monkeypatch):
    path = tmp_path / 'cover.tiff'
    with Image.new('RGB', (160, 100), 'blue') as image:
        image.save(path)
    # Keep the image and its underlying file alive to detect reliance on GC.
    opened = []
    original_open = Image.open

    def track(*args, **kwargs):
        image = original_open(*args, **kwargs)
        opened.append((image, image.fp))
        return image

    monkeypatch.setattr(Image, 'open', track)
    return str(path), opened, original_open


@pytest.mark.parametrize('work_width,fail', [(200, False), (80, True)])
def test_focal_detection_releases_image_on_return_and_error(cover, monkeypatch, work_width, fail):
    path, opened, _ = cover
    monkeypatch.delenv('OPENAVER_FOCAL_NATIVE', raising=False)
    detect = Mock(side_effect=ValueError('fixture') if fail else None, return_value=[])
    monkeypatch.setattr(detector, 'detect_faces', detect)
    assert detector.detect_focal_with_status(path, 0.75, work_width) == (None, 'failed' if fail else 'no_face')
    detect.assert_called_once()
    assert len(opened) == 1 and opened[0][1].closed


@pytest.mark.parametrize('crop_spec', ['v1', 'unknown'])
def test_cover_crop_closes_source_even_on_early_return(cover, crop_spec):
    path, opened, original_open = cover
    result = actress_photo.crop_video_cover(path, crop_spec)
    assert len(opened) == 1 and opened[0][1].closed
    if crop_spec == 'unknown':
        assert result is None
    else:
        with original_open(io.BytesIO(result)) as portrait:
            assert (portrait.format, portrait.size) == ('JPEG', (60, 80))
