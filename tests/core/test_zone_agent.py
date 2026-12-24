import cv2
import numpy as np

from crowdguard.zone_agent import propose_zones, suggest_polygons


def group(dx):
    return [[x + dx - 6, y - 34, x + dx + 6, y] for y in range(100, 200, 16)
            for x in range(70 + (y - 100) // 2, 155 + (y - 100) // 2, 16)]


def test_tracks_slanted_groups_instead_of_dividing_the_image():
    boxes = group(0) + group(225)
    proposals = suggest_polygons([boxes, boxes, []], 512, 288)
    assert len(proposals) == 2
    assert proposals == suggest_polygons([boxes, boxes, []], 512, 288)
    masks = []
    for points in proposals:
        polygon = np.float32(points)
        assert np.all((polygon >= 0) & (polygon <= 1))
        assert polygon[:, 1].min() > .2 and polygon[:, 1].max() < .85
        assert len(points) >= 5
        mask = np.zeros((288, 512), np.uint8)
        cv2.fillPoly(mask, [np.int32(polygon * [511, 287])], 1)
        masks.append(mask)
    assert not np.any(masks[0] & masks[1])
    assert np.logical_or(*masks)[149, 120]
    assert np.logical_or(*masks)[149, 345]
    assert not np.logical_or(*masks)[149, 250]


def test_single_frame_or_lone_person_cannot_create_a_zone():
    assert not suggest_polygons([group(0), [], []], 512, 288)
    assert not suggest_polygons([group(0)[:1]] * 5, 512, 288)
    assert not suggest_polygons([group(0), group(225)], 512, 288)


def test_scene_agent_is_bounded_and_returns_only_geometry():
    class Detector:
        calls = 0

        def detect(self, frame):
            self.calls += 1
            return group(0)

    detector = Detector()
    result = propose_zones([np.zeros((288, 512, 3), np.uint8)] * 12, lambda: detector)
    assert result.sampled_frames == detector.calls == 7
    assert len(result.zones) == 1
    assert set(result.zones[0].model_dump(exclude_none=True)) == {"zone_id", "points"}
