"""Real co-op save file (KHIIFM_MP.png) next to the solo one, loaded by the game's own SaveFile constructor.

    python coop_file.py prepare   create KHIIFM_MP.png (if missing) = KHIIFM_WW.png's image without its save data.
                                  The game treats a file with no sqEX chunk as a brand-new save set and writes it
                                  out empty itself (same path as a fresh install).
    python coop_file.py make      (game running, at the title) build the co-op SaveFile in the game: a remote thread
                                  runs  obj = new(0x178); SaveFile(obj, 0x10FC0, 100, "...\\KHIIFM_MP.png").
                                  Writes "pid solo coop" to coop_saves.txt so tab_switch.py uses it.
    python coop_file.py show      print both objects' state / used slots

Unlike the old clone, this object has its own PNG (+0x168), chunk parser (+0x170), folder and file name, so the
game can save into it: with 0x79CB10 pointing at it, saves go to KHIIFM_MP.png.
"""
import ctypes, glob, os, struct, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))

SAVE_OBJ, NEW, CTOR = 0x79CB10, 0x439064, 0xFEF80
SLOT, COUNT, OBJ_SIZE = 0x10FC0, 100, 0x178
GAME_PATH = b"KINGDOM HEARTS HD 1.5+2.5 ReMIX\\Steam\\KHIIFM_MP.png\0"
STEAM_DIR = os.path.join(os.path.expanduser("~"), "Documents", "My Games", "KINGDOM HEARTS HD 1.5+2.5 ReMIX", "Steam")
STATE = os.path.join(HERE, "coop_saves.txt")


def save_dir():
    dirs = [d for d in glob.glob(os.path.join(STEAM_DIR, "*")) if os.path.isfile(os.path.join(d, "KHIIFM_WW.png"))]
    if len(dirs) != 1:
        sys.exit(f"expected one Steam save folder with KHIIFM_WW.png, found {dirs}")
    return dirs[0]


def prepare():
    d = save_dir()
    src, dst = os.path.join(d, "KHIIFM_WW.png"), os.path.join(d, "KHIIFM_MP.png")
    if os.path.exists(dst):
        print("already there:", dst); return
    data = open(src, "rb").read()                      # read only: the solo file is never written
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    out, p = bytearray(data[:8]), 8
    while p < len(data):
        n, t = struct.unpack(">I4s", data[p:p + 8])
        if t != b"sqEX":
            out += data[p:p + 12 + n]
        p += 12 + n
        if t == b"IEND":
            break
    open(dst, "wb").write(out)
    print(f"created {dst} ({len(out)} bytes, no save data)")


def game():
    from memory import GameMemory
    return GameMemory("KINGDOM HEARTS II FINAL MIX.exe")


def stub(cave, base):
    res, path, code = cave, cave + 0x10, cave + 0x80
    c = bytearray()
    c += b"\x48\x83\xEC\x28"                                    # sub rsp, 0x28
    c += b"\xB9" + struct.pack("<I", OBJ_SIZE)                  # mov ecx, 0x178
    c += b"\x48\xB8" + struct.pack("<Q", base + NEW)            # mov rax, operator new
    c += b"\xFF\xD0"                                            # call rax
    c += b"\x48\x85\xC0"                                        # test rax, rax
    c += b"\x74\x00"; j = len(c) - 1                            # je out
    c += b"\x48\x89\xC1"                                        # mov rcx, rax
    c += b"\xBA" + struct.pack("<I", SLOT)                      # mov edx, slot size
    c += b"\x41\xB8" + struct.pack("<I", COUNT)                 # mov r8d, count
    c += b"\x49\xB9" + struct.pack("<Q", path)                  # mov r9, path
    c += b"\x48\xB8" + struct.pack("<Q", base + CTOR)           # mov rax, SaveFile ctor
    c += b"\xFF\xD0"                                            # call rax
    c += b"\x48\xA3" + struct.pack("<Q", res)                   # mov [res], rax
    c[j] = len(c) - (j + 1)
    c += b"\x48\x83\xC4\x28\xC3"                                # out: add rsp, 0x28; ret
    return path, GAME_PATH, code, bytes(c)


def info(m, obj):
    st, = struct.unpack("<i", m.read(obj + 0x3C, 4))
    count, = struct.unpack("<i", m.read(obj + 0x28, 4))
    name = m.read(obj + 0x144, 0x20).split(b"\0")[0].decode()
    folder = m.read(obj + 0x40, 0x104).split(b"\0")[0].decode(errors="replace")
    dirp, = struct.unpack("<Q", m.read(obj + 0x18, 8))
    used = [i for i in range(count) if m.read(dirp + i * 0x158, 1)[0]]
    return f"state {st}  {folder}{name}  used slots {[u + 1 for u in used]}"


def make():
    m = game()
    k32 = ctypes.windll.kernel32
    k32.VirtualAllocEx.restype = ctypes.c_void_p
    k32.VirtualAllocEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ulong, ctypes.c_ulong]
    k32.CreateRemoteThread.restype = ctypes.c_void_p
    k32.CreateRemoteThread.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p,
                                       ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p]
    k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    solo, = struct.unpack("<Q", m.read(m.base + SAVE_OBJ, 8))
    if not solo:
        sys.exit("the game has no save object yet (still booting?)")
    cave = k32.VirtualAllocEx(m.handle, None, 0x1000, 0x3000, 0x40)
    path, pbytes, code, cbytes = stub(cave, m.base)
    m.write(path, pbytes)
    m.write(code, cbytes)
    t = time.time()
    th = k32.CreateRemoteThread(m.handle, None, 0, code, None, 0, None)
    if not th:
        sys.exit(f"CreateRemoteThread failed ({ctypes.GetLastError()})")
    k32.WaitForSingleObject(th, 15000)
    k32.CloseHandle(th)
    coop, = struct.unpack("<Q", m.read(cave, 8))
    print(f"constructor returned {coop:#x} in {time.time() - t:.2f} s")
    if not coop:
        sys.exit("no object")
    print("coop:", info(m, coop))
    print("solo:", info(m, solo))
    open(STATE, "w").write(f"{m.pid} {solo:#x} {coop:#x}\n")


def show():
    m = game()
    pid, solo, coop = open(STATE).read().split()
    assert int(pid) == m.pid, "made in another game session"
    cur, = struct.unpack("<Q", m.read(m.base + SAVE_OBJ, 8))
    for name, o in (("solo", int(solo, 16)), ("coop", int(coop, 16))):
        print(f"{name}{' (active)' if o == cur else ''}: {info(m, o)}")


{"prepare": prepare, "make": make, "show": show}[sys.argv[1]]()
