"""The parts of the firmware that need no board, compiled with gcc and run here.

This says nothing about a real ESP32. firmware/main/main.c is not covered.
"""

import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from sniff import demos
from sniff.analyze import analyze
from sniff.readers import read

FIRMWARE = Path(__file__).parents[1] / "firmware"
gcc = shutil.which("gcc")
pytestmark = pytest.mark.skipif(gcc is None, reason="gcc is not installed")


@pytest.fixture(scope="module")
def host(tmp_path_factory):
    out = tmp_path_factory.mktemp("firmware") / "host.exe"
    subprocess.run([gcc, "-std=c99", "-O2", "-Wall", "-Wextra", "-Werror", "-o", out, FIRMWARE / "test/host.c", FIRMWARE / "main/sniffrec.c"], check=True)

    def run(recording, step, samples, room=100_000, stall_every=0, stall_ticks=0, ticks_per_sample=1.0):
        wave = out.with_name("wave.txt")
        lines = [str(len(recording.channels))]
        for c in recording.channels:
            lines.append(f"{c.initial} {len(c.edges)} " + " ".join(map(str, np.rint(c.edges * ticks_per_sample).astype(int))))
        wave.write_text("\n".join(lines))
        done = subprocess.run([out, wave, *map(str, (step, samples, room, stall_every, stall_ticks))], capture_output=True, check=True)
        return read(done.stdout)

    return run


def test_from_pretend_pins_to_sentences(host):
    """A simulated sensor, recorded by the C loop at 8 million samples a second, read by the Python side."""
    original = demos.recording("weather")
    ticks = 240e6 / original.rate
    got = host(original, 30, int(original.total * ticks / 30), ticks_per_sample=ticks)
    assert got.rate == 8e6 and [c.name for c in got.channels][:2] == ["pin 3", "pin 4"]
    assert not got.notes
    for a, b in zip(original.channels, got.channels):
        assert a.initial == b.initial and len(a.edges) == len(b.edges)
        if len(a.edges):
            assert np.abs(a.edges / original.rate - b.edges / got.rate).max() < 2 / got.rate
    said = [s.text for _, _, s in analyze(got).sentences]
    assert said == [s.text for _, _, s in analyze(original).sentences]


def test_being_too_slow_is_noted_not_hidden(host):
    original = demos.recording("weather")
    ticks = 240e6 / original.rate
    got = host(original, 30, int(original.total * ticks / 30), stall_every=5000, stall_ticks=400, ticks_per_sample=ticks)
    assert "samples are missing" in got.notes[0]
    last = [(a.edges[-1] / original.rate, b.edges[-1] / got.rate) for a, b in zip(original.channels, got.channels) if len(a.edges) > 10]
    assert all(abs(a - b) < 3e-6 for a, b in last)  # the time line stays true behind the gaps


def test_a_full_memory_ends_the_recording_cleanly(host):
    original = demos.recording("weather")
    ticks = 240e6 / original.rate
    got = host(original, 30, 10**6, room=200, ticks_per_sample=ticks)
    assert not got.notes and got.total < 10**6
    assert 150 < sum(len(c.edges) for c in got.channels) < 420


def test_a_loop_that_can_never_keep_up_says_so(host):
    original = demos.recording("weather")
    got = host(original, 6, 100_000, ticks_per_sample=240e6 / original.rate)  # each turn takes 8 ticks or more
    assert "samples are missing" in got.notes[0]


def test_the_receiver_finds_the_recording_between_other_bytes():
    import importlib.util

    from sniff.writers import to_sniff
    spec = importlib.util.spec_from_file_location("receive", FIRMWARE / "receive.py")
    receive = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(receive)
    data = to_sniff(demos.recording("middle"))
    pieces = [b"boot noise SNIF", b"\xff\0" + data[:5], b"", data[5:300], data[300:] + b"tail"]
    now = [0.0]

    def read_port():
        now[0] += 0.1
        return pieces.pop(0) if pieces else b""

    got = receive.collect(read_port, clock=lambda: now[0])
    assert got == data + b"tail" and read(got).total == demos.recording("middle").total
    assert receive.collect(lambda: now.__setitem__(0, now[0] + 1) or b"", clock=lambda: now[0]) == b""
