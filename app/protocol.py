"""PENS DriveLab serial protocol v1. All fast-frame fields retain their wire units."""
from dataclasses import dataclass, fields
from functools import reduce
from operator import xor
import re

MAX_FRAME = 120

@dataclass(frozen=True)
class Fast:
    seq: int
    t_us: int
    st: int
    md: int
    dr: int
    sp: int
    rpm10: int
    pv10: int
    dcnt: int
    u10: int
    v_mV: int
    i_mA: int
    fl: int

COLUMNS = [f.name for f in fields(Fast)]

@dataclass(frozen=True)
class Message:
    kind: str
    args: tuple[str, ...]

def encode(*parts):
    words = [str(part) for part in parts]
    if not words or any(not re.fullmatch(r"[ -~]+", w) or any(c in w for c in "$*,") for w in words):
        raise ValueError("invalid frame field")
    body = ",".join(words).encode("ascii")
    frame = b"$" + body + f"*{reduce(xor, body, 0):02X}\n".encode()
    if len(frame) > MAX_FRAME:
        raise ValueError("frame too long")
    return frame

def decode(raw):
    if len(raw) > MAX_FRAME:
        raise ValueError("frame too long")
    match = re.fullmatch(rb"\$([ -~]+)\*([0-9A-F]{2})\r?\n", raw)
    if not match:
        raise ValueError("invalid envelope")
    body, checksum = match.groups()
    if reduce(xor, body, 0) != int(checksum, 16):
        raise ValueError("checksum")
    kind, *args = body.decode("ascii").split(",")
    if any(not s or "$" in s or "*" in s for s in args):
        raise ValueError("invalid field")
    if kind == "F":
        if len(args) != 13 or not all(re.fullmatch(r"-?[0-9]+", x) for x in args):
            raise ValueError("invalid F fields")
        row = Fast(*map(int, args))
        if not (0 <= row.seq < 65536 and 0 <= row.t_us < 2**32 and
                row.st in range(5) and row.md in range(5) and row.dr in (0, 1)
                and 0 <= row.u10 <= 1000 and min(row.fl, row.sp, row.v_mV) >= 0):
            raise ValueError("invalid F range")
        return row
    if kind == "I" and (len(args) != 9 or args[:2] != ["PDL", "1"]):
        raise ValueError("invalid identity")
    if kind == "S" and len(args) != 21:
        raise ValueError("invalid status")
    if kind == "A" and (len(args) < 3 or args[1] not in ("OK", "ERR")):
        raise ValueError("invalid ack")
    if kind == "E" and len(args) < 2:
        raise ValueError("invalid event")
    if kind == "W":  # D2.1: n, period_us, high_us, level, pwm
        if len(args) != 5 or not all(x.isdigit() for x in args):
            raise ValueError("invalid W fields")
        n, period, high, level, pwm = map(int, args)
        if level > 1 or pwm > 255 or high > period or bool(n) != bool(period):
            raise ValueError("invalid W range")
    if kind not in ("S", "I", "E", "A", "C", "H", "W"):
        raise ValueError("unknown type")
    return Message(kind, tuple(args))

class Stream:
    """Consumes arbitrary serial chunks and resumes at the next dollar sign."""
    def __init__(self):
        self.buffer = bytearray()
        self.rejected = 0

    def feed(self, chunk):
        messages = []
        for byte in chunk:
            if byte == 36:
                self.rejected += bool(self.buffer)
                self.buffer = bytearray(b"$")
            elif self.buffer:
                self.buffer.append(byte)
                if len(self.buffer) > MAX_FRAME:
                    self.rejected += 1
                    self.buffer.clear()
                elif byte == 10:
                    try:
                        messages.append(decode(bytes(self.buffer)))
                    except ValueError:
                        self.rejected += 1
                    self.buffer.clear()
        return messages

