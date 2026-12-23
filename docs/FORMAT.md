# The .sniff file

A recording as a list of changes. It is small, a microcontroller can write it while it records, and a file that was cut short can still be read up to the cut. The recorder and the rest of SNIFF share nothing but this page.

All numbers are little-endian. A *varint* is a number in groups of seven bits, lowest group first; every byte but the last has its top bit set.

## Header

| Bytes | Content |
|---|---|
| 0–7 | `SNIFFREC` |
| 8 | version, 1 |
| 9 | number of channels, 1 to 16 |
| 10–11 | flags; bit 0 means that samples were lost somewhere |
| 12–15 | samples per second |
| 16… | one byte per channel: the pin it was on, or 255 |

## Records

| Record | Meaning |
|---|---|
| varint *n* > 0, then the levels | the wires kept these levels for *n* samples. One byte for up to 8 channels, two for more. Bit 0 is channel 0 |
| `00 01`, then varint *n* | the recorder missed *n* samples. Time goes on |
| `00 00`, then 8 bytes and 4 bytes | the end: number of samples, then a CRC-32 (as in ZIP) of everything before the CRC |

A reader must refuse a wrong CRC and accept a missing end. `sniff/readers.py` reads the format, `sniff/writers.py` and `firmware/main/sniffrec.c` write it.
