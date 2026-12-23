"""The whole way: a recording goes in, an explanation comes out."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from .detect import Found, Survey, standard_baud, survey
from .meaning import Sentence, Talker, judge, swap
from .recording import Recording

ROLES = {"scl": ("clock", "SCL"), "sda": ("data", "SDA"), "clk": ("clock", "SCK"), "cs": ("select", "CS"),
         "mosi": ("controller speaks", "MOSI"), "miso": ("chip speaks", "MISO"), "tx": ("serial data", "TX")}
NAMES = {"i2c": "I2C", "spi": "SPI", "uart": "serial (UART)"}


@dataclass
class Bus:
    found: Found
    wires: dict[str, int]
    wire_levels: dict[str, str]
    talkers: list[Talker]


@dataclass
class Report:
    recording: Recording
    buses: list[Bus]
    survey: Survey

    @property
    def sentences(self) -> list[tuple[int, int, Sentence]]:
        """Bus number, talker number, sentence, in the order they were spoken."""
        rows = [(b, t, s) for b, bus in enumerate(self.buses) for t, talker in enumerate(bus.talkers) for s in talker.sentences]
        return sorted(rows, key=lambda row: (row[2].start, row[2].end))


def analyze(recording: Recording) -> Report:
    result = survey(recording)
    return Report(recording, [_explain(found) for found in result.found], result)


def _explain(found: Found) -> Bus:
    levels = {role: found.level for role in found.wires}
    if found.language == "i2c":
        talkers = []
        for address in dict.fromkeys(m.address for m in found.messages):
            mine = [m for m in found.messages if m.address == address]
            if len(mine) * 20 < len(found.messages) and not any(m.clean and m.answered for m in mine):
                continue  # a broken address byte, not another chip
            talkers.append(judge(mine, "i2c", address))
        return Bus(found, dict(found.wires), levels, talkers)
    if found.language == "uart":
        return Bus(found, dict(found.wires), levels, [judge(found.messages, "uart")])

    talker = judge(found.messages, "spi")
    wires = {role: wire for role, wire in found.wires.items() if not role.startswith("data")}
    a, b = found.wires["data a"], found.wires.get("data b")
    if talker.swapped is None:  # no chip fits, so the direction stays open
        wires["data a"] = a
        if b is not None:
            wires["data b"] = b
    else:
        if b is None:
            wires["miso" if talker.swapped else "mosi"] = a
        else:
            wires["mosi"], wires["miso"] = (b, a) if talker.swapped else (a, b)
        if talker.swapped:
            found.messages = swap(found.messages)
        for role in ("mosi", "miso"):
            levels[role] = min(found.level, talker.level, key=("unknown", "guess", "likely", "known").index)
    return Bus(found, wires, levels, [talker])


def speed_text(found: Found) -> str:
    speed = found.speed
    if found.language == "uart":
        near = standard_baud(speed)
        shape = f"{found.serial.bits} bits" + {"N": "", "E": " and an even check bit", "O": " and an odd check bit"}[found.serial.parity]
        text = f"{near:,} baud" if near else f"{speed:,.0f} baud, which is not a usual speed"
        return f"{text}, {shape}" + (", upside down" if found.serial.inverted else "")
    unit = f"{speed / 1e6:.3g} MHz" if speed >= 1e6 else f"{speed / 1e3:.3g} kHz"
    return unit + (f", mode {found.mode}" if found.mode is not None else "")


def as_dict(report: Report) -> dict:
    """Everything the page and the command line show, as plain data."""
    recording = report.recording
    wires = [dict(name=c.name, role="", short="", bus=None, level="known", text="") for c in recording.channels]
    for number, bus in enumerate(report.buses):
        for role, wire in bus.wires.items():
            long, short = ROLES.get(role, ("data, direction unknown", "DATA"))
            wires[wire] |= dict(role=long, short=short, bus=number, level=bus.wire_levels.get(role, bus.found.level))
    for item in report.survey.idle:
        wires[item["wire"]] |= dict(role={"beat": "steady beat", "quiet": "quiet", "rare": "rarely moves"}.get(item["kind"], "unknown"),
                                    text=item["text"], level="unknown" if item["kind"] == "unknown" else "known")
    buses = []
    for bus in report.buses:
        found = bus.found
        talkers = [{k: v for k, v in asdict(t).items() if k not in ("sentences", "swapped", "bits")} | dict(count=len(t.sentences)) for t in bus.talkers]
        buses.append(dict(language=found.language, name=NAMES[found.language], speed=speed_text(found), hertz=found.speed, level=found.level,
                          score=round(float(found.score), 3), messages=len(found.messages), damaged=sum(not m.clean for m in found.messages),
                          filter=found.half, remarks=found.remarks, talkers=talkers))
    sentences = [dict(bus=b, talker=t, text=s.text, level=s.level, why=s.why, start=int(s.start), end=int(s.end), raw=s.raw, picture=s.picture,
                      readings=[asdict(r) for r in s.readings]) for b, t, s in report.sentences]
    return dict(rate=recording.rate, total=int(recording.total), wires=wires, buses=buses, sentences=sentences,
                remarks=report.survey.remarks + recording.notes)
