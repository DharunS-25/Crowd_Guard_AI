"""Overlapping crop detection merged before one camera-local ByteTrack instance."""
from types import SimpleNamespace
import numpy as np


def tile_regions(width: int, height: int):
    if width < 2 or height < 2:
        raise ValueError('Tiled detection needs at least a 2x2 image')
    w, h = min(width, int(np.ceil(width / 1.8))), min(height, int(np.ceil(height / 1.8)))
    return [(x,y,x+w,y+h) for y in (0,height-h) for x in (0,width-w)]


def merge_detections(groups, iou=.6):
    """Confidence-ordered global NMS in source-image coordinates, person class only."""
    if not 0 < iou < 1:
        raise ValueError('NMS IoU must be between zero and one')
    groups=[np.asarray(g,dtype=np.float32).reshape(-1,6) for g in groups if len(g)]
    if not groups: return np.empty((0,6),dtype=np.float32)
    boxes=np.concatenate(groups)
    boxes=boxes[np.isfinite(boxes).all(axis=1) & (boxes[:,2]>boxes[:,0]) & (boxes[:,3]>boxes[:,1])]
    # Cache coordinates and areas once instead of rebuilding Nx2 arrays
    # for every surviving person in dense crowds.
    x1, y1, x2, y2 = np.ascontiguousarray(boxes[:, :4].T)
    areas = (x2 - x1) * (y2 - y1)
    order=np.argsort(-boxes[:,4],kind='stable'); keep=[]
    while len(order):
        i=order[0];keep.append(i);rest=order[1:]
        if not len(rest):break
        width = np.maximum(0, np.minimum(x2[i], x2[rest]) - np.maximum(x1[i], x1[rest]))
        height = np.maximum(0, np.minimum(y2[i], y2[rest]) - np.maximum(y1[i], y1[rest]))
        inter = width * height
        union = areas[i] + areas[rest] - inter
        order=rest[inter/np.maximum(union,1e-9)<=iou]
    return boxes[keep]


class ByteTrackDetector:
    def __init__(self, conf):
        self.conf = conf
        from ultralytics.trackers.byte_tracker import BYTETracker
        # Keep stock ByteTrack settings; tune only against labeled sequences.
        from ultralytics.utils import YAML
        from ultralytics.utils.checks import check_yaml
        tracker_args = SimpleNamespace(**YAML.load(check_yaml('bytetrack.yaml')))
        tracker_args.track_high_thresh = max(tracker_args.track_high_thresh, conf)
        tracker_args.new_track_thresh = max(tracker_args.new_track_thresh, conf)
        self.tracker = BYTETracker(tracker_args)

    def detect_for_tracking(self, frame):
        # Weak boxes can bridge gaps in existing tracks without creating new IDs.
        return self.detect(frame, confidence=min(self.conf, self.tracker.args.track_low_thresh))

    def track(self, frame):
        return self.track_detections(frame, self.detect_for_tracking(frame))

    def track_detections(self, frame, boxes):
        from ultralytics.engine.results import Boxes
        from .processing import TrackedBox
        detections = Boxes(boxes, frame.shape[:2])
        tracks=self.tracker.update(detections,frame)
        return [TrackedBox(float(r[0]),float(r[1]),float(r[2]),float(r[3]),int(r[4]),float(r[5])) for r in tracks]


class TiledUltralyticsDetector(ByteTrackDetector):
    def __init__(self, model_path, conf=.25, imgsz=960, tile_imgsz=None):
        from ultralytics import YOLO
        self.model=YOLO(model_path)
        self.conf,self.imgsz=conf,imgsz
        self.tile_imgsz = imgsz if tile_imgsz is None else tile_imgsz
        super().__init__(conf)

    def detect(self, frame, *, confidence=None):
        height, width = frame.shape[:2]
        groups, partial_flags = [], []
        regions = tile_regions(width, height)
        crops = [frame[y1:y2, x1:x2] for x1, y1, x2, y2 in regions]
        options = {"conf": self.conf if confidence is None else confidence, "classes": [0], "verbose": False}
        whole = self.model.predict(frame, imgsz=self.imgsz, **options)[0]
        # A separate batch of equal-shape crops preserves the same rectangular
        # padding as four individual calls, without padding to the full frame.
        # Bound the batch to roughly four 960px crops at higher resolutions.
        batch_size = max(1, min(len(crops), (4 * 960**2) // self.tile_imgsz**2))
        tile_results = [
            result
            for start in range(0, len(crops), batch_size)
            for result in self.model.predict(crops[start:start + batch_size], imgsz=self.tile_imgsz, **options)
        ]
        for (x1, y1, x2, y2), result in zip([(0, 0, width, height), *regions], [whole, *tile_results], strict=True):
            boxes=result.boxes.data.cpu().numpy().copy()
            if len(boxes):
                # A cut-off body at an internal tile edge can otherwise become
                # a second, smaller detection of the same person. The adjacent
                # overlapping crop and full-frame pass retain complete views.
                partial=np.zeros(len(boxes),dtype=bool)
                if x1>0:partial |= boxes[:,0]<=2
                if y1>0:partial |= boxes[:,1]<=2
                if x2<width:partial |= boxes[:,2]>=(x2-x1-2)
                if y2<height:partial |= boxes[:,3]>=(y2-y1-2)
                boxes[:,[0,2]]+=x1;boxes[:,[1,3]]+=y1
                boxes[:,[0,2]]=np.clip(boxes[:,[0,2]],0,width)
                boxes[:,[1,3]]=np.clip(boxes[:,[1,3]],0,height)
                groups.append(boxes)
                partial_flags.append(partial)
        if not groups:return merge_detections([])
        boxes=np.concatenate(groups);partial=np.concatenate(partial_flags)
        keep=np.ones(len(boxes),dtype=bool)
        complete=boxes[~partial]
        complete_widths = complete[:, 2] - complete[:, 0]
        complete_centers = (complete[:, 0] + complete[:, 2]) / 2
        for i in np.flatnonzero(partial):
            b=boxes[i]
            overlap = np.maximum(0, np.minimum(b[2:4], complete[:, 2:4]) - np.maximum(b[:2], complete[:, :2]))
            fraction = np.prod(overlap, axis=1) / max(1e-9, np.prod(b[2:4] - b[:2]))
            center_distance = np.abs((b[0] + b[2]) / 2 - complete_centers)
            keep[i] = not np.any((fraction >= .9) & (center_distance <= .25 * complete_widths))
        return merge_detections([boxes[keep]])
