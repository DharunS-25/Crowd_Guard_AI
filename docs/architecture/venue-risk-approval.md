# CrowdGuard venue rule approval

Status: draft for venue review. Each approval applies to the identified venue, camera views, zone map version and operating conditions.

| Item | Venue safety lead completes |
|---|---|
| Scope | Venue, event types, camera IDs, zone config ID and version |
| Responsibility | Policy owner, reviewer, approver and approval date |
| Approval evidence | Document reference, revision, effective date and review date |
| Low, Medium and High | Observable criteria and the operator response associated with each level |
| Usable evidence | Minimum tracking/count quality and conditions requiring manual review, such as occlusion or blocked camera views |
| Decision behavior | Required signals, thresholds, persistence and how to handle disagreement or missing evidence |

For each rule, record the zone or list of zones, the exact feature and units, Medium and High thresholds, how long a condition must persist, and the source and revision for the values. For each zone that uses occupancy, supply its approved capacity in people and the source for that capacity. Confirm that the video polygon covers the same area as the approved capacity. Record the exact comparator at each boundary and review examples immediately below, at and above it.

CrowdGuard supports versioned threshold rules on current features and on recent feature windows. Zone-specific capacities are supported through zone configuration. Distinct per-zone thresholds and consecutive breach requirements require additional implementation. Tracked people are an estimate. Image density is expressed per 10,000 image pixels and movement speed in pixels per second. Zone-average physical density uses the supplied floor area. Physical speed in m/s would require ground-plane calibration. The [HSE crowd monitoring guidance](https://www.hse.gov.uk/event-safety/crowd-management-monitoring.htm) discusses monitoring counts and distribution, combining camera observations with staff observations, and choosing areas to monitor. Obtain capacity and decision criteria from the responsible venue team.

## Built-in experimental zone policy

In the zone editor, draw or accept a polygon, enter the usable floor area it covers in square metres, and identify the measurement source. An optional expected direction uses image coordinates (up, down, left, right, or a diagonal). Start a new analysis to record these settings in the versioned zone map.

The worker divides the mean tracked count per window by that area's measured square metres. Policy `crowdguard-default@0.2.0` uses the bands supplied in the product brief. Low covers density below 2, Caution covers 2 through less than 3.5, High covers 3.5 through 5 inclusive, and Critical covers values above 5 people/m². The API stores Caution as `MEDIUM`. Missing area, unusable windows or absent detections produce an unknown assessment. A polygon alone supplies no physical scale. A zone average can conceal a denser pocket within the zone.

The V2 feature schema defines net accumulation (people/s), observed track speed and its change between windows (px/s), velocity variance across simultaneously observed tracks (px²/s²), opposing and perpendicular motion fractions relative to the configured direction, and the longest continuously observed stationary spell (s). The results table and feature CSV provide the measurements per zone and interval. The video shows tracked people, time, zone counts, tiers and density, plus a temporal summary on larger frames. Stationary and variable motion are observations; neither identifies a fall, an obstruction, panic or physical pressure.

The shipped movement escalation rules have no numerical cutoffs. To activate a cue, specify sourced thresholds in its units and the direction of increasing concern in a versioned policy. An unavailable optional cue does not invalidate an otherwise usable density baseline. No operational messaging or automatic dispatch is connected to the density bands.

## Configure a temporal rule

Use a versioned policy with `precedence: rules_only` and set `approved_by` to the named approver for a real venue policy. Each temporal rule specifies a numeric zone feature, `aggregation: mean` or `aggregation: delta`, and `window_count` from 2 to 120, including the current window. Mean averages those consecutive feature values. Delta subtracts the oldest from the newest, in the original feature units. Both use the configured Medium and High thresholds and their source. A rolling mean is different from requiring consecutive threshold breaches.

The worker starts history fresh for each run and keeps camera and zone histories separate. Missing history, gaps, absent values and disallowed quality return `INSUFFICIENT_DATA`. When a policy combines multiple configured signals including a temporal one, it requires each configured signal to be usable before selecting the highest finding. Ratings describe the window just measured.

The test fixture at `tests/fixtures/policies/demo_temporal.yaml` demonstrates the syntax with synthetic thresholds. For real assessments, configure the approved policy file through `CROWDGUARD_RISK_POLICY_PATH` in the worker environment, then run a new analysis. Existing artifacts retain their recorded policy and assessments.

## Candidate model validation

1. Collect authorized videos that represent the proposed scope, including busy periods, quiet periods, partial occlusion and poor visibility. Have two reviewers independently label time-aligned zone windows using the venue-approved definitions. Document and adjudicate disagreements before locking the reference set.
2. Hold out complete events and validate the proposed camera and venue scope. Keep correlated footage together across training, calibration and evaluation. Freeze the artifact hash, feature schema, sampling and eligibility rules before testing.
3. Export the held-out window labels and model predictions using the format below. Report performance by class, High misses and abstentions. Compare against the approved rules baseline on the same windows. Where probabilities are shown, assess calibration separately. Establish acceptance criteria with the venue lead before opening the results.
4. Review missed High cases and performance across venues and conditions. Observe a shadow trial with staff, record findings in a model card and policy card, and obtain written approval for the exact versions and deployment scope.

Each reference file is a JSON array with rows containing `event_id`, `video_id`, `zone_id`, `window_index`, and `label` (LOW, MEDIUM, HIGH). The candidate prediction file uses the same keys and replaces `label` with `prediction` (LOW, MEDIUM, HIGH or INSUFFICIENT_DATA). Keep an explicit row for every abstention. Both files must describe the same windows and use consistent event identifiers.

```powershell
.\.venv\Scripts\python scripts/evaluate_venue_risk.py reference.json predictions.json
```

This command scores supplied predictions. Artifact review, split independence, label quality, calibration and venue acceptance are separate evidence required for sign-off.
