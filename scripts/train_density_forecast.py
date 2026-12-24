"""Offline one-window density forecast. No eligibility for live severity decisions."""
import argparse
from collections import defaultdict
from hashlib import sha256
import json
import math
from pathlib import Path

import torch
from torch import nn
import yaml


FIELDS = ("density_people_per_m2", "people_count_avg", "people_count_end",
          "accumulation_people_per_s", "mean_speed_px_per_s", "velocity_variance_px2_per_s2")
HISTORY = 3
POLICY = Path(__file__).resolve().parents[1] / "crowdguard/risk/policies/crowdguard-default.yaml"


def sequences(record):
    """Require consecutive, one-second, quality-OK observations in the same recording and zone."""
    groups = defaultdict(list)
    for row in record["windows"]:
        if row["analysis_id"] != record["analysis_id"] or row["run_id"] != record["run_id"]:
            raise ValueError("Mixed runs")
        groups[row["camera_id"], row["zone_id"]].append(row)
    samples = []
    for rows in groups.values():
        rows.sort(key=lambda r: r["window"]["index"])
        for end in range(HISTORY, len(rows)):
            clip = rows[end-HISTORY:end+1]
            if any(r["data_quality"]["state"] != "OK" or "NO_DETECTIONS" in r["data_quality"]["warnings"]
                   for r in clip):
                continue
            times = [r["window"] for r in clip]
            if any(abs(t["end_s"] - t["start_s"] - 1) > 1e-6 for t in times):
                continue
            if any(a["index"] + 1 != b["index"] or abs(a["end_s"] - b["start_s"]) > 1e-6
                   for a, b in zip(times, times[1:])):
                continue
            values = [[r["features"]["values"].get(k) for k in FIELDS] for r in clip]
            if any(v is None or not math.isfinite(v) for step in values for v in step):
                continue
            samples.append(values)
    if not samples:
        raise ValueError("No complete training or evaluation sequences")
    data = torch.tensor(samples, dtype=torch.float32)
    return data[:, :-1], data[:, -1, 0]


class Forecast(nn.Module):
    def __init__(self, hidden):
        super().__init__()
        self.gru = nn.GRU(len(FIELDS), hidden, batch_first=True)
        self.change = nn.Linear(hidden, 1)

    def forward(self, x):
        return self.change(self.gru(x)[0][:, -1]).flatten()


def train(train_record, test_record, output, hidden=573, epochs=20):
    if (train_record["analysis_id"] == test_record["analysis_id"] or
            train_record["source"]["display_name"] == test_record["source"]["display_name"]):
        raise ValueError("Use distinct source videos, never a replay of the same footage")
    train_x, train_y = sequences(train_record)
    test_x, test_y = sequences(test_record)
    # Predict changes relative to the last observation, without future features.
    mean = train_x.mean(dim=(0, 1))
    std = train_x.std(dim=(0, 1)).clamp_min(1e-6)
    torch.manual_seed(42)
    model = Forecast(hidden)
    optimizer = torch.optim.AdamW(model.parameters(), lr=0.0005)
    for _ in range(epochs):
        optimizer.zero_grad()
        estimate = train_x[:, -1, 0] + model((train_x - mean) / std)
        loss = nn.functional.smooth_l1_loss(estimate, train_y)
        loss.backward()
        optimizer.step()
    model.eval()
    with torch.no_grad():
        baseline = test_x[:, -1, 0]
        forecast = (baseline + model((test_x - mean) / std)).clamp_min(0)
    policy = yaml.safe_load(POLICY.read_text(encoding="utf-8"))
    cuts = next(r["thresholds"] for r in policy["rule_signals"] if r["role"] == "density_baseline")

    def level(x):
        return (x >= cuts["MEDIUM"]).long() + (x >= cuts["HIGH"]).long() + (x > cuts["CRITICAL"]).long()

    def score(x):
        return {"density_mae": (x - test_y).abs().mean().item(),
                "tier_matches": int((level(x) == level(test_y)).sum())}

    output.mkdir(parents=True, exist_ok=True)
    path = output / "experimental-density.pt"
    torch.save({"state_dict": model.state_dict(), "mean": mean, "std": std}, path)
    report = dict(target="next observed density, not independently reviewed danger",
                  eligible_for_severity=False, sha256=sha256(path.read_bytes()).hexdigest(),
                  train_run=train_record["run_id"], evaluation_run=test_record["run_id"],
                  features=FIELDS, history=HISTORY, hidden=hidden, epochs=epochs, seed=42,
                  parameters=sum(p.numel() for p in model.parameters()), thresholds=cuts,
                  train_sequences=len(train_y), evaluation_sequences=len(test_y),
                  evaluation_tier_counts=torch.bincount(level(test_y), minlength=4).tolist(),
                  gru=score(forecast), persistence=score(baseline))
    (output / "metrics.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("train", type=Path)
    parser.add_argument("evaluate", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    torch.set_num_threads(2)
    print(json.dumps(train(json.loads(args.train.read_text(encoding="utf-8")),
                           json.loads(args.evaluate.read_text(encoding="utf-8")), args.output), indent=2))
