"""Finds out which wire does what, without being told anything.

Every possible pairing of wires is tested against the rules of the three
languages, at several strengths of the noise filter. The best explanations
that do not need the same wire win.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import permutations

import numpy as np

from .decode import (Message, Serial, i2c_marks, i2c_messages, i2c_period, shifted, spi_messages, spi_windows, split_edges,
                     uart_bits, uart_messages, upright)
from .recording import Channel, Recording

FILTERS = (0, 1, 2, 3, 5, 8, 12, 18)
BAUDS = (300, 600, 1200, 2400, 4800, 9600, 14400, 19200, 28800, 31250, 38400, 57600, 74880, 115200, 230400, 250000, 460800,
         500000, 921600, 1000000)
MAX_EDGES = 30_000  # changes per wire that are used to find the setup
ENOUGH = 0.62  # share of the traffic that has to follow the rules


@dataclass
class Found:
    language: str
    wires: dict[str, int]
    score: float  # share of the traffic that follows the rules
    weight: float  # how much traffic that is
    half: int  # strength of the noise filter
    speed: float = 0.0
    mode: int | None = None
    serial: Serial | None = None
    shift: int = 0
    messages: list[Message] = field(default_factory=list)
    per_bit: float = 0.0
    level: str = "known"
    remarks: list[str] = field(default_factory=list)

    @property
    def rank(self) -> float:
        return self.weight * self.score ** 3


@dataclass
class Survey:
    found: list[Found]
    idle: list[dict]
    remarks: list[str]


def survey(recording: Recording) -> Survey:
    options: list[Found] = []
    remarks: list[str] = []
    active = [i for i, c in enumerate(recording.channels) if len(c.edges) > 3]
    steady = {i: wave for i in active if (wave := square_wave(recording, i))}
    chosen: list[Found] = []
    taken: set[int] = set()
    begin, waiting = 0, list(active)
    for _ in range(4):
        part, end = _stretch(recording, waiting, begin)
        for option in sorted(_all_options(part, waiting, steady), key=lambda o: -o.rank):
            if option.score >= ENOUGH and not taken & set(option.wires.values()):
                chosen.append(option)
                taken |= set(option.wires.values())
        # In a long recording, wires that were still quiet get their own look later on.
        waiting = [i for i in waiting if i not in taken and len(part.channels[i].edges) < 40 and recording.channels[i].edges[-1] >= end]
        if not waiting:
            break
        begin = max(end, min(int(e[np.searchsorted(e, end)]) for e in (recording.channels[i].edges for i in waiting)) - 1000)
    for found in chosen:
        _finish(found, recording)
    chosen = [f for f in chosen if f.messages]
    taken = {w for f in chosen for w in f.wires.values()}
    chosen.sort(key=lambda f: f.messages[0].start)
    idle = [_describe_idle(recording, i, steady.get(i)) for i in range(len(recording.channels)) if i not in taken]
    ignored = [i for i in active if i not in taken and i not in steady and len(recording.channels[i].edges) >= 12]
    # Looking too rarely at a fast wire makes a slow signal appear that does not exist.
    shadows = [f for f in chosen if f.per_bit < 4 and f.language == "uart" and ignored]
    chosen = [f for f in chosen if f not in shadows]
    for found in chosen:
        if found.per_bit < 4 and (found.language == "uart" or found.score < 0.9):
            found.level = "guess"
            found.remarks.append("The recording is so slow that this may be the shadow of a faster signal.")
    for found in shadows:
        idle.append(dict(wire=found.wires["tx"], kind="unknown", text="moves, but the recording is too slow to read it"))
    if not chosen and active:
        remarks += _why_nothing(recording, active, steady)
    return Survey(chosen, idle, remarks)


def _all_options(recording: Recording, wires: list[int], steady: dict) -> list[Found]:
    options: list[Found] = []
    seen: set[tuple] = set()
    for half in FILTERS:
        view = recording.filtered(half).channels
        mark = tuple(len(c.edges) for c in view)
        if mark in seen and half:
            continue
        seen.add(mark)
        lively = [i for i in wires if len(view[i].edges) > 3]
        options += _all_i2c(view, lively, recording.total, half)
        options += _all_spi(view, lively, recording.total, half)
        options += _all_uart(view, [i for i in lively if i not in steady], recording, half)
    return options


def _stretch(recording: Recording, wires: list[int], begin: int) -> tuple[Recording, int]:
    """The piece from ``begin`` on that is long enough to find the setup, and where it ends.

    All wires are cut at the same moment, or their edges would no longer belong together.
    """
    most = MAX_EDGES if len(wires) <= 6 else MAX_EDGES // 5
    end = recording.total
    for i in wires:
        edges = recording.channels[i].edges
        last = int(np.searchsorted(edges, begin)) + most
        if last < len(edges):
            end = min(end, int(edges[last]))
    if begin == 0 and end == recording.total:
        return recording, end
    channels = []
    for i, c in enumerate(recording.channels):
        a, b = np.searchsorted(c.edges, [begin + 1, end]) if i in wires else (0, 0)
        channels.append(Channel(c.name, int(c.level_at(begin)), c.edges[a:b] - begin))
    return Recording(recording.rate, end - begin, channels), end


# ---------------------------------------------------------------- I2C

def _all_i2c(view: list[Channel], wires: list[int], total: int, half: int) -> list[Found]:
    best = []
    for scl, sda in permutations(wires, 2):
        if len(view[scl].edges) < 40 or len(view[sda].edges) < 6:
            continue
        rises, _ = split_edges(view[scl])
        period = float(np.median(np.diff(rises)))
        options = []
        for share in (0.0, 0.1, 0.2, -0.1, -0.2):  # one wire may arrive a little late
            by = int(round(share * period))
            if share and by == 0:
                continue
            good, score = _i2c_score(view[scl], shifted(view[sda], by), total)
            options.append((score, -abs(share), good, by))
            if share == 0 and options[0][0] > 0.97:
                break
        score, _, good, by = max(options)
        if good >= 27:
            best.append(Found("i2c", dict(scl=scl, sda=sda), score, good * 2.0, half, shift=by))
    return best


def _i2c_score(scl: Channel, sda: Channel, total: int) -> tuple[int, float]:
    """Clock pulses in messages of the right length, and how well both rules of the bus are kept.

    Lost samples break the first rule (nine pulses per byte) for a whole
    message, but hardly touch the second one (the data wire rests while the
    clock is high). So both count.
    """
    m = i2c_marks(scl, sda, total)
    if len(m.at) < 2:
        return 0, 0.0
    pulses, start = m.pulses[:-1], m.is_start[:-1]
    fits = np.where(start, (pulses % 9 == 1) & (pulses >= 10), pulses == 0)
    good = int(pulses[fits & start].sum())
    everything = int(m.pulses[:-1].sum())
    # A chip has to say "yes, I am here" by pulling the ninth bit low.
    nodded = 0
    starts = m.at[:-1][fits & start]
    if len(starts):
        ninth = m.rises[np.minimum(np.searchsorted(m.rises, starts, side="right") + 8, len(m.rises) - 1)]
        nodded = float(np.mean(sda.level_at(ninth) == 0))
    if nodded < 0.5:
        good = 0
    counted = good / max(everything, 1)
    rested = 1 - len(m.at) / len(sda.edges)  # by chance this would be about one half
    return good, 0.5 * counted + 0.5 * float(np.clip((rested - 0.5) / 0.3, 0, 1)) if counted > 0.25 else 0.0


# ---------------------------------------------------------------- SPI

def _all_spi(view: list[Channel], wires: list[int], total: int, half: int) -> list[Found]:
    best = []
    for clk in wires:
        edges = view[clk].edges
        if len(edges) < 32:
            continue
        others = [i for i in range(len(view)) if i != clk]
        for cs in [None] + [i for i in others if 0 < len(view[i].edges) < len(edges) / 8]:
            windows = spi_windows(view[clk], view[cs] if cs is not None else None, total)
            if len(windows.first) == 0:
                continue
            counts = windows.last - windows.first
            whole = (counts % 16 == 0) & ~windows.partial
            judged = ~windows.partial
            covered, everything = int(counts[whole].sum()), int(counts[judged].sum())
            outside = len(edges) - int(counts.sum())
            if covered < 32:
                continue
            fit = covered / (everything + outside)
            if fit < 0.3:
                continue
            idle_level = int(np.round(np.mean(view[clk].level_at(edges[windows.first[judged]] - 1))))
            even_is_first = view[clk].initial == idle_level  # does an even edge leave the resting level?
            lines = {}
            for data in others:
                if data == cs or len(view[data].edges) < 4:
                    continue
                quality, on_even, used = _follows_clock(view[data], edges, windows)
                if used * _surprise(quality) >= 7:
                    lines[data] = (quality, on_even, used)
            if not lines:
                continue
            votes = sum((1 if on_even else -1) * used for _, on_even, used in lines.values())
            even = votes > 0
            against = any(v[1] != even for v in lines.values())
            lines = {w: v for w, v in lines.items() if v[1] == even}
            late = even == even_is_first
            keep = sorted(lines, key=lambda w: -lines[w][0] * min(lines[w][2], 40))[:2]
            evidence = sum(lines[w][2] for w in keep)
            quality = sum(lines[w][0] * lines[w][2] for w in keep) / evidence
            names = dict(clk=clk)
            if cs is not None:
                names["cs"] = cs
            for name, wire in zip(("data a", "data b"), sorted(keep)):
                names[name] = wire
            weight = min(covered / 2, evidence * 4) * (1.0 if cs is not None else 0.35) * 2
            if len(keep) == 2:
                weight *= 1.1  # of two readings that fit equally well, the one that explains more wires
            best.append(Found("spi", names, (0.5 * fit + 0.5 * quality) * (0.95 if against else 1), weight, half, mode=idle_level * 2 + late))
    return best


def _surprise(share: float) -> float:
    """Bits of evidence in each sighting, if chance alone would give one half."""
    if share >= 1:
        return 1.0
    if share <= 0.5:
        return 0.0
    return 1 + share * np.log2(share) + (1 - share) * np.log2(1 - share)


def _follows_clock(data: Channel, clock: np.ndarray, windows) -> tuple[float, bool, int]:
    """Does this wire always move on the same kind of clock edge? On the even ones, and how often was it seen?"""
    edges = data.edges
    right = np.searchsorted(clock, edges, side="right")
    inside = (right > 0) & (right < len(clock))
    edges, right = edges[inside], right[inside]
    if len(edges) == 0:
        return 0.0, False, 0
    window = np.searchsorted(windows.first, right - 1, side="right") - 1
    known = window >= 0
    edges, right, window = edges[known], right[known], window[known]
    within = right < windows.last[window]
    edges, right, window = edges[within], right[within], window[within]
    before, after = clock[right - 1], clock[right]
    typical = np.median(np.diff(clock))
    tight = after - before < 1.6 * typical  # between bytes the wire may move at any time
    edges, right, window, before, after = edges[tight], right[tight], window[tight], before[tight], after[tight]
    if len(edges) == 0:
        return 0.0, False, 0
    # Data follows its edge by a little and never comes much before it.
    nearest = np.where((after - edges) * 2.5 < edges - before, right, right - 1)
    # Edges alternate, so even and odd ones are the two directions. This also works if the first transfer is cut.
    share = float(np.mean(nearest % 2 == 0))
    return max(share, 1 - share), share > 0.5, len(edges)


# ---------------------------------------------------------------- UART

def _all_uart(view: list[Channel], wires: list[int], recording: Recording, half: int) -> list[Found]:
    best = []
    for wire in wires:
        _, lengths, levels = view[wire].runs(recording.total)
        resting = int(levels[np.argmax(lengths)])
        found = _uart_fit(upright(view[wire], resting == 0), recording)
        if found:
            score, weight, serial = found
            serial.inverted = resting == 0
            best.append(Found("uart", dict(tx=wire), score, weight, half, serial=serial))
    return best


def _uart_fit(channel: Channel, recording: Recording) -> tuple[float, float, Serial] | None:
    total = recording.total
    _, lengths, _ = channel.runs(total)
    inner = np.sort(lengths[1:-1])
    if len(inner) < 8:
        return None
    guesses = [recording.rate / baud for baud in BAUDS]
    shortest = float(np.median(inner[inner <= 1.4 * inner[len(inner) // 20]]))
    guesses += [shortest, shortest / 2]
    best = None
    for guess in guesses:
        if guess < 1.8 or guess > total / 12 or guess > shortest * 1.35 or guess < shortest / 4:
            continue
        for serial in (Serial(guess), Serial(guess, 8, "E")):
            fit = _uart_judge(channel, serial, total)
            if fit is None:
                continue
            score, weight, refined = fit
            key = score * min(1.0, (refined.bit / shortest) ** 0.5)
            if best is None or key > best[0] + 0.01:
                best = (key, score, weight, refined)
    return best[1:] if best else None


def _uart_judge(channel: Channel, serial: Serial, total: int) -> tuple[float, float, Serial] | None:
    for _ in range(2):  # sharpen the speed with the edges themselves
        length = serial.length * serial.bit
        starts, share = uart_bits(channel, channel, serial, total, 300)
        if len(starts) < 4:
            return None
        home = np.searchsorted(starts, channel.edges, side="right") - 1
        ok = home >= 0
        offset = channel.edges[ok] - starts[home[ok]]
        inside = (offset > 0) & (offset < length - 0.5 * serial.bit)
        offset = offset[inside]
        if len(offset) < 6:
            return None
        steps = np.round(offset / serial.bit)
        usable = steps > 0
        if usable.sum() < 6:
            return None
        better = float((offset[usable] * steps[usable]).sum() / (steps[usable] ** 2).sum())
        if abs(better / serial.bit - 1) > 0.08:
            return None
        serial = Serial(better, serial.bits, serial.parity)
    miss = float(np.sqrt(np.mean((offset / serial.bit - np.round(offset / serial.bit)) ** 2)))
    bits = share > 0.5
    stopped = float(np.mean(bits[:, -1] & ~bits[:, 0]))
    if serial.parity != "N":
        even = bits[:, 1:-1].sum(axis=1) % 2 == 0
        serial.parity = "E" if even.mean() > 0.5 else "O"
        stopped *= max(even.mean(), 1 - even.mean()) ** 2
    elif len(bits) >= 12:
        # Seven bits and a check bit take the same room as eight bits.
        even = bits[:, 1:-1].sum(axis=1) % 2 == 0
        if max(even.mean(), 1 - even.mean()) > 0.99 and len(np.unique(bits[:, 1:-1], axis=0)) > 4:
            serial = Serial(serial.bit, 7, "E" if even.mean() > 0.5 else "O")
    score = stopped * float(np.clip(1.25 - miss / 0.2, 0, 1))
    if len(np.unique(bits, axis=0)) < 3:
        score *= 0.3
    # A clock wire read as text gives an endless row of "U". Real text has longer stretches too.
    runs = np.diff(channel.edges[:3000])
    if np.mean(np.abs(runs / np.median(runs) - 1) < 0.35) > 0.85:
        score *= 0.3
    return score, float(len(offset)), serial


# ---------------------------------------------------------------- the rest

def _finish(found: Found, recording: Recording) -> None:
    clean = recording.filtered(found.half).channels
    raw = recording.channels
    total = recording.total
    if found.language == "i2c":
        scl, sda = found.wires["scl"], found.wires["sda"]
        found.messages = i2c_messages(clean[scl], shifted(clean[sda], found.shift), shifted(raw[sda], found.shift), total)
        found.speed = recording.rate / i2c_period(i2c_marks(clean[scl], clean[sda], total))
        if found.shift:
            found.remarks.append("The two wires fit better when one is moved a little in time, so SNIFF did that. One of them may arrive late.")
    elif found.language == "spi":
        clk, cs = clean[found.wires["clk"]], found.wires.get("cs")
        gaps = np.diff(clk.edges)
        found.speed = recording.rate / (2 * float(np.mean(gaps[gaps < 1.6 * np.median(gaps)])))
        found.messages = spi_messages(clk, clean[cs] if cs is not None else None, raw[found.wires["data a"]],
                                      raw[found.wires["data b"]] if "data b" in found.wires else None, bool(found.mode & 1), total)
    else:
        tx = found.wires["tx"]
        found.messages = uart_messages(clean[tx], raw[tx], found.serial, total)
        found.speed = recording.rate / found.serial.bit
    per_bit = recording.rate / found.speed
    if per_bit < 4:
        found.remarks.append(f"Only {per_bit:.1f} samples per bit. Record at least {_nice(found.speed * 8)} to be sure.")
    found.per_bit = per_bit
    found.level = "known" if found.score > 0.9 and found.weight >= 60 else "likely" if found.score > 0.75 else "guess"


def standard_baud(speed: float) -> int | None:
    near = min(BAUDS, key=lambda b: abs(b / speed - 1))
    return near if abs(near / speed - 1) < 0.03 else None


def _nice(rate: float) -> str:
    return f"{rate / 1e6:.3g} million samples a second" if rate >= 1e6 else f"{rate / 1e3:.3g} thousand samples a second"


def square_wave(recording: Recording, wire: int) -> dict | None:
    """A steady beat, as used for dimming lamps or driving motors, carries no bytes."""
    rises, falls = split_edges(recording.filtered(1).channels[wire])
    if len(rises) < 8:
        return None
    period = np.diff(rises)
    middle = float(np.median(period))
    if middle < 3 or np.mean(np.abs(period - middle) <= max(0.08 * middle, 1.5)) < 0.9:
        return None
    if period.max() > 3 * middle:
        return None  # the beat stops and starts, so it may be a clock
    after = np.searchsorted(falls, rises[:-1], side="right")
    after = after[after < len(falls)]
    duty = float(np.median((falls[after] - rises[:len(after)]) / middle))
    return dict(hz=recording.rate / middle, duty=duty)


def _describe_idle(recording: Recording, wire: int, wave: dict | None) -> dict:
    channel = recording.channels[wire]
    if wave:
        text = f"a steady beat, {wave['hz']:,.0f} times a second, high {wave['duty']:.0%} of the time. No message in it."
        return dict(wire=wire, kind="beat", text=text)
    if len(channel.edges) == 0:
        return dict(wire=wire, kind="quiet", text=f"never moves, always {'high' if channel.initial else 'low'}")
    if len(channel.edges) < 12:
        return dict(wire=wire, kind="rare", text=f"rarely moves (changes: {len(channel.edges)}). Perhaps a button or an alarm wire.")
    return dict(wire=wire, kind="unknown", text="busy, but SNIFF does not know what it says")


def _why_nothing(recording: Recording, active: list[int], steady: dict) -> list[str]:
    busy = [i for i in active if i not in steady and len(recording.channels[i].edges) >= 12]
    if not busy:
        return ["No conversation here: the wires are quiet, or carry only a steady beat."]
    shortest = min(float(np.median(np.diff(recording.channels[i].edges))) for i in busy)
    if shortest < 3:
        return ["The wires change almost as fast as the recorder looks at them. The recording may be too slow, or too noisy. "
                f"Try at least {_nice(recording.rate * 8)}."]
    return ["The wires are busy, but follow none of the rules of I2C, SPI or UART."]
