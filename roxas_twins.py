"""Our Roxas (GeminiHero's Roxas Complete models) for the in-game DLL's "Roxas branch".

The DLL (dll/src/dll/solo_copy.cpp, from TCM-Murray's KH2 Coop) shows the other player as Roxas through twin rows: for
each Sora body (base, Drive Forms, costume worlds, close-ups; its kTwins list) a twin object row, a copy of Sora's row
whose model name is Sora's + "_RX". The host's copy wears the twins; in the client's game the DLL swaps each pair's
names, so the client's own body loads the _RX files (Roxas) and the host's copy Sora's. It uses them only when every
twin row is in the table and every twin's files are installed, else everyone stays Sora.

Their own tool makes the _RX files from the game's prologue Roxas. Ours copies Roxas Complete's models instead (they
already sit on Sora's skeleton): obj/<Sora model>.mdlx from that mod becomes obj/<Sora model>_RX.mdlx, with its .a.fm.
A body Roxas Complete has no model for gets Sora's own file under the twin name (that body stays Sora, the rest work).
Made on each PC at install (dll_mode.install), from the player's own files: nothing of the game is in our download.
"""
import os
import shutil
import struct

ROXAS_MOD = ("GeminiHero", "Roxas-Complete-OpenKH")
# solo_copy.cpp kTwins, in its order: (Sora's row, its twin). The first 37 are bodies (they load a .a. file too).
TWINS = [
    (0x54, 0x5A5A), (0x55, 0x5A5B), (0x56, 0x5A5C), (0x57, 0x5A5D), (0x58, 0x5A5E), (0x59, 0x5A5F), (0x95D, 0x5A60),
    (0x2B5, 0x5A67), (0x3E6, 0x5A68), (0x3E7, 0x5A69), (0x3E8, 0x5A6A), (0x3E9, 0x5A6B), (0x3EA, 0x5A6C), (0x95E, 0x5A6D),
    (0x656, 0x5A6E), (0x669, 0x5A6F), (0x66B, 0x5A70), (0x66D, 0x5A71), (0x66F, 0x5A72), (0x671, 0x5A73), (0x960, 0x5A74),
    (0x657, 0x5A75), (0x66A, 0x5A76), (0x66C, 0x5A77), (0x66E, 0x5A78), (0x670, 0x5A79), (0x672, 0x5A7A), (0x961, 0x5A7B),
    (0x955, 0x5A7C), (0x956, 0x5A7D), (0x957, 0x5A7E), (0x958, 0x5A7F), (0x959, 0x5A80), (0x95A, 0x5A81), (0x95F, 0x5A82),
    (0x28A, 0x5A95), (0x6C1, 0x5A97),
    (0x108, 0x5A61), (0xC8, 0x5A62), (0x5F9, 0x5A63), (0x5FA, 0x5A64), (0x5FB, 0x5A65), (0x97F, 0x5A66),
    (0x715, 0x5A83), (0x716, 0x5A84), (0x717, 0x5A85), (0x718, 0x5A86), (0x719, 0x5A87), (0x980, 0x5A88),
    (0x695, 0x5A89), (0x696, 0x5A8A), (0x697, 0x5A8B), (0x698, 0x5A8C), (0x69A, 0x5A8D), (0x987, 0x5A8E),
    (0x981, 0x5A8F), (0x982, 0x5A90), (0x983, 0x5A91), (0x984, 0x5A92), (0x985, 0x5A93), (0x986, 0x5A94),
    (0x5D1, 0x5A96),
    (0x6DD, 0x5A9B), (0x878, 0x5A98), (0x879, 0x5A99), (0x87A, 0x5A9A)]
BODIES = 37

# 00objentry.bin: a header (u32 type, u32 count), then 0x60-byte rows (OpenKH Objentry.cs)
ROW = 0x60
TYPES = ["PLAYER", "FRIEND", "NPC", "BOSS", "ZAKO", "WEAPON", "E_WEAPON", "SP", "F_OBJ", "BTLNPC", "TREASURE", "SUBMENU",
         "L_BOSS", "G_OBJ", "MEMO", "RTN", "MINIGAME", "WORLDMAP", "PRIZEBOX", "SUMMON", "SHOP", "L_ZAKO", "MASSEFFECT",
         "E_OBJ", "JIGSAW"]
TARGETS = ["M", "S", "L"]
SHADOWS = ["NoShadow", "SmallShadow", "MiddleShadow", "LargeShadow", "SmallMovingShadow", "MiddleMovingShadow",
           "LargeMovingShadow"]
