"""The "Co-op" tab of the Load screen (save_page.py switches to it with L1 / R1), built from the game's own files
(the OpenKH extract, data/kh2) so no game files have to be shipped:

    python coop_tab.py <data/kh2 folder> <outdir> [--dx 122]

Writes <outdir>/menu/us/save.2ld and <outdir>/remastered/menu/us/save.2ld/US_save_2ld0.png (mod layout);
make_v2_mod.py calls build() for the v2 mods.

The tab is a second copy of the small red "Load" pill under the big LOAD header, placed dx to its right:
 - the pill is the game's: the "load" layout's animation groups 52 / 53 / 54 (in / idle / out) draw sprite groups
   41 (body, tinted red by the animation colour) and 42 (outline); the game draws the pill's text ("Load") itself.
 - the copy: the same sprite groups, drawn by new animations in the header's groups 21 / 22 / 23 (which the Load
   screen plays while it is open), copied from 52 / 53 / 54 and moved dx.
 - its text: "Co-op" made from the game's own system font (msg/us/fontimage.bar), pasted into the empty top right
   of HD texture 0, as one new sprite + a shadow sprite in one new sprite group, faded with the pill.
The 8-bit textures in save.2ld are left alone. The HD textures can be at 4x (1024) or 2x (512): both work.

The layout ("load", type 0x1C) is LAYD with three SEQD sequences back to back; the first is edited in place:
 SEQD: magic, version, then (count, offset) for sprites (0x2C), quads (0x14), sprite groups (4), animations (0x90),
 animation groups (0x24); the records follow each other in that order.
"""
import argparse, os, struct
from PIL import Image

LOAD_ENTRY = ("load", 0x1C)
CELL = (80, 2, 126, 19)              # the text art's cell in the 256x256 texture units
TEXT_SCALE = 0.87                    # the game draws the pill's text at about this scale
TEXT_AT = (-1, 2)                    # the text's top-left in the pill's own coordinates (where the game puts "Load")
HEADER_ANIMS, PILL_ANIMS = (21, 22, 23), (52, 53, 54)
PILL_BODY, PILL_EDGE = 41, 42
TEMPLATE_SPRITE = 22                 # LOAD's text sprite
TEXT_DIM, SHADOW = 0x80909090, 0x60000000
SPRITE, QUAD, GROUP, ANIM, AGROUP = 0x2C, 0x14, 4, 0x90, 0x24

# system font sheet (HD sheet 0 at 4x: 2048 wide, glyph cells 72x96)
CELL_W, CELL_H, GAP = 72, 96, 5      # GAP: px between glyph ink (measured from the game's own 'Load')
TOP, BOTTOM = 24, 92                 # the rows of a cell the glyphs use
GLYPHS = {"C": (0, 16), "L": (0, 25), "-": (1, 24), "o": (4, 24), "p": (4, 25), "a": (4, 10), "d": (4, 13)}

FILES = {"layout": ("menu", "us", "save.2ld"),
         "texture": ("remastered", "menu", "us", "save.2ld", "US_save_2ld0.png"),
         "font": ("remastered", "msg", "us", "fontimage.bar", "US_fontimage_bar0.png")}


# --- the text art -----------------------------------------------------------------------------------------------
def text_art(font_png, text="Co-op"):
    sheet = Image.open(font_png).convert("RGBA")
    f = sheet.width / 2048                                            # the sheet's scale against 4x
    cw, ch, top, bottom, gap = (round(v * f) for v in (CELL_W, CELL_H, TOP, BOTTOM, GAP))
    parts = []
    for c in text:
        r, col = GLYPHS[c]
        g = sheet.crop((col * cw, r * ch + top, (col + 1) * cw, r * ch + bottom))
        left, _, right, _ = g.getchannel("A").point(lambda v: 255 if v > 20 else 0).getbbox()  # the inked columns
        parts.append(g.crop((left, 0, right, g.height)))
    out = Image.new("RGBA", (sum(p.width for p in parts) + gap * (len(parts) - 1), bottom - top), (0, 0, 0, 0))
    x = 0
    for p in parts:
        out.paste(p, (x, 0))
        x += p.width + gap
    return out, f


