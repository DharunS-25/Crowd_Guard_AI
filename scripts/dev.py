"""Start the local API, web app and worker; Ctrl+C stops owned children."""
import argparse
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]


def worker_environments(environment, cores):
    """One tracker per job. Pair DirectML slots only with explicit opt-in."""
    count = int(environment.get('CROWDGUARD_WORKER_COUNT', '2' if cores >= 8 else '1'))
    if not 1 <= count <= 4:
        raise ValueError('CROWDGUARD_WORKER_COUNT must be 1–4')
    threads = int(environment.get('CROWDGUARD_TORCH_THREADS', '2'))
    if threads < 1:
        raise ValueError('CROWDGUARD_TORCH_THREADS must be positive')
    batch = environment.get("CROWDGUARD_GPU_BATCH_SIZE", "1")
    if batch not in ("1", "2"):
        raise ValueError("CROWDGUARD_GPU_BATCH_SIZE must be 1 or 2")
    paired = (batch == "2" and count >= 2 and environment.get("CROWDGUARD_DETECTOR_MODE") == "indoor"
              and environment.get("CROWDGUARD_INDOOR_BACKEND") == "directml")
    for index in range(0, count, 2 if paired else 1):
        env = environment.copy()
        if count > 1:
            env["CROWDGUARD_WORKER_SLOT"] = str(index)
            env["CROWDGUARD_WORKER_SLOTS"] = "2" if paired and index + 1 < count else "1"
            budget = str(min(threads, max(1, (cores - 2) // count)))
            env.update(CROWDGUARD_TORCH_THREADS=budget, OMP_NUM_THREADS=budget,
                       MKL_NUM_THREADS=budget, OPENBLAS_NUM_THREADS='1',
                       OPENCV_FOR_THREADS_NUM='1', OPENCV_FFMPEG_THREADS='2')
            if env.get('CROWDGUARD_WORKER_ID'):
                env['CROWDGUARD_WORKER_ID'] += f'-{index + 1}'
        yield ('worker' if index == 0 else f'worker-{index + 1}'), env


def main():
    os.chdir(ROOT)
    sys.path[:0] = [str(ROOT / p) for p in ('apps/worker', 'apps/api', 'packages/platform', 'packages/contracts', '.')]
    from dotenv import load_dotenv
    load_dotenv(ROOT / '.env')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    if args.check:
        workers = list(worker_environments(os.environ, os.cpu_count() or 1))
        print(f'Worker processes: {len(workers)}')
        from crowdguard_worker.preflight import capabilities

        ready = capabilities()
        for key, value in ready.items():
            print(f'{key}: {"ready" if value else "unavailable"}')
        return 0 if ready['validation_ready'] else 1
    npm = shutil.which('npm.cmd' if os.name == 'nt' else 'npm')
    if not npm:
        raise RuntimeError('Install Node/npm before starting the web app')
    for port in (8000, 4173):
        with socket.socket() as check:
            if check.connect_ex(('127.0.0.1', port)) == 0:
                raise RuntimeError(f'Port {port} is occupied; stop the existing service first')
    environment = os.environ.copy()
    environment['PYTHONPATH'] = os.pathsep.join(sys.path[:5])
    environment['VITE_API_BASE_URL'] = 'http://127.0.0.1:8000'
    environment.setdefault('YOLO_CONFIG_DIR', str(ROOT / 'var' / 'ultralytics'))
    commands = [
        ('api', [sys.executable, '-m', 'uvicorn', 'crowdguard_api.main:app', '--host', '127.0.0.1', '--port', '8000']),
        ('web', [npm, 'run', 'dev', '--prefix', 'apps/web', '--', '--host', '127.0.0.1', '--port', '4173', '--strictPort']),
    ]
    worker_envs = dict(worker_environments(environment, os.cpu_count() or 1))
    commands.extend((name, [sys.executable, '-m', 'crowdguard_worker.runner']) for name in worker_envs)
    children, logs = [], []
    (ROOT / 'var/logs').mkdir(parents=True, exist_ok=True)
    try:
        for name, command in commands:
            log = (ROOT / 'var/logs' / f'{name}.log').open('a', encoding='utf-8')
            logs.append(log)
            children.append(subprocess.Popen(command, env=worker_envs.get(name, environment), stdout=log, stderr=subprocess.STDOUT,
                                             start_new_session=os.name != 'nt'))
        print('Open http://127.0.0.1:4173 — logs: var/logs — Ctrl+C to stop', flush=True)
        while all(child.poll() is None for child in children):
            time.sleep(.5)
        return 1
    except KeyboardInterrupt:
        return 0
    finally:
        for child in reversed(children):
            if child.poll() is None:
                if os.name == 'nt':
                    subprocess.run(['taskkill', '/PID', str(child.pid), '/T', '/F'], capture_output=True)
                else:
                    os.killpg(child.pid, signal.SIGTERM)
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
        for log in logs:
            log.close()


if __name__ == '__main__':
    raise SystemExit(main())
