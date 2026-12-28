"""Find a byte pattern in the running game's memory (all committed, readable regions).
    python scan.py <hex pattern> [max hits]
Prints each hit as an absolute address and, inside the exe image, as an RVA."""
import ctypes, ctypes.wintypes as wt, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
from memory import GameMemory


class MBI(ctypes.Structure):
    _fields_ = [("BaseAddress", ctypes.c_void_p), ("AllocationBase", ctypes.c_void_p), ("AllocationProtect", wt.DWORD),
                ("PartitionId", wt.WORD), ("RegionSize", ctypes.c_size_t), ("State", wt.DWORD),
                ("Protect", wt.DWORD), ("Type", wt.DWORD)]


k32 = ctypes.windll.kernel32
k32.VirtualQueryEx.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.POINTER(MBI), ctypes.c_size_t]
k32.VirtualQueryEx.restype = ctypes.c_size_t
READABLE = {0x02, 0x04, 0x08, 0x20, 0x40, 0x80}


def scan(m, pattern, limit=20):
    addr, hits = 0, []
    mbi = MBI()
    while k32.VirtualQueryEx(m.handle, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi)):
        base, size = mbi.BaseAddress or 0, mbi.RegionSize
        if mbi.State == 0x1000 and (mbi.Protect & 0xFF) in READABLE and not mbi.Protect & 0x100:
            for off in range(0, size, 1 << 24):
                n = min(1 << 24, size - off) + len(pattern)
                try:
                    data = m.read(base + off, min(n, size - off))
                except OSError:
                    continue
                i = data.find(pattern)
                while i >= 0:
                    hits.append(base + off + i)
                    if len(hits) >= limit:
                        return hits
                    i = data.find(pattern, i + 1)
        addr = base + size
        if addr >= 1 << 47:
            break
    return hits


if __name__ == "__main__":
    m = GameMemory("KINGDOM HEARTS II FINAL MIX.exe")
    for h in scan(m, bytes.fromhex(sys.argv[1]), int(sys.argv[2]) if len(sys.argv) > 2 else 20):
        rva = h - m.base
        print(f"{h:#x}" + (f"  rva {rva:#x}" if 0 <= rva < 0x10000000 else ""))
