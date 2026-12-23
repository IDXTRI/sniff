# The recorder

**This firmware has never run on a real board. It has not even been compiled with Espressif's tools, because they are not installed on the computer SNIFF was made on.** SNIFF was built and measured with simulated signals only.

| File | What it does | Tested? |
|---|---|---|
| `main/sniffrec.c`, `main/sniffrec.h` | writes the recording format | yes, on a PC: compiled with gcc, read back by SNIFF |
| `main/capture.h` | the recording loop | yes, on a PC, with a pretend clock and pretend pins |
| `receive.py` | saves a recording from the serial port | only the part that finds the recording among other bytes |
| `main/main.c` | pins, clock and serial port of a classic ESP32 | **no** |

The PC tests are in `tests/test_firmware.py`. They show that a simulated sensor, recorded by this loop, turns into the same sentences as the original, and that samples the loop was too slow for are marked as missing. They cannot show how fast a real ESP32 gets through the loop, or that `main.c` works at all.

## Before anyone connects a wire

- **Only low-voltage battery devices. Never anything connected to the wall**, also not through a charger or a USB port of a device that is plugged in.
- **Only 3.3 V signals.** Espressif's data sheet allows at most 0.3 V above the chip's own supply on an input ([ESP32 Series Datasheet v5.3](https://documentation.espressif.com/esp32_datasheet_en.pdf), table 5-3). A 5 V device can destroy the board. Some chips SNIFF knows, such as the DS1307 clock, run on 5 V.
- The grounds of both devices must be connected first.
- Only slow signals. The loop aims for 2 million samples a second. SNIFF wants at least four samples per bit, so 400 kHz I2C would be about the limit. Faster SPI is out of reach. Whether the ESP32 reaches 2 million is **not known**; if it does not, the recording says so.
- A recording lasts half a second or 8,000 changes, whichever comes first.

## Building it

With ESP-IDF 5 installed, `idf.py set-target esp32`, then `idf.py build flash` in this folder. Expect to fix things.
The wires go to GPIO 18, 19, 21, 22, 23, 25, 26 and 27. They are only ever inputs.
