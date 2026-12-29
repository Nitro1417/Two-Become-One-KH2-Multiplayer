"""The downed player's motions (lying 252, getting up 253, getting up at half HP 254) in Sora's motion set.

The game has them only in King Mickey's set (P_EX200.mset), as groups with one motion per character. This puts Sora's
into P_EX100.mset (Roxas uses the same set) and his Keyblade's into W_EX010.mset, at the slots the game looks in
(motion id * 4). Without them a downed player is held in the last frame of the collapse (dll/src/dll/downed.cpp).

Riku in Final Xemnas's fight has his own set, P_EH000_LAST.mset, without a companion's collapse (54) and get-up (55);
their slots are there, empty. His usual set P_EH000.mset (the same skeleton) has both.

Made on each PC at install, from the player's own files: nothing of the game is in our download.

After TCM-Murray's KH2 Coop, tools/make_roxas/Msets.cs (GPL-3.0).
"""
import os
import struct

SLOTS, ANIMATION, GROUP = 839, 17, 20
# file: (bones, {motion: (entry in Mickey's set, which motion of that group)})
TARGETS = {"P_EX100.mset": (0xE4, {252: (1008, 2), 253: (1012, 1), 254: (1016, 1)}),
           "W_EX010.mset": (12, {253: (1012, 5), 254: (1016, 5)})}
RIKU, RIKU_FROM, RIKU_BONES, RIKU_SLOTS = "P_EH000_LAST.mset", "P_EH000.mset", 0xD1, (54 * 4 + 2, 55 * 4 + 2)


def entries(d):
    if d[:4] != b"BAR\x01":
        raise ValueError("not a BAR")
    return [struct.unpack_from("<HH4sII", d, 0x10 + 16 * i) for i in range(struct.unpack_from("<i", d, 4)[0])]


def part(d, e):
    return d[e[3]:e[3] + e[4]]


def bones(animation):
    motion = next((e for e in entries(animation) if e[0] == 9 and e[4] >= 0xA2), None)
    return struct.unpack_from("<H", animation, motion[3] + 0xA0)[0] if motion else 0


def add(own, mickey, want_bones, wanted):
    """`own` (a motion set) with Mickey's motions `wanted` added at their slots."""
    old = entries(own)
    if len(old) != SLOTS:
        raise ValueError(f"{len(old)} entries, not {SLOTS}")
    new = {}
    for motion, (entry, sub) in wanted.items():
        group = entries(mickey)[entry]
        inner = part(mickey, group)
        e = entries(inner)[sub] if group[0] == GROUP else (0,)
        if e[0] != ANIMATION or bones(part(inner, e)) != want_bones:
            raise ValueError(f"motion {motion}: not the expected one in Mickey's set")
        new[motion * 4] = (e[2], part(inner, e))
    count, old_end = max(new) + 1, 0x10 + 16 * SLOTS
    table_end = 0x10 + 16 * count
    table = [(t, dup, name, at + table_end - old_end, size) for t, dup, name, at, size in old]
    empty_at = next(e[3] for e in table if e[2] == b"DUMM")
    body = bytearray(own[old_end:])
    for slot in range(SLOTS, count):
        if slot not in new:
            table.append((ANIMATION, 1, b"DUMM", empty_at, 0))
            continue
        name, data = new[slot]
        body += bytes(-len(body) % 16)
        table.append((ANIMATION, 0, name, table_end + len(body), len(data)))
        body += data
    made = own[:4] + struct.pack("<i", count) + own[8:16] + b"".join(struct.pack("<HH4sII", *e) for e in table) + bytes(body)
    check = entries(made)
    if any(part(made, check[i]) != part(own, old[i]) for i in range(SLOTS)):
        raise ValueError("an old motion changed")
    if any(bones(part(made, check[s])) != want_bones for s in new):
        raise ValueError("a new motion can't be read back")
    return made


def fill(own, source, slots, want_bones):
    """`own` (a motion set) with `source`'s motions in these slots, which are empty in it."""
    old, other = entries(own), entries(source)
    table, body = list(old), bytearray(own)
    for slot in slots:
        data = part(source, other[slot])
        if old[slot][4] or other[slot][0] != ANIMATION or bones(data) != want_bones:
            raise ValueError(f"slot {slot}: not as expected")
        body += bytes(-len(body) % 16)
        table[slot] = (ANIMATION, 0, other[slot][2], len(body), len(data))
        body += data
    for i in slots:
        struct.pack_into("<HH4sII", body, 0x10 + 16 * i, *table[i])
    made = bytes(body)
    check = entries(made)
    if any(part(made, check[i]) != (part(source, other[i]) if i in slots else part(own, old[i])) for i in range(len(old))):
        raise ValueError("a motion changed")
    return made


def build(data_kh2, out, other_mods=()):
    """Write the sets under out/obj; returns the asset lines for mod.yml. Nothing when another enabled mod changes one
    of them (its version stays) or the game's files aren't the expected ones."""
    names = [f"obj/{name}" for name in (*TARGETS, RIKU)]
    if any(os.path.exists(os.path.join(m, *n.split("/"))) for m in other_mods for n in names):
        return ""
    read = lambda name: open(os.path.join(data_kh2, "obj", name), "rb").read()
    mickey = read("P_EX200.mset")
    made = {name: add(read(name), mickey, *want) for name, want in TARGETS.items()}
    made[RIKU] = fill(read(RIKU), read(RIKU_FROM), RIKU_SLOTS, RIKU_BONES)
    os.makedirs(os.path.join(out, "obj"), exist_ok=True)
    for name, data in made.items():
        with open(os.path.join(out, "obj", name), "wb") as f:
            f.write(data)
    return "".join(f"- name: {n}\n  method: copy\n  source:\n  - name: {n}\n" for n in names)
