import cv2
import numpy as np
import pytest

from crowdguard.camera_quality import assess_camera


def scene():
    rng = np.random.default_rng(21)
    image = np.full((216, 384, 3), 90, np.uint8)
    for x, y in rng.integers([0, 0], [384, 216], (240, 2)):
        cv2.circle(image, (int(x), int(y)), 4, (240, 230, 180), -1)
    return image


def assess(*samples):
    return assess_camera(samples, width=1600, height=900)


def test_reference_is_compact_repeatable_and_uses_source_size():
    image = scene()
    result = assess(image, image, image)
    assert result.sampled_frames == 3 and (result.width, result.height) == (1600, 900)
    assert result.flags == []
    assert len(result.fingerprint) == 64
    assert result.fingerprint == assess(image).fingerprint
    assert assess().flags == ["unavailable"]


@pytest.mark.parametrize("level", [0, 128, 255])
def test_flat_or_blocked_lens_does_not_create_a_reusable_view(level):
    flat = np.full_like(scene(), level)
    quality = assess(flat, flat)
    assert "obstructed" in quality.flags
    assert ("dark" in quality.flags) == (level == 0)
    assert quality.fingerprint is None


def test_blur_light_changes_and_displacement_are_distinct():
    image = scene()
    assert "blurred" in assess(cv2.GaussianBlur(image, (25, 25), 5)).flags
    assert "dark" in assess(image // 8).flags
    assert "view_changed" not in assess(image, cv2.convertScaleAbs(image, alpha=.7)).flags
    moved = np.roll(image, 55, axis=1)
    assert "view_changed" in assess(image, moved).flags
    assert "view_changed" not in assess(image, np.roll(image, 2, axis=1)).flags


def test_substantial_flat_cover_and_single_bad_sample_are_reported():
    image = scene()
    covered = image.copy()
    covered[:, :300] = 0
    assert "obstructed" in assess(image, covered, image).flags
