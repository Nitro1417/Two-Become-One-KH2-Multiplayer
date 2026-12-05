"""Version 2 mod: our own Roxas character in every room (instead of borrowing Donald's slot, as version 1 does).

Builds the OpenKH mod kh2coop/v2-roxas:
  - object entry 240 (the debug NPC N_ZZ010, which no room places) becomes Roxas: Roxas Complete's model under
    N_ZZ010.mdlx, Sora's move set without its triggers under N_ZZ010.mset (Roxas Complete uses Sora's skeleton);
  - every room gets a spawn list of its own, m_cp, holding Roxas, and every program of the room's map script
    gets `Spawn "m_cp"`, so exactly one Roxas spawns in each room whatever the story progress.

    python make_v2_mod.py <OpenKH folder> [Roxas Complete mod folder] [--sora]

--sora: build kh2coop/v2-sora instead (the other player shown as Sora, for the player who plays Roxas)

Findings behind it (README, "Version 2"): an object entry for a character without a .a.us file needs NoApdx, or
the room never finishes loading; new object entry numbers don't work, existing ones do.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

import struct

from trim_mset import strip_triggers
from spawn_test import MODEL, OBJECT_ID, bar_entries, objentry, read_spawns, roxas_entity, to_yaml

# His object type: BTLNPC, the type of the allies who fight beside Sora (Minnie N_DC010_BTL, Hercules P_HE000_BTL),
# so his keyblade's hits count (a town person's, RTN, didn't). Its death crash was the game clearing his weapon's
# slot past the end of his object (anim_hook SLOT_CLEAR_SITES). KH2COOP_KIND=RTN builds the old town person.
# KH2COOP_NEO_STATUS sets the entry's stats id (Minnie's 5017 made no difference: no stats slot either way).
KIND = os.environ.get("KH2COOP_KIND", "BTLNPC")
NEO_STATUS = int(os.environ.get("KH2COOP_NEO_STATUS", "0"))
# His character number (byte 7): weapon code looks up its holder's character data by it (0 crashed). 1 is Sora's;
# KH2COOP_CHARACTER=14 (playable Roxas's) tests whether a battle NPC claiming Sora's number breaks Sora's data.
CHARACTER = int(os.environ.get("KH2COOP_CHARACTER", "1"))
# His keyblade is a real weapon the game builds for him at run time, the other player's (main.py, anim_hook.py), so
# the mod needs nothing for it. (Debug entries 259 and 260 held stand-in keyblades until 2026-10-15.)
LIST = "m_cp"                       # his spawn list in every room (4 characters, like the game's m_XX names)
# The other player's Drive forms: one character each, spawned at run time (main.py: anim_hook CODE13 runs the map
# script's Spawn function on list m_f<form>) while the other player is in that form. Each borrows a debug entry no
# room places (259-263, 1429: type 2 like 240) and debug file names (the game never loads new names): the form's
# model as <model>.mdlx, its move set without triggers (as his: stripped_moves) as <motion>.mset. Form numbers are
# the save's (main.py DRIVE_FORM): 1 Valor, 2 Wisdom, 3 Limit, 4 Master, 5 Final, 6 Anti.
FORMS = {  # form: (Sora's file suffix, object entry, model name, motion name)
    1: ("BTLF", 259, "H_ZZ010", "H_ZZ010"),
    2: ("MAGF", 260, "H_ZZ020", "F_ZZ000"),
    3: ("KH1F", 261, "H_ZZ030", "TSURU_N_ZZ020"),
    4: ("TRIF", 262, "H_ZZ040", "H_ZZ040"),
    5: ("ULTF", 263, "H_ZZ050", "H_ZZ050"),
    6: ("HTLF", 1429, "H_ZZ020_TR", "PO06_F_ZZ000"),
}


# Shared party (party_sync.py): the Roxas player's game shows the Sora player's party members (Donald, Goofy, a world's
# guest such as Jack or Auron, in any costume), as characters without AI that copy them (his own members stay in his
# party, parked out of sight: Drives and the HUD need them). Two copy entries, borrowed from entries no room places
# (unused debug leftovers): before spawning one, party_sync rewrites it in the game's entry table into a clone of the
# member it copies (model, move set, character number), whose files his own member has loaded (the game shares a
# loaded file; files of their own ran a room with enemies out of memory, user-tested 2026-10-22). One per-room spawn
# list each, m_ca and m_cb, spawned at run time. (Fixed copies per costume until 2026-10-22: a guest in the party,
# Jack in Halloween Town, left Goofy's model unloaded and his copy crashed the game.) Only in v2-sora.
COPY_ENTRIES = {"a": (1501, "P_EX020", "P_EX020.mset", 2), "b": (2423, "P_EX030", "P_EX030.mset", 3)}  # (until cloned)
COPY_SERIAL = 7   # their spawn lists' serials and ids: after his (+0) and the forms' lists (+1..+6)
# No copies where the party isn't Sora's usual (100 Acre Wood, Destiny Islands, Atlantica).
COPY_SKIP_WORLDS = {"po", "di", "lm"}


def copy_list(slot):
    return f"m_c{slot}"


def party_copies(data):
    """The copy entries (COPY_ENTRIES), as objentry YAML."""
    entries = ""
    for entry, model, motion, number in COPY_ENTRIES.values():
        entries += objentry(model, motion, KIND, object_id=entry, character=number, neo_status=NEO_STATUS, apdx=True)
    print(f"Shared party: copy entries {', '.join(str(e[0]) for e in COPY_ENTRIES.values())}")
    return entries


def form_list(form):
    return f"m_f{form}"
SKIP_WORLDS = {"wm", "zz", "es"}    # world map, debug world, unused End of Sea


def decompile(tool, blob, tmp):
    src, txt = os.path.join(tmp, "in.bin"), os.path.join(tmp, "in.txt")
    open(src, "wb").write(blob)
    subprocess.run([tool, "decompile", src, "-o", txt], check=True, capture_output=True)
    return open(txt).read()


def compile_(tool, text, tmp):
    txt, out = os.path.join(tmp, "out.txt"), os.path.join(tmp, "out.bin")
    open(txt, "w").write(text)
    subprocess.run([tool, "compile", txt, "-o", out], check=True, capture_output=True)
    return open(out, "rb").read()


def add_spawn(text):
    """Every program gets `Spawn "m_cp"` after its last Spawn line (or at its end if it has none)."""
    programs, cur = [], []
    for line in text.splitlines():
        if line.startswith("Program ") and cur:
            programs.append(cur)
            cur = []
        cur.append(line)
    if cur:
        programs.append(cur)
    out = []
    for p in programs:
        if not p[0].startswith("Program "):
            out += p
            continue
        spawns = [i for i, line in enumerate(p) if line.startswith("Spawn ")]
        at = spawns[-1] + 1 if spawns else len(p)
        out += p[:at] + [f'Spawn "{LIST}"'] + p[at:]
    return "\n".join(out) + "\n"


def roxas_spawn(ard_entries, object_id=OBJECT_ID, extra=0):
    """His spawn list: one spawn point, beside the room's first entrance, with an Id and serial the room doesn't
    use (extra: one more per further list, the forms', so each has its own)."""
    lists = [read_spawns(b) for t, n, b in ard_entries if t == 0xC]
    lists = [x for x in lists if x]
    where = next((e for sp in (read_spawns(next((b for t, n, b in ard_entries if n == "m_00"), b"")) or [])
                  for e in sp["Entities"]), None)
    serial = max((e["Serial"] for x in lists for sp in x for e in sp["Entities"]), default=0) + 1 + extra
    spawn_id = max((sp["Id"] for x in lists for sp in x), default=0) + 1 + extra
    entity = roxas_entity(where, object_id=object_id)
    entity["Serial"] = serial
    # Only him: his keyblade is a real weapon the game builds for him (anim_hook CODE4), like Sora's equipped one.
    return [{"Type": 1, "Flag": 0, "Id": spawn_id, "Teleport": {"Place": 0, "Door": 0, "World": 0, "Unknown": 0},
             "Unk20": 0, "Unk24": 0, "Entities": [entity], "EventActivators": [], "WalkPath": [],
             "ReturnParameters": [], "Signals": []}]


def voice_shouts(motion, clips_for):
    """Like strip_triggers (every trigger out), except Sora's shouts: frame trigger 14 (param: a voice table
    situation, which only works for party members) becomes frame trigger 13 (params: clip, 0), "play this clip of
    my own voice bank", as guest fighters' moves do (Hercules N_HE010_BTL, the Roxas boss B_EX390), with a clip
    from clips_for(situation) (None: dropped). The block keeps its size (zero padded)."""
    if motion[:4] != b"BAR\x01":
        return motion
    out = bytearray(motion)
    for j in range(struct.unpack_from("<i", motion, 4)[0]):
        t, _, _, off, size = struct.unpack_from("<HH4sII", motion, 16 + 16 * j)
        if t != 0x10 or size < 4:
            continue
        block = motion[off:off + size]
        kept = []
        try:
            pos = struct.unpack_from("<H", block, 2)[0]
            for _ in range(block[1]):
                frame, typ, n = struct.unpack_from("<hBB", block, pos)
                if typ == 14 and n >= 1:
                    clip = clips_for(struct.unpack_from("<h", block, pos + 4)[0])
                    if clip is not None:
                        kept.append(struct.pack("<hBBhh", frame, 13, 2, clip, 0))
                pos += 4 + 2 * n
        except struct.error:
            kept = []
        new = bytes([0, len(kept)]) + struct.pack("<H", 4) + b"".join(kept)
        while len(new) > size and kept:  # (a bigger trigger than the shout it replaces: keep what fits)
            kept.pop()
            new = bytes([0, len(kept)]) + struct.pack("<H", 4) + b"".join(kept)
        out[off:off + size] = new + bytes(size - len(new))
    return bytes(out)


def stripped_moves(data, name="P_EX100.mset", clips_for=None):
    """Sora's move set with every animation trigger removed (hitboxes, invincibility, effects, sounds, shouts).
    They only work on the player: with Sora's own set, Roxas's dodge roll ran collision code his object can't
    handle and crashed the game (exe+0x14FDAA). Same entries and size, so every animation ID stays.
    With clips_for, his shouts stay, as clips of his own voice bank (voice_shouts)."""
    src = bytearray(open(os.path.join(data, "obj", name), "rb").read())
    count = struct.unpack_from("<i", src, 4)[0]
    for i in range(count):
        _, _, name, off, size = struct.unpack_from("<HH4sII", src, 16 + 16 * i)
        if size and name != b"DUMM":
            motion = bytes(src[off:off + size])
            src[off:off + size] = (voice_shouts(motion, clips_for) if clips_for
                                   else strip_triggers(motion, keep=set()))
    # One version per animation: each index has up to 4 variants (entries 4i..4i+3), and the game picks one per
    # character (the one playing: controller +0x30). For the spawned Roxas it picked the fighting stance (variant
    # 0) while the other player stood relaxed, and his keyblade (its own object) could pick another one than he
    # did. So every variant slot of an index gets the same entry, the one Sora plays outside battle: stand 2,
    # walk and run 3 (variant 2 of the walk is the one without a weapon out). Preference: 3, 2, 0, 1.
    for index in range((count + 3) // 4):  # (the last index, the roll 209, has fewer than 4 entries)
        slots = [v for v in range(4) if 4 * index + v < count]
        entries = [src[16 + 16 * (4 * index + v):32 + 16 * (4 * index + v)] for v in slots]
        present = [v for v, e in enumerate(entries) if struct.unpack_from("<I", e, 12)[0] and e[4:8] != b"DUMM"]
        if not present:
            continue
        chosen = entries[next(v for v in (3, 2, 0, 1) if v in present)]
        for v in slots:
            src[16 + 16 * (4 * index + v):32 + 16 * (4 * index + v)] = chosen
    return bytes(src)


# His face on a party gauge: playable Roxas's picture (head, collar and chest) is drawn for the player gauge, 70 x 95
# on screen, which covered the party gauge's HP and MP rings. At half size and a little higher it sits inside the
# ring (tuned by screenshot; Donald's head: -23, -27, 24, 20).
FACE_SCALE = 0.5
FACE_UP = 5


def party_face(data, name="P_EX110.a.us", up=FACE_UP, grow=1.0):
    """Playable Roxas's .a.us with its face made for a party gauge. Its "face" sequence (type 0x19, SEQD) has 3
    sprite groups at +[0x14] (0x14 bytes: on-screen left, top, right, bottom around the gauge's centre, then the
    sprite), one per expression (normal, hurt, low HP); the picture itself (type 0x18) stays."""
    src = bytearray(open(os.path.join(data, "obj", name), "rb").read())
    for i in range(struct.unpack_from("<i", src, 4)[0]):
        kind, _, entry, off, size = struct.unpack_from("<HH4sII", src, 16 + 16 * i)
        if entry == b"face" and kind == 0x19:
            at = off + struct.unpack_from("<I", src, off + 0x14)[0]
            for g in range(struct.unpack_from("<I", src, off + 0x10)[0]):
                l, t, r, b = (round(v * FACE_SCALE) for v in struct.unpack_from("<4i", src, at + 0x14 * g))
                t, b = t - up, b - up
                mid = (l + r) / 2  # (grow: around the bottom middle, so it stays lined up on the gauge)
                l, t, r = round(mid + (l - mid) * grow), round(b + (t - b) * grow), round(mid + (r - mid) * grow)
                struct.pack_into("<4i", src, at + 0x14 * g, l, t, r, b)
    return bytes(src)


def bar_items(blob):
    """[(index, type, name, offset, size)] of a BAR archive."""
    out = []
    for i in range(struct.unpack_from("<i", blob, 4)[0]):
        kind, _, name, off, size = struct.unpack_from("<HH4sII", blob, 16 + 16 * i)
        out.append((i, kind, name, off, size))
    return out


# The partner's own voice: a voice bank reference in his .a.us (entry type 0x22, "ORIGIN" + a path whose last part
# names voice/us/battle/<name>.win32.scd, as Hercules' and the Roxas boss's have), and his shouts as clips of it
# (voice_shouts). A party bank there (tt0_roxas, 330 KB; also as a copy under a new name) closed the game while the
# room loaded, so: a one-character bank, as those characters have (160-200 KB). Roxas: the Final Mix Roxas boss's,
# n_roxas, its clips sorted by the boss's moves (B_EX390.mset): his attacks (50A-59A) 10-12 14-17 20 22 23 29;
# 20A-25A use 1 3 4, which are hurt lines (as attack shouts they played his damaged sound, user-tested); 30A/32A 5 6;
# Sora's shout situations (by the moves that use them in P_EX100.mset): 4 combo hits (A30x, A31x, A33x, A34x),
# 5 combo finishers, 6 ability finishers; 7 is the dodge roll (A180) and a few specials, 36 A150, 8 A120 / A140,
# 1 3 29 30 jumps and turns: those stay silent (7 as a finisher shouted on rolls, user-tested). Roxas's roll clips
# were picked by ear in game (the clip page's numbers don't match the game's). Sora has no one-character bank: his
# is a copy of his party bank (tt0_sora) under its own name (the Roxas player's mod swaps every *_sora bank for
# Roxas's), with the clips his voice table (00battle.bin vtbl, character 1) gives each situation.
# (name of the bank, situation -> clips, the game's bank to copy when no HD folder has one by that name)
PARTNER_VOICE = {
    "roxas": ("n_roxas", {4: [10, 11, 17], 5: [15, 16, 18, 19], 6: [15, 16, 18, 19], 7: [10, 11, 12, 14]}, None),
    "sora": ("n_sora", {4: [9, 10, 11, 12, 13], 5: [14, 15, 16], 6: [17, 18, 19, 20], 7: [12, 9, 22, 21, 11]},
             "tt0_sora"),
}
# The 16 bytes before the path, as in the references that stand alone (Phil N_HE020_BTL, MCP B_TR020): byte 10 is 1
# there and 0 in those next to a wave entry (0x20: B_EX390, N_HE010_BTL); his has no wave entry, and copying the 0
# closed the game while the room loaded.
VOICE_REF = b"ORIGIN\x00e\x00\x00\x01" + bytes(5)


def partner_clips(root, partner):
    """clips_for(situation) for the partner's shouts (PARTNER_VOICE), taken in turn so repeated shouts vary; None
    if he has no voice bank."""
    if not PARTNER_VOICE.get(partner) or not os.path.exists(os.path.join(
            root, "voice", "us", "battle", (PARTNER_VOICE[partner][2] or PARTNER_VOICE[partner][0]) + ".win32.scd")):
        return None
    table = PARTNER_VOICE[partner][1]
    turn = {}

    def clips_for(situation):
        clips = table.get(situation, [])
        if not clips:
            return None
        i = turn.get(situation, 0)
        turn[situation] = i + 1
        return clips[i % len(clips)]
    return clips_for


def add_bar_entry(blob, kind, name, payload, at=None):
    """BAR archive `blob` with one more entry (kind, 4-byte name, payload) in table row `at` (None: last); its data
    goes at the end, the others' moves down by the new table row (16 bytes, so its alignment stays)."""
    count = struct.unpack_from("<i", blob, 4)[0]
    rows = [list(struct.unpack_from("<HH4sII", blob, 16 + 16 * i)) for i in range(count)]
    for row in rows:
        row[3] += 16
    data = bytearray(blob[16 + 16 * count:])
    end = 16 + 16 * (count + 1) + len(data)
    pad = -end % 16
    rows.insert(count if at is None else at, [kind, 0, name, end + pad, len(payload)])
    out = bytearray(blob[:16]) + b"".join(struct.pack("<HH4sII", *row) for row in rows) + data + bytes(pad)
    struct.pack_into("<i", out, 4, count + 1)
    return bytes(out + payload + bytes(-len(payload) % 16))


def roxas_player_voice(root, out):
    """The Roxas player's own voice: Roxas Complete's voices are PS2 .vsb files the PC version doesn't use, so
    every world's Sora battle bank (voice/us/battle/<world>_sora.win32.scd) becomes Roxas's (tt0_roxas), and the
    player's voice table entries (00battle.bin vtbl, character 1) use Roxas's clip numbers (character 14's,
    numbered for tt0_roxas). As version 1 did (make_partner_mod.voices, user-confirmed). Mod assets text."""
    from make_partner_mod import multi_asset, read_vtbl
    bank_dir = os.path.join(root, "voice", "us", "battle")
    rows = read_vtbl(root)
    roxas = "tt0_roxas.win32.scd"
    if not rows or not os.path.isfile(os.path.join(bank_dir, roxas)):
        print("No battle voices or voice table found: the Roxas player keeps Sora's voice.")
        return ""
    dst = os.path.join(out, "voice", "us", "battle")
    os.makedirs(dst, exist_ok=True)
    shutil.copyfile(os.path.join(bank_dir, roxas), os.path.join(dst, f"VOICE_{roxas}"))
    targets = [f"voice/us/battle/{n}" for n in sorted(os.listdir(bank_dir)) if n.endswith("_sora.win32.scd")]
    text = multi_asset(targets, f"voice/us/battle/VOICE_{roxas}")
    by_char = {}
    for ch, sit, prio, res, clips in rows:
        by_char.setdefault(ch, {})[sit] = (prio, res, clips)
    sora_t, roxas_t = by_char.get(1, {}), by_char.get(14, {})
    silent = [(-1, 0)] * 5
    lines = []
    for sit, (prio, res, _) in sorted(sora_t.items()):
        # Roxas's own line for the situation; 36 = 7 and 8 = 4 (attack) as in version 1; else silent, not Sora's
        # numbers (in Roxas's bank those play the wrong lines)
        clips = roxas_t.get(sit, roxas_t.get({36: 7, 8: 4}.get(sit), (0, 0, silent)))[2]
        lines += ["- CharacterId: 1", f"  Id: {sit}", f"  Priority: {prio}", f"  Reserved: {res}", "  Voices:"]
        lines += [f"  - VsbIndex: {c}\n    Weight: {w}" for c, w in clips]
    with open(os.path.join(out, "vtbl.yml"), "w", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    text += ("- name: 00battle.bin\n  method: binarc\n  source:\n  - name: vtbl\n    type: list\n"
             "    method: listpatch\n    source:\n    - name: vtbl.yml\n      type: vtbl\n")
    print(f"Roxas's voice for the Roxas player ({len(targets)} world banks, {len(sora_t)} voice table entries)")
    return text


# The Roxas player's own HUD face: a bit smaller and higher than Sora's, so his necklace ends at the top of the HP
# ring (tuned live with the user, 2026-10-20).
PLAYER_FACE_SCALE = 0.97
PLAYER_FACE_UP = 8


def roxas_player_faces(data, out):
    """The Roxas player's own HUD face: Roxas Complete changes Sora's model, not the face on the HUD, which comes from
    each Sora .a.us ("face": picture 0x18, sequence 0x19). Every P_EX100*.a.us with a face gets playable Roxas's
    (same sizes, so in place), and its HD face (the last large -N.dds, 1024x512 or 512x1024) gets Roxas's 1024x512
    HD one (game accepts it regardless of the original slot's orientation). Mod assets text."""
    from PIL import Image
    roxas = open(os.path.join(data, "obj", "P_EX110.a.us"), "rb").read()
    faces = {kind: roxas[off:off + size] for _, kind, name, off, size in bar_items(roxas) if name == b"face"}
    hd_roxas = os.path.join(data, "remastered", "obj", "P_EX110.a.us", "-0.dds")
    text, n = "", 0
    for f in sorted(os.listdir(os.path.join(data, "obj"))):
        if not (f.startswith("P_EX100") and f.endswith(".a.us")):
            continue
        blob = bytearray(open(os.path.join(data, "obj", f), "rb").read())
        done = False
        for _, kind, name, off, size in bar_items(blob):
            if name == b"face" and kind in faces and len(faces[kind]) == size:
                blob[off:off + size] = faces[kind]
                done = True
                if kind == 0x19:  # his picture sits lower in its frame than Sora's: smaller and higher (as party_face)
                    at = off + struct.unpack_from("<I", blob, off + 0x14)[0]
                    for g in range(struct.unpack_from("<I", blob, off + 0x10)[0]):
                        l, t, r, b = (round(v * PLAYER_FACE_SCALE)
                                      for v in struct.unpack_from("<4i", blob, at + 0x14 * g))
                        struct.pack_into("<4i", blob, at + 0x14 * g, l, t - PLAYER_FACE_UP, r, b - PLAYER_FACE_UP)
        if not done:
            continue
        open(os.path.join(out, "obj", f), "wb").write(blob)
        text += f"- name: obj/{f}\n  method: copy\n  source:\n  - name: obj/{f}\n"
        n += 1
        rem = os.path.join(data, "remastered", "obj", f)
        if os.path.exists(hd_roxas) and os.path.isdir(rem):
            numbered = sorted((t for t in os.listdir(rem) if re.fullmatch(r"-\d+\.dds", t)), key=lambda t: int(t[1:-4]))
            face = None
            for t in reversed(numbered):
                sz = Image.open(os.path.join(rem, t)).size
                if sz == (1024, 512) or sz == (512, 1024):
                    face = t
                    break
            if face:
                os.makedirs(os.path.join(out, "remastered", "obj", f), exist_ok=True)
                shutil.copyfile(hd_roxas, os.path.join(out, "remastered", "obj", f, face))
                text += (f"- name: remastered/obj/{f}/{face}\n  method: copy\n  platform: pc\n  source:\n"
                         f"  - name: remastered/obj/{f}/{face}\n")
    print(f"Roxas's face on the HUD in {n} of Sora's files")
    return text


# What the other player looks like on this PC (--partner): the Sora player sees Roxas (Roxas Complete's model,
# playable Roxas's .a.us: effects and HUD face); the Roxas player (Roxas Complete on) sees Sora (the game's own Sora
# model, Sora's .a.us). Same move set either way (Roxas Complete uses Sora's skeleton). Each is its own mod.
PARTNERS = {
    "roxas": {"mod": "v2-roxas", "apdx": "P_EX110.a.us", "name": "Roxas"},
    "sora": {"mod": "v2-sora", "apdx": "P_EX100.a.us", "name": "Sora", "face_up": -1, "face_grow": 1.05},  # (tuned live: face_live.py)
}


def drive_forms(data, out, roxas_mod, partner):
    """The other player's Drive form characters (FORMS): their files and object entries. Returns (mod assets
    text, objentry YAML). The Sora player sees Roxas Complete's form models, the Roxas player the game's own (as
    for the partner); both play the game's own form move sets, triggers stripped."""
    rc = roxas_mod or os.path.join(os.path.dirname(os.path.dirname(data)), "mods", "kh2", "GeminiHero",
                                   "Roxas-Complete-OpenKH")
    text, entries = "", ""
    for form, (suffix, entry, model, motion) in sorted(FORMS.items()):
        src = (os.path.join(rc, "obj", f"P_EX100_{suffix}.mdlx") if partner == "roxas"
               else os.path.join(data, "obj", f"P_EX100_{suffix}.mdlx"))
        shutil.copyfile(src, os.path.join(out, "obj", f"{model}.mdlx"))
        open(os.path.join(out, "obj", f"{motion}.mset"), "wb").write(
            stripped_moves(data, name=f"P_EX100_{suffix}.mset"))
        for f, kind in ((model, "mdlx"), (motion, "mset")):
            text += f"- name: obj/{f}.{kind}\n  method: copy\n  source:\n  - name: obj/{f}.{kind}\n"
        # Its HD textures (the PC version's, by model file name and number): the game's own form model has them;
        # Roxas Complete's has none (as for the partner's model).
        hd = os.path.join(data, "remastered", "obj", f"P_EX100_{suffix}.mdlx")
        if partner == "sora" and os.path.isdir(hd):
            dst = os.path.join(out, "remastered", "obj", f"{model}.mdlx")
            os.makedirs(dst, exist_ok=True)
            for t in sorted(os.listdir(hd)):
                shutil.copyfile(os.path.join(hd, t), os.path.join(dst, t))
                text += (f"- name: remastered/obj/{model}.mdlx/{t}\n  method: copy\n  platform: pc\n  source:\n"
                         f"  - name: remastered/obj/{model}.mdlx/{t}\n")
        entries += objentry(model, f"{motion}.mset", KIND, object_id=entry, character=CHARACTER,
                            neo_status=NEO_STATUS, apdx=False)
    print(f"Drive forms: {len(FORMS)} characters (entries {', '.join(str(v[1]) for v in FORMS.values())})")
    return text, entries


# World costumes (03system.bin MEMT: the members each world uses): the partner wears the one the player wears there,
# as a costume entry of his own that the room's list spawns instead of 240 (find_spawned PARTNER_ENTRIES: the co-op
# treats them all as him). Each borrows an entry no room places (the old per-costume copies of Donald and Goofy)
# and a model name the game knows (unused "RAW" leftovers, as for the Drive forms); its .a.us (effects, face) and
# move set as his. Halloween and Christmas Town share world nm: by room, nm00-nm04 Halloween, nm05-nm10 Christmas
# (party_sync logs a room where the player wears another). No Pride Lands: Roxas Complete has no lion.
PARTNER_COSTUMES = {  # costume: (object entry, model name, Sora's file suffix, rooms)
    "NM": (398, "N_EX680_TT_REFEREE_RAW_RTN", "NM", [f"nm{n:02}" for n in range(0, 5)]),
    "XM": (2543, "N_EX690_TT_ACCE_RAW_RTN", "XM", [f"nm{n:02}" for n in range(5, 11)]),
    "TR": (2544, "N_EX700_TT_WEAPON_RAW_RTN", "TR", "tr"),
    "WI": (2211, "N_EX710_TT_SWEETS_RAW_RTN", "WI", "wi"),
}


def costume_entry(room):
    """The partner's object entry in `room`: his world costume's (PARTNER_COSTUMES), else his own."""
    for entry, _, _, rooms in PARTNER_COSTUMES.values():
        if (room in rooms) if isinstance(rooms, list) else room.startswith(rooms):
            return entry
    return OBJECT_ID


def partner_apdx(data, out, name, apdx_name, look, partner, clips_for):
    """His .a.us under `name` (from `apdx_name`: its face made his, plus his voice bank's reference) and its HD
    pictures and voice bank in its HD folder. Returns the mod assets text."""
    apdx = party_face(data, apdx_name, look.get("face_up", FACE_UP), look.get("face_grow", 1.0))
    text = ""
    # His voice bank (PARTNER_VOICE), from his .a.us, and the PC version's copy of it in his HD folder (below):
    # user-tested 2026-10-20. KH2COOP_NO_VOICE_REF=1 leaves him silent.
    voice_asset = bank = None
    if clips_for and not os.environ.get("KH2COOP_NO_VOICE_REF"):
        bank = os.environ.get("KH2COOP_VOICE_BANK") or PARTNER_VOICE[partner][0]  # (research: another bank)
        # The PC version doesn't load the bank by name: each file's HD folder carries its sound references
        # (remastered/obj/B_EX390.a.us/voice/battle/us/n_roxas), and the reference finds it there (voice_watch.py:
        # Genie's P_AL010.a.us). Without it his lookup came back empty, and with his HD face beside it Panacea
        # closed the game. So his HD folder gets a copy, from the first character that has one.
        rem = os.path.join(data, "remastered", "obj")
        voice_asset = next((os.path.join(rem, f, "voice", "battle", "us", bank) for f in sorted(os.listdir(rem))
                            if os.path.isfile(os.path.join(rem, f, "voice", "battle", "us", bank))), None) \
            if os.path.isdir(rem) else None
        source = PARTNER_VOICE[partner][2]
        if not voice_asset and source:  # (Sora: his party bank)
            voice_asset = os.path.join(data, "voice", "us", "battle", source + ".win32.scd")
        path = f"voice/battle/us/{bank}".encode()
        # (second, right after the effects, as in MCP's B_TR020.a.us; last, after his face, Panacea closed the game)
        apdx = add_bar_entry(apdx, 0x22, bank[:4].encode(), VOICE_REF + path + bytes(0x30 - 16 - len(path)), at=1)
    open(os.path.join(out, "obj", f"{name}.a.us"), "wb").write(apdx)
    text += f"- name: obj/{name}.a.us\n  method: copy\n  source:\n  - name: obj/{name}.a.us\n"
    # ... and its HD pictures: the PC version looks up remastered textures by file name and number (-N.dds), the
    # face among them (Roxas's -0, Sora's -8: 1024 x 512). Only if the OpenKH setup extracted the HD assets; without
    # them his face is the standard one.
    hd = os.path.join("remastered", "obj", f"{name}.a.us")
    hd_src = os.path.join(data, "remastered", "obj", apdx_name)
    hd_files = sorted(f for f in os.listdir(hd_src) if f.endswith(".dds")) if os.path.isdir(hd_src) else []
    if os.environ.get("KH2COOP_NO_HD"):  # (research: without his HD textures)
        hd_files = []
    if hd_files:
        os.makedirs(os.path.join(out, hd), exist_ok=True)
        for f in hd_files:
            shutil.copyfile(os.path.join(hd_src, f), os.path.join(out, hd, f))
            text += (f"- name: remastered/obj/{name}.a.us/{f}\n  method: copy\n  platform: pc\n  source:\n"
                     f"  - name: remastered/obj/{name}.a.us/{f}\n")
    elif name == MODEL:
        print(f"No HD assets extracted (data/kh2/remastered): {look['name']}'s HUD face will be the standard one.")
    if voice_asset:  # his voice bank, where the PC version looks for it
        rel = f"remastered/obj/{name}.a.us/voice/battle/us/{bank}"
        os.makedirs(os.path.join(out, os.path.dirname(rel)), exist_ok=True)
        shutil.copyfile(voice_asset, os.path.join(out, rel))
        text += f"- name: {rel}\n  method: copy\n  platform: pc\n  source:\n  - name: {rel}\n"
        if name == MODEL:
            print(f"{look['name']}'s voice: his shouts from {bank}, the bank in his HD folder: {rel}")
    return text


def partner_costumes(data, out, roxas_mod, look, partner, clips_for):
    """His world costume characters (PARTNER_COSTUMES): their files and object entries. The Sora player sees Roxas
    Complete's costume models (his face: playable Roxas's, Roxas has no costume pictures), the Roxas player the
    game's own Sora costumes (with Sora's costume face, and their HD textures). Returns (assets text, objentry YAML)."""
    rc = roxas_mod or os.path.join(os.path.dirname(os.path.dirname(data)), "mods", "kh2", "GeminiHero",
                                   "Roxas-Complete-OpenKH")
    text, entries = "", ""
    for costume, (entry, name, suffix, _) in PARTNER_COSTUMES.items():
        source = f"P_EX100_{suffix}"
        src = os.path.join(rc if partner == "roxas" else data, "obj", f"{source}.mdlx")
        if not os.path.exists(src):
            print(f"No {src}: no {costume} costume for him")
            continue
        shutil.copyfile(src, os.path.join(out, "obj", f"{name}.mdlx"))
        text += f"- name: obj/{name}.mdlx\n  method: copy\n  source:\n  - name: obj/{name}.mdlx\n"
        hd = os.path.join(data, "remastered", "obj", f"{source}.mdlx")   # (the game's own model's HD textures)
        if partner == "sora" and os.path.isdir(hd):
            os.makedirs(os.path.join(out, "remastered", "obj", f"{name}.mdlx"), exist_ok=True)
            for t in sorted(os.listdir(hd)):
                shutil.copyfile(os.path.join(hd, t), os.path.join(out, "remastered", "obj", f"{name}.mdlx", t))
                text += (f"- name: remastered/obj/{name}.mdlx/{t}\n  method: copy\n  platform: pc\n  source:\n"
                         f"  - name: remastered/obj/{name}.mdlx/{t}\n")
        apdx = f"{source}.a.us" if partner == "sora" and os.path.exists(
            os.path.join(data, "obj", f"{source}.a.us")) else look["apdx"]
        text += partner_apdx(data, out, name, apdx, look, partner, clips_for)
        entries += objentry(name, f"{MODEL}.mset", KIND, object_id=entry, character=CHARACTER,
                            neo_status=NEO_STATUS, apdx=True)
    print(f"World costumes for him: {', '.join(PARTNER_COSTUMES)} "
          f"(entries {', '.join(str(v[0]) for v in PARTNER_COSTUMES.values())})")
    return text, entries



COOP_LOAD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "coop_load")
COOP_LOAD_FILES = ("menu/us/save.2ld", "remastered/menu/us/save.2ld/US_save_2ld0.png")


def coop_load_tab(data, out):
    """The Load screen's "Co-op" tab (beside the "Load" pill; L1 / R1 switch to the co-op saves, save_page.py):
    the Load layout with the tab added and its HD texture with the "Co-op" text, built from the extracted game files
    by coop_tab.py. A local prebuilt copy in assets/coop_load (not in git) is used instead if it's there.
    Returns the mod assets text."""
    if all(os.path.isfile(os.path.join(COOP_LOAD, *rel.split("/"))) for rel in COOP_LOAD_FILES):
        for rel in COOP_LOAD_FILES:
            dst = os.path.join(out, *rel.split("/"))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(os.path.join(COOP_LOAD, *rel.split("/")), dst)
    else:
        try:
            import coop_tab
            coop_tab.build(data, out)
        except (OSError, ValueError) as e:
            print(f"No Co-op tab on the Load screen ({e}); L1 / R1 still switch to the co-op saves.")
            return ""
    text = ""
    for rel in COOP_LOAD_FILES:
        text += f"- name: {rel}\n  method: copy\n" + ("  platform: pc\n" if rel.startswith("remastered/") else "")
        text += f"  source:\n  - name: {rel}\n"
    return text


def build(openkh, roxas_mod=None, partner="roxas", out_base=None):
    look = PARTNERS[partner]
    data = os.path.join(openkh, "data", "kh2")
    tool = os.path.join(openkh, "OpenKh.Command.SpawnScript.exe")
    out = os.path.join(out_base or openkh, "mods", "kh2", "kh2coop", look["mod"])
    shutil.rmtree(out, ignore_errors=True)
    for sub in ("obj", "spawn", "script", "root"):
        os.makedirs(os.path.join(out, sub))

    if partner == "roxas":
        model = os.path.join(roxas_mod or os.path.join(openkh, "mods", "kh2", "GeminiHero", "Roxas-Complete-OpenKH"),
                             "obj", "P_EX100.mdlx")
    else:  # the game's own Sora (the extracted data, untouched by Roxas Complete)
        model = os.path.join(data, "obj", "P_EX100.mdlx")
    shutil.copyfile(model, os.path.join(out, "obj", f"{MODEL}.mdlx"))
    # Type (KIND): not NPC, which Sora's attacks and Magnet hit, crashing the game (collision code, exe+0x14FDAA);
    # a town person (RTN) and a battle NPC (BTLNPC, the default) both let them pass through.
    # (his shouts, as clips of his own voice bank: PARTNER_VOICE)
    clips_for = partner_clips(data, partner)
    open(os.path.join(out, "obj", f"{MODEL}.mset"), "wb").write(stripped_moves(data, clips_for=clips_for))
    # His .a.us: the partner's own (effects and the "face" picture his HUD gauge shows, main.py _roxas_stats), its
    # HD pictures and his voice bank (partner_apdx); each world costume's the same way (partner_costumes).
    apdx_text = partner_apdx(data, out, MODEL, look["apdx"], look, partner, clips_for)
    costume_text, costume_entries = partner_costumes(data, out, roxas_mod, look, partner, clips_for)
    forms_text, form_entries = drive_forms(data, out, roxas_mod, partner)
    copies = partner == "sora" or os.environ.get("KH2COOP_PARTY_COPIES") == "1"  # (=1: in v2-roxas too, a test)
    copy_entries = party_copies(data) if copies else ""
    open(os.path.join(out, "root", "objentry.yml"), "w").write(
        objentry(MODEL, f"{MODEL}.mset", KIND, character=CHARACTER, neo_status=NEO_STATUS, apdx=True)
        + costume_entries + form_entries + copy_entries)
        # character: a character number, as his real weapon needs character data (anim_hook CODE4)

    text = (f"title: KH2 co-op v2 (the other player as {look['name']})\noriginalAuthor: kh2coop\n"
            f"description: The other player as {look['name']}, his own character in every room (co-op version 2)."
            "\nassets:\n"
            "- name: 00objentry.bin\n  type: list\n  method: listpatch\n  source:\n"
            "  - name: root/objentry.yml\n    type: objentry\n"
            f"- name: obj/{MODEL}.mdlx\n  method: copy\n  source:\n  - name: obj/{MODEL}.mdlx\n"
            f"- name: obj/{MODEL}.mset\n  method: copy\n  source:\n  - name: obj/{MODEL}.mset\n"
) + apdx_text + costume_text
    text += forms_text
    text += coop_load_tab(data, out)
    if partner == "sora":  # this PC's player is Roxas: his face on the HUD and his voice
        text += roxas_player_faces(data, out)
        text += roxas_player_voice(data, out)
    rooms, skipped = [], []
    ard_dir = os.path.join(data, "ard", "us")
    with tempfile.TemporaryDirectory() as tmp:
        for name in sorted(os.listdir(ard_dir)):
            room = name[:-4]
            if not name.endswith(".ard") or room[:2] in SKIP_WORLDS:
                continue
            entries = list(bar_entries(open(os.path.join(ard_dir, name), "rb").read()))
            script = next((b for t, n, b in entries if t == 0xD and n == "map"), None)
            if script is None:
                continue
            src = decompile(tool, script, tmp)
            if compile_(tool, src, tmp) != script:     # only rooms whose script round-trips exactly
                skipped.append(room)
                continue
            open(os.path.join(out, "script", f"{room}.bin"), "wb").write(compile_(tool, add_spawn(src), tmp))
            open(os.path.join(out, "spawn", f"{room}.yml"), "w").write(
                to_yaml(roxas_spawn(entries, costume_entry(room))))
            forms = ""
            for k, slot in enumerate(COPY_ENTRIES if copies and room[:2] not in COPY_SKIP_WORLDS else []):
                spawn = roxas_spawn(entries, COPY_ENTRIES[slot][0], COPY_SERIAL + k)   # (spawned at run time)
                open(os.path.join(out, "spawn", f"{room}_c{slot}.yml"), "w").write(to_yaml(spawn))
                forms += (f"  - name: {copy_list(slot)}\n    type: areadataspawn\n    method: spawnpoint\n"
                          f"    source:\n    - name: spawn/{room}_c{slot}.yml\n")
            for n, form in enumerate(sorted(FORMS), 1):  # (their lists, spawned at run time only)
                open(os.path.join(out, "spawn", f"{room}_f{form}.yml"), "w").write(
                    to_yaml(roxas_spawn(entries, FORMS[form][1], n)))
                forms += (f"  - name: {form_list(form)}\n    type: areadataspawn\n    method: spawnpoint\n"
                          f"    source:\n    - name: spawn/{room}_f{form}.yml\n")
            text += (f"- name: ard/us/{room}.ard\n  method: binarc\n  source:\n"
                     f"  - name: {LIST}\n    type: areadataspawn\n    method: spawnpoint\n    source:\n"
                     f"    - name: spawn/{room}.yml\n" + forms +
                     f"  - name: map\n    type: areadatascript\n    method: copy\n    source:\n"
                     f"    - name: script/{room}.bin\n")
            rooms.append(room)
    open(os.path.join(out, "mod.yml"), "w").write(text)
    print(f"Built {out}: the other player as {look['name']} (object {OBJECT_ID}) in {len(rooms)} rooms; "
          f"skipped {len(skipped)} (script doesn't round-trip): {' '.join(skipped)}")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        raise SystemExit(__doc__)
    partner = "sora" if "--partner=sora" in sys.argv or "--sora" in sys.argv else "roxas"
    out_base = next((a[6:] for a in sys.argv[1:] if a.startswith("--out=")), None)
    build(args[0], args[1] if len(args) > 1 else None, partner, out_base)
