import json

import pytest
import torch

from scripts.train_indoor_gru import level, replay, samples, split, TemporalDensity, evaluate


def test_participant_pairs_stay_together():
    for n in range(10, 280, 20):
        assert split(f"{n:03}_a") == split(f"{n+10:03}_b")
    assert split("030_c_56_h0.txt") == "test"


def test_four_boundaries_and_gaps():
    cuts = dict(MEDIUM=2, HIGH=3.5, CRITICAL=5)
    assert level(torch.tensor([1.99, 2, 3.5, 5, 5.01]), cuts).tolist() == [0, 1, 2, 2, 3]
    assert not list(samples([(1, 1)] * 3 + [None] + [(2, 2)] * 3))
    data = torch.tensor([[[1., 1.], [2., 2.], [3., 3.], [6., 6.]]])
    score = evaluate(TemporalDensity(), data, cuts)
    assert score["transitions"] == 1
    assert score["persistence"]["confusion"][3][1] == 1


def test_replay_formats_and_quality(tmp_path):
    path = tmp_path / "record.json"
    rows = [dict(camera_id="c", zone_id="z", window=dict(index=i, start_s=i, end_s=i+1),
                 data_quality=dict(state="OK", warnings=[]),
                 values=dict(people_count_avg=6, people_count_end=8, density_people_per_m2=3))
            for i in range(4)]

    def read():
        path.write_text(json.dumps({"windows": rows}))
        return replay(path)

    assert read().tolist() == [[[3., 4.]]*4]
    for row in rows:
        row["features"] = {"values": row.pop("values")}
    assert read().tolist() == [[[3., 4.]]*4]
    rows[2]["data_quality"]["warnings"] = ["NO_DETECTIONS"]
    with pytest.raises(ValueError, match="No eligible"):
        read()
    rows[2]["run_id"] = "another"
    with pytest.raises(ValueError, match="Mixed runs"):
        read()
