"""Co-op save page on the Load screen: a second set of 99 save slots (KHIIFM_MP.png, next to the game's own
KHIIFM_WW.png) behind a "Co-op" tab. L1 / R1 on the Load list switch between the two pages in place; L2 / R2 page
through the slots instead (the game's own L1 / R1 paging, moved). Saving after loading a co-op save writes to the
co-op file.

The launcher runs this on a thread for as long as the game runs (SavePage(pid).run(stop)). It needs the mod's Load
screen layout (menu/us/save.2ld with the Co-op pill, tools/re/make_coop_tab.py). Everything it puts into the game
(the co-op save object, three small hooks) is made once per game process; its state is kept in the game's memory
(a code cave found through the first hook), so a restarted launcher picks it up instead of doing it again.

How it works (reverse engineered with tools/re/*; RVAs in the Steam exe):
 - the save set: the global SaveFile* at 0x79CB10. The co-op one is a second object made by the game's own
   constructor 0xFEF80(new(0x178), 0x10FC0, 100, "...\\KHIIFM_MP.png") on a remote thread. A file without save
   data (KHIIFM_WW.png's image minus its sqEX chunk) is written out by the game as an empty set.
 - switching: point 0x79CB10 at the other object and re-run the Load list build (title menu mode 4/1/0xA, anim
   object +0x1D4 = 5). The build ends with a tail jump (0x2E63AE) to 0x322730, which creates the row widgets again
   from a 48-element UI pool that only refills when the scene starts: hook 1 sends that jump, during a switch, to
   0x323250(1) instead, the visible rows' content refill a scroll uses.
 - speed: the build reads the used slots one by one, about 5 frames each; hook 2 (the Load scene task's call of the
   title update, 0x2E7629) runs the save job + update up to 24 times a frame during a switch.
 - paging: hook 3, in the list paging code (0x2F86B0), swaps L2 / R2 in for L1 / R1 on the Load list only.
 - the tabs: the "load" layout (SEQD) in memory: pill bodies tinted by their animation colour, the Co-op text
   sprite's colour, the "Load" text element's colour (+0x208), and the orb (the Load pill's LightPositionX).
"""
import ctypes, glob, os, struct, threading, time
from ctypes import wintypes

from memory import GameMemory

GAME_EXE = "KINGDOM HEARTS II FINAL MIX.exe"
STEAM_DIR = os.path.join(os.path.expanduser("~"), "Documents", "My Games", "KINGDOM HEARTS HD 1.5+2.5 ReMIX", "Steam")
SOLO_FILE, COOP_FILE = "KHIIFM_WW.png", "KHIIFM_MP.png"
COOP_GAME_PATH = b"KINGDOM HEARTS HD 1.5+2.5 ReMIX\\Steam\\KHIIFM_MP.png\0"

# game (RVAs)
SAVE_OBJ, NEW, CTOR = 0x79CB10, 0x439064, 0xFEF80
SLOT_SIZE, SLOTS, OBJ_SIZE = 0x10FC0, 100, 0x178
SO_NAME = 0x144                                       # SaveFile: file name
MENU, EXIT_FLAG, ANIM_OBJ, LIST, PAD0 = 0xBEE64C, 0xBEE658, 0xBEF660, 0xBEF650, 0xBF31A0
L1, R1 = 0x8000, 0x4000
SITE, MAKE_ROWS, FILL_ROWS = 0x2E63AE, 0x322730, 0x323250
LOOP_SITE, TITLE_UPDATE, TICK_A, JOB_TICK = 0x2E7629, 0x2E5460, 0x190200, 0x198450
PAGE_SITE = 0x2F86B0
PAGE_ORIGINAL = bytes.fromhex("498b4f1833db")         # mov rcx, [r15+0x18]; xor ebx, ebx
FAST_STEPS = 24

