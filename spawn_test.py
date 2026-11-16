"""Version 2 research, step 1: put our own Roxas character into one room (instead of borrowing Donald).

Builds the OpenKH mod kh2coop/spawn-test:
  - a new object entry ROXAS_COOP (ObjectId 0x0B00, type NPC for this first test): Roxas Complete's model and a
    small Roxas move set (stand, walk, run, jump, ...) under new file names, so nothing the game has changes;
  - that room's main spawn list (m_00) with a spawn point of his own holding Roxas, standing where the list's
    first character stands (or beside --at).

    python spawn_test.py <OpenKH folder> <room, e.g. tt07> [--at x,y,z] [--reuse [NAME]] [--group m_94] [--capacity N] [--vanilla ID] [--preload] [Roxas Complete mod folder]

--at: stand him 60 units beside this point (e.g. where Sora stands at the room's save point).
--reuse NAME: the game's own NAME.mdlx / NAME.mset instead (default P_EX100, Sora's).
--preload: also make him the room's world's guest in MEMT, so he loads with the party.
--vanilla ID: spawn the game's own object ID unchanged (no new object entry, no files).
--capacity N: add 'Capacity N' to every program of the room's map script.
--group: the spawn list for his spawn point (default m_00; the save point's list, e.g. m_94, is always loaded).

The spawn-point format is OpenKH's (OpenKh.Kh2/Ard/SpawnPoint.cs); OpenKH's spawnpoint method replaces a whole
spawn list from YAML, so the room's own list is exported and Roxas appended.
"""
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile

from trim_mset import trim

# A NEW entry (tests 1-7: 0xB00) hangs the room load once its files must be loaded; the game's own entry 240
# (debug NPC N_ZZ010, placed in no room) loads fine (test 8). So Roxas takes over entry 240 and its file names.
OBJECT_ID = 240
# The game hangs loading a character whose files are new names (test 4: P_EX100_COOP). So borrow the names of
# a debug-world leftover that no room spawns: N_ZZ010.mdlx / .mset (objentry 240, never placed).
MODEL = "N_ZZ010"
SERIAL = 900                # spawn serials in a room are small; keep ours apart
SPAWN_ID = 900              # his own spawn point's Id (the game's are entrance/door numbers and script ids)
TEST_KEEP = set(range(0, 20))   # first test: movement only (stand, walk, run, jump, fall, land, ...)

ENTITY = "<i6fBBhiihhhhBBhiii"          # 0x40
ACTIVATOR = "<hh9fihBBiiii"             # 0x40
HEADER = "<BBhhhhhhhiiiBBBBiii"         # 0x2C
ENTITY_KEYS = ["ObjectId", "PositionX", "PositionY", "PositionZ", "RotationX", "RotationY", "RotationZ",
               "SpawnType", "SpawnArgument", "Serial", "Argument1", "Argument2", "ReactionCommand", "SpawnDelay",
               "Command", "SpawnRange", "Level", "Medal"]
ACTIVATOR_KEYS = ["Shape", "Option", "PositionX", "PositionY", "PositionZ", "ScaleX", "ScaleY", "ScaleZ",
                  "RotationX", "RotationY", "RotationZ", "Flags", "Type", "OnBgGroup", "OffBgGroup"]


def read_spawns(d):
    """A spawn list (BAR entry type 0xC) as dicts, the same fields OpenKH's YAML uses; None if the entry isn't
    one (some rooms, e.g. al08, have other data under the same type) or doesn't parse to its exact end."""
    try:
        out, end = _read_spawns(d)
    except (struct.error, ValueError):
        return None
    return out if end == len(d) else None


def _read_spawns(d):
    if len(d) < 8 or struct.unpack_from("<i", d, 0)[0] != 2 or not 0 <= struct.unpack_from("<i", d, 4)[0] < 256:
        raise ValueError("not a spawn list")
    pos, out = 8, []
    for _ in range(max(0, struct.unpack_from("<i", d, 4)[0])):
        h = struct.unpack_from(HEADER, d, pos)
        pos += 0x2C
        sp = {"Type": h[0], "Flag": h[1], "Id": h[2],
              "Teleport": {"Place": h[12], "Door": h[13], "World": h[14], "Unknown": h[15]},
              "Unk20": h[16], "Unk24": h[17]}
        ents, acts, walks, rets, sigs = h[3:8]
        sp["Entities"] = [dict(zip(ENTITY_KEYS, struct.unpack_from(ENTITY, d, pos + 0x40 * i)[:18]))
                          for i in range(ents)]
        pos += 0x40 * ents
        sp["EventActivators"] = [dict(zip(ACTIVATOR_KEYS, struct.unpack_from(ACTIVATOR, d, pos + 0x40 * i)[:15]))
                                 for i in range(acts)]
        pos += 0x40 * acts
        sp["WalkPath"] = []
        for _ in range(walks):
            serial, count, flag, wid, _ = struct.unpack_from("<hhBBh", d, pos)
            pts = [dict(zip("XYZ", struct.unpack_from("<3f", d, pos + 8 + 12 * k))) for k in range(count)]
            sp["WalkPath"].append({"Serial": serial, "Flag": flag, "Id": wid, "Positions": pts})
            pos += 8 + 12 * count
        sp["ReturnParameters"] = [dict(zip(["Id", "Type", "Rate", "EntryType", "Argument04", "Argument08",
                                            "Argument0c"], struct.unpack_from("<BBBBiii", d, pos + 16 * i)))
                                  for i in range(rets)]
        pos += 16 * rets
        sp["Signals"] = [dict(zip(["SignalId", "Argument", "Action"], struct.unpack_from("<HHB", d, pos + 8 * i)))
                         for i in range(sigs)]
        pos += 8 * sigs
        out.append(sp)
    return out, pos


