# CrowdGuard severity development

The first release supports batch analysis of uploaded videos. Keep simulation available for demonstrations while collecting independent evidence for venue deployment.

| Capability | Current status |
|---|---|
| Detection, tracking and zones | YOLO and ByteTrack feed manually drawn or accepted geometric zones. Counts, image-area density, pixel speed and motion direction are available by zone window. |
| Physical measurements | People per square metre and metres per second require calibrated camera views and physical feature support. The current flow signal is an illustrative line-crossing measure. |
| Temporal models | The GRU/LSTM research targets binary anomaly detection. A separate three-class severity model, potentially using the same architectures, needs venue severity labels and its own validation. |
| Rule/model selection | The current policy chooses model evidence or rules, including rolling means and changes calculated from recent zone windows. Per-zone thresholds, consecutive breach requirements and combined precedence are future work. |
| Dashboard and alerts | The web dashboard reviews uploaded videos, job status and published overlays. Live CCTV, hazard forecasting, and operational alert delivery are separate work. |

## Build the first labeled dataset

1. Agree on observable Low, Medium and High definitions, review actions, and which evidence is required for each zone type. Use the [venue approval template](venue-risk-approval.md). For example, arrival congestion, main-floor occupancy, and corridor obstruction are distinct observations. Ask reviewers to record uncertainty when visibility or context is inadequate.
2. Export the full `results.json` artifact. Generate blank labeling rows with the stable event and video IDs used in your data inventory. The same source footage keeps its video ID across reruns. Keep clips from the same event or otherwise correlated footage together when assigning development, calibration and holdout sets.

   ```powershell
   .\.venv\Scripts\python scripts/prepare_venue_labels.py results.json var/labels-draft.json --event-id event-id --video-id video-id
   ```

3. Give two reviewers independent copies of the draft and the original footage with zone geometry. Review each half-open interval from `start_s` up to `end_s`. The draft contains the window key and geometry version for alignment. It omits feature values and predictions to reduce anchoring. Keep reviewer identity and definition revisions with the review records.
4. Reconcile disagreements and record the outcome. Keep uncertain windows in the review log, then produce the resolved reference file with only reviewed Low, Medium or High labels and document the exclusions. Use the same window set for model predictions and for the approved rules baseline. Keep explicit model abstentions in the prediction file.
5. Train a three-class baseline on labeled development events and compare it with a temporal candidate. Use the calibration set for probability calibration and any decision thresholds. Compare both candidates on the same untouched holdout, using the evaluator and the gates in the [risk assessment design](risk-assessment.md).

## Demonstrate while collecting evidence

Use synthetic footage, the test fixture model, and a policy marked `DEMONSTRATION`. The worker integration test exercises assessment, overlay encoding and artifact registration. Run it alongside the policy tests without sending operational alerts:

```powershell
.\.venv\Scripts\python -m pytest tests/core/test_policy.py apps/worker/tests/test_analyze.py::test_analysis_writes_consistent_results_csv_overlay_and_video -q
```

## Validate the proposed combined policy

The venue lead should review a decision table covering a confirmed critical rule breach when model evidence is unavailable or says Low, disagreement between eligible sources, and missing required evidence. The proposed critical override applies only when the rule itself has valid, approved evidence. Missing required evidence must prevent a Low assessment. Test the combined policy in shadow mode before connecting it to alerts. A separate forecasting evaluation should measure how much warning time operators receive.
