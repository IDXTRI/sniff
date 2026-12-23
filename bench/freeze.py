"""Writes or checks bench/frozen.json, the fingerprints of all test recordings.

    python bench/freeze.py          check that the test set is still the frozen one
    python bench/freeze.py --write  freeze it (done once, before the detector was written)
"""

import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sniff.sim import scenarios  # noqa: E402

PLACE = Path(__file__).with_name("frozen.json")
FROZEN = ("test", "strangers", "too-slow", "sweep")


def main() -> int:
    marks = {case.name: scenarios.fingerprint(scenarios.make(case).recording) for name in FROZEN for case in scenarios.SETS[name]()}
    if "--write" in sys.argv:
        PLACE.write_text(json.dumps(dict(numpy=np.__version__, recordings=marks), indent=0) + "\n", newline="\n")
        print(f"froze {len(marks)} recordings")
        return 0
    old = json.loads(PLACE.read_text())
    changed = [name for name in old["recordings"].keys() | marks.keys() if old["recordings"].get(name) != marks.get(name)]
    print(f"{len(marks)} recordings, {len(changed)} differ from the frozen set")
    if changed and old["numpy"] != np.__version__:
        print(f"note: frozen with numpy {old['numpy']}, this is {np.__version__}. Its random numbers may differ.")
    return 1 if changed else 0


if __name__ == "__main__":
    raise SystemExit(main())
