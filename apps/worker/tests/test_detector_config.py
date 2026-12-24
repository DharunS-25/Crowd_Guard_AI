import pytest
from crowdguard_worker.runner import _configured_detector_factory

def test_detector_configuration_reaches_core_without_changing_cli(monkeypatch, tmp_path):
    path = tmp_path / 'model.pt'; path.write_bytes(b'test')
    monkeypatch.setenv('CROWDGUARD_YOLO_WEIGHTS', str(path))
    monkeypatch.setenv('CROWDGUARD_YOLO_IMGSZ', '1280')
    monkeypatch.setenv('CROWDGUARD_YOLO_CONF', '.25')
    monkeypatch.setattr('crowdguard.processing.UltralyticsDetector', lambda **kwargs: kwargs)
    result = _configured_detector_factory()
    assert result['imgsz'] == 1280
    assert result['conf'] == .25

def test_detector_configuration_rejects_invalid_size(monkeypatch,tmp_path):
    path=tmp_path/'model.pt';path.write_bytes(b'test')
    monkeypatch.setenv('CROWDGUARD_YOLO_WEIGHTS',str(path))
    monkeypatch.setenv('CROWDGUARD_YOLO_IMGSZ','0')
    with pytest.raises(ValueError): _configured_detector_factory()