def texture(tex_png, font_png, out_png):
    """paste the art into the empty cell; returns (art size in texture px, texture scale)"""
    im = Image.open(tex_png).convert("RGBA")
    k = im.width / 256                                                # texture px per layout unit
    art, f = text_art(font_png)
    if abs(f * 4 - k) > 1e-6:                                         # font and texture at different scales
        art = art.resize((round(art.width * k / (4 * f)), round(art.height * k / (4 * f))), Image.LANCZOS)
    x0, y0, x1, y1 = (round(v * k) for v in CELL)
    if im.crop((x0, y0, x1, y1)).getchannel("A").getbbox():
        raise ValueError("the Load texture's free cell isn't empty (a mod already changed it?)")
    at = (x0, y0)
    if at[0] + art.width > x1 or at[1] + art.height > y1:
        raise ValueError(f"the Co-op art {art.size} doesn't fit the cell")
    im.alpha_composite(art, at)
    os.makedirs(os.path.dirname(out_png), exist_ok=True)
    im.save(out_png)
    return art.size, k


# --- the layout ---------------------------------------------------------------------------------------------------
def seqd_tables(s):
    h = struct.unpack_from("<10I", s, 8)
    def rows(n, off, size):
        return [bytearray(s[off + i * size:off + (i + 1) * size]) for i in range(n)]
    return (rows(h[0], h[1], SPRITE), rows(h[2], h[3], QUAD), rows(h[4], h[5], GROUP), rows(h[6], h[7], ANIM),
            rows(h[8], h[9], AGROUP))


def seqd_pack(head, sprites, quads, groups, anims, agroups):
    out, off, counts = bytearray(), 0x30, []
    for rows in (sprites, quads, groups, anims, agroups):
        counts += [len(rows), off]
        off += sum(len(r) for r in rows)
    out += head[:8] + struct.pack("<10I", *counts)
    for rows in (sprites, quads, groups, anims, agroups):
        for r in rows:
            out += r
    return bytes(out)


