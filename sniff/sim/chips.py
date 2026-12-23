"""Pretend chips. Each one holds a short conversation and writes down what it meant.

Written from the datasheets and on purpose without looking at the chip files,
so that a mistake in one is not repeated in the other.
"""

from __future__ import annotations


import struct

import numpy as np

from .font import FONT
from .wires import I2C, SPI, UART, Bus


def crc8(data: bytes, value: int = 0xFF, polynomial: int = 0x31) -> int:
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = (value << 1 ^ polynomial) & 0xFF if value & 0x80 else value << 1 & 0xFF
    return value


def pick(rng, low: float, high: float) -> float:
    return float(rng.uniform(low, high))


def rest(bus: Bus) -> None:
    bus.wait(pick(bus.rng, 12, 60) * bus.bit)


def bcd(value: int) -> int:
    return value // 10 << 4 | value % 10


# ---------------------------------------------------------------- I2C sensors

def lm75(bus: I2C, polls: int = 5) -> None:
    address = 0x48 + int(bus.rng.integers(8))
    if bus.rng.random() < 0.6:
        bus.write(address, bytes([0x01, 0x00]))
        rest(bus)
    base = pick(bus.rng, -20, 90)
    for _ in range(polls):
        count = round((base + pick(bus.rng, -1, 1)) * 8)
        begin = bus.now
        bus.ask(address, b"\x00", struct.pack(">h", count << 5))
        bus.event("temperature", count / 8, "°C", "lm75", (begin, bus.now))
        rest(bus)


def tmp102(bus: I2C, polls: int = 5) -> None:
    address = 0x48 + int(bus.rng.integers(4))
    bus.write(address, bytes([0x01, 0x60, 0xA0]))
    rest(bus)
    base = pick(bus.rng, -20, 90)
    for _ in range(polls):
        count = round((base + pick(bus.rng, -1, 1)) * 16)
        begin = bus.now
        bus.ask(address, b"\x00", struct.pack(">h", count << 4))
        bus.event("temperature", count / 16, "°C", "tmp102", (begin, bus.now))
        rest(bus)


def mcp9808(bus: I2C, polls: int = 5) -> None:
    address = 0x18 + int(bus.rng.integers(8))
    bus.ask(address, b"\x06", b"\x00\x54")
    rest(bus)
    bus.ask(address, b"\x07", b"\x04\x00")
    rest(bus)
    base = pick(bus.rng, -20, 90)
    for _ in range(polls):
        count = round((base + pick(bus.rng, -1, 1)) * 16)
        word = count & 0x1FFF
        begin = bus.now
        bus.ask(address, b"\x05", struct.pack(">H", word))
        bus.event("temperature", count / 16, "°C", "mcp9808", (begin, bus.now))
        rest(bus)


def sht3x(bus: I2C, polls: int = 5) -> None:
    address = 0x44 + int(bus.rng.integers(2))
    for _ in range(polls):
        raw_t, raw_h = int(bus.rng.integers(20000, 40000)), int(bus.rng.integers(8000, 60000))
        bus.write(address, bytes([0x24, 0x00]))
        rest(bus)
        t, h = struct.pack(">H", raw_t), struct.pack(">H", raw_h)
        begin = bus.now
        bus.read(address, t + bytes([crc8(t)]) + h + bytes([crc8(h)]))
        bus.event("temperature", -45 + 175 * raw_t / 65535, "°C", "sht3x", (begin, bus.now))
        bus.event("humidity", 100 * raw_h / 65535, "%", "sht3x", (begin, bus.now))
        rest(bus)


