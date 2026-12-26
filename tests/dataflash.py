"""Writes small ArduPilot .bin logs for the tests."""
import struct

CODES = {"Q": "Q", "f": "f", "B": "B", "H": "H", "c": "h", "N": "16s", "Z": "64s", "n": "4s", "I": "I"}
KINDS = {"PARM": ("QNf", "TimeUS,Name,Value"), "ATT": ("Qffff", "TimeUS,DesRoll,Roll,DesPitch,Pitch"), "BAT": ("QBffB", "TimeUS,Inst,Volt,Curr,RemPct"), "GPS": ("QBBB", "TimeUS,I,Status,NSats"),
         "POS": ("Qff", "TimeUS,Alt,RelHomeAlt"), "VIBE": ("QBfff", "TimeUS,IMU,VibeX,VibeY,VibeZ"), "RCOU": ("QHHHHHHHH", "TimeUS,C1,C2,C3,C4,C5,C6,C7,C8"), "ARM": ("QB", "TimeUS,ArmState")}


def write(path, rows):
    """`rows` holds (message name, time in seconds, values)."""
    out = b""

    def fmt(kind, size, name, form, columns):
        return b"\xa3\x95\x80" + struct.pack("<BB4s16s64s", kind, size, name.encode(), form.encode(), columns.encode())
    out += fmt(0x80, 89, "FMT", "BBnNZ", "Type,Length,Name,Format,Columns")
    ids = {}
    for i, (name, (form, columns)) in enumerate(KINDS.items(), 129):
        ids[name] = (i, "<" + "".join(CODES[c] for c in form))
        out += fmt(i, 3 + struct.calcsize(ids[name][1]), name, form, columns)
    for name, t, *values in rows:
        kind, form = ids[name]
        out += bytes([0xA3, 0x95, kind]) + struct.pack(form, int(t * 1e6), *(v.encode() if isinstance(v, str) else v for v in values))
    path.write_bytes(out)
