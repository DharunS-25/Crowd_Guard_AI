"""Experimental fixed indoor-camera detector, with one ByteTrack per recording."""
from contextlib import contextmanager
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import logging
import threading
from concurrent.futures import Future, TimeoutError

import cv2
import numpy as np

from .tiled_detection import ByteTrackDetector

MODEL_HASH = "3f0a061b37f1398be76fc344c116a8a6c42fb835583cabe33ddd80812ef4af10"
logger = logging.getLogger(__name__)


class DirectMLNetwork:
    """Serialize FP32 calls on this session, including across paired job slots."""

    def __init__(self, data, device, batch_size=None):
        import onnxruntime as ort
        if "DmlExecutionProvider" not in ort.get_available_providers():
            raise RuntimeError("DirectML unavailable. Install onnxruntime-directml or select opencv.")
        options = ort.SessionOptions()
        options.log_severity_level = 3
        options.enable_mem_pattern = False
        options.intra_op_num_threads = 1
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        if batch_size is not None:
            options.add_free_dimension_override_by_name("batch", batch_size)
        self.session = ort.InferenceSession(
            data, options, providers=[("DmlExecutionProvider", {"device_id": device})])
        self.session.disable_fallback()
        if self.session.get_providers()[0] != "DmlExecutionProvider":
            raise RuntimeError("Could not initialize the selected DirectML device")
        self.name = self.session.get_inputs()[0].name
        self.lock = threading.Lock()

    def infer(self, blob):
        with self.lock:
            return self.session.run(["boxes", "scores", "classes"], {self.name: blob})


class PairedInference:
    """Two synchronous callers can share one GPU dispatch. Never queue stale frames."""

    def __init__(self, single, pair, wait_s=.003):
        self.single, self.pair = single, pair
        self.wait_s = wait_s
        self.lock = threading.Lock()
        self.pending = None
        self.batches = 0
        self.active = 0

    @contextmanager
    def recording(self):
        with self.lock:
            self.active += 1
            initial = self.batches
        try:
            yield
        finally:
            with self.lock:
                self.active -= 1
                completed = self.batches - initial
            logger.info("Paired GPU calls during recording=%d", completed)

    def infer(self, blob):
        with self.lock:
            # One recording has no peer. Avoid paying a timeout on every crop
            # during validation or after the shorter recording finishes.
            if self.pair is None or self.active < 2:
                return self.single.infer(blob)
            if self.pending is None:
                future = Future()
                self.pending = (blob, future)
            else:
                first, peer = self.pending
                self.pending = None
                try:
                    outputs = self.pair.infer(np.concatenate((first, blob)))
                    if len(outputs) != 3 or any(len(item) != 2 for item in outputs):
                        raise ValueError("Invalid batch output")
                except Exception:
                    logger.warning("Batch inference unavailable, reverting to individual calls", exc_info=True)
                    self.pair = None
                    peer.set_result(None)
                else:
                    self.batches += 1
                    peer.set_result([item[:1] for item in outputs])
                    return [item[1:] for item in outputs]
                return self.single.infer(blob)
        try:
            result = future.result(timeout=self.wait_s)
        except TimeoutError:
            with self.lock:
                # A matching caller holds the lock through GPU completion.
                if future.done():
                    result = future.result()
                else:
                    self.pending = None
                    result = None
        return result if result is not None else self.single.infer(blob)


@lru_cache(maxsize=1)
def _paired(single, path, device):
    """Check the actual model/provider before admitting paired requests."""
    try:
        data = Path(path).read_bytes()
        if sha256(data).hexdigest() != MODEL_HASH:
            raise ValueError("Indoor ONNX model checksum mismatch")
        pair = DirectMLNetwork(data, device, batch_size=2)
        probe = np.random.default_rng(17).random((2, 3, 640, 640), dtype=np.float32)
        references = [single.infer(row[None]) for row in probe]
        for actual, expected, tolerance in zip(pair.infer(probe), zip(*references), (.001, 1e-5, 0), strict=True):
            np.testing.assert_allclose(actual, np.concatenate(expected), rtol=0, atol=tolerance, equal_nan=False)
        logger.info("DirectML batch of two passed synthetic output check")
        return PairedInference(single, pair)
    except Exception:
        logger.warning("DirectML batch check failed, retaining individual inference", exc_info=True)
        return single


@lru_cache(maxsize=1)
def _accelerator(digest, device, path, modified, size):
    data = Path(path).read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError("Indoor ONNX model checksum mismatch")
    network = DirectMLNetwork(data, device)
    network.infer(np.zeros((1, 3, 640, 640), dtype=np.float32))
    return network


def load_network(path, backend="opencv", device=0):
    if backend == "directml":
        path = Path(path).resolve()
        stat = path.stat()
        return _accelerator(MODEL_HASH, device, str(path), stat.st_mtime_ns, stat.st_size)
    if backend != "opencv":
        raise ValueError("Indoor backend must be opencv or directml")
    # Read and verify the very bytes handed to the parser.
    data = Path(path).read_bytes()
    if sha256(data).hexdigest() != MODEL_HASH:
        raise ValueError("Indoor ONNX model checksum mismatch")
    return cv2.dnn.readNetFromONNX(np.frombuffer(data, np.uint8))


