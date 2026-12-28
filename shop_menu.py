"""A "Buy for Partner" choice in the shop's top menu (Buy / Sell / Synthesize / Buy for Partner / Quit).

How the game builds that menu (Steam 1.0.0.2):
- exe+0x5B8010: a fixed table of 4 entries (0x24 bytes each: +0x00 layout ids, +0x12 the label's message id,
  +0x14 the description's message id, +0x1C..+0x1F story conditions, 0xFF = none). The build loop at exe+0x2A1997
  adds one button per entry the shop offers; which ones it offers is a 4-bit mask (Buy and Sell need the shop to
  sell things, Synthesize needs a moogle) kept at exe+0xB0D3B8.
- exe+0x29DC50 turns the cursor's place into the entry (0 Buy, 1 Sell, 2 Synthesize, 3 Quit) the same way, and the
  menu update (exe+0x29DB5C) acts on it: 0/1 open the buy/sell list (mode 1/4), 2 synthesis, anything else quits.
  exe+0x2A1D40 is the reverse (entry -> place), exe+0x29F210 the mask on its own, exe+0x2A20E4 the description.

What we change:
- Our own 5-entry table in a cave: the original 4 with "Buy for Partner" (a copy of Buy) put in before Quit.
  Every loop over the entries goes to 5, and the masks start with 5 bits, the partner's bit cleared with Buy's.
- The build loop asks exe+0x29F210 (the mask) instead of its own copy of the checks, which only knew 4.
- Picking entry 3 opens the buy list just as Buy does and sets PARTNER (a byte in the cave) to 1; picking Buy sets it
  to 0. savesync.py gifts every purchase made while it's 1 (the item goes to the other player).
- The label and description: GetMessage (exe+0x3AD9A0) returns our text for our two message ids.
"""
from __future__ import annotations

import struct

from anim_hook import Asm2, AnimHook, alloc_near, rel32

TABLE, STEP = 0x5B8010, 0x24
MSG_NAME, MSG_DESC = 0x7F70, 0x7F71     # unused ids (the system messages go up to 0x562D)
GET_MESSAGE, GET_MESSAGE_ORIGINAL = 0x3AD9A0, bytes.fromhex("48895c2408")
DISPATCH, DISPATCH_ORIGINAL = 0x29DB65, bytes.fromhex("3bc6766483f8020f859e000000")
SYNTH_PATH, BUY_PATH, QUIT_PATH = 0x29DB72, 0x29DBCD, 0x29DC10
GATE, GATE_END, GATE_SKIP = 0x2A19A0, 0x2A19CF, 0x2A1A97
GATE_ORIGINAL = bytes.fromhex("0fb6480cf6c101750983fe010f86e5000000f6c102750983fe020f84d7000000"
                              "83fe01770a6639680a0f84c8000000")
MASK_FN = 0x29F210

# cave layout
C_MSG, C_DISPATCH, C_NAME, C_DESC, C_TABLE, C_PARTNER, C_MAGIC = 0x000, 0x080, 0x100, 0x140, 0x200, 0x3F0, 0x3F8
C_PREV = 0x3E8          # GetMessage's bytes before us (another hook's jmp, e.g. config_menu.py's, or the original)
MAGIC = b"KH2SHOP1"
CAVE_SIZE = 0x1000


def enc(s):
    """KH2 text: letters, digits, space and full stop."""
    out = bytearray()
    for c in s:
        if "0" <= c <= "9":
            out.append(0x21 + ord(c) - 48)
        elif "a" <= c <= "z":
            out.append(0x9A + ord(c) - 97)
        elif "A" <= c <= "Z":
            out.append(0x2E + ord(c) - 65)
        elif c == " ":
            out.append(0x01)
        elif c == ".":
            out.append(0x4F)
        else:
            raise ValueError(c)
    return bytes(out) + b"\0"


# (site, original bytes, new bytes); new bytes that are a function of the cave are built in _writes
SMALL = [
    (0x2A1AA1, "83fe04", "83fe05"),        # build loop: 5 entries
    (0x2A1971, "83f804", "83f805"),        # ... the remembered cursor's place
    (0x2A1ACE, "83f804", "83f805"),
    (0x29F219, "0fbae900", "b11f9090"),    # mask: start with 5 bits
    (0x29F234, "83e2fc", "83e2f4"),        # ... the partner's bit goes with Buy's (no shop stock)
    (0x29F24A, "83e0fc", "83e0f4"),        # ... (no items)
    (0x29DC60, "410fbae800", "41b01f9090"),  # place -> entry: same
    (0x29DC7F, "83e1fc", "83e1f4"),
    (0x29DC98, "83e2fc", "83e2f4"),
    (0x29DCB8, "83f904", "83f905"),
    (0x2A1D50, "410fbae800", "41b01f9090"),  # entry -> place: same
    (0x2A1D6F, "83e1fc", "83e1f4"),
    (0x2A1D88, "83e2fc", "83e2f4"),
    (0x2A1DA8, "83f904", "83f905"),
]
LEAS = [  # (site, original, table offset): rip-relative leas of the table
    (0x2A1982, "488d3d99663100", 0x12),   # lea rdi, [label ids]
    (0x2A1990, "4c8d2d79663100", 0x00),   # lea r13, [entries]
    (0x2A20F2, "488d0d2b5f3100", 0x14),   # lea rcx, [description ids]
]


