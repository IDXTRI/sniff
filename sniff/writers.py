"""Writes recordings, for the demos, the tests and the comparison with sigrok."""

from __future__ import annotations

import io
import struct
import zipfile
import zlib

import numpy as np

from .readers import MAGIC
from .recording import Recording


def _changes(recording: Recording) -> tuple[np.ndarray, np.ndarray]:
    """Every moment something changed, and the levels of all wires from there on, as one number."""
    times = np.unique(np.concatenate([[0]] + [c.edges for c in recording.channels])).astype(np.int64)
    masks = np.zeros(len(times), dtype=np.int64)
    for i, channel in enumerate(recording.channels):
        masks |= channel.level_at(times).astype(np.int64) << i
    return times, masks


def _number(value: int) -> bytes:
    out = bytearray()
    while value > 127:
        out.append(value & 127 | 128)
        value >>= 7
    out.append(value)
    return bytes(out)


def to_sniff(recording: Recording) -> bytes:
    count = len(recording.channels)
    out = bytearray(MAGIC + struct.pack("<BBHI", 1, count, 0, round(recording.rate)) + b"\xff" * count)
    times, masks = _changes(recording)
    for length, mask in zip(np.diff(np.append(times, recording.total)).tolist(), masks.tolist()):
        out += _number(length) + mask.to_bytes(1 if count <= 8 else 2, "little")
    out += b"\0\0" + struct.pack("<Q", recording.total)
    return bytes(out + struct.pack("<I", zlib.crc32(out)))


def to_sigrok(recording: Recording) -> bytes:
    count = len(recording.channels)
    size = (count + 7) // 8
    times, masks = _changes(recording)
    samples = np.repeat(masks.astype(f"<u{size}"), np.diff(np.append(times, recording.total)))
    lines = ["[global]", "sigrok version=0.5.2", "", "[device 1]", "capturefile=logic-1", f"total probes={count}",
             f"samplerate={round(recording.rate)}", "total analog=0", f"unitsize={size}"]
    lines += [f"probe{i + 1}={c.name}" for i, c in enumerate(recording.channels)]
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("version", "2")
        archive.writestr("metadata", "\n".join(lines) + "\n")
        archive.writestr("logic-1-1", samples.tobytes())
    return packed.getvalue()


def to_vcd(recording: Recording) -> bytes:
    signs = [chr(33 + i) for i in range(len(recording.channels))]
    out = ["$timescale 1 ns $end", "$scope module sniff $end"]
    out += [f"$var wire 1 {s} {c.name.replace(' ', '_')} $end" for s, c in zip(signs, recording.channels)]
    out += ["$upscope $end", "$enddefinitions $end"]
    before = None
    for at, mask in zip(*(a.tolist() for a in _changes(recording))):
        out.append(f"#{round(at * 1e9 / recording.rate)}")
        out += [f"{mask >> i & 1}{s}" for i, s in enumerate(signs) if before is None or (mask ^ before) >> i & 1]
        before = mask
    out.append(f"#{round((recording.total - 1) * 1e9 / recording.rate)}")
    return ("\n".join(out) + "\n").encode()


def to_csv(recording: Recording) -> bytes:
    """A list of changes with times, as Saleae's Logic exports it."""
    out = [",".join(["Time [s]"] + [c.name for c in recording.channels])]
    times, masks = _changes(recording)
    for at, mask in zip(times.tolist() + [recording.total - 1], masks.tolist() + [int(masks[-1])]):
        out.append(",".join([f"{at / recording.rate:.9f}"] + [str(mask >> i & 1) for i in range(len(recording.channels))]))
    return ("\n".join(out) + "\n").encode()