def aht20(bus: I2C, polls: int = 4) -> None:
    for _ in range(polls):
        raw_h, raw_t = int(bus.rng.integers(100000, 1000000)), int(bus.rng.integers(260000, 600000))
        bus.write(0x38, bytes([0xAC, 0x33, 0x00]))
        rest(bus)
        body = bytes([0x1C, raw_h >> 12, raw_h >> 4 & 0xFF, (raw_h & 15) << 4 | raw_t >> 16, raw_t >> 8 & 0xFF, raw_t & 0xFF])
        begin = bus.now
        bus.read(0x38, body + bytes([crc8(body)]))
        bus.event("temperature", raw_t / 2 ** 20 * 200 - 50, "°C", "aht20", (begin, bus.now))
        bus.event("humidity", raw_h / 2 ** 20 * 100, "%", "aht20", (begin, bus.now))
        rest(bus)


def bh1750(bus: I2C, polls: int = 5) -> None:
    address = 0x5C if bus.rng.random() < 0.4 else 0x23
    bus.write(address, b"\x01")
    rest(bus)
    bus.write(address, b"\x10")
    rest(bus)
    base = pick(bus.rng, 10, 20000)
    for _ in range(polls):
        count = int(base * pick(bus.rng, 0.9, 1.1))
        begin = bus.now
        bus.read(address, struct.pack(">H", count))
        bus.event("light", count / 1.2, "lx", "bh1750", (begin, bus.now))
        rest(bus)


def mpu6050(bus: I2C, polls: int = 4) -> None:
    address = 0x68 + int(bus.rng.integers(2))
    bus.ask(address, b"\x75", b"\x68")
    rest(bus)
    bus.write(address, b"\x6b\x00")
    rest(bus)
    accel, gyro = 0, 0
    if bus.rng.random() < 0.7:
        gyro, accel = int(bus.rng.integers(4)), int(bus.rng.integers(4))
        bus.write(address, bytes([0x1B, gyro << 3]))
        rest(bus)
        bus.write(address, bytes([0x1C, accel << 3]))
        rest(bus)
    for _ in range(polls):
        raw = [int(v) for v in bus.rng.integers(-12000, 12000, 3)]
        raw_t = int(bus.rng.integers(-7000, 1500))
        spin = [int(v) for v in bus.rng.integers(-9000, 9000, 3)]
        begin = bus.now
        bus.ask(address, b"\x3b", struct.pack(">7h", *raw, raw_t, *spin))
        span = (begin, bus.now)
        for axis, value in zip("xyz", raw):
            bus.event(f"acceleration {axis}", value / (16384 >> accel), "g", "mpu6050", span)
        bus.event("temperature", raw_t / 340 + 36.53, "°C", "mpu6050", span)
        for axis, value in zip("xyz", spin):
            bus.event(f"rotation {axis}", value / [131, 65.5, 32.8, 16.4][gyro], "°/s", "mpu6050", span)
        rest(bus)


def ds1307(bus: I2C, polls: int = 3) -> None:
    hour, minute, second = (int(bus.rng.integers(n)) for n in (24, 60, 55))
    day, month, year = int(bus.rng.integers(1, 29)), int(bus.rng.integers(1, 13)), int(bus.rng.integers(20, 40))
    for i in range(polls):
        now = second + i
        begin = bus.now
        bus.ask(0x68, b"\x00", bytes([bcd(now), bcd(minute), bcd(hour), int(bus.rng.integers(1, 8)), bcd(day), bcd(month), bcd(year)]))
        bus.event("clock", f"20{year:02}-{month:02}-{day:02} {hour:02}:{minute:02}:{now:02}", "", "ds1307", (begin, bus.now))
        rest(bus)


def lis3dh_i2c(bus: I2C, polls: int = 5) -> None:
    address = 0x18 + int(bus.rng.integers(2))
    bus.ask(address, b"\x0f", b"\x33")
    rest(bus)
    bus.write(address, b"\x20\x57")
    rest(bus)
    scale = int(bus.rng.integers(4))
    bus.write(address, bytes([0x23, scale << 4 | 0x08]))
    rest(bus)
    for _ in range(polls):
        raw = [int(v) for v in bus.rng.integers(-1500, 1500, 3)]
        begin = bus.now
        bus.ask(address, b"\xa8", struct.pack("<3h", *(v << 4 for v in raw)))
        for axis, value in zip("xyz", raw):
            bus.event(f"acceleration {axis}", value * [1, 2, 4, 12][scale] / 1000, "g", "lis3dh", (begin, bus.now))
        rest(bus)