class ShopMenu:
    def __init__(self, mem, log=print):
        self.mem, self.log = mem, log
        self.cave = None
        self.installed = False

    def _at(self, off):
        return self.mem.base + off

    def install(self):
        mem = self.mem
        cur = mem.read(self._at(DISPATCH), 5)
        if cur[0] == 0xE9:   # left in by an earlier run that was killed: take over its cave
            cave = self._at(DISPATCH) + 5 + struct.unpack("<i", cur[1:])[0] - C_DISPATCH
            if mem.read(cave + C_MAGIC, 8) == MAGIC:
                self.cave, self.installed = cave, True
                self.log("shop menu: already patched, reusing it")
                return True
            self.log("shop menu: the shop code is patched by something else; not adding Buy for Partner")
            return False
        problems = [hex(s) for s, o, _ in SMALL if mem.read(self._at(s), len(o) // 2) != bytes.fromhex(o)]
        problems += [hex(s) for s, o, _ in LEAS if mem.read(self._at(s), 7) != bytes.fromhex(o)]
        for site, orig in ((DISPATCH, DISPATCH_ORIGINAL), (GATE, GATE_ORIGINAL)):
            if mem.read(self._at(site), len(orig)) != orig:
                problems.append(hex(site))
        prev = mem.read(self._at(GET_MESSAGE), 5)    # (another hook there, e.g. config_menu.py's: we go first, then it)
        if prev != GET_MESSAGE_ORIGINAL and prev[0] != 0xE9:
            problems.append(hex(GET_MESSAGE))
        if problems:
            self.log("shop menu: unexpected game code at " + ", ".join(problems) + "; not adding Buy for Partner")
            return False
        self.cave = alloc_near(mem, self._at(GET_MESSAGE), CAVE_SIZE)
        mem.write(self.cave + C_PREV, prev)
        self._fill_cave()
        AnimHook._patch(self, self._writes())
        self.installed = True
        self.log(f"shop menu: Buy for Partner added (cave {self.cave:#x})")
        return True

    def uninstall(self):
        if not self.installed:
            return
        writes = [(self._at(s), bytes.fromhex(o)) for s, o, _ in SMALL]
        writes += [(self._at(s), bytes.fromhex(o)) for s, o, _ in LEAS]
        writes += [(self._at(DISPATCH), DISPATCH_ORIGINAL), (self._at(GATE), GATE_ORIGINAL)]
        cur = self.mem.read(self._at(GET_MESSAGE), 5)
        if cur == b"\xE9" + rel32(self._at(GET_MESSAGE) + 5, self.cave + C_MSG):   # (only if we're still first in line)
            writes.append((self._at(GET_MESSAGE), self.mem.read(self.cave + C_PREV, 5)))
        AnimHook._patch(self, writes)   # (the cave stays: a thread may still be on its way out of it)
        self.installed = False

    def partner_mode(self):
        """True while the buy list was opened with Buy for Partner."""
        if not self.installed:
            return False
        try:
            return self.mem.read(self.cave + C_PARTNER, 1)[0] == 1
        except OSError:
            return False

    def _fill_cave(self):
        mem, cave = self.mem, self.cave
        # table: Buy, Sell, Synthesize, Buy for Partner, Quit
        orig = mem.read(self._at(TABLE), 4 * STEP)
        entries = [orig[i * STEP:(i + 1) * STEP] for i in range(4)]
        partner = bytearray(entries[0])
        partner[0x10] = 0   # (Buy's 1 here: not the partner entry's)
        partner[0x12:0x16] = struct.pack("<HH", 0x8000 | MSG_NAME, 0x8000 | MSG_DESC)
        mem.write(cave + C_TABLE, b"".join(entries[:3]) + bytes(partner) + entries[3])
        mem.write(cave + C_NAME, enc("Buy 4 Partner"))
        mem.write(cave + C_DESC, enc("Buy Items for your partner."))
        mem.write(cave + C_PARTNER, b"\0")
        mem.write(cave + C_MAGIC, MAGIC)

        # GetMessage: our ids -> our text
        a = Asm2(cave + C_MSG)
        a.raw(b"\x89\xC8")                                   # mov eax, ecx
        a.raw(b"\x25\xFF\x7F\x00\x00")                       # and eax, 0x7FFF
        a.raw(b"\x3D" + struct.pack("<I", MSG_NAME))         # cmp eax, MSG_NAME
        a.j32(b"\x0F\x84", "name")
        a.raw(b"\x3D" + struct.pack("<I", MSG_DESC))         # cmp eax, MSG_DESC
        a.j32(b"\x0F\x84", "desc")
        prev = mem.read(cave + C_PREV, 5)
        if prev[0] == 0xE9:                                  # the hook before us (config_menu.py's)
            a.rip(b"\xE9", self._at(GET_MESSAGE) + 5 + struct.unpack("<i", prev[1:])[0])
        else:
            a.raw(GET_MESSAGE_ORIGINAL)                      # mov [rsp+8], rbx
            a.rip(b"\xE9", self._at(GET_MESSAGE) + 5)        # jmp back
        a.label("name")
        a.rip(b"\x48\x8D\x05", cave + C_NAME)                # lea rax, [name]
        a.raw(b"\xC3")
        a.label("desc")
        a.rip(b"\x48\x8D\x05", cave + C_DESC)                # lea rax, [desc]
        a.raw(b"\xC3")
        mem.write(cave + C_MSG, a.done32())

        # menu choice (ebx = entry): 0/1 buy/sell, 2 synthesize, 3 buy for partner, else quit
        a = Asm2(cave + C_DISPATCH)
        a.raw(b"\x83\xFB\x01")                               # cmp ebx, 1
        a.j32(b"\x0F\x86", "buysell")                        # jbe
        a.raw(b"\x83\xFB\x02")                               # cmp ebx, 2
        a.rip(b"\x0F\x84", self._at(SYNTH_PATH))             # je synthesize
        a.raw(b"\x83\xFB\x03")                               # cmp ebx, 3
        a.rip(b"\x0F\x85", self._at(QUIT_PATH))              # jne quit
        a.rip(b"\xC6\x05", cave + C_PARTNER, b"\x01")        # mov byte [partner], 1
        a.raw(b"\x31\xDB")                                   # xor ebx, ebx  (the buy list)
        a.rip(b"\xE9", self._at(BUY_PATH))
        a.label("buysell")
        a.raw(b"\x85\xDB")                                   # test ebx, ebx
        a.j32(b"\x0F\x85", "go")                             # (Sell leaves the flag alone)
        a.rip(b"\xC6\x05", cave + C_PARTNER, b"\x00")        # mov byte [partner], 0
        a.label("go")
        a.rip(b"\xE9", self._at(BUY_PATH))
        mem.write(cave + C_DISPATCH, a.done32())

    def _writes(self):
        cave, w = self.cave, []
        w += [(self._at(s), bytes.fromhex(n)) for s, _, n in SMALL]
        for site, orig, off in LEAS:
            w.append((self._at(site), bytes.fromhex(orig)[:3] + rel32(self._at(site) + 7, cave + C_TABLE + off)))
        w.append((self._at(GET_MESSAGE), b"\xE9" + rel32(self._at(GET_MESSAGE) + 5, cave + C_MSG)))
        w.append((self._at(DISPATCH), b"\xE9" + rel32(self._at(DISPATCH) + 5, cave + C_DISPATCH)
                  + b"\x90" * (len(DISPATCH_ORIGINAL) - 5)))
        # build loop: skip the entries the mask (exe+0x29F210) leaves out
        g = self._at(GATE)
        code = b"\xE8" + rel32(g + 5, self._at(MASK_FN))                     # call mask
        code += b"\x0F\xA3\xF0"                                               # bt eax, esi
        code += b"\x0F\x83" + rel32(g + len(code) + 6, self._at(GATE_SKIP))  # jae skip
        code += b"\xEB" + bytes([GATE_END - (GATE + len(code) + 2)])          # jmp on
        w.append((g, code + b"\x90" * (len(GATE_ORIGINAL) - len(code))))
        return w


if __name__ == "__main__":   # try it on the running game: python shop_menu.py [--pid N] [--remove]
    import sys

    from memory import GameMemory
    pid = int(sys.argv[sys.argv.index("--pid") + 1]) if "--pid" in sys.argv else None
    sm = ShopMenu(GameMemory("KINGDOM HEARTS II FINAL MIX.exe", pid=pid))
    if "--remove" in sys.argv:
        sm.install()   # (finds the existing patch)
        sm.uninstall()
        print("removed")
    else:
        sm.install()
