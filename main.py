"""KH2 online co-op, step 4 prototype: position sync.

Each player controls Sora in their own game; Donald shows the other player
(Donald's model will become Roxas later). Needs lua/kh2coop.lua installed (see README).

Play together:
  Host:      python main.py host
  Player 2:  python main.py join <host-ip>

Test alone on one PC:
  Echo:      python main.py host --send-only        +  python main.py join 127.0.0.1 --delay 1000
             (Donald retraces your path 1 second behind you)
  Ghost:     python main.py host --record ghost.csv   (play for a while, Ctrl+C)
             then: python main.py host                +  python main.py join 127.0.0.1 --replay ghost.csv
             (Donald replays the recorded run while you play live; record in the same room you test in)
  Bad net:   add e.g. --lag 150 --jitter 60 --loss 0.1 to the side that shows Donald
Without the game: add --mock
"""
from __future__ import annotations

import argparse
import json
import math
import os
import struct
import time

from enemies import EnemyTracker, decode, encode
from net import Link, now_ms
from notify import say
from smoothing import Smoother

HERE = os.path.dirname(os.path.abspath(__file__))
NO_ANIM = 0xFFFFFFFF  # "animation unknown": Donald's own AI chooses
DRIVE_FORM = 0x9ACDD4  # save +0x3524: Sora's Drive form (0 none, 1 Valor, 2 Wisdom, 3 Limit, 4 Master, 5 Final, 6 Anti)
FORM_SHIFT = 24        # sent in the animation's top byte
ANTI_FORM = 6          # (DRIVE_FORM's numbering)
# Research (echo test): a form number in this file makes the other player count as in that form (form_standin).
FAKE_FORM = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_form.txt")
PART_SHIFT = 16        # a reaction command's part + 1 (anim_hook react_part) in bits 16-23
REACT_FIRST = 209      # Sora's own move set has indices below this; above are reaction entries (anim_hook)
# KH2COOP_TRACE=1: log the position and animation sent to the partner each update (apply_trace.txt)
TRACE = open(os.path.join(HERE, "apply_trace.txt"), "w") if os.environ.get("KH2COOP_TRACE") else None
WALK_SPEED, RUN_SPEED, FALL_SPEED = 80.0, 300.0, 250.0  # units/s (measured: walk ~130, run ~510)


class MockGame:
    """Stands in for KH2 so the netcode can be tested without the game running."""

    def __init__(self, role: str):
        self.r = 100 if role == "host" else 50
        self.start = time.time()

    def local_state(self):
        t = time.time() - self.start
        return 0, (math.cos(t) * self.r, 0.0, math.sin(t) * self.r), t % 6.283, 2

    def apply_remote(self, room, pos, rot, anim):
        pass

    def enemies(self, room):
        return []

    def apply_enemies(self, room, entries):
        pass

    def close(self):
        pass


class ReplayGame(MockGame):
    """A recorded run played back in a loop, standing in for the other player (no game needed)."""

    def __init__(self, path: str):
        self.frames = []
        with open(path) as f:
            for line in f:
                if line.startswith("#") or not line.strip():
                    continue
                cols = line.strip().split(",")
                ms, room, x, y, z, rot = cols[:6]
                anim = int(cols[6]) if len(cols) > 6 else NO_ANIM  # older recordings have no animation
                foes = decode(cols[7]) if len(cols) > 7 else []      # or no enemy HP
                self.frames.append((int(ms), int(room), (float(x), float(y), float(z)), float(rot), anim, foes))
        if len(self.frames) < 2:
            raise SystemExit(f"{path} has no recording in it.")
        self.length = self.frames[-1][0] - self.frames[0][0]
        self.start = time.time()
        self.i = 0

    def local_state(self):
        t = (time.time() - self.start) * 1000 % self.length + self.frames[0][0]
        if t < self.frames[self.i][0]:
            self.i = 0  # looped
        while self.i + 1 < len(self.frames) and self.frames[self.i + 1][0] <= t:
            self.i += 1
        _, room, pos, rot, anim, _ = self.frames[self.i]
        return room, pos, rot, anim

    def enemies(self, room):
        return self.frames[self.i][5]