CALIBRATION = dict(T1=27504, T2=26435, T3=-1000, P1=36477, P2=-10685, P3=3024, P4=2855, P5=140, P6=-7, P7=15500,
                   P8=-14600, P9=6000, H1=75, H2=361, H3=0, H4=340, H5=50, H6=30)


def bosch_float(cal: dict, adc_t: int, adc_p: int, adc_h: int | None) -> tuple[float, float, float | None]:
    """The floating-point version from the datasheet's appendix. SNIFF uses the whole-number one."""
    a = (adc_t / 16384.0 - cal["T1"] / 1024.0) * cal["T2"]
    b = (adc_t / 131072.0 - cal["T1"] / 8192.0) ** 2 * cal["T3"]
    fine = a + b
    v1 = fine / 2.0 - 64000.0
    v2 = v1 * v1 * cal["P6"] / 32768.0 + v1 * cal["P5"] * 2.0
    v2 = v2 / 4.0 + cal["P4"] * 65536.0
    v1 = (cal["P3"] * v1 * v1 / 524288.0 + cal["P2"] * v1) / 524288.0
    v1 = (1.0 + v1 / 32768.0) * cal["P1"]
    p = (1048576.0 - adc_p - v2 / 4096.0) * 6250.0 / v1
    p += (cal["P9"] * p * p / 2147483648.0 + p * cal["P8"] / 32768.0 + cal["P7"]) / 16.0
    humidity = None
    if adc_h is not None:
        h = fine - 76800.0
        h = (adc_h - (cal["H4"] * 64.0 + cal["H5"] / 16384.0 * h)) * (
            cal["H2"] / 65536.0 * (1.0 + cal["H6"] / 67108864.0 * h * (1.0 + cal["H3"] / 67108864.0 * h)))
        humidity = min(100.0, max(0.0, h * (1.0 - cal["H1"] * h / 524288.0)))
    return fine / 5120.0, p / 100.0, humidity


def _bosch(bus, exchange, chip: str, polls: int) -> None:
    rng = bus.rng
    cal = {k: int(v * pick(rng, 0.98, 1.02)) for k, v in CALIBRATION.items()}
    humid = chip == "bme280"
    exchange.read(0xD0, bytes([0x60 if humid else 0x58]))
    first = struct.pack("<Hhh", cal["T1"], cal["T2"], cal["T3"]) + struct.pack("<H8h", *(cal[f"P{i}"] for i in range(1, 10)))
    exchange.read(0x88, first + (bytes([0, cal["H1"]]) if humid else b""))
    if humid:
        exchange.read(0xE1, struct.pack("<hB", cal["H2"], cal["H3"]) + bytes([
            cal["H4"] >> 4, (cal["H5"] & 15) << 4 | cal["H4"] & 15, cal["H5"] >> 4, cal["H6"]]))
        exchange.write(0xF2, b"\x01")
    exchange.write(0xF4, b"\x27")
    for _ in range(polls):
        adc_t, adc_p, adc_h = int(rng.integers(480000, 560000)), int(rng.integers(380000, 450000)), int(rng.integers(24000, 36000))
        raw = b"".join((v << 4).to_bytes(3, "big") for v in (adc_p, adc_t)) + (struct.pack(">H", adc_h) if humid else b"")
        begin = bus.now
        exchange.read(0xF7, raw)
        t, p, h = bosch_float(cal, adc_t, adc_p, adc_h if humid else None)
        bus.event("temperature", t, "°C", chip, (begin, bus.now))
        bus.event("pressure", p, "hPa", chip, (begin, bus.now))
        if humid:
            bus.event("humidity", h, "%", chip, (begin, bus.now))


