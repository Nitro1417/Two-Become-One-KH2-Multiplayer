"""Labels for Ghidra from TCM-Murray's VERIFIED_OFFSETS.md (Kingdom-Hearts-II-Coop-Multiplayer, GPL-3.0).

Their addresses are for the same exe as ours (SHA-256 9002b2de...849ed), so they apply as they are. Reads the
'Functions' and 'Globals' tables (address | name in code | what it is), and every exe+0x address
mentioned in the findings, with the titles of the findings that mention it, and writes tab-separated lines
(offset, tcm_<name>, description) for ImportKh2Labels.java. Usage:
    python make_tcm_labels.py <path to VERIFIED_OFFSETS.md> <out file>
"""
import re
import sys

src, out = sys.argv[1], sys.argv[2]
rows, notes, section = {}, {}, None
for line in open(src, encoding="utf-8"):
    if line.startswith("## "):
        section = line[3:].strip()
        continue
    if section and not section[:2] in ("1.", "2."):
        title = re.match(r"\s*- \*\*(.+?)\*\*", line)
        for m in re.finditer(r"exe\+0x([0-9A-Fa-f]{5,})", line):
            notes.setdefault(int(m.group(1), 16), []).append(title.group(1).rstrip(":") if title else section)
        continue
    if not (section and line.startswith("| `exe+0x")):
        continue
    cells = [c.strip() for c in line.strip().strip("|").split("|")]
    addr = int(re.match(r"`exe\+0x([0-9A-Fa-f]+)", cells[0]).group(1), 16)
    names = re.findall(r"`(k\w+|g_\w+|\w+)`", cells[1]) if len(cells) > 1 else []
    if len(cells) > 2 and re.fullmatch(r"`[0-9A-Fa-f ]+`", cells[2]):
        continue  # 'First bytes the DLL checks': same addresses again
    name = "tcm_" + (names[0] if names else "%X" % addr)
    desc = re.sub(r"\s+", " ", (cells[0] + " " + (cells[2] if len(cells) > 2 else "")).replace("`", "")).strip()
    rows.setdefault(addr, (name, desc))
for a, titles in notes.items():
    seen = list(dict.fromkeys(titles))
    extra = "mentioned in: " + "; ".join(seen[:6]) + (" (+%d more)" % (len(seen) - 6) if len(seen) > 6 else "")
    if a in rows:
        rows[a] = (rows[a][0], rows[a][1] + " | " + extra)
    else:
        rows[a] = ("tcm_%X" % a, extra)
with open(out, "w", encoding="utf-8", newline="\n") as f:
    for a in sorted(rows):
        f.write("0x%x\t%s\tTCM-Murray: %s\n" % (a, *rows[a]))
print(len(rows), "labels ->", out)
