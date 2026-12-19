"""Offline capability checks; never downloads model weights."""
import argparse
import importlib.util
import importlib
from functools import lru_cache
import os
import shutil
import tempfile
from pathlib import Path


def capabilities():
    modules = {name: importlib.util.find_spec(name) is not None for name in ('cv2', 'torch', 'ultralytics', 'imageio_ffmpeg')}
    indoor = os.getenv("CROWDGUARD_DETECTOR_MODE") == "indoor"
    weights = os.getenv("CROWDGUARD_INDOOR_WEIGHTS" if indoor else "CROWDGUARD_YOLO_WEIGHTS", "")
    model_ready = False
    if all(modules.values()) and weights and Path(weights).is_file():
        try:
            stat = Path(weights).stat()
            model_ready = _loadable_model(str(Path(weights).resolve()), stat.st_mtime_ns, stat.st_size, indoor,
                                         os.getenv("CROWDGUARD_INDOOR_BACKEND", "opencv"),
                                         os.getenv("CROWDGUARD_DIRECTML_DEVICE", "0"))
        except Exception:
            pass
    return {
        'validation_ready': modules['cv2'],
        'analysis_ready': model_ready,
        'weights_present': bool(weights and Path(weights).is_file()),
        **modules,
    }


@lru_cache(maxsize=4)
def _loadable_model(path, modified, size, indoor=False, backend="opencv", device="0"):
    if indoor:
        from crowdguard.indoor_detection import load_network
        from ultralytics.trackers.byte_tracker import BYTETracker
        load_network(path, backend, int(device))
        return True
    importlib.import_module('torch')
    yolo = importlib.import_module('ultralytics').YOLO
    yolo(path)
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check-s3', action='store_true')
    args = parser.parse_args()
    from dotenv import load_dotenv
    load_dotenv()
    for name, ready in capabilities().items():
        print(f'{name}: {"ready" if ready else "unavailable"}')
    from crowdguard_platform.db import Database
    from crowdguard_platform.settings import Settings
    try:
        database = Database(Settings.from_env())
        database.initialize()
        with database.transaction() as connection:
            connection.execute('CREATE TEMP TABLE preflight_check (value INTEGER)')
        print('database: ready')
    except Exception:
        print('database: unavailable (check path and write permissions)')
        return 1
    try:
        root = Path('var/worker-tmp')
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=root) as probe:
            probe.write(b'check')
        print(f'temp_storage_free_mb: {shutil.disk_usage(root).free // (1024 * 1024)}')
    except OSError:
        print('temp_storage: unavailable (check disk and permissions)')
        return 1
    print('s3_configuration: ' + ('present' if os.getenv('CROWDGUARD_S3_BUCKET') and (os.getenv('CROWDGUARD_S3_REGION') or os.getenv('AWS_REGION')) else 'missing bucket or region'))
    if args.check_s3:
        import boto3
        try:
            boto3.client('s3', region_name=os.getenv('CROWDGUARD_S3_REGION') or os.getenv('AWS_REGION'),
                         endpoint_url=os.getenv('CROWDGUARD_S3_ENDPOINT_URL') or None).head_bucket(Bucket=os.environ['CROWDGUARD_S3_BUCKET'])
        except Exception:
            print('s3_access: unavailable (check credentials, bucket, region and permissions)')
            return 1
        print('s3_access: ready')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