class OverI2C:
    def __init__(self, bus: I2C, address: int):
        self.bus, self.address = bus, address

    def read(self, register: int, data: bytes) -> None:
        self.bus.ask(self.address, bytes([register]), data)
        rest(self.bus)

    def write(self, register: int, data: bytes) -> None:
        self.bus.write(self.address, bytes([register]) + data)
        rest(self.bus)


class OverSPI:
    """Bosch style: the top bit of the register number says read or write."""

    def __init__(self, bus: SPI):
        self.bus = bus

    def read(self, register: int, data: bytes) -> None:
        self.bus.transfer(bytes([register | 0x80]) + bytes(len(data)), b"\xff" + data)
        rest(self.bus)

    def write(self, register: int, data: bytes) -> None:
        self.bus.transfer(bytes([register & 0x7F]) + data, b"\xff" * (1 + len(data)))
        rest(self.bus)


def bmp280_i2c(bus: I2C, polls: int = 4) -> None:
    _bosch(bus, OverI2C(bus, 0x76 + int(bus.rng.integers(2))), "bmp280", polls)


def bme280_i2c(bus: I2C, polls: int = 4) -> None:
    _bosch(bus, OverI2C(bus, 0x76 + int(bus.rng.integers(2))), "bme280", polls)


def bmp280_spi(bus: SPI, polls: int = 4) -> None:
    _bosch(bus, OverSPI(bus), "bmp280", polls)


def ads1115(bus: I2C, polls: int = 5) -> None:
    address = 0x48 + int(bus.rng.integers(4))
    gain = int(bus.rng.integers(6))
    full = [6.144, 4.096, 2.048, 1.024, 0.512, 0.256][gain]
    for i in range(polls):
        config = 0x8000 | (4 + i % 4) << 12 | gain << 9 | 0x0100 | 0x0083
        bus.write(address, b"\x01" + struct.pack(">H", config))
        rest(bus)
        raw = int(bus.rng.integers(300, 32000))
        begin = bus.now
        bus.ask(address, b"\x00", struct.pack(">h", raw))
        bus.event("voltage", raw * full / 32768, "V", "ads1115", (begin, bus.now))
        rest(bus)


def ina219(bus: I2C, polls: int = 4) -> None:
    address = 0x40 + int(bus.rng.integers(16))
    bus.write(address, b"\x00\x39\x9f")
    rest(bus)
    for _ in range(polls):
        shunt, volts = int(bus.rng.integers(50, 20000)), int(bus.rng.integers(800, 4000))
        begin = bus.now
        bus.ask(address, b"\x01", struct.pack(">h", shunt))
        bus.event("shunt voltage", shunt * 0.01, "mV", "ina219", (begin, bus.now))
        rest(bus)
        begin = bus.now
        bus.ask(address, b"\x02", struct.pack(">H", volts << 3 | 2))
        bus.event("voltage", volts * 0.004, "V", "ina219", (begin, bus.now))
        rest(bus)


def eeprom(bus: I2C, polls: int = 3) -> None:
    address = 0x50 + int(bus.rng.integers(8))
    words = [b"serial A7-4410", b"boot count 17", b"wifi:home", b"unit=metric", b"\x01\x02\x03\x04\x05\x06\x07\x08"]
    for i in range(polls):
        data = words[int(bus.rng.integers(len(words)))]
        at = int(bus.rng.integers(0, 120)) * 32
        begin = bus.now
        if i % 2 == 0:
            bus.write(address, struct.pack(">H", at) + data)
            bus.event("stored", [at, data.hex()], "", "at24c", (begin, bus.now))
        else:
            bus.ask(address, struct.pack(">H", at), data)
            bus.event("fetched", [at, data.hex()], "", "at24c", (begin, bus.now))
        rest(bus)


# ---------------------------------------------------------------- I2C screens

SCREEN_WORDS = ["24.5 C", "HELLO", "BAT 81%", "12:45", "DOOR OPEN", "RUN 3 KM", "OK"]


