"""Shared Donald and Goofy (v2): the Sora player's party members are the real ones; the Roxas player's game shows
them, so both players see the same Donald and Goofy. While they're in different rooms, the Roxas player is on his
own.

The Sora player's game sends its party members (net PARTY_MAGIC, 30 times a second). The Roxas player's game shows
them with two characters without AI (make_v2_mod COPY_ENTRIES: clones of the real ones, whatever member or costume, spawned at
run time: _clone), each driven through a puppet slot (COPY_SLOTS) as enemy sync drives enemies. Its
own Donald and Goofy stay in its party (Drives and the HUD need them) but are parked out of sight below the floor
(PARTY_SLOTS, anim_hook's party guard lets go of one a Drive takes), their HP and MP kept at the real ones' (the HUD
gauges read those). Out of sight is below the floor only: setting hidden flags on them and their weapons (through
weapon pointers a door can leave stale) went with a crash through a door, user-tested 2026-10-22. Animations a copy doesn't have play as standing (an unknown one crashed the game, exe+0x3C68A7).
When the other player is gone, the copies are hidden and his own Donald and Goofy are let go.

(Copying onto his own Donald and Goofy instead, user-tested 2026-10-22: their AI still started attacks, and marking
them knocked out to stop it, +0x9B8 bit 2, froze the game in its weapon pass, exe+0x3BF0A0.)

Test (one PC, the echo, a mod built with KH2COOP_PARTY_COPIES=1): party_test.txt saying "copies" shows this game's
own Donald and Goofy through the copies, beside them (TEST_OFFSET), without parking them; "park" parks them and
hides the copies (as while the other player is in another room).
"""
from __future__ import annotations

import os
import struct
import time

from anim_hook import COPY_WEAPON_SLOTS, CONTROLLER_OFFSET, HIDE_DEPTH, PARTY_SLOTS, PARTY_TABLE, available_indices

SEND_RATE = 1 / 30
STALE = 1.0
COPY_SLOTS = (8, 9)                  # puppet slots of the copies (enemy sync: 0-7)
# The copies: two entries (make_v2_mod COPY_ENTRIES), each rewritten in the game's entry table into a clone of the
# party member it copies (_clone: model, move set, character number) and spawned at run time from its list, per room.
# Any member: Donald, Goofy, a world's guest (Jack, Auron...), in any costume: his own member has its files loaded.
COPY_ENTRIES = (1501, 2423)
COPY_LISTS = ("m_ca", "m_cb")
RECORD = 0x60   # an entry table record (00objentry.bin)
NO_COPY_WORLDS = {"zz", "es", "wm", "po", "di", "lm"}   # (make_v2_mod SKIP_WORLDS and COPY_SKIP_WORLDS)
WORLDS = "zz es tt di hb bb he al mu po lk lm dc wi nm wm ca tr eh".split()   # (the room id's low byte)
POS, YAW, STATS, CHARACTER, OWNER, ENTRY = 0x670, 0x68C, 0x5C0, 0x260, 0x268, 0x914
SEARCH_EVERY = 1.0
# The copies' weapons, built by the game (anim_hook CODE4, as the form keyblades) from the files his own Donald and
# Goofy hold (their group), attached by hand to the copy's hand joint, playing the copy's animation (a weapon's motion
# set has an entry for each of its holder's animations: COPY_WEAPON_SLOTS). Character: (weapon entry, model, motion
# set, joint) - the real Donald's and Goofy's, read in game 2026-10-22.
# (what his own Donald and Goofy hold: _weapon_info; outside a costume, 1979 W_EX020_A0 joint 131 and 2001 W_EX030_A0
# joint 101)
WEAPON_GIVE_UP = 5.0
FILES_RETRY = 8.0   # a weapon's files not in after this long (with nothing else loading): asked for again
# Built from the real ones' files, the game overflowed its stack at the next door or world change (twice,
# user-tested 2026-10-22), so they get their own copies now (as his keyblade has). KH2COOP_COPY_WEAPONS=0: none.
KEYBLADE_GRACE = 3.0   # seconds after a room settles that the copies wait for his keyblade before spawning anyway
COPY_WEAPONS_ON =os.environ.get("KH2COOP_COPY_WEAPONS", "1") == "1"
HOLDER, JOINT, FADE = 0x6A0, 0x6A4, 0xA08
DELETE_FLAGS, DELETE_BIT = 0x9B8, 0x10   # with fade 0, the game's pass over characters deletes one (exe+0x3BFF1A)
CHARACTER_LIST, NEXT = 0x2A171C8, 0xA90   # the game's live characters: first one, and each one's handle to the next
LINEUP_STABLE = 1.0   # seconds his party must stay the same before the copies clone it
SAFE_FRAME = {0, 1, 2, 6, 8, 9, 14, 15}           # trigger types in Donald's and Goofy's move sets (P_EX020/030.mset):
SAFE_RANGE = {0, 1, 2, 3, 16, 22, 23}             # a guest copy plays no animation with another (_unsafe)
GUEST_MOVES = set(range(0, 20))   # what a guest's copy plays (stand, walk, run, jump, fall, land...: trim_mset KEEP)
MOVES_ONLY = {10}   # ... the guests whose copies crashed a fight with their attacks: Jack (character 10)
MEMBER_HOLD, HOLD_FADE = 1.5, 0.5   # a member swapped out stays (fade held there) this long after the copies go
SPAWN_ARRIVES = 3.0   # a copy's spawn is built within this long of asking (found about a second after)
STRAY_WHOLE, INFLIGHT_MAX = 0.5, 4.0   # a copy still being built counts as whole this long after it shows (with its
# move set); after INFLIGHT_MAX it's no longer waited for
SWEEP_EVERY, SWEEP_AFTER_START = 0.5, 5.0   # seconds between looks for stray copies (the game respawning our
# lists in a swap), and none before this long after the co-op starts
LINEUP_ALONE = 30.0   # a party smaller than this room's was is cloned once it has stayed so this long (a Limit, Duck Flare,
# takes a member out for its length: copies made and their weapon files loaded meanwhile, beside the Limit's own
# files, crashed the game, user-tested 2026-10-23)
HOLDER_POINTER = 0xBF8   # a weapon's own pointer to its holder (beside the handle at HOLDER)
WEAPON_LIST, WEAPON_NODE, NODE_NEXT = 0x8B8, 0x7B0, 0x104   # a holder's weapon list (first, last), a weapon's node
# in it and the node's handle to the next (exe+0x3D9D81: the teardown's unlink)
TEST_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "party_test.txt")
TEST_OFFSET = 150.0


