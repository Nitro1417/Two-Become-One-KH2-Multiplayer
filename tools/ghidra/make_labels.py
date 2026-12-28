"""Collect the exe addresses the mod's code names (NAME = 0x..., NAME, NAME2 = 0x..., 0x...) into labels.txt for
ImportKh2Labels.java. Only exe offsets (< the image size); byte strings and sizes are skipped.
    python make_labels.py"""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
IMAGE_SIZE = 0x3000000          # (the exe's image: code + data, ~0x2C00000)
SKIP = re.compile(r"SIZE|STEP|COUNT|ORIGINAL|MAGIC|ACCESS|FLAGS|STATUS|EXCEPTION|DBG|^E_|^C_|TEXT|SHADOW|LIT|DIM|ROW$|MAX$")
LINE = re.compile(r"^([A-Z_][A-Z0-9_]*(?:\s*,\s*[A-Z_][A-Z0-9_]*)*)\s*=\s*([^#\n]+)(#.*)?$")

out = {}
for name in sorted(os.listdir(ROOT)):
    if not name.endswith(".py"):
        continue
    for line in open(os.path.join(ROOT, name), encoding="utf-8"):
        m = LINE.match(line.strip())
        if not m:
            continue
        names = [n.strip() for n in m.group(1).split(",")]
        values = [v.strip() for v in m.group(2).split(",")]
        if len(names) != len(values):
            continue
        comment = (m.group(3) or "").lstrip("# ").strip()
        for n, v in zip(names, values):
            if SKIP.search(n) or not re.fullmatch(r"0x[0-9A-Fa-f]{5,7}", v):
                continue
            off = int(v, 16)
            if 0x1000 <= off < IMAGE_SIZE:
                out.setdefault(off, (f"{name[:-3]}__{n}", f"{name}: {comment}" if comment else name))
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "labels.txt"), "w", encoding="utf-8") as f:
    for off in sorted(out):
        n, c = out[off]
        f.write(f"{off:#x}\t{n}\t{c}\n")
print(len(out), "labels")
