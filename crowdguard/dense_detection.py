"""Experimental second views of crowded reviewed zones."""
import numpy as np

from .processing import assign_zone, pixel_polygon


def _zone(box, polygons):
    # Same integer ground contact and first polygon convention as process_video.
    return assign_zone(((int(box[0]) + int(box[2])) // 2, int(box[3])), polygons)


def select_view(boxes, polygons, width, height, threshold):
    """Stable views for one crowded zone. Cover wide polygons with two overlapping squares."""
    weak = np.flatnonzero(boxes[:, 4] < threshold)
    if len(weak) < 12:
        return None
    pixels = {i: pixel_polygon(p, width, height) for i, p in enumerate(polygons)}
    groups = {i: 0 for i in pixels}
    for index in weak:
        zone = _zone(boxes[index], pixels)
        if zone in groups:
            groups[zone] += 1
    for zone in sorted(groups, key=lambda i: -groups[i]):
        if groups[zone] < 12:
            break
        left, top = pixels[zone].min(axis=0)
        right, bottom = pixels[zone].max(axis=0)
        short = min(width, height)
        span = right - left
        # Leave room for bodies above ground contacts, and overlap across the seam.
        side = int(max(short * .45, span * .65, (bottom - top) * 1.4))
        if side > short * .8:
            continue
        y = int(np.clip((top + bottom - side) / 2 - side * .1, 0, height - side))
        if span <= side * .85:
            starts = [(left + right - side) / 2]
        else:
            starts = [left - side * .075, right - side * .925]
        regions = []
        for start in starts:
            x = int(np.clip(start, 0, width - side))
            regions.append((x, y, x + side, y + side))
        return regions, pixels, zone
    return None


def refine_zone(base, zoom, pixels, zone, threshold):
    """Replace the entire zone when coverage improves. Never combine two counts."""
    if not len(zoom):
        return base
    inside = np.array([_zone(box, pixels) == zone for box in base])
    outside = base[~inside]
    selected = zoom[[_zone(box, pixels) == zone for box in zoom]]
    # A body can straddle a polygon boundary. Preserve the outside observation
    # and suppress any zoom duplicate, including fragments inside a larger box.
    if len(outside) and len(selected):
        areas = (outside[:, 2:4] - outside[:, :2]).prod(axis=1)
        keep = []
        for box in selected:
            area = (box[2:4] - box[:2]).prod()
            overlap = np.minimum(outside[:, 2:4], box[2:4]) - np.maximum(outside[:, :2], box[:2])
            intersection = np.maximum(0, overlap).prod(axis=1)
            keep.append(not np.any(intersection > .5 * np.minimum(areas, area)))
        selected = selected[keep]
    if np.count_nonzero(selected[:, 4] >= threshold) <= np.count_nonzero(base[inside, 4] >= threshold):
        return base
    return np.vstack((outside, selected))
