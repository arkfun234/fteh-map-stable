"""Run upstream and research tests with network/cloud clients disabled.

Usage: python -B -X utf8 scripts/run_psych_v11_offline.py
Requires the application's installed dependencies; never installs packages.
"""
import argparse
import json
import os
from pathlib import Path
import runpy
import socket
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
TESTS = [f'src/tests/test_{name}.py' for name in (
    'gemini_config', 'hotel_card_matching', 'hotel_spot_join', 'closed_spots',
    'keyword_match_scale', 'spot_lodging_cap')]
TESTS += ['tests/test_psych_v11_modules.py', 'tests/test_psych_v11_integration.py']
TESTS += ['tests/test_psych_v11_phase2a.py']
TESTS += ['tests/test_psych_v11_phase2b.py']
TESTS += ['tests/test_psych_v11_phase3a.py']
TESTS += ['tests/test_trip_constraints.py']
TESTS += ['tests/test_lodging_sections_phase3h.py']
TESTS += ['tests/test_sandbox_ui.py']
TESTS += ['tests/test_ab_phase5a.py']
TESTS += ['tests/test_live_demo.py']


def run_child(relative_path):
    if relative_path not in TESTS:
        raise ValueError('Only the reviewed offline test allowlist can be run')
    sys.dont_write_bytecode = True
    # Tests modify this in-memory map, not OS environment or configuration files.
    os.environ = dict(os.environ)

    def denied(*args, **kwargs):
        raise AssertionError('Offline suite forbids network and real BigQuery clients')

    if os.name == 'nt' and relative_path == 'tests/test_psych_v11_phase2b.py':
        # Windows asyncio uses a loopback socketpair as its wake-up pipe. Allow
        # only creation of that pair, connected to our own ephemeral listener;
        # arbitrary loopback/outbound connects and DNS remain forbidden.
        original_connect = socket.socket.connect

        def wakeup_socketpair():
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
                listener.bind(('127.0.0.1', 0))
                listener.listen(1)
                writer = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                try:
                    original_connect(writer, listener.getsockname())
                    reader, _ = listener.accept()
                except BaseException:
                    writer.close()
                    raise
            return reader, writer

        socket.socketpair = wakeup_socketpair

    socket.socket.connect = denied
    socket.socket.connect_ex = denied
    socket.create_connection = denied
    socket.getaddrinfo = denied
    from google.cloud import bigquery
    bigquery.Client = denied
    temp_root = ROOT.parent / '_temp/psych_v11_phase1/test_tmp'
    temp_root.mkdir(parents=True, exist_ok=True)
    tempfile.tempdir = str(temp_root)
    target = ROOT / relative_path
    sys.path.insert(0, str(target.parent))
    sys.argv = [str(target)]
    runpy.run_path(str(target), run_name='__main__')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--child', choices=TESTS)
    parser.add_argument('--results', type=Path, help='Optional local JSON test summary')
    parser.add_argument('--dependency-dir', type=Path,
                        help='Optional isolated installed test packages; never installs or changes environment')
    args = parser.parse_args()
    dependency_args = []
    if args.dependency_dir:
        dependency_dir = args.dependency_dir.resolve(strict=True)
        if not dependency_dir.is_dir():
            parser.error('--dependency-dir must be a directory')
        sys.path.insert(0, str(dependency_dir))
        dependency_args = ['--dependency-dir', str(dependency_dir)]
    if args.child:
        run_child(args.child)
        return 0
    results = []
    for name in TESTS:
        try:
            proc = subprocess.run([sys.executable, '-B', '-X', 'utf8', str(Path(__file__).resolve()),
                                   '--child', name, *dependency_args], cwd=ROOT, capture_output=True,
                                  text=True, encoding='utf-8', timeout=90)
            entry = {'test': name, 'exit_code': proc.returncode, 'output': proc.stdout + proc.stderr}
        except subprocess.TimeoutExpired:
            entry = {'test': name, 'exit_code': 124, 'output': 'Offline test exceeded 90 seconds'}
        results.append(entry)
        print(('PASS ' if entry['exit_code'] == 0 else 'FAIL ') + name, flush=True)
        if entry['exit_code']:
            print(entry['output'], flush=True)
    if args.results:
        args.results.parent.mkdir(parents=True, exist_ok=True)
        args.results.write_text(json.dumps(results, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return int(any(item['exit_code'] for item in results))


if __name__ == '__main__':
    raise SystemExit(main())