FORMS = ["SoraRoxasDefault", "ValorForm", "WisdomForm", "LimitForm", "MasterForm", "FinalForm", "AntiForm",
         "LionKingSora", "AtlanticaSora", "SoraCarpet", "RoxasDualWield", "Default", "CubeCardForm"]


def read_rows(path):
    data = open(path, "rb").read()
    count = struct.unpack_from("<I", data, 4)[0]
    rows = {}
    for i in range(count):
        r = data[8 + i * ROW: 8 + (i + 1) * ROW]
        rows[struct.unpack_from("<I", r, 0)[0]] = r
    return rows


def _name(raw):
    return raw.split(b"\0", 1)[0].decode("ascii")


def row_yaml(r, object_id, model):
    oid, typ, sub, prio, joint = struct.unpack_from("<IBBBB", r, 0)
    anim = _name(r[0x28:0x48])
    flags, target, pad, neo_status, neo_moveset = struct.unpack_from("<HBBHH", r, 0x48)
    weight, = struct.unpack_from("<f", r, 0x50)
    limiter, page, shadow, form = struct.unpack_from("<BBBB", r, 0x54)
    s1, s2, s3, s4 = struct.unpack_from("<HHHH", r, 0x58)
    return (f"{object_id}:\n  ObjectId: {object_id}\n  ObjectType: {TYPES[typ]}\n  SubType: {sub}\n"
            f"  DrawPriority: {prio}\n  WeaponJoint: {joint}\n  ModelName: {model}\n  AnimationName: '{anim}'\n"
            f"  Flags: {flags}\n  ObjectTargetType: {TARGETS[target]}\n  Padding: {pad}\n  NeoStatus: {neo_status}\n"
            f"  NeoMoveset: {neo_moveset}\n  Weight: {weight!r}\n  SpawnLimiter: {limiter}\n  Page: {page}\n"
            f"  ObjectShadowSize: {SHADOWS[shadow]}\n  ObjectForm: {FORMS[form]}\n  SpawnObject1: {s1}\n"
            f"  SpawnObject2: {s2}\n  SpawnObject3: {s3}\n  SpawnObject4: {s4}\n")


def _effects(data, model, name, out):
    """Sora's own .a.us for this body with playable Roxas's HUD face in it (as make_v2_mod.roxas_player_faces, the
    Python mode's), saved as obj/<name>; and its HD folder, remastered/obj/<name>/: Sora's HD pictures with the face
    slot (the last 1024x512 or 512x1024 one) holding Roxas's HD face. Returns the files written (mod paths)."""
    import make_v2_mod as v2
    src = os.path.join(data, "obj", model + ".a.us")
    if not os.path.exists(src):
        return []
    blob = bytearray(open(src, "rb").read())
    roxas = open(os.path.join(data, "obj", "P_EX110.a.us"), "rb").read()
    faces = {kind: roxas[off:off + size] for _, kind, nm, off, size in v2.bar_items(roxas) if nm == b"face"}
    for _, kind, nm, off, size in v2.bar_items(blob):
        if nm == b"face" and kind in faces and len(faces[kind]) == size:
            blob[off:off + size] = faces[kind]
            if kind == 0x19:   # (v2.PLAYER_FACE_SCALE / _UP: as in the prologue)
                at = off + struct.unpack_from("<I", blob, off + 0x14)[0]
                for g in range(struct.unpack_from("<I", blob, off + 0x10)[0]):
                    l, t, r, b = (round(v * v2.PLAYER_FACE_SCALE) for v in struct.unpack_from("<4i", blob, at + 0x14 * g))
                    struct.pack_into("<4i", blob, at + 0x14 * g, l, t - v2.PLAYER_FACE_UP, r, b - v2.PLAYER_FACE_UP)
    written = [f"obj/{name}"]
    dst = os.path.join(out, "obj", name)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst, "wb") as f:
        f.write(blob)
    rem = os.path.join(data, "remastered", "obj", model + ".a.us")
    hd_roxas = os.path.join(data, "remastered", "obj", "P_EX110.a.us", "-0.dds")
    if os.path.isdir(rem):
        from PIL import Image
        numbered = sorted((t for t in os.listdir(rem) if t.startswith("-") and t.endswith(".dds")), key=lambda t: int(t[1:-4]))
        face = next((t for t in reversed(numbered)
                     if Image.open(os.path.join(rem, t)).size in ((1024, 512), (512, 1024))), None)
        hd_dir = os.path.join(out, "remastered", "obj", name)
        os.makedirs(hd_dir, exist_ok=True)
        for t in numbered:
            pic = hd_roxas if (t == face and os.path.exists(hd_roxas)) else os.path.join(rem, t)
            target = os.path.join(hd_dir, t)
            if not (os.path.exists(target) and os.path.getsize(target) == os.path.getsize(pic)):
                shutil.copyfile(pic, target)
            written.append(f"remastered/obj/{name}/{t}")
    return written


