# SNIFF

**S**ignals **N**ow **I**n **F**riendly **F**orm. Record the wires between the chips in a gadget, and read their conversation in plain sentences.

You don't tell SNIFF which wire is which. It works out the wires, the language (I2C, SPI or UART) and the speed, recognises the chip, and turns `F7 5E C1 C0 85 DD B0 7B 7E` into "It is 32.31 °C with 55.9% humidity, at 1086.22 hPa." Point at a sentence and its pulses light up.

![The SNIFF page: pulses on two wires flow into the sentence they mean](docs/media/page.png)

**Everything here was built and measured with simulated signals. SNIFF has never seen a recording from a real gadget.**

## Try it

You need Python 3.11 or newer. No hardware: nine simulated recordings are included.

```
git clone https://github.com/IDXTRI/sniff
cd sniff
pip install -e .
sniff page
```

| Command | What it does |
|---|---|
| `sniff page [FILE]` | opens the page, on this computer only |
| `sniff read FILE` | prints the conversation. `--json` for programs, `--html out.html` for one page that works offline |
| `sniff demo weather` | reads a simulated recording. `sniff demo` lists them all |
| `sniff demo weather --out weather.sr` | saves it, to try in PulseView |

It reads sigrok sessions (`.sr`), VCD, CSV and [its own small format](docs/FORMAT.md). A plain list of samples needs `--rate`.

It can also show what a controller draws on a small screen, taken only from the wires:

![A small screen rebuilt from the pulses, showing 24.5 C](docs/media/screen.png)

## Known is not the same as guessed

Many chips share an address, and one chip can look like another. So every sentence carries one of four marks:

| Mark | Meaning |
|---|---|
| Known | read straight from the signal, or backed by the chip's own ID or a checksum |
| Likely | fits one chip well and no other |
| Guess | fits several chips, or something had to be assumed. SNIFF says what |
| Unknown | nothing fits. You get the bytes and what they do support, and no invented meaning |

It knows 22 parts so far: weather, motion, light, dust and current sensors, clocks, memories, two kinds of screen, GPS receivers and more. Each is one file that names its public source, usually the data sheet. [Adding a chip](docs/CHIPS.md) usually needs no code.

## How good is it

The test recordings were frozen before the detector was written, with noise, jitter, crosstalk, missing samples and other flaws. None of the numbers below come from real hardware.

| 434 frozen recordings, 468 conversations | First run | Now |
|---|---|---|
| Wires, language and speed all right | 467 of 468 | 467 of 468 |
| Bytes read correctly | 29,842 of 29,953 | 29,848 of 29,953 |
| Bytes wrong without a warning | 12 | 3 |
| Measured values told as known or likely | 2,650 of 3,567 (74%) | 2,777 of 3,567 (78%) |
| Wrong values told as known or likely | 0 | 0 |
| Wrong chip names told as known or likely | 1 | 0 |
| Wrong values marked as a guess | 32 of 750 | 39 of 631 |

**The first run is the honest one for this set**, because the fixes came after seeing its mistakes. To check that they were not made to measure, 476 recordings with new random numbers were read as well: 509 of 510 conversations set up right, 78% of the values, and again no wrong value told as known or likely.

A simple rule of thumb (the busiest wire is the clock, and so on) gets 199 of the 468 right.

**Chips it has never heard of:** 70 recordings of invented chips. It never called one known or likely. In 10 it offered a wrong name as a guess, always for a chip that hides behind a popular address.

### Noise, and sigrok

[sigrok](https://sigrok.org) is the established free tool, with decoders for far more chips than SNIFF. Here its decoders were told the right wires, language and speed, and SNIFF was told nothing.

![Two charts: bytes read correctly and wrong bytes, as noise grows](docs/media/noise.svg)

- With clean signals both read everything.
- Most of SNIFF's lead comes from one step: it removes short spikes first. Give sigrok the same cleaned signal and it is level up to 0.7 V of noise.
- That cleaning hurts sigrok when a recording is slow. sigrok on the untouched signal read 100% there, and SNIFF 96%.
- At 1 V of noise SNIFF reads 67% of the bytes and tells only 20% of the values.

All tables are in [docs/results](docs/results). To make them again (about five minutes):

```
pip install -e ".[dev,compare]"
pytest
python bench/freeze.py
python bench/score.py test strangers too-slow sweep fresh --out docs/results
python bench/compare_sigrok.py test sweep --out docs/results
python bench/noise_chart.py
```

`bench/freeze.py` checks that the simulator still makes exactly the frozen recordings.

## Where it fails

- **It has only met its own simulator.** The simulator, the chip files and the detector have the same author. A misunderstanding could hide in all three. Examples printed in the data sheets are checked separately, but real wires will bring surprises.
- **Recordings that start in the middle** often miss the chip's introduction. Only 26% of the values are told as known or likely there.
- **Too few samples.** Below about four per bit it finds nothing, or now and then a conversation that is not there: in 2 of 34 such extra recordings it named a likely I2C, without any values.
- A wire that "may arrive late" is sometimes reported when it is only noisy.
- Only I2C, SPI with 8-bit words, and UART. No CAN, no 1-Wire, no USB.
- It names the chip that fits best among the 22 it knows. A relative that behaves the same will get the same name.

## The recorder

[firmware/](firmware) holds a recorder for a small ESP32 board. **It has never run on a real board.** Its recording loop and file writing were compiled and tested on a PC; the part that touches the hardware was not.

If you ever connect one: slower signals only, 3.3 V only, and **only low-voltage devices that run on a battery. Never anything connected to the wall.**

## How it works

[Design](docs/DESIGN.md), what exists already and what is different · [Decisions](docs/DECISIONS.md) · [Progress](docs/PROGRESS.md)

Files from strangers are treated as hostile: limits on size, unpacked size, number of changes and time, and the page reads them in a separate process. It listens on 127.0.0.1 only and loads nothing from the internet.

## License

[MIT](LICENSE). The fonts in `sniff/web/fonts` are Bricolage Grotesque and Atkinson Hyperlegible, under the SIL Open Font License; their license files lie next to them. sigrok's decoders are GPL, are used only by one benchmark, and are not part of SNIFF.
