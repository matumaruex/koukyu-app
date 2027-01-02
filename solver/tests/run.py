"""全テストを順番に実行し、失敗した場合だけ詳細を表示する。"""
import argparse
import contextlib
import io
from pathlib import Path
import subprocess
import sys
import time
import unittest


TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parents[1]


def python_tests():
    started = time.perf_counter()
    report = io.StringIO()
    # HTTPサーバーなどの通常ログは隠し、失敗したテストの出力は報告に残す。
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        suite = unittest.defaultTestLoader.discover(str(TESTS))
        result = unittest.TextTestRunner(stream=report, verbosity=0, buffer=True).run(suite)
    ok = result.testsRun > 0 and result.wasSuccessful()
    skipped = f'（スキップ{len(result.skipped)}件）' if result.skipped else ''
    print(f'Python {"成功" if ok else "失敗"} {result.testsRun}件{skipped} {time.perf_counter()-started:.1f}秒',
          flush=True)
    if not ok:
        print(report.getvalue(), file=sys.stderr)
    return ok


def screen_tests():
    started = time.perf_counter()
    files = sorted(TESTS.glob('test_*.cjs'))
    failed = 0
    for path in files:
        result = subprocess.run(['node', str(path)], cwd=ROOT, capture_output=True,
                                encoding='utf-8', errors='replace')
        if result.returncode:
            failed += 1
            print(path.name, result.stdout, result.stderr, sep='\n', file=sys.stderr)
    ok = bool(files) and not failed
    print(f'画面 {"成功" if ok else "失敗"} {len(files)}ファイル {time.perf_counter()-started:.1f}秒',
          flush=True)
    return ok


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('suite', nargs='?', choices=('python', 'screen'))
    selected = parser.parse_args().suite
    python_ok = selected == 'screen' or python_tests()
    screen_ok = selected == 'python' or screen_tests()
    sys.exit(0 if python_ok and screen_ok else 1)
