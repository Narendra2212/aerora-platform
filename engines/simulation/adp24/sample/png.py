"""Dependency-free PNG encode/decode (8-bit gray/RGB/RGBA, 16-bit gray).

Used so the generator runs inside Isaac Sim's Python without extra packages. Decoding supports
exactly what encode() writes (non-interlaced, filter types 0-4) and is used by QA as a fallback
when Pillow is unavailable.
"""
from __future__ import annotations

import struct
import zlib

import numpy as np

_SIG = b"\x89PNG\r\n\x1a\n"


def _chunk(tag: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def encode(arr: np.ndarray, level: int = 6) -> bytes:
    a = np.asarray(arr)
    if a.ndim == 2:
        ch, ctype = 1, 0
    elif a.ndim == 3 and a.shape[2] in (3, 4):
        ch, ctype = a.shape[2], (2 if a.shape[2] == 3 else 6)
    else:
        raise ValueError("unsupported shape %r" % (a.shape,))
    if a.dtype == np.uint8:
        depth = 8
        raw = a.reshape(a.shape[0], -1)
    elif a.dtype == np.uint16 and ch == 1:
        depth = 16
        raw = a.astype(">u2").view(np.uint8).reshape(a.shape[0], -1)
    else:
        raise ValueError("unsupported dtype %s for %d channels" % (a.dtype, ch))
    h, w = a.shape[:2]
    rows = np.concatenate([np.zeros((h, 1), np.uint8), raw], axis=1)   # filter type 0 per row
    ihdr = struct.pack(">IIBBBBB", w, h, depth, ctype, 0, 0, 0)
    return _SIG + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(rows.tobytes(), level)) + _chunk(b"IEND", b"")


def write(path, arr, level: int = 6) -> None:
    with open(path, "wb") as f:
        f.write(encode(arr, level))


def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def decode(data: bytes) -> np.ndarray:
    if data[:8] != _SIG:
        raise ValueError("not a PNG")
    pos, idat, hdr = 8, [], None
    while pos < len(data):
        (n,) = struct.unpack(">I", data[pos:pos + 4])
        tag = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + n]
        crc = struct.unpack(">I", data[pos + 8 + n:pos + 12 + n])[0]
        if zlib.crc32(tag + body) & 0xFFFFFFFF != crc:
            raise ValueError("PNG CRC mismatch in %r" % tag)
        if tag == b"IHDR":
            hdr = struct.unpack(">IIBBBBB", body)
        elif tag == b"IDAT":
            idat.append(body)
        elif tag == b"IEND":
            break
        pos += 12 + n
    if hdr is None:
        raise ValueError("missing IHDR")
    w, h, depth, ctype, _, _, interlace = hdr
    if interlace:
        raise ValueError("interlaced PNG unsupported")
    ch = {0: 1, 2: 3, 6: 4, 4: 2}[ctype]
    bpp = ch * depth // 8
    raw = np.frombuffer(zlib.decompress(b"".join(idat)), np.uint8).reshape(h, 1 + w * bpp)
    out = np.zeros((h, w * bpp), np.int32)
    prev = np.zeros(w * bpp, np.int32)
    for y in range(h):
        f = raw[y, 0]
        line = raw[y, 1:].astype(np.int32)
        if f == 0:
            cur = line
        elif f == 2:
            cur = (line + prev) & 0xFF
        else:
            cur = np.zeros_like(line)
            for x in range(len(line)):
                a = cur[x - bpp] if x >= bpp else 0
                b = prev[x]
                c = prev[x - bpp] if x >= bpp else 0
                if f == 1:
                    cur[x] = (line[x] + a) & 0xFF
                elif f == 3:
                    cur[x] = (line[x] + ((a + b) >> 1)) & 0xFF
                elif f == 4:
                    cur[x] = (line[x] + _paeth(a, b, c)) & 0xFF
                else:
                    raise ValueError("bad filter %d" % f)
        out[y] = cur
        prev = cur
    b = out.astype(np.uint8)
    if depth == 16:
        arr = b.reshape(h, w * ch, 2)
        arr = (arr[..., 0].astype(np.uint16) << 8) | arr[..., 1]
        return arr.reshape(h, w) if ch == 1 else arr.reshape(h, w, ch)
    return b.reshape(h, w) if ch == 1 else b.reshape(h, w, ch)


def read(path) -> np.ndarray:
    try:
        from PIL import Image  # fast path
        return np.array(Image.open(path))
    except ImportError:
        with open(path, "rb") as f:
            return decode(f.read())
