"""Light the active Load-screen tab ("Load" or "Co-op" pill) by editing the loaded "load" layout in memory.

The layout (menu/us/save.2ld, built by make_coop_tab.py) is in memory as a SEQD block; the game reads its sprites
and animations every frame, so changing them shows at once:
  - "Load" pill: the body (sprite group 41) of animation groups 52 / 53 / 54, tinted by the animation colour
  - "Co-op" pill: the last three animations of the header's groups 21 / 22 / 23 (body 41, outline 42, text 94);
    its text is sprite 122 (cell 80,2-126,19)
  - the glowing orb: the "Load" pill element draws it at its animation group's LightPositionX (52 / 53 / 54),
    moved over the active pill
  - "Load" text: drawn by that element from its text pointer (+0x1F8) in its text colour (+0x208)
Active: body red 0x50 and bright text; inactive: half-red body and grey text.

    python tab_light.py find            where the layout sits in the game's memory
    python tab_light.py solo|coop       "Load" lit / "Co-op" lit
"""
import ctypes, struct, sys, os
from ctypes import wintypes
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
from memory import GameMemory

SPRITE, ANIM, AGROUP = 0x2C, 0x90, 0x24          # record sizes in a SEQD
COLORS_AT = 0x18                                   # sprite: 4 vertex colours
A_GROUP, A_TX, A_COLOR = 0x04, 0x10, 0x88          # animation: sprite group, translate x start/end, colour start/end
LOAD_TEXT, COOP_TEXT = 22, 122
CELLS = {"load": (1, 70, 115, 87), "coop": (80, 2, 126, 19)}
HEADER, PILL = (21, 22, 23), (52, 53, 54)
BODY = 41
DX = 122                                           # make_coop_tab.py --dx
TEXT_LIT, TEXT_DIM = 0x80FFFFFF, 0x80909090        # Co-op text sprite (the texture's glyphs are half grey)
RED, RED_DIM = 0x50, 0x28                          # body tint (the alpha byte is left to the fades)


class MBI(ctypes.Structure):
    _fields_ = [("BaseAddress", ctypes.c_void_p), ("AllocationBase", ctypes.c_void_p), ("AllocationProtect", wintypes.DWORD),
                ("PartitionId", wintypes.WORD), ("RegionSize", ctypes.c_size_t), ("State", wintypes.DWORD),
                ("Protect", wintypes.DWORD), ("Type", wintypes.DWORD)]


def regions(m):
    k32 = ctypes.windll.kernel32
    k32.VirtualQueryEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(MBI), ctypes.c_size_t]
    addr, mbi = 0, MBI()
    while k32.VirtualQueryEx(m.handle, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi)):
        base, size = mbi.BaseAddress or 0, mbi.RegionSize
        if mbi.State == 0x1000 and mbi.Protect in (0x04, 0x40) and size < 0x40000000:   # committed RW / RWX
            yield base, size
        addr = base + size
        if addr >= 0x7FFFFFFFFFFF:
            break


def cell(k):
    return struct.pack("<4i", *CELLS[k]) + b"\0" * 8


class Layout:
    """the "load" layout's SEQD in memory"""
    def __init__(self, m, seqd):
        self.m, self.seqd = m, seqd
        h = struct.unpack("<10I", m.read(seqd + 8, 40))
        self.sprites = seqd + 4 + h[1]
        self.anims, self.agroups = seqd + h[7], seqd + h[9]

    def group(self, g):
        first, count = struct.unpack("<hh", self.m.read(self.agroups + g * AGROUP, 4))
        return [self.anims + (first + k) * ANIM for k in range(count)]

    def sprite_group(self, a):
        return struct.unpack("<i", self.m.read(a + A_GROUP, 4))[0]


def find(m):
    """the "load" layout with the Co-op pill: LOAD's text sprite and, 100 sprites on, Co-op's"""
    p, gap = cell("load"), (COOP_TEXT - LOAD_TEXT) * SPRITE
    for base, size in regions(m):
        try:
            data = m.read(base, size)
        except OSError:
            continue
        i = data.find(p)
        while i >= 0:
            if data[i + gap:i + gap + 24] == cell("coop"):
                seqd = base + i - LOAD_TEXT * SPRITE - 0x34
                if valid(m, seqd):
                    return seqd
            i = data.find(p, i + 1)
    return None