def yaml_value(v):
    if isinstance(v, float):
        return repr(v)
    return str(v)


def to_yaml(spawns):
    """OpenKH's YAML for a spawn list."""
    lines = []
    for sp in spawns:
        lines.append(f"- Type: {sp['Type']}")
        lines += [f"  Flag: {sp['Flag']}", f"  Id: {sp['Id']}", "  Teleport:"]
        lines += [f"    {k}: {v}" for k, v in sp["Teleport"].items()]
        lines += [f"  Unk20: {sp['Unk20']}", f"  Unk24: {sp['Unk24']}"]
        for key in ("Entities", "EventActivators", "ReturnParameters", "Signals"):
            if not sp[key]:
                lines.append(f"  {key}: []")
                continue
            lines.append(f"  {key}:")
            for item in sp[key]:
                first = True
                for k, v in item.items():
                    lines.append(f"  {'- ' if first else '  '}{k}: {yaml_value(v)}")
                    first = False
        if not sp["WalkPath"]:
            lines.append("  WalkPath: []")
        else:
            lines.append("  WalkPath:")
            for w in sp["WalkPath"]:
                lines += [f"  - Serial: {w['Serial']}", f"    Flag: {w['Flag']}", f"    Id: {w['Id']}"]
                lines.append("    Positions:" if w["Positions"] else "    Positions: []")
                for p in w["Positions"]:
                    lines += [f"    - X: {yaml_value(p['X'])}", f"      Y: {yaml_value(p['Y'])}",
                              f"      Z: {yaml_value(p['Z'])}"]
    return "\n".join(lines) + "\n"


def bar_entries(d):
    for i in range(struct.unpack_from("<i", d, 4)[0]):
        t, _, name, off, size = struct.unpack_from("<HH4sII", d, 16 + 16 * i)
        yield t, name.split(b"\0")[0].decode("ascii", "replace"), d[off:off + size]


def roxas_entity(where, at=None, object_id=OBJECT_ID):
    e = {k: 0 for k in ENTITY_KEYS}
    e.update(ObjectId=object_id, Serial=SERIAL)
    if where:
        e.update(PositionX=where["PositionX"] + 60.0, PositionY=where["PositionY"], PositionZ=where["PositionZ"],
                 RotationY=where["RotationY"])
    if at:
        e.update(PositionX=at[0] + 60.0, PositionY=at[1], PositionZ=at[2])
    for k in ("PositionX", "PositionY", "PositionZ", "RotationX", "RotationY", "RotationZ"):
        e[k] = float(e[k])
    return e


def objentry(model, anim, kind="NPC", object_id=OBJECT_ID, character=0, apdx=False, weight=100,
             shadow="MiddleShadow", neo_status=0):
    # NoApdx (flag bit 0): he has no .a.us. Without it the game asks for <model>.a.us, which doesn't exist, and the
    # room never finishes loading (tests 1, 2, 4-7, 9-11; seen in Panacea's debug log). Sora's files (test 3)
    # have one, and the original entry 240 (test 8) has the flag.
    # character: byte 7 ("WeaponJoint" in OpenKH) is a character's number for the game (exe+0x3B5C10: Sora 1,
    # Donald 2, Goofy 3); a weapon's code looks up its holder's character data by it (exe+0x3D7620), and 0 crashed.
    return f"""{object_id}:
  ObjectId: {object_id}
  ObjectType: {kind}
  SubType: 0
  DrawPriority: 0
  WeaponJoint: {character}
  ModelName: {model}
  AnimationName: '{anim}'
  Flags: {0 if apdx else 1}
  NoApdx: {"false" if apdx else "true"}
  ObjectTargetType: M
  Padding: 0
  NeoStatus: {neo_status}
  NeoMoveset: 0
  Weight: {weight}
  SpawnLimiter: 0
  Page: 0
  ObjectShadowSize: {shadow}
  ObjectForm: Default
  SpawnObject1: 0
  SpawnObject2: 0
  SpawnObject3: 0
  SpawnObject4: 0
"""


