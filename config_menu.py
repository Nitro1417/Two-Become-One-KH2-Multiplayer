"""Co-op rows in the game's own Config menu (pause menu > Config), below Game Mode; the menu scrolls to them.

How the game builds that menu (Steam 1.0.0.2):
- exe+0x5BC340: a fixed table of 8 rows, 0x14 bytes each (u16s): +0x00 how many choices (1-3; Game Mode's 1 can't
  be changed), +0x02 the label's message id, +0x04.. up to 4 choices' ids, +0x0C.. their descriptions' ids.
  15 rip-relative leas in the menu code point at it (or at +0x0C, or at row 7's +0x04 for Game Mode's special case).
- Opening the menu (exe+0x365580) allocates the values: one byte per row, `operator new(8)` at exe+0x365399, kept at
  exe+0xBF0150; it fills them from the game's settings, then builds the list (exe+0x364A10). Left/right
  (exe+0x364940 / exe+0x364D70) writes [values + row] and rebuilds (exe+0x365A20); leaving writes rows 0-7 back.
- The list widget (exe+0xBEECD8) shows 8 rows and scrolls by itself: +0x00 cursor row, +0x12 top row, +0x16 row
  count. Its rows are added by the build loop (8 of them); raising +0x16 afterwards is all scrolling needs (done at
  the top of the menu's per-frame update, exe+0x364D70, whenever it reads 8).

What we change:
- The row table: our copy in a cave with our rows after the game's 8. Values buffer: 0x40 bytes instead of 8.
- After the game fills its 8 values, ours (kept in the cave, VALS) are copied into the buffer; every left/right
  write also lands in VALS. The list's row count is set to 8 + our rows.
- GetMessage (exe+0x3AD9A0) returns our text for our message ids (0x7F80 up). If something already hooks it (the
  shop menu), our stub falls through to that hook instead of the original code.

Enemy HP, applied in game at each enemy's spawn (no Python needed): exe+0x3C2240 makes an enemy's stats (called from
exe+0x3C02CB and exe+0x3C0790): each of its 30 HP pools gets max HP = enmp Health% x lvpm Hp / 100, then its damage
limits (+0x1A0 / +0x1A4, between which exe+0x3C12F0 clamps every hit) = enmp Min/MaxDamage x that max HP / 10000.
Scaling the tables (lvpm or enmp) therefore scaled the player's damage with the HP. Instead both calls go to our
wrapper: the game's function runs as usual, then the pools (cur and max) are multiplied by the Enemy HP row's
percent, and the damage limits stay those of the normal HP.
"""
from __future__ import annotations

import struct

from anim_hook import Asm2, AnimHook, alloc_near, rel32
from shop_menu import enc

TABLE, ROW = 0x5BC340, 0x14
GAME_ROWS = 8
VALUES_PTR, LIST_PTR = 0xBF0150, 0xBEECD8
GET_MESSAGE, GET_MESSAGE_ORIGINAL = 0x3AD9A0, bytes.fromhex("48895c2408")
LEAS = [0x364971, 0x364987, 0x364FEB, 0x365001, 0x365093, 0x3652F7, 0x365843, 0x365A07, 0x365A98, 0x365ADC,
        0x365B15, 0x365BDB, 0x365BFA, 0x365C1C, 0x365C64]
ALLOC, ALLOC_ORIGINAL = 0x365399, bytes.fromhex("b908000000")          # mov ecx, 8
FILL, FILL_ORIGINAL = 0x3656A2, bytes.fromhex("e869f3ffff")             # call build list (exe+0x364A10)
BUILD_LIST = 0x364A10
WRITES = [0x36499A, 0x365014]                                          # mov [r11+r10], dl; cmp r10d, 5
WRITE_ORIGINAL = bytes.fromhex("438814134183fa05")
COUNT, COUNT_ORIGINAL = 0x364D7F, bytes.fromhex("488b0d529f8800")       # menu update, each frame: mov rcx, [list]
ENEMY_STATS = 0x3C2240                  # (stats slot, enmp entry): an enemy's HP pools and damage limits
ENEMY_STATS_CALLS = [0x3C02CB, 0x3C0790]
POOLS, POOL_GROUP, POOL, GROUP_STEP = 15, 2, 12, 0xC0   # 2 groups of 15 (cur, max, 0) u32s, 0xC0 apart

