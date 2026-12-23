"""The simple alternative: what a person would try first, by looking at how busy each wire is."""

import numpy as np

from sniff.detect import standard_baud
from sniff.recording import Recording


def rule_of_thumb(recording: Recording) -> tuple[str, dict[str, int], float] | None:
    busy = sorted((i for i, c in enumerate(recording.channels) if len(c.edges) >= 4), key=lambda i: -len(recording.channels[i].edges))
    if not busy:
        return None
    shortest = float(np.median(np.sort(np.diff(recording.channels[busy[0]].edges))[:max(3, len(recording.channels[busy[0]].edges) // 4)]))
    if len(busy) == 1:
        speed = recording.rate / shortest
        return "uart", dict(tx=busy[0]), float(standard_baud(speed) or speed)
    half = float(np.median(np.diff(recording.channels[busy[0]].edges)))
    speed = recording.rate / (2 * half)
    if len(busy) == 2:
        return "i2c", dict(scl=busy[0], sda=busy[1]), speed
    return "spi", dict(clk=busy[0], cs=busy[-1], **{f"data {i}": w for i, w in enumerate(busy[1:-1])}), speed