def indoor_regions(width, height):
    """Cover the long axis with near-square views, including overlap at the seam."""
    if width < height:
        return [(y, x, bottom, right) for x, y, right, bottom in indoor_regions(height, width)]
    if width <= height * 1.25:
        return [(0, 0, width, height)]
    span = max(height, (width * 9 + 15) // 16)
    return [(0, 0, span, height), (width - span, 0, width, height)]


class IndoorDetector(ByteTrackDetector):
    def __init__(self, model_path, conf, backend="opencv", device=0):
        self.network = load_network(model_path, backend, device)
        self.version = f"indoor-person-v1-{backend}@" + MODEL_HASH
        self.prefetch_detection = backend == "directml"
        self.reused_crops = 0
        super().__init__(conf)

    def enable_batching(self, path, device):
        self.network = _paired(self.network, str(Path(path).resolve()), device)
        if isinstance(self.network, PairedInference):
            self.version += "+batch2"

    def enable_adaptive_sampling(self):
        # At most two regions per recording. Cache raw output, never tracker state.
        self._previous = {}

    def enable_dense_detection(self, polygons):
        self._dense_polygons = tuple(polygons)
        self.version += "+dense-v1"
        self.dense_views = 0

    @contextmanager
    def recording(self):
        if isinstance(self.network, PairedInference):
            with self.network.recording():
                yield
        else:
            yield

    def _infer_crop(self, region, blob):
        cache = getattr(self, "_previous", None) if region is not None else None
        if cache is not None and region in cache:
            previous, result = cache[region]
            if np.array_equal(previous, blob):
                self.reused_crops += 1
                return result
        if isinstance(self.network, (DirectMLNetwork, PairedInference)):
            result = self.network.infer(blob)
        else:
            self.network.setInput(blob)
            result = self.network.forward(["boxes", "scores", "classes"])
        if cache is not None:
            if len(cache) >= 2 and region not in cache:
                cache.clear()
            cache[region] = (blob, result)
        return result

    def detect(self, frame, *, confidence=None):
        threshold = self.conf if confidence is None else confidence
        h, w = frame.shape[:2]
        base = self._detect_regions(frame, indoor_regions(w, h), threshold)
        polygons = getattr(self, "_dense_polygons", None)
        if not polygons:
            return base
        from .dense_detection import refine_zone, select_view
        high = self.tracker.args.new_track_thresh
        view = select_view(base, polygons, w, h, high)
        if view is None:
            return base
        regions, pixels, zone = view
        self.dense_views += len(regions)
        zoom = self._detect_regions(frame, regions, threshold, refine=True)
        return refine_zone(base, zoom, pixels, zone, high)

    def _detect_regions(self, frame, regions, threshold, refine=False):
        h, w = frame.shape[:2]
        candidates = []
        for left, top, right, bottom in regions:
            crop = frame[top:bottom, left:right]
            blob = cv2.dnn.blobFromImage(crop, 1 / 255, (640, 640), swapRB=False)
            # Preserve both base entries in the two-crop adaptive cache.
            boxes, scores, classes = self._infer_crop(None if refine else (left, top, right, bottom), blob)
            # Class 1 is a head. Mixing heads with bodies would double count people
            # and assign overhead detections to the wrong floor polygon.
            selected = (scores[0, :, 0] >= threshold) & (classes[0, :, 0] == 0)
            xywh = boxes[0, selected].copy()
            xywh[:, :2] -= xywh[:, 2:] / 2
            xywh[:, 2:] += xywh[:, :2]
            xywh *= np.array([right - left, bottom - top] * 2) / 640
            xywh += [left, top, left, top]
            xywh = np.clip(xywh, [left, top] * 2, [right, bottom] * 2)
            # Discard clipped bodies at internal edges, covered by the adjacent crop.
            valid = (xywh[:, 2:] > xywh[:, :2]).all(axis=1)
            for axis, edge, outer, sign in [(0,left,0,1),(1,top,0,1),(2,right,w,-1),(3,bottom,h,-1)]:
                if edge != outer:
                    valid &= sign * (xywh[:, axis] - edge) > 1
            candidates.append(np.column_stack((xywh[valid], scores[0, selected][valid])))
        rows = np.concatenate(candidates).astype(np.float32)
        if not len(rows):
            return np.empty((0, 6), dtype=np.float32)
        rectangles = rows[:, :4].copy()
        rectangles[:, 2:] -= rectangles[:, :2]
        keep = cv2.dnn.NMSBoxes(rectangles.tolist(), rows[:, 4].tolist(), 0., .5)
        return np.column_stack((rows[keep], np.zeros(len(keep), dtype=np.float32)))
