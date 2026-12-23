"""From wires to sentences, and above all: what SNIFF must not claim."""

import numpy as np
import pytest

from sniff import demos
from sniff.analyze import analyze, as_dict
from sniff.recording import Channel, Recording
from sniff.sim.scenarios import Case, make


def look(chip, flaw="clean", seed=1, noise=None):
    made = make(Case("x", tuple(chip.split("+")), flaw, seed, noise))
    return made, analyze(made.recording)


@pytest.mark.parametrize("chip", ["lm75", "sht3x", "bme280", "w25q", "adxl345 spi", "gps", "pms5003"])
@pytest.mark.parametrize("seed", [1, 2])
def test_the_setup_is_found(chip, seed):
    made, report = look(chip, seed=seed)
    truth = made.truth["buses"][0]
    assert len(report.buses) == 1
    bus = report.buses[0]
    assert bus.found.language == truth["language"]
    assert set(bus.wires.values()) == set(truth["wires"].values())
    assert bus.found.speed == pytest.approx(truth["speed"], rel=0.05)


def test_two_conversations_are_kept_apart():
    made, report = look("tmp102+at24c", "two buses", 6)
    found = {frozenset(b.wires.values()) for b in report.buses}
    assert found == {frozenset(b["wires"].values()) for b in made.truth["buses"]}


def test_an_unknown_chip_gets_no_name_and_no_values():
    for chip in ("stranger wide", "stranger 1d", "stranger 3c", "stranger uart"):
        for seed in range(3):
            _, report = look(chip, seed=seed)
            for bus in report.buses:
                assert all(t.chip is None for t in bus.talkers), chip
            assert all(not s.readings for _, _, s in report.sentences)


def test_a_double_gets_a_guess_at_most():
    """A made-up chip at an address that others use. It may be mistaken, but never with certainty."""
    for seed in range(6):
        _, report = look("twin 48", seed=seed)
        for bus in report.buses:
            for talker in bus.talkers:
                assert talker.level in ("guess", "unknown")
                assert talker.level == "unknown" or talker.also or "fits many chips" in talker.why
        assert all(s.level not in ("known", "likely") for _, _, s in report.sentences if s.readings)


def test_a_recording_that_is_too_slow_gives_no_values():
    for chip in ("bh1750", "lm75", "mcp3008"):
        for seed in range(6):
            _, report = look(chip, "hopeless rate", seed)
            assert all(not s.readings for _, _, s in report.sentences)


def test_quiet_wires_and_a_steady_beat_are_no_conversation():
    beat = np.arange(50, 20_000, 50)
    report = analyze(Recording(1e6, 20_000, [Channel("a", 1, np.empty(0, int)), Channel("b", 0, beat)]))
    assert not report.buses and report.survey.remarks
    assert {i["kind"] for i in report.survey.idle} == {"quiet", "beat"}


@pytest.mark.parametrize("seed", range(4))
def test_random_edges_are_no_conversation(seed):
    rng = np.random.default_rng(seed)
    wires = [Channel(str(i), 1, np.unique(rng.integers(1, 100_000, 4000))) for i in range(4)]
    report = analyze(Recording(1e6, 100_000, wires))
    assert all(b.found.level == "guess" for b in report.buses) and all(not s.readings for _, _, s in report.sentences)


def test_wires_that_wake_up_late_in_a_long_recording_are_still_found():
    first, second = make(Case("a", ("w25q",), "clean", 2)).recording, make(Case("b", ("lm75",), "clean", 1)).recording
    times = 45
    begin = first.total * times
    channels = [Channel("a" + c.name, c.initial, np.concatenate([c.edges + k * first.total for k in range(times)])) for c in first.channels]
    assert max(len(c.edges) for c in channels) > 30_000
    scale = 8
    channels += [Channel("b" + c.name, c.initial, c.edges * scale + begin) for c in second.channels]
    report = analyze(Recording(first.rate, begin + second.total * scale, channels))
    assert {b.found.language for b in report.buses} == {"spi", "i2c"}


def test_plain_data_has_no_surprises():
    data = as_dict(analyze(demos.recording("memory")))
    assert {w["short"] for w in data["wires"]} >= {"SCK", "CS", "MOSI", "MISO"}
    assert data["buses"][0]["talkers"][0]["name"] == "W25Q128"
