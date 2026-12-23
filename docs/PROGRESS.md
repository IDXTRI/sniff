# Progress

## 2026-12-24: first version

Works, with simulated signals:
- Finds the wires, the language and the speed for I2C, SPI and UART, also two conversations at once
- 22 chips, told in sentences, with four levels of certainty
- Reads sigrok, VCD, CSV and its own format, with limits against hostile files
- The page, one-file reports, and the command line
- Benchmarks against a rule of thumb and against sigrok
- The recorder's loop and file writing, on a PC

Not done or not tested:
- **Any real recording**
- **The firmware on a real board**, or compiled with Espressif's tools
- Other browsers than Chromium ones, and screen readers

Next, in this order:
1. Real recordings that others have published, after checking their licences. They would show at once what the simulator hides
2. Recordings that start in the middle: use later evidence for earlier sentences
3. More chips
4. 1-Wire
5. A board, if one is ever around
