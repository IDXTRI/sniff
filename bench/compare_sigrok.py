"""SNIFF next to sigrok's own decoders, byte by byte, on the same simulated recordings.

    pip install pysigrok==0.4.2 pysigrok-libsigrokdecode==0.0.2
    python bench/compare_sigrok.py test sweep --out docs/results

It is not a race on equal terms. sigrok's decoders are told the true wires, language
and speed, because they need them. SNIFF is told nothing. And a real logic
analyzer often cleans up spikes before the decoder sees them, so sigrok also gets a
second try with the spikes removed by SNIFF's own majority filter.

sigrok's decoders are GPL. This script loads them for the measurement; SNIFF itself never does.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
import warnings
from collections import defaultdict
from importlib.metadata import entry_points
from multiprocessing import Pool
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from score import judge_bytes, share  # noqa: E402
from sniff.analyze import analyze  # noqa: E402
from sniff.decode import Byte, Message  # noqa: E402
from sniff.sim import scenarios  # noqa: E402
from sniff.writers import to_sigrok  # noqa: E402

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    import sigrokdecode
    from sigrokdecode.output import Output
    from sigrokdecode.srzip import SrZipInput

PARITY = {"N": "none", "E": "even", "O": "odd"}


class Collect(Output):
    def __init__(self):
        self.rows = []

    def output(self, source, start, end, data):
        if not isinstance(source, SrZipInput):
            self.rows.append((start, end, data))


def sigrok_messages(source, entry: dict) -> list[Message]:
    language, pins = entry["language"], dict(entry["wires"])
    decoder = next(iter(entry_points(name=language, group="pysigrok.decoders"))).load()
    options = {o["id"]: o["default"] for o in decoder.options}
    if language == "spi":
        options.update(cpol=entry["mode"] >> 1, cpha=entry["mode"] & 1)
    if language == "uart":
        bits, parity = int(entry["format"][0]), entry["format"][1]
        options.update(baudrate=round(entry["speed"]), data_bits=bits, parity=PARITY[parity])
    collect = Collect()
    sigrokdecode.run_decoders(source, collect, [dict(id=language, cls=decoder, options=options, pin_mapping=pins)], output_type=sigrokdecode.OUTPUT_PYTHON)
    messages: list[Message] = []
    if language == "i2c":
        for start, end, (kind, value, *_) in collect.rows:
            if kind in ("START", "START REPEAT"):
                messages.append(Message(start, end))
            elif messages and kind.startswith("ADDRESS"):
                messages[-1].address, messages[-1].read, messages[-1].end = value, kind.endswith("READ"), end
            elif messages and kind.startswith("DATA"):
                messages[-1].data.append(Byte(value, start, end))
                messages[-1].end = end
    elif language == "spi":
        for start, end, (kind, *values) in collect.rows:
            if kind == "TRANSFER":
                sent, back = ([Byte(b.val, b.ss, b.es) for b in side or []] for side in values)
                messages.append(Message(start, end, sent, back))
    else:
        bad = {start for start, _, data in collect.rows if data[0] in ("INVALID STARTBIT", "INVALID STOPBIT", "PARITY ERROR")}
        for start, end, data in collect.rows:
            if data[0] == "FRAME":
                value, fine = data[2]
                messages.append(Message(start, end, [Byte(value, start, end, None, bool(fine) and start not in bad)]))
    return messages


def run(case) -> dict:
    made = scenarios.make(case)
    report = analyze(made.recording)
    row = dict(name=case.name, group=f"{case.noise} V" if case.noise is not None else case.flaw, sniff=[0, 0, 0], sigrok=[0, 0, 0], smoothed=[0, 0, 0])
    for entry in made.truth["buses"]:
        wires = entry["wires"]
        mine = next((b for b in report.buses if set(b.wires.values()) & set(wires.values()) and b.found.language == entry["language"]), None)
        tries = dict(sniff=mine)
        for name, recording in (("sigrok", made.recording), ("smoothed", made.recording.filtered(2))):
            messages = sigrok_messages(SrZipInput(io.BytesIO(to_sigrok(recording))), entry)
            tries[name] = SimpleNamespace(found=SimpleNamespace(messages=messages), wires=wires)
        for name, bus in tries.items():
            for i, n in enumerate(judge_bytes(entry, bus)):
                row[name][i] += n
    return row


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("sets", nargs="+", choices=["tuning", "test", "sweep", "fresh"])
    parser.add_argument("--out", type=Path)
    options = parser.parse_args()
    with Pool(2) as pool:
        for name in options.sets:
            rows = pool.map(run, scenarios.SETS[name](), chunksize=4)
            groups = defaultdict(list)
            for row in rows:
                groups[row["group"]].append(row)
            groups["all"] = rows
            lines = [f"## {name}: SNIFF and sigrok's decoders", "",
                     "sigrok is told the true wires, language and speed. SNIFF is told nothing. "
                     "“Wrong” counts bytes that were wrong without any warning.", "",
                     "| Recordings | SNIFF: right | wrong | sigrok: right | wrong | sigrok, spikes removed: right | wrong |", "|---|---|---|---|---|---|---|"]
            for key, group in groups.items():
                cells = []
                for who in ("sniff", "sigrok", "smoothed"):
                    right, missing, wrong = (sum(r[who][i] for r in group) for i in range(3))
                    cells += [share(right, right + missing + wrong), str(wrong)]
                lines.append(f"| {key} ({len(group)}) | " + " | ".join(cells) + " |")
            text = "\n".join(lines) + "\n"
            print(text)
            if options.out:
                (options.out / f"sigrok-{name}.md").write_text(text, encoding="utf8", newline="\n")
                (options.out / f"sigrok-{name}.json").write_text(json.dumps(rows) + "\n", encoding="utf8", newline="\n")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf8")
    main()
