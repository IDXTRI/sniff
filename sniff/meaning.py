"""What the bytes mean, and how sure that is.

Each chip file is put on trial against the traffic. Every rule that fits earns
as many bits of evidence as it would be hard to meet by chance, and every rule
that is broken counts against it. The sentences come from the same pass.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from functools import lru_cache
from math import log2
from pathlib import Path

from .decode import Byte, Message

LEVELS = ("unknown", "guess", "likely", "known")
CAPS = {"register numbers": 6, "message length": 3, "empty bits": 24, "possible values": 8, "commands": 24, "ID": 32,
        "checksum": 48, "date and time": 32, "shape": 24}
WHY = {"register numbers": "it asks for registers this chip has", "message length": "the messages have the right length",
       "empty bits": "bits that must be empty are empty", "possible values": "the values are possible",
       "commands": "the commands are its commands", "ID": "the chip gave its own ID", "checksum": "the checksums are right",
       "date and time": "it reads as a real date and time", "shape": "the messages have its special shape"}


def number(text) -> int:
    return text if isinstance(text, int) else int(text, 16)


def spread(text: str) -> range:
    """"0x48-0x4F" or "0x48" as a range."""
    low, _, high = text.partition("-")
    return range(number(low), number(high or low) + 1)


def lowest(*levels: str) -> str:
    return min(levels, key=LEVELS.index)


@dataclass
class Reading:
    quantity: str
    value: object
    unit: str = ""
    level: str = "guess"
    digits: int = 2

    def __str__(self) -> str:
        if isinstance(self.value, float):
            text = f"{self.value:.{self.digits}f}"
            if self.digits > 1:
                text = text.rstrip("0")
                text = text + "0" if text.endswith(".") else text
        else:
            text = str(self.value)
        return f"{text} {self.unit}".strip() if self.unit not in ("%", "°") else text + self.unit


@dataclass
class Sentence:
    text: str
    level: str
    start: int
    end: int
    why: str = ""
    readings: list[Reading] = field(default_factory=list)
    raw: str = ""
    picture: list[str] | None = None
    talker: int = -1
    solid: bool = False  # true for every look-alike too, so doubts about the name don't matter


@dataclass
class Trial:
    """One chip file against the traffic of one talker."""

    chip: dict
    messages: list[Message]
    medium: str  # "i2c", "spi" or "uart"
    swapped: bool = False
    points: dict[str, float] = field(default_factory=dict)
    seen: set = field(default_factory=set)
    checks: int = 0
    broken: list[str] = field(default_factory=list)
    sentences: list[Sentence] = field(default_factory=list)

    @property
    def bits(self) -> float:
        return sum(min(v, CAPS[k]) for k, v in self.points.items())

    @property
    def proven(self) -> bool:
        return self.points.get("ID", 0) + self.points.get("checksum", 0) >= 8

    @property
    def fits(self) -> bool:
        return self.checks > 0 and len(self.broken) <= 0.1 * self.checks and self.bits >= 4

    def good(self, kind: str, bits: float, key=None) -> None:
        """A rule was kept. The same thing seen twice is not counted twice."""
        self.checks += 1
        if (kind, key) in self.seen:
            return
        self.seen.add((kind, key))
        self.points[kind] = self.points.get(kind, 0) + bits

    def bad(self, reason: str) -> None:
        self.checks += 1
        self.broken.append(reason)

    def say(self, text: str, start: int, end: int, level: str = "known", why: str = "", readings=(), raw: bytes = b"", picture=None,
            solid: bool = False) -> None:
        self.sentences.append(Sentence(text, level, start, end, why, list(readings), raw.hex(" "), picture, solid=solid))


class Missing(Exception):
    """A value cannot be worked out from this recording."""


# ---------------------------------------------------------------- numbers

def take_bits(word: int, bits, signed: bool = False) -> int:
    high, low = bits
    width = high - low + 1
    value = word >> low & (1 << width) - 1
    return value - (1 << width) if signed and value >> width - 1 else value


def checksum8(data: bytes, rule: dict) -> int:
    value, polynomial = number(rule["start"]), number(rule["polynomial"])
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = (value << 1 ^ polynomial if value & 0x80 else value << 1) & 0xFF
    return value


def read_field(spec: dict, data: bytes, memory: "Memory | None", when: int) -> tuple[Reading, str, float]:
    """The value, what had to be assumed for it, and how many bits of evidence its range gives."""
    if "formula" in spec:
        value, bits = FORMULAS[spec["formula"]](data, memory)
        assumed = ""
    else:
        first, count = spec.get("bytes", [0, len(data)])
        word = int.from_bytes(data[first:first + count], spec.get("order", "big"))
        width = spec.get("bits", [count * 8 - 1, 0])
        raw = take_bits(word, width, spec.get("signed", False))
        scale, assumed = spec.get("scale", 1), ""
        if "scale_from" in spec:
            scale, assumed = pick_scale(spec["scale_from"], memory, when)
        offset = spec.get("offset", 0)
        value, bits = raw * scale + offset, 0.0
        if spec.get("digits", 2) > 0:
            value = float(value)
        if "range" in spec:
            codes = 1 << width[0] - width[1] + 1
            allowed = (spec["range"][1] - spec["range"][0]) / abs(scale)
            bits = max(0.0, -log2(min(1.0, allowed / codes)))
    low, high = spec.get("range", (None, None))
    if low is not None and not low <= value <= high:
        raise ValueError(f"{spec['quantity']} would be {value:.1f} {spec['unit']}, which this chip cannot measure")
    return Reading(spec["quantity"], value, spec.get("unit", ""), "known", spec.get("digits", 2)), assumed, bits


def pick_scale(rule: dict, memory: "Memory | None", when: int) -> tuple[float, str]:
    register, setting = number(rule["register"]), None
    if memory:
        setting = memory.before(register, when)
    if setting is None:
        return rule["map"][rule["default"]], rule["assume"]
    key = str(take_bits(setting, rule["bits"]))
    if key not in rule["map"]:
        raise Missing("the chip is in a mode this file does not describe")
    return rule["map"][key], ""


class Memory:
    """What the recording has shown of a chip's registers."""

    def __init__(self):
        self.history: dict[int, list[tuple[int, int]]] = {}

    def note(self, register: int, value: int, when: int) -> None:
        self.history.setdefault(register, []).append((when, value))

    def before(self, register: int, when: int) -> int | None:
        past = [value for at, value in self.history.get(register, []) if at <= when]
        return past[-1] if past else None

    def fixed(self, register: int) -> int:
        """For values burnt into the chip, any moment will do."""
        if register not in self.history:
            raise Missing("the chip's correction numbers were not read in this recording")
        values = [value for _, value in self.history[register]]
        return max(set(values), key=values.count)


