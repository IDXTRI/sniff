# Adding a chip

A chip is one JSON file in `sniff/chips/`. For most chips you need the data sheet, half an hour and no Python.

1. Copy the file that is closest to your chip.
2. Fill it in from the data sheet. Write only what you read there.
3. Run `sniff read` on a recording, and `pytest`.

## Every file

| Key | Content |
|---|---|
| `id`, `name`, `what` | file name, chip name, and what it is in a few plain words ("temperature sensor") |
| `source` | `title`, `revision`, `url` and `where` (tables or pages). Required. Anyone must be able to check your numbers |
| `note` | what a reader should know, for example that it runs on 5 V |
| `i2c` | `addresses` and `max_hz` |
| `spi` | `modes`, `max_hz`, and `read_bit` if one bit of the first byte means "read" |
| `uart` | usual `baud` rates |
| `talks` | the way it speaks, see below |

| `talks` | For chips that… | Example |
|---|---|---|
| `registers` | have numbered registers | `lm75.json`, `adxl345.json` |
| `commands` | get a command and answer it, often with a checksum | `sht3x.json` |
| `exchange` | send and receive at the same time | `mcp3008.json` |
| `frame` | send one fixed block | `max31855.json` |
| `frames` | keep sending blocks over UART | `pms5003.json` |
| `memory`, `opcodes`, `nmea`, `screen …` | are memories, GPS receivers and screens. These have their own code | `at24c.json`, `w25q.json` |

Something else needs a new `try_…` function in `sniff/meaning.py`.

## Rules are evidence

SNIFF tests every chip file against the traffic. The more a rule would be hard to meet by chance, the more it counts.

| Key | Meaning |
|---|---|
| `id` | the fixed value of an ID register. The strongest evidence, with checksums |
| `checks` | checksums inside an answer |
| `zero` | bits that must be 0. **If one is not, the chip is ruled out**, so only use it when the data sheet is certain |
| `zero_usually` | bits that should be 0. Breaking it only counts against the chip |
| `access` | `r`, `w` or `rw` |
| `range` | what the chip can measure. A value outside rules it out |

## From bytes to a sentence

```json
{"at": "0x00", "length": 2, "say": "It is {temperature}.", "fields": [
  {"quantity": "temperature", "unit": "°C", "bits": [15, 5], "signed": true, "scale": 0.125, "digits": 3, "range": [-55, 128]}]}
```

- `bytes`: first byte and how many. `bits`: highest and lowest bit. `order`: `"little"` if the low byte comes first.
- The value is `raw × scale + offset`, shown with `digits` decimals.
- `scale_from`: the scale depends on a setting. Name the register, the bits, the map, and in `assume` what SNIFF should admit when the recording does not show the setting. Such values are marked as a guess.

## Check it

If the data sheet prints worked examples, add them to `tests/test_datasheets.py`. That is the only check that does not depend on your own reading of the tables.
