import numpy as np
from crowdguard.tiled_detection import tile_regions, merge_detections
from crowdguard.tiled_detection import TiledUltralyticsDetector
from types import SimpleNamespace

def test_tiles_cover_image_with_overlap_and_stay_in_bounds():
    regions=tile_regions(100,60)
    mask=np.zeros((60,100),int)
    for x1,y1,x2,y2 in regions:
        assert 0 <= x1 < x2 <= 100 and 0 <= y1 < y2 <= 60
        mask[y1:y2,x1:x2]+=1
    assert mask.min() >= 1
    assert mask.max() > 1

def test_merge_removes_duplicate_views_without_merging_separate_people():
    a=np.array([[10,10,30,50,.9,0],[60,10,80,50,.8,0]],dtype=np.float32)
    b=np.array([[11,11,31,51,.7,0]],dtype=np.float32)
    merged=merge_detections([a,b],.6)
    assert merged.shape==(2,6)
    assert merged[0,4]==np.float32(.9)
    assert merge_detections([], .6).shape==(0,6)

def test_internal_tile_edge_detections_are_filtered_before_global_merge():
    class Data:
        def cpu(self): return self
        def numpy(self): return np.array([[1,1,10,10,.9,0]],dtype=np.float32)
    detector=object.__new__(TiledUltralyticsDetector)
    detector.conf=.25;detector.imgsz=640
    calls = []
    def predict(images, **options):
        calls.append((images, options))
        count = len(images) if isinstance(images, list) else 1
        return [SimpleNamespace(boxes=SimpleNamespace(data=Data())) for _ in range(count)]
    detector.tile_imgsz = 480
    detector.model = SimpleNamespace(predict=predict)
    merged=detector.detect(np.zeros((60,100,3),dtype=np.uint8))
    # Edge candidates without a complete matching view are retained, preventing
    # a blind spot when a person is cut off in both adjacent crops.
    assert merged.shape==(4,6)
    assert any(np.array_equal(b[:4],[45,1,54,10]) for b in merged)
    assert len(calls) == 2
    assert calls[0][0].shape == (60, 100, 3)
    assert calls[0][1]["imgsz"] == 640
    assert [tile.shape for tile in calls[1][0]] == [(34, 56, 3)] * 4
    assert calls[1][1]["imgsz"] == 480

def test_merge_matches_greedy_reference_with_ties_and_overlaps():
    boxes = np.random.default_rng(42).random((120, 6)).astype(np.float32)
    boxes[:, 2:4] += boxes[:, :2]
    boxes[:, 4] = boxes[:, 4].round(1)
    kept = []
    for box in sorted(boxes, key=lambda row: -row[4]):
        for other in kept:
            overlap = np.maximum(0, np.minimum(box[2:4], other[2:4]) - np.maximum(box[:2], other[:2]))
            common = np.prod(overlap)
            union = np.prod(box[2:4]-box[:2]) + np.prod(other[2:4]-other[:2]) - common
            if common / union > .6:
                break
        else:
            kept.append(box)
    np.testing.assert_array_equal(merge_detections([boxes]), kept)