def clock(data: bytes, memory: Memory | None) -> tuple[str, float]:
    def tens(value: int, limit: int, name: str, low: int = 0) -> int:
        result = (value >> 4) * 10 + (value & 15)
        if value & 15 > 9 or not low <= result <= limit:
            raise ValueError(f"{name} would be {value:02x}")
        return result
    second = tens(data[0] & 0x7F, 59, "the second")
    minute = tens(data[1], 59, "the minute")
    if data[2] & 0x40:  # 12-hour style
        hour = tens(data[2] & 0x1F, 12, "the hour", 1) % 12 + (12 if data[2] & 0x20 else 0)
    else:
        hour = tens(data[2], 23, "the hour")
    tens(data[3], 7, "the weekday", 1)
    day, month = tens(data[4], 31, "the day", 1), tens(data[5], 12, "the month", 1)
    year = tens(data[6], 99, "the year")
    bits = log2(256 / 120) + log2(256 / 60) + log2(256 / 48) + log2(256 / 7) + log2(256 / 31) + log2(256 / 12) + log2(256 / 100)
    return f"20{year:02}-{month:02}-{day:02} {hour:02}:{minute:02}:{second:02}", bits


def _word(memory: Memory, register: int, signed: bool = True) -> int:
    value = memory.fixed(register) | memory.fixed(register + 1) << 8
    return value - 65536 if signed and value & 0x8000 else value


def _bosch_fine(data: bytes, memory: Memory) -> int:
    raw = int.from_bytes(data[3:6], "big") >> 4
    t1, t2, t3 = _word(memory, 0x88, False), _word(memory, 0x8A), _word(memory, 0x8C)
    a = ((raw >> 3) - (t1 << 1)) * t2 >> 11
    b = (((raw >> 4) - t1) * ((raw >> 4) - t1) >> 12) * t3 >> 14
    return a + b


def bosch_temperature(data: bytes, memory: Memory | None) -> tuple[float, float]:
    return (_bosch_fine(data, memory) * 5 + 128 >> 8) / 100, 0.0


def bosch_pressure(data: bytes, memory: Memory | None) -> tuple[float, float]:
    """The 64-bit whole-number formula of the data sheet, section 3.11.3."""
    raw, fine = int.from_bytes(data[0:3], "big") >> 4, _bosch_fine(data, memory)
    p = [0, _word(memory, 0x8E, False)] + [_word(memory, 0x90 + 2 * i) for i in range(8)]
    a = fine - 128000
    b = a * a * p[6] + (a * p[5] << 17) + (p[4] << 35)
    a = (a * a * p[3] >> 8) + (a * p[2] << 12)
    a = ((1 << 47) + a) * p[1] >> 33
    if a == 0:
        raise Missing("the correction numbers make no sense")
    q = 1048576 - raw
    q = int(((q << 31) - b) * 3125 / a) if a < 0 else ((q << 31) - b) * 3125 // a
    q = (q + (p[9] * (q >> 13) * (q >> 13) >> 25) + (p[8] * q >> 19) >> 8) + (p[7] << 4)
    return q / 25600, 0.0


def bosch_humidity(data: bytes, memory: Memory | None) -> tuple[float, float]:
    raw, fine = int.from_bytes(data[6:8], "big"), _bosch_fine(data, memory)
    h1, h2, h3 = memory.fixed(0xA1), _word(memory, 0xE1), memory.fixed(0xE3)
    e4, e5, e6, h6 = (memory.fixed(r) for r in (0xE4, 0xE5, 0xE6, 0xE7))
    h4, h5 = take_bits(e4 << 4 | e5 & 15, (11, 0), True), take_bits(e6 << 4 | e5 >> 4, (11, 0), True)
    h6 = take_bits(h6, (7, 0), True)
    f = fine - 76800
    v = ((raw << 14) - (h4 << 20) - h5 * f + 16384 >> 15) * (
        (((f * h6 >> 10) * ((f * h3 >> 11) + 32768) >> 10) + 2097152) * h2 + 8192 >> 14)
    v -= ((v >> 15) * (v >> 15) >> 7) * h1 >> 4
    return min(max(v, 0), 419430400) / 4194304, 0.0


FORMULAS = {"clock": clock, "bosch temperature": bosch_temperature, "bosch pressure": bosch_pressure, "bosch humidity": bosch_humidity}


# ---------------------------------------------------------------- chips with registers

@lru_cache(maxsize=None)
def _register_map(chip_id: str) -> dict[int, dict]:
    result = {}
    for key, spec in library()[chip_id]["registers"].items():
        for register in spread(key):
            result[register] = {"first": number(key.partition("-")[0]), "length": 1, **spec}
    return result


@dataclass
class Access:
    write: bool
    register: int | None
    data: bytes
    start: int
    end: int
    assumed: str = ""