def draw(word: str, scale: int = 2) -> np.ndarray:
    """128 x 64 picture with one word, one cell per pixel."""
    picture = np.zeros((64, 128), dtype=np.uint8)
    x = (128 - len(word) * 6 * scale) // 2
    for letter in word:
        for column, bits in enumerate(FONT[letter]):
            for row in range(7):
                if bits >> row & 1:
                    picture[24 + row * scale:24 + (row + 1) * scale, x + column * scale:x + (column + 1) * scale] = 1
        x += 6 * scale
    return picture


def ssd1306(bus: I2C, polls: int = 1) -> None:
    address = 0x3C + int(bus.rng.integers(2))
    setup = bytes([0xAE, 0xD5, 0x80, 0xA8, 0x3F, 0xD3, 0x00, 0x40, 0x8D, 0x14, 0x20, 0x00, 0xA1, 0xC8, 0xDA, 0x12,
                   0x81, 0xCF, 0xD9, 0xF1, 0xDB, 0x40, 0xA4, 0xA6, 0xAF])
    bus.write(address, b"\x00" + setup)
    rest(bus)
    word = SCREEN_WORDS[int(bus.rng.integers(len(SCREEN_WORDS)))]
    picture = draw(word)
    begin = bus.now
    bus.write(address, bytes([0x00, 0x21, 0, 127, 0x22, 2, 5]))
    pages = [np.packbits(picture[p * 8:p * 8 + 8], axis=0, bitorder="little")[0] for p in range(2, 6)]
    data = b"".join(p.tobytes() for p in pages)
    for i in range(0, len(data), 32):
        bus.write(address, b"\x40" + data[i:i + 32])
    bus.event("screen", ["".join(map(str, row)) for row in picture[16:48]], "", "ssd1306", (begin, bus.now))


def lcd_backpack(bus: I2C, polls: int = 1) -> None:
    """HD44780 text screen behind a PCF8574. P0 RS, P1 RW, P2 E, P3 light, P4-P7 data."""
    address = 0x20 + int(bus.rng.integers(8))

    def nibble(value: int, text: bool) -> None:
        base = value << 4 | 0x08 | text
        bus.write(address, bytes([base | 0x04, base]))

    def send(value: int, text: bool = False) -> None:
        nibble(value >> 4, text)
        nibble(value & 15, text)

    for value in (3, 3, 3, 2):
        nibble(value, False)
    for value in (0x28, 0x0C, 0x06, 0x01):
        send(value)
    rest(bus)
    begin = bus.now
    words = ["Temp 24.5 C", "Tank 60%", "Hello Sara", "Ready", "Zone 2 on"]
    word = words[int(bus.rng.integers(len(words)))]
    send(0x80)
    for letter in word:
        send(ord(letter), True)
    bus.event("screen text", word, "", "lcd", (begin, bus.now))


# ---------------------------------------------------------------- SPI

def flash(bus: SPI, polls: int = 3) -> None:
    bus.transfer(b"\x9f\0\0\0", b"\xff\xef\x40\x18")
    bus.event("memory name", "W25Q128", "", "w25q")
    rest(bus)
    for _ in range(polls):
        at = int(bus.rng.integers(0, 2 ** 24 - 64))
        data = [b"CONFIG v2", b"\x89PNG\r\n\x1a\n", b"name=sensor-7", bytes(bus.rng.integers(0, 256, 12, dtype=np.uint8))][int(bus.rng.integers(4))]
        head = at.to_bytes(3, "big")
        if bus.rng.random() < 0.6:
            bus.transfer(b"\x03" + head + bytes(len(data)), b"\xff" * 4 + data)
            bus.event("fetched", [at, data.hex()], "", "w25q")
        else:
            bus.transfer(b"\x06", b"\xff")
            rest(bus)
            bus.transfer(b"\x02" + head + data, b"\xff" * (4 + len(data)))
            bus.event("stored", [at, data.hex()], "", "w25q")
            rest(bus)
            bus.transfer(b"\x05\x00", b"\xff\x03")
            rest(bus)
            bus.transfer(b"\x05\x00", b"\xff\x00")
        rest(bus)