def map_script_with_capacity(openkh, blob, capacity):
    """The room's map script (BAR entry 'map', type 0xD) with 'Capacity <n>' at the start of every program.
    Tests 4-6: an extra character whose files aren't already in memory never finished loading (Sora's own
    files did); map programs set no Capacity, battle programs do (38-100), so give the map programs some."""
    tool = os.path.join(openkh, "OpenKh.Command.SpawnScript.exe")
    with tempfile.TemporaryDirectory() as tmp:
        src, txt, out = (os.path.join(tmp, n) for n in ("map.bin", "map.txt", "new.bin"))
        open(src, "wb").write(blob)
        subprocess.run([tool, "decompile", src, "-o", txt], check=True, capture_output=True)
        lines = []
        for line in open(txt).read().splitlines():
            if line.startswith("Capacity "):
                continue
            lines.append(line)
            if re.match(r"Program 0x[0-9A-Fa-f]+$", line):
                lines.append(f"Capacity {capacity}")
        open(txt, "w").write("\n".join(lines) + "\n")
        subprocess.run([tool, "compile", txt, "-o", out], check=True, capture_output=True)
        return open(out, "rb").read()


WORLDS = "zz es tt di hb bb he al mu po lk lm dc wi nm wm ca tr eh".split()


def memt_with_guest(data, world, object_id):
    """03system.bin's MEMT (the characters each world preloads into the party's memory: Sora, Donald, Goofy, the
    world's guest, Drive forms, ...) with object_id as the guest of `world`. A spawned character whose files
    aren't already in memory must fit the room's spare memory (~300 KB: tests 3-10); a preloaded one doesn't.
    Entry layout (Final Mix, 52 bytes): world, story flag, negated flag, area, pad, player size, friend size,
    18 member object IDs; 0 = the default entry's member (entry 0: Sora, Donald, Goofy, Riku)."""
    d = open(os.path.join(data, "03system.bin"), "rb").read()
    memt = next(b for t, n, b in bar_entries(d) if n == "memt")
    out = bytearray(memt)
    w = WORLDS.index(world)
    for i in range(struct.unpack_from("<i", memt, 4)[0]):
        at = 8 + 52 * i
        wid, flag, neg = struct.unpack_from("<hhh", memt, at)
        if wid == w and flag == 0 and neg == 0:
            struct.pack_into("<ii", out, at + 8, 0x419A00, 0x20CD00)   # Halloween Town's sizes (it has a guest)
            struct.pack_into("<h", out, at + 16 + 2 * 3, object_id)    # member 3 = the world's guest
            return bytes(out)
    raise SystemExit(f"No plain MEMT entry for world {world}")


