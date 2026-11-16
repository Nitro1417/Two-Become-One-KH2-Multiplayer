"""Build the OpenKH mod that shows the other player in Donald's party slot, from this PC's own game files.

    python make_partner_mod.py roxas <OpenKH folder> <Roxas Complete mod folder>
        For the player who plays Sora: the partner looks like Roxas (model from the Roxas Complete mod).
    python make_partner_mod.py sora <OpenKH folder>
        For the player who plays Roxas (with the Roxas Complete mod installed): the partner looks like Sora.

Both versions give Donald's slot a trimmed copy of Sora's move set (trim_mset.py, with Donald's own animation
IDs and Final Form's attacks), so the animation numbers both players send mean the same moves.
The mod is written to <OpenKH>\\mods\\kh2\\kh2coop\\partner-<roxas|sora>; enable it in the OpenKH Mods Manager
(or add "kh2coop/partner-<name>" to mods-KH2.txt) and use Build and Run.
"""
import os
import shutil
import struct
import sys

from trim_mset import KEEP, form_extras, present_ids, strip_triggers, trim

MOD_YML = """title: KH2 co-op partner ({show})
originalAuthor: kh2coop
game: kh2
description: Shows the other co-op player as {Show} in Donald's party slot with Sora's moves{credit}
assets:
{assets}"""


def asset(target, source):
    return f"- name: {target}\n  method: copy\n  source:\n  - name: {source}\n"


COSTUMES = ["NM", "TR", "XM"]  # Donald's world costumes: P_EX020_<c>.mdlx / .a.us (normal move set)
# Worlds where Donald is a different character with his own move set: Donald's file -> (Sora's look there, move set)
#   Timeless River: retro Donald / retro Sora (Sora's normal moves); Pride Lands: bird Donald / lion Sora (lion moves)
SPECIAL = {"P_WI020": ("P_EX100_WI", "sora"), "P_LK020": ("P_LK100", "lion")}
FACE_SIZE = 2097280  # a HUD face sheet: 1024x512 RGBA .dds (normal, hurt, low HP), the last image of the archive


def face_index(folder):
    """Index of the HUD face sheet in a remastered character archive folder, or None."""
    faces = [int(n[1:-4]) for n in os.listdir(folder)
             if n.endswith(".dds") and os.path.getsize(os.path.join(folder, n)) == FACE_SIZE]
    return max(faces) if faces else None


PARTY_FACE_SIZE = 147584  # a party member's HUD portrait: one 192x192 RGBA face (Donald's is P_EX020.a.us -6)


