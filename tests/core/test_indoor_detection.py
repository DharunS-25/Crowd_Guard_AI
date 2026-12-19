import numpy as np
import pytest

from crowdguard.indoor_detection import IndoorDetector, indoor_regions, load_network


def test_indoor_crops_cover_landscape_portrait_and_square():
    assert indoor_regions(800, 450) == [(0, 0, 450, 450), (350, 0, 800, 450)]
    assert indoor_regions(450, 800) == [(0, 0, 450, 450), (0, 350, 450, 800)]
    assert indoor_regions(640, 640) == [(0, 0, 640, 640)]


def test_indoor_rejects_changed_model_before_parsing(tmp_path):
    path = tmp_path / "untrusted.onnx"
    path.write_bytes(b"not a model")
    with pytest.raises(ValueError, match="checksum"):
        load_network(path)


def test_indoor_maps_overlap_and_excludes_heads_and_edge_fragments():
    class Network:
        count = 0

        def setInput(self, blob):
            assert blob.shape == (1, 3, 640, 640)

        def forward(self, outputs):
            offset = self.count * 350
            self.count += 1
            boxes = np.array([[[400-offset, 200, 30, 100], [120, 40, 10, 15],
                               [449 if offset == 0 else 1, 250, 40, 100]]], np.float32)
            return (boxes * (640 / 450), np.array([[[.8], [.9], [.65]]]), np.array([[[0], [1], [0]]]))

    detector = object.__new__(IndoorDetector)
    detector.network, detector.conf = Network(), .25
    frame = np.zeros((450, 800, 3), np.uint8)
    result = detector.detect(frame)
    np.testing.assert_allclose(result, [[385, 150, 415, 250, .8, 0]], atol=.001)
    assert detector.detect(frame, confidence=.99).shape == (0, 6)


def test_directml_cache_reuses_network_without_reusing_tracking_state(monkeypatch, tmp_path):
    import hashlib
    import crowdguard.indoor_detection as indoor
    from types import SimpleNamespace

    path = tmp_path / "fixture.onnx"
    path.write_bytes(b"fixture")
    monkeypatch.setattr(indoor, "MODEL_HASH", hashlib.sha256(b"fixture").hexdigest())
    calls = []
    monkeypatch.setattr(indoor, "DirectMLNetwork", lambda data, device:
                        SimpleNamespace(infer=lambda blob: calls.append((device, blob.shape))))
    monkeypatch.setattr(indoor.ByteTrackDetector, "__init__", lambda self, conf: setattr(self, "tracker", object()))
    first = indoor.IndoorDetector(path, .25, "directml", 1)
    second = indoor.IndoorDetector(path, .25, "directml", 1)
    assert first.network is second.network
    assert first.tracker is not second.tracker
    assert calls == [(1, (1, 3, 640, 640))]
    path.write_bytes(b"changed weights")
    with pytest.raises(ValueError, match="checksum"):
        indoor.load_network(path, "directml", 1)
    indoor._accelerator.cache_clear()


def test_one_frame_lookahead_keeps_tracking_serial_and_drains_tail():
    from crowdguard.processing import _DetectionPrefetch
    from threading import Event, get_ident
    from types import SimpleNamespace
    second_started = Event()
    caller = get_ident()
    tracked = []

    def detect(frame):
        if frame == 2:
            second_started.set()
        return 10 * frame

    def track(frame, boxes):
        assert get_ident() == caller
        if frame == 1:
            assert second_started.wait(5)
        tracked.append(frame)
        return boxes

    pipeline = _DetectionPrefetch(SimpleNamespace(detect_for_tracking=detect, track_detections=track))
    frames = iter([1, 2, 3, None])
    try:
        assert [pipeline.next(frames.__next__) for _ in range(4)] == [(1, 10), (2, 20), (3, 30), None]
        assert tracked == [1, 2, 3]
    finally:
        pipeline.close()


def test_lookahead_surfaces_inference_failure():
    from crowdguard.processing import _DetectionPrefetch
    from types import SimpleNamespace
    def fail(frame):
        raise RuntimeError("inference failed")
    pipeline = _DetectionPrefetch(SimpleNamespace(detect_for_tracking=fail))
    try:
        with pytest.raises(RuntimeError, match="inference failed"):
            pipeline.next(lambda: 1)
    finally:
        pipeline.close()
