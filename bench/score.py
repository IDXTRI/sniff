"""Compares what SNIFF says with what the simulator really did.

    python bench/score.py tuning
    python bench/score.py test strangers too-slow sweep --out docs/results

Every recording is simulated. Uses two processes.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import defaultdict
from multiprocessing import Pool
from pathlib import Path

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from baseline import rule_of_thumb  # noqa: E402
from sniff.analyze import analyze  # noqa: E402
from sniff.sim import scenarios  # noqa: E402

LEVELS = ("known", "likely", "guess")
CLOSE = {"acceleration": 0.004, "voltage": 0.0006, "latitude": 0.0001, "longitude": 0.0001, "input": 0.0}


def same_wires(language: str, truth: dict, got: dict) -> bool:
    if language != "spi":
        return truth == got
    data = {truth[r] for r in ("mosi", "miso") if r in truth}
    mine = {w for r, w in got.items() if r not in ("clk", "cs")}
    return truth["clk"] == got["clk"] and truth["cs"] == got.get("cs") and data == mine


def close(quantity: str, a, b) -> bool:
    if quantity == "text" and b.startswith("…"):  # said to be only the end of a line
        return a.endswith(b[1:])
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= CLOSE.get(quantity.split()[0], 0.02) + 1e-9
    return a == b


def judge_bytes(entry: dict, bus) -> tuple[int, int, int]:
    """Bytes that were right, missing (or flagged as unsure), and wrong without a warning."""
    right = missing = wrong = 0
    messages = bus.found.messages if bus else []
    if entry["language"] == "uart":
        got = sorted((b.start, b.value, b.sure) for m in messages for b in m.data)
        for said in entry["said"]:
            if not said["whole"]:
                continue
            size = (said["t1"] - said["t0"]) / 3
            near = [g for g in got if abs(g[0] - said["t0"]) <= size]
            if not near or not near[0][2]:
                missing += 1
            elif near[0][1] == said["value"]:
                right += 1
            else:
                wrong += 1
        return right, missing, wrong
    for said in entry["said"]:
        if not said["whole"]:
            continue
        if entry["language"] == "i2c":
            want = [said["address"] << 1 | said["read"], *said["data"]]
        else:
            want = (said["mosi"] or []) + (said["miso"] or [])
        middle = (said["t0"] + said["t1"]) / 2
        near = [m for m in messages if m.start - 3 <= middle <= m.end + 3]
        if not near:
            missing += len(want)
            continue
        m = near[0]
        if entry["language"] == "i2c":
            got = [((m.address or 0) << 1 | bool(m.read), "damage" not in m.damage and "address" not in m.damage)] + [(b.value, b.sure) for b in m.data]
        else:
            sent, back = m.data, m.back or []
            if "mosi" in bus.wires and "miso" not in bus.wires and said["mosi"] is None or "data a" in bus.wires and said["mosi"] is None:
                sent, back = back, sent
            if "data b" in bus.wires and bus.wires["data a"] != entry["wires"]["mosi"]:
                sent, back = back, sent
            got = [(b.value, b.sure) for b in sent] + [(b.value, b.sure) for b in back]
        for i, value in enumerate(want):
            if i >= len(got) or not got[i][1]:
                missing += 1
            elif got[i][0] == value:
                right += 1
            else:
                wrong += 1
    return right, missing, wrong


def run(case) -> dict:
    made = scenarios.make(case)
    begin = time.perf_counter()
    report = analyze(made.recording)
    spent = time.perf_counter() - begin
    truth = made.truth
    row = dict(name=case.name, flaw=case.flaw, noise=case.noise, seconds=spent, per_bit=truth["per_bit"], buses=len(truth["buses"]),
               setup=0, language=0, wires=0, speed=0, invented=0, baseline=0, direction=0, direction_wrong=0, spi=0,
               bytes=[0, 0, 0], events=0, right=defaultdict(int), wrong=defaultdict(int), chip_right=defaultdict(int), chip_wrong=defaultdict(int),
               chip_unknown=0, setup_wrong=defaultdict(int), mistakes=[])
    thumb = rule_of_thumb(made.recording)
    used = set()
    for entry in truth["buses"]:
        language, wires = entry["language"], entry["wires"]
        mine = next((b for b in report.buses if set(b.wires.values()) & set(wires.values()) and b.found.language == language), None)
        if mine is None:
            mine = next((b for b in report.buses if set(b.wires.values()) & set(wires.values())), None)
        if mine is not None:
            used.add(id(mine))
            right_language = mine.found.language == language
            right_wires = right_language and same_wires(language, wires, mine.found.wires)
            right_speed = right_language and abs(mine.found.speed / entry["speed"] - 1) < 0.05
            right_mode = entry.get("mode") == mine.found.mode if language == "spi" else True
            if language == "uart" and right_speed:
                right_mode = mine.found.serial.label == entry["format"]
            row["language"] += right_language
            row["wires"] += right_wires
            row["speed"] += right_speed
            whole = right_wires and right_speed and right_mode
            row["setup"] += whole
            if not whole:
                row["setup_wrong"][mine.found.level] += 1
                row["mistakes"].append(f"setup {mine.found.level}: {mine.found.language} {mine.wires} {mine.found.speed:.0f} {mine.found.mode} "
                                       f"{mine.found.serial.label if mine.found.serial else ''}, truth {language} {wires} {entry['speed']:.0f} {entry.get('mode')} {entry.get('format')}")
            if language == "spi":
                row["spi"] += 1
                if "data a" not in mine.wires:
                    ok = all(mine.wires.get(r) == w for r, w in wires.items())
                    row["direction"] += ok
                    row["direction_wrong"] += not ok
        if thumb:
            guess_language, guess_wires, guess_speed = thumb
            row["baseline"] += guess_language == language and same_wires(language, wires, guess_wires) and abs(guess_speed / entry["speed"] - 1) < 0.05
        for i, n in enumerate(judge_bytes(entry, mine if mine and mine.found.language == language else None)):
            row["bytes"][i] += n

        chip = None if "stranger" in entry["chip"] or entry["chip"] in ("twin 48", "small eeprom") else entry["chip"].split()[0]
        talkers = mine.talkers if mine else []
        for talker in talkers:
            if talker.chip is None or talker.level == "unknown":
                continue
            ok = talker.chip == chip
            row["chip_right" if ok else "chip_wrong"][talker.level] += 1
            if not ok:
                row["mistakes"].append(f"chip {talker.level}: {talker.name}, truth {entry['chip']} ({talker.why}; {talker.bits:.0f} bits)")
        row["chip_unknown"] += not any(t.chip for t in talkers)

        events = [e for e in entry["events"]]
        whole_events = [e for e in events if e["whole"]]
        row["events"] += len(whole_events)
        matched = set()
        for talker in talkers:
            for sentence in talker.sentences:
                for reading in sentence.readings:
                    if reading.quantity in ("lower limit", "upper limit", "speed"):
                        continue
                    hits = [i for i, e in enumerate(events) if e["quantity"] == reading.quantity and e["t0"] - 4 <= sentence.end and sentence.start <= e["t1"] + 4]
                    ok = [i for i in hits if close(reading.quantity, events[i]["value"], reading.value)]
                    if ok:
                        fresh = [i for i in ok if i not in matched and events[i]["whole"]]
                        if fresh:
                            matched.add(fresh[0])
                            row["right"][reading.level] += 1
                        continue
                    if hits and not events[hits[0]]["whole"] and reading.level == "guess":
                        continue
                    row["wrong"][reading.level] += 1
                    want = events[hits[0]]["value"] if hits else "nothing"
                    if reading.quantity != "screen":
                        row["mistakes"].append(f"{reading.level}: {reading.quantity} {reading.value}, truth {want}")
                    else:
                        row["mistakes"].append(f"{reading.level}: screen differs")
    for bus in report.buses:
        if id(bus) not in used:
            row["invented"] += 1
            row["mistakes"].append(f"invented {bus.found.language} on {bus.wires} ({bus.found.level})")
    return row


def add_up(rows: list[dict]) -> dict:
    total = dict(recordings=len(rows), buses=sum(r["buses"] for r in rows))
    for key in ("setup", "language", "wires", "speed", "invented", "baseline", "spi", "direction", "direction_wrong", "events", "chip_unknown"):
        total[key] = sum(r[key] for r in rows)
    total["bytes"] = [sum(r["bytes"][i] for r in rows) for i in range(3)]
    for key in ("right", "wrong", "chip_right", "chip_wrong", "setup_wrong"):
        total[key] = {level: sum(r[key].get(level, 0) for r in rows) for level in LEVELS}
    total["slowest"] = round(max(r["seconds"] for r in rows), 2)
    return total


def share(part: int, whole: int) -> str:
    return f"{part}/{whole} ({part / whole:.0%})" if whole else "-"


def table(groups: dict[str, dict]) -> str:
    lines = ["| Recordings | Setup right | Rule of thumb | Bytes right | Bytes wrong, no warning | Values: known or likely | Values: marked as guess | Values wrong: known / likely / guess | Chip name wrong: known / likely / guess |",
             "|---|---|---|---|---|---|---|---|---|"]
    for name, t in groups.items():
        whole = sum(t["bytes"])
        lines.append(f"| {name} ({t['recordings']}) | {share(t['setup'], t['buses'])} | {share(t['baseline'], t['buses'])} | {share(t['bytes'][0], whole)} | {t['bytes'][2]} | "
                     f"{share(t['right']['known'] + t['right']['likely'], t['events'])} | {t['right']['guess']} | "
                     f"{t['wrong']['known']} / {t['wrong']['likely']} / {t['wrong']['guess']} | {t['chip_wrong']['known']} / {t['chip_wrong']['likely']} / {t['chip_wrong']['guess']} |")
    return "\n".join(lines)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("sets", nargs="+", choices=list(scenarios.SETS))
    parser.add_argument("--only", default="", help="only recordings with this in their name")
    parser.add_argument("--out", type=Path, help="folder for the results")
    parser.add_argument("--mistakes", action="store_true", help="list every mistake")
    options = parser.parse_args()
    with Pool(2) as pool:
        for name in options.sets:
            cases = [c for c in scenarios.SETS[name]() if options.only in c.name]
            rows = pool.map(run, cases, chunksize=4)
            groups: dict[str, list] = defaultdict(list)
            for row in rows:
                groups[f"{row['noise']} V" if row["noise"] is not None else row["flaw"]].append(row)
            totals = {key: add_up(group) for key, group in groups.items()}
            totals["all"] = add_up(rows)
            text = f"## {name}\n\n{table(totals)}\n"
            print(text)
            if options.mistakes:
                for row in rows:
                    for mistake in row["mistakes"]:
                        print(f"{row['name']}: {mistake}")
            if options.out:
                options.out.mkdir(parents=True, exist_ok=True)
                (options.out / f"{name}.md").write_text(text, encoding="utf8", newline="\n")
                (options.out / f"{name}.json").write_text(json.dumps(dict(totals=totals, rows=[{k: v for k, v in r.items() if k != "seconds"} for r in rows]), indent=1, default=float) + "\n",
                                                          encoding="utf8", newline="\n")


if __name__ == "__main__":
    main()