def build(openkh, room, roxas_mod=None, at=None, reuse=False, group="m_00", capacity=None, vanilla=None,
          preload=False):
    data = os.path.join(openkh, "data", "kh2")
    ard = os.path.join(data, "ard", "us", f"{room}.ard")
    if not os.path.isfile(ard):
        raise SystemExit(f"No room file {ard}")
    out = os.path.join(openkh, "mods", "kh2", "kh2coop", "spawn-test")
    shutil.rmtree(out, ignore_errors=True)
    for sub in ("obj", "spawn", "root"):
        os.makedirs(os.path.join(out, sub))

    # --reuse: Sora's own files (already loaded), to tell a problem with new files from one with the spawn itself
    # (tests 1 and 2 with new files: the room never finished loading).
    if reuse:
        name = reuse if isinstance(reuse, str) else "P_EX100"
        model_name, anim_name, mset = name, f"{name}.mset", b""
    else:
        # A move set that must be loaded fresh hangs the room load (tests 6 and 9; test 8 with no move set and
        # test 3 with Sora's, already in memory, loaded). Roxas Complete is rigged on Sora's skeleton, so he
        # uses Sora's own move set, which is always in memory: every Sora animation, nothing new to load.
        model_name, anim_name = MODEL, "P_EX100.mset"
        model = os.path.join(roxas_mod or os.path.join(openkh, "mods", "kh2", "GeminiHero", "Roxas-Complete-OpenKH"),
                             "obj", "P_EX100.mdlx")
        if not os.path.isfile(model):
            raise SystemExit(f"No Roxas model at {model}")
        shutil.copyfile(model, os.path.join(out, "obj", f"{MODEL}.mdlx"))
        sora = open(os.path.join(data, "obj", "P_EX100.mset"), "rb").read()
        mset = trim(sora, TEST_KEEP)
        open(os.path.join(out, "obj", f"{MODEL}.mset"), "wb").write(mset)
    open(os.path.join(out, "root", "objentry.yml"), "w").write(objentry(model_name, anim_name))

    # Test 1 put him into every m_XX list as a 4th character of an entrance spawn point (beside the PLAYER /
    # FRIEND_1 / FRIEND_2 party placeholders): the room never finished loading. Now: m_00 only, in a spawn point of
    # his own, set up like the game's plain NPC spawns (e.g. bb08 e_02: spawn type 0, no commands).
    groups = []
    for t, name, blob in bar_entries(open(ard, "rb").read()):
        if t != 0xC or name != group:
            continue
        spawns = read_spawns(blob)
        if not spawns:
            continue
        where = next((e for sp in spawns for e in sp["Entities"]), None)
        spawns.append({"Type": 1, "Flag": 0, "Id": SPAWN_ID,
                       "Teleport": {"Place": 0, "Door": 0, "World": 0, "Unknown": 0}, "Unk20": 0, "Unk24": 0,
                       "Entities": [roxas_entity(where, at, vanilla or OBJECT_ID)], "EventActivators": [], "WalkPath": [],
                       "ReturnParameters": [], "Signals": []})
        open(os.path.join(out, "spawn", f"{name}.yml"), "w").write(to_yaml(spawns))
        groups.append(name)
    if preload:
        os.makedirs(os.path.join(out, "system"))
        open(os.path.join(out, "system", "memt.bin"), "wb").write(
            memt_with_guest(data, room[:2], vanilla or OBJECT_ID))
    if capacity:
        os.makedirs(os.path.join(out, "script"))
        blob = next(b for t, n, b in bar_entries(open(ard, "rb").read()) if t == 0xD and n == "map")
        open(os.path.join(out, "script", "map.bin"), "wb").write(map_script_with_capacity(openkh, blob, capacity))
    if not groups:
        raise SystemExit(f"{room} has no map spawn lists")

    text = ("title: KH2 co-op v2 test (spawned Roxas)\noriginalAuthor: kh2coop\n"
            f"description: Research test - one extra Roxas character in {room}.\nassets:\n")
    if not vanilla:
        text += ("- name: 00objentry.bin\n  type: list\n  method: listpatch\n  source:\n"
                 "  - name: root/objentry.yml\n    type: objentry\n")
    for ext in () if reuse or vanilla else ("mdlx",):
        text += f"- name: obj/{MODEL}.{ext}\n  method: copy\n  source:\n  - name: obj/{MODEL}.{ext}\n"
    text += f"- name: ard/us/{room}.ard\n  method: binarc\n  source:\n"
    for g in groups:
        text += f"  - name: {g}\n    type: areadataspawn\n    method: spawnpoint\n    source:\n    - name: spawn/{g}.yml\n"
    if capacity:
        text += "  - name: map\n    type: areadatascript\n    method: copy\n    source:\n    - name: script/map.bin\n"
    if preload:
        text += ("- name: 03system.bin\n  method: binarc\n  source:\n  - name: memt\n    type: list\n"
                 "    method: copy\n    source:\n    - name: system/memt.bin\n")
    open(os.path.join(out, "mod.yml"), "w").write(text)
    print(f"Built {out}: Roxas (object {OBJECT_ID:#x}) in {room} groups {', '.join(groups)}; "
          f"move set {len(mset):,} bytes")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    args, at = sys.argv[1:], None
    if "--at" in args:
        i = args.index("--at")
        at = tuple(float(v) for v in args[i + 1].split(","))
        del args[i:i + 2]
    preload = "--preload" in args
    args = [x for x in args if x != "--preload"]
    vanilla = None
    if "--vanilla" in args:
        i = args.index("--vanilla")
        vanilla = int(args[i + 1], 0)
        del args[i:i + 2]
    capacity = None
    if "--capacity" in args:
        i = args.index("--capacity")
        capacity = int(args[i + 1])
        del args[i:i + 2]
    group = "m_00"
    if "--group" in args:
        i = args.index("--group")
        group = args[i + 1]
        del args[i:i + 2]
    reuse = False
    if "--reuse" in args:
        i = args.index("--reuse")
        reuse = args[i + 1] if i + 1 < len(args) and not args[i + 1].startswith("-") and "/" not in args[i + 1]             and "\\" not in args[i + 1] else True
        del args[i:i + (2 if isinstance(reuse, str) else 1)]
    build(*args[:3], at=at, reuse=reuse, group=group, capacity=capacity, vanilla=vanilla, preload=preload)
