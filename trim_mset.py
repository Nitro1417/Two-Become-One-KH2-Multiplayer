"""Make a smaller copy of a move set (.mset BAR archive) that keeps only chosen animation indices.

KH2 silently falls back to the original file when a party member's move set is too big (Sora's 2.6 MB set
was ignored for Donald's slot, Roxas's 1.1 MB set loaded), so the co-op partner gets a trimmed copy of
Sora's moves. Every entry keeps its position (animation ID = entry number = index * 4 + variant); dropped
entries become the game's own empty placeholders ("DUMM", size 0), like the original file uses.

    python trim_mset.py <in.mset> <out.mset> [max bytes] [--like <original.mset>] [--forms <obj folder>]

--like: also keep every animation ID (exact variant) that file has, e.g. Donald's own P_EX020.mset. The game
expects a party member to have those: the pause menu waits for "stand" variant 0 (ID 0), and the menu crashed
when only another variant was kept. Beast's 1.52 MB move set loads in the same party slot; bigger is untested.
--forms: also add the Drive form attacks listed in form_moves.py, from the form move sets in that folder.
"""
from __future__ import annotations

import struct
import sys

KEEP = (list(range(0, 20))            # movement: stand, walk, run, jump, fall, land, ...
        + [181, 182, 183]             # attacks (184 dropped for space; anim_hook falls back to 182/181)
        + [165, 166]                  # ground combo finisher (the combo itself, 151-153, comes with --like)
        + list(range(56, 74))        # spell casting (ground and air; 9 unique animations, ~385 KB)
        + [161, 162, 163, 164, 167, 169, 170, 171]  # ability attacks on the ground (A31x)
        + [172, 193, 196, 197]       # ability attacks in the air (A34x: Horizontal Slash and co.)
        + [40]                       # A212
        + list(range(201, 210))       # glide, dodge roll
        + [191, 192, 194])            # air combo
ALIGN = 16


KEEP_FRAME_TRIGGERS = {14, 19}  # 14 = shout (voice table situation), 19 = sound effect (e.g. a swing)


def strip_triggers(motion: bytes, keep=KEEP_FRAME_TRIGGERS) -> bytes:
    """An animation entry is a small BAR: part type 0x9 = the motion, type 0x10 = its triggers. Range triggers
    (hitboxes, invincibility, states) and most frame triggers expect the player, and a stand-in shouldn't hit or
    dodge (enemy damage is synced separately), so drop them. Keep the frame triggers in KEEP_FRAME_TRIGGERS, so
    the partner still shouts and swings audibly. Trigger block: [range count, frame count, u16 offset of the
    frame triggers], range triggers (start, end, type, n, n x i16), frame triggers (frame, type, n, n x i16).
    The block keeps its size (zero padded), so nothing else moves."""
    if motion[:4] != b"BAR\x01":
        return motion
    out = bytearray(motion)
    for j in range(struct.unpack_from("<i", motion, 4)[0]):
        t, _, _, off, size = struct.unpack_from("<HH4sII", motion, 16 + 16 * j)
        if t != 0x10 or size < 4:
            continue
        block = motion[off:off + size]
        frames, kept = struct.unpack_from("<H", block, 2)[0], []
        try:
            pos = frames
            for _ in range(block[1]):
                frame, typ, n = struct.unpack_from("<hBB", block, pos)
                entry = block[pos:pos + 4 + 2 * n]
                pos += 4 + 2 * n
                if typ in keep:
                    kept.append(entry)
        except struct.error:
            kept = []  # not the layout we expect: drop everything, as before
        new = bytes([0, len(kept)]) + struct.pack("<H", 4) + b"".join(kept)
        if len(new) > size:
            new = bytes(4)
        out[off:off + size] = new + bytes(size - len(new))
    return bytes(out)


def present_ids(data: bytes):
    count = struct.unpack_from("<i", data, 4)[0]
    out = set()
    for i in range(count):
        _, _, name, _, size = struct.unpack_from("<HH4sII", data, 16 + 16 * i)
        if size and name != b"DUMM":
            out.add(i)
    return out


def form_extras(obj_dir: str):
    """{entry number: (entry fields, animation bytes)} for the Drive form moves in form_moves.py: each form
    move's smallest variant, put at variant 0 of its slot."""
    import os
    from form_moves import FORM_FILES, FORM_MOVES
    out = {}
    for form, moves in FORM_MOVES.items():
        data = open(os.path.join(obj_dir, FORM_FILES[form]), "rb").read()
        count = struct.unpack_from("<i", data, 4)[0]
        for move, slot in moves.items():
            best = None
            for i in range(4 * move, min(4 * move + 4, count)):
                t, dup, name, off, size = struct.unpack_from("<HH4sII", data, 16 + 16 * i)
                if size and name != b"DUMM" and (best is None or size < best[4]):
                    best = (t, dup, name, off, size)
            if best:
                out[4 * slot] = (best, data[best[3]:best[3] + best[4]])
    return out


def trim(src: bytes, keep, ids=(), extras=None) -> bytes:
    count = struct.unpack_from("<i", src, 4)[0]
    header = src[:16]
    entries = [list(struct.unpack_from("<HH4sII", src, 16 + 16 * i)) for i in range(count)]
    data = bytearray()
    start = 16 + 16 * count
    start += -start % ALIGN
    placed = {}  # original offset -> new offset (entries can share data)
    # Keep one variant per index (the smallest): the game tries the 4 variants in turn and uses any that exists.
    chosen = {}
    for i, (t, dup, name, off, size) in enumerate(entries):
        if size and name != b"DUMM" and i // 4 in keep:
            if i // 4 not in chosen or size < entries[chosen[i // 4]][4]:
                chosen[i // 4] = i
    chosen = set(chosen.values()) | (set(ids) & present_ids(src))
    for i, e in enumerate(entries):
        t, dup, name, off, size = e
        if i in chosen:
            if off not in placed:
                placed[off] = start + len(data)
                data += strip_triggers(src[off:off + size])
                data += bytes(-len(data) % ALIGN)
            e[3] = placed[off]
        elif extras and i in extras:
            (t, dup, name, _, size), blob = extras[i]
            e[:] = [t, dup, name, start + len(data), size]
            data += strip_triggers(blob)
            data += bytes(-len(data) % ALIGN)
        else:
            e[2], e[4] = b"DUMM", 0
    first = start if data else 0
    for e in entries:
        if e[2] == b"DUMM":
            e[3] = first  # placeholders point at real data with size 0, as in the original file
    out = bytearray(header)
    for e in entries:
        out += struct.pack("<HH4sII", *e)
    out += bytes(start - len(out))
    out += data
    return bytes(out)


def main():
    args = sys.argv[1:]
    ids = set()
    if "--like" in args:
        i = args.index("--like")
        ids = present_ids(open(args[i + 1], "rb").read())
        del args[i:i + 2]
    extras = None
    if "--forms" in args:
        i = args.index("--forms")
        extras = form_extras(args[i + 1])
        del args[i:i + 2]
    src = open(args[0], "rb").read()
    limit = int(args[2]) if len(args) > 2 else 1_522_352
    out = trim(src, set(KEEP), ids, extras)
    open(args[1], "wb").write(out)
    kept = sorted({i // 4 for i in range(struct.unpack_from("<i", out, 4)[0])
                   if struct.unpack_from("<HH4sII", out, 16 + 16 * i)[4]})
    print(f"{len(src):,} -> {len(out):,} bytes ({'OK' if len(out) <= limit else 'TOO BIG'} for limit {limit:,})")
    print("indices kept:", kept)


if __name__ == "__main__":
    main()
