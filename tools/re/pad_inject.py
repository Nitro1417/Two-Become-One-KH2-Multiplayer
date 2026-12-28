"""Virtual button presses for KH2 (prototype for the Co-op Load tab switch).

Hooks the per-frame raw pad read: at exe+0x39BF7D the pad update calls exe+0x39C720(pad) for the held buttons; that
call goes to a stub that ORs BITS into pad 0's result while FRAMES > 0 (counting down). The game then derives
"pressed" itself, so an injected button acts exactly like a real press.

    python pad_inject.py install
    python pad_inject.py press <bits-hex> [frames]     e.g. press 10 (up), press 20 (down), press 8 (cancel), press 4 (confirm)
    python pad_inject.py uninstall
Bits seen in the pad log: confirm 0x4, cancel 0x8, up 0x10, down 0x20.
"""
import ctypes, os, struct, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
from memory import GameMemory

SITE, READ_PAD, PAD0 = 0x39BF7D, 0x39C720, 0xBF31A0
STATE = os.path.join(HERE, f"pad_inject{os.environ.get('KH2_PID', '')}.txt")
k32 = ctypes.windll.kernel32
k32.VirtualAllocEx.restype = ctypes.c_void_p
k32.VirtualAllocEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ulong, ctypes.c_ulong]
k32.VirtualProtectEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ulong,
                                 ctypes.POINTER(ctypes.c_ulong)]
k32.FlushInstructionCache.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]

# cave layout
BITS, FRAMES, CODE = 0x00, 0x08, 0x40


def rel32(src_next, dst):
    d = dst - src_next
    assert -2**31 <= d < 2**31
    return struct.pack("<i", d)


def alloc_near(m, target):
    for step in range(1, 0x7000):
        for addr in (target - step * 0x10000, target + step * 0x10000):
            got = k32.VirtualAllocEx(m.handle, addr & ~0xFFFF, 0x1000, 0x3000, 0x40)
            if got:
                return got
    raise OSError("no memory near the game code")


def build(cave, base):
    c = bytearray()
    at = lambda: cave + CODE + len(c)
    c += b"\x51"                                   # push rcx            (pad pointer)
    c += b"\x48\x83\xEC\x20"                       # sub rsp, 0x20       (aligned for the call)
    c += b"\xE8" + rel32(at() + 5, base + READ_PAD)  # call read_pad(rcx)
    c += b"\x48\x83\xC4\x20"                       # add rsp, 0x20
    c += b"\x59"                                   # pop rcx
    c += b"\x48\xBA" + struct.pack("<Q", base + PAD0)  # mov rdx, pad0
    c += b"\x48\x39\xD1"                           # cmp rcx, rdx
    c += b"\x75\x00"; j1 = len(c) - 1              # jne done
    c += b"\x8B\x15" + rel32(at() + 6, cave + FRAMES)  # mov edx, [frames]
    c += b"\x85\xD2"                               # test edx, edx
    c += b"\x74\x00"; j2 = len(c) - 1              # je done
    c += b"\xFF\x0D" + rel32(at() + 6, cave + FRAMES)  # dec dword [frames]
    c += b"\x48\x0B\x05" + rel32(at() + 7, cave + BITS)  # or rax, [bits]
    done = len(c)
    c += b"\xC3"                                   # ret
    c[j1] = done - (j1 + 1)
    c[j2] = done - (j2 + 1)
    return bytes(c)


def patch(m, addr, data):
    old = ctypes.c_ulong()
    k32.VirtualProtectEx(m.handle, addr, len(data), 0x40, ctypes.byref(old))
    m.write(addr, data)
    k32.VirtualProtectEx(m.handle, addr, len(data), old.value, ctypes.byref(old))
    k32.FlushInstructionCache(m.handle, addr, len(data))


m = GameMemory("KINGDOM HEARTS II FINAL MIX.exe", int(os.environ["KH2_PID"]) if os.environ.get("KH2_PID") else None)
site = m.base + SITE
original = b"\xE8" + rel32(site + 5, m.base + READ_PAD)
cmd = sys.argv[1]
if cmd == "install":
    cur = m.read(site, 5)
    if cur != original:
        sys.exit(f"site already patched or unexpected: {cur.hex()}")
    cave = alloc_near(m, site)
    m.write(cave + CODE, build(cave, m.base))
    patch(m, site, b"\xE8" + rel32(site + 5, cave + CODE))
    open(STATE, "w").write(f"{m.pid} {cave:#x}\n")
    print(f"installed, cave {cave:#x}")
elif cmd == "press":
    pid, cave = open(STATE).read().split()
    assert int(pid) == m.pid, "installed in another game session"
    cave = int(cave, 16)
    bits = int(sys.argv[2], 16)
    frames = int(sys.argv[3]) if len(sys.argv) > 3 else 3
    m.write(cave + BITS, struct.pack("<Q", bits))
    m.write(cave + FRAMES, struct.pack("<i", frames))
    time.sleep(frames / 60 + 0.1)
    print("pressed", hex(bits), "left", struct.unpack("<i", m.read(cave + FRAMES, 4))[0])
elif cmd == "uninstall":
    if m.read(site, 5) != original:
        patch(m, site, original)
    print("uninstalled")
