"""Reviving (v2): at 0 HP a player is knocked out instead of getting a Game Over while the other player is up and
in the same room, like a party member; the other player's Cure near them gets them back up. Both down (or the
other player gone) is a real Game Over.

Research (anim_watch.py, Sora, user-recorded 2026-10-22): Cure is animation 65 and takes all MP as it's cast
(Fire: 56); knocked down 16/18, getting up 17/19; dying 54 (then the Game Over). 54 is a party member's
knocked-out animation too and 55 their getting up (exe+0x3C3C30).

The game side is anim_hook patch 10 (REVIVE_ARMED / DOWNED). Here: arm it, hold the knocked-out player in the
dying animation where they fell (puppet slot DOWN_SLOT), and send / watch the revive count (net GEAR_DOWN): each
player sends how many times they revived the other, so a lost packet doesn't lose a revive.
"""
from __future__ import annotations

import math
import os
import struct
import time

DEATH_ANIM = 54
GETUP_ANIM, GETUP_TIME = 17, 0.65   # the player's getting up after a knock-down (55, a party member's, isn't in
                                     # the player's move set: the game's own revive left them in a T-pose)
CURE_ANIM = 65
REVIVE_RANGE = 600.0   # how near (game units) the healer must be
REVIVE_SHARE = 0.5     # of max HP, given back
STALE = 3.0            # seconds without their gear packets: they're gone
ALONE_GRACE = 3.0      # seconds knocked out with the other player away (another room, gone) before the Game Over
DIE_RETRY = 1.0
# Healing them (anim_hook patches 11-13): their name in the command menu's target lists (Items, Cure), by the
# character they're shown as (exe+0x3E60F0's table: Sora 1 -> 0x2A, Roxas 14 -> 0x39); what the game would have
# given us goes to them (net GEAR_HEAL). Our Cure also heals them when they stand near (its amount: our own gain).
TARGET_COMMAND = {"roxas": 0x39, "sora": 0x2A}
REDIRECT_HOLD = 0.5    # after a picked heal's first gain, how long its others (an Elixir: HP, then MP) still go to them
REDIRECT_GIVE_UP = 6.0  # a pick whose heal never came (cancelled, interrupted)
CURE_WINDOW = 1.5      # after our Cure is cast, how long to wait for its amount
# Donald healing them (the Sora player's side, where Donald is real): his Cure (his MP drops, a party member gains:
# anim_hook PARTY_HEAL) reaches them when they stand near him; and while they're low or knocked out and near us,
# patch 16 makes his AI heal us (so he casts near them). LOW_SHARE of their max HP counts as low.
LOW_SHARE = 0.25
POS, YAW = 0x670, 0x68C
ENEMY_TARGET = (0xD38, 0xD40)   # an enemy's current target (handles; target_scan.py, exe+0x410737)
KO_FLAGS, KO_BIT = 0x9B8, 0x4
REVIVE_FLAGS, REVIVE_BIT = 0x6C8, 0x4000
DRIVE_FORM = 0x9ACDD4  # (main.py's)
# Solo echo test (joining this PC: the "other player" is ourselves): revive_test.txt saying "down" treats them as
# up and here, and revives us 5 s after we're knocked out; "heal" treats them as knocked out (a Cure near the
# echo logs a revive).
TEST_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "revive_test.txt")
TEST_REVIVE_AFTER = 5.0


