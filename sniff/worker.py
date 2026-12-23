"""Reads one recording from standard input and writes the page's data to standard output. Used by the server."""

import argparse
import json
import sys

from . import demos
from .analyze import analyze
from .page import payload
from .readers import BadRecording, read


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--demo")
    parser.add_argument("--title", default="Your recording")
    parser.add_argument("--rate", type=float)
    options = parser.parse_args()
    out = sys.stdout.buffer
    try:
        if options.demo:
            demo = next(d for d in demos.DEMOS if d.id == options.demo)
            data = payload(analyze(demos.recording(demo.id)), demo.title, demo.about, simulated=True, id=demo.id)
        else:
            data = payload(analyze(read(sys.stdin.buffer.read(), options.rate)), options.title)
    except BadRecording as problem:
        out.write(json.dumps(dict(problem=str(problem), needs_rate="give the sample rate" in str(problem))).encode())
        return 3
    out.write(json.dumps(data, separators=(",", ":"), allow_nan=False).encode())
    return 0


if __name__ == "__main__":
    sys.exit(main())
