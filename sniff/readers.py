"""Recordings made by other tools: sigrok (.sr), VCD, CSV, and SNIFF's own files.

A file from somewhere else is treated as hostile. Every reader counts what it
takes in and stops at a limit: bytes, unpacked bytes, wires, edges and seconds.
Nothing in a file is ever run, and no name in a file is used as a path.
"""

from __future__ import annotations

import configparser
import io
import math
import re
import struct
import time
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .recording import MAX_CHANNELS, Channel, Recording

MAGIC = b"SNIFFREC"
MAX_RATE = 1_000_000_000  # finer times are rounded to a nanosecond
MAX_DECLARED = 64  # wires a file may declare; the busiest MAX_CHANNELS are kept
UNITS = {"hz": 1, "khz": 10**3, "mhz": 10**6, "ghz": 10**9}
SECONDS = {"s": 0, "ms": 3, "us": 6, "µs": 6, "μs": 6, "ns": 9, "ps": 12, "fs": 15}


class BadRecording(ValueError):
    """The file is broken, too big, or not a recording. The message is meant for people."""


@dataclass(frozen=True)
class Limits:
    file_bytes: int = 64 * 2**20
    unpacked_bytes: int = 512 * 2**20
    edges: int = 2_000_000
    samples: int = 10**13
    seconds: float = 30.0


class Budget:
    """What one file may still use up."""

    def __init__(self, limits: Limits):
        self.limits = limits
        self.end = time.monotonic() + limits.seconds
        self.edges = 0

    def tick(self) -> None:
        if time.monotonic() > self.end:
            raise BadRecording(f"Reading this file takes longer than {self.limits.seconds:g} seconds, so SNIFF stopped.")

    def add_edges(self, count: int) -> None:
        self.edges += count
        if self.edges > self.limits.edges:
            raise BadRecording(f"This recording has more than {self.limits.edges:,} changes. Please cut out a shorter piece.")


def read(source: str | Path | bytes, rate: float | None = None, limits: Limits = Limits()) -> Recording:
    """Any supported file. The content decides what it is, not its name."""
    if isinstance(source, bytes):
        if len(source) > limits.file_bytes:
            raise _too_big(limits)
        data = source
    else:
        with open(source, "rb") as file:
            data = file.read(limits.file_bytes + 1)
        if len(data) > limits.file_bytes:
            raise _too_big(limits)
    if not data:
        raise BadRecording("This file is empty.")
    if rate is not None and not (math.isfinite(rate) and 1 <= rate <= MAX_RATE):
        raise BadRecording("The sample rate must lie between 1 Hz and 1 GHz.")
    budget = Budget(limits)
    if data.startswith(MAGIC):
        return _read_own(data, budget)
    if data.startswith(b"PK"):
        return _read_sigrok(data, rate, budget)
    if b"\0" in data[:4096]:
        raise BadRecording("This is not a recording SNIFF knows. It reads sigrok (.sr), VCD, CSV and its own .sniff files.")
    head = data[:65536]
    if re.search(rb"\$(timescale|var|enddefinitions|scope)\b", head):
        return _read_vcd(data, budget)
    return _read_csv(data, rate, budget)


def _too_big(limits: Limits) -> BadRecording:
    return BadRecording(f"This file is larger than {limits.file_bytes // 2**20} MB. Please cut out a shorter piece.")


def _clean_name(name: str, number: int) -> str:
    name = "".join(ch for ch in name if ch.isprintable()).strip()[:24]
    return name or f"wire {number}"


def _finish(rate: float, total: int, channels: list[Channel], notes: list[str], budget: Budget) -> Recording:
    if total < 2:
        raise BadRecording("This recording is empty.")
    if total > budget.limits.samples:
        raise BadRecording("This recording is too long.")
    if not channels:
        raise BadRecording("No wire with plain 0 and 1 was found in this file.")
    if len(channels) > MAX_CHANNELS:
        busiest = sorted(range(len(channels)), key=lambda i: -len(channels[i].edges))[:MAX_CHANNELS]
        notes.append(f"The file has {len(channels)} wires. SNIFF looks at the {MAX_CHANNELS} busiest.")
        channels = [channels[i] for i in sorted(busiest)]
    return Recording(float(rate), int(total), channels, notes)


