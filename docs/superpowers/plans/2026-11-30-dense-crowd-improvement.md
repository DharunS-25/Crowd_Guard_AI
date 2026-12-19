# Dense crowd detection and readable observations

User request: investigate absent crowd risks/zones and improve large-crowd processing.

Assigned files: worker runner and detector config tests; core overlay and overlay tests; web ResultsPanel and App (direct analysis links); .env.example and this note. Existing source videos, zone configurations and published results stay intact; new review analyses use the normal API. No risk threshold or semantic contract changes.

- [x] Diagnose current YOLO11n at 640 against original frames 0,150,300: 9,8,9 boxes at confidence .25.
- [x] Compare 1280 at identical confidence: 29,29,28 boxes. This is an observed detection-count change, not validated recall; no ground-truth annotations exist.
- [x] Add worker-only configurable resolution/confidence with input validation; CLI defaults unchanged.
- [x] Enlarge zone labels and show current assigned track counts without altering manifest severity.
- [x] Show peak end-of-window observed count in results and clarify missing severity model.
- [x] Complete an isolated review run with three neutral geometric floor bands and inspect results.

Checks: 16 core overlay, worker analysis and configuration tests passed; TypeScript passed. Stronger YOLO11s download failed twice due remote transport closure; retain verified YOLO11n and avoid configuring partial files. No unsupported risk levels or calibrated physical density are produced.

Completed review analysis `an_8783f907cfbb468f81fb40dd6b1a743c`: 33 windows, left/central/right peak end counts 12/10/10 (different timestamps, not additive). Retrieved annotated MP4 (16,712,994 bytes) and visually inspected frame 150. Review fixes: stacked legend drawn after polygon fills for future runs, and peak link seeks to window end minus one frame. Final focused checks: 8 tests passed, TypeScript passed, 22 web tests passed. The completed review uses the initial readable labels; future worker reload uses the stacked legend. Higher-resolution detect/track took 213.2 s vs prior 51.4 s; three-zone rendering/encode took 186.9 s. No speed improvement or accuracy/recall claim is made. All risk labels remain INSUFFICIENT_DATA because no severity model or sourced thresholds exist.
