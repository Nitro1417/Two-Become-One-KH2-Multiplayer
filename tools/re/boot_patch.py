"""Patch bytes in KH2 as early in boot as possible (waits for the process).
    python boot_patch.py <rva hex> <expected hex> <new hex> [...more triples]"""
import ctypes, os, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
from memory import GameMemory

k32 = ctypes.windll.kernel32
k32.VirtualProtectEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ulong,
                                 ctypes.POINTER(ctypes.c_ulong)]
t = sys.argv[1:]
patches = [(int(t[i], 16), bytes.fromhex(t[i + 1]), bytes.fromhex(t[i + 2])) for i in range(0, len(t), 3)]
t0 = time.time()
while True:
    try:
        m = GameMemory("KINGDOM HEARTS II FINAL MIX.exe")
        if m.base and all(m.read(m.base + r, len(e)) == e for r, e, _ in patches):
            break
    except Exception:
        pass
    time.sleep(0.005)
for r, e, n in patches:
    old = ctypes.c_ulong()
    k32.VirtualProtectEx(m.handle, m.base + r, len(n), 0x40, ctypes.byref(old))
    m.write(m.base + r, n)
    k32.VirtualProtectEx(m.handle, m.base + r, len(n), old.value, ctypes.byref(old))
print(f"patched {len(patches)} at {time.time() - t0:.2f}s after waiting started")
