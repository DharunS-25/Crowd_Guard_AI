"""Create blank reviewer labels from a complete CrowdGuard results export."""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages" / "contracts"))

from crowdguard_contracts.results import ResultsResponse


def make_label_rows(result: ResultsResponse, event_id: str, video_id: str) -> list[dict]:
    if result.next_cursor is not None:
        raise ValueError("Use the full results.json artifact rather than a paginated API response")
    if not result.windows:
        raise ValueError("The export contains no complete zone windows")
    if not event_id.strip() or not video_id.strip():
        raise ValueError("Event ID and video ID are required")

    rows = []
    seen = set()
    for row in sorted(result.windows, key=lambda row: (row.zone_id, row.window.index)):
        if row.analysis_id != result.analysis_id or row.run_id != result.run_id:
            raise ValueError("The export contains windows from a different run")
        key = (row.zone_id, row.window.index)
        if key in seen:
            raise ValueError(f"Duplicate zone window: {key}")
        seen.add(key)
        rows.append({
            "event_id": event_id.strip(),
            "video_id": video_id.strip(),
            "zone_id": row.zone_id,
            "window_index": row.window.index,
            "start_s": row.window.start_s,
            "end_s": row.window.end_s,
            "camera_id": row.camera_id,
            "zone_config_id": result.zone_config.id,
            "zone_config_version": result.zone_config.version,
            "zone_config_sha256": result.zone_config.sha256,
            "analysis_id": result.analysis_id,
            "run_id": result.run_id,
            "label": None,
            "notes": "",
        })
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--event-id", required=True)
    parser.add_argument("--video-id", required=True)
    args = parser.parse_args()
    try:
        results = ResultsResponse.model_validate_json(args.results.read_bytes())
        rows = make_label_rows(results, args.event_id, args.video_id)
        with args.output.open("x", encoding="utf-8") as output:
            json.dump(rows, output, indent=2)
            output.write("\n")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(f"Created {len(rows)} blank zone windows in {args.output}")


if __name__ == "__main__":
    main()
