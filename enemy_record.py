"""Record the room's enemies (enemy sync research): 30 times a second, each enemy's stats slot, object entry,
position (+0x670), yaw (+0x68C) and animation (controller +0x28), to enemy_record.json, for enemy_replay.py.

    python enemy_record.py [seconds]
"""
import json
import os
import struct
import sys
import time

from enemies import slot_addr
from file_cache import pointer
from memory import GameMemory

HERE = os.path.dirname(os.path.abspath(__file__))
POS, YAW, ANIM, ENTRY = 0x670, 0x68C, 0x158 + 0x28, 0x914


def room_enemies(m):
    """[(slot, object)] of the room's enemies: stats slots with an owner that isn't in the party."""
    party = set(struct.unpack("<3Q", m.read(m.base + 0xABCFE8, 24)))
    out = []
    for n in range(4, 81):
        a = slot_addr(m.base, n)
        mx = struct.unpack("<I", m.read(a + 4, 4))[0]
        refs, owner = struct.unpack("<II", m.read(a + 0x264, 8))
        if mx and refs and owner:
            o = pointer(m, owner)
            if o and o not in party:
                out.append((n, o))
    return out


def sample(m, o):
    pos = struct.unpack("<3f", m.read(o + POS, 12))
    return [round(v, 1) for v in pos] + [round(struct.unpack("<f", m.read(o + YAW, 4))[0], 3),
                                         struct.unpack("<I", m.read(o + ANIM, 4))[0]]


def main():
    seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 60
    m = GameMemory("KINGDOM HEARTS II FINAL MIX.exe")
    frames, start = [], time.time()
    while time.time() - start < seconds:
        t = time.time() - start
        try:
            frame = {str(n): [struct.unpack("<H", m.read(o + ENTRY, 2))[0]] + sample(m, o) for n, o in room_enemies(m)}
        except OSError:
            frame = {}
        frames.append([round(t, 3), frame])
        time.sleep(max(0, 1 / 30 - (time.time() - start - t)))
    json.dump({"frames": frames}, open(os.path.join(HERE, "enemy_record.json"), "w"))
    print(f"{len(frames)} frames, enemies in slots {sorted({k for _, f in frames for k in f}, key=int)}")


if __name__ == "__main__":
    main()