# boot straight to the title (found with tools/re/boot_patch.py): the title task (0x2B4590) first runs the copyright
# screen (0x2B64E0 / 0x2B53E0, when 0x150AD0 says it's the first boot), then starts the title background layout at
# sequence 8 (the long Sora sketch intro) and the menu at 0xC / 0xD (its fade in). The patches skip the copyright
# screen and start both where a return to the title does (background 0x11, menu 0xE). (rva, original, new)
INTRO_SKIP = ((0x2B463F, "74", "eb"),                        # je -> jmp: no copyright screen
              (0x2B46EB, "418d7c24f4", "bf11000000"),        # lea edi, [r12-0xC] -> mov edi, 0x11: background
              (0x2B4749, "ba0d000000", "ba0e000000"),        # mov edx, 0xD -> 0xE: menu
              (0x2B4752, "ba0c000000", "ba0e000000"))        # mov edx, 0xC -> 0xE: menu

# the cave (one page near the exe)
C_SKIP, C_FAST, C_SOLO, C_COOP, C_MAGIC, C_RESULT = 0x00, 0x01, 0x08, 0x10, 0x18, 0x20
C_SITE, C_LOOP, C_PAGE, C_PATH, C_CTOR = 0x40, 0x100, 0x200, 0x400, 0x480
MAGIC = b"KH2SAVEP"

# the "load" layout (make_coop_tab.py)
SPRITE, ANIM, AGROUP = 0x2C, 0x90, 0x24
COLORS_AT, A_GROUP, A_COLOR, G_LIGHT = 0x18, 0x04, 0x88, 0x10
LOAD_TEXT, COOP_TEXT = 22, 122
CELLS = {"load": (1, 70, 115, 87), "coop": (80, 2, 126, 19)}
HEADER, PILL, BODY, EDGE = (21, 22, 23), (52, 53, 54), 41, 42
DX, LIGHT_X = 122, 100
TEXT_LIT, TEXT_DIM = 0x80FFFFFF, 0x80909090
RED, RED_DIM = 0x50, 0x28
LOAD_MSG = bytes([0x39, 0xA8, 0x9A, 0x9D, 0x00])     # "Load" (sys msg 0x8A7F) in the game's text encoding
TEXT_ELEM_VTBL, E_TEXT, E_TEXT_COLOR = 0x5B1AA0, 0x1F8, 0x208
LOAD_TEXT_LIT, LOAD_TEXT_DIM = 0x80E5E5E5, 0x80707070

k32 = ctypes.windll.kernel32
k32.VirtualAllocEx.restype = ctypes.c_void_p
k32.VirtualAllocEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ulong, ctypes.c_ulong]
k32.VirtualProtectEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ulong,
                                 ctypes.POINTER(ctypes.c_ulong)]
k32.FlushInstructionCache.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
k32.CreateRemoteThread.restype = ctypes.c_void_p
k32.CreateRemoteThread.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p,
                                   ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p]
k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
k32.CloseHandle.argtypes = [ctypes.c_void_p]


class MBI(ctypes.Structure):
    _fields_ = [("BaseAddress", ctypes.c_void_p), ("AllocationBase", ctypes.c_void_p),
                ("AllocationProtect", wintypes.DWORD), ("PartitionId", wintypes.WORD), ("RegionSize", ctypes.c_size_t),
                ("State", wintypes.DWORD), ("Protect", wintypes.DWORD), ("Type", wintypes.DWORD)]


k32.VirtualQueryEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(MBI), ctypes.c_size_t]


def rel32(src_next, dst):
    d = dst - src_next
    assert -2 ** 31 <= d < 2 ** 31
    return struct.pack("<i", d)


def save_dir():
    """the Steam save folder with the solo saves (the most recently written one if there are several)"""
    dirs = [d for d in glob.glob(os.path.join(STEAM_DIR, "*")) if os.path.isfile(os.path.join(d, SOLO_FILE))]
    return max(dirs, key=lambda d: os.path.getmtime(os.path.join(d, SOLO_FILE))) if dirs else None