def party_face(sheet_path, template_path, out_path, gray=False):
    """Cut the first (normal) face out of a player face sheet and frame it like Donald's 192x192 portrait.
    gray: black and white (Timeless River's retro look, for Roxas who has no retro face)."""
    from PIL import Image
    header = open(template_path, "rb").read()[:128]
    sheet = Image.frombuffer("RGBA", (1024, 512), open(sheet_path, "rb").read()[128:], "raw", "BGRA", 0, 1)
    alpha = sheet.split()[3]
    cols = [alpha.crop((x, 0, x + 1, 512)).getextrema()[1] for x in range(1024)]
    start = next(x for x in range(1024) if cols[x] > 8)
    end = next((x for x in range(start + 50, 1024) if cols[x] <= 8), 1024)
    face = sheet.crop((start, 0, end, 512))
    # Some sheets stack the faces vertically (Christmas Town): keep the first row too.
    rows = [face.split()[3].crop((0, y, face.width, y + 1)).getextrema()[1] for y in range(512)]
    top = next(y for y in range(512) if rows[y] > 8)
    bottom = next((y for y in range(top + 40, 512) if rows[y] <= 8), 512)
    face = face.crop((0, top, face.width, bottom))
    face = face.crop(face.getbbox())
    s = min(176 / face.width, 176 / face.height)
    face = face.resize((round(face.width * s), round(face.height * s)), Image.LANCZOS)
    if gray:
        alpha = face.split()[3]
        face = face.convert("L").convert("RGBA")
        face.putalpha(alpha)
    img = Image.new("RGBA", (192, 192), (0, 0, 0, 0))
    img.alpha_composite(face, ((192 - face.width) // 2, (192 - face.height) // 2 + 4))
    with open(out_path, "wb") as f:
        f.write(header + img.tobytes("raw", "BGRA"))


def hud_faces(show, data, out):
    """HD textures (remastered/obj/<archive>/-N.dds) for the HUD portraits, as mod assets.

    The partner keeps Donald's archive, so their party portrait is Donald's 192x192 image: replace it with
    Sora's (or Roxas's, for the Sora player) face. The Roxas player (show == "sora") also gets Roxas's face
    sheet on their own HUD: Roxas Complete swaps it in .a.fm files, which the PC version never loads."""
    rem = os.path.join(os.path.dirname(data), "remastered", "obj")
    sora_sheet = os.path.join(rem, "P_EX100.a.us", f"-{face_index(os.path.join(rem, 'P_EX100.a.us'))}.dds")
    roxas_sheet = os.path.join(rem, "P_EX110.a.us", "-0.dds")
    donald = os.path.join(rem, "P_EX020.a.us")
    if not (os.path.isfile(sora_sheet) and os.path.isfile(roxas_sheet) and os.path.isdir(donald)):
        print("No remastered HUD textures found; skipping the HUD portraits.")
        return ""
    dst = os.path.join(out, "remastered", "obj")
    shutil.rmtree(dst, ignore_errors=True)
    os.makedirs(dst)
    text = ""
    # The partner's portrait, also in each world costume and special world: (Donald's archive, Sora's look there)
    looks = [(f"P_EX020{s}", f"P_EX100{s}") for s in [""] + [f"_{c}" for c in COSTUMES]]
    looks += [(donald, sora) for donald, (sora, _) in SPECIAL.items()]
    for donald_name, sora_name in looks:
        donald_c = os.path.join(rem, f"{donald_name}.a.us")
        if not os.path.isdir(donald_c):
            continue
        slot = next((n for n in os.listdir(donald_c)
                     if os.path.getsize(os.path.join(donald_c, n)) == PARTY_FACE_SIZE), None)
        sora_c = os.path.join(rem, f"{sora_name}.a.us")
        sheet = roxas_sheet  # Roxas has no costume faces
        if show == "sora":
            i = face_index(sora_c) if os.path.isdir(sora_c) else None
            sheet = os.path.join(sora_c, f"-{i}.dds") if i is not None else sora_sheet
        if slot is None:
            continue
        name = f"PARTY_FACE_{donald_name}.dds"
        party_face(sheet, os.path.join(donald_c, slot), os.path.join(dst, name),
                   gray=show == "roxas" and donald_name == "P_WI020")
        text += asset(f"remastered/obj/{donald_name}.a.us/{slot}", f"remastered/obj/{name}")
    if show == "sora":
        shutil.copyfile(roxas_sheet, os.path.join(dst, "ROXAS_FACE.dds"))
        own = []
        for d in sorted(os.listdir(rem)):
            if d.startswith("P_EX100") and d.endswith(".a.us"):
                i = face_index(os.path.join(rem, d))
                if i is not None:
                    own.append(f"remastered/obj/{d}/-{i}.dds")
        text += (f"- name: {own[0]}\n  multi:\n" + "".join(f"  - name: {n}\n" for n in own[1:])
                 + "  method: copy\n  source:\n  - name: remastered/obj/ROXAS_FACE.dds\n")
    return text


# Donald's object entries (00objentry.bin) and Sora's matching look, whose weapon hand bone the partner needs:
# Donald holds his weapon on bone 2 (21 retro, 22 bird); on Sora's skeleton that's not the hand, so the staff
# stuck out of the partner's body. Sora's own entries say bone 1 (20 for the lion).
WEAPON_BONE_FROM = {"P_EX020": "P_EX100", "P_EX020_NM": "P_EX100_NM", "P_EX020_TR": "P_EX100_TR",
                    "P_EX020_XM": "P_EX100_XM", "P_WI020": "P_EX100_WI", "P_LK020": "P_LK100"}
OBJ_TYPES = ["PLAYER", "FRIEND", "NPC", "BOSS", "ZAKO", "WEAPON", "E_WEAPON", "SP", "F_OBJ", "BTLNPC", "TREASURE",
             "SUBMENU", "L_BOSS", "G_OBJ", "MEMO", "RTN", "MINIGAME", "WORLDMAP", "PRIZEBOX", "SUMMON", "SHOP",
             "L_ZAKO", "MASSEFFECT", "E_OBJ", "JIGSAW"]
SHADOWS = ["NoShadow", "SmallShadow", "MiddleShadow", "LargeShadow", "SmallMovingShadow", "MiddleMovingShadow",
           "LargeMovingShadow"]
FORMS = ["SoraRoxasDefault", "ValorForm", "WisdomForm", "LimitForm", "MasterForm", "FinalForm", "AntiForm",
         "LionKingSora", "AtlanticaSora", "SoraCarpet", "RoxasDualWield", "Default", "CubeCardForm"]
FLAG_BITS = ["NoApdx", "Before", "FixColor", "Fly", "Scissoring", "IsPirate", "WallOcclusion", "Hift"]


def cstr(b):
    """A fixed-size, zero-padded name field as text."""
    return b.split(b"\0")[0].decode("ascii", "replace")


def objentry_patch(root):
    """OpenKH listpatch (type objentry) text: Donald's entries, unchanged except the weapon hand bone.
    The patcher replaces whole entries, so every field is copied from the game's own table."""
    d = open(os.path.join(root, "00objentry.bin"), "rb").read()
    entries = {}
    for i in range((len(d) - 8) // 0x60):
        e = d[8 + i * 0x60:8 + (i + 1) * 0x60]
        entries[cstr(e[8:0x28])] = e
    out = ""
    for donald, sora in WEAPON_BONE_FROM.items():
        if donald not in entries or sora not in entries:
            continue
        e = entries[donald]
        oid, typ, sub, prio, _ = struct.unpack_from("<IBBBB", e, 0)
        flags, target, pad, neo_status, neo_moves, weight = struct.unpack_from("<HBBHHf", e, 0x48)
        limiter, page, shadow, form = struct.unpack_from("<BBBB", e, 0x54)
        spawns = struct.unpack_from("<4H", e, 0x58)
        lines = [f"{oid}:", f"  ObjectId: {oid}", f"  ObjectType: {OBJ_TYPES[typ]}", f"  SubType: {sub}",
                 f"  DrawPriority: {prio}", f"  WeaponJoint: {entries[sora][7]}",
                 f"  ModelName: {cstr(e[8:0x28])}", f"  AnimationName: {cstr(e[0x28:0x48])}",
                 f"  Flags: {flags}", f"  ObjectTargetType: {'MSL'[target]}", f"  Padding: {pad}",
                 f"  NeoStatus: {neo_status}", f"  NeoMoveset: {neo_moves}", f"  Weight: {weight:g}",
                 f"  SpawnLimiter: {limiter}", f"  Page: {page}", f"  ObjectShadowSize: {SHADOWS[shadow]}",
                 f"  ObjectForm: {FORMS[form]}"]
        lines += [f"  SpawnObject{n + 1}: {v}" for n, v in enumerate(spawns)]
        lines += [f"  {name}: {'true' if flags >> bit & 1 else 'false'}" for bit, name in enumerate(FLAG_BITS)]
        out += "\n".join(lines) + "\n"
    return out


def keyblade_weapons(data, out):
    """Donald's staffs (W_EX020*, every staff in every world look) become the Kingdom Key of the same look,
    with its HD texture, as mod assets."""
    rem = os.path.join(os.path.dirname(data), "remastered", "obj")
    groups = {}
    for n in sorted(os.listdir(data)):
        if not (n.startswith("W_EX020") and n.endswith(".mdlx")):
            continue
        # No "TR": the Tron key (W_EX010_TR) stayed invisible in the partner's hand in Space Paranoids.
        look = next((f"_{c}" for c in ("NM", "WI", "LK", "XM") if n[:-5].endswith(f"_{c}")), "")
        key = f"W_EX010{look}.mdlx"
        if not os.path.isfile(os.path.join(data, key)):
            key = "W_EX010.mdlx"
        groups.setdefault(key, []).append(n)
    text = ""
    for key, staffs in groups.items():
        shutil.copyfile(os.path.join(data, key), os.path.join(out, "obj", f"KEY_{key}"))
        text += multi_asset([f"obj/{n}" for n in staffs], f"obj/KEY_{key}")
        tex = os.path.join(rem, key)
        if os.path.isdir(tex):
            for t in sorted(os.listdir(tex)):
                dst = os.path.join(out, "remastered", "obj", f"KEY_{key[:-5]}{t}")
                shutil.copyfile(os.path.join(tex, t), dst)
                targets = [f"remastered/obj/{n}/{t}" for n in staffs if os.path.isdir(os.path.join(rem, n))]
                if targets:
                    text += multi_asset(targets, f"remastered/obj/KEY_{key[:-5]}{t}")
    return text


def multi_asset(targets, source):
    """One copy asset for several game files (OpenKH's multi:)."""
    text = f"- name: {targets[0]}\n"
    if len(targets) > 1:
        text += "  multi:\n" + "".join(f"  - name: {t}\n" for t in targets[1:])
    return text + f"  method: copy\n  source:\n  - name: {source}\n"


def read_vtbl(root):
    """The battle voice table (00battle.bin, section vtbl): [(character, situation, priority, reserved,
    [(clip, weight) x 5])]. Character 1 is the player (Sora, or Roxas with Roxas's bank), 2 is Donald."""
    d = open(os.path.join(root, "00battle.bin"), "rb").read()
    for i in range(struct.unpack_from("<i", d, 4)[0]):
        _, _, name, off, size = struct.unpack_from("<HH4sII", d, 16 + 16 * i)
        if name.startswith(b"vtbl"):
            v = d[off:off + size]
            rows = []
            for k in range(struct.unpack_from("<i", v, 4)[0]):
                e = v[8 + 14 * k:22 + 14 * k]
                rows.append((e[0], e[1], e[2], e[3], [struct.unpack_from("<bb", e, 4 + 2 * j) for j in range(5)]))
            return rows
    return []


def voices(show, root, out):
    """The partner speaks with the other player's voice, as mod assets.

    Each world's Donald voice bank (voice/us/battle/<world>_donald.win32.scd) becomes that world's Sora bank
    (or Roxas's, from the prologue), and Donald's voice table entries use the player's clip numbers for the
    situations they share (hit, knocked down, ...); Donald-only ones (his spell calls) go silent.
    The Roxas player (show == "sora") also gets Roxas's bank for their own voice: Roxas Complete's voices are
    PS2 .vsb files, which the PC version doesn't use."""
    bank_dir = os.path.join(root, "voice", "us", "battle")
    rows = read_vtbl(root)
    if not os.path.isdir(bank_dir) or not rows:
        print("No battle voices or voice table found; skipping voices.")
        return ""
    dst = os.path.join(out, "voice", "us", "battle")
    shutil.rmtree(dst, ignore_errors=True)
    os.makedirs(dst)
    roxas = "tt0_roxas.win32.scd"
    groups = {}
    for n in sorted(os.listdir(bank_dir)):
        if n.endswith("_donald.win32.scd"):
            world = n.split("_")[0]
            src = roxas if show == "roxas" else f"{world}_sora.win32.scd"
            if not os.path.isfile(os.path.join(bank_dir, src)):
                src = "tt0_sora.win32.scd"
            groups.setdefault(src, []).append(f"voice/us/battle/{n}")
        elif n.endswith("_sora.win32.scd") and show == "sora":
            groups.setdefault(roxas, []).append(f"voice/us/battle/{n}")
    text = ""
    for src, targets in groups.items():
        shutil.copyfile(os.path.join(bank_dir, src), os.path.join(dst, f"VOICE_{src}"))
        text += multi_asset(targets, f"voice/us/battle/VOICE_{src}")

    # The partner shouts through two paths: his animations' shout triggers name the player's situations
    # (4 attack, 5, 6, ...), so give character 2 every player situation; and the game's party-member reactions
    # use Donald's own situations (tested: those fire when he gets hit), which get the player's hurt lines (6).
    # Clip numbers belong to a bank: Sora's (character 1) for his banks, Roxas's own (character 14, numbered for
    # tt0_roxas) for Roxas's bank. Sora's numbers in Roxas's bank played his hurt lines on attacks.
    by_char = {}
    for ch, sit, prio, res, voices_ in rows:
        by_char.setdefault(ch, {})[sit] = (prio, res, voices_)
    sora_t = by_char.get(1, {})
    voice_t = by_char.get(14, sora_t) if show == "roxas" else sora_t   # the partner's own voice

    def fill(own, wanted):
        """Every situation in `wanted` from table `own`; missing ones: 36 = 7 (same lines for Sora), 8 = attack,
        reactions (Donald's own situations) = hurt, anything else silent rather than a wrong line."""
        hurt, silent = own.get(6, (1, 0, [(-1, 0)] * 5))[2], [(-1, 0)] * 5
        table = {}
        for sit, (prio, res, _) in wanted.items():
            if sit in own:
                clips = own[sit][2]
            elif sit == 36 and 7 in own:
                clips = own[7][2]
            elif sit == 8 and 4 in own:
                clips = own[4][2]
            elif sit not in sora_t:
                clips = hurt
            else:
                clips = silent
            table[sit] = (prio, res, clips)
        return table

    # The partner (character 2): the player's situations (his animations' shout triggers use those, e.g. 4 =
    # attack) and Donald's own (the game's party-member reactions: they fire when he gets hit).
    tables = {2: fill(voice_t, {**by_char.get(2, {}), **sora_t})}
    if show == "sora":  # the Roxas player's own voice: Roxas's bank, so Roxas's numbers
        tables[1] = fill(by_char.get(14, sora_t), sora_t)
    lines = []
    for ch, table in tables.items():
        for sit, (prio, res, clips) in sorted(table.items()):
            lines += [f"- CharacterId: {ch}", f"  Id: {sit}", f"  Priority: {prio}", f"  Reserved: {res}", "  Voices:"]
            lines += [f"  - VsbIndex: {c}\n    Weight: {w}" for c, w in clips]
    with open(os.path.join(out, "vtbl.yml"), "w", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    text += ("- name: 00battle.bin\n  method: binarc\n  source:\n  - name: vtbl\n    type: list\n"
             "    method: listpatch\n    source:\n    - name: vtbl.yml\n      type: vtbl\n")
    return text


def weapon_motions(data, out, partner_ids, lion_ids):
    """The keyblade's own motions, as mod assets. A weapon plays the motion with the same ID as its holder's
    animation; Donald's weapon slot loads his staff's motions (W_EX020*.mset), which held the keyblade like a
    staff: turned in the hand, teeth down. Give it the keyblade's (W_EX010.mset), trimmed to the animation IDs
    the partner has (Donald's staff motions are only ~30 KB), and the lion keyblade's for Pride Lands."""
    plan = {"W_EX020.mset": ("W_EX010.mset", partner_ids), "W_EX020_WI.mset": ("W_EX010.mset", partner_ids),
            "W_EX020_LK.mset": ("W_EX010_LK.mset", lion_ids)}
    text = ""
    for target, (source, ids) in plan.items():
        if not (os.path.isfile(os.path.join(data, target)) and os.path.isfile(os.path.join(data, source))):
            continue
        motions = trim(open(os.path.join(data, source), "rb").read(), set(), ids)
        name = f"KEY_{target[len('W_EX020'):-5] or '_BASE'}.mset".replace("__", "_")
        open(os.path.join(out, "obj", name), "wb").write(motions)
        text += asset(f"obj/{target}", f"obj/{name}")
        print(f"{target}: keyblade motions from {source}, {len(motions):,} bytes")
    return text


def lion_mset(data, donald):
    """Sora's whole lion move set for Pride Lands, with every animation ID bird Donald has (the game expects a
    party member to have those): a missing ID gets the lion's own version of that animation (same skeleton)."""
    src = bytearray(open(os.path.join(data, "P_LK100.mset"), "rb").read())
    want = present_ids(open(os.path.join(data, f"{donald}.mset"), "rb").read())
    have = present_ids(bytes(src))
    count = struct.unpack_from("<i", src, 4)[0]
    for i in sorted(want - have):
        if i >= count:
            continue
        twin = next((j for j in range(4 * (i // 4), 4 * (i // 4) + 4) if j in have), None)
        if twin is not None:
            src[16 + 16 * i:32 + 16 * i] = src[16 + 16 * twin:32 + 16 * twin]
    # Same as the Sora move set, but shouts only: lion sound effects (19) name entries of the lion's sound list,
    # which bird Donald's object (no sound triggers of its own) lacks; the game closed mid-attack with them.
    for i in range(count):
        t, dup, name, off, size = struct.unpack_from("<HH4sII", src, 16 + 16 * i)
        if size and name != b"DUMM":
            src[off:off + size] = strip_triggers(bytes(src[off:off + size]), keep={14})
    return bytes(src)


def build(show, openkh, roxas_model=None):
    data = os.path.join(openkh, "data", "kh2", "obj")
    if not os.path.isfile(os.path.join(data, "P_EX100.mset")):
        raise SystemExit(f"No extracted game data in {data}. Extract the game in the OpenKH Mods Manager first.")
    out = os.path.join(openkh, "mods", "kh2", "kh2coop", f"partner-{show}")
    obj = os.path.join(out, "obj")
    os.makedirs(obj, exist_ok=True)

    # The model: Roxas Complete's Roxas, or the game's own (unmodded) Sora; also their world costumes, which
    # replace Donald's (Halloween Town, Space Paranoids, Christmas Town; all use Donald's normal move set).
    if show == "roxas":
        if not roxas_model:
            raise SystemExit("Give the Roxas Complete mod folder (or its obj\\P_EX100.mdlx).")
        rc = roxas_model if os.path.isdir(roxas_model) else os.path.dirname(roxas_model)
        if os.path.isdir(os.path.join(rc, "obj")):
            rc = os.path.join(rc, "obj")
        source = lambda suffix: os.path.join(rc, f"P_EX100{suffix}.mdlx")
        prefix = "ROXAS_COMPLETE_"
    else:
        source = lambda suffix: os.path.join(data, f"P_EX100{suffix}.mdlx")
        prefix = "SORA_"
    models = {}
    for suffix in [""] + [f"_{c}" for c in COSTUMES]:
        src_model = source(suffix)
        if not os.path.isfile(src_model):
            if not suffix:
                raise SystemExit(f"Missing {src_model}")
            print(f"No {os.path.basename(src_model)}: the partner keeps Donald's {suffix[1:]} costume")
            continue
        name = f"{prefix}P_EX100{suffix}.mdlx"
        if os.path.abspath(src_model) != os.path.abspath(os.path.join(obj, name)):
            shutil.copyfile(src_model, os.path.join(obj, name))
        models[suffix] = name
    model = models[""]

    # The move set: trimmed Sora + Donald's animation IDs + Final Form attacks.
    src = open(os.path.join(data, "P_EX100.mset"), "rb").read()
    ids = present_ids(open(os.path.join(data, "P_EX020.mset"), "rb").read())
    mset = trim(src, set(KEEP), ids, form_extras(data))
    open(os.path.join(obj, "P_EX100_TRIM.mset"), "wb").write(mset)

    # Donald's own .a.us stays: its HUD portrait layout (one 192x192 face) is what the party circle draws.
    assets = (asset("obj/P_EX020.mdlx", f"obj/{model}")
              + asset("obj/P_EX020.mset", "obj/P_EX100_TRIM.mset"))
    for suffix, name in models.items():
        if suffix:
            assets += asset(f"obj/P_EX020{suffix}.mdlx", f"obj/{name}")
    # Timeless River and Pride Lands: their Donald gets Sora's (or Roxas's) look there, and the moves to match.
    lion = None
    for donald, (look, moves) in SPECIAL.items():
        src_model = source(look[len("P_EX100"):]) if look.startswith("P_EX100") else (
            os.path.join(rc, f"{look}.mdlx") if show == "roxas" else os.path.join(data, f"{look}.mdlx"))
        if not os.path.isfile(src_model):
            print(f"No {src_model}: the partner keeps {donald}'s look")
            continue
        name = f"{prefix}{look}.mdlx"
        if os.path.abspath(src_model) != os.path.abspath(os.path.join(obj, name)):
            shutil.copyfile(src_model, os.path.join(obj, name))
        assets += asset(f"obj/{donald}.mdlx", f"obj/{name}")
        if moves == "sora":
            assets += asset(f"obj/{donald}.mset", "obj/P_EX100_TRIM.mset")
        else:
            if lion is None:
                lion = lion_mset(data, donald)
                open(os.path.join(obj, "P_LK100_PARTNER.mset"), "wb").write(lion)
            assets += asset(f"obj/{donald}.mset", "obj/P_LK100_PARTNER.mset")
    assets += hud_faces(show, data, out)
    assets += voices(show, os.path.dirname(data), out)
    assets += weapon_motions(data, out, present_ids(mset),
                             present_ids(lion) if lion else set())
    assets += keyblade_weapons(data, out)
    with open(os.path.join(out, "objentry.yml"), "w", newline="\n") as f:
        f.write(objentry_patch(os.path.dirname(data)))
    assets += ("- name: 00objentry.bin\n  method: listpatch\n  type: List\n  source:\n"
               "  - name: objentry.yml\n    type: objentry\n")
    with open(os.path.join(out, "mod.yml"), "w", newline="\n") as f:
        credit = ". Roxas model by GeminiHero from the Roxas Complete mod" if show == "roxas" else ""
        f.write(MOD_YML.format(show=show, Show=show.capitalize(), assets=assets, credit=credit))
    print(f"Built {out}  (move set {len(mset):,} bytes)")
    return out


def main():
    if len(sys.argv) < 3 or sys.argv[1] not in ("roxas", "sora"):
        raise SystemExit(__doc__)
    build(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None)


if __name__ == "__main__":
    main()
