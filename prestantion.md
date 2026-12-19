# CrowdGuard AI

**Zone-based crowd assessment from uploaded video**
Presentation for 5 December 2026 · 7 minutes including the demonstration

## Slide 1 — Problem and objective

- A single camera view can contain several crowd conditions at the same time.
- An operator needs to know **which zone**, **when**, and **what evidence** supports the assessment.
- CrowdGuard AI turns an uploaded video into an annotated replay and a time-indexed record for each zone.

**Say:** “We built a web application that takes one venue video and shows how crowd conditions change across zones. The output combines the original scene, tracked people, and the measurements behind each risk tier.”

## Slide 2 — Operator workflow

1. Upload an authorized MP4, MOV, or AVI. The browser sends it directly to private S3 using signed URLs. Large videos use multipart upload.
2. Wait for validation, then draw polygons on the preview frame or start with the automatic layout and edit the suggested zones.
3. Record the **floor area in m²** and its **measurement source** for each zone. Add the expected direction of travel when known.
4. Start analysis. The worker processes the video in the background while the web app shows job status.
5. Play the annotated result, select a zone and time window, or download the data.

**Say:** “An automatic layout gives the operator starting polygons. Physical area comes from the venue plan or a known scale for synthetic footage.”

## Slide 3 — System architecture

```mermaid
flowchart LR
    UI["React + Vite"] -->|"Session and signed URLs"| API["FastAPI"]
    UI -->|"Single or multipart upload"| S3["Private S3"]
    API -->|"Queue and analysis state"| DB["SQLite"]
    DB -->|"Claim jobs with leases"| W["Python worker"]
    S3 -->|"Uploaded footage"| W
    W -->|"OpenCV decode and validation"| CV["YOLO → ByteTrack"]
    CV -->|"Tracks grouped by polygon"| F["Temporal zone features"]
    F -->|"Count, measured area and quality"| P["Versioned decision policy"]
    P -->|"Annotated MP4, CSV, JSON"| S3
    W -->|"Status and registered results"| DB
    API -->|"Status and signed result links"| UI
```

- **React** handles uploads, zone drawing and the results dashboard. **FastAPI** handles requests and starts jobs.
- **SQLite** stores uploads, versioned zone maps, job progress and artifact records. **S3** stores footage, preview images and results.
- The **Python worker** performs validation, detection, tracking, feature extraction and rendering.

**Say:** “We separated the upload, analysis queue and storage from the computer vision pipeline. This lets the user follow progress while model inference runs in the background.”

## Slide 4 — Detection and zone measurements

- **OpenCV** reads and validates the video. **YOLO** detects people, and **ByteTrack** assigns IDs across frames.
- Dense-crowd mode merges detections from the full frame and overlapping crops before tracking.
- Each tracked person is assigned to a polygon using the bottom center of their bounding box. The worker aggregates observations into time windows.
- The dashboard and exports include count, physical density, accumulation, image speed and speed change, velocity variance, counterflow, crossflow and stationary duration. Flow comparisons need an expected direction. Speed is measured in **pixels per second**.

**Say:** “Tracking provides the motion history. The worker summarizes it per zone and time window, which lets us compare different areas within a single video.”

## Slide 5 — How the four tiers are assigned

**Zone density = mean tracked people during the window ÷ measured floor area (m²)**

| Tier | Overlay | Density in people/m² |
|---|---|---:|
| Low | Green | Below 2 |
| Caution | Yellow | 2 to below 3.5 |
| High | Orange | 3.5 through 5 |
| Critical | Red | Above 5 |

- The current density policy is `crowdguard-default@0.2.0`, labeled **experimental**. The API stores Caution as `MEDIUM`.
- Missing area or unusable observations produce `INSUFFICIENT_DATA`, with a recorded reason.
- The system reports motion features separately. Movement-based escalation requires configured thresholds.

**Say:** “For example, six tracked people across four square metres gives 1.5 people per square metre, which is Low. With a missing area, the system can report the six tracks but cannot calculate density.”

## Slide 6 — Demonstration with the completed run

**Clip:** `f12kilo.mp4` · synthetic crowd scene · 10 seconds at 24 fps. Each of the four saved polygons covers **4 m²**. The run produced **40 zone windows**, and every window received a tier.