class KH2Game:
    """You drive Sora; the other player is shown in the partner (Donald) slot, or with v2 by our own spawned Roxas
    (make_v2_mod.py: every room places him; Donald and Goofy stay in the party)."""

    def __init__(self, cfg: dict, apply: bool = True, v2: bool = False, roxas_keyblade: int = 0, pid: int = None):
        from memory import GameMemory

        a = cfg["addresses"]
        missing = [k for k in ("sora_pos", "partner_pos", "room_id") if a[k]["base"] is None]
        if missing:
            raise SystemExit(f"Addresses not found yet in config.json: {', '.join(missing)}. Use --mock to test networking.")
        self.mem = GameMemory(cfg["process_name"], pid=pid)
        self.a = a
        # Prefer handing state to lua/kh2coop.lua, which applies it in step with the game's frames.
        self.mailbox = None
        if apply and cfg.get("use_lua", True):
            from mailbox import Mailbox
            self.mailbox = Mailbox(self.mem)
        self.apply = apply
        self.v2 = v2
        self.roxas_keyblade = roxas_keyblade  # v2: his weapon's object entry id (0 = like Sora's)
        self.keyblade_fixed = bool(roxas_keyblade)  # --roxas-keyblade: ignore the other player's
        self._weapon_loading, self._replacing, self._weapon = None, 0, 0
        self._roxas, self._roxas_room, self._roxas_scan = 0, None, 0.0
        self.foes = EnemyTracker(self.mem)
        # Animation sync patches the game's "set animation" function (in memory only; removed on exit).
        # Drive forms only take Goofy, so the partner stays in the world (in memory only; removed on exit).
        self.drive_patched = False
        if apply and not v2:  # v2: Roxas isn't in the party, so forms can take Donald and Goofy as usual
            import drive_patch
            self.drive_patched = drive_patch.set_patch(self.mem, True)
            if not self.drive_patched:
                print("Drive patch not applied (unexpected game code): Drive forms will hide the other player.")
        self.anim = None
        if apply and cfg.get("sync_animation", True):
            import anim_hook
            from anim_hook import AnimDriver
            # v2: Roxas's own HUD gauge (patches 5/6, _roxas_stats); KH2COOP_NO_HUD=1 leaves the HUD alone
            anim_hook.HUD_GAUGE = bool(v2) and not os.environ.get("KH2COOP_NO_HUD")
            if anim_hook.HUD_GAUGE:
                self._hide_old_gauges()
            self.anim = AnimDriver(self.mem)
            self.anim.no_glide = False  # (blocking 200-209 also removed roll, double jump, dash: they share that range)
            self.foes.hook = self.anim.hook  # enemy damage goes through the game's own damage function

    def local_state(self):
        """Our state, or None while a room is loading (the party table is briefly empty then)."""
        try:
            # world | room << 8 | door << 16: the door is where we entered, so a partner can follow us in through it
            room = self.mem.read_u32(self.a["room_id"])
            pos = self.mem.read_floats(self.a["sora_pos"], 3)
            rot = self.mem.read_floats(self.a["sora_rot"], 1)[0]
            anim = self.mem.read_u32(self.a["sora_anim"])
            form = self.mem.read(self.mem.base + DRIVE_FORM, 1)[0]
        except OSError:
            return None
        if anim != NO_ANIM and anim >= REACT_FIRST and hasattr(self, "local_react"):
            part = self._local_react_part(anim)
            if part >= 0:  # a reaction command: which part of it (anim_hook react_part), in bits 16-23
                anim |= (part + 1) << PART_SHIFT
        if form and anim != NO_ANIM:
            anim |= form << FORM_SHIFT  # in a Drive form the index means a move of the form's own move set
        return room, pos, rot, anim

    def _local_react_part(self, entry):
        from anim_hook import PARTY, react_part
        try:
            sora = struct.unpack("<Q", self.mem.read(self.mem.base + PARTY, 8))[0]
            mset, motion = (struct.unpack("<Q", self.mem.read(sora + off, 8))[0] for off in (self.REACT_SET, 0x170))
        except OSError:
            return -1
        return react_part(self.mem, mset, entry, motion) if mset and motion else -1

    def apply_remote(self, room, pos, rot, anim):
        try:
            self._apply_remote(room, pos, rot, anim)
        except OSError:
            pass  # loading: Donald isn't there right now
        except Exception:   # (a bug here mustn't end the session: that left the patches in with nothing driving them)
            import traceback
            if time.time() - getattr(self, "_error_logged", 0) > 5:
                self._error_logged = time.time()
                text = traceback.format_exc()
                print(text)
                if self.anim:
                    self.anim.log("error (carrying on): " + text.strip().splitlines()[-1])

    def _partner(self):
        """The character showing the other player: a party member (v1) or the spawned Roxas (v2; 0 = none here)."""
        if not self.v2:
            from anim_hook import partner_object
            return partner_object(self.mem)
        from find_spawned import find_roxas, is_roxas
        from enemies import SLOT1
        # Sora down: game over (or Continue) deletes and rebuilds the room's objects in the same room, so the room
        # number doesn't change; writing to the old Roxas and his weapon then damaged freed memory (crash in the
        # game's allocator, exe+0x19C366, when Sora died). Let go of both, and start over once he's back up.
        # (The white-screen crash itself was the game clearing his weapon's slot past the end of his object:
        # anim_hook SLOT_CLEAR_SITES.)
        if struct.unpack("<I", self.mem.read(self.mem.base + SLOT1, 4))[0] == 0:
            if self._roxas_room is not None:
                self._roxas, self._roxas_room, self._weapon_holder = 0, None, None
                if self.anim:
                    self.anim.hook.forget_weapon()
                    self.anim.log("Sora is down: let go of Roxas and his keyblade until he's back up")
            return 0
        here = self.mem.read_u16(self.a["room_id"])
        if here != self._roxas_room:  # new room: the old objects are gone (their memory may be reused)
            self._roxas, self._roxas_room, self._weapon_holder = 0, here, None
            self._clear_targets()
            if self.anim:  # his old weapon too: the patch must stop touching it (the new Roxas may get the same
                self.anim.hook.forget_weapon()  # address, and so the same handle, as the old one)
        if not is_roxas(self.mem, self._roxas) and time.time() - self._roxas_scan > 0.5:
            self._roxas_scan = time.time()
            self._roxas = find_roxas(self.mem)
        return self._roxas if is_roxas(self.mem, self._roxas) else 0

    def _real_weapon(self, partner):
        """v2: once per room, and again when the other player changes keyblades, have the game build the spawned
        Roxas a real weapon, the other player's keyblade (anim_hook CODE5 loads its files, CODE4 builds it), and
        return it (0 until it exists)."""
        if not (self.anim and partner):
            return 0
        # Per room, not per object: the next room often puts him at the same address, and the old room's objects
        # (his weapon too, like Sora's, which gets a new address in every room) are gone.
        holder = (partner, self._roxas_room)
        new_room = holder != getattr(self, "_weapon_holder", None)
        # the other player changed keyblades: swap his in this room too (the old one goes when the new one is built)
        swap = (not new_room and self.roxas_keyblade and not self._weapon_loading
                and self.roxas_keyblade != getattr(self, "_weapon_id", None))
        # Only once the game has finished loading the room: after Continue it still loads in the background while
        # Roxas already moves, and our request (and its start-loading call) then crashed the file cache
        # (exe+0x3A62C4 / 0x1C5F10, a moment after Continue).
        # Nor in a room this player entered in a Drive form (or while in one): the loader (exe+0x3EF910, character
        # 1's weapon motion set) then overflowed the stack, 3 ms after the request, in Limit Form, and in such a
        # room even after the form ended (user-tested 2026-10-20). His keyblade comes back in the next room.
        if self._roxas_room != getattr(self, "_form_checked_room", None):
            self._form_checked_room, self._room_in_form = self._roxas_room, self._in_form()
        forms_busy = getattr(self, "forms", None) and self.forms.busy()  # (the last room's form files go first)
        if (new_room or swap) and (not self._cache_settled() or self._in_form() or self._room_in_form or forms_busy):
            return 0 if new_room else (self._weapon or self.anim.hook.weapon())
        if new_room or swap:
            self._replacing = (self._weapon or self.anim.hook.weapon()) if swap else 0
            self._weapon_holder, self._weapon, self._weapon_loading = holder, 0, None
            source = self._sora_weapon()
            # Always his own copy of the files (anim_hook ROXAS_GROUP): even Sora's own keyblade, as sharing Sora's
            # files crashed when Sora changed keyblades and the game freed them.
            want = self.roxas_keyblade or self._entry_id(source)
            self._weapon_id = want
            name = self._entry_name(source, want) if want else None
            if name:
                self._files_before = self._file_groups()
                if new_room or getattr(self, "_weapon_group", None) is None:  # (a swap adds to this room's group:
                    self._weapon_group = self._weapon_group_for_room()           # it's still the last one)
                self.anim.hook.load_weapon_files(want, hide=self._other_copies(name), group=self._weapon_group)
                self._weapon_loading = (want, name, time.time())
                self.anim.log(f"asked the game to load weapon {want}'s files ({name}) for {partner:#x} "
                              f"into file group {self._weapon_group:#x}")
            else:
                self.anim.log(f"no weapon entry {want}; no keyblade for him in this room")
        if self._weapon_loading:  # two steps: the game loads his keyblade's files in the background, then builds it
            want, name, since = self._weapon_loading
            entry = self.anim.hook.queued_entry()
            ours = self._queued_files() if entry else []
            if entry == 0:
                self._weapon_loading = None
                self.anim.log(f"the game has no weapon entry {want}")
            elif ours and all(raw[1] == 3 for _, _, raw in ours):
                self._weapon_loading = None
                names = {p.lower() for _, p, _ in ours}
                mine = {r for r, _, _ in ours}
                from file_cache import records
                hide = [r for r, p, _ in records(self.mem) if p.lower() in names and r not in mine]
                if os.environ.get("KH2COOP_NO_BUILD"):  # research: load his files but build nothing
                    self.anim.log("KH2COOP_NO_BUILD: files loaded, no weapon built")
                    return 0
                self.anim.hook.create_weapon(entry_id=want, hide=hide, replace=self._replacing)
                self._replacing = 0
                self.anim.log(f"weapon {want}'s files loaded after {time.time() - since:.1f} s "
                              f"({', '.join(p for _, p, _ in ours)}); asked for the weapon, hiding "
                              f"{len(hide)} other copies from it")
            elif time.time() - since > 15:
                self._weapon_loading = None
                self.anim.log(f"weapon {want}'s files didn't load in 15 s; no keyblade for him in this room")
            return self._replacing  # (his old keyblade meanwhile, on a swap)
        if not self._weapon:
            self._weapon = self.anim.hook.weapon()
            if self._weapon:
                self.anim.log(f"weapon {self._weapon:#x} built for {partner:#x}")
        return self._weapon

    def local_keyblade(self):
        """Our equipped keyblade (object entry id), for the other player's Roxas; 0 while unknown."""
        try:
            return self._entry_id(self._sora_weapon())
        except OSError:
            return 0

    def local_form_key(self):
        """In a Drive form with two keyblades, the off-hand one (the form's own equipped keyblade: the character's
        second weapon slot, +0xD68), as an object entry id; else 0. The other screen's form character holds it."""
        try:
            if not self.mem.read(self.mem.base + DRIVE_FORM, 1)[0]:
                return 0
            sora = struct.unpack("<Q", self.mem.read(self.mem.base + 0xABCFE8, 8))[0]
            return self._entry_id(struct.unpack("<Q", self.mem.read(sora + 0xD68, 8))[0]) if sora else 0
        except OSError:
            return 0

    REACT_SET = 0x2B8  # character: the move set its current reaction command animation comes from (anim_hook)

    def local_react(self):
        """The file name of the move set our latest reaction command animation came from (an enemy's, e.g.
        "M_EX890.mset"), sent to the other player so their Roxas plays it from their copy (anim_hook REACT_MSET).
        Kept after the move ends: the other screen plays it a moment later."""
        from anim_hook import PARTY
        from file_cache import records
        try:
            sora = struct.unpack("<Q", self.mem.read(self.mem.base + PARTY, 8))[0]
            mset = struct.unpack("<Q", self.mem.read(sora + self.REACT_SET, 8))[0] if sora else 0
            if mset and mset != getattr(self, "_react_ptr", None):
                self._react_ptr = mset
                self._react_name = next((path.split("/")[-1] for _, path, raw in records(self.mem)
                                         if struct.unpack_from("<Q", raw, 0x58)[0] == mset), "")
        except OSError:
            pass
        return getattr(self, "_react_name", "")

    def _react_mset(self):
        """Our copy of the move set the other player's reaction command animations come from (partner_react, a
        file name), or 0 if it isn't loaded here."""
        name = (getattr(self, "partner_react", "") or "").lower()
        if not name:
            return 0
        now = time.time()
        cached = getattr(self, "_react_cache", None)
        if cached and cached[0] == name and now - cached[2] < 1.0:
            return cached[1]
        from file_cache import records
        mset = next((struct.unpack_from("<Q", raw, 0x58)[0] for _, path, raw in records(self.mem)
                     if path.lower().split("/")[-1] == name and raw[1] == 3), 0)
        self._react_cache = (name, mset, now)
        return mset

    def local_hp(self):
        """Our (HP, max HP, MP, max MP) (stats slot +0, +4, +0x180, +0x184), for the other player's Roxas; zeros
        while unknown."""
        from enemies import SLOT1
        try:
            slot = self.mem.read(self.mem.base + SLOT1, 0x188)
        except OSError:
            return 0, 0, 0, 0
        return struct.unpack_from("<II", slot, 0) + struct.unpack_from("<II", slot, 0x180)

    def partner_keyblade(self, entry_id):
        """The other player's equipped keyblade: Roxas holds it (swapped in this room, see _real_weapon), unless
        --roxas-keyblade chose one."""
        if entry_id and not self.keyblade_fixed and entry_id != self.roxas_keyblade:
            if self.anim:
                self.anim.log(f"other player's keyblade: {entry_id}")
            self.roxas_keyblade = entry_id

    def _sora_weapon(self):
        """Sora's keyblade object (character +0xD60), or 0. Roxas's real weapon is built from its entry, since its
        files are loaded: a weapon whose files weren't loaded made the game wait inside our hook until the stack
        overflowed (the Kingdom Key while Sora held another keyblade; our own copy, entry 260, even when a room
        object had loaded the same files)."""
        from anim_hook import PARTY
        slots = struct.unpack("<QQQ", self.mem.read(self.mem.base + PARTY, 24))
        sora = next((s for s in slots if s and struct.unpack("<H", self.mem.read(s + 0x914, 2))[0] == 84), slots[0])
        return struct.unpack("<Q", self.mem.read(sora + 0xD60, 8))[0] if sora else 0

    def _entry_id(self, weapon):
        """The object entry id (00objentry.bin) of weapon object `weapon` (its +8: a handle to its entry)."""
        from file_cache import pointer
        if not weapon:
            return 0
        entry = pointer(self.mem, struct.unpack("<I", self.mem.read(weapon + 8, 4))[0])
        return struct.unpack("<I", self.mem.read(entry, 4))[0] if entry else 0

    def _entry_name(self, weapon, entry_id, span_records=600):
        """Model name of object entry `entry_id`, found in the game's entry table near Sora's weapon's entry
        (0x60-byte records, by id but with gaps); None if it isn't a weapon (type 5)."""
        from file_cache import pointer
        if not weapon:
            return None
        here = pointer(self.mem, struct.unpack("<I", self.mem.read(weapon + 8, 4))[0])
        span = 0x60 * span_records
        start = here - span
        block = self.mem.read(start, 2 * span)
        for at in range(0, len(block) - 0x60, 0x60):
            i, kind = struct.unpack_from("<IB", block, at)
            if i == entry_id:
                return block[at + 8:at + 0x28].split(b"\0")[0].decode("latin-1") if kind == 5 or os.environ.get("KH2COOP_ANY_ENTRY") else None  # (research: any entry)
        return None

    def _in_form(self):
        """True while this player is in a Drive form (or the save's form byte can't be read)."""
        try:
            return self.mem.read(self.mem.base + DRIVE_FORM, 1)[0] != 0
        except OSError:
            return True

    def _cache_settled(self, quiet=1.0):
        """True once no file in the game's cache has been waiting to load for `quiet` seconds."""
        from file_cache import records
        busy = any(raw[1] != 3 for _, _, raw in records(self.mem))
        now = time.time()
        if busy:
            self._idle_since = None
            return False
        if getattr(self, "_idle_since", None) is None:
            self._idle_since = now
        return now - self._idle_since >= quiet

    def _file_groups(self):
        """{record: group} of the game's file cache (file_cache.py)."""
        from file_cache import records
        return {r: struct.unpack_from("<I", raw, 0x48)[0] for r, _, raw in records(self.mem)}

    LIMIT_GROUP = 0x1388  # the limits' files: his group stays below them (anim_hook ROXAS_GROUP)

    def _weapon_group_for_room(self):
        """His keyblade files' group in this room (anim_hook WEAPON_GROUP): one past the last group in use below the
        limits, so queuing his files moves none the game holds (his last room's group left out)."""
        from anim_hook import ROXAS_GROUP
        from file_cache import records
        # An earlier run in this room (a restart without a door) left his group: only keyblade files, above the room
        # objects'. Reuse it (_queued_files takes the files there), or every restart loads another copy, until the
        # cache is full and his files never load (seen after four restarts in one room).
        groups = {}
        for _, path, raw in records(self.mem):
            groups.setdefault(struct.unpack_from("<I", raw, 0x48)[0], []).append(path.lower())
        leftover = [g for g, paths in groups.items() if ROXAS_GROUP < g < self.LIMIT_GROUP
                    and all(p.startswith("obj/w_") for p in paths)]
        if leftover:  # (one with a motion set, if any: a run stopped mid-load leaves some without)
            complete = [g for g in leftover if any(p.endswith(".mset") for p in groups[g])]
            return max(complete or leftover)
        old = getattr(self, "_weapon_group", None)
        used = [g for g in self._file_groups().values() if g < self.LIMIT_GROUP and g != old]
        group = max(used + [ROXAS_GROUP]) + 1
        return group if group < self.LIMIT_GROUP else ROXAS_GROUP

    def _queued_files(self):
        """His files: in his group (_weapon_group), the records his request made, or weapon files (obj/W_...) already
        there (a swap, or a restart in the same room, reuses those)."""
        from anim_hook import ROXAS_GROUP
        from file_cache import records
        before = getattr(self, "_files_before", {})
        group = getattr(self, "_weapon_group", None) or ROXAS_GROUP
        return [(r, path, raw) for r, path, raw in records(self.mem)
                if struct.unpack_from("<I", raw, 0x48)[0] == group
                and (r not in before or path.lower().startswith("obj/w_"))]

    def _other_copies(self, name):
        """File cache records in use (group below 10000) that his request would otherwise share instead of loading
        his own: Sora's weapon files (his motion set is Sora's, W_EX010.mset) and any copy of keyblade `name`'s."""
        from anim_hook import ROXAS_GROUP, WEAPON_ORDER
        from file_cache import records
        mine = getattr(self, "_weapon_group", None) or ROXAS_GROUP
        out = []
        for r, path, raw in records(self.mem):
            group = struct.unpack_from("<I", raw, 0x48)[0]
            if group < 10000 and group != mine and (
                    group == WEAPON_ORDER or path.lower().startswith(f"obj/{name.lower()}.")):
                out.append(r)
        return out

    def _roxas_stats(self, partner):
        """His HUD gauge (v2, unless KH2COOP_NO_HUD=1: anim_hook HUD_GAUGE): a gauge reads HP from its character's
        stats slot (exe+0x18E8A0: slot +0 HP, +4 max HP). Giving Roxas a slot of his own made the game take him for a
        target (its top-right enemy HP bar latched onto him), so the gauge shows a stand-in character instead
        (anim_hook STAND_IN): a zeroed block with a stats slot of its own (a copy of Sora's), its HP and MP kept at
        the other player's (HP at least 1)."""
        from anim_hook import HUD_GAUGE, PARTY_GAUGES, STAND_IN
        if not (partner and self.anim and HUD_GAUGE):
            return
        from enemies import SLOT1
        if not getattr(self, "_stand_in", None):
            # Its stats slot is ours too (a copy of Sora's, at +0x1000): one from the game's allocator (CODE6,
            # character 14) made the game show it as a guest fighter, a boss-style HP bar at the top right. The
            # game never frees this one, as no game object owns it (it freed a slot of ours given to Roxas
            # himself, breaking its allocator).
            from mailbox import k32
            self._stand_in = k32.VirtualAllocEx(self.mem.handle, None, 0x2000, 0x3000, 0x04)  # zeroed, read/write
            slot = self._stand_in + 0x1000
            self.mem.write(slot, self.mem.read(self.mem.base + SLOT1, 0x278))
            self.mem.write(slot + 0x260, bytes(0x18))  # no character, count or owner
            self.mem.write(self._stand_in + 0x5C0, struct.pack("<Q", slot))
            self.mem.write(self.anim.hook.cave + STAND_IN, struct.pack("<Q", self._stand_in))
            self.anim.log(f"HUD stand-in character at {self._stand_in:#x}, stats slot {slot:#x}")
        slot = self._stand_in + 0x1000
        if getattr(self, "_stats_logged", None) != slot:
            self._stats_logged = slot
            self.anim.log(f"HUD stand-in has stats slot {slot:#x}")
        # The gauge's face: binding reads the "face" picture from its character's .a.us file (+0x928, exe+0x3B57B0).
        # Roxas's entry loads playable Roxas's (make_v2_mod: N_ZZ010.a.us), so the stand-in shares his, kept current
        # as each room loads a new copy (0 with an older build of the mod: an empty face).
        face = struct.unpack("<Q", self.mem.read(partner + 0x928, 8))[0]
        self.mem.write(self._stand_in + 0x928, struct.pack("<Q", face))
        # His own HUD gauge: the HUD's teardown (room changes, death) destroys it with its own (patch 6), so ask
        # again whenever it's missing while the HUD's party gauges exist.
        hud_up = struct.unpack("<Q", self.mem.read(self.mem.base + PARTY_GAUGES, 8))[0]
        if HUD_GAUGE and hud_up and not self.anim.hook.gauge() and time.time() - getattr(self, "_gauge_asked", 0) > 1:
            self._gauge_asked = time.time()
            self.anim.hook.request_gauge()
            self.anim.log(f"asked the game for Roxas's HUD gauge ({partner:#x})")
        stats = getattr(self, "partner_hp", None) or self.local_hp()
        hp, max_hp = max(1, stats[0]), max(1, stats[1])
        self.mem.write(slot, struct.pack("<II", hp, max_hp))
        if len(stats) >= 4 and stats[3]:  # MP (the gauge's blue ring reads the slot's +0x180 / +0x184)
            self.mem.write(slot + 0x180, struct.pack("<II", stats[2], stats[3]))
        # A new gauge: bind it once more, now that its HP is right (made before that, it kept a low-HP look:
        # blinking red), then move it to its own group (binding puts it in group 6 again).
        gauge = self.anim.hook.gauge()
        if not gauge:  # destroyed with the HUD: the next one is new even at the same address (Continue reused it)
            self._gauge_grouped = self._gauge_rebound = None
        if gauge and gauge != getattr(self, "_gauge_grouped", None):
            if getattr(self, "_gauge_rebound", None) != gauge:
                self._gauge_rebound, self._gauge_rebind_at = gauge, time.time()
                self.anim.hook.request_gauge()
            elif not self.anim.hook.gauge_pending() or time.time() - self._gauge_rebind_at > 0.3:
                self._gauge_grouped = gauge
                self._regroup_gauge(gauge)
        revive = getattr(self, "revive", None)
        if gauge and revive and (revive.their_down or (stats[0] == 0 and stats[1])):
            # Knocked out (revive.py): 0 HP on the stand-in (only its gauge reads it; it copies its character's HP
            # every frame) and the gauge's knocked-out face (state 2), asked again until it holds
            self.mem.write(slot, struct.pack("<I", 0))
            state = struct.unpack("<i", self.mem.read(gauge + 0x20, 4))[0]
            if state != 2 and time.time() - getattr(self, "_gauge_down_asked", 0) > 0.3:
                if self.anim.hook.gauge_request(3):
                    self._gauge_down_asked = time.time()
            self._gauge_low = None   # (refreshed once they're up)
            return
        if gauge:  # the HP the gauge shows (+0x2C, +0x30): the game updates these on a party member's damage and
            self.mem.write(gauge + 0x2C, struct.pack("<ii", hp, hp))  # heal events only, so it stayed at 1
            # Its low-HP look (blinking red at HP <= max / 4, exe+0x3C1D30): the game refreshes it on damage and
            # heal events, so have it refreshed (anim_hook CODE10) when his HP crosses that line
            low = hp <= max_hp // 4
            dropped = gauge == getattr(self, "_gauge_low_for", None) and hp < getattr(self, "_gauge_hp", hp)
            self._gauge_hp = hp
            if low != getattr(self, "_gauge_low", None) or gauge != getattr(self, "_gauge_low_for", None):
                self._gauge_low, self._gauge_low_for = low, gauge
                self.anim.hook.refresh_gauge_state()  # (and the matching face: normal or low HP)
            elif dropped:
                self.anim.hook.gauge_hit()  # the hurt face, as for a party member taking damage

    HUD_ELEMENTS = 0xABCD20  # [[exe+...]+8]: the HUD's elements, each +0x8 next (handle), +0x10 flags, +0x14 group
    GAUGE_GROUP = 100        # unused by the game (seen: 0-6, 17; 10 was the lock-on target display's)

    LEFTOVER_GROUP = 101     # also unused: the gauges of an earlier run, hidden

    def _hide_old_gauges(self):
        """Hide the partner gauges an earlier run (or this one, on the way out) made: each run makes its own, and
        the HUD keeps the old one until its teardown (room change), so restarting co-op in a room stacked them (6
        restarts: 66 elements, their see-through backings one black disc). Moved to a group of their own too."""
        from file_cache import pointer
        try:
            node = struct.unpack("<Q", self.mem.read(struct.unpack("<Q", self.mem.read(
                self.mem.base + self.HUD_ELEMENTS, 8))[0] + 8, 8))[0]
            for _ in range(5000):
                if not node:
                    break
                if struct.unpack("<i", self.mem.read(node + 0x14, 4))[0] == self.GAUGE_GROUP:
                    flags, = struct.unpack("<I", self.mem.read(node + 0x10, 4))
                    self.mem.write(node + 0x10, struct.pack("<Ii", flags | 0x40, self.LEFTOVER_GROUP))
                node = pointer(self.mem, struct.unpack("<I", self.mem.read(node + 8, 4))[0])
        except OSError:
            pass  # the game is gone (or no HUD)

    def _regroup_gauge(self, gauge):
        """The HUD shows and hides its elements by group (exe+0x167070 / 0x167020: flag 0x40 = hidden), and a
        gauge's group is its +0x34 + 3 + its layout index (exe+0x17EDF0). Index 2 puts his gauge above Goofy's but
        makes its group 6, a guest's boss-style HP bar's group: showing his gauge showed that bar. So his gauge's
        elements (all inside it) move to a group of their own, +0x34 to match, and group 6's others hide again."""
        from anim_hook import GAUGE_INDEX
        from file_cache import pointer
        old = struct.unpack("<i", self.mem.read(gauge + 0x34, 4))[0] + 3 + GAUGE_INDEX
        self.mem.write(gauge + 0x34, struct.pack("<i", self.GAUGE_GROUP - 3 - GAUGE_INDEX))
        node = struct.unpack("<Q", self.mem.read(struct.unpack("<Q", self.mem.read(
            self.mem.base + self.HUD_ELEMENTS, 8))[0] + 8, 8))[0]
        moved = hidden = 0
        for _ in range(5000):
            if not node:
                break
            group, = struct.unpack("<i", self.mem.read(node + 0x14, 4))
            if gauge <= node < gauge + 0x1710:
                self.mem.write(node + 0x14, struct.pack("<i", self.GAUGE_GROUP))
                moved += 1
            elif group == old and old != self.GAUGE_GROUP and GAUGE_INDEX == 2:
                flags, = struct.unpack("<I", self.mem.read(node + 0x10, 4))
                self.mem.write(node + 0x10, struct.pack("<I", flags | 0x40))
                hidden += 1
            node = pointer(self.mem, struct.unpack("<I", self.mem.read(node + 8, 4))[0])
        self.anim.log(f"HUD gauge {gauge:#x}: {moved} elements moved from group {old} to {self.GAUGE_GROUP}, "
                      f"{hidden} of group {old}'s others hidden")

    # Enemies' targets: an enemy picks its target (+0xBF8, exe+0x3BE2B0) from the game's target list (exe+0x2A16370:
    # 8 x {priority, character}; exe+0x40C870 takes the lowest priority, at random among equals), or Sora when it's
    # empty, or whoever last hit it (+0xD40). Scripts fill the list for escort fights (exe+0x3BD410, Minnie's); it is
    # otherwise empty, so enemies went for Roxas only right after he hit them. With Sora and him both in it at the same
    # priority they pick either. Left alone while a script has put anyone else in it.
    TARGETS, PLAYER = 0x2A16370, 0x2A105D0
    TARGET_PRIORITY = 1

    def _hide_partner(self, partner, hidden):
        """Hide the partner and his keyblade (anim_hook PARTNER_HIDE: patch 2 holds his fade at 0, sets the hidden
        bits and keeps him below the floor) or show him again."""
        from anim_hook import FADE, PARTNER_HIDE
        changed = hidden != getattr(self, "_partner_hidden", False)
        if not self.anim or not (hidden or changed):
            return  # (hidden: set every time, as a form ending clears the flag, form_standin.stop)
        self._partner_hidden = hidden
        try:
            self.mem.write(self.anim.hook.cave + PARTNER_HIDE, struct.pack("<I", 1 if hidden else 0))
            if not hidden and partner:
                self.mem.write(partner + FADE, struct.pack("<f", 1.0))
                flags = struct.unpack("<I", self.mem.read(partner + 0x124, 4))[0]
                self.mem.write(partner + 0x124, struct.pack("<I", flags & ~0x180))
        except OSError:
            pass
        if changed:
            self.anim.log("partner hidden: the other player is in another room" if hidden else "partner shown again")

    def _clear_targets(self):
        """At a room change: our entries out of the enemies' target list at once (pointers: the last room's partner is
        freed with it, and an enemy of the new room that picked him held a handle to freed memory and crashed the
        game in a fight, exe+0x3BDE39 reading its +0xBF8, user-tested 2026-10-23). _enemy_targets puts the new room's
        back once he's found."""
        if os.environ.get("KH2COOP_NO_TARGETS") or not getattr(self, "_targets_set", None):
            return
        try:
            base = self.mem.base
            entries = [struct.unpack("<iiQ", self.mem.read(base + self.TARGETS + 16 * i, 16)) for i in range(8)]
            if any(obj == self._targets_set for _, _, obj in entries):
                kept = [e for e in entries if e[2] and e[2] != self._targets_set]
                kept += [(0, 0, 0)] * (8 - len(kept))
                self.mem.write(base + self.TARGETS, b"".join(struct.pack("<iiQ", *e) for e in kept))
        except OSError:
            pass
        self._targets_set = None

    def _enemy_targets(self, partner, include=True):
        if os.environ.get("KH2COOP_NO_TARGETS"):
            return
        base = self.mem.base
        entries = [struct.unpack("<iiQ", self.mem.read(base + self.TARGETS + 16 * i, 16)) for i in range(8)]
        sora = struct.unpack("<Q", self.mem.read(base + self.PLAYER, 8))[0]
        party = struct.unpack("<3Q", self.mem.read(base + 0xABCFE8, 24))  # (Sora's object changes with Drive forms)
        ours = {sora, partner, getattr(self, "_targets_set", None), *party} - {None, 0}
        if any(obj and obj not in ours for _, _, obj in entries):
            return  # a script's list (an escort fight)
        # A knocked-out player (revive.py) isn't a target: the enemies go after the one still up
        revive = getattr(self, "revive", None)
        me_down, them_down = bool(revive and revive.down), bool(revive and revive.link.downed)
        want = [(self.TARGET_PRIORITY, 0, sora)] if sora and not me_down else []
        if partner and sora and include and not them_down:  # (not while the other player is elsewhere: their Roxas here is hidden)
            want.append((self.TARGET_PRIORITY, 0, partner))
        want += [(0, 0, 0)] * (8 - len(want))
        if entries != want:
            self.mem.write(base + self.TARGETS, b"".join(struct.pack("<iiQ", *e) for e in want))
        self._targets_set = partner

    def _apply_remote(self, room, pos, rot, anim):
        self.remote_room, self.remote_pos = room & 0xFFFF, pos   # (revive.py: are they here, how near)
        partner = self._partner()
        try:
            present = room & 0xFFFF == self.mem.read_u16(self.a["room_id"])  # (the other player is in this room)
        except OSError:
            present = False
        if self.v2:
            self._roxas_stats(partner)
            self._enemy_targets(partner, include=present)
        if self.v2 and getattr(self, "forms", None):  # (a room change frees the last room's form files first)
            self.forms.check_room(self.mem.read_u16(self.a["room_id"]))
        key =self._real_weapon(partner) if self.v2 else 0  # his keyblade, built by the game (it follows his moves)
        react_at = -1
        if anim != NO_ANIM and (anim >> PART_SHIFT) & 0xFF:  # a reaction command's part (local_state)
            react_at = ((anim >> PART_SHIFT) & 0xFF) - 1
            anim &= ~(0xFF << PART_SHIFT)
        if self.v2 and self.anim:  # their Drive form: a character of that form stands in for the partner
            if anim != NO_ANIM:
                self._remote_form, self._remote_index = (anim >> FORM_SHIFT) & 0xFF, anim & 0xFFFF
                fake = FAKE_FORM and os.path.exists(FAKE_FORM) and open(FAKE_FORM).read().strip()
                if fake and fake.isdigit():  # (echo test: as if the other player were in that form)
                    self._remote_form = int(fake)
            if not hasattr(self, "forms"):
                from form_standin import FormStandIn
                self.forms = FormStandIn(self)
            here = self.mem.read_u16(self.a["room_id"])
            shown = self.forms.update(here, room & 0xFFFF == here, getattr(self, "_remote_form", 0),
                                      getattr(self, "_remote_index", 0), pos, rot)
            # The hidden partner keeps playing their moves (his shouts voice the form character), but Anti Form has
            # no voice in the game: he just stands then.
            if shown and self.forms.active == ANTI_FORM and anim != NO_ANIM:
                anim = 0
            # While they're in another room, their Roxas here is hidden (patch 2, as under a form character): no
            # stand-in wandering the room on his own.
            if not shown:
                self._hide_partner(partner, not present)
        anim = self._form_stand_in(pos, anim)
        if TRACE:
            TRACE.write(f"{time.time():.3f} anim={anim} pos=({pos[0]:.0f},{pos[1]:.0f},{pos[2]:.0f})\n")
        if self.anim:
            same_room = room & 0xFFFF == self.mem.read_u16(self.a["room_id"])
            self.anim.apply(anim if same_room else None, partner, follower=key,
                            react_mset=self._react_mset() if self.v2 else 0, react_at=react_at)
        if self.mailbox:
            # the Lua script checks the room itself
            self.mailbox.write(room, pos, rot, partner=partner, follow=getattr(self, "follow", True), spawned=self.v2)
            return
        if room & 0xFFFF != self.mem.read_u16(self.a["room_id"]):
            return  # different rooms
        self.mem.write_floats(self.a["partner_pos"], pos)
        self.mem.write_floats(self.a["partner_rot"], [rot])
        self.mem.write_floats(self.a["partner_facing"], [math.sin(rot), 0.0, math.cos(rot)])

    def _form_stand_in(self, pos, anim):
        """Drive form move sets number their moves like Sora's (0-19 moving, 151-153/181-183 attacks, Final's
        float = glide 205-208), so moves the partner (Roxas) has pass through. For the form's own moves, pick
        stand, walk, run or fall from how fast the other player moves instead."""
        now = time.time()
        last, self._last_move = getattr(self, "_last_move", None), (now, pos)
        if anim == NO_ANIM or not anim >> FORM_SHIFT:
            return anim
        index = anim & ((1 << FORM_SHIFT) - 1)
        form = anim >> FORM_SHIFT
        if self.anim:
            from form_moves import FORM_MOVES
            slot = FORM_MOVES.get(form, {}).get(index)
            if slot in self.anim.available:
                return slot  # the form's own animation for this move
            from anim_hook import map_index
            if map_index(index, self.anim.available) is not None:
                return index  # AnimDriver maps it (directly or to its closest move)
        if not last or now - last[0] <= 0:
            return 0
        dt = now - last[0]
        horizontal = math.hypot(pos[0] - last[1][0], pos[2] - last[1][2]) / dt
        vertical = abs(pos[1] - last[1][1]) / dt
        if vertical > FALL_SPEED:
            return 5
        return 2 if horizontal > RUN_SPEED else 1 if horizontal > WALK_SPEED else 0

    def enemies(self, room):
        try:
            return self.foes.snapshot(room & 0xFFFF)
        except OSError:
            return []

    def apply_enemies(self, room, entries):
        """Take the other player's damage: only when we're in the same room."""
        try:
            if self.apply and room == self.mem.read_u16(self.a["room_id"]):
                self.foes.apply(entries)
        except OSError:
            pass

    # Enemy sync: the host's game runs the enemies; the joiner's enemies are puppets of the host's (anim_hook
    # PUPPETS): same stats slot and object entry, the host's position, yaw and animation. Their attacks then reach the
    # joiner's Sora where the host's enemies attack Roxas (who is the joiner there). HP and kills: apply_enemies.
    FOE_STALE = 0.5  # seconds without an update from the host: give the enemies back to their own logic

    def foe_states(self):
        """[(slot, entry, x, y, z, yaw, anim)] of this room's enemies, for the other player's puppets."""
        from enemy_record import ANIM, ENTRY, POS, YAW, room_enemies
        out = []
        try:
            for n, o in room_enemies(self.mem):
                entry = struct.unpack("<H", self.mem.read(o + ENTRY, 2))[0]
                x, y, z = struct.unpack("<3f", self.mem.read(o + POS, 12))
                yaw = struct.unpack("<f", self.mem.read(o + YAW, 4))[0]
                out.append((n, entry, x, y, z, yaw, struct.unpack("<I", self.mem.read(o + ANIM, 4))[0]))
        except OSError:
            return []
        return out

    def drive_foes(self, foes):
        """Make this room's enemies follow the host's (`foes`: link.foes), or let them go when that's stale, from
        another room, or gone."""
        if not (self.anim and self.apply):
            return
        from enemy_record import ENTRY, room_enemies
        from party_sync import COPY_SLOTS
        hook = self.anim.hook
        puppets = getattr(self, "_puppets", None)
        if puppets is None:
            puppets = self._puppets = {}  # local enemy object -> (puppet slot, animation it plays)
        want = {}
        try:
            room = self.mem.read_u32(self.a["room_id"])
            if foes and time.time() - foes[2] < self.FOE_STALE and foes[0] & 0xFFFF == room & 0xFFFF:
                live = dict(room_enemies(self.mem))
                for slot, entry, x, y, z, yaw, anim in foes[1]:
                    o = live.get(slot)
                    if o and struct.unpack("<H", self.mem.read(o + ENTRY, 2))[0] == entry:
                        want[o] = ((x, y, z), yaw, anim)
            for o in [o for o in puppets if o not in want]:  # gone there (killed), or no longer driven
                hook.puppet(puppets.pop(o)[0], 0, 0, (0, 0, 0), 0, False)
            used = {p for p, _ in puppets.values()}
            for o, (pos, yaw, anim) in want.items():
                if o not in puppets:
                    free = next((p for p in range(min(COPY_SLOTS)) if p not in used), None)  # (8-11: party, 12: revive, 13-15: forms)
                    if free is None:
                        continue
                    used.add(free)
                    puppets[o] = (free, None)
                    self.anim.log(f"enemy {o:#x} now follows the host's")
                p, playing = puppets[o]
                hook.puppet(p, o, anim, pos, yaw, restart=anim != playing)
                puppets[o] = (p, anim)
        except OSError:
            pass

    def close(self):
        # Each step on its own: if the game already closed (or crashed), the writes fail, and one failure must not
        # skip the rest (the stop file's removal, the launcher's cleanup).
        def step(fn):
            try:
                fn()
            except OSError:
                pass  # the game is already gone

        if getattr(self, "_puppets", None) and self.anim:
            for p, _ in self._puppets.values():
                step(lambda p=p: self.anim.hook.puppet(p, 0, 0, (0, 0, 0), 0, False))
        if self.drive_patched:
            import drive_patch
            step(lambda: drive_patch.set_patch(self.mem, False))
        if getattr(self, "shop_menu", None):
            step(self.shop_menu.uninstall)
        for part in ("forms", "revive", "party"):
            if getattr(self, part, None):
                step(getattr(self, part).stop)
        if self.anim:
            from anim_hook import HUD_GAUGE
            if HUD_GAUGE:
                step(self._hide_old_gauges)
            step(self.anim.close)
        if self.mailbox:
            self.mailbox.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("role", choices=["host", "join"])
    ap.add_argument("host_ip", nargs="?")
    ap.add_argument("--mock", action="store_true", help="fake game, for testing networking")
    ap.add_argument("--seconds", type=float, default=0, help="stop after N seconds (0 = run until Ctrl+C)")
    ap.add_argument("--send-only", action="store_true", help="don't show the other player (solo echo test)")
    ap.add_argument("--delay", type=float, default=0, help="show the other player N extra ms late (solo echo test)")
    ap.add_argument("--interp", type=float, default=100, help="smoothing buffer in ms (default 100)")
    ap.add_argument("--record", metavar="FILE", help="save your own movements to FILE (CSV)")
    ap.add_argument("--replay", metavar="FILE", help="be a ghost player: send a recording instead of a game")
    ap.add_argument("--lag", type=float, default=0, help="simulate incoming delay in ms")
    ap.add_argument("--jitter", type=float, default=0, help="simulate random extra delay of up to N ms")
    ap.add_argument("--no-anim", action="store_true", help="don't sync animations (position and facing only)")
    ap.add_argument("--no-share", action="store_true",
                    help="don't share progress (story, chests, munny, items); each player keeps their own")
    ap.add_argument("--no-party", action="store_true",
                    help="don't share Donald and Goofy (each player keeps their own)")
    ap.add_argument("--adopt", choices=["ask", "yes", "no"], default="ask",
                    help="player 2: replace your story/chests/munny/items with the host's when connecting")
    ap.add_argument("--travel", choices=["free", "together"], default="free",
                    help="free: explore separately, F6 = next door goes to your partner (default); "
                         "together: whoever moved last leads, the other follows through the next door")
    ap.add_argument("--v2", action="store_true",
                    help="show the other player as our own spawned Roxas (mod kh2coop/v2-roxas), not in Donald's slot")
    ap.add_argument("--play-as", choices=["sora", "roxas"], default="sora",
                    help="who you play (v2): the other player is shown as the other one, with that one's voice lines")
    ap.add_argument("--enemy-sync", choices=["auto", "on", "off"], default="auto",
                    help="v2: the host's enemies drive the joiner's (auto: except when joining this PC, the echo test)")
    ap.add_argument("--roxas-keyblade", type=int, default=0, metavar="ID",
                    help="v2: Roxas's keyblade, as a weapon object entry id (103 = Kingdom Key; default: the one "
                         "the other player has equipped)")
    ap.add_argument("--loss", type=float, default=0, help="simulate losing this fraction of updates (0-1)")
    ap.add_argument("--pid", type=int, default=None, help="attach to this KH2 PID (local co-op: two instances)")
    args = ap.parse_args()
    if args.role == "join" and not args.host_ip:
        ap.error("join needs the host's IP address")
    if args.role == "join" and not args.no_share and not args.replay and not args.mock and not args.send_only             and args.adopt == "ask":
        print("Shared progress: story, chests, munny and items will be the same for both players.")
        answer = input("Start from the HOST's progress? This replaces yours in memory (saving makes it permanent). "
                       "[y/N] ").strip().lower()
        args.adopt = "yes" if answer in ("y", "yes") else "no"

    with open(os.path.join(HERE, "config.json")) as f:
        cfg = json.load(f)
    if args.no_anim:
        cfg["sync_animation"] = False
    port = cfg["network"]["port"]
    if args.replay:
        game = ReplayGame(args.replay)
    elif args.mock:
        game = MockGame(args.role)
    else:
        import anim_hook
        anim_hook.PARTNER = "sora" if args.play_as == "roxas" else "roxas"  # (his voice lines: VOICE_CYCLES)
        game = KH2Game(cfg, apply=not args.send_only, v2=args.v2, roxas_keyblade=args.roxas_keyblade, pid=args.pid)
    link = Link(port, args.host_ip if args.role == "join" else None, args.lag, args.jitter, args.loss)
    what = "ghost from " + args.replay if args.replay else "mock game" if args.mock else "KH2"
    print(f"{'Hosting on port' if args.role == 'host' else 'Joining ' + args.host_ip + ':'} {port} ({what})")
    if args.lag or args.jitter or args.loss:
        print(f"Simulating bad network: lag {args.lag:.0f} ms, jitter {args.jitter:.0f} ms, loss {args.loss:.0%}")

    record = open(args.record, "w") if args.record else None
    if record:
        record.write("# ms,room,x,y,z,rot,anim,enemies (slot:gen:hp:max;...)\n")
        print(f"Recording your movements to {args.record}. Press Ctrl+C to stop.")
    try:
        loop(args, cfg, game, link, record)
    except KeyboardInterrupt:
        pass
    finally:
        game.close()
        if record:
            record.close()
            print(f"Saved recording to {args.record}")


