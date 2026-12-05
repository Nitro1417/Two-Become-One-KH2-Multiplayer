"""Log the game's boot: game-mode request / current globals and the title menu state, with timestamps, from the
moment the game process appears until N seconds.   python boot_log.py [seconds]"""
import os, struct, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
from memory import GameMemory

WATCH = {"req_mode": (0x716B48, "<i"), "cur_9006b0": (0x9006B0, "<B"), "mode_900724": (0x900724, "<i"),
         "716b50": (0x716B50, "<i"), "742cc0": (0x742CC0, "<i"),
         "menu": (0xBEE64C, "<iii"), "exit": (0xBEE658, "<i")}

end = time.time() + (float(sys.argv[1]) if len(sys.argv) > 1 else 90)
m = None
while m is None and time.time() < end:
    try:
        m = GameMemory("KINGDOM HEARTS II FINAL MIX.exe")
        if not m.base:
            m = None
    except RuntimeError:
        time.sleep(0.05)
t0, last = time.time(), {}
print("attached", flush=True)
while time.time() < end:
    try:
        cur = {k: struct.unpack(f, m.read(m.base + a, struct.calcsize(f))) for k, (a, f) in WATCH.items()}
    except OSError:
        time.sleep(0.05)
        continue
    ch = {k: v for k, v in cur.items() if last.get(k) != v}
    if ch:
        print(f"{time.time() - t0:7.2f} " + " ".join(f"{k}={v if len(v) > 1 else v[0]}" for k, v in ch.items()),
              flush=True)
        last = cur
    time.sleep(0.01)