class Revive:
    def __init__(self, game, link):
        self.game, self.link = game, link
        self.hook = game.anim.hook
        self.down = False      # we're knocked out (held in DOWN_SLOT)
        self.revives = 0       # how many times we revived them (sent)
        self.seen = None       # their count of reviving us, last seen
        self.cure_mp = None    # our MP when our Cure cast began (None: not casting; -1: this cast counted)
        self.alone_since = None
        self.dying = 0.0       # when we asked for the real Game Over (0: not)
        self.armed = None
        self.heal_out = (0, 0, 0)   # our latest heal for them: count, HP, MP (sent)
        self.heal_seen = None       # theirs for us, last count seen
        self.target_cmd = None
        self.redirect_since = self.redirect_until = None
        self.cure_until = self.menu_heal_at = 0.0
        self.ally_mp = {}           # party member -> its MP last tick (Donald's Cure: it drops)
        self.ally_cast = None       # (when, caster) of a party member's spell, waiting to see whether it healed
        self.partner_low = None
        self.their_down = False     # (main.py: their gauge's knocked-out look)
        self.gauge_refresh = False  # our gauge back to normal, once we're up
        self.face_asked = 0.0

    def log(self, msg):
        self.game.anim.log(f"revive: {msg}")
        print(f"  [revive] {msg}")

    def tick(self, mine):
        if mine is None:
            return
        from anim_hook import PARTY
        g, link, hook = self.game, self.link, self.hook
        try:
            obj = struct.unpack("<Q", g.mem.read(g.mem.base + PARTY, 8))[0]
            in_form = g.mem.read(g.mem.base + DRIVE_FORM, 1)[0] != 0
        except OSError:
            return
        if not obj:
            return
        room, pos, _, anim = mine
        fresh = time.time() - link.gear_at < STALE
        with_me = fresh and getattr(g, "remote_room", None) == room & 0xFFFF
        test = open(TEST_FILE).read().strip() if os.path.exists(TEST_FILE) else ""
        their_down = bool(link.downed) if not test else test == "heal"
        if test == "down":
            fresh = with_me = True
        self.their_down = bool(their_down and fresh)
        if fresh and self.seen is None:
            self.seen = link.revives   # (a count from before we started isn't a revive)
        hp, max_hp, mp, _ = g.local_hp()

        if self.dying and (hp == 0 or time.time() - self.dying > 10):
            self.dying = 0.0
        armed = bool(with_me and not their_down and not in_form and not self.dying)
        if armed != self.armed and not self.down:
            hook.set_revive(armed)
            self.armed = armed

        self.after_revive()
        if not self.down and hook.downed():
            self._go_down(obj)
        elif not self.down and not getattr(self, "reviving", None):   # (never left knocked out by mistake)
            self._flags(obj, ko=False)
        self._own_gauge()
        if self.down:
            self._hold(obj)
            if self.seen is not None and link.revives != self.seen:
                self.seen = link.revives
                self._get_up(obj, max_hp)
            elif test == "down" and time.time() - self.down_at > TEST_REVIVE_AFTER:
                self._get_up(obj, max_hp)
            elif their_down and fresh:
                self.log("both down: Game Over")
                self._die(obj)
            elif not with_me:
                self.alone_since = self.alone_since or time.time()
                if time.time() - self.alone_since > ALONE_GRACE:
                    self.log("the other player isn't here: Game Over")
                    self._die(obj)
            else:
                self.alone_since = None
        elif self.seen is not None and fresh:
            self.seen = link.revives
        if self.dying and hp > 0 and not self.down and time.time() - self.dying > DIE_RETRY:
            self.dying = time.time()   # (the game didn't take the damage, e.g. a moment of invincibility: again)
            hook.damage(obj, -0xFFFF)

        self._heals(obj, with_me, their_down, pos, max_hp)
        party = getattr(g, "party", None)
        if not (party and not party.sender):   # (where Donald is real: not the Roxas player's parked one)
            self._ally_heals(obj, with_me, their_down, pos)

        # Our Cure, cast near them while they're knocked out: revive them.
        if (anim & 0xFFFF) == CURE_ANIM and not in_form and not self.down:
            if self.cure_mp is None:
                self.cure_mp = mp
            elif self.cure_mp >= 0 and mp < self.cure_mp:   # cast (MP spent)
                self.cure_mp = -1
                their = getattr(g, "remote_pos", None)
                if their_down and with_me and their and math.dist(pos, their) <= REVIVE_RANGE:
                    self.revives = (self.revives + 1) & 0xFF
                    self.log(f"Cure reached the other player ({math.dist(pos, their):.0f} away): revive")
                elif their_down and with_me and their:
                    self.log(f"Cure cast {math.dist(pos, their):.0f} away from the other player: too far")
                elif with_me and their and math.dist(pos, their) <= REVIVE_RANGE:
                    self.hook.self_heal()   # (its amount: our own gain, in the next moment)
                    self.cure_until = time.time() + CURE_WINDOW
        else:
            self.cure_mp = None

    def _heals(self, obj, with_me, their_down, pos, max_hp):
        from anim_hook import PARTNER
        hook, link, now = self.hook, self.link, time.time()
        cmd = TARGET_COMMAND.get(PARTNER, 0x39) if with_me else 0
        if cmd != self.target_cmd:
            hook.set_partner_target(cmd)
            self.target_cmd = cmd
        # ours, picked from the menu
        hp, mp, pending = hook.take_heals()
        if hp or mp:
            if their_down:   # (a heal on them while they're knocked out gets them up)
                self.revives = (self.revives + 1) & 0xFF
                self.log("healed the other player from the menu while they were down: revive")
            else:
                self._send_heal(hp, mp, "from the menu")
            self.menu_heal_at = now
            self.redirect_until = self.redirect_until or now + REDIRECT_HOLD
        if pending:
            self.redirect_since = self.redirect_since or now
            if (self.redirect_until and now > self.redirect_until) or now - self.redirect_since > REDIRECT_GIVE_UP:
                hook.clear_redirect()
                self.redirect_since = self.redirect_until = None
        else:
            self.redirect_since = self.redirect_until = None
        # our Cure near them
        if self.cure_until:
            gain = hook.self_heal()
            if gain > 0 and now - self.menu_heal_at > CURE_WINDOW:
                self._send_heal(gain, 0, "with Cure, standing near")
                self.cure_until = 0.0
            elif now > self.cure_until:
                self.cure_until = 0.0
        # theirs for us
        heal = link.heal
        if heal is not None:
            if self.heal_seen is None:
                self.heal_seen = heal[0]   # (from before we started)
            elif heal[0] != self.heal_seen:
                self.heal_seen = heal[0]
                self._receive_heal(obj, heal[1], heal[2], max_hp)

    def _ally_heals(self, obj, with_me, their_down, pos):
        from anim_hook import PARTY_TABLE
        g, hook, now = self.game, self.hook, time.time()
        their = getattr(g, "remote_pos", None)
        near = with_me and their and math.dist(pos, their) <= REVIVE_RANGE * 2
        hp = (self.link.hp or (0, 0))[:2]
        low = bool(near and (their_down or (hp[1] and hp[0] <= hp[1] * LOW_SHARE)))
        if low != self.partner_low:
            hook.set_partner_low(low)
            self.partner_low = low
            if low:
                self.log("the other player is low: Donald heals us (and them beside us)")
        m = g.mem
        # A Cure: a party member's MP drops and someone gains HP, either first (the gain came before the MP drop:
        # clearing old gains at the drop lost it, user-tested 2026-10-22), within CURE_WINDOW of each other
        gain = hook.party_heal()
        if gain > 0:
            self.ally_gain = (now, gain)
        for ally in struct.unpack("<2Q", m.read(m.base + PARTY_TABLE + 8, 16)):
            if not ally:
                continue
            slot = struct.unpack("<Q", m.read(ally + 0x5C0, 8))[0]
            if not slot:
                continue
            mp = struct.unpack("<I", m.read(slot + 0x180, 4))[0]
            if mp < self.ally_mp.get(ally, mp):   # a spell: did it heal anyone?
                self.ally_cast = (now, ally)
            self.ally_mp[ally] = mp
        cast, got = self.ally_cast, getattr(self, "ally_gain", None)
        if cast and got and abs(cast[0] - got[0]) <= CURE_WINDOW:
            self.ally_cast = self.ally_gain = None
            caster, amount = cast[1], got[1]
            try:
                at = struct.unpack("<3f", m.read(caster + POS, 12))
            except OSError:
                return
            if with_me and their and math.dist(at, their) <= REVIVE_RANGE:
                if their_down:
                    self.revives = (self.revives + 1) & 0xFF
                    self.log(f"Donald's Cure reached the knocked-out player ({math.dist(at, their):.0f} away): revive")
                else:
                    self._send_heal(amount, 0, f"with Donald's Cure ({math.dist(at, their):.0f} from him)")
            else:
                self.log(f"Donald's Cure, too far from the other player to reach them")
        if cast and now - cast[0] > CURE_WINDOW:
            self.ally_cast = None
        if got and now - got[0] > CURE_WINDOW:
            self.ally_gain = None

    def _send_heal(self, hp, mp, how):
        self.heal_out = ((self.heal_out[0] + 1) & 0xFF, hp, mp)
        self.log(f"healed the other player {how}: {hp} HP, {mp} MP")

    def _receive_heal(self, obj, hp, mp, max_hp):
        from enemies import SLOT1
        if self.down:
            return   # (knocked out: only a revive gets them up)
        if hp:
            self.hook.damage(obj, hp)   # (through the game: the HUD shows it)
        if mp:
            m = self.game.mem
            cur, top = struct.unpack("<II", m.read(m.base + SLOT1 + 0x180, 8))
            m.write(m.base + SLOT1 + 0x180, struct.pack("<I", min(top, cur + mp)))
        self.log(f"healed by the other player: {hp} HP, {mp} MP")

    def _go_down(self, obj):
        from anim_hook import DOWN_SLOT
        x, y, z = struct.unpack("<3f", self.game.mem.read(obj + POS, 12))
        yaw = struct.unpack("<f", self.game.mem.read(obj + YAW, 4))[0]
        self.held = [x, y, z, yaw]
        self.down, self.alone_since, self.down_at = True, None, time.time()
        self.hook.puppet(DOWN_SLOT, obj, DEATH_ANIM, tuple(self.held[:3]), self.held[3], True)
        self.log("knocked out: waiting for the other player's Cure")

    def _retarget(self, obj):
        """Enemies already after us (their target, +0xD38 / +0xD40: our handle, obj +4) go after the other player
        instead while we're knocked out. (main.py drops us from the list they pick targets from, but one that had
        picked us kept attacking.)"""
        from enemy_record import room_enemies
        m = self.game.mem
        partner = self.game._partner() if self.game.v2 else 0
        if not partner or self.link.downed:
            return
        mine, theirs = (struct.unpack("<I", m.read(o + 4, 4))[0] for o in (obj, partner))
        for _, enemy in room_enemies(m):
            for off in ENEMY_TARGET:
                if struct.unpack("<I", m.read(enemy + off, 4))[0] == mine:
                    m.write(enemy + off, struct.pack("<I", theirs))

    def _hold(self, obj):
        """Keep them lying in the knocked-out animation where they went down. The puppet holds x and z only
        (anim_hook PUPPET2): the game drops them onto the floor (waiting for them to land instead left one hit
        while gliding still gliding, user-tested 2026-10-22)."""
        from anim_hook import DOWN_SLOT
        self.hook.puppet(DOWN_SLOT, obj, DEATH_ANIM, tuple(self.held[:3]), self.held[3], False)
        try:
            self._retarget(obj)
        except OSError:
            pass

    def _own_gauge(self):
        """Our HUD gauge while knocked out: 0 HP shown (anim_hook patch 15; the real HP stays 1: the game's death
        checks) and the knocked-out face (state 2, CODE10, asked again until it holds); back to normal once we're up."""
        from anim_hook import GAUGE_STATE, PARTY_TABLE, PLAYER_GAUGE
        m = self.game.mem
        try:
            out = self.down or getattr(self, "reviving", None)
            obj = struct.unpack("<Q", m.read(m.base + PARTY_TABLE, 8))[0] if out else 0
            if obj != getattr(self, "zero_shown", None):
                self.hook.show_zero(0, obj)
                self.zero_shown = obj
            gauge = struct.unpack("<Q", m.read(m.base + PLAYER_GAUGE, 8))[0]
            if not gauge:
                return
            if out:
                state = struct.unpack("<i", m.read(gauge + GAUGE_STATE, 4))[0]
                if state != 2 and time.time() - self.face_asked > 0.3 and self.hook.gauge_request(3, gauge):
                    self.face_asked = time.time()
            elif self.gauge_refresh and self.hook.gauge_request(4, gauge):
                self.gauge_refresh = False   # (the normal face; not request 1, which resets the Drive gauge MAX)
        except OSError:
            pass

    def _flags(self, obj, ko=None, revivable=None):
        """Set or clear the knocked-out bit (+0x9B8 bit 2) and "a heal revives" (+0x6C8 bit 14), anim_hook patch 10."""
        for off, bit, on in ((KO_FLAGS, KO_BIT, ko), (REVIVE_FLAGS, REVIVE_BIT, revivable)):
            if on is None:
                continue
            v = struct.unpack("<I", self.game.mem.read(obj + off, 4))[0]
            if bool(v & bit) != on:
                self.game.mem.write(obj + off, struct.pack("<I", v | bit if on else v & ~bit))

    def _release(self):
        from anim_hook import DOWN_SLOT
        self.hook.puppet(DOWN_SLOT, 0, 0, (0, 0, 0), 0, False)
        self.hook.clear_downed()
        self.down, self.alone_since = False, None

    def _get_up(self, obj, max_hp):
        """Play getting up where they lie, then let go and heal (after_revive). Still knocked out for the game
        meanwhile (damage ignored): cleared first, a hit during it knocked them out again (user-tested 2026-10-22)."""
        from anim_hook import DOWN_SLOT
        self.hook.clear_downed()
        self.down, self.alone_since = False, None
        self.hook.puppet(DOWN_SLOT, obj, GETUP_ANIM, tuple(self.held[:3]), self.held[3], True)
        self.reviving = (obj, time.time(), max(1, int(max_hp * REVIVE_SHARE)) - 1)
        self.log("revived by the other player")

    def after_revive(self):
        if not getattr(self, "reviving", None):
            return
        obj, since, heal = self.reviving
        if time.time() - since < GETUP_TIME:
            return
        from anim_hook import DOWN_SLOT
        self.reviving = None
        try:
            self.hook.puppet(DOWN_SLOT, 0, 0, (0, 0, 0), 0, False)
            self._flags(obj, ko=False, revivable=False)
        except OSError:
            return
        self.hook.damage(obj, heal)   # (through the game: the HUD shows it)
        self.gauge_refresh = True

    def _die(self, obj):
        self.hook.set_revive(False)
        self.armed = False
        self._release()
        self._flags(obj, ko=False, revivable=False)
        self.dying = time.time()
        self.hook.damage(obj, -0xFFFF)

    def stop(self):
        try:
            self.hook.set_partner_low(False)
            self.hook.set_partner_target(0)
            self.hook.show_zero(0, 0)
            self.hook.clear_redirect()
        except OSError:
            pass
        if self.down or getattr(self, "reviving", None):
            self._release()
            try:
                from anim_hook import PARTY
                obj = struct.unpack("<Q", self.game.mem.read(self.game.mem.base + PARTY, 8))[0]
                if obj:
                    self._flags(obj, ko=False, revivable=False)
            except OSError:
                pass
        try:
            self.hook.set_revive(False)
        except OSError:
            pass
