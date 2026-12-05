"""Switch the open Load list between the solo and co-op saves in place (no close / reopen).

Why the old in-place refresh (load_refresh.py) crashed the second time: the list build (title menu mode 4) ends,
on its way to browsing (mode 12), with a tail jump at exe+0x2E63AE to exe+0x322730, which creates the list's row
widgets (4 recycled rows for 99 slots) again without freeing the old ones. Here that jump goes through a stub:
when SKIP is set it clears it and returns (keep the rows that exist), otherwise it continues to 0x322730.

    python page_switch.py install            patch the jump (once per game session; also needs coop_file.py make)
    python page_switch.py solo|coop          switch the open list
    python page_switch.py watch [secs]       L1 / R1 on the Load list switch pages (and light the tab)
    python page_switch.py uninstall
"""
import ctypes, os, struct, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)
from memory import GameMemory
import tab_light

SITE, MAKE_ROWS = 0x2E63AE, 0x322730
SAVE_OBJ, MENU, EXIT_FLAG, ANIM_OBJ, PAD0 = 0x79CB10, 0xBEE64C, 0xBEE658, 0xBEF660, 0xBF31A0
L1, R1 = 0x8000, 0x4000
STATE = os.path.join(HERE, "page_switch.txt")
SKIP, CODE = 0x00, 0x40          # cave layout

k32 = ctypes.windll.kernel32
k32.VirtualAllocEx.restype = ctypes.c_void_p
k32.VirtualAllocEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ulong, ctypes.c_ulong]
k32.VirtualProtectEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ulong,
                                 ctypes.POINTER(ctypes.c_ulong)]
k32.FlushInstructionCache.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]

m = GameMemory("KINGDOM HEARTS II FINAL MIX.exe")
site = m.base + SITE


def rel32(src_next, dst):
    d = dst - src_next
    assert -2**31 <= d < 2**31
    return struct.pack("<i", d)


ORIGINAL = b"\xE9" + rel32(site + 5, m.base + MAKE_ROWS)


def alloc_near(target):
    for step in range(1, 0x7000):
        for addr in (target - step * 0x10000, target + step * 0x10000):
            got = k32.VirtualAllocEx(m.handle, addr & ~0xFFFF, 0x1000, 0x3000, 0x40)
            if got:
                return got
    raise OSError("no memory near the game code")


def patch(addr, data):
    old = ctypes.c_ulong()
    k32.VirtualProtectEx(m.handle, addr, len(data), 0x40, ctypes.byref(old))
    m.write(addr, data)
    k32.VirtualProtectEx(m.handle, addr, len(data), old.value, ctypes.byref(old))
    k32.FlushInstructionCache(m.handle, addr, len(data))


FREE_ROWS = 0x322230      # the Load screen's own teardown of exactly what 0x322730 builds (row widgets, list)
FILL_ROWS = 0x323250      # fills the visible rows' content (slot number "%02d", world, level, munny...) from the
                          # save list; the game calls it with 1 after a scroll (exe+0x2E70E8)
CODE_JE = 8               # offset of the je's displacement byte in stub()


def stub(cave):
    """when the flag is set: don't build the rows again; keep the ones that exist and refill their content
    (0x323250(1), what a scroll does) so they show the newly read save set
    (Freeing them with 0x322230 and rebuilding crashed on the second switch: the Load screen's UI elements come
    from a 48-element pool, exe+0x2F74A0 / [exe+0xBEE730]+0x6840, refilled only when the scene starts; the teardown
    doesn't hand everything back, so rebuilding in place runs the pool dry.)"""
    c = bytearray()
    at = lambda: cave + CODE + len(c)
    c += b"\x80\x3D" + rel32(at() + 7, cave + SKIP) + b"\x00"     # cmp byte [flag], 0
    c += b"\x74\x00"                                               # je  go (patched below)
    c += b"\xC6\x05" + rel32(at() + 7, cave + SKIP) + b"\x00"     # mov byte [flag], 0
    c += b"\xB9\x01\x00\x00\x00"                                   # mov ecx, 1
    c += b"\xFF\x25\x00\x00\x00\x00" + struct.pack("<Q", m.base + FILL_ROWS)   # jmp [rip] -> 0x323250 (tail jump)
    go = len(c)
    c[CODE_JE] = go - (CODE_JE + 1)
    c += b"\xFF\x25\x00\x00\x00\x00" + struct.pack("<Q", m.base + MAKE_ROWS)   # go: jmp [rip] -> 0x322730
    return bytes(c)


