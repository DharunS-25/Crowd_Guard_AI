"""Experimental fixed indoor-camera detector, with one ByteTrack per recording."""
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

import cv2
import numpy as np

from .tiled_detection import ByteTrackDetector

MODEL_HASH = "3f0a061b37f1398be76fc344c116a8a6c42fb835583cabe33ddd80812ef4af10"


class DirectMLNetwork:
    """Sequential FP32 session. One per worker process, never shared by trackers."""

    def __init__(self, data, device):
        import onnxruntime as ort
        if "DmlExecutionProvider" not in ort.get_available_providers():
            raise RuntimeError("DirectML unavailable. Install onnxruntime-directml or select opencv.")
        options = ort.SessionOptions()
        options.log_severity_level = 3
        options.enable_mem_pattern = False
        options.intra_op_num_threads = 1
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        self.session = ort.InferenceSession(
            data, options, providers=[("DmlExecutionProvider", {"device_id": device})])
        self.session.disable_fallback()
        if self.session.get_providers()[0] != "DmlExecutionProvider":
            raise RuntimeError("Could not initialize the selected DirectML device")
        self.name = self.session.get_inputs()[0].name

    def infer(self, blob):
        return self.session.run(["boxes", "scores", "classes"], {self.name: blob})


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
        super().__init__(conf)

    def detect(self, frame, *, confidence=None):
        threshold = self.conf if confidence is None else confidence
        h, w = frame.shape[:2]
        candidates = []
        for left, top, right, bottom in indoor_regions(w, h):
            crop = frame[top:bottom, left:right]
            blob = cv2.dnn.blobFromImage(crop, 1 / 255, (640, 640), swapRB=False)
            if isinstance(self.network, DirectMLNetwork):
                boxes, scores, classes = self.network.infer(blob)
            else:
                self.network.setInput(blob)
                boxes, scores, classes = self.network.forward(["boxes", "scores", "classes"])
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