def _parse_rate(text: str) -> float | None:
    match = re.fullmatch(r"\s*(\d{1,12}(?:\.\d{1,12})?)\s*([kKmMgG]?[hH][zZ])?\s*", text)
    if not match:
        return None
    rate = float(match[1]) * UNITS[(match[2] or "hz").lower()]
    return rate if 1 <= rate <= 10**10 else None


class _Wires:
    """Collects changes of many wires on a time line of whole ticks."""

    def __init__(self, count: int, budget: Budget):
        self.level: list[int | None] = [None] * count
        self.first = [1] * count
        self.changes: list[list[int]] = [[] for _ in range(count)]
        self.budget = budget

    def set(self, wire: int, level: int, at: int) -> None:
        if self.level[wire] is None:
            self.first[wire] = level
        elif self.level[wire] != level:
            self.changes[wire].append(at)
            self.budget.add_edges(1)
        self.level[wire] = level

    def channels(self, names: list[str], scale=None) -> list[Channel]:
        made = []
        for i, name in enumerate(names):
            edges = np.array(self.changes[i], dtype=np.int64)
            if scale is not None:
                edges = scale(edges)
            made.append(Channel(_clean_name(name, i + 1), self.first[i], _odd_ones(edges)))
        return made


def _odd_ones(edges: np.ndarray) -> np.ndarray:
    """Two changes on the same sample cancel out, and three leave one."""
    if len(edges) < 2 or np.all(np.diff(edges) > 0):
        return edges
    unique, counts = np.unique(edges, return_counts=True)
    return unique[counts % 2 == 1]


