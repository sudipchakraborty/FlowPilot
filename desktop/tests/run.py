"""! Run desktop test modules in parallel and print only failures and a summary.

From desktop/: python tests/run.py [-j N] [WORD ...]
Each WORD selects modules whose name contains it. No words runs every module.
"""

import argparse
import os
import re
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import monotonic


DESKTOP = Path(__file__).resolve().parents[1]
_TIMEOUT = 600
_CHUNK = 10
# These start dozens of Git processes per test, at about 0.2 seconds each on Windows.
_SLOW = {"tests.test_source_git", "tests.test_source_updates_git"}


def _names(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from _names(test)
        else:
            yield test.id()


def _chunks(module):
    """! Split long modules. Discovery supplies the expected count, so no test can be dropped silently."""
    names = list(_names(unittest.defaultTestLoader.loadTestsFromName(module)))
    size = 4 if module in _SLOW else _CHUNK
    if len(names) <= size or any("_FailedTest" in name for name in names):
        return [(module, [module], len(names))]
    return [(module, names[start:start + size], len(names[start:start + size]))
            for start in range(0, len(names), size)]


def _run(job):
    """! Isolate each chunk in its own process, so one Qt crash cannot hide other results."""
    module, names, expected = job
    started = monotonic()
    try:
        result = subprocess.run(
            [sys.executable, "-m", "unittest", *names], cwd=DESKTOP, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=_TIMEOUT,
            env={"QT_QPA_PLATFORM": "offscreen", **os.environ, "PYTHONIOENCODING": "utf-8"},
        )
        output, code = result.stdout + result.stderr, result.returncode
    except subprocess.TimeoutExpired:
        output, code = f"Timed out after {_TIMEOUT} seconds.", 1
    count = re.search(r"^Ran (\d+) test", output, re.M)
    skipped = re.search(r"skipped=(\d+)", output)
    passed = code == 0 and count is not None and int(count[1]) == expected
    return module, passed, int(count[1]) if count else 0, int(skipped[1]) if skipped else 0, monotonic() - started, output


def main():
    parser = argparse.ArgumentParser(description="Run desktop tests in parallel.")
    parser.add_argument("words", nargs="*", help="select modules whose name contains any of these")
    parser.add_argument("-j", type=int, default=4, help="parallel processes, 4 by default (more can exhaust RAM and cause timeouts)")
    options = parser.parse_args()
    files = [*(DESKTOP / "tests").glob("test_*.py"), *(DESKTOP / "flowpilot_desktop").rglob("test_*.py")]
    modules = sorted(".".join(path.relative_to(DESKTOP).with_suffix("").parts) for path in files)
    if options.words:
        modules = [module for module in modules if any(word in module for word in options.words)]
    if not modules:
        parser.error("No test modules match.")
    started = monotonic()
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    sys.path.insert(0, str(DESKTOP))
    jobs = [job for module in modules for job in _chunks(module)]
    # Start the slow jobs first to avoid waiting for them at the end.
    jobs.sort(key=lambda job: job[0] not in _SLOW)
    with ThreadPoolExecutor(max(1, options.j)) as pool:
        results = list(pool.map(_run, jobs))
    failures = [result for result in results if not result[1]]
    for module, _, _, _, _, output in failures:
        print(f"FAILED {module}\n{output[-3000:].strip()}\n")
    slowest = max(results, key=lambda result: result[4])
    failed = len({result[0] for result in failures})
    print(f"{sum(r[2] for r in results)} tests in {len(modules)} modules, {sum(r[3] for r in results)} skipped, "
          f"{failed} failed modules, {monotonic() - started:.0f}s (slowest {slowest[0]} {slowest[4]:.0f}s)")
    return bool(failures)


if __name__ == "__main__":
    sys.exit(main())
