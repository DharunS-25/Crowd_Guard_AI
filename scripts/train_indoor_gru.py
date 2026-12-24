"""Research only. Forecast next-second zone density from three one-second observations."""
import argparse
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import torch
from torch import nn
import yaml

POLICY = Path(__file__).resolve().parents[1] / "crowdguard/risk/policies/crowdguard-default.yaml"
ARCHIVES = {
    "entrance": "1918daa6c774325d8daeae31cd79da6b6cbfadeb77e8fefeffededfe979815e8",
    "crossing": "64c14b11251ac6fdd530939014bf74a81cebae54e275465effa02bbbb66b3e89",
}


def split(name):
    # Wuppertal groups each performed two adjacent runs with different motivation.
    if name.startswith("crossing_"):
        return "train"
    pair = (int(name[:3]) // 10 - 1) // 2
    if pair in (1, 5, 11):
        return "test"
    return "validation" if pair in (3, 7) else "train"


def samples(observations):
    # Each row is mean and final density. None marks a gap, never an empty zone.
    for i in range(3, len(observations)):
        clip = observations[i-3:i+1]
        if all(row is not None for row in clip):
            yield clip


def trajectories(file, entrance):
    frame, x, y = np.loadtxt(file, usecols=(1, 2, 3), unpack=True)
    fps = 25 if entrance else 16
    if not np.isfinite([frame, x, y]).all() or (frame < 0).any() or (frame % 1).any():
        raise ValueError("Invalid trajectory")
    frame = frame.astype(int)
    # One centered entrance strip, or four disjoint quadrants around the crossing.
    zones = [(-0.6, 0, 1.2, 1.5)] if entrance else [
        (a, b, 2, 2) for a in (-2, 0) for b in (-2, 0)]
    total = (frame.max()+1) // fps * fps
    covered = np.bincount(frame)[:total].reshape(-1, fps).min(1) > 0
    for a, b, w, h in zones:
        inside = (x >= a) & (x < a+w) & (y >= b) & (y < b+h)
        counts = np.bincount(frame[inside], minlength=total)[:total].reshape(-1, fps)
        density = counts / (w*h)
        yield from samples([(row.mean(), row[-1]) if valid else None
                            for valid, row in zip(covered, density)])


def corpus(root):
    groups, files = defaultdict(list), defaultdict(list)
    for key, digest in ARCHIVES.items():
        path = root / (key + ".zip")
        if sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Unexpected archive {key}")
        with ZipFile(path) as z:
            for name in sorted(z.namelist()):
                if "/" in name or not name.endswith(".txt"):
                    continue
                if key == "crossing" and not name.startswith(("crossing_90_d_", "crossing_90_g_")):
                    continue
                part = split(name)
                files[part].append(name)
                with z.open(name) as f:
                    groups[part].extend(trajectories(f, key == "entrance"))
    return {k: torch.tensor(v, dtype=torch.float32) for k, v in groups.items()}, files


def replay(path):
    record = json.loads(path.read_text(encoding="utf8"))
    groups = defaultdict(dict)
    for r in record["windows"]:
        if any(r.get(k) != record.get(k) for k in ("analysis_id", "run_id")):
            raise ValueError("Mixed runs")
        q, t, v = r["data_quality"], r["window"], r.get("features", r)["values"]
        i = t["index"]
        group = groups[r["camera_id"], r["zone_id"]]
        if i in group:
            raise ValueError("Duplicate window")
        group[i] = None
        if (q["state"] != "OK" or "NO_DETECTIONS" in q["warnings"]
                or abs(t["start_s"]-i) > 1e-6 or abs(t["end_s"]-i-1) > 1e-6):
            continue
        d, avg, end = (v.get(k) for k in ("density_people_per_m2", "people_count_avg", "people_count_end"))
        if all(a is not None and np.isfinite(a) and a >= 0 for a in (d, avg, end)) and avg and d:
            group[i] = (d, end*d/avg)
    clips = []
    for g in groups.values():
        for i in sorted(g):
            clips.extend(samples([g.get(j) for j in range(i-3, i+1)]))
    if not clips:
        raise ValueError("No eligible replay windows")
    return torch.tensor(clips, dtype=torch.float32)


class TemporalDensity(nn.Module):
    def __init__(self):
        super().__init__()
        self.gru = nn.GRU(3, 16, batch_first=True)
        self.head = nn.Linear(16, 1)

    def forward(self, history):
        mean, end = history.unbind(-1)
        delta = end - mean
        trend = torch.diff(mean, prepend=mean[:, :1], dim=1)
        state = self.gru(torch.stack((mean, delta, trend), dim=-1))[0][:, -1]
        return (mean[:, -1] + self.head(state).flatten()).clamp_min(0)


def level(d, cuts):
    return (d >= cuts["MEDIUM"]).long() + (d >= cuts["HIGH"]).long() + (d > cuts["CRITICAL"]).long()


@torch.no_grad()
def evaluate(model, data, cuts):
    y, last = data[:, 3, 0], data[:, 2, 0]
    truth = level(y, cuts)
    changed = truth != level(last, cuts)

    def metrics(prediction):
        predicted = level(prediction, cuts)
        correct = predicted == truth
        return dict(mae=float((prediction-y).abs().mean()), matches=int(correct.sum()),
                    transition_matches=int(correct[changed].sum()),
                    confusion=torch.bincount(4*truth+predicted, minlength=16).reshape(4, 4).tolist())
    return dict(n=len(y), counts=torch.bincount(truth, minlength=4).tolist(),
                transitions=int(changed.sum()), persistence=metrics(last), gru=metrics(model(data[:, :3])))


def train(root, videos):
    torch.set_num_threads(2)
    torch.manual_seed(42)
    data, files = corpus(root)
    policy = yaml.safe_load(POLICY.read_text(encoding="utf8"))
    cuts = next(r["thresholds"] for r in policy["rule_signals"] if r["role"] == "density_baseline")
    model = TemporalDensity()
    optimizer = torch.optim.AdamW(model.parameters(), lr=0.004)
    best = float("inf")
    for epoch in range(40):
        for ids in torch.randperm(len(data["train"])).split(256):
            batch = data["train"][ids]
            optimizer.zero_grad()
            loss = nn.functional.l1_loss(model(batch[:, :3]), batch[:, 3, 0])
            loss.backward()
            optimizer.step()
        error = evaluate(model, data["validation"], cuts)["gru"]["mae"]
        if error < best:
            best, chosen = error, epoch+1
            state = {k: v.detach().clone() for k, v in model.state_dict().items()}
    model.load_state_dict(state)
    model.eval()
    for path in videos:
        if path.stem in data:
            raise ValueError("Duplicate evaluation name")
        data[path.stem] = replay(path)
    weights = root / "experimental-gru.pt"
    torch.save(dict(state_dict=state, eligible_for_severity=False, target="next_second_density"), weights)
    results = {k: evaluate(model, v, cuts) for k, v in data.items()}
    report = dict(files=files, archives=ARCHIVES, seed=42, best_epoch=chosen, thresholds=cuts,
                  policy_version=policy["version"], eligible_for_severity=False,
                  parameters=sum(p.numel() for p in model.parameters()), target="next_second_density",
                  sha256=sha256(weights.read_bytes()).hexdigest(), results=results)
    (root/"study.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    print(json.dumps(results))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("videos", type=Path, nargs="*")
    args = parser.parse_args()
    train(args.root, args.videos)