def register_accesses(trial: Trial) -> list[Access]:
    chip, wide = trial.chip, trial.chip.get("wide", False)
    result: list[Access] = []
    if trial.medium == "spi":
        rule = chip["spi"]
        for message in trial.messages:
            sent = message.values
            if not message.clean or len(sent) < 2:
                continue
            read = bool(sent[0] >> rule["read_bit"] & 1)
            register = sent[0] & 0x7F
            if "multi_bit" in rule:
                multi, register = sent[0] >> rule["multi_bit"] & 1, register & (1 << rule["multi_bit"]) - 1
                if len(sent) > 2 and not multi:
                    trial.bad("it moves several bytes without the bit that allows it")
            register |= number(rule.get("address_or", 0))
            if read and message.back is None:
                continue
            result.append(Access(not read, register, message.back_values[1:] if read else sent[1:], message.start, message.end))
        return result

    pointer, begin, assumed = None, None, ""
    if "power_on_register" in chip:
        pointer, assumed = number(chip["power_on_register"]), "that nobody chose another register before the recording began"
    for message in trial.messages:
        if not message.clean or not message.answered:
            pointer, assumed = None, ""
            continue
        data = message.values
        if message.read:
            if data:
                start = begin if message.joined and begin is not None else message.start
                result.append(Access(False, pointer, data, start, message.end, assumed))
                if pointer is not None and not wide:
                    pointer += len(data)
            continue
        if not data:
            continue
        pointer, begin, assumed = data[0], message.start, ""
        if "increment_bit" in chip:
            pointer &= (1 << chip["increment_bit"]) - 1
        if len(data) > 1:
            result.append(Access(True, pointer, data[1:], message.start, message.end))
            if not wide:
                pointer += len(data) - 1
        elif pointer not in _register_map(chip["id"]):
            trial.bad(f"it has no register 0x{pointer:02X}")
    return result


def try_registers(trial: Trial) -> None:
    chip, table = trial.chip, _register_map(trial.chip["id"])
    wide, memory = chip.get("wide", False), Memory()
    accesses = register_accesses(trial)
    kinds = max(len({spec["first"] for spec in table.values()}), 1)
    for access in accesses:  # first pass: rules, and what the registers held
        if access.register is None:
            continue
        reach = [access.register] if wide else range(access.register, access.register + len(access.data))
        unknown = [r for r in reach if r not in table]
        if unknown:
            trial.bad(f"it has no register 0x{unknown[0]:02X}")
            continue
        spec = table[access.register]
        if access.write and "w" not in spec["access"]:
            trial.bad(f"register 0x{access.register:02X} cannot be written")
            continue
        trial.good("register numbers", min(log2(256 / kinds), 5), spec["first"])
        if wide:
            _check_wide(trial, access, spec, memory)
        else:
            for register, value in zip(reach, access.data):
                memory.note(register, value, access.start)
                _check_value(trial, table[register], register, value, 8)
    for access in accesses:
        _tell_access(trial, access, table, memory, wide)


def _check_wide(trial: Trial, access: Access, spec: dict, memory: Memory) -> None:
    size = spec["length"]
    if len(access.data) == size:
        trial.good("message length", 1.5, access.register)
        value = int.from_bytes(access.data, "big")
        memory.note(access.register, value, access.start)
        _check_value(trial, spec, access.register, value, size * 8)
    elif len(access.data) > size or access.write:
        trial.bad(f"register 0x{access.register:02X} holds {size} bytes, not {len(access.data)}")


def _check_value(trial: Trial, spec: dict, register: int, value: int, width: int) -> None:
    if "id" in spec:
        mask = number(spec.get("id_mask", (1 << width) - 1))
        if value & mask == number(spec["id"]) & mask:
            trial.good("ID", mask.bit_count(), register)
        else:
            trial.bad(f"its ID would be {spec['id']}, not 0x{value:0{width // 4}X}")
    for rule in ("zero", "zero_usually"):
        mask = number(spec.get(rule, 0))
        if not mask:
            continue
        if value & mask == 0:
            if value:
                trial.good("empty bits", mask.bit_count(), (register, value))
        elif rule == "zero":
            trial.bad(f"bits that must be empty are not (register 0x{register:02X})")


def _tell_access(trial: Trial, access: Access, table: dict, memory: Memory, wide: bool) -> None:
    raw = access.data
    if access.register is None:
        trial.say(f"The chip sent {_count(len(raw), 'byte')}, but the recording does not show which register they came from.",
                  access.start, access.end, "unknown", raw=raw)
        return
    if access.register not in table:
        return
    told = False
    covered: set[int] = set()
    for spec in trial.chip.get("readings", []):
        at = number(spec["at"])
        offset = 0 if wide else at - access.register
        whole = access.register == at and len(raw) == spec["length"] if wide else 0 <= offset and offset + spec["length"] <= len(raw)
        if not whole or (access.write and "say_write" not in spec and not wide):
            continue
        text = spec.get("say_write", spec["say"]) if access.write else spec["say"]
        told |= _tell_reading(trial, spec, text, raw[offset:offset + spec["length"]], memory, access)
        covered |= set(range(at, at + spec["length"]))
    if told and (wide or len(covered) == len(raw)):
        return
    if told:
        return
    spec = table[access.register]
    if "id" in spec and not access.write:
        trial.say(f"The chip gave its number: 0x{raw.hex().upper()}.", access.start, access.end, raw=raw)
    elif access.write and "say" in spec:
        value = str(take_bits(int.from_bytes(raw[:spec["length"]], "big"), spec["bits"]))
        trial.say(spec["say"].replace("{value}", spec["map"].get(value, value)), access.start, access.end, raw=raw)
    elif access.write:
        trial.say(f"The controller changed “{spec['name']}” to {_hex(raw)}.", access.start, access.end, raw=raw)
    else:
        trial.say(f"The controller read “{spec['name']}”: {_hex(raw)}.", access.start, access.end, raw=raw)