def valid(m, seqd):
    try:
        if m.read(seqd, 4) != b"SEQD":
            return False
        L = Layout(m, seqd)
        if m.read(L.sprites + COOP_TEXT * SPRITE, 24) != cell("coop"):
            return False
        return all([L.sprite_group(a) for a in L.group(g)[-3:]][:2] == [BODY, 42] for g in HEADER)
    except OSError:
        return False


def tint(m, a, rgb):
    """set an animation's colour (start and end), keeping the alpha of each (the fades)"""
    c0, c1 = struct.unpack("<II", m.read(a + A_COLOR, 8))
    m.write(a + A_COLOR, struct.pack("<II", (c0 & 0xFF000000) | rgb, (c1 & 0xFF000000) | rgb))


LOAD_MSG = bytes([0x39, 0xA8, 0x9A, 0x9D, 0x00])     # "Load" (sys msg 0x8A7F) in the game's text encoding
TEXT_ELEM_VTBL = 0x5B1AA0                            # RVA: the UI element class that draws the pill and its text
E_TEXT, E_TEXT_COLOR = 0x1F8, 0x208                  # element: text pointer, text colour
LOAD_TEXT_LIT, LOAD_TEXT_DIM = 0x80E5E5E5, 0x80707070
G_LIGHT = 0x10                                       # animation group: LightPositionX (the pill's glowing orb)
LIGHT_X = 100

_elem = {}


def load_text_element(m):
    """the UI element that draws the "Load" pill (made when the Load screen opens; its text points at the message)"""
    def ok(e):
        try:
            return (struct.unpack("<Q", m.read(e, 8))[0] == m.base + TEXT_ELEM_VTBL
                    and struct.unpack("<Q", m.read(e + E_TEXT, 8))[0] == _elem.get("msg"))
        except OSError:
            return False
    if _elem.get("e") and ok(_elem["e"]):
        return _elem["e"]
    if not _elem.get("msg"):
        for base, size in regions(m):
            try:
                d = m.read(base, size)
            except OSError:
                continue
            i = d.find(LOAD_MSG)
            while i > 0 and d[i - 1] != 0:
                i = d.find(LOAD_MSG, i + 1)
            if i > 0:
                _elem["msg"] = base + i
                break
    pat = struct.pack("<Q", _elem.get("msg", 0))
    for base, size in regions(m):
        try:
            d = m.read(base, size)
        except OSError:
            continue
        i = d.find(pat)
        while i >= 0:
            if ok(base + i - E_TEXT):
                _elem["e"] = base + i - E_TEXT
                return _elem["e"]
            i = d.find(pat, i + 1)
    return None


def light(m, seqd, active):
    L = Layout(m, seqd)
    coop = active == "coop"
    for g in PILL:                                             # the "Load" pill's body, and its orb
        for a in L.group(g):
            if L.sprite_group(a) == BODY:
                tint(m, a, RED_DIM if coop else RED)
        m.write(L.agroups + g * AGROUP + G_LIGHT, struct.pack("<i", LIGHT_X + (DX if coop else 0)))
    for g in HEADER:
        tint(m, L.group(g)[-3], RED if coop else RED_DIM)     # the Co-op pill's body
    c = TEXT_LIT if coop else TEXT_DIM
    m.write(L.sprites + COOP_TEXT * SPRITE + COLORS_AT, struct.pack("<4I", c, c, c, c))
    e = load_text_element(m)
    if e:
        m.write(e + E_TEXT_COLOR, struct.pack("<I", LOAD_TEXT_DIM if coop else LOAD_TEXT_LIT))


if __name__ == "__main__":
    m = GameMemory("KINGDOM HEARTS II FINAL MIX.exe")
    seqd = find(m)
    if seqd is None:
        sys.exit("the Load layout with the Co-op pill isn't in memory (open the Load screen with the mod built)")
    if sys.argv[1] == "find":
        print(f"layout at {seqd:#x}")
    else:
        light(m, seqd, "load" if sys.argv[1] == "solo" else "coop")
        print(sys.argv[1], "lit")
