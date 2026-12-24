# Dense-scene detector evaluation

User authorization: evaluate and improve detection accuracy after explaining YOLO/ByteTrack limitations.

Scope: `crowdguard/tiled_detection.py`, worker detector factory, corresponding deterministic core/worker tests, `.env.example`, and this note. Preserve CLI defaults, feature/assessment contracts and existing published artifacts. No training-data edits or new runtime packages.

- [x] Implement overlapping 2x2 crops plus full-frame detections, coordinate remapping and global duplicate removal before one ByteTrack instance.
- [x] Expose optional `CROWDGUARD_DETECTOR_MODE=tiled`; standard remains the default.
- [x] Test tile coverage/bounds, duplicate suppression, empty inputs, distinct people and worker configuration compatibility (4 tests pass).
- [x] Compare frames 0/150/300 with standard-1280 at identical confidence and weights; inspect boxes, not only counts.
- [x] Execute real tracking smoke check on consecutive frames.
- [x] Select a measured experimental profile, document performance and accuracy limitations.

Evaluation is clip-specific. Detection counts are not precision/recall. Full ground-truth labels and held-out venue clips are required before claiming improved accuracy or tuning ByteTrack association thresholds. Do not auto-label YOLO predictions as ground truth. No trained crowd severity model is added by this work.

Final implementation retains tile-edge boxes unless a complete, horizontally aligned view contains at least 90% of the fragment. This fixes the blind spot found by independent review when a person spans adjacent tiles. Global IoU NMS remains .6. These detection heuristics need reference validation in representative footage.

Final original-frame comparison at confidence .25, same YOLO11n weights: standard-1280 counts 29/29/28; tiled-960 counts 62/65/67. Final three-frame global tracking smoke: 62/56/55 active tracks. Earlier strict-filter 31-frame integration produced a playable sample and one feature window, mean 42.06 tracks, 117.26 s CPU time; final fragment handling was subsequently changed and only the three-frame real tracking smoke rerun. No IDF1, precision, recall or mAP claim is supported yet. A standalone reference-labeling page for frames 0/150/300 is in ignored `var/crowd-check/reference-labeling.html`, with no fabricated labels and explicit review before export.

Final regression check: 46 tests passed across core tiling, processing, frozen CLI compatibility and all worker tests. No new dependency was installed. `.env` stages tiled mode at 960 for the next worker restart. The existing user analysis `an_dbc70d2b1dc6444099449383f450f662` was actively processing, so its worker was not stopped or reconfigured. Current run continues with its original profile; the new staged configuration is not yet live in that process.
