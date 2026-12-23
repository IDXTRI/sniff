"""Simulated recordings to try. None of them comes from a real device."""

from __future__ import annotations

from dataclasses import dataclass

from .recording import Recording
from .sim.scenarios import Case, make


@dataclass(frozen=True)
class Demo:
    id: str
    title: str
    about: str
    case: Case


def _demo(id: str, title: str, about: str, chip: str, flaw: str = "clean", seed: int = 1, noise: float | None = None) -> Demo:
    return Demo(id, title, about, Case(f"demo/{id}", tuple(chip.split("+")), flaw, seed, noise))


DEMOS = [
    _demo("weather", "Weather sensor", "Temperature, air pressure and humidity. The sensor tells its own name.", "bme280", seed=5),
    _demo("screen", "Small screen", "A controller draws a picture, dot by dot.", "ssd1306", seed=3),
    _demo("memory", "Memory chip", "Four wires, and a chip that stores what it is told.", "w25q", seed=2),
    _demo("position", "GPS receiver", "One wire that keeps saying where it is.", "gps", seed=4),
    _demo("two", "Two conversations", "Two pairs of chips talk at the same time.", "tmp102+at24c", "two buses", seed=6),
    _demo("noisy", "Lots of noise", "A sensor for temperature and humidity, on wires that crackle.", "sht3x", "sweep", seed=8, noise=0.6),
    _demo("middle", "Starts in the middle", "The recording began when the talk was already on.", "lis3dh", "starts in the middle", seed=9),
    _demo("stranger", "Unknown chip", "Nobody has described this one to SNIFF.", "stranger 1d", seed=3),
    _demo("slow", "Recorded too slowly", "Fewer than two looks per bit. Nobody can read this.", "bh1750", "hopeless rate", seed=7),
]


def recording(id: str) -> Recording:
    demo = next(d for d in DEMOS if d.id == id)
    made = make(demo.case).recording
    made.notes.append("This recording is simulated. It does not come from a real device.")
    return made
