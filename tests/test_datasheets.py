"""Worked examples printed in the data sheets, checked against the chip files.

The simulator and the chip files have the same author, so agreeing with each
other proves little. These numbers come from the chip makers.
"""

import struct

import pytest
from helpers import i2c, spi, uart, values

from sniff.meaning import checksum8, judge, library


@pytest.mark.parametrize("word, degrees", [(0x3F8, 127.0), (0x001, 0.125), (0x7FF, -0.125), (0x649, -54.875)])
def test_lm75b_table_10(word, degrees):
    talker = judge(i2c(0x4F, ("w", b"\x01\x00"), ("w", b"\x00"), ("+r", struct.pack(">H", word << 5))), "i2c", 0x4F)
    assert values(talker, "temperature") == [degrees]


@pytest.mark.parametrize("word, degrees", [(0x7FF, 127.9375), (0x190, 25.0), (0xC90, -55.0)])
def test_tmp102_temperature_table(word, degrees):
    talker = judge(i2c(0x48, ("w", b"\x01\x60\xa0"), ("w", b"\x00"), ("+r", struct.pack(">H", word << 4))), "i2c", 0x48)
    assert talker.name == "TMP102"
    assert values(talker, "temperature") == [degrees]


def test_sht3x_checksum_of_table_19():
    rule = library()["sht3x"]["answers"]["climate"]["checks"][0]
    assert checksum8(b"\xbe\xef", rule) == 0x92


def test_bh1750_example_on_page_7():
    talker = judge(i2c(0x23, ("w", b"\x10"), ("r", b"\x83\x90")), "i2c", 0x23)
    assert round(values(talker, "light")[0]) == 28067


def test_bmp280_sample_calculation_on_page_23():
    numbers = struct.pack("<Hhh", 27504, 26435, -1000) + struct.pack("<H8h", 36477, -10685, 3024, 2855, 140, -7, 15500, -14600, 6000)
    raw = (415148 << 4).to_bytes(3, "big") + (519888 << 4).to_bytes(3, "big")
    talker = judge(i2c(0x76, ("w", b"\xd0"), ("+r", b"\x58"), ("w", b"\x88"), ("+r", numbers), ("w", b"\xf7"), ("+r", raw)), "i2c", 0x76)
    assert talker.level == "known"
    assert values(talker, "temperature") == [25.08]
    assert values(talker, "pressure")[0] == pytest.approx(1006.5327, abs=0.01)


def test_without_correction_numbers_there_is_no_temperature():
    talker = judge(i2c(0x76, ("w", b"\xd0"), ("+r", b"\x58"), ("w", b"\xf7"), ("+r", b"\x65\x5a\xc0\x7e\xed\x00")), "i2c", 0x76)
    assert values(talker, "temperature") == []
    assert any("correction numbers were not read" in s.text for s in talker.sentences)


HOT = {1600.0: 0b01100100000000, 1000.0: 0b00111110100000, 100.75: 0b00000110010011, 25.0: 0b00000001100100, -0.25: 0b11111111111111,
       -1.0: 0b11111111111100, -250.0: 0b11110000011000}
COLD = {127.0: 0b011111110000, 100.5625: 0b011001001001, 25.0: 0b000110010000, -0.0625: 0b111111111111, -20.0: 0b111011000000, -55.0: 0b110010010000}


def test_max31855_tables_4_and_5():
    pairs = [(h, c) for h, c in zip(HOT, list(COLD) + [25.0])]
    words = [(b"\0" * 4, struct.pack(">I", HOT[h] << 18 | COLD[c] << 4)) for h, c in pairs]
    talker = judge(spi(*words), "spi")
    assert talker.name == "MAX31855"
    assert values(talker, "temperature") == [h for h, _ in pairs]
    assert values(talker, "board temperature") == [c for _, c in pairs]


def test_ina219_table_of_the_worked_example():
    talker = judge(i2c(0x40, ("w", b"\x00\x39\x9f"), ("w", b"\x01"), ("+r", b"\x07\xd0"), ("w", b"\x02"), ("+r", b"\x5d\x98")), "i2c", 0x40)
    assert values(talker, "shunt voltage") == [20.0]
    assert values(talker, "voltage")[0] == pytest.approx(11.98)


@pytest.mark.parametrize("word, millivolts", [(0x8300, -320), (0xC180, -160), (0xE0C0, -80), (0xF060, -40)])
def test_ina219_negative_shunt_voltages(word, millivolts):
    talker = judge(i2c(0x40, ("w", b"\x00\x39\x9f"), ("w", b"\x01"), ("+r", struct.pack(">H", word))), "i2c", 0x40)
    assert values(talker, "shunt voltage") == [millivolts]


def test_mcp9808_ids_and_a_freezing_day():
    # 0x1E70 is -25 degrees: the flag bits are ignored, the sign bit is not
    talker = judge(i2c(0x18, ("w", b"\x06"), ("+r", b"\x00\x54"), ("w", b"\x07"), ("+r", b"\x04\x00"), ("w", b"\x05"), ("+r", b"\xfe\x70")), "i2c", 0x18)
    assert talker.level == "known"
    assert values(talker, "temperature") == [-25.0]


def test_nmea_examples():
    text = b"$GNGGA,001043.00,4404.14036,N,12118.85961,W,1,12,0.98,1113.0,M,-21.3,M*47\r\n$GNRMC,001031.00,A,4404.13993,N,12118.86023,W,0.146,,100117,,,A*7B\r\n"
    talker = judge(uart(text), "uart")
    assert talker.level == "known"
    assert values(talker, "latitude")[0] == pytest.approx(44 + 4.14036 / 60)
    assert values(talker, "longitude")[0] == pytest.approx(-(121 + 18.85961 / 60))
    assert "2017-01-10" in talker.sentences[1].text


def test_w25q_ids():
    talker = judge(spi((b"\x9f\0\0\0", b"\xff\xef\x40\x18"), (b"\x05\0", b"\xff\x01")), "spi")
    assert (talker.name, talker.level) == ("W25Q128", "known")
    assert "still busy" in talker.sentences[1].text


def test_every_chip_file_names_its_source():
    for chip in library().values():
        assert chip["source"]["title"] and chip["source"]["url"].startswith("https://"), chip["id"]