def stub_rebuild(cave):
    """(crashes on the second switch, see stub) free the old rows (0x322230) first, then build them (0x322730)"""
    c = bytearray()
    at = lambda: cave + CODE + len(c)
    c += b"\x80\x3D" + rel32(at() + 7, cave + SKIP) + b"\x00"     # cmp byte [flag], 0
    c += b"\x74\x00"; j = len(c) - 1                               # je  go
    c += b"\xC6\x05" + rel32(at() + 7, cave + SKIP) + b"\x00"     # mov byte [flag], 0
    c += b"\x51\x52"                                               # push rcx; push rdx   (0x322730's arguments)
    c += b"\x48\x83\xEC\x28"                                       # sub rsp, 0x28        (aligned for the call)
    c += b"\x48\xB8" + struct.pack("<Q", m.base + FREE_ROWS)       # mov rax, 0x322230
    c += b"\xFF\xD0"                                               # call rax
    c += b"\x48\x83\xC4\x28"                                       # add rsp, 0x28
    c += b"\x5A\x59"                                               # pop rdx; pop rcx
    c[j] = len(c) - (j + 1)
    c += b"\xFF\x25\x00\x00\x00\x00" + struct.pack("<Q", m.base + MAKE_ROWS)   # go: jmp [rip] -> 0x322730
    return bytes(c)


LOOP_SITE, TITLE_UPDATE = 0x2E7629, 0x2E5460   # the Load scene task's per-frame call of the title menu update
TICK_A, JOB_TICK = 0x190200, 0x198450          # what the task runs before it each frame (save job dispatcher)
FAST, FAST_CODE, FAST_STEPS = 0x01, 0x100, 24


def fast_stub(cave):
    """called instead of the title update; while FAST is set and the list is being read (mode 4, phase 1) it runs
    the save job + title update up to FAST_STEPS times in the same frame, so reading the slots one by one (about
    5 frames each) takes a few frames in all"""
    c = bytearray()
    at = lambda: cave + FAST_CODE + len(c)
    call = lambda f: b"\xE8" + rel32(at() + 5, m.base + f)
    c += b"\x53\x48\x83\xEC\x20"                                   # push rbx; sub rsp, 0x20
    c += b"\xBB" + struct.pack("<I", FAST_STEPS)                   # mov ebx, steps
    loop = len(c)
    c += call(TITLE_UPDATE)                                        # loop: call title update (result in al)
    c += b"\x84\xC0"; jz = []                                      # test al, al
    c += b"\x75\x00"; jz.append(len(c) - 1)                        # jnz done (the task is ending)
    c += b"\x80\x3D" + rel32(at() + 7, cave + FAST) + b"\x00"     # cmp byte [fast], 0
    c += b"\x74\x00"; jz.append(len(c) - 1)                        # je done
    c += b"\x83\x3D" + rel32(at() + 7, m.base + MENU) + b"\x04"   # cmp dword [mode], 4
    c += b"\x75\x00"; jz.append(len(c) - 1)                        # jne done
    c += b"\x83\x3D" + rel32(at() + 7, m.base + MENU + 4) + b"\x01"   # cmp dword [phase], 1
    c += b"\x75\x00"; jz.append(len(c) - 1)                        # jne done
    c += b"\xFF\xCB"                                               # dec ebx
    c += b"\x74\x00"; jz.append(len(c) - 1)                        # jz done
    c += call(TICK_A)
    c += call(JOB_TICK)
    c += b"\xE9" + struct.pack("<i", loop - (len(c) + 5))          # jmp loop
    done = len(c)
    for j in jz:
        c[j] = done - (j + 1)
    c += b"\x48\x83\xC4\x20\x5B\xC3"                               # add rsp, 0x20; pop rbx; ret  (al kept)
    return bytes(c)


