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


@pytest.mark.parametrize("fail", [True, False])
def test_cross_job_batch_dispatch_returns_each_result_and_recovers(fail):
    from concurrent.futures import ThreadPoolExecutor
    from types import SimpleNamespace
    from crowdguard.indoor_detection import PairedInference
    calls = []

    def infer(blob):
        calls.append(len(blob))
        if len(blob) == 2 and fail:
            raise RuntimeError("provider error")
        return [blob + i for i in range(3)]

    backend = SimpleNamespace(infer=infer)
    broker = PairedInference(backend, backend, wait_s=1)
    with broker.recording(), broker.recording(), ThreadPoolExecutor(max_workers=2) as pool:
        outputs = list(pool.map(broker.infer, [np.array([10]), np.array([20])]))
    np.testing.assert_array_equal(outputs, [[[10], [11], [12]], [[20], [21], [22]]])
    assert calls == ([2, 1, 1] if fail else [2])
    assert (broker.pair is None) == fail
    assert broker.active == 0
    broker.wait_s = 0
    with broker.recording(), broker.recording():
        np.testing.assert_array_equal(broker.infer(np.array([30])), [[30], [31], [32]])
    assert calls[-1] == 1 and broker.pending is None


def test_pair_cancellation_drains_slots_and_solo_job_skips_wait(monkeypatch):
    from types import SimpleNamespace
    from crowdguard.indoor_detection import PairedInference

    backend = SimpleNamespace(infer=lambda blob: blob)
    broker = PairedInference(backend, backend)
    with broker.recording():
        with pytest.raises(RuntimeError), broker.recording():
            raise RuntimeError("cancelled")
        assert broker.active == 1
        monkeypatch.setattr("crowdguard.indoor_detection.Future", lambda: pytest.fail("no peer"))
        assert broker.infer(1) == 1
    assert broker.active == 0


def test_adaptive_sampling_reuses_only_exact_crops_and_tracks_every_frame():
    class Network:
        calls = 0

        def setInput(self, blob):
            self.calls += 1

        def forward(self, outputs):
            return np.array([[[200, 200, 20, 50]]], np.float32), np.array([[[.8]]]), np.array([[[0]]])

    detector = object.__new__(IndoorDetector)
    detector.network, detector.conf, detector.reused_crops = Network(), .25, 0
    detector.enable_adaptive_sampling()
    detector.detect_for_tracking = detector.detect
    tracked = []
    detector.track_detections = lambda frame, boxes: tracked.append(boxes)
    frame = np.zeros((640, 1024, 3), np.uint8)
    detector.track(frame)
    detector.track(frame)
    frame[42, 42, 0] = 1
    detector.track(frame)
    assert detector.network.calls == detector.reused_crops == 3
    assert len(tracked) == 3
    np.testing.assert_array_equal(tracked[0], tracked[1])


def test_dense_view_requires_cluster_in_reviewed_polygon_and_useful_zoom():
    from crowdguard.dense_detection import select_view

    zone = [(0, 0), (.4, 0), (.4, .4), (0, .4)]
    full = [(0, 0), (1, 0), (1, 1), (0, 1)]
    weak = np.array([[x, 10, x + 8, 30, .15, 0] for x in range(10, 130, 10)], np.float32)
    assert select_view(weak[:-1], [zone], 640, 640, .25) is None
    assert select_view(weak, [full], 640, 640, .25) is None
    assert select_view(weak, [full, zone], 640, 640, .25) is None  # first polygon owns contacts
    regions, _, winner = select_view(weak, [zone], 640, 640, .25)
    assert regions == [(0, 0, 358, 358)] and winner == 0
    wide = [(0, 0), (.6, 0), (.6, .2), (0, .2)]
    regions, _, _ = select_view(weak, [wide], 640, 640, .25)
    assert len(regions) == 2 and regions[0][2] > regions[1][0]
    weak[:, 4] = .8
    assert select_view(weak, [zone], 640, 640, .25) is None


def test_dense_replaces_inside_only_and_rejects_duplicates_across_zone_boundary():
    from crowdguard.dense_detection import refine_zone

    polygon = np.array([[0, 0], [100, 0], [100, 100], [0, 100]], np.int32)
    base = np.array([[10, 0, 30, 40, .75, 0], [30, 0, 50, 40, .1, 0],
                     [50, 50, 70, 102, .8, 0]], np.float32)
    zoom = np.array([[10, 1, 29, 41, .7, 0], [32, 0, 52, 40, .9, 0],
                     [50, 52, 70, 99, .7, 0], [80, 0, 90, 104, .9, 0]], np.float32)
    result = refine_zone(base, zoom, {0: polygon}, 0, .25)
    np.testing.assert_array_equal(result, np.vstack([base[2], zoom[:2]]))
    assert refine_zone(base, zoom[1:], {0: polygon}, 0, .25) is base


def test_dense_mode_uses_only_confident_zoom_bodies_and_preserves_cache():
    from types import SimpleNamespace

    class Network:
        calls = 0

        def setInput(self, blob):
            self.calls += 1

        def forward(self, outputs):
            boxes = np.array([[[x, 30, 8, 20] for x in range(10, 130, 10)]], np.float32)
            scores = np.full((1, 12, 1), .15, np.float32)
            classes = np.zeros_like(scores)
            if self.calls > 1:
                boxes *= 640 / 358
                scores[0, :2] = .75
                classes[0, 1] = 1
            return boxes, scores, classes

    detector = object.__new__(IndoorDetector)
    detector.network, detector.conf, detector.reused_crops = Network(), .25, 0
    detector.version = "fixture"
    detector.tracker = SimpleNamespace(args=SimpleNamespace(track_low_thresh=.1, new_track_thresh=.25))
    detector.enable_adaptive_sampling()
    frame = np.zeros((640, 640, 3), np.uint8)
    base = detector.detect_for_tracking(frame)
    assert detector.network.calls == 1
    detector.enable_dense_detection([[(0, 0), (.4, 0), (.4, .4), (0, .4)]])
    result = detector.detect_for_tracking(frame)
    assert detector.version == "fixture+dense-v1"
    assert detector.network.calls == 2 and detector.dense_views == detector.reused_crops == 1
    assert len(base) == 12 and len(result) == 11
    assert (result[:, 4] >= .25).sum() == 1
    np.testing.assert_allclose(result[:, :4], base[[0, *range(2, 12)], :4], atol=.001)