def _tell_reading(trial: Trial, spec: dict, text: str, raw: bytes, memory: Memory | None, access: Access) -> bool:
    readings, assumptions = [], [access.assumed] if access.assumed else []
    try:
        for part in spec["fields"]:
            reading, assumed, bits = read_field(part, raw, memory, access.start)
            if part.get("formula") == "clock":
                trial.good("date and time", bits, raw)
            elif "range" in part:
                trial.good("possible values", bits, (part["quantity"], raw))
            if assumed and assumed not in assumptions:
                assumptions.append(assumed)
            readings.append(reading)
        trial.good("message length", 1.5, ("block", spec.get("at", ""), len(raw)))
    except ValueError as problem:
        trial.bad(str(problem))
        return False
    except Missing as problem:
        trial.say(f"The chip sent a measurement, but {problem}.", access.start, access.end, "unknown", raw=raw)
        return True
    for reading in readings:
        text = text.replace("{" + reading.quantity + "}", str(reading))
    level, why = "known", ""
    if assumptions:
        level, why = "guess", "Assumes " + " and ".join(assumptions) + "."
    for reading in readings:
        reading.level = level
    trial.say(text, access.start, access.end, level, why, readings, raw, solid="also_there" in trial.chip and trial.chip["id"] == "ds1307")
    return True


# ---------------------------------------------------------------- chips with commands

def try_commands(trial: Trial) -> None:
    chip = trial.chip
    size, table = chip["code_length"], {number(k): v for k, v in chip["commands"].items()}
    last = None
    for message in trial.messages:
        if not message.clean or not message.answered:
            last = None
            continue
        data = message.values
        if not message.read:
            if not data:
                continue
            code, extra = int.from_bytes(data[:size], "big"), data[size:]
            wanted = bytes(number(a) for a in table.get(code, {}).get("arguments", []))
            if len(data) < size or code not in table:
                trial.bad(f"it has no command 0x{data[:size].hex().upper()}")
                last = None
                continue
            if extra != wanted:
                trial.bad(f"command 0x{code:0{size * 2}X} is followed by the wrong bytes")
                continue
            trial.good("commands", log2(256 ** size / len(table)) + 8 * len(wanted), code)
            last = table[code]
            trial.say(f"The controller told it to {last['name']}." if not last["name"].startswith(("heater", "report"))
                      else f"The controller sent “{last['name']}”.", message.start, message.end, raw=data)
            continue
        _tell_answer(trial, message, data, last)


def _tell_answer(trial: Trial, message: Message, data: bytes, last: dict | None) -> None:
    answers = trial.chip["answers"]
    options = [name for name, a in answers.items() if a["length"] == len(data)]
    if last is not None:
        options = [n for n in options if last.get("answer") in (n, answers[n].get("same_as"))]
    if len(options) != 1:
        if last is not None and "answer" in last and not options:
            trial.bad(f"it would not answer with {len(data)} bytes")
        else:
            trial.say(f"The chip sent {_count(len(data), 'byte')}, but the recording does not show what they answer.", message.start, message.end, "unknown", raw=data)
        return
    answer = answers[options[0]]
    trial.good("message length", 1.5, options[0])
    for rule in answer.get("checks", []):
        first, count = rule["over"]
        if checksum8(data[first:first + count], rule) == data[rule["at"]]:
            trial.good("checksum", 8, (rule["at"], data))
        else:
            trial.bad("the checksum is wrong")
            return
    access = Access(False, None, data, message.start, message.end, "" if last or answer.get("checks") else "the normal measuring mode")
    if answer["fields"]:
        _tell_reading(trial, answer, answer["say"], data, None, access)
    else:
        trial.say(answer["say"], message.start, message.end, raw=data)


# ---------------------------------------------------------------- memories

def printable(data: bytes) -> bool:
    return len(data) > 2 and all(32 <= b < 127 or b in (9, 10, 13) for b in data)


def show_data(data: bytes) -> str:
    return "“" + data.decode("ascii").strip() + "”" if printable(data) else _hex(data)


def try_memory(trial: Trial) -> None:
    chip, count = trial.chip, trial.chip["address_bytes"]
    pointer, begin = None, 0
    for message in trial.messages:
        if not message.clean or not message.answered:
            pointer = None
            continue
        data = message.values
        if message.read:
            if pointer is None:
                trial.say(f"The memory handed over {show_data(data)}, but the recording does not show from which place.", message.start, message.end, "unknown", raw=data)
                continue
            start = begin if message.joined else message.start
            trial.say(f"The controller read {show_data(data)} from place {pointer}.", start, message.end, raw=data,
                      readings=[Reading("fetched", [pointer, data.hex()], level="known")])
            pointer += len(data)
            continue
        if len(data) < count:
            trial.bad(f"it needs {count} address bytes")
            pointer = None
            continue
        pointer, begin = int.from_bytes(data[:count], "big"), message.start
        content = data[count:]
        if pointer >= chip["size"]:
            trial.bad(f"it has no place {pointer}")
            continue
        trial.good("possible values", log2(65536 / chip["size"]), pointer)
        if content:
            if len(content) > chip["page"]:
                trial.bad("it cannot store that much at once")
                continue
            if pointer % 8 == 0:
                trial.good("shape", 2, ("aligned", pointer))
            trial.say(f"The controller stored {show_data(content)} at place {pointer}.", message.start, message.end, raw=content,
                      readings=[Reading("stored", [pointer, content.hex()], level="known")])
            pointer += len(content)
        elif message.end:
            trial.good("message length", 1.5, "two address bytes")


def try_opcodes(trial: Trial) -> None:
    chip, table = trial.chip, {number(k): v for k, v in trial.chip["commands"].items()}
    for message in trial.messages:
        sent, back = message.values, message.back_values
        if not message.clean or not sent:
            continue
        code = table.get(sent[0])
        if code is None:
            trial.bad(f"it has no command 0x{sent[0]:02X}")
            continue
        if "length" in code and len(sent) != code["length"]:
            trial.bad(f"command 0x{sent[0]:02X} would be {code['length']} bytes long")
            continue
        head = 1 + code.get("address_bytes", 0) + code.get("dummy", 0)
        if "data" in code and len(sent) <= head:
            trial.bad(f"command 0x{sent[0]:02X} is too short")
            continue
        trial.good("commands", log2(256 / len(table)), sent[0])
        if sent[0] == number(chip["id_command"]["code"]) and len(back) >= 4:
            _tell_flash_id(trial, message, back[1:4])
            continue
        where = int.from_bytes(sent[1:4], "big") if "address_bytes" in code else 0
        kind = code.get("data")
        if kind == "fetched" and message.back is not None:
            data = back[head:]
            trial.say(f"The controller read {show_data(data)} from place {where:,}.", message.start, message.end, raw=data,
                      readings=[Reading("fetched", [where, data.hex()], level="known")])
        elif kind == "stored":
            data = sent[head:]
            trial.say(f"The controller stored {show_data(data)} at place {where:,}.", message.start, message.end, raw=data,
                      readings=[Reading("stored", [where, data.hex()], level="known")])
        elif code["name"] == "status" and len(back) > 1:
            busy = back[-1] & 1
            trial.say(f"The memory is {'still busy' if busy else 'ready'}.", message.start, message.end, raw=back[1:])
        else:
            trial.say(code.get("say", f"The controller sent “{code['name']}”."), message.start, message.end, raw=sent)


