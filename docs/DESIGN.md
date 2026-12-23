# Design

**SNIFF: Signals Now In Friendly Form.**

The chips inside a gadget talk over a few wires. SNIFF takes a recording of those wires without any labels, works out which wire is which, which language it is and how fast, and explains the conversation in sentences.

Everything here was built and measured with **simulated signals**. No real gadget has been recorded yet.

## What already exists

Looked up on 2026-12-23. These are notes from their pages, not tests of the products, except sigrok's decoders, which the benchmark runs.

| Tool | Finds the wires itself | Finds language and speed | Turns bytes into meaning | Says how sure it is |
|---|---|---|---|---|
| [sigrok / PulseView](https://sigrok.org/wiki/Protocol_decoders) | No, you assign the channels | You pick the decoder. One decoder, *Guess bitrate*, estimates a speed | **Yes, for many chips**: LM75, DS1307, ADXL345, 24xx EEPROM, SPI flash and more, once you choose the chip | Not stated |
| [Saleae Logic 2](https://docs.saleae.com/llms-mcp.txt) | Not stated | You pick the analyzer | Through extensions. A new experimental MCP server lets an AI assistant drive it | Not stated |
| [ok-home/logic_analyzer](https://github.com/ok-home/logic_analyzer) (ESP32) | No, it only records | No, it leaves that to PulseView | No | No |
| [TraceKit](https://pypi.org/project/tracekit/) | Not stated | Claims "protocol inference with automatic parameter detection". Its serial example passes the baud rate by hand | Not stated | Not stated |
| [AUTOSCOPE](https://github.com/Tamil01-star/self-configure-protocall) (hackathon prototype) | **Claims to**, for UART, I2C and SPI | **Claims to**, with speeds and SPI modes | Not stated: it shows tables of bytes | Shows confidence scores |

### What is different here

So no single piece is new. Finding the wires is claimed by AUTOSCOPE, and turning bytes into chip values is something sigrok has done for years. I did not find a tool that does the whole way in one step: **unlabelled wires in, sentences out**, with

1. the chip identified without being told, from the evidence in the recording,
2. known and guessed kept apart in every sentence, with the other chips it could be, and
3. published numbers for how often it is wrong, including on chips it has never heard of.

The search was short, so "I did not find" is all it means.

## The path of a recording

```
file or board ─► recording ─► find the wires ─► decode bytes ─► identify chips ─► sentences
 (hostile)       (edges)      (hypotheses)      (I2C/SPI/UART)   (evidence)       (levels)
```

| Part | Job | Knows nothing about |
|---|---|---|
| `sniff/readers.py` | `.sr`, VCD, CSV and SNIFF's own format, with limits | protocols |
| `sniff/recording.py` | one recording as edges per channel, plus the noise filter | protocols |
| `sniff/detect.py` | which wires, which language, which speed | chips |
| `sniff/decode.py` | bytes with their place in time, and damage marked | chips |
| `sniff/meaning.py` + `sniff/chips/*.json` | what the bytes mean | wires |
| `sniff/sim/` | makes test recordings. Never imported by the parts above | the chip files |
| `firmware/` | records on an ESP32. Shares only the file format | everything else |

### Finding the wires

Each language has a rule that random wires break quickly:

- **I2C:** the data wire may only move while the clock is low, except for START and STOP, and there are nine clock pulses per byte.
- **SPI:** the data wires change on one clock edge and rest on the other. The clock runs in groups of eight, inside a select wire's low period if there is one.
- **UART:** every edge falls on a whole number of bit times after a start bit, and the stop bit is there.

Every sensible assignment is scored, at several strengths of the noise filter, and the best ones that don't share a wire win. If nothing scores well, the answer is "I don't know".

### Naming the chip

An address is not enough: 0x48 can be an LM75, a TMP102 or an ADS1115. So each chip file is tested against the traffic, and every rule that fits is worth as many **bits** as it would be hard to meet by chance. A correct 8-bit checksum is worth 8 bits. A register number that is one of 4 allowed out of 256 is worth 6. One broken hard rule removes the chip.

| Level | Meaning |
|---|---|
| **known** | Read straight from the signal, or backed by an ID or a checksum |
| **likely** | Fits one chip file well, and no other one |
| **guess** | Fits several chips, or needs an assumption. The alternatives are shown |
| **unknown** | Nothing fits. Only the bytes are shown |

## How it is measured

Fixed before the detector was written, in this order: simulator, chip files, test set, then the detector. The git history shows it.

- **Tuning set:** the chips and flaws in the *tuning* half of `sniff/sim/scenarios.py`.
- **Test set:** other chips, extra flaws, other seeds. `bench/frozen.json` holds a SHA-256 of every recording.
- **Strangers:** invented chips that no chip file describes, some hiding behind the address of a famous chip. The right answer is "unknown".
- **Compared with:** simple rules of thumb for finding the wires, and sigrok's own decoders for the bytes. sigrok is told the right wires and speed. SNIFF is not.

The simulator and the chip files were written by the same author, so a misread datasheet could hide in both. To catch that, worked examples printed in the datasheets are checked separately, in `tests/test_datasheets.py`.

## The board

A small ESP32 can do the recording later. What it can and cannot do:

- **3.3 V signals only.** A 5 V signal can damage it.
- **Only low-voltage devices running from a battery.** Never open, probe or connect anything that is plugged into the wall.
- **Slow signals only.** See `firmware/README.md` for the numbers.

The recording loop and the file writing were compiled and tested on a PC. The part that touches the hardware was not. **The firmware has never run on a real board.**
