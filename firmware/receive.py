"""Asks the recorder for a recording and saves it. Never tried with a real board.

    pip install pyserial
    python firmware/receive.py COM5 recording.sniff
"""

import sys
import time

MAGIC = b"SNIFFREC"


def collect(read, quiet: float = 1.0, longest: float = 60.0, clock=time.monotonic) -> bytes:
    """Everything from the start of a recording until the port falls silent. `read` returns what has arrived, or nothing."""
    got, begin = bytearray(), clock()
    last = begin
    while clock() - begin < longest:
        piece = read()
        if piece:
            got += piece
            last = clock()
        elif MAGIC in got and clock() - last > quiet:
            break
    at = got.find(MAGIC)
    return bytes(got[at:]) if at >= 0 else b""


if __name__ == "__main__":
    import serial

    with serial.Serial(sys.argv[1], 921600, timeout=0.1) as port:
        time.sleep(1.5)  # opening the port restarts many boards
        port.reset_input_buffer()
        port.write(b"r")
        data = collect(lambda: port.read(4096))
    if not data:
        sys.exit("No recording arrived.")
    with open(sys.argv[2], "wb") as file:
        file.write(data)
    print(f"Saved {len(data):,} bytes. Now run: sniff read {sys.argv[2]}")
