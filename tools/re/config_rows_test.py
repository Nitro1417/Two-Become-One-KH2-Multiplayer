"""Experiment: give the Config menu more rows (scrolling). Copies the 8-row table (exe+0x5BC340, 0x14 per row) to a
cave with extra rows, points the menu code's 15 rip-relative leas at it, and sets the open list's row count.
    python config_rows_test.py apply [rows]     (menu open)
    python config_rows_test.py undo"""
import os, struct, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
from memory import GameMemory
from anim_hook import alloc_near

TABLE = 0x5BC340
LEAS = [0x364971, 0x364987, 0x364FEB, 0x365001, 0x365093, 0x3652F7, 0x365843, 0x365A07, 0x365A98, 0x365ADC,
        0x365B15, 0x365BDB, 0x365BFA, 0x365C1C, 0x365C64]
LIST = 0xBEECD8
STATE = os.path.join(HERE, "config_rows_test.txt")

m = GameMemory("KINGDOM HEARTS II FINAL MIX.exe")
b = m.base
import ctypes
k32 = ctypes.windll.kernel32
k32.VirtualProtectEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ulong,
                                 ctypes.POINTER(ctypes.c_ulong)]


def patch(addr, data):
    old = ctypes.c_ulong()
    k32.VirtualProtectEx(m.handle, addr, len(data), 0x40, ctypes.byref(old))
    m.write(addr, data)
    k32.VirtualProtectEx(m.handle, addr, len(data), old.value, ctypes.byref(old))


def lea_target(site):
    d = struct.unpack("<i", m.read(b + site + 3, 4))[0]
    return b + site + 7 + d


if sys.argv[1] == "apply":
    rows = int(sys.argv[2]) if len(sys.argv) > 2 else 10
    orig = m.read(b + TABLE, 8 * 0x14)
    extra = b"".join(orig[r * 0x14:(r + 1) * 0x14] for r in (4, 6, 5, 4, 6, 5, 4, 6)[:rows - 8])
    cave = alloc_near(m, b + TABLE)
    m.write(cave, orig + extra)
    for s in LEAS:
        off = lea_target(s) - (b + TABLE)
        assert 0 <= off < 0xA0, hex(s)
        patch(b + s + 3, struct.pack("<i", cave + off - (b + s + 7)))
    lst = struct.unpack("<Q", m.read(b + LIST, 8))[0]
    if lst:
        m.write(lst + 0x16, struct.pack("<h", rows))
    open(STATE, "w").write(hex(cave))
    print("cave", hex(cave), "list", hex(lst))
else:
    for s in LEAS:
        off = lea_target(s) - int(open(STATE).read(), 16)
        patch(b + s + 3, struct.pack("<i", b + TABLE + off - (b + s + 7)))
    lst = struct.unpack("<Q", m.read(b + LIST, 8))[0]
    if lst:
        m.write(lst + 0x16, struct.pack("<h", 8))
    print("restored")