def edit_seqd(s, dx, art_size, k):
    sprites, quads, groups, anims, agroups = seqd_tables(s)
    l, t, _, _ = CELL
    aw, ah = art_size
    text = bytearray(sprites[TEMPLATE_SPRITE])
    struct.pack_into("<4i", text, 4, l, t, l + -(-aw // round(k)), t + -(-ah // round(k)))
    struct.pack_into("<4I", text, 0x1C, *[TEXT_DIM] * 4)
    shadow = bytearray(text)
    struct.pack_into("<4I", shadow, 0x1C, *[SHADOW] * 4)
    i_text, i_shadow = len(sprites), len(sprites) + 1
    sprites += [text, shadow]
    qw, qh = round(aw / k * TEXT_SCALE), round(ah / k * TEXT_SCALE)
    qx, qy = TEXT_AT
    g_text = len(groups)
    groups.append(bytearray(struct.pack("<2h", len(quads), 2)))
    quads += [bytearray(struct.pack("<5i", qx + 1, qy + 1, qx + 1 + qw, qy + 1 + qh, i_shadow)),
              bytearray(struct.pack("<5i", qx, qy, qx + qw, qy + qh, i_text))]
    # the animations, regrouped: each group's own, plus the pill copies for the header's groups
    by_group = []
    for g in agroups:
        first, count = struct.unpack_from("<2h", g)
        by_group.append([anims[first + i] for i in range(count)])
    for hdr, pill in zip(HEADER_ANIMS, PILL_ANIMS):
        src = {struct.unpack_from("<i", a, 4)[0]: a for a in by_group[pill]}
        end = max(struct.unpack_from("<i", a, 0xC)[0] for a in by_group[hdr]) if hdr == 22 else None
        for sg in (PILL_BODY, PILL_EDGE, g_text):
            a = bytearray(src[PILL_BODY if sg == g_text else sg])
            struct.pack_into("<i", a, 4, sg)
            x0, x1 = struct.unpack_from("<2i", a, 0x10)
            struct.pack_into("<2i", a, 0x10, x0 + dx, x1 + dx)
            if end is not None:
                struct.pack_into("<i", a, 0xC, end)                    # the header's idle group loops over 0..2002
            if sg == g_text:                                           # the text keeps its own colour; fade alpha
                c0, c1 = struct.unpack_from("<2I", a, 0x88)
                struct.pack_into("<2I", a, 0x88, (c0 & 0xFF000000) | 0x808080, (c1 & 0xFF000000) | 0x808080)
            by_group[hdr].append(a)
    anims, n = [], 0
    for g, rows in zip(agroups, by_group):
        struct.pack_into("<2h", g, 0, n, len(rows))
        anims += rows
        n += len(rows)
    return seqd_pack(s, sprites, quads, groups, anims, agroups)


def edit_layd(d, dx, art_size, k):
    n_seq, seq_at = struct.unpack_from("<2I", d, 0x18)
    offs = list(struct.unpack_from(f"<{n_seq}I", d, seq_at))
    ends = offs[1:] + [len(d)]
    seqs = [d[o:e] for o, e in zip(offs, ends)]
    seqs[0] = edit_seqd(seqs[0], dx, art_size, k)
    out, at = bytearray(d[:offs[0]]), []
    for s in seqs:
        at.append(len(out))
        out += s
    struct.pack_into(f"<{n_seq}I", out, seq_at, *at)
    return bytes(out)


# --- the BAR ------------------------------------------------------------------------------------------------------
def bar_entries(data):
    if data[:4] != b"BAR\x01":
        raise ValueError("not a BAR file")
    n, = struct.unpack_from("<i", data, 4)
    for i in range(n):
        typ, _, name, off, size = struct.unpack_from("<HH4sII", data, 0x10 + i * 0x10)
        yield typ, name.rstrip(b"\0").decode(errors="replace"), data[off:off + size]


def write_bar(entries, path):
    """entries: (type, name, data). Aligned like the game's own files: 0x10, type 0x25 (images) 0x40."""
    n = len(entries)
    head = bytearray(b"BAR\x01" + struct.pack("<i", n) + b"\0" * 8)
    off = (0x10 + n * 0x10 + 0xF) & ~0xF
    body = bytearray()
    for typ, name, data in entries:
        body += b"\0" * (-(off + len(body)) % (0x40 if typ == 0x25 else 0x10))
        head += struct.pack("<HH4sII", typ, 0, name.encode().ljust(4, b"\0"), off + len(body), len(data))
        body += data
    body += b"\0" * (-(off + len(body)) % 0x10)
    head += b"\0" * max(0, off - len(head))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "wb").write(bytes(head) + bytes(body))


def build(data, out, dx=122):
    """data: the extracted game (data/kh2). Returns the written files (mod-relative, '/' separated)."""
    src = {k: os.path.join(data, *v) for k, v in FILES.items()}
    for k, p in src.items():
        if not os.path.isfile(p):
            raise FileNotFoundError(p)
    rel_tex, rel_lay = "/".join(FILES["texture"]), "/".join(FILES["layout"])
    art_size, k = texture(src["texture"], src["font"], os.path.join(out, *FILES["texture"]))
    entries = []
    for typ, name, blob in bar_entries(open(src["layout"], "rb").read()):
        if (name, typ) == LOAD_ENTRY:
            blob = edit_layd(blob, dx, art_size, k)
        entries.append((typ, name, blob))
    write_bar(entries, os.path.join(out, *FILES["layout"]))
    return [rel_lay, rel_tex]


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("data"); ap.add_argument("out"); ap.add_argument("--dx", type=int, default=122)
    a = ap.parse_args()
    print("written:", build(a.data, a.out, a.dx))