def max31855(bus: SPI, polls: int = 6) -> None:
    hot, cold = pick(bus.rng, 0, 900), pick(bus.rng, 5, 50)
    for _ in range(polls):
        a, b = round((hot + pick(bus.rng, -3, 3)) * 4), round((cold + pick(bus.rng, -0.5, 0.5)) * 16)
        bus.transfer(b"\0" * 4, struct.pack(">I", (a & 0x3FFF) << 18 | (b & 0xFFF) << 4))
        bus.event("temperature", a / 4, "°C", "max31855")
        bus.event("board temperature", b / 16, "°C", "max31855")
        rest(bus)


def mcp3008(bus: SPI, polls: int = 8) -> None:
    for i in range(polls):
        value = int(bus.rng.integers(5, 1019))
        channel = i % 8
        bus.transfer(bytes([0x01, 0x80 | channel << 4, 0x00]), bytes([0xFF, 0xF8 | value >> 8, value & 0xFF]))
        bus.event(f"input {channel}", value, "of 1023", "mcp3008")
        rest(bus)


def adxl345_spi(bus: SPI, polls: int = 5) -> None:
    bus.transfer(b"\x80\x00", b"\x00\xe5")
    rest(bus)
    scale = int(bus.rng.integers(4))
    bus.transfer(bytes([0x31, 0x08 | scale]), b"\0\0")
    rest(bus)
    bus.transfer(b"\x2d\x08", b"\0\0")
    rest(bus)
    for _ in range(polls):
        raw = [int(v) for v in bus.rng.integers(-250 << scale, 250 << scale, 3)]
        bus.transfer(b"\xf2" + bytes(6), b"\0" + struct.pack("<3h", *raw))
        for axis, value in zip("xyz", raw):
            bus.event(f"acceleration {axis}", value * 0.0039, "g", "adxl345")
        rest(bus)


def lis3dh_spi(bus: SPI, polls: int = 5) -> None:
    bus.transfer(b"\x8f\x00", b"\xff\x33")
    rest(bus)
    scale = int(bus.rng.integers(4))
    bus.transfer(b"\x20\x57", b"\xff\xff")
    rest(bus)
    bus.transfer(bytes([0x23, scale << 4 | 0x08]), b"\xff\xff")
    rest(bus)
    for _ in range(polls):
        raw = [int(v) for v in bus.rng.integers(-1500, 1500, 3)]
        bus.transfer(b"\xe8" + bytes(6), b"\xff" + struct.pack("<3h", *(v << 4 for v in raw)))
        for axis, value in zip("xyz", raw):
            bus.event(f"acceleration {axis}", value * [1, 2, 4, 12][scale] / 1000, "g", "lis3dh")
        rest(bus)


# ---------------------------------------------------------------- UART

def talk(bus: UART, polls: int = 3) -> None:
    lines = ["boot ok, firmware 1.4.2\r\n", "wifi connected, rssi -61\r\n", "temp=24.5 hum=41\r\n", "sleeping 30 s\r\n",
             "AT+GMR\r\n", "battery 3.92 V\r\n", "[warn] retry 2 of 5\r\n"]
    for _ in range(polls):
        line = lines[int(bus.rng.integers(len(lines)))]
        span = bus.send(line.encode())
        bus.event("text", line.strip(), "", "text", span)
        bus.wait(40 * bus.bit)


def nmea(body: str) -> bytes:
    total = 0
    for letter in body.encode():
        total ^= letter
    return f"${body}*{total:02X}\r\n".encode()


