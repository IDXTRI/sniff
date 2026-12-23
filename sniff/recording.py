"""One recording: the moments at which each wire changed, and nothing else.

Edges take far less room than samples. One second of a quiet wire at 24 MHz is
an empty list instead of 24 million values.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

MAX_CHANNELS = 16


@dataclass
class Channel:
    """``edges[i]`` is the first sample that has the new level."""

    name: str
    initial: int
    edges: np.ndarray

    def level_at(self, samples: np.ndarray | int) -> np.ndarray | int:
        count = np.searchsorted(self.edges, samples, side="right")
        return (self.initial + count) & 1

    def runs(self, total: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Start, length and level of every stretch without a change."""
        starts = np.concatenate(([0], self.edges))
        lengths = np.diff(np.concatenate((starts, [total])))
        levels = (self.initial + np.arange(len(starts))) & 1
        return starts, lengths, levels


@dataclass
class Recording:
    rate: float  # samples per second
    total: int  # samples
    channels: list[Channel]
    notes: list[str] = field(default_factory=list)

    @property
    def seconds(self) -> float:
        return self.total / self.rate

    @classmethod
    def from_samples(cls, rate: float, samples: np.ndarray, names: list[str] | None = None) -> "Recording":
        """``samples`` has one row per channel, holding 0 and 1."""
        samples = np.atleast_2d(np.asarray(samples, dtype=np.uint8))
        channels = []
        for i, row in enumerate(samples):
            edges = np.flatnonzero(np.diff(row)) + 1
            name = names[i] if names else f"wire {i + 1}"
            channels.append(Channel(name, int(row[0]) if len(row) else 1, edges.astype(np.int64)))
        return cls(rate, samples.shape[1], channels)

    def filtered(self, half: int) -> "Recording":
        """The same recording with every wire smoothed by a majority vote."""
        if half <= 0:
            return self
        return Recording(self.rate, self.total, [majority(c, half, self.total) for c in self.channels], self.notes)


def majority(channel: Channel, half: int, total: int) -> Channel:
    """Each sample becomes what most of its ``2 * half + 1`` neighbours say.

    Worked out on the edges alone. Between two breakpoints the number of high
    neighbours grows or shrinks by one per sample or stays the same, so each
    piece crosses the halfway line at most once.
    """
    edges = channel.edges
    if len(edges) == 0 or total < 2 * half + 1:
        return channel

    starts = np.concatenate(([0], edges))
    levels = (channel.initial + np.arange(len(starts))) & 1
    ends = np.concatenate((edges, [total]))
    high_before = np.concatenate(([0], np.cumsum((ends - starts) * levels)))
    last_level = int(levels[-1])

    def high_until(position: np.ndarray) -> np.ndarray:
        """High samples before ``position``. Past both ends the wire holds its level."""
        inside = np.clip(position, 0, total)
        piece = np.clip(np.searchsorted(starts, inside, side="right") - 1, 0, len(starts) - 1)
        value = high_before[piece] + (inside - starts[piece]) * levels[piece]
        value = value + np.where(position < 0, position * channel.initial, 0)
        return value + np.where(position > total, (position - total) * last_level, 0)

    points = np.unique(np.concatenate(([0], edges - half - 1, edges + half, edges - half, edges + half + 1)))
    points = points[(points >= 0) & (points < total)]
    count = high_until(points + half + 1) - high_until(points - half)
    is_high = count > half

    stops = np.concatenate((points[1:], [total]))
    last = stops - 1
    last_high = (high_until(last + half + 1) - high_until(last - half)) > half

    changes = []
    # Inside a piece the count is a straight line, so it can cross only once.
    crossing = np.flatnonzero(is_high != last_high)
    if len(crossing):
        rising = last_high[crossing]
        steps = np.where(rising, half + 1 - count[crossing], count[crossing] - half)
        changes.append(points[crossing] + steps)
    between = np.flatnonzero(last_high[:-1] != is_high[1:]) + 1
    changes.append(points[between])
    new_edges = np.sort(np.concatenate(changes)).astype(np.int64)
    return Channel(channel.name, int(is_high[0]), new_edges)
