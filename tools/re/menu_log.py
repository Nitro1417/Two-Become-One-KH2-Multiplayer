"""Log the title menu's state changes (mode / phase / step at exe+0xBEE64C, next mode at exe+0x7435D8, the exit
flag at exe+0xBEE658) while you use the menus. Read-only, no debugger.

    python menu_log.py [seconds]
"""
import os, struct, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from memory import GameMemory

m = GameMemory("KINGDOM HEARTS II FINAL MIX.exe")
end = time.time() + (float(sys.argv[1]) if len(sys.argv) > 1 else 60)
last, t0 = None, time.time()
while time.time() < end:
    try:
        mode, phase, step = struct.unpack("<iii", m.read(m.base + 0xBEE64C, 12))
        nxt = struct.unpack("<iii", m.read(m.base + 0x7435D4, 12))
        flag = m.read(m.base + 0xBEE658, 1)[0]
        anim = struct.unpack("<Q", m.read(m.base + 0xBEF660, 8))[0]
        cur = struct.unpack("<i", m.read(anim + 0x1D4, 4))[0] if anim else None
    except OSError:
        print("game gone"); break
    s = (mode, phase, step, nxt, flag, cur)
    if s != last:
        print(f"{time.time() - t0:7.3f}  mode {mode:2} phase {phase} step {step:#x}  prev/next {nxt}  exit {flag}  anim {cur}",
              flush=True)
        last = s
    time.sleep(0.005)