GO_TO_PARTNER_KEY = 0x75  # F6 (Windows virtual-key code)


class Travel:
    """Whether doors take you to the other player.

    free (default): open world. Doors work normally, so each player can explore a different world. Press F6 and
        the next door takes you to wherever the other player is (press again to cancel).
    together: whoever moved to their room last leads, and the other player's next door follows them. (A door
        never follows someone who moved before you did; otherwise whoever travels somewhere new would be
        pulled straight back, and nobody could lead.)
    """

    def __init__(self, mode="free", keys=True):
        self.mode, self.keys = mode, keys
        self.my_room = self.their_room = None
        self.my_at = self.their_at = 0.0
        self.armed = False   # free mode: F6 pressed, next door goes to the other player
        self.key_down = False

    def mine(self, room, now):
        if room & 0xFFFF != self.my_room:
            self.my_room, self.my_at = room & 0xFFFF, now
            if self.armed and self.my_room == self.their_room:
                self.armed = False
                say("Joined your partner")

    def theirs(self, room, sender_ms, offset):
        if room & 0xFFFF != self.their_room:
            self.their_room, self.their_at = room & 0xFFFF, sender_ms + offset  # in our clock

    def poll_keys(self):
        if not self.keys or self.mode != "free":
            return
        import ctypes
        down = bool(ctypes.windll.user32.GetAsyncKeyState(GO_TO_PARTNER_KEY) & 0x8000)
        if down and not self.key_down:
            if self.their_room is None:
                say("No partner connected yet")
            elif self.their_room == self.my_room:
                say("You are already with your partner")
            else:
                self.armed = not self.armed
                say("Next door takes you to your partner" if self.armed else "Going to your partner cancelled")
        self.key_down = down

    @property
    def follow(self):
        if self.mode == "together":
            return self.their_at > self.my_at
        return self.armed


