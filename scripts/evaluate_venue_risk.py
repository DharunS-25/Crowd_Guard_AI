"""Score frozen severity predictions against reviewed venue window labels."""

import argparse
import json
from pathlib import Path


LEVELS = ("LOW", "MEDIUM", "HIGH")
ABSTAIN = "INSUFFICIENT_DATA"
KEYS = ("event_id", "video_id", "zone_id", "window_index")


def load_windows(path, field, allowed):
    rows = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"{field} file must contain a nonempty array")
    windows = {}
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            raise ValueError(f"{field} row {index} must be an object")
        key = tuple(row.get(name) for name in KEYS)
        if (
            any(not isinstance(value, str) or not value.strip() for value in key[:3])
            or type(key[3]) is not int
            or key[3] < 0
        ):
            raise ValueError(f"{field} row {index} has an invalid window key")
        if key in windows:
            raise ValueError(f"{field} row {index} duplicates a window")
        value = row.get(field)
        if value not in allowed:
            raise ValueError(f"{field} row {index} has an unsupported value")
        windows[key] = value
    return windows


def evaluate(reference, predictions):
    missing = reference.keys() - predictions.keys()
    extra = predictions.keys() - reference.keys()
    if missing or extra:
        raise ValueError(f"Window sets differ ({len(missing)} missing, {len(extra)} extra predictions)")

    matrix = {level: dict.fromkeys((*LEVELS, ABSTAIN), 0) for level in LEVELS}
    high_misses = []
    for key, label in reference.items():
        prediction = predictions[key]
        matrix[label][prediction] += 1
        if label == "HIGH" and prediction != "HIGH":
            high_misses.append(dict(zip(KEYS, key)) | {"prediction": prediction})

    per_class = {}
    for level in LEVELS:
        support = sum(matrix[level].values())
        predicted = sum(row[level] for row in matrix.values())
        correct = matrix[level][level]
        per_class[level] = {
            "support": support,
            "precision": correct / predicted if predicted else None,
            "recall": correct / support if support else None,
            "f1": 2 * correct / (support + predicted) if support else None,
        }
    scores = [metrics["f1"] for metrics in per_class.values()]
    abstained = sum(row[ABSTAIN] for row in matrix.values())
    return {
        "windows": len(reference),
        "events": len({key[0] for key in reference}),
        "confusion_matrix": matrix,
        "per_class": per_class,
        "macro_f1": sum(scores) / len(scores) if all(score is not None for score in scores) else None,
        "prediction_coverage": (len(reference) - abstained) / len(reference),
        "high_misses": high_misses,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("predictions", type=Path)
    args = parser.parse_args()
    try:
        reference = load_windows(args.reference, "label", LEVELS)
        predictions = load_windows(args.predictions, "prediction", (*LEVELS, ABSTAIN))
        report = evaluate(reference, predictions)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