PAGE_SITE = 0x2F86B0          # list paging (0x2F8650): mov rcx, [r15+0x18]; xor ebx, ebx  (r15 = the call's pad copy,
PAGE_ORIGINAL = bytes.fromhex("498b4f1833db")   # r11 = the list). It pages on L1 (bit 15) / R1 (bit 14).
PAGE_CODE = 0x200


def page_stub(cave):
    """on the Load list only, L2 / R2 page instead of L1 / R1 (left to the tab switch): in the pad copy the paging
    reads (held, pressed, released, repeat), L2 0x20000 -> 0x8000 and R2 0x10000 -> 0x4000, L1 / R1 dropped"""
    c = bytearray()
    at = lambda: cave + PAGE_CODE + len(c)
    c += b"\x50\x52"                                               # push rax; push rdx
    c += b"\x48\x8B\x05" + rel32(at() + 7, m.base + 0xBEF650)     # mov rax, [Load list]
    c += b"\x49\x39\xC3"                                           # cmp r11, rax
    c += b"\x75\x00"; j = len(c) - 1                               # jne skip
    for off in (0x00, 0x08, 0x10, 0x18):
        c += b"\x49\x8B\x47" + bytes([off])                        # mov rax, [r15+off]
        c += b"\x48\x89\xC2"                                       # mov rdx, rax
        c += b"\x48\xC1\xEA\x02"                                   # shr rdx, 2
        c += b"\x81\xE2\x00\xC0\x00\x00"                           # and edx, 0xC000
        c += b"\x48\x25\xFF\x3F\xFF\xFF"                           # and rax, ~0xC000
        c += b"\x48\x09\xD0"                                       # or rax, rdx
        c += b"\x49\x89\x47" + bytes([off])                        # mov [r15+off], rax
    c[j] = len(c) - (j + 1)
    c += b"\x5A\x58"                                               # skip: pop rdx; pop rax
    c += PAGE_ORIGINAL                                             # mov rcx, [r15+0x18]; xor ebx, ebx
    c += b"\xE9" + rel32(at() + 5, m.base + PAGE_SITE + 6)         # jmp back
    return bytes(c)


def install_page(c):
    cur = m.read(m.base + PAGE_SITE, 6)
    if cur == PAGE_ORIGINAL:
        m.write(c + PAGE_CODE, page_stub(c))
        patch(m.base + PAGE_SITE, b"\xE9" + rel32(m.base + PAGE_SITE + 5, c + PAGE_CODE) + b"\x90")
        return "L2/R2 paging installed"
    return f"paging site already patched or unexpected: {cur.hex()}"


def cave():
    pid, c = open(STATE).read().split()
    assert int(pid) == m.pid, "installed in another game session"
    return int(c, 16)


def state():
    return struct.unpack("<iii", m.read(m.base + MENU, 12))


def anim():
    return struct.unpack("<Q", m.read(m.base + ANIM_OBJ, 8))[0]


def on_list():
    return state()[:2] == (12, 1) and m.read(m.base + EXIT_FLAG, 1)[0] == 0 and anim() != 0


_sprites = [None]


def light(to):
    if not (_sprites[0] and tab_light.valid(m, _sprites[0])):
        _sprites[0] = tab_light.find(m)
    if _sprites[0]:
        tab_light.light(m, _sprites[0], "coop" if to == "coop" else "load")


