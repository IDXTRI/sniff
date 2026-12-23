"""Perfect wires, and the three languages spoken on them.

Times are in seconds. Every bus keeps a list of what was really said, so that
SNIFF's answers can be checked later.
"""

from __future__ import annotations

import numpy as np


class Line:
    def __init__(self, level: int = 1, pull_up: bool = False):
        self.initial = level
        self.level = level
        self.pull_up = pull_up  # an open-drain wire rises slowly and falls fast
        self.times: list[float] = []
        self.levels: list[int] = []

    def set(self, time: float, level: int) -> None:
        if level == self.level:
            return
        if self.times and time < self.times[-1]:
            time = self.times[-1]
        self.times.append(time)
        self.levels.append(level)
        self.level = level


class Bus:
    def __init__(self, rng: np.random.Generator, jitter: float = 0.0):
        self.rng = rng
        self.jitter = jitter  # share of one bit time
        self.now = 0.0
        self.said: list[dict] = []
        self.events: list[dict] = []

    def wait(self, seconds: float) -> None:
        self.now += seconds

    def event(self, quantity: str, value, unit: str = "", chip: str = "", span: tuple[float, float] | None = None) -> None:
        """Something a person would want to know, with the time it took."""
        span = span or (self.said[-1]["t0"], self.said[-1]["t1"])
        self.events.append(dict(quantity=quantity, value=value, unit=unit, chip=chip, t0=span[0], t1=span[1]))

    def shake(self, bit: float) -> float:
        if not self.jitter:
            return 0.0
        return float(np.clip(self.rng.normal(0, self.jitter), -0.35, 0.35)) * bit


class I2C(Bus):
    language = "i2c"

    def __init__(self, rng, hz: float, jitter: float = 0.0, stretch: float = 0.0):
        super().__init__(rng, jitter)
        self.hz = hz
        self.bit = 1 / hz
        self.stretch = stretch  # chance that the chip holds the clock after a byte
        self.lines = {"scl": Line(1, True), "sda": Line(1, True)}

    def _clock_bit(self, level: int) -> None:
        scl, sda, bit = self.lines["scl"], self.lines["sda"], self.bit
        start = self.now
        sda.set(start + 0.12 * bit + abs(self.shake(bit)) * 0.3, level)
        scl.set(start + 0.5 * bit + self.shake(bit) * 0.4, 1)
        scl.set(start + bit + self.shake(bit) * 0.4, 0)
        self.now = start + bit

    def _byte(self, value: int, ack: bool) -> None:
        for i in range(7, -1, -1):
            self._clock_bit(value >> i & 1)
        self._clock_bit(0 if ack else 1)
        if self.stretch and self.rng.random() < self.stretch:
            self.now += float(self.rng.uniform(1, 12)) * self.bit

    def _start(self) -> None:
        scl, sda, bit = self.lines["scl"], self.lines["sda"], self.bit
        if scl.level == 0:  # repeated START
            sda.set(self.now + 0.12 * bit, 1)
            scl.set(self.now + 0.5 * bit, 1)
            self.now += bit
        sda.set(self.now, 0)
        scl.set(self.now + 0.6 * bit, 0)
        self.now += 0.6 * bit

    def _stop(self) -> None:
        scl, sda, bit = self.lines["scl"], self.lines["sda"], self.bit
        sda.set(self.now + 0.12 * bit, 0)
        scl.set(self.now + 0.5 * bit, 1)
        sda.set(self.now + 1.1 * bit, 1)
        self.now += 2.6 * bit

    def _part(self, address: int, read: bool, data: bytes, present: bool = True) -> None:
        begin = self.now
        self._start()
        self._byte(address << 1 | read, present)
        if present:
            for i, value in enumerate(data):
                self._byte(value, not (read and i == len(data) - 1))
        self.said.append(dict(t0=begin, t1=self.now, address=address, read=read,
                              data=list(data) if present else [], answered=present))

    def write(self, address: int, data: bytes, present: bool = True) -> None:
        self._part(address, False, data, present)
        self._stop()

    def read(self, address: int, data: bytes) -> None:
        self._part(address, True, data)
        self._stop()

    def ask(self, address: int, sent: bytes, data: bytes) -> None:
        """Write, then read without letting go of the bus. Times cover both halves."""
        self._part(address, False, sent)
        self._part(address, True, data)
        self._stop()


class SPI(Bus):
    language = "spi"

    def __init__(self, rng, hz: float, mode: int = 0, jitter: float = 0.0, has_mosi: bool = True, has_miso: bool = True):
        super().__init__(rng, jitter)
        self.hz, self.bit, self.mode = hz, 1 / hz, mode
        self.lines = {"clk": Line(mode >> 1), "cs": Line(1)}
        if has_mosi:
            self.lines["mosi"] = Line(0)
        if has_miso:
            self.lines["miso"] = Line(0)

    def transfer(self, mosi: bytes, miso: bytes) -> None:
        assert len(mosi) == len(miso)
        clk, cs, bit = self.lines["clk"], self.lines["cs"], self.bit
        idle, late = self.mode >> 1, self.mode & 1
        begin = self.now
        cs.set(self.now, 0)
        self.now += 1.2 * bit
        chip_delay = 0.06 * bit
        for out, back in zip(mosi, miso):
            for i in range(7, -1, -1):
                start = self.now
                change = start
                first = start + 0.5 * bit + self.shake(bit) * 0.4
                second = start + bit + self.shake(bit) * 0.4
                if late:  # data moves with the first clock edge, is read on the second
                    change = first
                if "mosi" in self.lines:
                    self.lines["mosi"].set(change + 0.01 * bit, out >> i & 1)
                if "miso" in self.lines:
                    self.lines["miso"].set(change + chip_delay, back >> i & 1)
                clk.set(first, 1 - idle)
                clk.set(second, idle)
                self.now = start + bit
            self.now += float(self.rng.uniform(0, 1.5)) * bit
        self.now += 0.8 * bit
        cs.set(self.now, 1)
        self.said.append(dict(t0=begin, t1=self.now, mosi=list(mosi) if "mosi" in self.lines else None,
                              miso=list(miso) if "miso" in self.lines else None))
        self.now += 3 * bit


class UART(Bus):
    language = "uart"

    def __init__(self, rng, baud: float, jitter: float = 0.0, bits: int = 8, parity: str = "N"):
        super().__init__(rng, jitter)
        self.baud, self.bit, self.bits, self.parity = baud, 1 / baud, bits, parity
        self.lines = {"tx": Line(1)}

    def send(self, data: bytes) -> tuple[float, float]:
        tx, bit = self.lines["tx"], self.bit
        whole = self.now
        for value in data:
            begin = self.now
            levels = [0] + [value >> i & 1 for i in range(self.bits)]
            if self.parity != "N":
                ones = sum(levels)
                levels.append(ones & 1 if self.parity == "E" else 1 - (ones & 1))
            levels.append(1)
            for i, level in enumerate(levels):
                tx.set(begin + i * bit + self.shake(bit) * 0.4 * (i > 0), level)
            self.now = begin + len(levels) * bit
            self.said.append(dict(t0=begin, t1=self.now, value=value))
            if self.rng.random() < 0.15:
                self.now += float(self.rng.uniform(0, 3)) * bit
        return whole, self.now