def _tell_flash_id(trial: Trial, message: Message, mark: bytes) -> None:
    rule, text = trial.chip["id_command"], mark.hex().upper()
    if text in rule["ids"]:
        trial.good("ID", 24, text)
        name = rule["ids"][text]
        trial.say(f"The memory says it is a {name}.", message.start, message.end, raw=mark,
                  readings=[Reading("memory name", trial.chip["name"], level="known")])
    elif text[:2] in rule["makers"]:
        trial.good("ID", 8, text)
        trial.say(f"The memory says it was made by {rule['makers'][text[:2]]}, type {text[2:]}.", message.start, message.end, raw=mark)
    elif mark in (b"\0\0\0", b"\xff\xff\xff"):
        trial.say("Asked for its ID, but nobody answered.", message.start, message.end, "unknown", raw=mark)
    else:
        trial.bad(f"the ID {text} is not in this file")


# ---------------------------------------------------------------- fixed-size SPI chips

def try_frame(trial: Trial) -> None:
    chip = trial.chip
    for message in trial.messages:
        if not message.clean:
            continue
        data = message.back_values if message.back is not None else b""
        if len(set(message.values)) > 1 or len(data) != chip["length"]:
            trial.bad(f"it only listens, and answers with {chip['length']} bytes")
            continue
        word = int.from_bytes(data, "big")
        if word & number(chip["zero"]):
            trial.bad("bits that must be empty are not")
            continue
        usually = number(chip["zero_usually"])
        if word & usually:
            trial.say("The sensor reports a fault: the probe is loose or touches something.", message.start, message.end, raw=data)
            trial.good("message length", 1.5, "length")
            continue
        trial.good("empty bits", (number(chip["zero"]) | usually).bit_count() if word else 0, word)
        _tell_reading(trial, chip, chip["say"], data, None, Access(False, None, data, message.start, message.end))


def try_exchange(trial: Trial) -> None:
    chip = trial.chip
    for message in trial.messages:
        if not message.clean:
            continue
        sent, back = message.values, message.back_values
        if len(sent) != chip["length"] or len(back) != len(sent):
            trial.bad(f"its messages are {chip['length']} bytes long")
            continue
        hard = all(s & number(m) == number(v) for s, (m, v) in zip(sent, chip["sent"])) and \
            all(b & number(m) == number(v) for b, (m, v) in zip(back, chip["got"]))
        if not hard:
            trial.bad("the question does not have the right form")
            continue
        soft = all(s & number(m) == number(v) for s, (m, v) in zip(sent, chip["sent_usually"]))
        masks = chip["sent"] + (chip["sent_usually"] if soft else [])
        trial.good("shape", sum(number(m).bit_count() for m, _ in masks), sent)
        label = take_bits(sent[chip["label"]["byte"]], chip["label"]["bits"])
        reading, _, _ = read_field(chip["fields"][0], back, None, message.start)
        reading.quantity = f"input {label}"
        text = chip["say"].replace("{channel}", str(label)).replace("{value}", str(reading))
        trial.say(text, message.start, message.end, readings=[reading], raw=back)


# ---------------------------------------------------------------- screens

