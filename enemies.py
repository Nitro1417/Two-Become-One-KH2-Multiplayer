"""Enemy HP sync: damage and kills count in both games.

KH2 keeps the party and the room's enemies in the unit stat slots (Steam 1.0.0.2):
  slot n at exe+0x2A23598 - 0x278*(n-1): +0x0 HP (u32), +0x4 max HP (u32)
  slots 1-3 = Sora, Donald, Goofy (each player keeps their own); slots 4+ = enemies.
Matching: same room, same slot, same max HP (enemy type); both keep the lower HP. A killed enemy's replacement
takes its slot (tested), and kills are synced, so slots stay aligned. Right after a slot gets a new enemy, the
other player's numbers for it are ignored for REFILL_GRACE seconds: their game may still report the old,
damaged enemy there. (A per-room refill count was tried first, but it breaks when the players enter at
different times or a recording starts mid-fight.)

Damage is applied through the game's own ChangeStat (via the frame patch in anim_hook.py), because writing HP
directly skips the death check: an enemy set to 0 HP keeps fighting until something hits it.
"""
from __future__ import annotations

import struct
import time

SLOT1 = 0x2A23598
STEP = 0x278
FIRST_ENEMY = 4
LAST_SLOT = 16
REFILL_GRACE = 1.0


def slot_addr(base, n):
    return base + SLOT1 - STEP * (n - 1)


class EnemyTracker:
    def __init__(self, mem, hook=None):
        self.mem = mem
        self.hook = hook   # AnimHook with the damage patch; without it, HP is written directly
        self.objects = {}  # (slot, generation) -> character object
        self.room = None
        self.prev = {}   # slot -> (hp, max)
        self.gen = {}    # slot -> refill count since entering the room (sent along, for diagnostics)
        self.refilled_at = {}  # slot -> time it last got a new enemy
        self.applied = 0

    def _read(self):
        out = {}
        for n in range(FIRST_ENEMY, LAST_SLOT + 1):
            hp, mx = struct.unpack("<II", self.mem.read(slot_addr(self.mem.base, n), 8))
            out[n] = (hp, mx)
        return out

    def snapshot(self, room):
        """[(slot, generation, hp, max)] for every enemy slot in use, updating generations."""
        cur = self._read()
        if room != self.room:  # new room: start counting again
            self.room, self.prev, self.gen, self.objects = room, {}, {n: 0 for n in cur}, {}
            self.refilled_at = {}
        for n, (hp, mx) in cur.items():
            old = self.prev.get(n)
            if old is not None:
                ohp, omx = old
                refilled = mx != omx or (ohp == 0 and hp > 0) or (hp == mx and hp > ohp)
                if refilled and mx:
                    self.gen[n] = (self.gen.get(n, 0) + 1) & 0xFF
                    self.refilled_at[n] = time.time()
            self.prev[n] = (hp, mx)
        return [(n, self.gen.get(n, 0), hp, mx) for n, (hp, mx) in cur.items() if mx]

    def apply(self, remote):
        """Lower our enemies' HP to the other player's where they hit harder. One write per changed slot."""
        mine = {n: (g, hp, mx) for n, g, hp, mx in self.snapshot(self.room)}
        for n, g, hp, mx in remote:
            if n not in mine:
                continue
            lg, lhp, lmx = mine[n]
            fresh = time.time() - self.refilled_at.get(n, 0) < REFILL_GRACE
            if mx == lmx and 0 < lhp and hp < lhp and not fresh:
                if self._damage(n, lg, hp - lhp):
                    self.applied += 1
                    continue
                self.mem.write(slot_addr(self.mem.base, n), struct.pack("<I", hp))  # fallback: no death check
                self.prev[n] = (hp, mx)  # our own lowering isn't a refill
                self.applied += 1

    def _damage(self, n, g, change):
        """Queue `change` HP for slot n's enemy through the game's damage function. False if not possible."""
        if not self.hook:
            return False
        from anim_hook import object_for_slot
        key = (n, g)
        if key not in self.objects:
            self.objects[key] = object_for_slot(self.mem, slot_addr(self.mem.base, n))
        obj = self.objects[key]
        return bool(obj) and self.hook.damage(obj, change)


def encode(entries):
    """Recording format: slot:gen:hp:max separated by ';'"""
    return ";".join(f"{n}:{g}:{hp}:{mx}" for n, g, hp, mx in entries)


def decode(text):
    out = []
    for part in text.split(";"):
        if part:
            n, g, hp, mx = (int(x) for x in part.split(":"))
            out.append((n, g, hp, mx))
    return out
