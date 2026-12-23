"""sniff read, sniff page, sniff demo."""

from __future__ import annotations

import argparse
import json
import sys
import textwrap
import webbrowser
from pathlib import Path

from . import demos, writers
from .analyze import analyze, as_dict
from .page import payload, single_file
from .readers import BadRecording, read

WORDS = {"known": "", "likely": "Likely: ", "guess": "A guess: ", "unknown": "Not understood: "}
FORMATS = {".sniff": writers.to_sniff, ".sr": writers.to_sigrok, ".vcd": writers.to_vcd, ".csv": writers.to_csv}


def _plain(text: str) -> str:
    """Names in a file must not be able to steer the terminal."""
    return "".join(ch if ch.isprintable() else "?" for ch in text)


def tell(data: dict) -> str:
    lines = []
    for number, bus in enumerate(data["buses"]):
        wires = ", ".join(f"{w['name']} is {w['short']}" for w in data["wires"] if w["bus"] == number)
        lines.append(f"{WORDS[bus['level']]}{bus['name']} at {bus['speed']}. {wires}.")
        lines += [f"  Note: {r}" for r in bus["remarks"]]
        for talker in bus["talkers"]:
            name = f"{talker['name']}, {talker['what']}" if talker["chip"] else "no chip file fits"
            lines.append(f"  {talker['label']}: {WORDS[talker['level']] if talker['chip'] else ''}{name}. {talker['why'][:1].upper() + talker['why'][1:].rstrip('.')}.")
            if talker["also"]:
                lines.append(f"    It could also be: {', '.join(talker['also'])}.")
    lines += [f"{w['name']}: {w['text'] or w['role']}" for w in data["wires"] if w["bus"] is None]
    if data["sentences"]:
        lines.append("")
    for s in data["sentences"]:
        at = f"{s['start'] / data['rate'] * 1000:10.3f} ms  "
        text = WORDS[s["level"]] + s["text"] + (f" ({s['raw']})" if s["raw"] and s["level"] == "unknown" and s["raw"].upper() not in s["text"] else "")
        lines += textwrap.wrap(_plain(at + text), 110, subsequent_indent=" " * 15, drop_whitespace=True, initial_indent="") if len(at + text) > 110 else [_plain(at + text)]
        if s["picture"]:
            rows = s["picture"]
            lines += ["               " + "".join(" ▀▄█"[(a == "1") + 2 * (b == "1")] for a, b in zip(rows[y], rows[y + 1])) for y in range(0, len(rows) - 1, 2)]
    return "\n".join(_plain(line) for line in lines + ([""] if data["remarks"] else []) + data["remarks"])


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf8", errors="replace")
    parser = argparse.ArgumentParser(prog="sniff", description="Turns the signals between chips into plain sentences.")
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("read", help="explain a recording in the terminal")
    one.add_argument("file", type=Path)
    one.add_argument("--rate", type=float, help="samples per second, if the file does not say")
    one.add_argument("--json", action="store_true", help="print everything as JSON")
    one.add_argument("--html", type=Path, metavar="FILE", help="also write the page as one file")
    two = commands.add_parser("page", help="open the page on this computer")
    two.add_argument("file", type=Path, nargs="?")
    two.add_argument("--rate", type=float)
    two.add_argument("--port", type=int, default=0)
    two.add_argument("--no-browser", action="store_true")
    three = commands.add_parser("demo", help="list the simulated recordings, or save one")
    three.add_argument("name", nargs="?", choices=[d.id for d in demos.DEMOS])
    three.add_argument("--out", type=Path, help="file to write: .sniff, .sr, .vcd or .csv; or .html with the name left out for all of them")
    options = parser.parse_args()

    try:
        if options.command == "demo":
            return _demo(options)
        if options.command == "page":
            return _page(options)
        report = analyze(read(options.file, options.rate))
        data = as_dict(report)
        print(json.dumps(data, ensure_ascii=False, indent=1) if options.json else tell(data))
        if options.html:
            options.html.write_text(single_file([payload(report, options.file.name)]), encoding="utf8", newline="\n")
        return 0
    except (BadRecording, OSError) as problem:
        print(f"sniff: {_plain(str(problem))}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


def _demo(options) -> int:
    if not options.name and not options.out:
        for demo in demos.DEMOS:
            print(f"{demo.id:10}{demo.title}. {demo.about}")
        return 0
    if options.out and options.out.suffix == ".html":
        chosen = [d for d in demos.DEMOS if options.name in (None, d.id)]
        pages = [payload(analyze(demos.recording(d.id)), d.title, d.about, simulated=True, id=d.id) for d in chosen]
        options.out.write_text(single_file(pages), encoding="utf8", newline="\n")
    elif options.name and options.out:
        if options.out.suffix not in FORMATS:
            print(f"sniff: choose a file that ends in {', '.join(FORMATS)} or .html", file=sys.stderr)
            return 1
        options.out.write_bytes(FORMATS[options.out.suffix](demos.recording(options.name)))
    elif options.name:
        print(tell(as_dict(analyze(demos.recording(options.name)))))
        return 0
    else:
        print("sniff: say which recording to save, or use a name that ends in .html for all of them", file=sys.stderr)
        return 1
    print(f"Wrote {options.out}")
    return 0


def _page(options) -> int:
    from .server import serve
    opened = b""
    if options.file:
        report = analyze(read(options.file, options.rate))
        opened = json.dumps(payload(report, options.file.name), allow_nan=False).encode()
    server = serve(options.port, opened)
    address = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"SNIFF is at {address} for this computer only. Press Ctrl+C to stop.", flush=True)
    if not options.no_browser:
        webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