class Screen:
    """The picture memory of an SSD1306, filled as the traffic fills it."""

    def __init__(self, width: int, height: int):
        self.width, self.height = width, height
        self.cells = [[None] * width for _ in range(height)]
        self.mode = None
        self.columns, self.pages = (0, width - 1), (0, height // 8 - 1)
        self.x, self.page = None, None

    def command(self, code: int, extra: bytes) -> None:
        if code == 0x20:
            self.mode = extra[0] & 3
        elif code == 0x21:
            self.columns = extra[0] & 127, extra[1] & 127
            self.x = self.columns[0]
        elif code == 0x22:
            self.pages = extra[0] & 7, extra[1] & 7
            self.page = self.pages[0]
        elif code < 0x10:
            self.x = (self.x or 0) & 0xF0 | code
        elif code < 0x20:
            self.x = ((self.x or 0) & 0x0F | (code & 15) << 4) & 127
        elif 0xB0 <= code <= 0xB7:
            self.page = code & 7

    def data(self, value: int) -> bool:
        if self.x is None or self.page is None:
            return False
        for bit in range(8):
            self.cells[self.page * 8 + bit][self.x] = value >> bit & 1
        if self.mode == 1:
            self.page += 1
            if self.page > self.pages[1]:
                self.page, self.x = self.pages[0], self.x + 1
        else:
            self.x += 1
            if self.mode == 0 and self.x > self.columns[1]:
                self.x, self.page = self.columns[0], self.page + 1
                if self.page > self.pages[1]:
                    self.page = self.pages[0]
        self.x = self.columns[0] if self.x >= self.width or self.x > self.columns[1] and self.mode == 1 else self.x
        self.page %= self.height // 8
        return True

    def picture(self) -> tuple[list[str], tuple[int, int, int, int]] | None:
        rows = [y for y, row in enumerate(self.cells) if any(c is not None for c in row)]
        if not rows:
            return None
        columns = [x for x in range(self.width) if any(self.cells[y][x] is not None for y in rows)]
        box = columns[0], rows[0], columns[-1] + 1, rows[-1] + 1
        return ["".join("." if c is None else str(c) for c in row[box[0]:box[2]]) for row in self.cells[box[1]:box[3]]], box


def try_ssd1306(trial: Trial) -> None:
    chip = trial.chip
    table = {code: spec for key, spec in chip["commands"].items() for code in spread(key)}
    screen, drawing, lost = Screen(chip["width"], chip["height"]), None, False
    names: list[str] = []
    setup = None

    def finish_setup() -> None:
        nonlocal setup, names
        if setup and names:
            words = "turned the screen on" if "on" in names else "turned the screen off" if "off" in names else "set up the screen"
            trial.say(f"The controller {words} ({_count(len(names), 'instruction')}).", *setup)
        setup, names = None, []

    def finish_drawing() -> None:
        nonlocal drawing
        if drawing:
            result = screen.picture()
            if result:
                rows, box = result
                level = "guess" if lost else "known"
                note = "Part of the traffic is damaged, so the picture may have holes." if lost else ""
                trial.say("The controller drew this on the screen.", *drawing, level, note, [Reading("screen", rows, level=level)], picture=rows)
        drawing = None

    for message in trial.messages:
        if message.read or not message.answered:
            continue
        if not message.clean:
            lost = True
            screen.x = None if screen.mode is None else screen.x
            continue
        data, i = message.values, 0
        while i < len(data):
            control = data[i]
            if control & 0x3F:
                trial.bad("the control byte has bits that must be empty")
                break
            trial.good("shape", 3, control)
            body = data[i + 1:i + 2] if control & 0x80 else data[i + 1:]
            i += 1 + len(body)
            if control & 0x40:
                finish_setup()
                fine = [screen.data(value) for value in body]
                lost |= not all(fine)
                drawing = (drawing[0] if drawing else message.start, message.end)
                continue
            k = 0
            while k < len(body):
                spec = table.get(body[k])
                need = spec.get("arguments", 0) if spec else 0
                if spec is None or k + need >= len(body):
                    trial.bad(f"it has no command 0x{body[k]:02X}" if spec is None else "a command is cut short")
                    break
                trial.good("commands", log2(256 / len(table)) + (0.5 if need else 0), body[k])
                if body[k] in (0x21, 0x22) or body[k] >> 4 in (0, 1, 0xB):
                    if drawing and body[k] == 0x21:
                        finish_drawing()
                else:
                    names.append({0xAF: "on", 0xAE: "off"}.get(body[k], spec["name"]))
                    if names[-1] == "on" and "off" in names:
                        names.remove("off")
                    setup = (setup[0] if setup else message.start, message.end)
                screen.command(body[k], body[k + 1:k + 1 + need])
                k += 1 + need
    finish_setup()
    finish_drawing()


def try_hd44780(trial: Trial) -> None:
    """Four bits at a time: a nibble counts when the E pin falls."""
    pins = None
    nibbles: list[tuple[int, bool, int, int]] = []
    broken = False
    for message in trial.messages:
        if message.read or not message.answered:
            continue
        if not message.clean:
            broken, pins = True, None
            continue
        data = message.values
        if not data:
            continue
        for byte in data:
            if pins is not None and pins & 4 and not byte & 4:
                if pins ^ byte == 4 and not pins & 2:
                    trial.good("shape", 8, pins >> 4 | (pins & 1) << 4)
                    nibbles.append((pins >> 4, bool(pins & 1), message.start, message.end))
                else:
                    trial.bad("the pins do not move the way this screen needs")
            elif pins is not None and not pins & 4 and not byte & 4 and pins != byte:
                trial.bad("the pins move without a pulse on E")
            pins = byte

    i = 0  # skip the wake-up, which sends single nibbles until 4-bit mode is on
    for k in range(len(nibbles) - 1):
        if nibbles[k][0] == 2 and not nibbles[k][1] and k and nibbles[k - 1][0] == 3:
            i = k + 1
            break
    text, begin, end = "", None, None

    def flush() -> None:
        nonlocal text, begin
        if text.strip():
            level = "guess" if broken else "known"
            trial.say(f"The controller wrote “{text}” on the screen.", begin, end, level,
                      "Part of the traffic is damaged, so letters may be missing." if broken else "",
                      [Reading("screen text", text, level=level)], text.encode("latin1"))
        text, begin = "", None

    while i + 1 < len(nibbles):
        (high, letter, start, _), (low, same, _, stop) = nibbles[i], nibbles[i + 1]
        if letter != same:
            i += 1
            broken = True
            continue
        value = high << 4 | low
        i += 2
        if letter:
            text += chr(value) if 32 <= value < 126 else "?"
            begin, end = start if begin is None else begin, stop
            continue
        flush()
        if value == 1:
            trial.say("The controller cleared the screen.", start, stop, raw=bytes([value]))
        elif value & 0x80:
            line = 2 if value & 0x40 else 1
            trial.say(f"The controller moved to line {line}, letter {(value & 0x3F) + 1}.", start, stop, raw=bytes([value]))
        elif value >> 3 == 1:
            trial.say(f"The controller turned the screen {'on' if value & 4 else 'off'}.", start, stop, raw=bytes([value]))
    flush()


# ---------------------------------------------------------------- serial talkers

def stream(messages: list[Message]) -> list[Byte]:
    return [byte for message in messages for byte in message.data]


def try_frames(trial: Trial) -> None:
    chip, items = trial.chip, stream(trial.messages)
    data = bytes(b.value for b in items)
    start, size = bytes.fromhex(chip["start"]), chip["length"]
    at = data.find(start)
    used = 0
    while at >= 0:
        frame, parts = data[at:at + size], items[at:at + size]
        if len(frame) == size:
            if sum(frame[:-2]) & 0xFFFF == int.from_bytes(frame[-2:], "big"):
                trial.good("shape", 16, "start")
                trial.good("checksum", 16, frame)
                _tell_reading(trial, chip, chip["say"], frame, None, Access(False, None, frame, parts[0].start, parts[-1].end))
                used += size
                at = data.find(start, at + size)
                continue
            if all(b.sure for b in parts):
                trial.bad("the checksum is wrong")
        at = data.find(start, at + 1)
    if used < len(data) * 0.3:
        trial.bad("most of the traffic is something else")


def _degrees(text: str, side: str) -> float:
    dot = text.index(".")
    value = int(text[:dot - 2]) + float(text[dot - 2:]) / 60
    return -value if side in "SW" else value


def _finish_sentence(body: str) -> tuple[str, list[Reading]] | None:
    parts = body.split(",")
    kind = parts[0][2:]
    try:
        if kind == "GGA" and parts[2] and parts[6] not in ("", "0"):
            lat, lon = _degrees(parts[2], parts[3]), _degrees(parts[4], parts[5])
            readings = [Reading("latitude", lat, "°", "known", 5), Reading("longitude", lon, "°", "known", 5)]
            text = (f"The position is {abs(lat):.5f}° {'south' if lat < 0 else 'north'}, {abs(lon):.5f}° {'west' if lon < 0 else 'east'}, "
                    f"seen by {int(parts[7])} satellites.")
            if parts[9]:
                readings.append(Reading("altitude", float(parts[9]), "m", "known", 1))
                text = text[:-1] + f", {float(parts[9]):g} m above the sea."
            return text, readings
        if kind == "GGA":
            return "The receiver has not found its position yet.", []
        if kind == "RMC" and parts[2] == "A":
            day = parts[9]
            speed = float(parts[7] or 0) * 1.852
            return f"On 20{day[4:6]}-{day[2:4]}-{day[:2]} at {parts[1][:2]}:{parts[1][2:4]}:{parts[1][4:6]} UTC it moves at {speed:.1f} km/h.", \
                [Reading("speed", speed, "km/h", "known", 1)]
    except (ValueError, IndexError):
        return None
    return f"A position message of kind {kind}.", []


def try_nmea(trial: Trial) -> None:
    line: list[Byte] = []
    for byte in stream(trial.messages) + [Byte(10, 0, 0)]:
        if byte.value not in (10, 13) and byte.value != 0x24:
            line.append(byte)
            continue
        if line and line[0].value == 0x24:
            body = "".join(chr(b.value & 127) for b in line)[1:]
            text, star, check = body.rpartition("*")
            total = 0
            for letter in text.encode():
                total ^= letter
            try:
                right = bool(star) and len(check) == 2 and int(check, 16) == total
            except ValueError:
                right = False
            meaning = _finish_sentence(text) if right else None
            if meaning:
                trial.good("checksum", 8, text)
                trial.good("shape", 6, text[:5])
                trial.say(meaning[0], line[0].start, line[-1].end, readings=meaning[1], raw=("$" + body).encode())
            elif all(b.sure for b in line) and len(line) > 6:
                trial.bad("a line without the right checksum")
        line = [byte] if byte.value == 0x24 else []


TRIALS = {"registers": try_registers, "commands": try_commands, "memory": try_memory, "opcodes": try_opcodes, "frame": try_frame,
          "exchange": try_exchange, "screen ssd1306": try_ssd1306, "screen hd44780": try_hd44780, "frames": try_frames, "nmea": try_nmea}


# ---------------------------------------------------------------- the library and the verdict

@lru_cache(maxsize=1)
def library() -> dict[str, dict]:
    chips = {}
    for path in sorted((Path(__file__).parent / "chips").glob("*.json")):
        chip = json.loads(path.read_text(encoding="utf8"))
        chips[chip["id"]] = chip
    return chips


@dataclass
class Talker:
    """One chip in the conversation."""

    label: str
    language: str
    address: int | None
    level: str = "unknown"
    chip: str | None = None
    name: str = "unknown chip"
    what: str = ""
    why: str = ""
    also: list[str] = field(default_factory=list)
    source: dict | None = None
    note: str = ""
    sentences: list[Sentence] = field(default_factory=list)
    swapped: bool | None = None
    bits: float = 0.0


def _count(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def _hex(data: bytes, limit: int = 12) -> str:
    text = " ".join(f"{b:02X}" for b in data[:limit])
    return text + (f" … ({len(data)} bytes)" if len(data) > limit else "")


def swap(messages: list[Message]) -> list[Message]:
    return [replace(m, data=m.back or [], back=m.data) for m in messages]


def judge(messages: list[Message], medium: str, address: int | None = None) -> Talker:
    trials = []
    for chip in library().values():
        if medium not in chip:
            continue
        if medium == "i2c" and not any(address in spread(a) for a in chip["i2c"]["addresses"]):
            continue
        directions = [False]
        if medium == "spi":
            directions = [False, True] if any(m.back for m in messages) else [False] if chip["talks"] not in ("frame",) else [True]
        for swapped in directions:
            trial = Trial(chip, swap(messages) if swapped else messages, medium, swapped)
            TRIALS[chip["talks"]](trial)
            trials.append(trial)
    fitting = sorted((t for t in trials if t.fits), key=lambda t: -t.bits)
    label = f"address 0x{address:02X}" if address is not None else "the SPI chip" if medium == "spi" else "the serial talker"
    talker = Talker(label, medium, address)
    if not fitting:
        _no_match(talker, trials, messages)
        return talker

    best = fitting[0]
    rivals = [t for t in fitting[1:] if t.chip["id"] != best.chip["id"] and not (best.proven and not t.proven) and t.bits >= best.bits * 0.5]
    faint = [t for t in fitting[1:] if t.chip["id"] != best.chip["id"] and t not in rivals]
    talker.bits, talker.swapped = best.bits, best.swapped
    kinds = [k for k, v in sorted(best.points.items(), key=lambda p: (p[0] not in ("ID", "checksum"), -p[1])) if v >= 1]
    talker.why = "; ".join(WHY[k] for k in kinds[:3])
    strong = best.bits >= 12 and len(kinds) >= 2
    if best.proven and best.bits >= 12:
        talker.level = "known"
    elif strong and not rivals and "also_there" not in best.chip:
        talker.level = "likely"
    else:
        talker.level = "guess"
    talker.chip, talker.name, talker.what = best.chip["id"], best.chip["name"], best.chip["what"]
    talker.source, talker.note = best.chip["source"], best.chip.get("note", "")
    talker.also = [t.chip["name"] for t in rivals] + best.chip.get("also_there", [])
    if best.proven:
        talker.also = []
    elif faint and not talker.also and talker.level != "likely":
        talker.also = [t.chip["name"] for t in faint[:2]]
    if talker.level == "guess" and not talker.also:
        talker.why += ". But so little traffic fits many chips"

    for sentence in best.sentences:
        level = talker.level
        if level == "guess" and strong and sentence.readings and (sentence.solid or rivals and _all_agree(sentence, rivals)):
            level = "likely"
            sentence.why = (sentence.why + " Every chip that fits says the same.").strip()
        sentence.level = lowest(sentence.level, level)
        for reading in sentence.readings:
            reading.level = lowest(reading.level, level)
        talker.sentences.append(sentence)
    _add_untold(talker, messages, best)
    return talker


def _all_agree(sentence: Sentence, rivals: list[Trial]) -> bool:
    for rival in rivals:
        twins = [s for s in rival.sentences if s.end == sentence.end and s.readings]
        if not twins or [(r.quantity, r.value) for r in twins[0].readings] != [(r.quantity, r.value) for r in sentence.readings]:
            return False
    return True


def _no_match(talker: Talker, trials: list[Trial], messages: list[Message]) -> None:
    clean = [m for m in messages if m.clean and m.answered]
    reasons = []
    for trial in sorted(trials, key=lambda t: len(t.broken))[:3]:
        if trial.broken:
            reasons.append(f"not {trial.chip['name']}: {trial.broken[0]}")
    if not clean:
        talker.why = "No message arrived in one piece." if any(m.answered for m in messages) else "Nobody answers here."
    elif reasons:
        text = "; ".join(dict.fromkeys(reasons))
        talker.why = text[0].upper() + text[1:] + "."
    else:
        talker.why = "No chip file describes this address." if talker.language == "i2c" else "No chip file fits this traffic."
    if talker.language == "uart":
        _plain_serial(talker, messages)
        return
    for i, message in enumerate(messages):
        talker.sentences.append(_plain(message, messages[i - 1] if i else None))


def _add_untold(talker: Talker, messages: list[Message], best: Trial) -> None:
    """Damaged or silent messages must not vanish without a word."""
    if talker.language == "uart":
        return
    for message in messages:
        if message.clean and message.answered:
            continue
        talker.sentences.append(_plain(message, None))
    talker.sentences.sort(key=lambda s: s.start)


def _plain(message: Message, before: Message | None) -> Sentence:
    if not message.answered:
        return Sentence(f"The controller called address 0x{message.address:02X}, and nobody answered.", "known", message.start, message.end)
    if not message.clean:
        why = message.damage or "a wire was not clearly high or low"
        return Sentence("A damaged message. SNIFF does not translate it.", "unknown", message.start, message.end, why[0].upper() + why[1:] + ".",
                        raw=(message.values or message.back_values).hex(" "))
    if message.address is None:
        parts = [_hex(d) for d in (message.values, message.back_values) if d]
        return Sentence(f"One side sent {parts[0]}" + (f", the other {parts[1]}." if len(parts) > 1 else "."), "unknown", message.start, message.end,
                        raw=message.values.hex(" "))
    if message.read:
        return Sentence(f"The chip answered {_hex(message.values)}.", "unknown", message.start, message.end, raw=message.values.hex(" "))
    return Sentence(f"The controller sent {_hex(message.values)}.", "unknown", message.start, message.end, raw=message.values.hex(" "))


def _plain_serial(talker: Talker, messages: list[Message]) -> None:
    data = bytes(b.value for m in messages for b in m.data if b.sure)
    letters = sum(32 <= b < 127 or b in (9, 10, 13) for b in data) / max(len(data), 1)
    lines = ["".join(chr(b.value) if b.sure and 32 <= b.value < 127 else "�" for b in m.data).strip() for m in messages]
    if any(re.match(r"\$G[A-Z]{4},", line) for line in lines):
        gps = library()["gps"]
        talker.chip, talker.name, talker.what, talker.level = "gps", gps["name"], gps["what"], "guess"
        talker.why = "The lines begin like GPS messages, but no check number at their end is right."
        for message, line in zip(messages, lines):
            if line:
                talker.sentences.append(Sentence("A damaged GPS line. SNIFF does not translate it.", "unknown", message.start, message.end,
                                                 "Its check number does not fit its text.", raw=message.values.hex(" ")))
        return
    if len(data) >= 6 and letters > 0.9:
        talker.chip, talker.name, talker.what = "text", "Plain text", "a program writing words"
        talker.level = "known" if letters > 0.97 and len(data) >= 12 else "likely"
        talker.why = f"{letters:.0%} of the bytes are letters, digits and signs"
        for message in messages:
            text = "".join(chr(b.value) if b.sure and 32 <= b.value < 127 else "" if b.sure else "�" for b in message.data).strip()
            if text:
                level = "guess" if "�" in text or message.damage else talker.level
                why = message.damage[:1].upper() + message.damage[1:] + "." if message.damage else ""
                if message.cut:
                    text, why = "…" + text, (why + " The recording starts inside this line.").strip()
                talker.sentences.append(Sentence(f"It wrote “{text}”.", level, message.start, message.end, why,
                                                 [Reading("text", text, level=level)], message.values.hex(" ")))
        return
    heads = [m.values[:2] for m in messages if len(m.data) > 3]
    if len(heads) > 2 and len(set(heads)) == 1:
        talker.why = f"Every message starts with {_hex(heads[0])}, but no chip file knows that start."
    for message in messages:
        if message.damage:
            talker.sentences.append(_plain(message, None))
        else:
            talker.sentences.append(Sentence(f"It sent {_hex(message.values)}.", "unknown", message.start, message.end, raw=message.values.hex(" ")))
