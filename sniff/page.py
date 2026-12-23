"""The data behind the page, and the page as one single file."""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

import numpy as np

from .analyze import Report, as_dict

WEB = Path(__file__).parent / "web"
MOST_BYTES = 64  # shown under the pulses of one sentence
MOST_EDGES = 300_000  # drawn on the page


def payload(report: Report, title: str, about: str = "", simulated: bool = False, id: str = "") -> dict:
    """Everything the page draws. Names from a file go in as plain data and are only ever shown as text."""
    data = as_dict(report)
    recording = report.recording
    limit = recording.total
    if sum(len(c.edges) for c in recording.channels) > MOST_EDGES:
        limit = int(np.sort(np.concatenate([c.edges for c in recording.channels]))[MOST_EDGES])
        data["remarks"] = data["remarks"] + ["This recording is very long. The page shows its first part, the command line shows all of it."]
        data["sentences"] = [s for s in data["sentences"] if s["end"] < limit]
        data["total"] = limit
    data |= dict(id=id, title=title, about=about, simulated=simulated)
    for wire, channel in zip(data["wires"], recording.channels):
        edges = channel.edges[channel.edges < limit]
        wire["initial"] = int(channel.initial)
        wire["steps"] = np.diff(edges, prepend=0).tolist()  # distances are shorter to write than positions

    for sentence in data["sentences"]:
        bus = report.buses[sentence["bus"]]
        address = data["buses"][sentence["bus"]]["talkers"][sentence["talker"]]["address"]
        cells = []
        for message in bus.found.messages:
            if message.end < sentence["start"] or message.start > sentence["end"] or address is not None and message.address != address:
                continue
            if message.address is not None:
                until = message.data[0].start if message.data else message.end
                cells.append([int(message.start), int(until), message.address, 1, 0, "read from" if message.read else "write to"])
            for side, part in enumerate((message.data, message.back or [])):
                cells += [[int(b.start), int(b.end), b.value, int(b.sure), side] for b in part
                          if b.end >= sentence["start"] - 2 and b.start <= sentence["end"] + 2]
            if len(cells) >= MOST_BYTES:
                break
        sentence["cells"] = cells[:MOST_BYTES]
        sentence["bits"] = bus.found.per_bit
    return data


def script_json(data) -> str:
    """JSON that cannot break out of the script element it sits in."""
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return text.replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def single_file(recordings: list[dict]) -> str:
    """One HTML file with everything inside. It loads nothing and works without a server."""
    page = (WEB / "index.html").read_text("utf8")
    style = (WEB / "style.css").read_text("utf8")
    for font in (WEB / "fonts").glob("*.woff2"):
        style = style.replace(f"url(fonts/{font.name})", "url(data:font/woff2;base64," + base64.b64encode(font.read_bytes()).decode() + ")")
    code = (WEB / "app.js").read_text("utf8")

    def allow(text: str) -> str:
        return "'sha256-" + base64.b64encode(hashlib.sha256(text.encode()).digest()).decode() + "'"

    policy = f"default-src 'none'; script-src {allow(code)}; style-src {allow(style)}; font-src data:; img-src data:; base-uri 'none'; form-action 'none'"
    head = f'<meta http-equiv="Content-Security-Policy" content="{policy}">\n<style>{style}</style>'
    page = page.replace('<link rel="stylesheet" href="style.css">', head)
    body = f'<script type="application/json" id="recordings">{script_json(recordings)}</script>\n<script>{code}</script>'
    return page.replace('<script src="app.js"></script>', body)
