"""Version 2: the other player's Drive forms. While they are in a form, a character of that form (make_v2_mod FORMS:
the form's model and move set under a debug entry) stands in for the partner: its files are loaded (the keyblade
loader, anim_hook CODE5: the spawner doesn't load files, and building a character whose files aren't loaded
crashed), its spawn list m_f<form> is spawned (anim_hook CODE13, the map script's Spawn function), and it is driven
like an enemy puppet (anim_hook FORM_SLOT: their position, facing and the form's own animation numbers) while
patch 2 hides the partner and his keyblade (PARTNER_HIDE). When the form ends, it is parked out of sight and the
partner shows again. Everything starts over in each room (its characters and files go with it).
"""
import struct
import time

from anim_hook import (ARENA, CONTROLLER_OFFSET, FADE, FORM_SLOT, FORM_WEAPON_SLOTS, PARTNER_HIDE, available_indices,
                       map_index)
from file_cache import records
from make_v2_mod import FORMS, form_list

ENTRY = 0x914
PARK = (0.0, -100000.0, 0.0)   # far below the room: where an unused form character waits (KH2: -y is up)
SCAN_EVERY = 0.5
# Form characters (and their keyblades) stay in their room once spawned, parked out of sight: a third one, with six
# keyblades in the room, ran the room's object memory out (crash in the allocator, exe+0x152440, user-tested
# 2026-10-21). Deleting a parked one (fade 0 and +0x9B8 bit 4) froze the game. So two per room.
MAX_FORMS_PER_ROOM = 2
MAX_FORMS_WITH_COPIES = 1  # (Donald's and Goofy's copies take room too: party_sync; with them, a Valor and
                           # Wisdom kept ready went with a crash, user-tested 2026-10-22)
# Each form's keyblades: the motion sets its hands play (W_EX010_<x>.mset, by the game's own drive files), slot 0
# the right hand. Anti Form holds none. The keyblade itself is his (main.py _weapon_id), as the game gives a form
# the player's equipped one.
FORM_KEYS = {1: ("BTLF_R", "BTLF_L"), 2: ("MAGF",), 3: ("KH1F",), 4: ("TRIF_R", "TRIF_L"), 5: ("ULTF_R", "ULTF_L"),
             6: ()}
HIDDEN_BITS = 0x180  # a weapon's +0x124: not drawn (anim_hook CODE4 hides an old one this way)
OFFHAND_JOINT = 86     # the left hand (Sora's skeleton): a Valor Form's second keyblade, user's own, 2026-10-21
OFFHAND_DEFAULT = 1909  # W_EX010_F0: the off-hand keyblade a Drive form gets when none is equipped to it
MOTION_NAMES, WEAPON_CHARACTER, WEAPON_ORDER = 0x2AE5A40, 1, 0x8FD   # the game's weapon motion set names (exe+0x3EF910), Sora's number
LIMIT_GROUP, KEPT = 0x1388, 10000
# Where characters are made (exe-relative): anim_hook ARENA, and past it when that's full (Wisdom: exe+0x2641C50)
SEARCH = (ARENA[0], ARENA[1] + 0x200000)