def prepare_file():
    """make KHIIFM_MP.png if it's missing: the solo file's image without its save data (sqEX chunk); the game
    writes it out as an empty save set. The solo file is only read."""
    d = save_dir()
    if not d:
        return None
    dst = os.path.join(d, COOP_FILE)
    if not os.path.exists(dst):
        data = open(os.path.join(d, SOLO_FILE), "rb").read()
        if data[:8] != b"\x89PNG\r\n\x1a\n":
            return None
        out, p = bytearray(data[:8]), 8
        while p < len(data):
            n, t = struct.unpack(">I4s", data[p:p + 8])
            if t != b"sqEX":
                out += data[p:p + 12 + n]
            p += 12 + n
            if t == b"IEND":
                break
        with open(dst, "wb") as f:
            f.write(out)
    return dst


class SavePage:
    def __init__(self, pid=None, log=print):
        self.log = log
        self.m = GameMemory(GAME_EXE, pid=pid)
        self.cave = self.solo = self.coop = None
        self.seqd = None
        self.elem, self.msg = None, None

    # --- memory helpers -------------------------------------------------------------------------------------
    def q(self, a):
        return struct.unpack("<Q", self.m.read(a, 8))[0]

    def patch(self, addr, data):
        old = ctypes.c_ulong()
        k32.VirtualProtectEx(self.m.handle, addr, len(data), 0x40, ctypes.byref(old))
        self.m.write(addr, data)
        k32.VirtualProtectEx(self.m.handle, addr, len(data), old.value, ctypes.byref(old))
        k32.FlushInstructionCache(self.m.handle, addr, len(data))

    def regions(self):
        addr, mbi = 0, MBI()
        while k32.VirtualQueryEx(self.m.handle, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi)):
            base, size = mbi.BaseAddress or 0, mbi.RegionSize
            if mbi.State == 0x1000 and mbi.Protect in (0x04, 0x40) and size < 0x10000000:
                yield base, size
            addr = base + size
            if addr >= 0x7FFFFFFFFFFF:
                break

    def alloc_near(self, target):
        for step in range(1, 0x7000):
            for addr in (target - step * 0x10000, target + step * 0x10000):
                got = k32.VirtualAllocEx(self.m.handle, addr & ~0xFFFF, 0x1000, 0x3000, 0x40)
                if got:
                    return got
        raise OSError("no memory near the game code")

    def file_name(self, obj):
        return self.m.read(obj + SO_NAME, 0x20).split(b"\0")[0].decode(errors="replace").lstrip("\\/")

    def skip_intro(self):
        """boot straight to the title (INTRO_SKIP). Must be in before the title task starts (~8 s into boot);
        harmless later (returning to the title takes the same path)."""
        for rva, old, new in INTRO_SKIP:
            if self.m.read(self.m.base + rva, len(old) // 2) == bytes.fromhex(old):
                self.patch(self.m.base + rva, bytes.fromhex(new))

    # --- the hooks ------------------------------------------------------------------------------------------
    def site_original(self):
        return b"\xE9" + rel32(self.m.base + SITE + 5, self.m.base + MAKE_ROWS)

    def loop_original(self):
        return b"\xE8" + rel32(self.m.base + LOOP_SITE + 5, self.m.base + TITLE_UPDATE)

    def stub_site(self, cave):
        """hook 1: during a switch (SKIP) keep the rows and refill them, otherwise build them as the game does"""
        b, c = self.m.base, bytearray()
        at = lambda: cave + C_SITE + len(c)
        c += b"\x80\x3D" + rel32(at() + 7, cave + C_SKIP) + b"\x00"      # cmp byte [skip], 0
        c += b"\x74\x00"; j = len(c) - 1                                   # je go
        c += b"\xC6\x05" + rel32(at() + 7, cave + C_SKIP) + b"\x00"      # mov byte [skip], 0
        c += b"\xB9\x01\x00\x00\x00"                                       # mov ecx, 1
        c += b"\xFF\x25\x00\x00\x00\x00" + struct.pack("<Q", b + FILL_ROWS)   # jmp 0x323250 (tail)
        c[j] = len(c) - (j + 1)
        c += b"\xFF\x25\x00\x00\x00\x00" + struct.pack("<Q", b + MAKE_ROWS)   # go: jmp 0x322730
        return bytes(c)

    def stub_loop(self, cave):
        """hook 2: during a switch (FAST) and while the list is read (mode 4, phase 1), run the save job + title
        update several times a frame"""
        b, c = self.m.base, bytearray()
        at = lambda: cave + C_LOOP + len(c)
        call = lambda f: b"\xE8" + rel32(at() + 5, b + f)
        c += b"\x53\x48\x83\xEC\x20"                                       # push rbx; sub rsp, 0x20
        c += b"\xBB" + struct.pack("<I", FAST_STEPS)                       # mov ebx, steps
        loop, outs = len(c), []
        c += call(TITLE_UPDATE)                                            # loop: title update (al: task ends)
        c += b"\x84\xC0\x75\x00"; outs.append(len(c) - 1)                  # test al, al; jnz done
        c += b"\x80\x3D" + rel32(at() + 7, cave + C_FAST) + b"\x00"       # cmp byte [fast], 0
        c += b"\x74\x00"; outs.append(len(c) - 1)                          # je done
        c += b"\x83\x3D" + rel32(at() + 7, b + MENU) + b"\x04"            # cmp dword [mode], 4
        c += b"\x75\x00"; outs.append(len(c) - 1)                          # jne done
        c += b"\x83\x3D" + rel32(at() + 7, b + MENU + 4) + b"\x01"        # cmp dword [phase], 1
        c += b"\x75\x00"; outs.append(len(c) - 1)                          # jne done
        c += b"\xFF\xCB\x74\x00"; outs.append(len(c) - 1)                  # dec ebx; jz done
        c += call(TICK_A) + call(JOB_TICK)
        c += b"\xE9" + struct.pack("<i", loop - (len(c) + 5))              # jmp loop
        for o in outs:
            c[o] = len(c) - (o + 1)
        c += b"\x48\x83\xC4\x20\x5B\xC3"                                   # done: add rsp, 0x20; pop rbx; ret
        return bytes(c)

    def stub_page(self, cave):
        """hook 3: on the Load list, L2 / R2 page (in the pad copy the paging reads: L2 -> L1's bit, R2 -> R1's)"""
        b, c = self.m.base, bytearray()
        at = lambda: cave + C_PAGE + len(c)
        c += b"\x50\x52"                                                   # push rax; push rdx
        c += b"\x48\x8B\x05" + rel32(at() + 7, b + LIST)                  # mov rax, [Load list]
        c += b"\x49\x39\xC3\x75\x00"; j = len(c) - 1                       # cmp r11, rax; jne skip
        for off in (0x00, 0x08, 0x10, 0x18):                               # held, pressed, released, repeat
            c += b"\x49\x8B\x47" + bytes([off])                            # mov rax, [r15+off]
            c += b"\x48\x89\xC2\x48\xC1\xEA\x02"                           # mov rdx, rax; shr rdx, 2
            c += b"\x81\xE2\x00\xC0\x00\x00"                               # and edx, 0xC000
            c += b"\x48\x25\xFF\x3F\xFF\xFF\x48\x09\xD0"                   # and rax, ~0xC000; or rax, rdx
            c += b"\x49\x89\x47" + bytes([off])                            # mov [r15+off], rax
        c[j] = len(c) - (j + 1)
        c += b"\x5A\x58" + PAGE_ORIGINAL                                   # skip: pop rdx; pop rax; (original)
        c += b"\xE9" + rel32(at() + 5, b + PAGE_SITE + 6)                  # jmp back
        return bytes(c)

    def stub_ctor(self, cave):
        """run on a remote thread: [result] = SaveFile(new(0x178), slot size, 100, co-op path)"""
        b, c = self.m.base, bytearray()
        c += b"\x48\x83\xEC\x28\xB9" + struct.pack("<I", OBJ_SIZE)         # sub rsp, 0x28; mov ecx, 0x178
        c += b"\x48\xB8" + struct.pack("<Q", b + NEW) + b"\xFF\xD0"         # call operator new
        c += b"\x48\x85\xC0\x74\x00"; j = len(c) - 1                       # test rax, rax; je out
        c += b"\x48\x89\xC1\xBA" + struct.pack("<I", SLOT_SIZE)            # mov rcx, rax; mov edx, slot size
        c += b"\x41\xB8" + struct.pack("<I", SLOTS)                        # mov r8d, 100
        c += b"\x49\xB9" + struct.pack("<Q", cave + C_PATH)                # mov r9, path
        c += b"\x48\xB8" + struct.pack("<Q", b + CTOR) + b"\xFF\xD0"        # call SaveFile ctor
        c += b"\x48\xA3" + struct.pack("<Q", cave + C_RESULT)              # mov [result], rax
        c[j] = len(c) - (j + 1)
        c += b"\x48\x83\xC4\x28\xC3"                                       # out: add rsp, 0x28; ret
        return bytes(c)

    def find_cave(self):
        """the cave of an earlier install in this game process (through hook 1's jump), if it has our marker"""
        cur = self.m.read(self.m.base + SITE, 5)
        if cur[0] != 0xE9 or cur == self.site_original():
            return None
        cave = self.m.base + SITE + 5 + struct.unpack("<i", cur[1:])[0] - C_SITE
        try:
            return cave if self.m.read(cave + C_MAGIC, 8) == MAGIC else None
        except OSError:
            return None

    def install(self):
        """once per game process: the co-op save object and the three hooks (False: not ready yet, try again)"""
        b = self.m.base
        cave = self.find_cave()
        if cave:
            self.cave, self.solo, self.coop = cave, self.q(cave + C_SOLO), self.q(cave + C_COOP)
            return True
        solo = self.q(b + SAVE_OBJ)
        if not solo:
            return False                                                   # still booting
        if self.file_name(solo) != SOLO_FILE:
            self.log(f"save page: the game's save set is {self.file_name(solo)!r}, not the solo one; not installing")
            return None
        # leftovers of the reverse-engineering scripts (same hooks, no marker): put the game's code back first
        for site, orig in ((SITE, self.site_original()), (LOOP_SITE, self.loop_original()),
                           (PAGE_SITE, PAGE_ORIGINAL)):
            if self.m.read(b + site, len(orig)) != orig:
                self.patch(b + site, orig)
        if not prepare_file():
            self.log("save page: no solo save file found; not installing")
            return None
        cave = self.alloc_near(b + SITE)
        self.m.write(cave + C_PATH, COOP_GAME_PATH)
        self.m.write(cave + C_CTOR, self.stub_ctor(cave))
        th = k32.CreateRemoteThread(self.m.handle, None, 0, cave + C_CTOR, None, 0, None)
        if not th:
            raise OSError(f"CreateRemoteThread failed ({ctypes.GetLastError()})")
        k32.WaitForSingleObject(th, 15000)
        k32.CloseHandle(th)
        coop = self.q(cave + C_RESULT)
        if not coop:
            raise OSError("the co-op save set couldn't be made")
        self.m.write(cave + C_SOLO, struct.pack("<QQ", solo, coop) + MAGIC)
        self.m.write(cave + C_SITE, self.stub_site(cave))
        self.m.write(cave + C_LOOP, self.stub_loop(cave))
        self.m.write(cave + C_PAGE, self.stub_page(cave))
        self.patch(b + LOOP_SITE, b"\xE8" + rel32(b + LOOP_SITE + 5, cave + C_LOOP))
        self.patch(b + PAGE_SITE, b"\xE9" + rel32(b + PAGE_SITE + 5, cave + C_PAGE) + b"\x90")
        self.patch(b + SITE, b"\xE9" + rel32(b + SITE + 5, cave + C_SITE))   # last: it marks the install
        self.cave, self.solo, self.coop = cave, solo, coop
        self.log("save page: co-op saves ready (L1 / R1 on the Load screen)")
        return True

    # --- the Load list ----------------------------------------------------------------------------------------
    def state(self):
        return struct.unpack("<iii", self.m.read(self.m.base + MENU, 12))

    def on_list(self):
        b = self.m.base
        return self.state()[:2] == (12, 1) and self.m.read(b + EXIT_FLAG, 1)[0] == 0 and self.q(b + ANIM_OBJ) != 0

    def showing(self):
        return "coop" if self.q(self.m.base + SAVE_OBJ) == self.coop else "solo"

    def switch(self, to):
        b, cave = self.m.base, self.cave
        if not self.on_list():
            return False
        self.m.write(b + SAVE_OBJ, struct.pack("<Q", self.coop if to == "coop" else self.solo))
        self.m.write(cave + C_SKIP, b"\x01\x01")                            # SKIP, FAST
        anim = self.q(b + ANIM_OBJ)
        self.m.write(b + MENU, struct.pack("<iii", 4, 1, 0xA))              # re-read the list
        self.m.write(anim + 0x1D4, struct.pack("<i", 5))                     # (what 0x323A30 waits for)
        self.light(to)
        end = time.time() + 5
        try:
            while time.time() < end:
                if self.on_list() and self.m.read(cave + C_SKIP, 1)[0] == 0:
                    return True
                time.sleep(0.002)
            return False
        finally:
            self.m.write(cave + C_FAST, b"\x00")

    # --- the tabs ---------------------------------------------------------------------------------------------
    def cell(self, k):
        return struct.pack("<4i", *CELLS[k]) + b"\0" * 8

    def layout(self, seqd):
        h = struct.unpack("<10I", self.m.read(seqd + 8, 40))
        return seqd + 4 + h[1], seqd + h[7], seqd + h[9]                    # sprites, animations, groups

    def group(self, agroups, anims, g):
        first, count = struct.unpack("<hh", self.m.read(agroups + g * AGROUP, 4))
        return [anims + (first + k) * ANIM for k in range(count)]

    def sprite_group(self, a):
        return struct.unpack("<i", self.m.read(a + A_GROUP, 4))[0]

    def valid(self, seqd):
        try:
            if self.m.read(seqd, 4) != b"SEQD":
                return False
            sprites, anims, agroups = self.layout(seqd)
            if self.m.read(sprites + COOP_TEXT * SPRITE, 24) != self.cell("coop"):
                return False
            return all([self.sprite_group(a) for a in self.group(agroups, anims, g)[-3:]][:2] == [BODY, EDGE]
                       for g in HEADER)
        except OSError:
            return False

    def find_layout(self):
        if self.seqd and self.valid(self.seqd):
            return self.seqd
        p, gap = self.cell("load"), (COOP_TEXT - LOAD_TEXT) * SPRITE
        for base, size in self.regions():
            try:
                data = self.m.read(base, size)
            except OSError:
                continue
            i = data.find(p)
            while i >= 0:
                if data[i + gap:i + gap + 24] == self.cell("coop"):
                    seqd = base + i - LOAD_TEXT * SPRITE - 0x34
                    if self.valid(seqd):
                        self.seqd = seqd
                        return seqd
                i = data.find(p, i + 1)
        return None

    def text_element(self):
        """the UI element that draws the "Load" pill and its text (made when the Load screen opens)"""
        def ok(e):
            try:
                return self.q(e) == self.m.base + TEXT_ELEM_VTBL and self.q(e + E_TEXT) == self.msg
            except OSError:
                return False
        if self.elem and ok(self.elem):
            return self.elem
        if not self.msg:
            for base, size in self.regions():
                try:
                    d = self.m.read(base, size)
                except OSError:
                    continue
                i = d.find(LOAD_MSG)
                while i > 0 and d[i - 1] != 0:
                    i = d.find(LOAD_MSG, i + 1)
                if i > 0:
                    self.msg = base + i
                    break
            if not self.msg:
                return None
        pat = struct.pack("<Q", self.msg)
        for base, size in self.regions():
            try:
                d = self.m.read(base, size)
            except OSError:
                continue
            i = d.find(pat)
            while i >= 0:
                if ok(base + i - E_TEXT):
                    self.elem = base + i - E_TEXT
                    return self.elem
                i = d.find(pat, i + 1)
        return None

    def tint(self, a, rgb):
        c0, c1 = struct.unpack("<II", self.m.read(a + A_COLOR, 8))
        self.m.write(a + A_COLOR, struct.pack("<II", (c0 & 0xFF000000) | rgb, (c1 & 0xFF000000) | rgb))

    def light(self, active):
        seqd = self.find_layout()
        if not seqd:
            return                                       # (the mod's Load screen isn't built: no tab to light)
        sprites, anims, agroups = self.layout(seqd)
        coop = active == "coop"
        for g in PILL:                                   # the Load pill's body and its orb
            for a in self.group(agroups, anims, g):
                if self.sprite_group(a) == BODY:
                    self.tint(a, RED_DIM if coop else RED)
            self.m.write(agroups + g * AGROUP + G_LIGHT, struct.pack("<i", LIGHT_X + (DX if coop else 0)))
        for g in HEADER:
            self.tint(self.group(agroups, anims, g)[-3], RED if coop else RED_DIM)   # the Co-op pill's body
        c = TEXT_LIT if coop else TEXT_DIM
        self.m.write(sprites + COOP_TEXT * SPRITE + COLORS_AT, struct.pack("<4I", c, c, c, c))
        e = self.text_element()
        if e:
            self.m.write(e + E_TEXT_COLOR, struct.pack("<I", LOAD_TEXT_DIM if coop else LOAD_TEXT_LIT))

    # --- the thread -------------------------------------------------------------------------------------------
    def run(self, stop=None):
        """until the game closes (or stop is set): install once it's booted, then watch L1 / R1 on the Load list"""
        stop = stop or threading.Event()
        try:
            self.skip_intro()
            while not stop.is_set():
                ok = self.install()
                if ok:
                    break
                if ok is None:
                    return
                stop.wait(1)
            before, was_on = 0, False
            while not stop.is_set():
                held = self.q(self.m.base + PAD0)
                now_on = self.on_list()
                if now_on and not was_on:                # the Load screen opened: light the shown page's tab
                    self.light(self.showing())
                if now_on and held & ~before & (L1 | R1):
                    self.switch("solo" if self.showing() == "coop" else "coop")
                    held = self.q(self.m.base + PAD0)
                was_on, before = now_on, held
                stop.wait(0.005)
        except OSError:
            pass                                         # the game closed


def start(pid=None, log=print):
    """run the save page on a daemon thread; returns (thread, stop event)"""
    stop = threading.Event()

    def go():
        sp, end = None, time.time() + 120
        while sp is None and not stop.is_set():          # (just started: the process / exe module may not be up yet)
            try:
                sp = SavePage(pid, log)
                if not sp.m.base:
                    sp = None
                    raise OSError("the game isn't up yet")
            except Exception as e:                       # (incl. ctypes errors while the process is still starting)
                if time.time() > end:
                    log(f"save page: {e}")
                    return
                stop.wait(0.1)                           # (soon: the intro skip must beat the title task)
        try:
            if sp:
                sp.run(stop)
        except (RuntimeError, OSError) as e:
            log(f"save page: {e}")
    t = threading.Thread(target=go, daemon=True, name="save_page")
    t.start()
    return t, stop


if __name__ == "__main__":
    import sys
    print("watching (Ctrl+C to stop)")
    try:
        SavePage(int(sys.argv[1]) if len(sys.argv) > 1 else None).run()
    except KeyboardInterrupt:
        pass