MSG_BASE = 0x7F80          # our message ids (the shop menu uses 0x7F70/0x7F71)

# Our rows: label, choices (max 3), descriptions. Row n here is the menu's row 8 + n.
ROWS = [
    ("Enemy HP", ["Normal", "x2", "x3"],
     ["Enemies have their normal HP.", "Enemies have double HP.", "Enemies have triple HP."]),
]
ENEMY_HP_ROW = GAME_ROWS + 0
ENEMY_HP_PERCENT = [100, 200, 300]

# cave layout
C_MSG, C_FILL, C_COUNT, C_WRITE = 0x000, 0x080, 0x100, 0x140      # code (C_WRITE: 0x40 per write site)
C_VALS, C_PREV, C_MAGIC = 0x200, 0x240, 0x248                     # values (0x40), GetMessage's previous 5 bytes
C_TABLE, C_PTRS, C_TEXT = 0x300, 0x600, 0x800                     # row table, message pointers, message text
C_PCTS, C_HUNDRED, C_SCALE = 0x1000, 0x1040, 0x1100            # Enemy HP choices' percents (u16), 100 (u32), wrapper
MAGIC = b"KH2CFGM2"
CAVE_SIZE = 0x2000


class ConfigMenu:
    def __init__(self, mem, log=print):
        self.mem, self.log = mem, log
        self.cave = None
        self.installed = False

    def _at(self, off):
        return self.mem.base + off

    # -- install -----------------------------------------------------------------------------------------------
    def attach(self):
        """Find the patch an earlier install put in (e.g. main.py finding the launcher's). True if found."""
        cur = self.mem.read(self._at(COUNT), 5)
        if cur[0] == 0xE9:
            cave = self._at(COUNT) + 5 + struct.unpack("<i", cur[1:])[0] - C_COUNT
            if self.mem.read(cave + C_MAGIC, 8) == MAGIC:
                self.cave, self.installed = cave, True
                return True
        return False

    def install(self, values=None):
        """Patch the menu. values: {row: choice} for our rows (kept if the patch is already in). Returns True when
        in, False if it can't be (unexpected code), None to try again later (the pause menu is open: its values
        buffer was made with the game's size, too small for ours)."""
        mem = self.mem
        if self.attach():
            self.log("config menu: already patched, reusing it")
            return True
        if mem.read(self._at(COUNT), 1)[0] == 0xE9:
            self.log("config menu: the menu code is patched by something else; not adding co-op rows")
            return False
        if struct.unpack("<Q", mem.read(self._at(VALUES_PTR), 8))[0]:
            return None
        checks = [(ALLOC, ALLOC_ORIGINAL), (FILL, FILL_ORIGINAL), (COUNT, COUNT_ORIGINAL)]
        checks += [(s, WRITE_ORIGINAL) for s in WRITES]
        checks += [(s, b"\xE8" + rel32(self._at(s) + 5, self._at(ENEMY_STATS))) for s in ENEMY_STATS_CALLS]
        problems = [hex(s) for s, o in checks if mem.read(self._at(s), len(o)) != o]
        problems += [hex(s) for s in LEAS if not 0 <= self._lea_target(s) - self._at(TABLE) < GAME_ROWS * ROW]
        prev = mem.read(self._at(GET_MESSAGE), 5)
        if prev != GET_MESSAGE_ORIGINAL and prev[0] != 0xE9:
            problems.append(hex(GET_MESSAGE))
        if problems:
            self.log("config menu: unexpected game code at " + ", ".join(problems) + "; not adding co-op rows")
            return False
        self.cave = alloc_near(mem, self._at(TABLE), CAVE_SIZE)
        self._fill_cave(prev, values or {})
        AnimHook._patch(self, self._writes())
        self.installed = True
        self.log(f"config menu: {len(ROWS)} co-op row(s) added (cave {self.cave:#x})")
        return True

    def _lea_target(self, site):
        return self._at(site) + 7 + struct.unpack("<i", self.mem.read(self._at(site) + 3, 4))[0]

    def _fill_cave(self, prev, values):
        mem, cave = self.mem, self.cave
        # message texts and the pointer table
        texts = []
        for label, choices, descs in ROWS:
            row = [label] + choices + [""] * (3 - len(choices)) + descs + [""] * (3 - len(descs))
            texts += row + [""]                        # 8 ids per row: label, 3 choices, 3 descriptions, spare
        at, ptrs = cave + C_TEXT, []
        for t in texts:
            ptrs.append(at)
            b = enc(t)
            mem.write(at, b)
            at += len(b)
        assert at < cave + C_PCTS
        mem.write(cave + C_PTRS, struct.pack(f"<{len(ptrs)}Q", *ptrs))
        # row table: the game's 8 rows, then ours
        rows = mem.read(self._at(TABLE), GAME_ROWS * ROW)
        for n, (_, choices, _) in enumerate(ROWS):
            ids = [0x8000 | (MSG_BASE + n * 8 + k) for k in range(7)]
            opts = ids[1:1 + len(choices)] + [0] * (4 - len(choices))
            descs = ids[4:4 + len(choices)] + [0] * (4 - len(choices))
            rows += struct.pack("<10H", len(choices), ids[0], *opts, *descs)
        mem.write(cave + C_TABLE, rows)
        vals = bytearray(0x40)
        for row, v in values.items():
            vals[row] = v
        mem.write(cave + C_VALS, bytes(vals))
        mem.write(cave + C_PREV, prev)
        mem.write(cave + C_MAGIC, MAGIC)

        # GetMessage: our ids -> our text; anything else to whoever had it before us
        a = Asm2(cave + C_MSG)
        a.raw(b"\x89\xC8")                                    # mov eax, ecx
        a.raw(b"\x25\xFF\x7F\x00\x00")                        # and eax, 0x7FFF
        a.raw(b"\x2D" + struct.pack("<I", MSG_BASE))          # sub eax, MSG_BASE
        a.raw(b"\x3D" + struct.pack("<I", len(ptrs)))         # cmp eax, count
        a.j32(b"\x0F\x83", "other")                           # jae other
        a.rip(b"\x48\x8D\x15", cave + C_PTRS)                 # lea rdx, [ptrs]
        a.raw(b"\x48\x8B\x04\xC2")                            # mov rax, [rdx+rax*8]
        a.raw(b"\xC3")                                        # ret
        a.label("other")
        if prev[0] == 0xE9:                                   # someone's hook: go there
            a.rip(b"\xE9", self._at(GET_MESSAGE) + 5 + struct.unpack("<i", prev[1:])[0])
        else:
            a.raw(GET_MESSAGE_ORIGINAL)                       # mov [rsp+8], rbx
            a.rip(b"\xE9", self._at(GET_MESSAGE) + 5)
        mem.write(cave + C_MSG, self._fits(a.done32(), C_FILL - C_MSG))

        # after the game filled its 8 values: copy ours in (values + 8 .. + 0x40), then build the list
        a = Asm2(cave + C_FILL)
        a.rip(b"\x48\x8B\x05", self._at(VALUES_PTR))          # mov rax, [values]
        a.raw(b"\x48\x85\xC0")                                # test rax, rax
        a.j32(b"\x0F\x84", "go")
        a.rip(b"\x4C\x8D\x15", cave + C_VALS)                 # lea r10, [vals]
        for q in range(GAME_ROWS, 0x40, 8):
            a.raw(b"\x4D\x8B\x5A" + bytes([q]))               # mov r11, [r10+q]
            a.raw(b"\x4C\x89\x58" + bytes([q]))               # mov [rax+q], r11
        a.label("go")
        a.rip(b"\xE9", self._at(BUILD_LIST))                  # jmp build list (the caller's call returns from it)
        mem.write(cave + C_FILL, self._fits(a.done32(), C_COUNT - C_FILL))

        # the menu's update, each frame: the list (built with the game's 8 rows) gets all our rows. (Setting it once
        # after the build loop didn't last: the list's rows are counted again after that.)
        a = Asm2(cave + C_COUNT)
        a.rip(b"\x48\x8B\x0D", self._at(LIST_PTR))            # mov rcx, [list]
        a.raw(b"\x48\x85\xC9")                                # test rcx, rcx
        a.j32(b"\x0F\x84", "go")
        a.raw(b"\x66\x83\x79\x16" + bytes([GAME_ROWS]))       # cmp word [rcx+0x16], 8
        a.j32(b"\x0F\x85", "go")
        a.raw(b"\x66\xC7\x41\x16" + struct.pack("<H", GAME_ROWS + len(ROWS)))  # mov word [rcx+0x16], rows
        a.label("go")
        a.rip(b"\xE9", self._at(COUNT) + len(COUNT_ORIGINAL))
        mem.write(cave + C_COUNT, self._fits(a.done32(), C_WRITE - C_COUNT))

        # Enemy HP, at each enemy's spawn: the game's ENEMY_STATS(slot, enmp entry), then its HP pools x percent
        mem.write(cave + C_PCTS, struct.pack(f"<{len(ENEMY_HP_PERCENT)}H", *ENEMY_HP_PERCENT))
        mem.write(cave + C_HUNDRED, struct.pack("<I", 100))
        a = Asm2(cave + C_SCALE)
        a.raw(b"\x53\x48\x83\xEC\x20")                        # push rbx; sub rsp, 0x20
        a.raw(b"\x48\x89\xCB")                                # mov rbx, rcx   (the stats slot)
        a.rip(b"\xE8", self._at(ENEMY_STATS))                 # call ENEMY_STATS (rcx, rdx as given)
        a.rip(b"\x0F\xB6\x05", cave + C_VALS + ENEMY_HP_ROW)  # movzx eax, byte [vals+row]
        a.raw(b"\x83\xF8" + bytes([len(ENEMY_HP_PERCENT) - 1]))   # cmp eax, last choice
        a.j32(b"\x0F\x87", "done")                            # ja done
        a.rip(b"\x48\x8D\x15", cave + C_PCTS)                 # lea rdx, [pcts]
        a.raw(b"\x44\x0F\xB7\x04\x42")                        # movzx r8d, word [rdx+rax*2]
        a.raw(b"\x41\x83\xF8\x64")                            # cmp r8d, 100
        a.j32(b"\x0F\x84", "done")                            # (Normal: nothing to do)
        a.raw(b"\x49\x89\xD9")                                # mov r9, rbx
        a.raw(b"\x41\xBA" + struct.pack("<I", POOL_GROUP))    # mov r10d, 2
        a.label("group")
        a.raw(b"\x4C\x89\xC9")                                # mov rcx, r9
        a.raw(b"\x41\xBB" + struct.pack("<I", POOLS))         # mov r11d, 15
        a.label("pool")
        a.raw(b"\x8B\x41\x04")                                # mov eax, [rcx+4]   (max HP)
        a.raw(b"\x85\xC0")                                    # test eax, eax
        a.j32(b"\x0F\x84", "next")
        a.raw(b"\x41\x0F\xAF\xC0")                            # imul eax, r8d
        a.raw(b"\x83\xC0\x32")                                # add eax, 50
        a.raw(b"\x31\xD2")                                    # xor edx, edx
        a.rip(b"\xF7\x35", cave + C_HUNDRED)                  # div dword [100]
        a.raw(b"\x89\x01\x89\x41\x04")                        # mov [rcx], eax; mov [rcx+4], eax   (HP, max HP)
        a.label("next")
        a.raw(b"\x48\x83\xC1" + bytes([POOL]))                # add rcx, 12
        a.raw(b"\x41\xFF\xCB")                                # dec r11d
        a.j32(b"\x0F\x85", "pool")
        a.raw(b"\x49\x81\xC1" + struct.pack("<I", GROUP_STEP))   # add r9, 0xC0
        a.raw(b"\x41\xFF\xCA")                                # dec r10d
        a.j32(b"\x0F\x85", "group")
        a.label("done")
        a.raw(b"\x48\x83\xC4\x20\x5B\xC3")                    # add rsp, 0x20; pop rbx; ret
        mem.write(cave + C_SCALE, self._fits(a.done32(), CAVE_SIZE - C_SCALE))

        # left/right: the value goes to the buffer and to VALS
        for i, site in enumerate(WRITES):
            a = Asm2(cave + C_WRITE + i * 0x40)
            a.raw(b"\x43\x88\x14\x13")                        # mov [r11+r10], dl
            a.rip(b"\x48\x8D\x05", cave + C_VALS)             # lea rax, [vals]
            a.raw(b"\x42\x88\x14\x10")                        # mov [rax+r10], dl
            a.raw(b"\x41\x83\xFA\x05")                        # cmp r10d, 5
            a.rip(b"\xE9", self._at(site) + len(WRITE_ORIGINAL))
            mem.write(cave + C_WRITE + i * 0x40, self._fits(a.done32(), 0x40))

    @staticmethod
    def _fits(code, room):
        assert len(code) <= room, f"stub of {len(code)} bytes in {room}"
        return code

    def _writes(self):
        cave, w = self.cave, []
        for s in LEAS:
            off = self._lea_target(s) - self._at(TABLE)
            w.append((self._at(s) + 3, rel32(self._at(s) + 7, cave + C_TABLE + off)))
        w.append((self._at(ALLOC), b"\xB9\x40\x00\x00\x00"))                         # mov ecx, 0x40
        w.append((self._at(FILL), b"\xE8" + rel32(self._at(FILL) + 5, cave + C_FILL)))
        w.append((self._at(COUNT), b"\xE9" + rel32(self._at(COUNT) + 5, cave + C_COUNT) + b"\x90\x90"))
        for i, s in enumerate(WRITES):
            w.append((self._at(s), b"\xE9" + rel32(self._at(s) + 5, cave + C_WRITE + i * 0x40) + b"\x90" * 3))
        for s in ENEMY_STATS_CALLS:
            w.append((self._at(s), b"\xE8" + rel32(self._at(s) + 5, cave + C_SCALE)))
        w.append((self._at(GET_MESSAGE), b"\xE9" + rel32(self._at(GET_MESSAGE) + 5, cave + C_MSG)))
        return w

    def uninstall(self):
        """Put the game's code back (the cave stays: a thread may still be on its way out of it)."""
        if not self.installed:
            return
        mem, cave = self.mem, self.cave
        w = []
        for s in LEAS:
            off = self._lea_target(s) - (cave + C_TABLE)
            w.append((self._at(s) + 3, rel32(self._at(s) + 7, self._at(TABLE) + off)))
        w += [(self._at(ALLOC), ALLOC_ORIGINAL), (self._at(FILL), FILL_ORIGINAL), (self._at(COUNT), COUNT_ORIGINAL)]
        w += [(self._at(s), WRITE_ORIGINAL) for s in WRITES]
        w += [(self._at(s), b"\xE8" + rel32(self._at(s) + 5, self._at(ENEMY_STATS))) for s in ENEMY_STATS_CALLS]
        cur = mem.read(self._at(GET_MESSAGE), 5)
        if cur == b"\xE9" + rel32(self._at(GET_MESSAGE) + 5, cave + C_MSG):   # (only if we're still first in line)
            w.append((self._at(GET_MESSAGE), mem.read(cave + C_PREV, 5)))
        AnimHook._patch(self, w)
        self.installed = False

    # -- values ------------------------------------------------------------------------------------------------
    def get(self, row):
        return self.mem.read(self.cave + C_VALS + row, 1)[0]

    def set(self, row, value):
        self.mem.write(self.cave + C_VALS + row, bytes([value]))

    def values(self):
        """Our rows' choices, as bytes (row 8 first)."""
        return self.mem.read(self.cave + C_VALS + GAME_ROWS, len(ROWS))

    def set_values(self, vals):
        self.mem.write(self.cave + C_VALS + GAME_ROWS, bytes(vals[:len(ROWS)]))

    def enemy_hp_percent(self):
        v = self.get(ENEMY_HP_ROW)
        return ENEMY_HP_PERCENT[v] if v < len(ENEMY_HP_PERCENT) else 100


if __name__ == "__main__":   # python config_menu.py [--remove] [--get]
    import sys

    from memory import GameMemory
    cm = ConfigMenu(GameMemory("KINGDOM HEARTS II FINAL MIX.exe"))
    if cm.install() is None:
        sys.exit("close the pause menu first")
    if "--remove" in sys.argv:
        cm.uninstall()
        print("removed")
    else:
        print("rows:", {GAME_ROWS + n: cm.get(GAME_ROWS + n) for n in range(len(ROWS))},
              "enemy HP", cm.enemy_hp_percent(), "%")
