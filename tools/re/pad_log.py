"""Print the game's pad bits (exe+0xBF31A0: held +0, pressed +8) whenever they change. Read-only.

    python pad_log.py [seconds]
"""
import os, struct, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from memory import GameMemory

m = GameMemory("KINGDOM HEARTS II FINAL MIX.exe")
end, last, t0 = time.time() + (float(sys.argv[1]) if len(sys.argv) > 1 else 60), None, time.time()
while time.time() < end:
    try:
        held, pressed = struct.unpack("<QQ", m.read(m.base + 0xBF31A0, 16))
        mode = struct.unpack("<i", m.read(m.base + 0xBEE64C, 4))[0]
    except OSError:
        print("game gone"); break
    if held != last:
        print(f"{time.time() - t0:7.3f}  held {held:#010x}  pressed {pressed:#010x}  menu mode {mode}", flush=True)
        last = held
    time.sleep(0.002)
