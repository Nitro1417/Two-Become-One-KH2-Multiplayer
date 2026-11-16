"""Find the spawned co-op character (version 2): the character object whose object entry is 240 (ENTRY_ID holds
it: Sora's has 84). spawned_objects() is the older test (shares Sora's move-set pointer), which Drive forms break.
Prints its address and position."""
import struct

import numpy as np

from anim_hook import ARENA, CONTROLLER_OFFSET, PARTY
from memory import GameMemory

POS = 0x670
HOME = 0xA68       # where it spawned
ENTRY_ID = 0x914   # u16 object entry number (00objentry.bin)
ROXAS_ENTRY = 240  # make_v2_mod.py's Roxas
# ... and his world costume entries (make_v2_mod PARTNER_COSTUMES: Halloween, Christmas, Space Paranoids, Timeless
# River), which those worlds' rooms spawn instead: each is him too
PARTNER_ENTRIES = (ROXAS_ENTRY, 398, 2543, 2544, 2211)


def is_roxas(m, obj, entry=None):
    """True if `obj` is the spawned partner (any of PARTNER_ENTRIES), or has object entry `entry` if given."""
    try:
        e = struct.unpack("<H", m.read(obj + ENTRY_ID, 2))[0] if obj else -1
        return e == entry if entry is not None else e in PARTNER_ENTRIES
    except OSError:
        return False


def find_roxas(m, entry=None):
    """The spawned Roxas's object (or another object entry's), or 0 if this room has none (yet).
    Scans the character arena once; callers keep the result while is_roxas() still holds."""
    lo, hi = ARENA
    raw = m.read(m.base + lo, hi - lo)
    h = np.frombuffer(raw, dtype=np.uint16)
    hits = np.isin(h, PARTNER_ENTRIES) if entry is None else h == entry
    for i in np.nonzero(hits)[0]:
        off = int(i) * 2 - ENTRY_ID
        if off < 0 or off % 16:
            continue
        mset = struct.unpack_from("<Q", raw, off + CONTROLLER_OFFSET)[0]
        try:
            if mset and m.read(mset, 3) == b"BAR":
                return m.base + lo + off
        except OSError:
            continue
    return 0


def spawned_objects(m):
    lo, hi = ARENA
    q = np.frombuffer(m.read(m.base + lo, hi - lo), dtype=np.uint64)
    sora = struct.unpack("<Q", m.read(m.base + PARTY, 8))[0]
    mset = struct.unpack("<Q", m.read(sora + CONTROLLER_OFFSET, 8))[0]
    found = []
    for i in np.nonzero(q == np.uint64(mset))[0]:
        obj = m.base + lo + int(i) * 8 - CONTROLLER_OFFSET
        if obj != sora and obj % 16 == 0:
            found.append(obj)
    return sora, found


if __name__ == "__main__":
    m = GameMemory("KINGDOM HEARTS II FINAL MIX.exe")
    sora, objs = spawned_objects(m)
    print("sora", hex(sora), struct.unpack("<3f", m.read(sora + POS, 12)))
    print("by entry id:", hex(find_roxas(m)))
    for o in objs:
        print("spawned", hex(o), "pos", struct.unpack("<3f", m.read(o + POS, 12)),
              "home", struct.unpack("<3f", m.read(o + HOME, 12)))