def _repaired(model):
    """A model's bytes (.mdlx) without a mistake five of Roxas Complete's form faces have: the bone list of a part (its
    count, then the bones, -1 between two pieces) goes one entry past its last piece. The game then takes the piece's end
    mark for a bone, writes over its own pointer to the piece and crashes (2026-12-31, the Valor face in tt_event_808).
    None of the game's own models has it. The count is made one less; everything else stays."""
    f = bytearray(model)
    files, = struct.unpack_from("<I", f, 4)
    for k in range(files):
        kind, _, _, start, _ = struct.unpack_from("<HH4sII", f, 16 + 16 * k)
        if kind != 4:   # a model
            continue
        m = start + 0x90
        while True:
            after, = struct.unpack_from("<I", f, m + 12)
            parts, = struct.unpack_from("<H", f, m + 0x1C)
            for s in range(parts):
                tags, bones = struct.unpack_from("<II", f, m + 0x20 + 0x20 * s + 16)
                count, = struct.unpack_from("<I", f, m + bones)
                tag = m + tags
                for bone in struct.unpack_from(f"<{count}i", f, m + bones + 4):
                    tag += 0x20 if bone < 0 else 0x10
                if count > 1 and bone >= 0 and struct.unpack_from("<H", f, tag + 2)[0] != 0x3000:   # not a bone's tag
                    struct.pack_into("<I", f, m + bones, count - 1)
            if not after:
                break
            m += after
    return bytes(f)


def build(openkh, data_kh2, out):
    """Write the twin files and root/roxas_twins.yml under out. Returns (asset lines for mod.yml, how many bodies are
    Roxas Complete's). Raises if the game's table or Roxas Complete isn't there."""
    roxas = os.path.join(openkh, "mods", "kh2", *ROXAS_MOD, "obj")
    if not os.path.isdir(roxas):
        raise FileNotFoundError("Roxas Complete isn't installed")
    rows = read_rows(os.path.join(data_kh2, "00objentry.bin"))
    yml, assets, from_mod = [], [], 0

    def put(src, rel):
        dst = os.path.join(out, *rel.split("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        assets.append(rel)
        with open(src, "rb") as f:
            data = f.read()
        try:
            data = _repaired(data)
        except struct.error:
            pass   # not laid out as we know it: as it is
        if os.path.exists(dst) and os.path.getsize(dst) == len(data):
            with open(dst, "rb") as f:
                if f.read() == data:
                    return
        with open(dst, "wb") as f:
            f.write(data)

    for k, (sora, twin) in enumerate(TWINS):
        model = _name(rows[sora][8:0x28])
        twin_model = model + "_RX"
        yml.append(row_yaml(rows[sora], twin, twin_model))
        mine = os.path.join(roxas, model + ".mdlx")
        put(mine if os.path.exists(mine) else os.path.join(data_kh2, "obj", model + ".mdlx"), f"obj/{twin_model}.mdlx")
        from_mod += os.path.exists(mine)
        if k < BODIES:   # the body's .a. file (effects, HUD face): the DLL asks .a.fm on English games, else .a.us
            for ext in ("a.fm", "a.us"):
                for rel in _effects(data_kh2, model, f"{twin_model}.{ext}", out):
                    assets.append(rel)
    os.makedirs(os.path.join(out, "root"), exist_ok=True)
    with open(os.path.join(out, "root", "roxas_twins.yml"), "w", encoding="utf-8") as f:
        f.write("".join(yml))
    lines = ("- name: 00objentry.bin\n  type: list\n  method: listpatch\n  source:\n"
             "  - name: root/roxas_twins.yml\n    type: objentry\n")
    lines += "".join(f"- name: {rel}\n  method: copy\n{'  platform: pc' + chr(10) if rel.startswith('remastered/') else ''}"
                     f"  source:\n  - name: {rel}\n" for rel in assets)
    return lines, from_mod