def _on_a_grid(wires: _Wires, names: list[str], start: int, end: int, per_second: int, told: float | None,
               notes: list[str], budget: Budget) -> Recording:
    """From ticks of a file's own time unit to samples."""
    span = end - start
    if told and told < per_second:
        # The tool rounded its samples to the unit of the file. Undo that if everything fits.
        def snap(ticks):
            return np.rint((ticks - start) * (told / per_second)).astype(np.int64)
        off = max((np.abs(snap(e) / told * per_second - (e - start)).max() for e in map(np.array, wires.changes) if len(e)), default=0)
        if off <= 1.01:
            return _finish(told, int(snap(np.int64(end))) + 1, wires.channels(names, snap), notes, budget)
    step = 0
    for changes in wires.changes:
        if changes:
            step = math.gcd(step, int(np.gcd.reduce(np.array(changes, dtype=np.int64) - start)))
    step = math.gcd(step, span) or 1
    rate = per_second / step
    if rate > MAX_RATE:
        factor = MAX_RATE / per_second
        notes.append("Times finer than a nanosecond were rounded.")
        return _finish(MAX_RATE, round(span * factor) + 1,
                       wires.channels(names, lambda e: np.rint((e - start) * factor).astype(np.int64)), notes, budget)
    return _finish(rate, span // step + 1, wires.channels(names, lambda e: (e - start) // step), notes, budget)


# ---------------------------------------------------------------- SNIFF's own files

def _read_own(data: bytes, budget: Budget) -> Recording:
    """See docs/FORMAT.md."""
    if len(data) < 16:
        raise BadRecording("This file stops inside its header.")
    version, count, _flags, rate = struct.unpack_from("<BBHI", data, 8)
    if version != 1:
        raise BadRecording(f"This file uses version {version} of the format. SNIFF knows version 1.")
    if not 1 <= count <= MAX_CHANNELS or rate == 0 or rate > MAX_RATE:
        raise BadRecording("The header of this file makes no sense.")
    at = 16 + count
    if len(data) < at:
        raise BadRecording("This file stops inside its header.")
    names = [f"pin {pin}" if pin != 255 else f"wire {i + 1}" for i, pin in enumerate(data[16:at])]
    wide = 1 if count <= 8 else 2
    now, level, first = 0, None, 0
    changes: list[list[int]] = [[] for _ in range(count)]
    notes, lost, ended, turn = [], 0, False, 0

    def number(at: int) -> tuple[int, int]:
        value = shift = 0
        while True:
            if at >= len(data):
                raise EOFError
            byte = data[at]
            at += 1
            value |= (byte & 127) << shift
            if byte < 128:
                return value, at
            shift += 7
            if shift > 56:
                raise BadRecording("A number in this file is too large.")

    try:
        while True:
            turn += 1
            if turn % 4096 == 0:
                budget.tick()
            length, after = number(at)
            if length:
                if after + wide > len(data):
                    raise EOFError
                mask = data[after] if wide == 1 else data[after] | data[after + 1] << 8
                if mask >> count:
                    raise BadRecording("This file speaks of wires it does not have.")
                if level is None:
                    first = mask
                elif mask != level:
                    differs = mask ^ level
                    budget.add_edges(differs.bit_count())
                    for i in range(count):
                        if differs >> i & 1:
                            changes[i].append(now)
                level, now, at = mask, now + length, after + wide
            else:
                if after >= len(data):
                    raise EOFError
                kind, at = data[after], after + 1
                if kind == 1:
                    missing, at = number(at)
                    now, lost = now + missing, lost + 1
                elif kind == 0:
                    if at + 12 > len(data):
                        raise EOFError
                    total, check = struct.unpack_from("<QI", data, at)
                    if zlib.crc32(data[:at + 8]) != check:
                        raise BadRecording("The check number of this file is wrong, so it was damaged on the way.")
                    if total != now:
                        raise BadRecording("The length written in this file does not match its content.")
                    ended = True
                    break
                else:
                    raise BadRecording("This file contains a record SNIFF does not know.")
            if now > budget.limits.samples:
                raise BadRecording("This recording is too long.")
    except EOFError:
        pass
    if lost:
        notes.append(f"The recorder was too slow in {lost} place{'s' if lost > 1 else ''}, so samples are missing there.")
    if not ended:
        notes.append("The file stops early. Everything up to that point is shown.")
    channels = [Channel(names[i], first >> i & 1, np.array(changes[i], dtype=np.int64)) for i in range(count)]
    return _finish(rate, now, channels, notes, budget)


# ---------------------------------------------------------------- sigrok

def _open_zip(data: bytes) -> zipfile.ZipFile:
    # The list of contents is checked before Python's own reader builds an object for each entry.
    tail = data[-(65535 + 22):]
    at = tail.rfind(b"PK\5\6")
    if at < 0:
        raise BadRecording("This sigrok file is damaged: its list of contents is missing.")
    while at >= 0:
        if len(tail) - at >= 22 and struct.unpack_from("<I", tail, at + 12)[0] > 2**20:
            raise BadRecording("This archive lists far too many files.")
        if at >= 20 and tail[at - 20:at - 16] == b"PK\6\7":
            raise BadRecording("This kind of archive (ZIP64) is not supported.")
        at = tail.rfind(b"PK\5\6", 0, at)
    try:
        return zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, ValueError, OverflowError, struct.error, NotImplementedError) as problem:
        raise BadRecording("This sigrok file is damaged.") from problem


def _unpack(archive: zipfile.ZipFile, name: str, most: int, budget: Budget):
    """Pieces of one packed file. What really comes out is counted, not what the archive promises."""
    info = archive.getinfo(name)
    if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED) or info.flag_bits & 1:
        raise BadRecording("This archive is packed in a way SNIFF does not open.")
    try:
        with archive.open(info) as file:
            while piece := file.read(2**20):
                budget.tick()
                most -= len(piece)
                if most < 0:
                    raise BadRecording("Unpacked, this recording is too large. Please cut out a shorter piece.")
                yield piece
    except (zipfile.BadZipFile, zlib.error, EOFError, ValueError, OverflowError, NotImplementedError, OSError, struct.error) as problem:
        if isinstance(problem, BadRecording):
            raise
        raise BadRecording("This sigrok file is damaged.") from problem