def switch(to):
    spid, solo, coop = open(os.path.join(HERE, "coop_saves.txt")).read().split()
    assert int(spid) == m.pid, "run coop_file.py make in this game session"
    if not on_list():
        return f"not on the Load list {state()}"
    t0 = time.time()
    c = cave()
    m.write(m.base + SAVE_OBJ, struct.pack("<Q", int(coop if to == "coop" else solo, 16)))
    m.write(c + SKIP, b"\x01")
    m.write(c + FAST, b"\x01")
    a = anim()
    m.write(m.base + MENU, struct.pack("<iii", 4, 1, 0xA))     # re-read the list (load_refresh.py's way)
    m.write(a + 0x1D4, struct.pack("<i", 5))                   # what exe+0x323A30 waits for
    light(to)                                                  # the tab lights at once
    end = time.time() + 5
    try:
        while time.time() < end:
            if on_list() and m.read(c + SKIP, 1)[0] == 0:
                return f"now showing {to} saves in place ({time.time() - t0:.2f} s)"
            time.sleep(0.002)
        return f"didn't get back to browsing {state()} skip={m.read(c + SKIP, 1)[0]}"
    finally:
        m.write(c + FAST, b"\x00")


LOOP_ORIGINAL = b"\xE8" + rel32(m.base + LOOP_SITE + 5, m.base + TITLE_UPDATE)


def install_fast(c):
    cur = m.read(m.base + LOOP_SITE, 5)
    if cur == LOOP_ORIGINAL:
        m.write(c + FAST_CODE, fast_stub(c))
        patch(m.base + LOOP_SITE, b"\xE8" + rel32(m.base + LOOP_SITE + 5, c + FAST_CODE))
        return "fast list reading installed"
    return f"fast site already patched or unexpected: {cur.hex()}"


cmd = sys.argv[1]
if cmd == "fast":
    print(install_fast(cave()))
elif cmd == "paging":
    print(install_page(cave()))
elif cmd == "restub":
    c = cave()
    assert m.read(c + SKIP, 1)[0] == 0
    m.write(c + CODE, stub(c))
    print("stub rewritten")
elif cmd == "install":
    cur = m.read(site, 5)
    if cur != ORIGINAL:
        sys.exit(f"site already patched or unexpected: {cur.hex()}")
    c = alloc_near(site)
    m.write(c + CODE, stub(c))
    patch(site, b"\xE9" + rel32(site + 5, c + CODE))
    open(STATE, "w").write(f"{m.pid} {c:#x}\n")
    print(f"installed, cave {c:#x};", install_fast(c) + ";", install_page(c))
elif cmd == "uninstall":
    if m.read(site, 5) != ORIGINAL:
        patch(site, ORIGINAL)
    if m.read(m.base + LOOP_SITE, 5) != LOOP_ORIGINAL:
        patch(m.base + LOOP_SITE, LOOP_ORIGINAL)
    if m.read(m.base + PAGE_SITE, 6) != PAGE_ORIGINAL:
        patch(m.base + PAGE_SITE, PAGE_ORIGINAL)
    print("uninstalled")
elif cmd in ("solo", "coop"):
    print(switch(cmd))
elif cmd == "watch":
    spid, solo, coop = open(os.path.join(HERE, "coop_saves.txt")).read().split()
    end = time.time() + (float(sys.argv[2]) if len(sys.argv) > 2 else 600)
    print("watching: L1 / R1 on the Load list switch pages in place", flush=True)
    before, was_on = 0, False
    while time.time() < end:
        try:
            h = struct.unpack("<Q", m.read(m.base + PAD0, 8))[0]
            now_on = on_list()
        except OSError:
            print("game gone"); break
        cur = struct.unpack("<Q", m.read(m.base + SAVE_OBJ, 8))[0]
        if now_on and not was_on:            # the Load screen just opened: light the tab of the set it shows
            light("coop" if cur == int(coop, 16) else "solo")
        if h & ~before & (L1 | R1) and now_on:
            print(switch("solo" if cur == int(coop, 16) else "coop"), flush=True)
        was_on = now_on
        before = h
        time.sleep(0.005)