class FormStandIn:
    def __init__(self, game):
        self.game = game          # main.KH2Game: mem, anim (AnimDriver), its weapon loading state
        self.room = None
        self.chars = {}           # form -> its character object in this room
        self.spawned = set()      # forms whose list was spawned in this room
        self.active = 0           # the form being shown (0: the partner shows)
        self.playing = None
        self._scan_at = 0.0
        self.to_free = []         # the last room's file groups still to free
        self.groups = set()       # file groups this room's form files went to
        self.loaded_here = set()  # forms whose files were loaded in this room
        self._loading = None
        self.recent = []          # their forms, most recently used first (kept across rooms)
        self.form_group = {}      # form -> the file group its files went to (this room)
        self.keys = {}            # form -> its keyblades built so far (this room)
        self._key_asked = None    # (form, slot) a keyblade build waits for
        self._key_moves = {}      # keyblade -> its motion set's animation indices

    @property
    def mem(self):
        return self.game.mem

    def _log(self, text):
        if self.game.anim:
            self.game.anim.log(f"form: {text}")

    def _loaded(self, form):
        _, _, model, motion = FORMS[form]
        want = {f"obj/{model}.mdlx".lower(), f"obj/{motion}.mset".lower()}
        return want <= {path.lower() for _, path, raw in records(self.mem) if raw[1] == 3}

    def _safe(self):
        """True while no Drive form or limit has files loaded (groups 0x1388 up to the kept ones, 10000 and up: a
        Drive puts its form's in 0x1388-0x138A). Files joining a lower group move those, under the form playing
        them (crash at exe+0x3C859E, user-tested 2026-10-21); a form or limit starting later goes after ours."""
        # (the party's limit files are there too, nearly always: moving those is harmless while no limit runs, as
        # for his keyblade's group, main.py _weapon_group_for_room; a form's are character files, obj/)
        # Only those that weren't there when this room was first asked about count: a world's guest can keep his
        # limit's model there all along (Tron's obj/P_TR010.mdlx in Space Paranoids: the copies' weapons never
        # loaded, user-tested 2026-10-23). In a Drive form then, none count as there before.
        found = {path.lower() for _, path, raw in records(self.mem)
                 if LIMIT_GROUP <= struct.unpack_from("<I", raw, 0x48)[0] < KEPT and path.lower().startswith("obj/")}
        if getattr(self, "_baseline_room", None) != self.room:
            if not self.game._cache_settled():   # (the room's own files first)
                return False
            in_form = getattr(self.game, "_in_form", None)
            self._baseline_room, self._baseline = self.room, set() if in_form and in_form() else found
        return not (found - self._baseline)

    def _max_forms(self):
        party = getattr(self.game, "party", None)
        return MAX_FORMS_WITH_COPIES if party and party.copies else MAX_FORMS_PER_ROOM

    def _find(self, form):
        """Its character in this room (the newest with its entry and a motion set), or 0."""
        entry = FORMS[form][1]
        blob = self.mem.read(self.mem.base + SEARCH[0], SEARCH[1] - SEARCH[0])
        _, _, _, motion = FORMS[form]
        want = next((struct.unpack_from("<Q", raw, 0x58)[0] for _, path, raw in records(self.mem)
                     if path.lower() == f"obj/{motion}.mset".lower() and raw[1] == 3), 0)
        # (its move set is its own file's: a deleted character's memory keeps the entry id, and reading through
        # its stale pointers failed on every update, user-tested 2026-10-21)
        found = [self.mem.base + SEARCH[0] + o for o in range(0, len(blob) - ENTRY - 2, 0x10)
                 if struct.unpack_from("<H", blob, o + ENTRY)[0] == entry
                 and struct.unpack_from("<Q", blob, o + CONTROLLER_OFFSET)[0] == want]
        return found[-1] if found and want else 0

    def _alive(self, obj, form):
        try:
            return struct.unpack("<H", self.mem.read(obj + ENTRY, 2))[0] == FORMS[form][1]
        except OSError:
            return False

    def _keyblade_ready(self):
        """His keyblade is built in this room (or won't be: a room this player entered in a form gets none). Form
        files asked for first went into his keyblade's group with it, and its constructor then found its files
        missing (crash exe+0x39CC89 from exe+0x3EF7F1, user-tested 2026-10-21)."""
        game = self.game
        if getattr(game, "_room_in_form", False):
            return True
        holder = getattr(game, "_weapon_holder", None)  # ((partner, room) once asked for in this room; None after a
        return bool(holder and holder[1] == getattr(game, "_roxas_room", None)  # room change, when _weapon is stale)
                    and getattr(game, "_weapon", 0) and not game._weapon_loading)

    def busy(self):
        """True while the last room's form files are still being freed (his keyblade waits: main.py)."""
        hook = self.game.anim.hook if self.game.anim else None
        return bool(self.to_free) or bool(hook and hook.free_pending())

    def _get(self, form):
        """Its character, once loaded and spawned (asks for each step in turn); 0 until then."""
        obj = self.chars.get(form)
        if obj and self._alive(obj, form):
            return obj
        hook, game = self.game.anim.hook, self.game
        if getattr(self, "_restore_group", None) is not None and not hook.load_pending():
            hook.set_weapon_group(self._restore_group)  # (CODE5 has queued ours: his keyblade's group again)
            self._restore_group = None
        if self.to_free or hook.free_pending():
            return 0  # (the last room's files go first)
        if getattr(self, "blocked_room", None) == self.room:
            return 0  # (an earlier run's files are here: see _adopt_leftovers)
        if form not in self.spawned and len(self.spawned) >= self._max_forms():
            if getattr(self, "_full_logged", None) != (self.room, form):
                self._full_logged = (self.room, form)
                self._log(f"form {form}: this room has {self._max_forms()} form characters already; the partner "
                          "stands in until the next room")
            return 0
        if form not in self.spawned:
            if not (self._loaded(form) and form in self.loaded_here):
                # (one request at a time with his keyblade's; just its own files, anim_hook FILES_ONLY: the
                # keyblade loader's other step overflowed the stack in Limit Form)
                # (and not until his keyblade is built: both loaders use anim_hook WEAPON_GROUP, and the keyblade
                # constructor looked for its files in ours: crash exe+0x39CC89 from exe+0x3EF7F1, user-tested)
                waits = [n for n, v in (("keyblade loading", game._weapon_loading), ("load pending", hook.load_pending()),
                                        ("build pending", hook.create_pending()),
                                        ("cache busy", not game._cache_settled()), ("unsafe", not self._safe()),
                                        ("keyblade not built", not self._keyblade_ready())) if v]
                if waits:
                    if getattr(self, "_waits", None) != (form, waits):
                        self._waits = (form, waits)
                        self._log(f"form {form} waits: {', '.join(waits)}")
                    return 0
                if getattr(self, "_asked", None) != (self.room, form):
                    self._asked = (self.room, form)
                    # A group after every group in use now: the cache keeps files in group order, and joining a
                    # group in the middle moves the ones after it (his keyblade's group crashed the game while
                    # this player was in Valor Form: the form's own files, after it, moved under them).
                    groups = game._file_groups()
                    used = [g for g in groups.values() if g < game.LIMIT_GROUP]
                    if not used:   # (none in use at this moment, e.g. mid-load: ask again later)
                        self._asked = None
                        return 0
                    group = max(used) + 1
                    if group >= game.LIMIT_GROUP:
                        return 0
                    self._restore_group = hook.weapon_group()
                    names = [f"obj/W_EX010_{k}.mset" for k in FORM_KEYS[form]]
                    if len(FORM_KEYS[form]) > 1:  # (two keyblades: the off-hand one's files too, its own model)
                        model = self._offhand_model(form)
                        if model:
                            names += [f"obj/{model}.mdlx", f"obj/{model}.a.us"]
                    # (not files this room has loaded already, for another form: asking again in a new group moved
                    # the copy another form's keyblade was playing, crash exe+0x3C859E, user-tested 2026-10-21)
                    names = [n for n in names if not self._group_of(n)]
                    hook.load_weapon_files(FORMS[form][1], group=group, files_only=True, names=names)
                    self._loading_names = list(names)
                    self.form_group[form] = group
                    self.groups.add(group)
                    self._loading = form
                    self._log(f"loading form {form}'s files (entry {FORMS[form][1]}, and {' '.join(names)}) "
                              f"into group {group:#x}; "
                              f"groups in use: {' '.join(f'{g:#x}' for g in sorted(set(used)))}")
                return 0
            # (nor while his keyblade loads or is built: its files may join a group before ours)
            if (game._weapon_loading or hook.load_pending() or hook.create_pending() or not game._cache_settled()
                    or not self._keyblade_ready()):
                return 0
            hook.spawn_group(form_list(form))
            self.spawned.add(form)
            self._log(f"spawned {form_list(form)}")
            self._scan_at = 0.0
        if time.time() - self._scan_at < SCAN_EVERY:
            return 0
        self._scan_at = time.time()
        obj = self._find(form)
        if obj:
            self.chars[form] = obj
            self._log(f"form {form} character {obj:#x}")
        return obj

    def check_room(self, room):
        """A new room: its characters are new, and the last room's form files go. Called first thing for every update
        (main.py _apply_remote), before his keyblade is asked for."""
        if room == self.room:
            return
        # (kept past a room change, they sat after his keyblade's group, whose files then moved them under the form
        # character: crash, user-tested 2026-10-21; main.py _real_weapon waits for this)
        first = self.room is None
        self.to_free = [] if first else sorted(self.groups)
        self.room, self.chars, self.spawned, self.active, self.playing = room, {}, set(), 0, None
        self.groups, self.loaded_here, self._loading = set(), set(), None
        self.form_group, self.keys, self._key_asked = {}, {}, None
        if first:  # (co-op just started: an earlier run may have left form files in this room)
            self._adopt_leftovers(room)

    def _adopt_leftovers(self, room):
        """Form files an earlier run of co-op loaded in this room (restarted without a door): their groups become
        ours, freed at the next room change, and no form is shown in this room (asking for them again moved them,
        and building a keyblade from the moved files crashed, user-tested 2026-10-21)."""
        ours = ({f"obj/{model}.mdlx".lower() for _, _, model, _ in FORMS.values()}
                | {f"obj/{motion}.mset".lower() for _, _, _, motion in FORMS.values()})
        left = {struct.unpack_from("<I", raw, 0x48)[0] for _, path, raw in records(self.mem)
                if path.lower() in ours and struct.unpack_from("<I", raw, 0x48)[0] < LIMIT_GROUP}
        if left:
            self.groups |= left
            self.blocked_room = room
            self._log(f"form files from an earlier run in groups {' '.join(f'{g:#x}' for g in sorted(left))}: "
                      "no forms in this room, freed at the next door")

    def update(self, room, same_room, form, index, pos, yaw):
        """Called with every update from the other player (main.py _apply_remote): form (0: none), the form's own
        animation index, their position and facing. True while a form character stands in for the partner."""
        hook = self.game.anim.hook if self.game.anim else None
        if not hook:
            return False
        self.check_room(room)
        if self.to_free and not hook.free_pending():
            group = self.to_free.pop(0)
            hook.free_group(group)
            self._log(f"freeing the last room's form files (group {group:#x})")
        # (all of it, the keyblade files too: built before those were in, its keyblades got the wrong motion set or
        # none, and the game crashed drawing them, exe+0x1C3B08, user-tested 2026-10-21)
        if (self._loading and not hook.load_pending() and self._loaded(self._loading)
                and all(self._group_of(n) for n in getattr(self, "_loading_names", []))):
            self.loaded_here.add(self._loading)
            self._loading = None
        # Their most recent forms (as many as a room holds) are made ready in each room while it's safe: loading one
        # while this player is in a form isn't (main.py notes; _safe), so when both drive at once, theirs is there.
        if form in FORMS:
            self.recent = [form] + [f for f in self.recent if f != form][:self._max_forms() - 1]
        if same_room and (form not in FORMS or form in self.chars):
            for ready in self.recent:
                if ready not in self.spawned and ready != form:
                    self._get(ready)  # (loaded and spawned now, one step at a time)
                    if ready in self.chars and ready != self.active:
                        self._park(self.chars[ready])
                    break
        obj = self._get(form) if form in FORMS and same_room else 0
        if obj:
            # Only moves its set has (as for the partner, anim_hook available_indices): starting one it lacks
            # leaves its controller without a motion (+0x18), and the game read through it (exe+0x3C68A7).
            if getattr(self, "_moves_of", None) != obj:
                self._moves_of, self._moves = obj, available_indices(self.mem, obj)
                self._log(f"form {form} character has {len(self._moves)} animation indices")
            if index not in self._moves:
                index = map_index(index, self._moves)
                index = index if index is not None else (0 if 0 in self._moves else min(self._moves))
            if index != self.playing:
                self._log(f"form {form} plays {index}")
            restart = self.active != form or index != self.playing
            # (placed where the partner is, every frame, by patch 2: anim_hook CODE14; the first time from here)
            hook.puppet(FORM_SLOT, obj, index, pos if self.active != form else None, yaw, restart)
            self.playing = index
            if self.active != form:
                self._park_others(form)
                self.mem.write(obj + FADE, struct.pack("<f", 1.0))  # (seen again: parking faded it out)
                self.mem.write(hook.cave + PARTNER_HIDE, struct.pack("<I", 1))
                self._log(f"showing form {form}")
            self.active = form
            self._keyblades(form, obj, index, restart)
            return True
        if self.active:
            self.stop()
        return False

    def _keyblades(self, form, obj, index, restart):
        """Its keyblades: built one at a time once it stands in (anim_hook CODE4 for a form, after his own keyblade
        is built: the constructor uses his keyblade's files), then playing its animation (puppet slots)."""
        hook, game = self.game.anim.hook, self.game
        keys = self.keys.setdefault(form, [])
        if self._key_asked:
            built = hook.form_weapon()
            if built:
                asked_form, slot = self._key_asked
                self._key_asked = None
                if getattr(self, "_restore_key_group", None) is not None:
                    hook.set_weapon_group(self._restore_key_group)
                    self._restore_key_group = None
                if getattr(self, "_restore_name", None):
                    self.mem.write(*self._restore_name)
                    self._restore_name = None
                if built > 0 and slot > 0:
                    # (the constructor leaves a second slot unattached unless this player's form has one: no
                    # holder, at the room's origin; attach it to the character's left hand, as a form's is)
                    self.mem.write(built + 0x6A0, self.mem.read(obj + 4, 4) + struct.pack("<I", OFFHAND_JOINT))
                if built > 0 and asked_form == form:
                    keys.append(built)
                    self._log(f"form {form} keyblade {slot} {built:#x}")
                elif built < 0:
                    self._log(f"form {form} keyblade {slot}: not built")
                    keys.append(0)
        elif (len(keys) < len(FORM_KEYS[form]) and game._weapon and not game._weapon_loading
              and not hook.load_pending() and not hook.create_pending() and form in self.form_group):
            slot = len(keys)
            if slot == 0:  # his keyblade, from his keyblade's files (its group: WEAPON_GROUP as it is)
                want = getattr(game, "_weapon_id", None) or 103
                name = game._entry_name(game._sora_weapon(), want) or "W_EX010"
            else:  # the off-hand one: the form's own (never the same), loaded with the form's files
                want, name = self._offhand(form)
                if name and not self._group_of(f"obj/{name}.mdlx"):
                    # (not loaded: the form was made ready with another one. Its files now if that's safe, or the
                    # default one if that's here, or none: building from missing files crashed the game)
                    if self._safe() and game._cache_settled():
                        group = max(g for g in game._file_groups().values() if g < LIMIT_GROUP) + 1
                        hook.load_weapon_files(want, group=group, files_only=True)
                        self.groups.add(group)
                        self._log(f"loading off-hand keyblade {want}'s files ({name}) into group {group:#x}")
                        return
                    want, name = OFFHAND_DEFAULT, self._model_of(OFFHAND_DEFAULT)
                    if not (name and self._group_of(f"obj/{name}.mdlx")):
                        name = None
                if not name:
                    keys.append(0)
                    return
                self._restore_key_group = hook.weapon_group()
                key_group = self._group_of(f"obj/{name}.mdlx") or self.form_group[form]  # (maybe another form's)
                hook.set_weapon_group(key_group)
                # (the constructor also loads its holder's motion set for that hand by character 1's entry in the
                # game's table, exe+0x2AE5A40 -> 0x20-byte names by character and slot: "obj/<name>.mset". Not in
                # a form here, that file wasn't loaded: crash. The form's own, loaded with its files, until built.)
                table = struct.unpack("<Q", self.mem.read(self.mem.base + MOTION_NAMES, 8))[0]
                at = table + (WEAPON_CHARACTER * 2 + slot) * 0x20
                self._restore_name = (at, self.mem.read(at, 0x20))
                self.mem.write(at, f"W_EX010_{FORM_KEYS[form][slot]}".encode("latin-1").ljust(0x20, b"\0"))
            # (other copies out of the constructor's sight, as for his keyblade, but the files it's built from are
            # the form's for the off-hand one: hiding those too left it nothing to find, crash exe+0x39CC89)
            mine = (self._group_of(f"obj/{name}.mdlx") or self.form_group[form]) if slot                 else getattr(game, "_weapon_group", None)
            hide = [r for r, path, raw in records(self.mem)
                    if struct.unpack_from("<I", raw, 0x48)[0] < KEPT and struct.unpack_from("<I", raw, 0x48)[0] != mine
                    and (struct.unpack_from("<I", raw, 0x48)[0] == WEAPON_ORDER
                         or path.lower().startswith(f"obj/{name.lower()}."))]
            motion = f"obj/W_EX010_{FORM_KEYS[form][slot]}.mset"
            hook.create_form_weapon(obj, want, slot, motion, self._group_of(motion) or self.form_group[form],
                                    hide=hide)
            self._key_asked = (form, slot)
        for slot, key in zip(FORM_WEAPON_SLOTS, keys):
            if key:
                # (only moves its motion set has, as for the character: a missing one leaves it without a motion)
                moves = self._key_moves.get(key)
                if moves is None:
                    moves = self._key_moves[key] = available_indices(self.mem, key)
                    self._log(f"keyblade {key:#x} has {len(moves)} animation indices")
                play = index if index in moves else (0 if 0 in moves else None)
                if play is not None:
                    hook.puppet(slot, key, play, None, 0.0, restart)
                self._show(key, True)

    def _show(self, key, shown):
        # (shown: all its hidden bits off, as patch 2 keeps his keyblade's: some animations set 0x600)
        try:
            flags = struct.unpack("<I", self.mem.read(key + 0x124, 4))[0]
            self.mem.write(key + 0x124, struct.pack("<I", 0 if shown else flags | HIDDEN_BITS))
        except OSError:
            pass

    def _group_of(self, path):
        """The group (one of this room's form groups) a loaded file is in, or 0."""
        return next((struct.unpack_from("<I", raw, 0x48)[0] for _, p, raw in records(self.mem)
                     if p.lower() == path.lower() and raw[1] == 3
                     and struct.unpack_from("<I", raw, 0x48)[0] in self.groups), 0)

    def _offhand(self, form):
        """(entry id, model name) of the off-hand keyblade: theirs (main.py partner_form_key, sent while they're
        in a form) or else OFFHAND_DEFAULT."""
        want = getattr(self.game, "partner_form_key", 0) or OFFHAND_DEFAULT
        return want, self._model_of(want)

    def _offhand_model(self, form):
        return self._offhand(form)[1]

    def _model_of(self, entry_id):
        cache = self.__dict__.setdefault("_models", {})
        if entry_id not in cache:
            game = self.game
            cache[entry_id] = game._entry_name(game._sora_weapon(), entry_id, span_records=3000)
        return cache[entry_id]

    def _park_others(self, keep):
        for form, obj in self.chars.items():
            if form != keep and self._alive(obj, form):
                self._park(obj)
                self._park_keys(form)

    def _park_keys(self, form):
        hook = self.game.anim.hook
        for slot, key in zip(FORM_WEAPON_SLOTS, self.keys.get(form, [])):
            hook.puppet(slot, 0, 0, None, 0.0, False)
            if key:
                self._show(key, False)

    def _park(self, obj):
        try:
            self.mem.write(obj + 0x670, struct.pack("<3f", *PARK))
            self.mem.write(obj + FADE, struct.pack("<f", 0.0))
        except OSError:
            pass

    def stop(self):
        """The partner shows again; the form character (if any) waits out of sight."""
        hook = self.game.anim.hook if self.game.anim else None
        if hook:
            hook.puppet(FORM_SLOT, 0, 0, (0, 0, 0), 0, False)
            try:
                self.mem.write(hook.cave + PARTNER_HIDE, struct.pack("<I", 0))
                partner = self.game._partner()
                if partner:
                    self.mem.write(partner + FADE, struct.pack("<f", 1.0))
                    flags = struct.unpack("<I", self.mem.read(partner + 0x124, 4))[0]
                    self.mem.write(partner + 0x124, struct.pack("<I", flags & ~0x180))  # (patch 2 set them)
            except OSError:
                pass
        obj = self.chars.get(self.active)
        if obj and self._alive(obj, self.active):
            self._park(obj)
            self._park_keys(self.active)
        if self.active:
            self._log(f"form {self.active} ended")
        self.active, self.playing = 0, None