def gps(bus: UART, polls: int = 2) -> None:
    lat, lon = pick(bus.rng, -80, 80), pick(bus.rng, -179, 179)
    second = int(bus.rng.integers(50))
    for i in range(polls):
        def angle(value: float, digits: int) -> str:
            value = abs(value)
            minutes = round((value % 1) * 60, 4)
            return f"{int(value):0{digits}}{minutes:07.4f}"
        ns, ew = "N" if lat > 0 else "S", "E" if lon > 0 else "W"
        clock, satellites, height = f"0812{second + i:02}.00", int(bus.rng.integers(4, 13)), round(pick(bus.rng, 2, 900), 1)
        text = f"GPGGA,{clock},{angle(lat, 2)},{ns},{angle(lon, 3)},{ew},1,{satellites:02},0.9,{height},M,-21.3,M,,"
        span = bus.send(nmea(text))
        bus.event("latitude", lat, "°", "gps", span)
        bus.event("longitude", lon, "°", "gps", span)
        bus.event("altitude", height, "m", "gps", span)
        bus.wait(60 * bus.bit)


def pms5003(bus: UART, polls: int = 3) -> None:
    for _ in range(polls):
        small = sorted(int(v) for v in bus.rng.integers(1, 180, 3))
        counts = sorted((int(v) for v in bus.rng.integers(0, 9000, 6)), reverse=True)
        body = struct.pack(">HH13H", 0x424D, 28, *small, *small, *counts, 0x9700)
        span = bus.send(body + struct.pack(">H", sum(body)))
        for name, value in zip(("PM1.0", "PM2.5", "PM10"), small):
            bus.event(name, value, "µg/m³", "pms5003", span)
        bus.wait(80 * bus.bit)


# ---------------------------------------------------------------- strangers: no chip file describes these

def _noise_bytes(rng, count: int) -> bytes:
    return bytes(rng.integers(0, 256, count, dtype=np.uint8))


def stranger_wide(bus: I2C, polls: int = 6) -> None:
    """16-bit register numbers at an address nobody in the library uses."""
    for _ in range(polls):
        bus.ask(0x29, struct.pack(">H", int(bus.rng.integers(0x40, 0x200))), _noise_bytes(bus.rng, int(bus.rng.integers(1, 7))))
        rest(bus)


def _stranger_at(address: int, longest: int):
    def chip(bus: I2C, polls: int = 6) -> None:
        for _ in range(polls):
            register = int(bus.rng.integers(0, 256))
            if bus.rng.random() < 0.3:
                bus.write(address, bytes([register]) + _noise_bytes(bus.rng, int(bus.rng.integers(1, 3))))
            else:
                bus.ask(address, bytes([register]), _noise_bytes(bus.rng, int(bus.rng.integers(1, longest))))
            rest(bus)
    return chip


def twin_48(bus: I2C, polls: int = 6) -> None:
    """The hardest one: a chip that looks like a thermometer in address, register numbers and length."""
    for _ in range(polls):
        bus.ask(0x48, bytes([int(bus.rng.integers(0, 4))]), _noise_bytes(bus.rng, 2))
        rest(bus)


stranger_48 = _stranger_at(0x48, 4)
stranger_68 = _stranger_at(0x68, 9)
stranger_76 = _stranger_at(0x76, 7)
stranger_3c = _stranger_at(0x3C, 3)
stranger_1d = _stranger_at(0x1D, 7)


def small_eeprom(bus: I2C, polls: int = 5) -> None:
    """A real kind of chip, left out on purpose: memory with one address byte, not two."""
    address = 0x50
    for i in range(polls):
        at, data = int(bus.rng.integers(0, 30)) * 8, _noise_bytes(bus.rng, 6)
        if i % 2:
            bus.write(address, bytes([at]) + data)
        else:
            bus.ask(address, bytes([at]), data)
        rest(bus)


def stranger_spi(bus: SPI, polls: int = 7) -> None:
    for _ in range(polls):
        size = int(bus.rng.integers(2, 6))
        bus.transfer(bytes([int(bus.rng.integers(0x40, 0x7F))]) + _noise_bytes(bus.rng, size), _noise_bytes(bus.rng, size + 1))
        rest(bus)


def stranger_uart(bus: UART, polls: int = 6) -> None:
    for _ in range(polls):
        body = bytes([0xAA, 8]) + _noise_bytes(bus.rng, 8)
        bus.send(body + bytes([sum(body) & 0x7F]))
        bus.wait(50 * bus.bit)
