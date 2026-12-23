"""Bytes from wires whose jobs are already known.

Every bit is read as the average over the middle of its time slot, not from a
single sample, so one flipped sample does not flip the bit. Whatever does not
add up is marked as damaged instead of being guessed.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .recording import Channel, Recording


@dataclass
class Byte:
    value: int
    start: int
    end: int
    ack: bool | None = None
    sure: bool = True


@dataclass
class Message:
    """One I2C part, one SPI transfer, or one run of UART characters."""

    start: int
    end: int
    data: list[Byte] = field(default_factory=list)  # I2C and UART bytes, or what the SPI controller sent
    back: list[Byte] | None = None  # what the SPI chip answered
    address: int | None = None
    read: bool | None = None
    answered: bool = True
    joined: bool = False  # follows the message before it without letting go of the bus
    damage: str = ""
    cut: bool = False  # the recording starts inside this message

    @property
    def values(self) -> bytes:
        return bytes(b.value for b in self.data)

    @property
    def back_values(self) -> bytes:
        return bytes(b.value for b in self.back or [])

    @property
    def clean(self) -> bool:
        return not self.damage and all(b.sure for b in self.data) and all(b.sure for b in self.back or [])


class Integral:
    """Average level of a wire between any two moments."""

    def __init__(self, channel: Channel, total: int):
        self.starts, lengths, self.levels = channel.runs(total)
        self.before = np.concatenate(([0.0], np.cumsum(lengths * self.levels)))[:-1]
        self.total = total

    def until(self, at: np.ndarray) -> np.ndarray:
        at = np.clip(at, 0, self.total)
        piece = np.clip(np.searchsorted(self.starts, at, side="right") - 1, 0, None)
        return self.before[piece] + (at - self.starts[piece]) * self.levels[piece]

    def mean(self, a: np.ndarray, b: np.ndarray) -> np.ndarray:
        a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
        middle = np.floor((a + b) / 2)
        narrow = b - a < 1
        a, b = np.where(narrow, middle, a), np.where(narrow, middle + 1, b)
        return (self.until(b) - self.until(a)) / (b - a)


def split_edges(channel: Channel) -> tuple[np.ndarray, np.ndarray]:
    """Rising and falling edges."""
    first_is_rise = channel.initial == 0
    a, b = channel.edges[::2], channel.edges[1::2]
    return (a, b) if first_is_rise else (b, a)


def shifted(channel: Channel, by: int) -> Channel:
    return channel if by == 0 else Channel(channel.name, channel.initial, channel.edges + by)


def pack(bits: np.ndarray) -> np.ndarray:
    return np.packbits(bits.astype(np.uint8).reshape(-1, 8), axis=1)[:, 0]


# ---------------------------------------------------------------- I2C

@dataclass
class I2CMarks:
    """STARTs and STOPs, and how many clock pulses lie between them."""

    at: np.ndarray
    is_start: np.ndarray
    rises: np.ndarray
    falls: np.ndarray
    pulses: np.ndarray  # rises between mark i and mark i + 1


def i2c_marks(scl: Channel, sda: Channel, total: int) -> I2CMarks:
    rises, falls = split_edges(scl)
    edges = sda.edges
    high_before = scl.level_at(edges - 1) if len(edges) else np.array([], dtype=int)
    high_after = scl.level_at(edges) if len(edges) else np.array([], dtype=int)
    marks = (high_before == 1) & (high_after == 1)
    at = edges[marks]
    falling = (sda.level_at(at) == 0) if len(at) else np.array([], dtype=bool)
    counts = np.searchsorted(rises, np.concatenate((at, [total + 1])), side="right")
    return I2CMarks(at, np.asarray(falling, dtype=bool), rises, falls, np.diff(counts))


def i2c_messages(scl: Channel, sda: Channel, sda_raw: Channel, total: int) -> list[Message]:
    m = i2c_marks(scl, sda, total)
    level = Integral(sda_raw, total)
    period = i2c_period(m)
    messages: list[Message] = []
    uneven = _uneven_share(m, period) > 0.05  # an uneven clock is normal on this bus, so it proves nothing
    i, count = 0, len(m.at)
    after_stop = True
    while i < count:
        if not m.is_start[i]:
            after_stop = True
            i += 1
            continue
        end, pulses, mended = i + 1, int(m.pulses[i]), False
        if pulses % 9 != 1 and end < count:
            # A spike can look like a START or STOP. See if ignoring it makes the count right.
            for skip in range(1, 4):
                if i + skip + 1 > count - 1:
                    break
                more = int(m.pulses[i:i + skip + 1].sum())
                close = m.at[i + skip] - m.at[i + skip - 1] < 12 * period
                if close and more % 9 == 1 and more > 1:
                    end, pulses, mended = i + skip + 1, more, True
                    break
        stop_at = int(m.at[end]) if end < count else total
        message = _i2c_part(m, level, int(m.at[i]), stop_at, pulses, period, uneven, end < count)
        if message is not None:
            message.joined = not after_stop
            if mended:
                for byte in message.data:
                    byte.sure = False
                message.damage = message.damage or "a spike looked like the end of the message"
            messages.append(message)
        after_stop = False
        i = end
    return messages


def i2c_period(m: I2CMarks) -> float:
    gaps = np.diff(m.rises)
    if len(gaps) == 0:
        return 1.0
    low = gaps[gaps <= np.median(gaps) * 1.5]
    return float(np.mean(low)) if len(low) else float(np.median(gaps))


def _uneven_share(m: I2CMarks, period: float) -> float:
    gaps = np.diff(m.rises)
    near = gaps[gaps < 6 * period]
    return float(np.mean((near > 1.4 * period) | (near < 0.6 * period))) if len(near) else 0.0


def _i2c_part(m: I2CMarks, level: Integral, start: int, stop: int, pulses: int, period: float, uneven: bool, ended: bool) -> Message | None:
    first = np.searchsorted(m.rises, start, side="right")
    whole = pulses // 9 if ended else (pulses if pulses else 0) // 9
    if whole == 0:
        return None
    rises = m.rises[first:first + whole * 9]
    fall_index = np.searchsorted(m.falls, rises, side="right")
    good = fall_index < len(m.falls)
    falls = np.where(good, m.falls[np.minimum(fall_index, len(m.falls) - 1)], rises + int(period / 2))
    width = np.minimum(falls - rises, period)
    share = level.mean(rises + width * 0.2, rises + width * 0.85)
    bits = (share > 0.5).reshape(whole, 9)
    weak = (np.abs(share - 0.5) < 0.2).reshape(whole, 9).any(axis=1)
    values = pack(bits[:, :8].reshape(-1))

    gaps = np.diff(rises).astype(float)
    inside = np.ones(len(gaps), dtype=bool)
    inside[8::9] = False  # after a byte the chip may hold the clock, that is allowed
    odd = (gaps < 0.6 * period) | (inside & (gaps > 1.4 * period) & (not uneven))
    broken_from = whole
    if odd.any():
        broken_from = int(np.flatnonzero(odd)[0] + 1) // 9
    damage = ""
    if pulses % 9 != 1 and ended:
        damage = "some clock pulses are missing"
    elif not ended:
        damage = "the recording ends in the middle of this message"
    elif broken_from < whole:
        damage = "the clock jumps, so samples may be missing"

    if pulses % 9 != 1 and ended and broken_from == whole:
        broken_from = 0  # something is missing, and no telling where
    parts = [Byte(int(values[k]), int(rises[k * 9] - period * 0.4), int(falls[k * 9 + 8]), not bits[k, 8], not weak[k] and k < broken_from)
             for k in range(whole)]
    head = parts[0]
    return Message(start, stop, parts[1:], address=head.value >> 1, read=bool(head.value & 1), answered=bool(head.ack),
                   damage=damage or ("" if head.sure else "the address is unclear"))


# ---------------------------------------------------------------- SPI

@dataclass
class SPIWindows:
    first: np.ndarray  # index of the first clock edge of each transfer
    last: np.ndarray  # one past its last clock edge
    start: np.ndarray
    end: np.ndarray
    partial: np.ndarray


def spi_windows(clk: Channel, cs: Channel | None, total: int) -> SPIWindows:
    edges = clk.edges
    if cs is not None:
        starts, lengths, levels = cs.runs(total)
        low = levels == 0
        begin, finish = starts[low], starts[low] + lengths[low]
        first, last = np.searchsorted(edges, begin), np.searchsorted(edges, finish)
        used = last > first
        partial = (begin == 0) | (finish >= total)
        return SPIWindows(first[used], last[used], begin[used], finish[used], partial[used])
    if len(edges) < 2:
        empty = np.array([], dtype=int)
        return SPIWindows(empty, empty, empty, empty, empty.astype(bool))
    gaps = np.diff(edges)
    breaks = np.flatnonzero(gaps > 12 * np.median(gaps)) + 1
    first, last = np.concatenate(([0], breaks)), np.concatenate((breaks, [len(edges)]))
    partial = np.zeros(len(first), dtype=bool)
    partial[0] = edges[0] < 6 * np.median(gaps)
    partial[-1] = edges[-1] > total - 6 * np.median(gaps)
    return SPIWindows(first, last, edges[first], edges[last - 1] + 1, partial)


def spi_messages(clk: Channel, cs: Channel | None, sent: Channel | None, answered: Channel | None, late: bool, total: int) -> list[Message]:
    windows = spi_windows(clk, cs, total)
    edges = clk.edges
    half = float(np.median(np.diff(edges))) if len(edges) > 1 else 1.0
    out = Integral(sent, total) if sent is not None else None
    back = Integral(answered, total) if answered is not None else None
    messages = []
    for a, b, start, end, partial in zip(windows.first, windows.last, windows.start, windows.end, windows.partial):
        count = (b - a) // 2
        damage = "the recording cuts this message off" if partial else ""
        if (b - a) % 16:
            damage = damage or "some clock pulses are missing"
        whole = count // 8
        if whole == 0:
            continue
        sampling = edges[a + late:a + late + whole * 16:2][:whole * 8]
        if len(sampling) < whole * 8:
            continue
        near = edges[a:a + whole * 16]
        gaps = np.diff(near)
        inner = np.ones(len(gaps), dtype=bool)
        inner[15::16] = False
        odd = (gaps < 0.4 * half) | (inner & (gaps > 2 * half))
        broken_from = int(np.flatnonzero(odd)[0]) // 16 if odd.any() else whole
        if odd.any():
            damage = damage or "the clock jumps, so samples may be missing"
        elif damage:
            broken_from = 0
        message = Message(int(start), int(end), damage=damage)
        message.data = _spi_bytes(out, sampling, half, whole, broken_from)
        message.back = _spi_bytes(back, sampling, half, whole, broken_from) if back is not None else None
        messages.append(message)
    return messages


def _spi_bytes(level: Integral | None, sampling: np.ndarray, half: float, whole: int, broken_from: int) -> list[Byte]:
    if level is None:
        return []
    share = level.mean(sampling - 0.35 * half, sampling + 0.5 * half)
    values = pack(share > 0.5)
    weak = (np.abs(share - 0.5) < 0.15).reshape(whole, 8).any(axis=1)
    return [Byte(int(values[k]), int(sampling[k * 8] - half), int(sampling[k * 8 + 7] + half), None, not weak[k] and k < broken_from)
            for k in range(whole)]


# ---------------------------------------------------------------- UART

@dataclass
class Serial:
    bit: float  # samples per bit
    bits: int = 8
    parity: str = "N"
    inverted: bool = False

    @property
    def length(self) -> int:
        return 2 + self.bits + (self.parity != "N")

    @property
    def label(self) -> str:
        return f"{self.bits}{self.parity}1"


def upright(channel: Channel, inverted: bool) -> Channel:
    return Channel(channel.name, 1 - channel.initial, channel.edges) if inverted else channel


def uart_starts(channel: Channel, length: float, total: int, limit: int = 1 << 30) -> np.ndarray:
    """The start bits: a falling edge while no character is running."""
    _, falls = split_edges(channel)
    starts, i = [], 0
    while i < len(falls) and len(starts) < limit:
        at = falls[i]
        starts.append(at)
        i = int(np.searchsorted(falls, at + length, side="left"))
    return np.array(starts, dtype=float)


def uart_bits(channel: Channel, raw: Channel, serial: Serial, total: int, limit: int = 1 << 30) -> tuple[np.ndarray, np.ndarray]:
    """One row per character with the average level of each bit slot."""
    starts = uart_starts(channel, (serial.length - 0.4) * serial.bit, total, limit)
    starts = starts[starts + serial.length * serial.bit <= total + serial.bit * 0.3]
    level = Integral(raw, total)
    slots = np.arange(serial.length)
    a = starts[:, None] + (slots + 0.25) * serial.bit
    b = starts[:, None] + (slots + 0.75) * serial.bit
    return starts, level.mean(a, b)


def _judge_characters(starts: np.ndarray, level: "Integral", edges: np.ndarray, serial: Serial) -> tuple[np.ndarray, np.ndarray]:
    """The bits of a character that begins at each of these moments, and whether it is a good one."""
    slots = np.arange(serial.length)
    rows = level.mean(starts[:, None] + (slots + 0.25) * serial.bit, starts[:, None] + (slots + 0.75) * serial.bit)
    bits = rows > 0.5
    fine = ~bits[:, 0] & bits[:, -1] & np.all(np.abs(rows - 0.5) > 0.15, axis=1)
    if serial.parity != "N":
        fine &= bits[:, 1:-1].sum(axis=1) % 2 == (0 if serial.parity == "E" else 1)
    # Edges belong between the bits, not inside them.
    first = np.searchsorted(edges, starts + 0.5 * serial.bit)
    last = np.searchsorted(edges, starts + (serial.length - 0.5) * serial.bit)
    deepest = int((last - first).max(initial=0))
    for k in range(min(deepest, 40)):
        at = first + k
        here = at < last
        steps = (edges[at[here]] - starts[here]) / serial.bit
        fine[here] &= np.abs(steps - np.round(steps)) < 0.36
    return rows, fine


def _aligned(channel: Channel, raw: Channel, serial: Serial, total: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Like uart_bits, but finds its place again after an error.

    Text without pauses can be read from a wrong falling edge and still look
    fine for a character or two. So wherever the place is in doubt, the next
    few falling edges are tried, and the one that reads longest without an
    error wins. What lies before it is marked as unsure.
    """
    _, falls = split_edges(channel)
    level = Integral(raw, total)
    frame, edges = serial.length * serial.bit, channel.edges

    # Every falling edge is judged as if a character began there. The walk below only picks among them.
    room = falls[falls + frame <= total + 0.3 * serial.bit]
    after = np.searchsorted(falls, room + frame - 0.4 * serial.bit).tolist()
    row_at, fine_at = np.empty((len(room), serial.length)), np.empty(len(room), dtype=bool)
    for a in range(0, len(room), 50_000):
        part = slice(a, a + 50_000)
        row_at[part], fine_at[part] = _judge_characters(room[part], level, edges, serial)
    fine_at = fine_at.tolist()

    def run_length(i: int, most: int = 10) -> int:
        good = 0
        while good < most and i < len(room):
            if not fine_at[i]:
                return good
            good += 1
            i = after[i]
        return most if i >= len(falls) else good

    starts, rows, sure = [], [], []
    i, lost = 0, bool(len(falls)) and falls[0] < frame
    while i < len(room):
        at = falls[i]
        rested = i == 0 or at - edges[max(np.searchsorted(edges, at) - 1, 0)] > 0.95 * frame
        if rested and i:
            lost = False
        if lost:
            until = int(np.searchsorted(falls, at + 2 * frame))
            options = [run_length(k) for k in range(i, max(until, i + 1))]
            i += int(np.argmax(options))
            if i >= len(room):
                break
            at, lost = falls[i], False
        row, fine = row_at[i], fine_at[i]
        if not fine and starts and not rested:
            # The place may have been lost long before this error. If another way to cut the text into
            # characters begins further back and reads past this point, that one is right.
            back = max(len(starts) - 16, 0)
            for k in range(int(np.searchsorted(falls, starts[back])), i):
                if falls[k] in starts[back:]:
                    continue
                length = run_length(k, 24)
                if falls[k] + (length - 2.5) * frame > at:
                    while starts and starts[-1] > falls[k] - 0.6 * frame:
                        starts.pop(), rows.pop(), sure.pop()
                    if starts:
                        sure[-1] = False
                    i = k
                    break
            else:
                k = i
            if k != i or falls[i] != at:
                continue
        starts.append(at), rows.append(row), sure.append(fine)
        if not fine:
            lost = True
            i += 1
        else:
            i = after[i]
    return np.array(starts, dtype=float), np.array(rows).reshape(-1, serial.length), np.array(sure, dtype=bool)


def uart_messages(channel: Channel, raw: Channel, serial: Serial, total: int) -> list[Message]:
    channel, raw = upright(channel, serial.inverted), upright(raw, serial.inverted)
    messages: list[Message] = []
    weights = 1 << np.arange(serial.bits)
    for start, row, sure in zip(*_aligned(channel, raw, serial, total)):
        end = int(start + serial.length * serial.bit)
        byte = Byte(int(((row > 0.5)[1:1 + serial.bits] * weights).sum()), int(start), end, None, bool(sure))
        last = messages[-1] if messages else None
        if last is None or start - last.end > 12 * serial.bit or last.data[-1].value == 0x0A and last.data[-1].sure:
            messages.append(Message(int(start), end, [byte]))
        else:
            last.data.append(byte)
            last.end = end
    for message in messages:
        if not all(b.sure for b in message.data):
            message.damage = "some characters are broken"
    if messages and messages[0].start < 1.5 * serial.length * serial.bit:
        messages[0].cut = True
    return messages
