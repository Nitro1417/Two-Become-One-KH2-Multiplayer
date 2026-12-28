"""Log the room's enemy stat slots (HP / max HP) whenever they change, with the room id.
    python enemy_hp_log.py [seconds]"""
import os, struct, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
from memory import GameMemory
from enemies import slot_addr

m = GameMemory("KINGDOM HEARTS II FINAL MIX.exe")
end = time.time() + (float(sys.argv[1]) if len(sys.argv) > 1 else 600)
last = None
while time.time() < end:
    try:
        room = m.read(m.base + 0x717008, 2).hex()
        cur = []
        for n in range(1, 30):
            hp, mx = struct.unpack("<II", m.read(slot_addr(m.base, n), 8))
            if mx:
                cur.append((n, hp, mx))
    except OSError:
        time.sleep(0.2)
        continue
    key = (room, cur)
    if key != last:
        print(time.strftime("%H:%M:%S"), "room", room, " ".join(f"{n}:{hp}/{mx}" for n, hp, mx in cur), flush=True)
        last = key
    time.sleep(0.1)