def loop(args, cfg, game, link, record):
    interval = 1 / cfg["network"]["send_rate_hz"]
    show = not args.send_only and not args.replay
    smoother = Smoother(args.interp, args.delay)
    start = last_print = last_foes = last_gear = last_states = time.time()
    last_state_at = 0.0   # when the other player's state last came through (standby only after a long silence)
    received = 0
    foes = []
    # Enemy sync (v2): the host's enemies drive the joiner's. Not in the solo echo test (joining this PC): there the
    # "host's" enemies are our own, and following themselves they'd stand still.
    foe_sync = (args.v2 and isinstance(game, KH2Game) and args.enemy_sync != "off"
                and not (args.enemy_sync == "auto" and args.role == "join"
                         and args.host_ip in ("127.0.0.1", "localhost")))
    if args.v2 and not foe_sync and args.role == "join":
        print("Enemy sync off (solo echo test or --enemy-sync off): your enemies run on their own.")
    travel = Travel(args.travel, keys=isinstance(game, KH2Game) and game.apply)
    sync = None
    if isinstance(game, KH2Game) and game.apply and not args.no_share:
        from savesync import GameStore, SaveSync
        sync = SaveSync(GameStore(game.mem), link.send_sync, args.role, adopt=args.adopt == "yes",
                        log=lambda m: print(f"  [shared] {m}"))
        print("Sharing progress: story, chests, rooms visited, munny, items.")
        try:   # "Buy for Partner" in the shop menu: what you buy from that list goes to the other player
            from shop_menu import ShopMenu
            game.shop_menu = ShopMenu(game.mem, log=lambda m: print(f"  [shared] {m}"))
            if game.shop_menu.install():
                sync.partner_mode = game.shop_menu.partner_mode
        except OSError as e:
            print(f"  [shared] shop menu: not added ({e})")
    options = None  # the co-op Config rows (game_options.py): both players' alike (enemies are matched by max HP)
    if isinstance(game, KH2Game) and game.apply:
        from game_options import OptionSync
        options = OptionSync(game.mem, link.send_sync, args.role, log=lambda m: print(f"  [options] {m}"))
    revive = None  # (v2) knocked out instead of Game Over while the other player is up and here; their Cure revives
    if args.v2 and isinstance(game, KH2Game) and game.apply and game.anim and not args.send_only:
        from revive import Revive
        revive = game.revive = Revive(game, link)
    notices = None  # co-op notices in the game's own INFORMATION bar (notify.Notices): joined / left / down / up
    if isinstance(game, KH2Game) and game.apply and game.anim and not args.send_only:
        from notify import Notices
        notices = Notices(game.anim.hook, "Sora" if args.play_as == "roxas" else "Roxas", log=game.anim.log)
    party = None  # Donald and Goofy shared: the Sora player's are the real ones (party_sync.py)
    if isinstance(game, KH2Game) and not args.no_party:
        from party_sync import PartySync
        receiver = args.v2 and game.apply and game.anim and args.play_as == "roxas"
        if receiver or args.play_as != "roxas":
            party = game.party = PartySync(game, link, sender=args.play_as != "roxas")
    spells = None  # (v2) the other player's spells shown on their stand-in here; ours sent to them (spells.py)
    if args.v2 and isinstance(game, KH2Game):   # (--send-only, the echo test's host: sends only, no stand-in)
        from spells import SpellSync
        spells = SpellSync(game, link)
    # Its own stop file per game (same-PC co-op: one shared file made one launcher's Stop end both players' co-op)
    stop_file = os.path.join(HERE, f"stop_{args.pid}.flag" if args.pid else "stop.flag")
    while not args.seconds or time.time() - start < args.seconds:
        tick = time.time()
        if os.path.exists(stop_file):  # clean stop from another program: patches get removed on the way out
            print("stop.flag found, stopping")
            break
        mine = game.local_state()
        if mine:
            room, pos, rot, anim = mine
            travel.mine(room, now_ms())
            link.send_state(room, pos, rot, anim)
            react = game.local_react() if hasattr(game, "local_react") else ""
            if revive:
                revive.tick(mine)
            if party:
                party.tick()
            if spells:
                spells.tick(room)
            if tick - last_gear >= 0.25 and hasattr(game, "local_keyblade"):
                hp = game.local_hp()
                if revive and revive.down:   # (knocked out: 0 HP, as the HUD shows it; the real HP is 1)
                    hp = (0,) + tuple(hp[1:])
                link.send_gear(game.local_keyblade(), *hp, react=react,
                               form_key=game.local_form_key() if hasattr(game, "local_form_key") else 0,
                               downed=bool(revive and revive.down), revives=revive.revives if revive else 0,
                               heal=revive.heal_out if revive else (0, 0, 0))
                last_gear = tick
            if tick - last_foes >= 0.1:  # enemy HP 10 times a second is plenty
                foes = game.enemies(room)
                link.send_enemies(room, foes)
                last_foes = tick
            if foe_sync and args.role == "host" and tick - last_states >= 1 / 30:  # the host runs the enemies
                link.send_foes(room, game.foe_states())
                last_states = tick
        if record and mine:
            record.write(f"{now_ms()},{room},{pos[0]:.3f},{pos[1]:.3f},{pos[2]:.3f},{rot:.4f},{anim},{encode(foes)}\n")

        travel.poll_keys()
        if sync and travel.keys:
            sync.poll_keys()   # F7: the next purchase goes to the other player
        recv = now_ms()
        for _, sender_ms, r_room, r_pos, r_rot, r_anim in link.poll():
            received += 1
            smoother.add(sender_ms, r_room, r_pos, r_rot, r_anim, recv)
            travel.theirs(r_room, sender_ms, smoother.offset())
        if notices:
            try:
                notices.tick(room if mine else None, link, revive)
            except OSError:
                pass  # loading, or the game closed
        if options:
            link.sync_in[:] = [msg for msg in link.sync_in if not options.receive(msg)]
            try:
                options.tick()
            except OSError:
                pass
        if sync:
            for msg in link.sync_in:
                sync.receive(msg)
            link.sync_in.clear()
            try:
                sync.tick(game.mem.read_u16(game.a["room_id"]))
            except OSError:
                pass  # loading
        state = smoother.sample(recv)
        if state:
            last_state_at = tick
        if state and show:
            game.follow = travel.follow
            game.apply_remote(*state)
        elif args.v2 and isinstance(game, KH2Game) and show and tick - last_state_at > 2:
            # Nothing from the other player for a while (not connected yet, or they quit): keep the spawned stand-in
            # hidden so it doesn't wander visibly on its own. (Not on short gaps: a room load pauses their packets,
            # and standing by then sank him and broke the sync.)
            try:
                partner = game._partner()
            except OSError:
                partner = 0
            if game.anim and partner:
                try:
                    game._hide_partner(partner, True)
                except OSError:
                    pass
            if game.mailbox:
                try:
                    # Write a standby mailbox entry (active=1, room=0xFFFF) so the Lua's
                    # different-room branch fires every frame and applies the hide directly.
                    game.mailbox.write_standby(partner)
                except OSError:
                    pass
        if link.gear and show and hasattr(game, "partner_keyblade"):
            game.partner_keyblade(link.gear)
            game.partner_form_key = link.form_key
        if link.hp and show and isinstance(game, KH2Game):
            game.partner_hp = link.hp
            game.partner_react = link.react
        if link.enemies and show:
            game.apply_enemies(*link.enemies)  # their damage and kills count here too
            link.enemies = None
        if foe_sync and args.role == "join" and show:  # the joiner's enemies follow the host's
            game.drive_foes(link.foes)

        if tick - last_print >= 1:
            if state:
                status = f"other player at ({state[1][0]:.1f}, {state[1][1]:.1f}, {state[1][2]:.1f}), animation {state[3]}"
            else:
                status = "no data from other player yet"
            dropped = f", {link.dropped} dropped by simulator" if link.dropped else ""
            if sync:
                dropped += f", shared changes sent {sync.sent} / applied {sync.applied}"
            if spells and (spells.sent or spells.shown or spells.skipped):
                dropped += ", " + spells.status()
            print(f"[{received} updates received{dropped}] {status}")
            last_print = tick
        time.sleep(max(0, interval - (time.time() - tick)))


if __name__ == "__main__":
    main()
