# Decisions

## 2026-12-23: simulated signals only

No money was to be spent, so there is no board and no real recording. Every text and picture says so. The recorder shares nothing with the rest but a file format, so real recordings can come in later without changing anything else. `.sr`, VCD and CSV files from other people's tools work today.

## 2026-12-23: the order of the work

Simulator, chip files and test set were committed before the detector existed. The simulator never reads the chip files, and the chip files were never made from the simulator. They still have the same author, which is why examples from the data sheets are a separate test.

## 2026-12-23: the first run is kept

`docs/results/first-run` holds the first run on the test set. Its mistakes were then studied and fixed:

- Serial text with a missing piece was read one bit off, and nothing warned about it.
- Damaged GPS lines were told as if they were whole.
- Recordings with too few samples got invented serial conversations.
- One chip got a wrong name marked "likely".

So all later numbers on that set are made with its answers known. The set `fresh` has the same kinds of recordings with new random numbers. It shows the fixes are not tied to single recordings, but it comes from the same simulator, so it is not independent proof.

## 2026-12-23: evidence in bits, and four levels

A percentage would look exact without being measured. Instead each rule counts by how hard it is to meet by chance, and the reader sees one of four words and the reasons. The limits between the levels were set on the tuning set. In doubt, SNIFF chooses the lower level: it tells 78% of the values as known or likely, and could tell more if it were careless.

## 2026-12-23: SPI wires that cannot be told apart

With one data wire, nothing in the signal shows who speaks. The chip files decide, and if none fits, the wire is only called "data". Wires that never moved are listed, not guessed.

## 2026-12-23: comparing with sigrok

sigrok's decoders are told the right wires, language and speed, because they cannot find them. A second column gives them the same spike filter SNIFF uses. Without it the comparison would credit SNIFF's detector with what a simple filter does. That column also shows where the filter does harm.

## 2026-12-24: long recordings

Trying every assignment on millions of edges is too slow. The setup is found on a stretch of up to 30,000 edges per wire, and on later stretches for wires that were still quiet. Then everything is decoded. A conversation that shows up only briefly in the middle of a very busy wire could be missed.

## 2026-12-24: the page

- The signal is drawn as thick cords, and each message pours down into its sentence. That is the one bold thing. The rest is quiet.
- Certainty is shown as a stitched line, solid, dashed or dotted, with the word beside it. Never by colour alone.
- It opens in daylight; evening light is one click away. It does not follow the system's dark mode.
- It does not start playing by itself when the system asks for less motion.
- No framework and nothing from the internet, so the same page can be saved as one file.

## 2026-12-24: the recorder

- Only the classic ESP32, and only pins that are neither strapping nor flash pins. All pins are inputs.
- A sample that came too late is written down as missing. A recorder that hides its gaps would make SNIFF tell wrong values with confidence.
- `main.c` was checked for typing mistakes against empty stand-ins for Espressif's headers. That is not a compilation, and the README does not count it as one.
- 2 million samples a second is a target, not a measurement.