def _read_sigrok(data: bytes, rate: float | None, budget: Budget) -> Recording:
    archive = _open_zip(data)
    names = set(archive.namelist())
    if "metadata" not in names or "version" not in names:
        raise BadRecording("This archive is not a sigrok recording.")
    version = b"".join(_unpack(archive, "version", 64, budget)).strip()
    if version not in (b"1", b"2"):
        raise BadRecording("SNIFF knows versions 1 and 2 of the sigrok format, and this is another one.")
    text = b"".join(_unpack(archive, "metadata", 2**17, budget)).decode("utf8", "replace")
    settings = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        settings.read_string(text)
        device = settings["device 1"]
    except (configparser.Error, KeyError) as problem:
        raise BadRecording("The description inside this sigrok file is damaged.") from problem

    def whole(key: str, most: int) -> int:
        value = device.get(key, "0").strip()
        if not re.fullmatch(r"\d{1,6}", value) or int(value) > most:
            raise BadRecording(f"This sigrok file has a strange value for “{key}”.")
        return int(value)

    size, probes = whole("unitsize", 32), whole("total probes", 256)
    if not size or not probes:
        raise BadRecording("This sigrok file holds no digital wires.")
    wires = [(i, device[f"probe{i + 1}"]) for i in range(min(probes, size * 8)) if f"probe{i + 1}" in device][:MAX_DECLARED]
    speed = _parse_rate(device.get("samplerate", "")) or rate
    if not speed:
        raise BadRecording("This file does not say how fast it was recorded. Please give the sample rate.")
    base = device.get("capturefile", "logic-1").strip()
    pieces = [base] if base in names else sorted((n for n in names if re.fullmatch(re.escape(base) + r"-\d{1,7}", n)),
                                                 key=lambda n: int(n.rsplit("-", 1)[1]))
    left = budget.limits.unpacked_bytes
    total, rest, last, first = 0, b"", None, None
    edges: list[list[np.ndarray]] = [[] for _ in wires]
    for name in pieces:
        for piece in _unpack(archive, name, left, budget):
            left -= len(piece)
            piece = rest + piece
            count = len(piece) // size
            rest = piece[count * size:]
            if not count:
                continue
            rows = np.frombuffer(piece, dtype=np.uint8, count=count * size).reshape(count, size)
            if last is None:
                first = last = rows[0].copy()
            rows_before = np.concatenate((last[None], rows[:-1]))
            differs = rows ^ rows_before
            moved = np.flatnonzero(differs.any(axis=1))
            for i, (bit, _) in enumerate(wires):
                found = moved[differs[moved, bit // 8] >> (bit % 8) & 1 == 1]
                if len(found):
                    budget.add_edges(len(found))
                    edges[i].append(found.astype(np.int64) + total)
            last = rows[-1].copy()
            total += count
    if first is None:
        raise BadRecording("This recording is empty.")
    channels = [Channel(_clean_name(name, i + 1), int(first[bit // 8] >> (bit % 8) & 1),
                        np.concatenate(edges[i]) if edges[i] else np.empty(0, dtype=np.int64)) for i, (bit, name) in enumerate(wires)]
    return _finish(speed, total, channels, [], budget)


# ---------------------------------------------------------------- VCD

def _read_vcd(data: bytes, budget: Budget) -> Recording:
    tokens = re.finditer(rb"\S+", data)
    ids: dict[bytes, int] = {}
    names: list[str] = []
    notes: list[str] = []
    per_second, told, skipped = None, None, 0

    def block() -> list[bytes]:
        parts = []
        for token in tokens:
            if token[0] == b"$end":
                return parts
            if len(parts) < 256:
                parts.append(token[0][:256])
        raise BadRecording("This VCD file stops inside its header.")

    for token in tokens:
        word = token[0]
        if word == b"$enddefinitions":
            block()
            break
        if word == b"$timescale":
            match = re.fullmatch(rb"(1|10|100)(s|ms|us|ns|ps|fs)", b"".join(block()))
            if not match:
                raise BadRecording("The time unit of this VCD file makes no sense.")
            per_second = 10 ** SECONDS[match[2].decode()] / int(match[1])
        elif word == b"$comment":
            match = re.search(rb"at ([\d.]+ ?[kMG]?Hz)", b" ".join(block()))
            told = _parse_rate(match[1].decode()) if match else told
        elif word == b"$var":
            parts = block()
            if len(parts) < 4:
                raise BadRecording("A wire in this VCD file has no name.")
            if parts[1] != b"1":
                skipped += 1
            elif parts[2] not in ids:
                if len(ids) >= MAX_DECLARED:
                    raise BadRecording(f"This VCD file has more than {MAX_DECLARED} wires.")
                ids[parts[2]] = len(ids)
                names.append(b" ".join(parts[3:]).decode("utf8", "replace"))
        elif word.startswith(b"$"):
            block()
        else:
            raise BadRecording("The header of this VCD file is damaged.")
    if per_second is None:
        raise BadRecording("This VCD file does not name its time unit.")
    if per_second < 1:
        raise BadRecording("The time unit of this VCD file is too coarse.")
    per_second = int(per_second)
    if skipped:
        notes.append(f"{skipped} signals that are wider than one wire were left out.")

    wires = _Wires(len(ids), budget)
    now, start = 0, None
    unsure = turn = 0
    levels = {48: 0, 49: 1}
    for token in tokens:
        turn += 1
        if turn % 8192 == 0:
            budget.tick()
        word = token[0]
        kind = word[0]
        if kind == 35:  # time
            if not re.fullmatch(rb"#\d{1,17}", word):
                raise BadRecording("A time in this VCD file makes no sense.")
            at = int(word[1:])
            if start is None:
                start = now = at
            if at < now:
                raise BadRecording("Time runs backwards in this VCD file.")
            now = at
        elif kind in levels:
            wire = ids.get(word[1:])
            if wire is not None:
                wires.set(wire, levels[kind], now)
        elif kind in b"xXzZ":
            unsure += 1  # nobody knows this level, so the last one stays
        elif kind in b"bBrR":
            name = next(tokens, None)
            wire = ids.get(name[0]) if name else None
            if wire is not None and word[1:] in (b"0", b"1"):
                wires.set(wire, int(word[1:]), now)
        elif word == b"$comment":
            for token in tokens:
                if token[0] == b"$end":
                    break
        elif kind != 36:
            raise BadRecording("This VCD file contains something SNIFF does not understand.")
    if start is None:
        raise BadRecording("This recording is empty.")
    if unsure:
        notes.append("Some levels are marked as unknown in the file. SNIFF kept the level from before.")
    return _on_a_grid(wires, names, start, now, per_second, told, notes, budget)


# ---------------------------------------------------------------- CSV

def _read_csv(data: bytes, rate: float | None, budget: Budget) -> Recording:
    """Rows of 0 and 1, with or without a column of times. Covers what sigrok and Saleae's Logic write."""
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    names, notes = None, []
    told = None
    mark, timed, scale = b",", False, 9
    rows = _lines(data)
    first = None
    for line in rows:
        if line[:1] in (b";", b"#"):
            match = re.match(rb"[;#]\s*Samplerate:\s*(.{1,40})$", line.strip(), re.I)
            told = _parse_rate(match[1].decode("ascii", "replace")) if match else told
            match = re.match(rb"[;#]\s*Channels[^:]*:\s*(.*)$", line.strip(), re.I)
            names = [n.strip().decode("utf8", "replace") for n in match[1][:4096].split(b",")] if match else names
            continue
        line = line.strip()
        if not line:
            continue
        if len(line) > 4096:
            raise BadRecording("This is not a recording SNIFF knows.")
        mark = max((b",", b";", b"\t"), key=line.count)
        cells = [c.strip().strip(b'"') for c in line.split(mark)]
        if len(cells) > MAX_DECLARED + 1:
            raise BadRecording(f"This CSV file has more than {MAX_DECLARED} columns.")
        if all(re.fullmatch(rb"[-+]?[\d.]+(?:[eE][-+]?\d+)?", c) for c in cells):
            first = line
            timed = timed or any(c not in (b"0", b"1") for c in cells[:1])
            break
        head = [c.decode("utf8", "replace") for c in cells]
        if head[0].lower().startswith("time"):
            timed = True
            unit = re.search(r"[\[(]\s*([a-zµμ]{1,2})\s*[\])]", head[0].lower())
            if unit and unit[1] in SECONDS:
                scale = 9 - SECONDS[unit[1]]
        if names is None or len(names) != len(head) - timed or not all(h.lower().startswith("logic") for h in head[timed:]):
            names = head[timed:]
    if first is None:
        raise BadRecording("No rows of 0 and 1 were found in this file. SNIFF reads sigrok (.sr), VCD, CSV and its own .sniff files.")
    width = len(first.split(mark)) - timed
    if width < 1:
        raise BadRecording("This CSV file has times but no wires.")
    if not timed and not (told or rate):
        raise BadRecording("This CSV file does not say how fast it was recorded. Please give the sample rate.")
    if not names or len(names) != width:
        names = [f"wire {i + 1}" for i in range(width)]
    if scale < 0:
        raise BadRecording("The time unit of this CSV file is too fine.")

    wires = _Wires(width, budget)
    dropped: set[int] = set()
    count, now, start, before, turn = 0, 0, None, None, 0
    unit = 10 ** scale

    def levels(text: bytes, at: int) -> None:
        cells = text.split(mark)
        if len(cells) != width:
            raise BadRecording(f"Row {turn:,} of this CSV file has a different number of columns.")
        for i, cell in enumerate(cells):
            cell = cell.strip()
            if cell in (b"0", b"1"):
                wires.set(i, cell == b"1", at)
            else:
                dropped.add(i)

    def whole_file():
        yield first
        yield from rows

    for line in whole_file():
        turn += 1
        if turn % 8192 == 0:
            budget.tick()
        line = line.strip()
        if not line or line[:1] in (b";", b"#"):
            continue
        if timed:
            stamp, _, line = line.partition(mark)
            try:
                value = float(stamp) if len(stamp) < 40 else math.nan
            except ValueError:
                value = math.nan
            if not abs(value * unit) < 9e15:
                raise BadRecording(f"The time in row {turn:,} of this CSV file makes no sense.")
            at = round(value * unit)
            if start is None:
                start = now = at
            if at < now:
                raise BadRecording("Time runs backwards in this CSV file.")
            now = at
        else:
            at = count
            count += 1
        if line != before:
            levels(line, at)
            before = line
    if dropped:
        notes.append(f"{len(dropped)} column{'s' if len(dropped) > 1 else ''} with values other than 0 and 1 were left out.")
    keep = [i for i in range(width) if i not in dropped]
    wires.changes, wires.first = [wires.changes[i] for i in keep], [wires.first[i] for i in keep]
    names = [names[i] for i in keep]
    if timed:
        return _on_a_grid(wires, names, start, now, 10**9, told or rate, notes, budget)
    return _finish(told or rate, count, wires.channels(names), notes, budget)


def _lines(data: bytes):
    at = 0
    while at < len(data):
        end = data.find(b"\n", at)
        if end < 0:
            end = len(data)
        yield data[at:end]
        at = end + 1