class PartySync:
    def __init__(self, game, link, sender):
        self.game, self.link, self.mem = game, link, game.mem
        self.sender = sender
        self.last_send = 0.0
        self.copies = {}       # character number -> its copy's object in this room
        self.lineup = None     # [(character, its real entry, model, move set file)] the copies clone in this room
        self.spawned = {}      # copy index -> the room it was spawned in
        self.copies_seen = None
        self.table = None      # (address, count) of the game's entry table
        self.weapon_infos = {}   # character -> (entry, model, motion set path, joint) of what his own one holds
        self.want = {}         # character number -> its copy's move set (the loaded file's data)
        self.searched = 0.0
        self.playing = {}      # puppet slot -> animation it plays
        self.parked = {}       # puppet slot -> his own party member parked there
        self.indices = {}      # (object, move set) -> animations it has
        self.unsafe = {}       # (object, move set) -> a guest copy's animations it mustn't play (_unsafe)
        self.weapons = {}      # character number -> (its copy, the weapon built for it: 0 none)
        self.weapon_asked = None   # (character, copy, WEAPON_GROUP to put back, when) while CODE4 builds one
        self.weapon_room = self.weapon_loading = None
        self.weapon_groups = {}   # character -> the file group its weapon's files went into, in this room
        self.weapon_files_asked = {}   # character -> when its weapon files were asked for in this room
        self.old_keyblade = None
        self.weapon_room_seen = False
        self.started = time.time()

    def log(self, msg):
        if self.game.anim:
            self.game.anim.log(f"party: {msg}")
        print(f"  [party] {msg}")

    def _members(self):
        """This game's party members besides the player: [(object, stats slot, character number)]."""
        out = []
        for obj in struct.unpack("<2Q", self.mem.read(self.mem.base + PARTY_TABLE + 8, 16)):
            if not obj:
                continue
            slot = struct.unpack("<Q", self.mem.read(obj + STATS, 8))[0]
            if slot:
                out.append((obj, slot, struct.unpack("<i", self.mem.read(slot + CHARACTER, 4))[0]))
        return out

    def tick(self):
        try:
            test = open(TEST_FILE).read().strip() if os.path.exists(TEST_FILE) else ""
            if self.sender:
                self._send()
            if (not self.sender or test in ("copies", "park")) and self.game.anim and self.game.apply:
                self._show(test)
        except OSError as e:   # (loading; logged once per room and place, as one kept the second copy from coming)
            import traceback
            where = traceback.extract_tb(e.__traceback__)[-2:]
            key = (getattr(self, "weapon_room", None), tuple((f.name, f.lineno) for f in where))
            if key not in self.__dict__.setdefault("read_errors", set()):
                self.read_errors.add(key)
                self.log(f"read error ({e}) at " + " <- ".join(f"{f.name}:{f.lineno}" for f in reversed(where)))

    def _send(self):
        now = time.time()
        if now - self.last_send < SEND_RATE:
            return
        self.last_send = now
        room = self.mem.read_u32(self.game.a["room_id"])
        entries = []
        for obj, slot, char in self._members():
            x, y, z = struct.unpack("<3f", self.mem.read(obj + POS, 12))
            yaw = struct.unpack("<f", self.mem.read(obj + YAW, 4))[0]
            anim = struct.unpack("<I", self.mem.read(obj + CONTROLLER_OFFSET + 0x28, 4))[0]
            hp, max_hp = struct.unpack("<II", self.mem.read(slot, 8))
            mp, max_mp = struct.unpack("<II", self.mem.read(slot + 0x180, 8))
            entries.append((char & 0xFFFF, x, y, z, yaw, anim, hp & 0xFFFF, max_hp & 0xFFFF, mp & 0xFFFF,
                            max_mp & 0xFFFF))
        self.link.send_party(room, entries)

    # --- the Roxas player's side ---

    def _show(self, test):
        data = self.link.party
        fresh = bool(data) and time.time() - data[2] < STALE
        here = self.mem.read_u16(self.game.a["room_id"])
        theirs = {e[0]: e for e in data[1]} if fresh else {}
        self._new_room(here)
        together = fresh and data[0] & 0xFFFF == here
        if test == "park":   # (echo test: his own parked, the copies hidden, as when the other player is elsewhere)
            together = False
        # the copies: the real party members while we're together, else hidden
        world = WORLDS[here & 0xFF] if (here & 0xFF) < len(WORLDS) else ""
        if world in NO_COPY_WORLDS:
            return self._park(fresh, test, theirs)
        forms = getattr(self.game, "forms", None)
        hook, game = self.game.anim.hook, self.game
        # (nothing else loading either: spawned while his keyblade loaded, a copy's model went into the keyblade's
        # group, the game didn't find it in the copy's, and Halloween Town crashed, exe+0x39CC89, user-tested
        # 2026-10-22)
        loading = (hook.spawn_pending() or hook.load_pending() or hook.create_pending()
                   or getattr(game, "_weapon_loading", None) or getattr(forms, "_loading", None)
                   or getattr(forms, "_key_asked", None) or self.weapon_loading or self.weapon_asked)
        # (and after his keyblade, whose load starts once the room has settled too: the same tick would load both;
        # without one, a room entered in a Drive form, KEYBLADE_GRACE after the room settled)
        settled = bool(game._cache_settled() and forms and forms.room == here and not forms.busy())
        if not settled:
            self.settled_since = None
        elif not getattr(self, "settled_since", None):
            self.settled_since = time.time()
        keyblade = getattr(game, "_weapon", None) not in (None, 0, self.old_keyblade)
        if not keyblade and not (settled and time.time() - self.settled_since > KEYBLADE_GRACE):
            loading = True
        # A member swapped out (the command menu, mid-room): the game marks it (+0x9B8 bit 4), fades it out, deletes
        # it at fade 0 (exe+0x3BFF1A) and then frees its party slot's files, the newcomer's loading into the same
        # memory, whoever still holds them. The copies use those files (a Jack copy crashed the game in its next
        # effect, 3 ms after the free, user-tested 2026-10-22), so they're deleted as soon as the mark shows, the
        # member held (fade above 0) for MEMBER_HOLD meanwhile so their last effects play out on loaded files, and
        # the copies come back for the new lineup once it has held for LINEUP_STABLE. Their weapons can't be deleted
        # (attached by hand: deleted any way, the game's character or weapon list tangled, a freeze in its pass,
        # exe+0x3BF68C / 0x3BF0B0) nor left on a deleted copy (they call it through their own pointer, +0xBF8, crash
        # exe+0x3D26A5): they're handed to this player's own character, unseen, and given to the next copy of the
        # same member (_spare); all user-tested 2026-10-23.
        members = self._members()
        leaving = [obj for obj, _, _ in members
                   if struct.unpack("<I", self.mem.read(obj + DELETE_FLAGS, 4))[0] & DELETE_BIT]
        signature = tuple((c, struct.unpack("<H", self.mem.read(obj + ENTRY, 2))[0]) for obj, _, c in members)
        if signature != getattr(self, "signature", None):
            self.signature, self.signature_since = signature, time.time()
        if leaving or (self.lineup is not None and signature != self.lineup_signature):
            # (copies spawned but not found yet count too: a second swap while one was coming left it standing on
            # the freed files, crash exe+0x1A869C, user-tested 2026-10-23; the sweep goes on through the hold)
            had = bool(self.copies) or bool(self.spawned) or hook.spawn_pending() or bool(self._sweep())
            self._remove_copies("a member leaves" if leaving else "the party changed")
            # (and every weapon file of ours out of the newcomer's sight, built from or not: Goofy's shield files,
            # loaded for a copy the swap removed before its build, counted as his, crash exe+0x39CC89 looking up
            # obj/W_EX030_A0_NM.mdlx, user-tested 2026-10-23; one being built is garbled once built)
            building = self.weapon_groups.get(self.weapon_asked[0]) if self.weapon_asked else None
            for char, group in list(self.weapon_groups.items()):
                if group != building:
                    self._hide_files(group)
                    del self.weapon_groups[char]   # (a later copy loads them anew)
                    self.weapon_files_asked.pop(char, None)
            # (the copy entries made clones of the member staying meanwhile, whose files stay in a room group: the
            # swap runs the room's spawn lists again, ours too, and built a copy of the member that had left, crash
            # exe+0x39CC89 from exe+0x3EF750; this player's own character's files are in a group the spawn's model
            # lookup skips, 10000 and up, the same crash; user-tested 2026-10-23. What it builds the sweep removes.)
            # (not one whose spawn is still being built: it takes its file group at the start and its model's name
            # at the end, so a clone changed between had the game look for one member's model in the other's group,
            # crash exe+0x39CC89 from exe+0x3EF750 a second after the release, user-tested 2026-10-23)
            staying = [obj for obj, _, _ in members if obj not in leaving]
            if staying and not getattr(self, "neutral", False):
                real = struct.unpack("<H", self.mem.read(staying[0] + ENTRY, 2))[0]
                self.neutral = all(self._clone(entry, real) for entry in COPY_ENTRIES if entry not in self.inflight)
                self.log(f"copy entries cloned from the member staying (entry {real}) through the swap"
                         + (f", but {sorted(self.inflight)} (still being built)" if self.inflight else ""))
            for obj in leaving:
                if had and obj not in self.holds:
                    self.holds[obj] = time.time() + MEMBER_HOLD
            for p, obj in list(self.parked.items()):
                if obj in leaving:
                    self._unpark(p, obj)
            self.lineup, self.spawned = None, {}
        # (strays: through a hold, and otherwise twice a second while no copy of ours is on its way)
        # (not in the first moments after the co-op starts: copies a restart finds again aren't known yet)
        if self.holds or (time.time() - getattr(self, "swept", 0) > SWEEP_EVERY
                          and time.time() - getattr(self, "spawn_at", 0) > SPAWN_ARRIVES
                          and time.time() - self.started > SWEEP_AFTER_START):
            self.swept = time.time()
            for obj in self._sweep():
                self._delete(obj)
                self.log(f"stray copy {obj:#x} removed")
        self._hold_members(members)
        # (and the party whole again: a newcomer came over a second after the swap, so a lineup of the one member
        # left was cloned, and a third swap took that member while its copy was being built, crash exe+0x39CC89,
        # user-tested 2026-10-23; a party that stays smaller is cloned after LINEUP_ALONE)
        self.party_size = max(getattr(self, "party_size", 0), len(members))
        whole = len(members) >= self.party_size or time.time() - self.signature_since > LINEUP_ALONE
        if self.lineup is None and settled and not loading and not leaving and whole \
                and time.time() - self.signature_since > LINEUP_STABLE:
            self.lineup = self._lineup()   # (who his own party is in this room: the copies clone them)
            self.lineup_signature = signature
        for i, (char, real, model, motion) in enumerate(self.lineup or []):
            obj = self._copy(i, char, motion)
            if not obj:
                # Spawned one at a time (the second one's files went into a group after the first one's weapon's
                # otherwise), once the room has loaded, and only if a search found none (a co-op restarted in a room
                # where it had spawned them already would have made more).
                if self.spawned.get(i) != here and not loading and settled \
                        and time.time() - self.searched < SEARCH_EVERY and len(self.copies) == i:
                    # (strays with its entry first: one spawned during a room change, or not found in time)
                    strays = [o for o in self._sweep()
                              if struct.unpack("<H", self.mem.read(o + ENTRY, 2))[0] == COPY_ENTRIES[i]]
                    if strays:
                        for o in strays:
                            self._delete(o)
                        self.log(f"stray copies with entry {COPY_ENTRIES[i]} removed first: "
                                 f"{', '.join(hex(o) for o in strays)}")
                        break
                    self.spawned[i] = here
                    self.spawn_at = time.time()
                    self.inflight[COPY_ENTRIES[i]] = time.time()
                    if self._clone(COPY_ENTRIES[i], real):
                        self.neutral = False
                        hook.spawn_group(COPY_LISTS[i])
                        self.log(f"spawning copy {i} of character {char} ({model}, entry {real}: {COPY_LISTS[i]})")
                break
            e = theirs.get(char) if together else None
            if e:
                _, x, y, z, yaw, anim, *_ = e
                if test == "copies":
                    x += TEST_OFFSET
                if anim not in self._indices(obj):
                    anim = 0
                elif char in MOVES_ONLY and anim not in GUEST_MOVES and \
                        not os.environ.get("KH2COOP_GUEST_ATTACKS"):   # (research: their full moves)
                    # (Jack's copy moves but doesn't fight: with only the animations whose triggers Donald's and
                    # Goofy's never use left out, _unsafe, his copy still crashed a fight, exe+0x3BDE39, four times;
                    # Tron's fights fine with all his; user-tested 2026-10-23)
                    anim = 0
            else:
                (x, _, z), yaw, anim = struct.unpack("<3f", self.mem.read(obj + POS, 12)), 0.0, 0
                y = HIDE_DEPTH
            hook.set_guard_entry(i, COPY_ENTRIES[i])   # (the party guard: only this copy)
            self._puppet(COPY_SLOTS[i], obj, anim, (x, y, z), yaw)
            if COPY_WEAPONS_ON:
                self._weapon(char, obj, anim, COPY_WEAPON_SLOTS[i], here)
        self._park(fresh, test, theirs)

    def _sweep(self):
        """Live characters with a copy entry in this room not yet being deleted, besides the copies known: strays.
        Walks the game's own character list (its pass, exe+0x3BF667: head CHARACTER_LIST, next by the handle at
        +0xA90), so nothing already deleted is written to. One whose spawn is still being built (inflight) only once
        it's whole: its move set there and seen for STRAY_WHOLE (deleted half built, the spawn carried on with it)."""
        from file_cache import pointer
        known = set(self.copies.values()) | set(self.doomed or [])
        out, seen, now = [], set(), time.time()
        obj = struct.unpack("<Q", self.mem.read(self.mem.base + CHARACTER_LIST, 8))[0]
        while obj and obj not in seen and len(seen) < 1000:
            seen.add(obj)
            raw = self.mem.read(obj, 0xA94)
            entry = struct.unpack_from("<H", raw, ENTRY)[0]
            if entry in COPY_ENTRIES and obj not in known \
                    and not struct.unpack_from("<I", raw, DELETE_FLAGS)[0] & DELETE_BIT:
                mset = struct.unpack_from("<Q", raw, CONTROLLER_OFFSET)[0]
                first = self.stray_seen.setdefault(obj, now)
                if entry not in self.inflight or (self.mem.base < mset < self.mem.base + 0x3000000
                                                  and now - first >= STRAY_WHOLE):
                    out.append(obj)
                    self.inflight.pop(entry, None)
            obj = pointer(self.mem, struct.unpack_from("<I", raw, NEXT)[0])
        for entry, since in list(self.inflight.items()):
            if now - since > INFLIGHT_MAX:
                del self.inflight[entry]
        return out

    def _hold_members(self, members):
        """Keeps members being swapped out from being deleted (the game deletes one at fade 0) until their hold
        ends, and the copies' deletion from going ahead of a weapon still being built for one (_doomed)."""
        self._doomed()
        now = time.time()
        for obj, until in list(self.holds.items()):
            # (and on while a copy is still being built: it's deleted once whole, the member's files there till then)
            if now > until and not self.doomed and not self.inflight or obj not in [m[0] for m in members] or \
                    not struct.unpack("<I", self.mem.read(obj + DELETE_FLAGS, 4))[0] & DELETE_BIT:
                del self.holds[obj]
                self.log(f"let the member leaving go ({obj:#x})")
                continue
            self.mem.write(obj + FADE, struct.pack("<f", HOLD_FADE))

    def _remove_copies(self, why):
        """Deletes the copies the game's own way (fade 0 and the delete bit: its next pass over characters removes
        them), after letting go of their puppet slots and handing their weapons over (_spare)."""
        if not self.copies and not any(w for _, w in self.weapons.values()):
            return
        for p in COPY_SLOTS + COPY_WEAPON_SLOTS:
            self.game.anim.hook.puppet(p, 0, 0, (0, 0, 0), 0, False)
            self.playing.pop(p, None)
        for char, (copy, w) in self.weapons.items():
            if w:
                self._spare(char, w)
        self.doomed = list(self.copies.values())
        self.log(f"copies removed ({why}): {', '.join(hex(o) for o in self.copies.values()) or 'none found yet'}"
                 f"; spare weapons {', '.join(f'{c}: {w:#x}' for c, w in self.spares.items()) or 'none'}")
        self.copies, self.weapons, self.weapon_infos = {}, {}, {}
        self._doomed()

    def _doomed(self):
        """Deletes the removed copies, once no weapon is being built for one (else it's handed over first)."""
        if not self.doomed:
            return
        asked = self.weapon_asked
        if asked and asked[1] in self.doomed:
            hook = self.game.anim.hook
            built = hook.form_weapon()
            if not built and time.time() - asked[3] < WEAPON_GIVE_UP:
                return
            hook.set_weapon_group(asked[2])
            self.weapon_asked = None
            if built > 0:
                self._hide_files(self.weapon_groups.get(asked[0]))
                self._spare(asked[0], built)
        for obj in self.doomed:
            self._delete(obj)
        self.doomed = None

    def _hide_files(self, group):
        """Garbles the names of the file cache records in a copy weapon's own group (the top bit of the first letter,
        as anim_hook HIDE does for a moment), once its weapon is built from them. Under its real name the game took
        such a file for its own: swapped back in, Donald's staff counted as loaded, his group never got it, and the
        game didn't find it there (crash exe+0x39CC89 looking up obj/W_EX020_A0_NM.mdlx, user-tested 2026-10-23)."""
        from file_cache import records
        if not group:
            return
        for r, path, raw in records(self.mem):
            if struct.unpack_from("<I", raw, 0x48)[0] == group and path and not raw[4] & 0x80:
                self.mem.write(r + 4, bytes([raw[4] | 0x80]))

    def _spare(self, char, weapon):
        """Hands a copy's weapon to this player's own character (holder handle +0x6A0, joint 0, and the weapon's own
        holder pointer +0xBF8), unseen, kept for the next copy of character `char` in this room."""
        # (its holder handle 0: the room's teardown unlinks a weapon from its holder's weapon list, and this one is in
        # no live holder's, so it found the list's end and crashed, exe+0x3D9DBD, user-tested 2026-10-23; with no
        # holder it skips that. The pointer of its own, which its animation calls through, goes to the player.)
        player = struct.unpack("<Q", self.mem.read(self.mem.base + PARTY_TABLE, 8))[0]
        if not player:
            return
        self.mem.write(weapon + FADE, struct.pack("<f", 0.0))
        self.mem.write(weapon + HOLDER, struct.pack("<II", 0, 0))
        self.mem.write(weapon + HOLDER_POINTER, struct.pack("<Q", player))
        self.spares[char] = weapon

    def _link(self, holder, weapon):
        """Appends a weapon to its holder's weapon list (first +0x8B8 and last +0x8C0: the weapons' list nodes, each
        at weapon +0x7B0 with the handle to the next at node +0x104), as the game unlinks it from there."""
        node = weapon + WEAPON_NODE
        head, tail = struct.unpack("<QQ", self.mem.read(holder + WEAPON_LIST, 16))
        self.mem.write(node + NODE_NEXT, struct.pack("<I", 0))
        if not head:
            self.mem.write(holder + WEAPON_LIST, struct.pack("<QQ", node, node))
        elif node not in (head, tail):
            self.mem.write(tail + NODE_NEXT, struct.pack("<I", self._handle(node)))
            self.mem.write(holder + WEAPON_LIST + 8, struct.pack("<Q", node))

    def _handle(self, address):
        """A handle to `address` (the inverse of file_cache.pointer: its region's index, the low 25 bits, top bit)."""
        from file_cache import HANDLES
        for i in range(64):
            region = struct.unpack("<Q", self.mem.read(self.mem.base + HANDLES + 8 * i, 8))[0]
            if region and region == address & ~0x1FFFFFF:
                return 0x80000000 | (i << 25) | (address & 0x1FFFFFF)
        raise OSError(f"no handle region for {address:#x}")

    def _retarget_from(self, obj):
        """Enemies after `obj` (their target handles, +0xD38 / +0xD40: one that a copy hit keeps it) go after this
        player instead: a handle to a deleted character is read as one later (freed memory: the crash in a fight,
        exe+0x3BDE39)."""
        from enemy_record import room_enemies
        from revive import ENEMY_TARGET
        player = struct.unpack("<Q", self.mem.read(self.mem.base + PARTY_TABLE, 8))[0]
        if not player:
            return
        mine, theirs = self.mem.read(obj + 4, 4), self.mem.read(player + 4, 4)
        for _, enemy in room_enemies(self.mem):
            for off in ENEMY_TARGET:
                if self.mem.read(enemy + off, 4) == mine:
                    self.mem.write(enemy + off, theirs)

    def _delete(self, obj):
        self._retarget_from(obj)
        self.mem.write(obj + FADE, struct.pack("<f", 0.0))
        flags = struct.unpack("<I", self.mem.read(obj + DELETE_FLAGS, 4))[0]
        self.mem.write(obj + DELETE_FLAGS, struct.pack("<I", flags | DELETE_BIT))

    def _lineup(self):
        """His own party members in this room whose models are loaded where a copy's spawn finds them (a room group,
        below 10000: the game looks a spawned character's model up by name and group and reads a missing one through
        a null, exe+0x39CC89, user-tested 2026-10-22): [(character, its entry, model, move set file)]."""
        from file_cache import records
        groups = {}
        for _, path, raw in records(self.mem):
            groups.setdefault(path.lower(), []).append(struct.unpack_from("<I", raw, 0x48)[0])
        out = []
        for obj, _, char in self._members()[:len(COPY_ENTRIES)]:
            if os.environ.get("KH2COOP_NO_GUEST_COPIES") and char not in (2, 3):   # (research: Donald and Goofy only)
                self.log(f"character {char}: a guest, not copied (KH2COOP_NO_GUEST_COPIES)")
                continue
            real = struct.unpack("<H", self.mem.read(obj + ENTRY, 2))[0]
            rec = self._record(real)
            if not rec:
                self.log(f"character {char}: no entry {real} in the game's table; no copy")
                continue
            model = rec[8:0x28].split(b"\0")[0].decode("latin-1")
            motion = rec[0x28:0x48].split(b"\0")[0].decode("latin-1")
            have = groups.get(f"obj/{model}.mdlx".lower(), [])
            if not any(g < 10000 for g in have):
                self.log(f"character {char}: {model} not loaded in a room group ({[hex(g) for g in have]}); no copy")
                continue
            out.append((char, real, model, motion))
        self.log("copies here: " + (", ".join(f"character {c} as {m} (entry {r})" for c, r, m, _ in out) or "none")
                 + f" ({sum(len(g) for g in groups.values())} file records)")
        self._check_costume()
        return out

    def _check_costume(self):
        """Logs a room whose partner costume (make_v2_mod costume_entry, by room) isn't the one this player wears
        (Halloween and Christmas Town share world nm: the mod splits its rooms by number)."""
        from make_v2_mod import PARTNER_COSTUMES, costume_entry
        here = self.mem.read_u16(self.game.a["room_id"])
        if (here & 0xFF) >= len(WORLDS):
            return
        room = f"{WORLDS[here & 0xFF]}{here >> 8:02}"
        player = struct.unpack("<Q", self.mem.read(self.mem.base + PARTY_TABLE, 8))[0]
        worn = struct.unpack("<H", self.mem.read(player + ENTRY, 2))[0] if player else 0
        wears = {693: "NM", 2389: "XM", 1622: "TR", 1623: "WI"}.get(worn)
        given = next((c for c, v in PARTNER_COSTUMES.items() if v[0] == costume_entry(room)), None)
        if wears != given:
            self.log(f"costume mismatch in {room}: the player wears {wears or 'none'} (entry {worn}), "
                     f"the partner gets {given or 'none'} (make_v2_mod PARTNER_COSTUMES)")

    def _table(self):
        """(address, count) of the game's entry table (00objentry.bin, 0x60-byte records sorted by id, its count just
        before), found from a weapon's entry handle (its +8); None if no weapon is out."""
        from anim_hook import PARTY
        from file_cache import pointer
        if self.table:
            return self.table
        for obj in struct.unpack("<3Q", self.mem.read(self.mem.base + PARTY, 24)):
            weapon = struct.unpack("<Q", self.mem.read(obj + 0xD60, 8))[0] if obj else 0
            at = pointer(self.mem, struct.unpack("<I", self.mem.read(weapon + 8, 4))[0]) if weapon else 0
            if not at:
                continue
            while 0 < struct.unpack("<I", self.mem.read(at - RECORD, 4))[0] < struct.unpack("<I", self.mem.read(at, 4))[0]:
                at -= RECORD
            count = struct.unpack("<I", self.mem.read(at - 4, 4))[0]
            if 0 < count < 0x1000:
                self.table = (at, count)
                self.log(f"entry table at {at:#x}, {count} entries")
                return self.table
        return None

    def _record(self, entry, address=False):
        """Entry `entry`'s record in the game's entry table (its address with address=True), or None."""
        table = self._table()
        if not table:
            return None
        at, count = table
        blob = self.mem.read(at, RECORD * count)
        for k in range(count):
            if struct.unpack_from("<I", blob, RECORD * k)[0] == entry:
                return at + RECORD * k if address else blob[RECORD * k:RECORD * (k + 1)]
        return None

    def _clone(self, copy, real):
        """Rewrites copy entry `copy` in the game's table into a clone of entry `real`: its character number (+7),
        model and move set names (+8, +0x28) and flags (+0x48); its type stays the copy's (a battle NPC). True if
        done."""
        to, rec = self._record(copy, address=True), self._record(real)
        if not to or not rec:
            self.log(f"no entry {copy if not to else real} in the game's table; no copy")
            return False
        self.mem.write(to + 7, rec[7:0x4C])
        return True

    def _park(self, fresh, test, theirs):
        # his own Donald and Goofy: parked out of sight while the other player is connected (only where this room
        # has the copies: elsewhere his own Donald and Goofy stay out)
        members = self._members() if fresh and test != "copies" and self.copies else []
        for p, obj in list(self.parked.items()):
            if obj not in [m[0] for m in members]:
                self._unpark(p, obj)
        for i, (obj, slot, char) in enumerate(members[:len(PARTY_SLOTS)]):
            p = PARTY_SLOTS[i]
            if self.parked.get(p) != obj:
                if p in self.parked:
                    self._unpark(p, self.parked[p])
                self.parked[p] = obj
                self.log(f"his own character {char} parked out of sight ({obj:#x})")
            x, _, z = struct.unpack("<3f", self.mem.read(obj + POS, 12))
            self._puppet(p, obj, 0, (x, HIDE_DEPTH, z), 0.0)
            e = theirs.get(char)
            # (their HP and MP, as the other player's game has them: the HUD gauges read these; only into a stats slot
            # still this character's, slot +0x268 = its handle: during a door the table can name torn-down ones)
            owner = struct.unpack("<I", self.mem.read(slot + OWNER, 4))[0]
            if e and owner == struct.unpack("<I", self.mem.read(obj + 4, 4))[0]:
                _, _, _, _, _, _, hp, max_hp, mp, max_mp = e
                if max_hp:
                    self.mem.write(slot, struct.pack("<I", max(1, min(hp, max_hp))))
                if max_mp:
                    self.mem.write(slot + 0x180, struct.pack("<I", min(mp, max_mp)))

    def _weapon(self, char, copy, anim, p, here):
        """Its weapon: the files of both copies' weapons loaded once per room into a group of their own (WEAPON_FILES,
        freed with the room's form files: form_standin groups), then each built from them (CODE4), attached to the
        copy's hand and playing the copy's animation."""
        hook, game, now = self.game.anim.hook, self.game, time.time()
        forms = getattr(game, "forms", None)
        if not forms:
            return
        have = self.weapons.get(char)
        if have and have[0] != copy:   # (its copy is gone: a new room)
            self.game.anim.hook.puppet(p, 0, 0, (0, 0, 0), 0, False)
            self.playing.pop(p, None)
            del self.weapons[char]
            have = None
        if have:
            if have[1]:
                weapon = have[1]
                # (built with fade 0, unseen: his keyblade's is kept at 1 the same way, anim_hook CODE14)
                if struct.unpack("<f", self.mem.read(weapon + FADE, 4))[0] != 1.0:
                    self.mem.write(weapon + FADE, struct.pack("<f", 1.0))
                if anim not in self._indices(weapon):
                    anim = 0
                self._puppet(p, weapon, anim, None, 0.0)
                hook.tag_puppet(p, self.mem.read(copy + 4, 4))   # (its holder: the party guard)
            return
        if char in self.spares:   # (the last copy of this member in this room left its weapon with the player)
            weapon, info = self.spares.pop(char), self._weapon_info(char)
            self.mem.write(weapon + HOLDER, self.mem.read(copy + 4, 4) + struct.pack("<I", info[3] if info else 0))
            self.mem.write(weapon + HOLDER_POINTER, struct.pack("<Q", copy))
            self._link(copy, weapon)   # (the room's teardown unlinks it from there)
            self.weapons[char] = (copy, weapon)
            self.log(f"copy of character {char}: its spare weapon {weapon:#x} again")
            return
        if self.weapon_asked:   # (one build at a time, through CODE4's FW_* options)
            asked_char, asked_copy, restore, since = self.weapon_asked
            built = hook.form_weapon()
            if built or now - since > WEAPON_GIVE_UP:
                hook.set_weapon_group(restore)
                self.weapon_asked = None
                if built > 0:
                    self._hide_files(self.weapon_groups.get(asked_char))
                    joint = self.weapon_infos[asked_char][3]
                    self.mem.write(built + HOLDER, self.mem.read(asked_copy + 4, 4) + struct.pack("<I", joint))
                self.weapons[asked_char] = (asked_copy, max(built, 0))
                self.log(f"copy of character {asked_char}: weapon {built:#x}" if built > 0
                         else f"copy of character {asked_char}: no weapon")
            return
        if not getattr(game, "_weapon", None):   # (dropped for this room's: a new one is this room's, even at the old address)
            self.old_keyblade = None
        # (not before form_standin has this room too and has freed the last one's files: a weapon built before that
        # from the last room's group, freed under it, crashed the game reading its motion set, exe+0x3B68E0,
        # user-tested 2026-10-22)
        # (nor before both copies are in: the second one's spawn files went into the spawn's group, by then before
        # the first weapon's, and the game crashed, exe+0x3C859E, user-tested 2026-10-22)
        waits = [n for n, v in (("room change", forms.room != here),
                                ("copies spawning", len(self.copies) < len(self.lineup or [])
                                 or self.game.anim.hook.spawn_pending()),
                                ("build pending", hook.create_pending()), ("load pending", hook.load_pending()),
                                ("keyblade loading", getattr(game, "_weapon_loading", None)),
                                ("no keyblade yet", getattr(game, "_weapon", None) in (None, 0, self.old_keyblade)),
                                ("forms freeing", forms.busy()), ("form keyblade", getattr(forms, "_key_asked", None)),
                                ("form loading", getattr(forms, "_loading", None))) if v]
        if waits:
            self._wait(char, waits)
            return
        if self.weapon_loading:   # (CODE5 has queued them: WEAPON_GROUP back to his keyblade's)
            hook.set_weapon_group(self.weapon_loading[0])
            self.weapon_loading = None
        info = self._weapon_info(char)
        if not info:   # (his own holds none here: Pride Lands)
            self.weapons[char] = (copy, 0)
            return
        entry, model, motion, _ = info
        files = [f"obj/{model}.mdlx", f"obj/{model}.a.us", motion]
        group = self.weapon_groups.get(char)
        asked = self.weapon_files_asked.get(char)
        if asked and now - asked > FILES_RETRY and not self._group_of(f"obj/{model}.mdlx", group):
            asked = None   # (not there: ask again, in a new group)
        if not asked:
            # Its own files, into a group of its own after every group in use, picked now (forms' rule): the second
            # weapon's files added to the first one's group, with the room's enemies' group after it by then,
            # moved their files, and the next enemy animation crashed the game (exe+0x3C859E, user-tested
            # 2026-10-22). Each weapon separately also keeps the list to hide short.
            if not forms._safe() or not game._cache_settled():
                self._wait(char, ["unsafe" if not forms._safe() else "cache busy"])
                return
            used = [g for g in game._file_groups().values() if g < game.LIMIT_GROUP]
            if not used or max(used) + 1 >= game.LIMIT_GROUP:
                return
            group = self.weapon_groups[char] = max(used) + 1
            forms.groups.add(group)   # (freed at the next room change, with the forms' files)
            restore = hook.weapon_group()
            hook.load_weapon_files(entry, hide=self._copies_elsewhere(group, char), group=group, files_only=True,
                                   names=[motion])
            self.weapon_loading = (restore, now)
            self.weapon_files_asked[char] = now
            self.log(f"loading copy of character {char}'s weapon files into group {group:#x}")
            return
        missing = [f for f in files if not self._group_of(f, group)]
        if missing or not game._cache_settled():
            self._wait(char, [f"waiting for {' '.join(missing)} in group {group:#x}"] if missing else ["cache busy"])
            return
        restore = hook.weapon_group()
        hook.set_weapon_group(group)
        hook.create_form_weapon(copy, entry, 0, motion, group, hide=self._copies_elsewhere(group, char))
        self.weapon_asked = (char, copy, restore, now)

    def _new_room(self, here):
        """A new room, by the game's room id: its copies, weapons and files are new. Every tick, copies or not: noted
        only once the copies were found, after a costume world's run-time spawn his new keyblade was already built
        and counted as the last room's, and their weapons waited for ever (user-tested 2026-10-22)."""
        if here == self.weapon_room:
            return
        # (a copy weapon's build or file request from the last room not run yet: it runs at the partner's next
        # update, which came in the next world, and built a staff for the last room's copy, gone: crash
        # exe+0x3B5C1C, user-tested 2026-10-23. Taken back, WEAPON_GROUP back to his keyblade's.)
        hook = self.game.anim.hook
        if self.weapon_asked and hook.cancel_create():
            hook.set_weapon_group(self.weapon_asked[2])
            self.log("a copy weapon's build from the last room dropped")
        if self.weapon_loading and hook.cancel_load():
            self.log("a copy weapon's file request from the last room dropped")
        if self.weapon_loading:
            hook.set_weapon_group(self.weapon_loading[0])
        self.weapon_asked = None
        self.weapon_room, self.weapon_loading = here, None
        # (the copies and who they clone are this room's: his party can differ, a world's guest in it)
        for p in COPY_SLOTS:
            self.game.anim.hook.puppet(p, 0, 0, (0, 0, 0), 0, False)
            self.playing.pop(p, None)
        self.copies, self.lineup, self.weapon_infos = {}, None, {}
        # (a copy's spawn asked for in the last room and not run yet would run in this one, with the last room's
        # clone: two doors in quick succession left a stray copy and a crash in the next fight, user-tested
        # 2026-10-23)
        if self.game.anim.hook.cancel_spawn(COPY_LISTS):
            self.log("a copy's spawn from the last room dropped")
        self.holds, self.doomed, self.spares = {}, None, {}   # (gone with the last room: not to be written to)
        self.party_size = 0
        self.inflight, self.stray_seen = {}, {}   # copy entry -> when its spawn was asked; stray -> first seen
        self.weapon_groups = {}
        self.weapon_files_asked = {}
        self.__dict__["_waits"] = {}
        # (his keyblade from the last room still counts as built for a moment: a request then was replaced by
        # his new keyblade's load, and Donald's staff never came, user-tested 2026-10-22)
        # (only after a door: when the co-op starts, his keyblade is this room's)
        self.old_keyblade = getattr(self.game, "_weapon", None) if self.weapon_room_seen else None
        self.weapon_room_seen = True

    def _wait(self, char, why):
        waits = self.__dict__.setdefault("_waits", {})
        if waits.get(char) != why:
            waits[char] = why
            self.log(f"copy of character {char}'s weapon waits: {', '.join(why)}")

    def _copies_elsewhere(self, group, char):
        """File cache records of one copy's weapon's files in other groups (his own Donald's or Goofy's): out of
        sight while ours load and build, so ours are their own (sharing theirs: a stack overflow at the next door)."""
        from file_cache import records
        _, model, motion, _ = self.weapon_infos[char]
        names = {n.lower() for n in (f"obj/{model}.mdlx", f"obj/{model}.a.us", motion)}
        return [r for r, path, raw in records(self.mem)
                if path.lower() in names and struct.unpack_from("<I", raw, 0x48)[0] != group][:8]

    def _weapon_info(self, char):
        """(entry, model, motion set path, joint) of the weapon his own Donald or Goofy holds in this costume, or
        None (cached per costume)."""
        if char in self.weapon_infos:
            return self.weapon_infos[char]
        from file_cache import pointer, records
        info = None
        for obj, _, c in self._members():
            if c != char:
                continue
            weapon = struct.unpack("<Q", self.mem.read(obj + 0xD60, 8))[0]
            if not weapon:
                break
            entry_at = pointer(self.mem, struct.unpack("<I", self.mem.read(weapon + 8, 4))[0])
            mset = struct.unpack("<Q", self.mem.read(weapon + CONTROLLER_OFFSET, 8))[0]
            motion = next((path for _, path, raw in records(self.mem)
                           if struct.unpack_from("<Q", raw, 0x58)[0] == mset and raw[1] == 3), None)
            if entry_at and motion:
                entry = struct.unpack("<I", self.mem.read(entry_at, 4))[0]
                model = self.mem.read(entry_at + 8, 32).split(b"\0")[0].decode("latin-1")
                joint = struct.unpack("<I", self.mem.read(weapon + JOINT, 4))[0]
                info = (entry, model, motion, joint)
                self.log(f"character {char}'s weapon here: entry {entry} ({model}, {motion}, joint {joint})")
            break
        self.weapon_infos[char] = info
        return info

    def _group_of(self, path, group=None):
        """The group a loaded file is in (only `group`, if given), or 0."""
        from file_cache import records
        return next((g for _, p, raw in records(self.mem)
                     if p.lower() == path.lower() and raw[1] == 3
                     and (g := struct.unpack_from("<I", raw, 0x48)[0]) == (group if group is not None else g)), 0)

    def _puppet(self, p, obj, anim, pos, yaw):
        self.game.anim.hook.puppet(p, obj, anim, pos, yaw, restart=anim != self.playing.get(p))
        self.playing[p] = anim

    def _copy(self, i, char, motion):
        """Copy i's character in this room (the newest with its entry and the move set it clones), or 0."""
        entry = COPY_ENTRIES[i]
        obj = self.copies.get(char)
        if obj:
            try:
                if struct.unpack("<H", self.mem.read(obj + ENTRY, 2))[0] == entry and \
                        struct.unpack("<Q", self.mem.read(obj + CONTROLLER_OFFSET, 8))[0] == self.want.get(char):
                    return obj
            except OSError:
                pass
            self.copies.pop(char, None)
            p = COPY_SLOTS[i]
            self.game.anim.hook.puppet(p, 0, 0, (0, 0, 0), 0, False)   # (gone with its room)
            self.playing.pop(p, None)
        if time.time() - self.searched < SEARCH_EVERY:
            return 0
        self.searched = time.time()
        from file_cache import records
        from form_standin import SEARCH
        self.want[char] = next((struct.unpack_from("<Q", raw, 0x58)[0] for _, path, raw in records(self.mem)
                                if path.lower() == f"obj/{motion}".lower() and raw[1] == 3), 0)
        if not self.want.get(char):
            return 0
        blob = self.mem.read(self.mem.base + SEARCH[0], SEARCH[1] - SEARCH[0])
        found = [self.mem.base + SEARCH[0] + o for o in range(0, len(blob) - ENTRY - 2, 0x10)
                 if struct.unpack_from("<H", blob, o + ENTRY)[0] == entry
                 and struct.unpack_from("<Q", blob, o + CONTROLLER_OFFSET)[0] == self.want[char]]
        if found:
            self.copies[char] = found[-1]
            self.inflight.pop(entry, None)
            self.copies_seen = self.mem.read_u16(self.game.a["room_id"])
            self.log(f"copy of character {char} found ({found[-1]:#x})")
        return self.copies.get(char, 0)

    def _unsafe(self, obj):
        """Animation indices of a copy's move set with triggers of a type Donald's and Goofy's never use (SAFE_*):
        a guest's special attacks, whose objects, spawned by a copy, have no owner the game can read (Jack's range
        type 10: crash exe+0x3BDE39 reading the owner's +0xBF8 in a fight, four times, none with his copy left out,
        user-tested 2026-10-23). Read from the move set in memory (controller +0x00/+0x08), cached per set."""
        from file_cache import pointer
        ctrl = obj + CONTROLLER_OFFSET
        key = (obj, struct.unpack("<Q", self.mem.read(ctrl, 8))[0])
        if key in self.unsafe:
            return self.unsafe[key]
        out = set()
        for k in (0, 8):
            ptr = struct.unpack("<Q", self.mem.read(ctrl + k, 8))[0]
            if not ptr or self.mem.read(ptr, 3) != b"BAR":
                continue
            count = struct.unpack("<i", self.mem.read(ptr + 4, 4))[0]
            table = self.mem.read(ptr + 0x10, 16 * count)
            for i in range(count):
                _, _, name, off, size = struct.unpack_from("<HH4sII", table, 16 * i)
                if not size or name in (b"DUMM", bytes(4)):
                    continue
                try:   # (loaded, its offsets are handles: top bit, region, low 25 bits; file_cache.pointer)
                    addr = pointer(self.mem, off) if off & 0x80000000 else ptr + off
                    motion = self.mem.read(addr, 0x40)
                    if motion[:4] != b"BAR\x01":
                        continue
                    for j in range(min(struct.unpack_from("<i", motion, 4)[0], 3)):
                        t, _, _, o2, s2 = struct.unpack_from("<HH4sII", motion, 16 + 16 * j)
                        if t == 0x10 and 4 <= s2 < 0x10000:
                            at = pointer(self.mem, o2) if o2 & 0x80000000 else addr + o2
                            if self._risky(self.mem.read(at, s2)):
                                out.add(i // 4)
                except (OSError, struct.error):
                    continue
        self.unsafe[key] = out
        self.log(f"copy {obj:#x}: {len(out)} animations with triggers Donald's and Goofy's don't have, played as "
                 f"standing")
        return out

    @staticmethod
    def _risky(block):
        """A trigger block (range count, frame count, u16 frame offset; ranges: start, end, type, n, n x i16;
        frames: frame, type, n, n x i16) with a type outside SAFE_RANGE / SAFE_FRAME."""
        try:
            pos = 4
            for _ in range(block[0]):
                typ, n = block[pos + 4], block[pos + 5]
                if typ not in SAFE_RANGE:
                    return True
                pos += 6 + 2 * n
            pos = struct.unpack_from("<H", block, 2)[0]
            for _ in range(block[1]):
                typ, n = block[pos + 2], block[pos + 3]
                if typ not in SAFE_FRAME:
                    return True
                pos += 4 + 2 * n
        except (IndexError, struct.error):
            return True
        return False

    def _indices(self, obj):
        key = (obj, struct.unpack("<Q", self.mem.read(obj + CONTROLLER_OFFSET, 8))[0])
        if key not in self.indices:
            self.indices[key] = available_indices(self.mem, obj)
        return self.indices[key]

    def _unpark(self, p, obj):
        self.game.anim.hook.puppet(p, 0, 0, (0, 0, 0), 0, False)
        self.parked.pop(p, None)
        self.playing.pop(p, None)
        self.log(f"let go of his own {obj:#x}: it acts on its own again")

    def stop(self):
        hook = self.game.anim.hook if self.game.anim else None
        for p, obj in list(self.parked.items()):
            self._unpark(p, obj)
        if hook:
            for p in COPY_SLOTS + COPY_WEAPON_SLOTS:
                hook.puppet(p, 0, 0, (0, 0, 0), 0, False)
