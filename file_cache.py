"""The game's file cache (weapon files and the like): a list of records, sorted by group, that the equip path's
loader (exe+0x3E0A20 -> 0x3E0660 -> 0x39E000) adds to. Lists them, or the ones whose name contains a text.

    python file_cache.py [text]

Record: +0x04 name, +0x44, +0x48 group (0x8FD: weapons), +0x50 size, +0x58 data, +0x70 handle of the next one.
"""
import struct
import sys

from memory import GameMemory

HEAD = 0x29F33C8           # first record (exe+0x39E1F7 reads it)
HANDLES = 0x2B0D720        # handle -> pointer table (exe+0x4AD3F0)


def pointer(m, handle):
    if not handle:
        return 0
    h = handle & 0x7FFFFFFF
    return struct.unpack("<Q", m.read(m.base + HANDLES + 8 * (h >> 25), 8))[0] | (h & 0x1FFFFFF)


def records(m):
    r = struct.unpack("<Q", m.read(m.base + HEAD, 8))[0]
    seen = set()
    while r and r not in seen:
        seen.add(r)
        raw = m.read(r, 0x78)
        name = raw[4:0x44].split(b"\0")[0].decode("latin-1")
        yield r, name, raw
        r = pointer(m, struct.unpack_from("<I", raw, 0x70)[0])


def describe(r, name, raw):
    b0, b1 = raw[0], raw[1]
    f44, f48 = struct.unpack_from("<iI", raw, 0x44)
    size, data, f60 = struct.unpack_from("<QQQ", raw, 0x50)
    f68, f6c = struct.unpack_from("<II", raw, 0x68)
    return (f"{r:#x} {name:28s} b0={b0} b1={b1} +44={f44} group={f48:#x} size={size:#x} data={data:#x} "
            f"+60={f60:#x} +68={f68:#x} +6c={f6c:#x}")


if __name__ == "__main__":
    text = sys.argv[1].lower() if len(sys.argv) > 1 else ""
    m = GameMemory("KINGDOM HEARTS II FINAL MIX.exe")
    n = 0
    for r, name, raw in records(m):
        n += 1
        if text in name.lower():
            print(describe(r, name, raw))
    print(n, "records")
