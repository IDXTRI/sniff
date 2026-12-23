from sniff.decode import Byte, Message


def octets(data: bytes, at: int = 0) -> list[Byte]:
    return [Byte(v, at + i * 10, at + i * 10 + 9, True) for i, v in enumerate(data)]


def i2c(address: int, *parts: tuple[str, bytes]) -> list[Message]:
    """parts: ("w", bytes), ("r", bytes), or ("+r", bytes) for a read without letting go of the bus."""
    messages, now = [], 0
    for kind, data in parts:
        end = now + 10 * (len(data) + 1)
        messages.append(Message(now, end, octets(data, now + 10), address=address, read=kind.endswith("r"), joined=kind[0] == "+"))
        now = end + 50
    return messages


def spi(*pairs: tuple[bytes, bytes]) -> list[Message]:
    messages, now = [], 0
    for sent, back in pairs:
        messages.append(Message(now, now + 10 * len(sent), octets(sent, now), octets(back, now)))
        now += 10 * len(sent) + 50
    return messages


def uart(data: bytes) -> list[Message]:
    return [Message(0, 10 * len(data), octets(data))]


def values(talker, quantity: str) -> list:
    return [r.value for s in talker.sentences for r in s.readings if r.quantity == quantity]
