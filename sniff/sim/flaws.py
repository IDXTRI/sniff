"""Turns perfect wires into the recording a cheap board would make.

Each wire becomes a voltage: it charges and discharges like a capacitor, picks
up noise and its neighbour's edges, and is then compared with a threshold at
each sample.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np

from ..recording import Recording
from .wires import Line

SUPPLY = 3.3
THRESHOLD = 1.65


@dataclass
class Flaws:
    noise: float = 0.02  # volts, standard deviation
    slow_edges: float = 0.02  # time constant as a share of one bit time
    crosstalk: float = 0.0  # volts that leak over from a neighbour's edge
    skew: float = 0.0  # one wire is seen later than the others, share of a bit
    dropped: int = 0  # number of places where samples went missing, unmarked
    dropped_length: int = 0
    cut_front: float = 0.0  # share of the recording that is missing at the start

    def as_dict(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v}


def voltage(line: Line, times: np.ndarray, rise: float, fall: float) -> np.ndarray:
    edges = np.array(line.times)
    count = len(edges)
    begin = np.empty(count + 1)
    target = np.empty(count + 1)
    tau = np.empty(count + 1)
    begin[0] = target[0] = line.initial * SUPPLY
    tau[0] = fall
    now = begin[0]
    for i in range(count):
        if i:
            now = target[i] + (now - target[i]) * np.exp(-(edges[i] - edges[i - 1]) / tau[i])
        begin[i + 1] = now
        target[i + 1] = line.levels[i] * SUPPLY
        tau[i + 1] = rise if line.levels[i] else fall
    piece = np.searchsorted(edges, times, side="right")
    since = times - np.concatenate(([0.0], edges))[piece]
    return target[piece] + (begin[piece] - target[piece]) * np.exp(-np.maximum(since, 0) / tau[piece])


def record(lines: list[Line], bits: list[float], end: float, rate: float, flaws: Flaws,
           rng: np.random.Generator) -> tuple[Recording, "TimeMap"]:
    """``bits`` holds the bit time of each line, which sets what "slow" means for it."""
    first = end * flaws.cut_front
    total = int((end - first) * rate)
    times = first + (np.arange(total) + rng.random()) / rate
    late = rng.integers(len(lines)) if flaws.skew else -1

    rows = []
    for i, line in enumerate(lines):
        rise = max(flaws.slow_edges * bits[i] * (1.0 if line.pull_up else 0.35), 1e-12)
        fall = max(rise * (0.25 if line.pull_up else 1.0), 1e-12)
        seen = times - flaws.skew * bits[i] if i == late else times
        volts = voltage(line, seen, rise, fall)
        if flaws.crosstalk and len(lines) > 1:
            other = lines[(i + 1) % len(lines)]
            if other.times:
                edges = np.array(other.times)
                signs = np.array(other.levels) * 2 - 1
                piece = np.searchsorted(edges, times, side="right") - 1
                near = piece >= 0
                since = times[near] - edges[piece[near]]
                volts[near] += flaws.crosstalk * signs[piece[near]] * np.exp(-since / (0.04 * bits[i]))
        volts += rng.normal(0, flaws.noise, total)
        rows.append((volts > THRESHOLD).astype(np.uint8))
    samples = np.array(rows, dtype=np.uint8)

    keep = np.ones(total, dtype=bool)
    for _ in range(flaws.dropped):
        at = int(rng.integers(total))
        keep[at:at + int(rng.integers(1, flaws.dropped_length + 1))] = False
    samples = samples[:, keep]
    return Recording.from_samples(rate, samples), TimeMap(first, rate, keep)


class TimeMap:
    """From true time to the sample number in the damaged recording."""

    def __init__(self, first: float, rate: float, keep: np.ndarray):
        self.first, self.rate = first, rate
        self.kept = np.concatenate(([0], np.cumsum(keep)))
        self.missing = np.flatnonzero(~keep)

    def sample(self, time: float) -> int:
        at = int(round((time - self.first) * self.rate))
        return int(self.kept[np.clip(at, 0, len(self.kept) - 1)])

    def whole(self, t0: float, t1: float) -> bool:
        """True if the recording contains every sample from t0 to t1."""
        a, b = (t0 - self.first) * self.rate, (t1 - self.first) * self.rate
        if a < 0 or b > len(self.kept) - 1:
            return False
        return not np.any((self.missing >= a - 1) & (self.missing <= b + 1))
