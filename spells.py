"""The other player's spells on our screen: when they cast, our stand-in of them casts the same spell.

Sending: the player's character object keeps the MP cost of the spell being cast at +0xD58 (set when the cast
starts, back to 0 the moment the spell goes off and its MP is charged) and which spell at +0x5C8 (the magic slot:
0 Fire, 1 Blizzard, 2 Thunder, 3 Cure, 4 Magnet, 5 Reflect). Measured: Reflect goes off 0.1 s after the cast
starts, Magnet 0.67 s after. So the cost falling to 0 is "the spell went off now": that's when we send it.

Receiving: anim_hook's spell code starts the cast on the stand-in (exe+0x3A9DD0) and releases it one frame later
(exe+0x3C6150), which the casting animation's marker would do (his move set's markers are stripped).

Only Reflect and Magnet for now (ENABLED); the others come once these are confirmed.
"""
from __future__ import annotations

import random
import struct

PARTY_TABLE = 0xABCFE8
CAST_COST, CAST_SLOT = 0xD58, 0x5C8
ENABLED = {4, 5}          # Magnet, Reflect
NAMES = ("Fire", "Blizzard", "Thunder", "Cure", "Magnet", "Reflect")
REPEATS = 3               # each cast is sent this many times (UDP); the receiver takes an event number once
RELEASE_FRAMES = 1        # updates between starting the stand-in's cast and releasing it


class SpellSync:
    def __init__(self, game, link, log=print):
        self.game, self.link, self.log = game, link, log
        self.cost = 0         # the player's cast cost byte last tick
        self.slot = -1
        self.event = random.randrange(256)   # (a restarted sender doesn't reuse numbers the receiver just took)
        self.resend = 0       # copies of the latest event still to send
        self.resend_what = None
        self.sent = self.shown = self.skipped = 0

    def _player(self):
        mem = self.game.mem
        return struct.unpack("<Q", mem.read(mem.base + PARTY_TABLE, 8))[0]

    def tick(self, room):
        """Call every loop with our room: sends our casts, casts theirs on the stand-in."""
        try:
            self._send(room)
        except OSError:
            pass  # loading
        self._receive(room)

    def _send(self, room):
        if self.resend:
            self.link.send_spell(*self.resend_what)
            self.resend -= 1
        obj = self._player()
        if not obj:
            return
        mem = self.game.mem
        cost = mem.read(obj + CAST_COST, 1)[0]
        slot = struct.unpack("<H", mem.read(obj + CAST_SLOT, 2))[0]
        if cost:
            self.slot = slot
        elif self.cost and self.slot in ENABLED:   # the spell just went off
            self.event = (self.event + 1) & 0xFF
            self.resend_what = (self.event, self.slot, room)
            self.link.send_spell(*self.resend_what)
            self.resend = REPEATS - 1
            self.sent += 1
        self.cost = cost

    def _receive(self, room):
        if not self.link.spells:
            return
        spells, self.link.spells = self.link.spells, []
        hook = getattr(getattr(self.game, "anim", None), "hook", None)
        for slot, their_room in spells:
            here = (their_room & 0xFFFF) == (room & 0xFFFF)
            if here and slot in ENABLED and hook is not None and hook.cast(slot, RELEASE_FRAMES):
                self.shown += 1
            else:
                self.skipped += 1

    def status(self):
        return f"spells sent {self.sent} / shown {self.shown}" + (f" ({self.skipped} skipped)" if self.skipped else "")