| Zone | Estimated density range | Observed tiers |
|---|---:|---|
| Zone 1 | 3.69–3.81 people/m² | High in all 10 windows |
| Zone 2 | 4.73–5.11 people/m² | High in 8 windows and Critical in 2 |
| Zone 3 | 1.50 people/m² | Low in all 10 windows |
| Zone 4 | 2.67–3.02 people/m² | Caution in all 10 windows |

![Verified demo frame showing green, yellow, orange, and red zones at 2.5 seconds](var/examples/f12kilo-four-tier-demo.jpg)

**Show:** Open the [completed demo in CrowdGuard](http://127.0.0.1:4173/?analysis=an_c4ae454e984f4c37a53ddbbbe16377af#workspace), play the annotated video, and pause at **2.5 seconds**. All four colors appear together. Select **Zone 2** and show the Critical windows from **2–3 s** and **3–4 s**. Open the matching row’s measurements and point out that the overlay and table share the same assessment.

**Offline backup:** [Annotated MP4](var/examples/f12kilo-four-tier-demo.mp4) · [Still frame at 2.5 seconds](var/examples/f12kilo-four-tier-demo.jpg). Play the completed run during the talk. The saved ten-second demo took about **6 minutes** to detect and track on the local CPU.

## Slide 7 — What we improved and verified

| Issue | Change and evidence |
|---|---|
| Slow zone preview | The worker still scans the video for validation, but only converts the first frame to an image for the preview. One 634-frame local decode comparison improved from **4.50 s to 2.29 s**. |
| CPU detection bottleneck | YOLO batches equal-size crops. In a separate comparison at the same resolution, four CPU threads cut median detection time from **2.06 s to 1.43 s per frame** across ten frames, with matching tracked counts. |
| Unclear background progress | Added job leases, worker heartbeats, retry and cancellation states, stage timings, and a workflow monitor. |
| Unexplained unknown risk | The result shows the reason and expected unit. We reproduced unknown risk with omitted areas, then ran the same demo with **4 m²** per zone and verified all four tiers. |

**Checks recorded during development:** 169 backend tests passed and one skipped after the four-tier implementation. The frontend passed type checking and 25 web tests. A Chrome workflow test confirmed that measurements on an automatically drawn zone reached the analysis request. After batching, 51 targeted Python tests passed. These checks verify system behavior. Detection accuracy requires labeled footage and a separate evaluation.

## Slide 8 — Limits and next steps

- **Current scope:** uploaded video, one camera per analysis, zone-level decision support, and downloadable replay and measurements.
- **Validate on representative venue footage:** compare counts and tracking against labeled ground truth, including dense crowds and partial occlusion. Review thresholds with the venue’s safety lead.
- **Improve throughput:** benchmark an optimized CPU runtime or GPU at the same resolution, and compare the resulting tracks before adopting it.
- **Future work:** live and multi-camera monitoring, validated movement-based escalation, alert workflows, and evacuation planning after separate validation.

**Closing line:** “We completed the path from upload to traceable, color-coded zone results. The demo shows how the same footage produces meaningful density tiers once the zone measurements are supplied.”

## Likely questions

| Question | Answer |
|---|---|
| Did you train a new crowd-risk model? | We integrated YOLO and ByteTrack, built zone features, and implemented a versioned density policy. The four-tier output comes from the policy. |
| Why do zones need a measured area? | A polygon provides image coordinates. People per square metre needs the physical floor area covered by that polygon. |
| What happens if the inputs are incomplete? | The result retains the available measurements and records `INSUFFICIENT_DATA` for the affected window. |
| Why can processing take several minutes? | In tiled mode, detection analyzes the full image and four crops for every frame. CPU inference accounted for about six minutes on the demo. |
| Can the demo tiers drive venue decisions today? | The demonstrated thresholds have experimental status. Operational use needs venue-specific criteria, representative validation and review by the responsible safety team. |

## Before presenting

- Open the [completed dashboard run](http://127.0.0.1:4173/?analysis=an_c4ae454e984f4c37a53ddbbbe16377af#workspace) and the [offline MP4](var/examples/f12kilo-four-tier-demo.mp4).
- Test playback at **2.5 seconds**. Keep the still frame ready if playback or the network is slow.
- If you show zone setup, use the synthetic demo’s **4 m²** per square and cite its floor markings as the source. Return to the completed run for results.
