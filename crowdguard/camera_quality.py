"""Advisory checks for already decoded fixed-camera preview samples."""

from __future__ import annotations

from collections.abc import Sequence

import cv2
import numpy as np

from crowdguard_contracts.analysis import CameraQuality


def _moved(first: np.ndarray, current: np.ndarray) -> bool:
    """Require a coherent change across the image, not local crowd motion."""
    orb = cv2.ORB_create(nfeatures=900, edgeThreshold=12)
    a, da = orb.detectAndCompute(first, None)
    b, db = orb.detectAndCompute(current, None)
    if da is None or db is None:
        return False
    matches = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True).match(da, db)
    good = [m for m in matches if m.distance < 50]
    if len(good) < 16:
        return False
    source = np.float32([a[m.queryIdx].pt for m in good])
    target = np.float32([b[m.trainIdx].pt for m in good])
    transform, mask = cv2.estimateAffinePartial2D(source, target, ransacReprojThreshold=2.5)
    if transform is None or mask.sum() < max(12, .5 * len(good)):
        return False
    h, w = first.shape
    span = np.ptp(source[mask.ravel() != 0], axis=0)
    if span[0] < w * .4 or span[1] < h * .4:
        return False
    corners = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
    delta = cv2.transform(corners[None], transform)[0] - corners
    return bool(np.median(np.linalg.norm(delta, axis=1)) > .04 * np.hypot(w, h))


def assess_camera(samples: Sequence[np.ndarray], *, width: int, height: int) -> CameraQuality:
    """Return setup hints only. Never modify evidence, zones or risk levels."""
    if len(samples) == 0:
        return CameraQuality(width=width, height=height, sampled_frames=0, flags=["unavailable"])
    flags = set()
    views = []
    for frame in samples:
        small = cv2.resize(frame, (384, 216), interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        # Review any sampled fault. A short cover can still hide a zone.
        if gray.mean() < 25:
            flags.add("dark")
        tiles = gray.reshape(6, 36, 8, 48)
        if np.mean(tiles.std(axis=(1, 3)) < 3) >= .7:
            flags.add("obstructed")
            continue
        if cv2.Laplacian(gray, cv2.CV_32F).var() < 20:
            flags.add("blurred")
        if views and "view_changed" not in flags and _moved(views[0], gray):
            flags.add("view_changed")
        views.append(gray)

    fingerprint = None
    if views:
        # A temporal median suppresses transient foreground activity. This
        # 256-bit difference hash is only a prompt to compare camera views.
        background = np.median(views, axis=0).astype(np.uint8)
        grid = cv2.resize(background, (17, 16), interpolation=cv2.INTER_AREA)
        fingerprint = np.packbits(grid[:, 1:] > grid[:, :-1]).tobytes().hex()
    return CameraQuality(width=width, height=height, sampled_frames=len(samples),
                         fingerprint=fingerprint, flags=sorted(flags))
