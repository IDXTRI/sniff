"""Which recordings are used for tuning, and which are kept aside for the test.

This file and bench/frozen.json were committed before the detector existed.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

import numpy as np

from ..recording import Recording
from . import chips
from .flaws import Flaws, TimeMap, record
from .wires import I2C, SPI, UART, Bus, Line

# name: (pretend chip, language, speeds it can run at, SPI modes)
CHIPS = {
    # used for tuning
    "lm75": (chips.lm75, "i2c", (100e3, 400e3)),
    "sht3x": (chips.sht3x, "i2c", (100e3, 400e3)),
    "mpu6050": (chips.mpu6050, "i2c", (100e3, 400e3)),
    "ds1307": (chips.ds1307, "i2c", (50e3, 100e3)),
    "ssd1306": (chips.ssd1306, "i2c", (400e3,)),
    "w25q": (chips.flash, "spi", (500e3, 1e6), (0, 3)),
    "max31855": (chips.max31855, "spi", (500e3, 1e6), (0,)),
    "text": (chips.talk, "uart", (9600, 115200)),
    # kept aside for the test
    "tmp102": (chips.tmp102, "i2c", (100e3, 400e3)),
    "mcp9808": (chips.mcp9808, "i2c", (100e3, 400e3)),
    "aht20": (chips.aht20, "i2c", (100e3, 400e3)),
    "bh1750": (chips.bh1750, "i2c", (100e3, 400e3)),
    "lis3dh": (chips.lis3dh_i2c, "i2c", (100e3, 400e3)),
    "bmp280": (chips.bmp280_i2c, "i2c", (100e3, 400e3)),
    "bme280": (chips.bme280_i2c, "i2c", (100e3, 400e3)),
    "ads1115": (chips.ads1115, "i2c", (100e3, 400e3)),
    "ina219": (chips.ina219, "i2c", (100e3, 400e3)),
    "at24c": (chips.eeprom, "i2c", (100e3, 400e3)),
    "lcd": (chips.lcd_backpack, "i2c", (100e3,)),
    "mcp3008": (chips.mcp3008, "spi", (250e3, 1e6), (0, 3)),
    "adxl345 spi": (chips.adxl345_spi, "spi", (1e6, 2e6), (3,)),
    "lis3dh spi": (chips.lis3dh_spi, "spi", (1e6, 4e6), (3,)),
    "bmp280 spi": (chips.bmp280_spi, "spi", (500e3, 2e6), (0, 3)),
    "gps": (chips.gps, "uart", (4800, 9600, 38400)),
    "pms5003": (chips.pms5003, "uart", (9600,)),
    # strangers
    "stranger wide": (chips.stranger_wide, "i2c", (100e3, 400e3)),
    "stranger 68": (chips.stranger_68, "i2c", (100e3, 400e3)),
    "stranger spi": (chips.stranger_spi, "spi", (1e6,), (0,)),
    "stranger 48": (chips.stranger_48, "i2c", (100e3, 400e3)),
    "twin 48": (chips.twin_48, "i2c", (100e3, 400e3)),
    "stranger 76": (chips.stranger_76, "i2c", (100e3, 400e3)),
    "stranger 3c": (chips.stranger_3c, "i2c", (100e3, 400e3)),
    "stranger 1d": (chips.stranger_1d, "i2c", (100e3, 400e3)),
    "small eeprom": (chips.small_eeprom, "i2c", (100e3, 400e3)),
    "stranger uart": (chips.stranger_uart, "uart", (57600, 115200)),
}

TUNING_CHIPS = ("lm75", "sht3x", "mpu6050", "ds1307", "ssd1306", "w25q", "max31855", "text")
TEST_CHIPS = ("tmp102", "mcp9808", "aht20", "bh1750", "lis3dh", "bmp280", "bme280", "ads1115", "ina219", "at24c", "lcd",
              "mcp3008", "adxl345 spi", "lis3dh spi", "bmp280 spi", "gps", "pms5003")
TUNING_STRANGERS = ("stranger wide", "stranger 68", "stranger spi")
TEST_STRANGERS = ("stranger 48", "twin 48", "stranger 76", "stranger 3c", "stranger 1d", "small eeprom", "stranger uart")

TUNING_FLAWS = ("clean", "noise", "jitter", "slow edges", "missing samples", "low rate", "starts in the middle")
EXTRA_FLAWS = ("crosstalk", "clock stretching", "late wire", "odd speed", "unusual serial format", "two buses", "everything a little")
TEST_FLAWS = TUNING_FLAWS + EXTRA_FLAWS
SWEEP_NOISE = (0.0, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 1.0)


@dataclass
class Case:
    name: str
    chips: tuple[str, ...]
    flaw: str
    seed: int
    noise: float | None = None


@dataclass
class Made:
    case: Case
    recording: Recording
    truth: dict


def _cases(prefix: str, chip_names, flaws, per_pair: int, seed: int) -> list[Case]:
    cases = []
    for flaw in flaws:
        for i, chip in enumerate(chip_names):
            for k in range(per_pair):
                if flaw == "unusual serial format" and CHIPS[chip][1] != "uart":
                    continue
                if flaw == "clock stretching" and CHIPS[chip][1] != "i2c":
                    continue
                pair = (chip, chip_names[(i + 3) % len(chip_names)]) if flaw == "two buses" else (chip,)
                cases.append(Case(f"{prefix}/{flaw}/{chip}/{k}", pair, flaw, seed + len(cases)))
    return cases


def tuning() -> list[Case]:
    return _cases("tuning", TUNING_CHIPS, TUNING_FLAWS, 3, 1000) + \
        _cases("tuning-strangers", TUNING_STRANGERS, ("clean", "noise"), 5, 5000)


def test() -> list[Case]:
    return _cases("test", TEST_CHIPS, TEST_FLAWS, 2, 90000)


def strangers() -> list[Case]:
    return _cases("strangers", TEST_STRANGERS, ("clean", "noise"), 5, 95000)


def too_slow() -> list[Case]:
    """Fewer than two samples per bit. Nobody can read these, so any claim is a wrong one."""
    return _cases("too-slow", TEST_CHIPS, ("hopeless rate",), 2, 97000)


def sweep() -> list[Case]:
    cases = []
    for level in SWEEP_NOISE:
        for i, chip in enumerate(TEST_CHIPS):
            for k in range(2):
                cases.append(Case(f"sweep/{level}/{chip}/{k}", (chip,), "sweep", 99000 + i * 10 + k, level))
    return cases


def fresh() -> list[Case]:
    """Made after the first run of the test set had shown some faults. Same kinds of recordings, new random numbers."""
    return _cases("fresh", TEST_CHIPS, TEST_FLAWS, 2, 200000) + _cases("fresh-strangers", TEST_STRANGERS, ("clean", "noise"), 3, 205000) + \
        _cases("fresh-too-slow", TEST_CHIPS, ("hopeless rate",), 2, 207000)


SETS = {"tuning": tuning, "fresh": fresh, "test": test, "strangers": strangers, "too-slow": too_slow, "sweep": sweep}


def _flaws(flaw: str, rng: np.random.Generator) -> Flaws:
    u = lambda a, b: float(rng.uniform(a, b))
    match flaw:
        case "noise":
            return Flaws(noise=u(0.2, 0.45))
        case "slow edges":
            return Flaws(noise=u(0.04, 0.12), slow_edges=u(0.12, 0.35))
        case "missing samples":
            return Flaws(dropped=int(rng.integers(1, 5)), dropped_length=200)
        case "starts in the middle":
            return Flaws(cut_front=u(0.1, 0.6))
        case "crosstalk":
            return Flaws(crosstalk=u(1.7, 2.6), slow_edges=0.03)
        case "late wire":
            return Flaws(skew=u(0.05, 0.2))
        case "everything a little":
            return Flaws(noise=u(0.1, 0.25), slow_edges=u(0.05, 0.15), crosstalk=u(0.5, 1.2), cut_front=u(0, 0.2))
    return Flaws()


def _bus(chip: str, flaw: str, rng: np.random.Generator) -> Bus:
    _, language, speeds, *modes = CHIPS[chip]
    speed = float(speeds[int(rng.integers(len(speeds)))])
    jitter = float(rng.uniform(0.08, 0.2)) if flaw == "jitter" else 0.05 if flaw == "everything a little" else 0.01
    if flaw == "odd speed":
        speed *= float(rng.uniform(0.63, 0.97))
    if language == "i2c":
        return I2C(rng, speed, jitter, stretch=0.4 if flaw == "clock stretching" else 0.0)
    if language == "spi":
        return SPI(rng, speed, int(modes[0][int(rng.integers(len(modes[0])))]), jitter,
                   has_mosi=chip != "max31855", has_miso=True)
    if flaw == "unusual serial format":
        if chip == "gps":  # letters fit in seven bits
            return UART(rng, speed, jitter, 7, "EO"[int(rng.integers(2))])
        return UART(rng, speed, jitter, 8, "EO"[int(rng.integers(2))])
    return UART(rng, speed, jitter)


def _extra_wires(rng: np.random.Generator, end: float, bit: float) -> list[Line]:
    """Wires that have nothing to do with the conversation."""
    lines = []
    for _ in range(int(rng.integers(0, 3))):
        kind = int(rng.integers(4))
        if kind < 2:
            lines.append(Line(kind))
        elif kind == 2:  # steady square wave
            line, period, now = Line(0), bit * float(rng.uniform(5, 60)), 0.0
            duty = float(rng.uniform(0.2, 0.8))
            while now < end and len(line.times) < 20000:
                line.set(now, 1)
                line.set(now + period * duty, 0)
                now += period
            lines.append(line)
        else:  # a button or an alarm wire
            line = Line(1)
            for at in np.sort(rng.uniform(0, end, int(rng.integers(1, 6)))):
                line.set(float(at), 1 - line.level)
            lines.append(line)
    return lines


def make(case: Case) -> Made:
    rng = np.random.default_rng(case.seed)
    buses = []
    for chip in case.chips:
        bus = _bus(chip, case.flaw, rng)
        bus.now = 20 * bus.bit
        CHIPS[chip][0](bus)
        bus.wait(20 * bus.bit)
        buses.append(bus)
    end = max(bus.now for bus in buses)
    fastest = min(bus.bit for bus in buses)

    per_bit = float(rng.uniform(10, 24))
    if case.flaw == "low rate":
        per_bit = float(rng.uniform(3, 5))
    if case.flaw == "hopeless rate":
        per_bit = float(rng.uniform(0.7, 1.6))
    # Two buses of very different speed would need a huge recording. Stay under 3 million samples.
    rate = float(round(min(per_bit / fastest, 3e6 / end)))

    flaws = _flaws(case.flaw, rng)
    if case.noise is not None:
        flaws.noise = case.noise

    owned: list[tuple[Line, float, str]] = []
    for number, bus in enumerate(buses):
        owned += [(line, bus.bit, f"{number}:{role}") for role, line in bus.lines.items()]
    if case.flaw != "two buses":
        owned += [(line, fastest, "-") for line in _extra_wires(rng, end, fastest)]
    order = rng.permutation(len(owned))
    owned = [owned[i] for i in order]

    recording, times = record([o[0] for o in owned], [o[1] for o in owned], end, rate, flaws, rng)
    return Made(case, recording, _truth(case, buses, owned, times, rate, flaws))


def _truth(case: Case, buses: list[Bus], owned, times: TimeMap, rate: float, flaws: Flaws) -> dict:
    result = []
    for number, (chip, bus) in enumerate(zip(case.chips, buses)):
        wires = {o[2].split(":")[1]: i for i, o in enumerate(owned) if o[2].startswith(f"{number}:")}

        def place(item: dict) -> dict:
            whole = times.whole(item["t0"], item["t1"])
            return {**item, "t0": times.sample(item["t0"]), "t1": times.sample(item["t1"]), "whole": whole}

        entry = dict(chip=chip, language=bus.language, wires=wires, speed=1 / bus.bit,
                     said=[place(s) for s in bus.said], events=[place(e) for e in bus.events])
        if isinstance(bus, SPI):
            entry["mode"] = bus.mode
        if isinstance(bus, UART):
            entry["format"] = f"{bus.bits}{bus.parity}1"
        result.append(entry)
    return dict(buses=result, rate=rate, flaws=flaws.as_dict(), per_bit=rate * min(b.bit for b in buses))


def fingerprint(recording: Recording) -> str:
    digest = hashlib.sha256(f"{recording.rate}:{recording.total}".encode())
    for channel in recording.channels:
        digest.update(bytes([channel.initial]))
        digest.update(channel.edges.astype("<i8").tobytes())
    return digest.hexdigest()
