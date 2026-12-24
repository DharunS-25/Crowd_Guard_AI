import pytest
from scripts.train_density_forecast import FIELDS, sequences, train


def record(name):
    return dict(analysis_id=name, run_id=name, source={"display_name": name}, windows=[
        dict(analysis_id=name, run_id=name, camera_id="cam", zone_id=zone,
             window=dict(index=i, start_s=i, end_s=i+1),
             data_quality=dict(state="OK", warnings=[]),
             features=dict(values=dict.fromkeys(FIELDS, i+offset)))
        for zone, offset in [("a", 1), ("b", 10)] for i in range(4)])


def test_forecast_inputs_precede_target_and_never_mix_zones():
    x, y = sequences(record("A"))
    assert x[:, :, 0].tolist() == [[1, 2, 3], [10, 11, 12]]
    assert y.tolist() == [4, 13]


def test_forecast_excludes_missing_and_discontinuous_windows():
    data = record("A")
    data["windows"][0]["features"]["values"][FIELDS[1]] = None
    data["windows"][5]["window"]["index"] = 8
    with pytest.raises(ValueError, match="No complete"):
        sequences(data)


def test_forecast_separate_evaluation_and_no_live_eligibility(tmp_path):
    with pytest.raises(ValueError, match="distinct"):
        train(record("A"), record("A"), tmp_path)
    report = train(record("A"), record("B"), tmp_path, hidden=4, epochs=1)
    assert report["eligible_for_severity"] is False
    assert report["evaluation_sequences"] == 2
