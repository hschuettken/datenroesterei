#!/usr/bin/env python3
"""Runs all test_*.py without pytest:  python3 tests/run_all.py [filter]

Every function ``test_*`` in ``tests/test_*.py`` is called; errors = AssertionError/Exception.
(The dev box runs no pytest; the test files are still pytest-compatible.)
"""
import importlib.util
import os
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)


def main(flt: str = "") -> int:
    ok = bad = 0
    for fn in sorted(os.listdir(HERE)):
        if not (fn.startswith("test_") and fn.endswith(".py")):
            continue
        spec = importlib.util.spec_from_file_location(fn[:-3], os.path.join(HERE, fn))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        for name in sorted(dir(mod)):
            if not name.startswith("test_") or flt not in f"{fn}::{name}":
                continue
            t0 = time.time()
            try:
                getattr(mod, name)()
                ok += 1
                print(f"ok   {fn}::{name} ({time.time()-t0:.1f}s)")
            except Exception:
                bad += 1
                print(f"FAIL {fn}::{name}")
                traceback.print_exc()
    print(f"\n{ok} passed, {bad} failed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else ""))
