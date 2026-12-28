"""IDAPython: name the addresses the KH2 co-op mod knows (same input as tools/ghidra/ImportKh2Labels.java).

Each labels file has tab-separated lines: exe offset, name, comment. ../ghidra/labels.txt is ours (make_labels.py);
another file (e.g. tcm_labels.txt from ../ghidra/make_tcm_labels.py, TCM-Murray's VERIFIED_OFFSETS.md) adds theirs.
Our names win: where we named an address, another source's name goes into the comment instead.
Run: idat -A -S"import_labels.py <labels file> [<labels file> ...]" KH2FM.i64   (files in order, ours last)
"""
import os

import ida_auto
import ida_bytes
import ida_funcs
import ida_kernwin
import ida_name
import ida_nalt
import ida_pro
import idc

HERE = os.path.dirname(os.path.abspath(__file__))
files = idc.ARGV[1:] or [os.path.join(HERE, "..", "ghidra", "labels.txt")]
ida_auto.auto_wait()
base = ida_nalt.get_imagebase()
ours = set()   # addresses one of our own files named
named = commented = 0
for path in files:
    theirs = os.path.basename(path).startswith("tcm")
    for line in open(path, encoding="utf-8"):
        p = line.rstrip("\n").split("\t", 2)
        if len(p) < 2:
            continue
        ea = base + int(p[0], 16)
        name, comment = p[1], (p[2] if len(p) > 2 else "")
        if not theirs:
            ours.add(ea)
        cur = ida_name.get_name(ea)
        if theirs and ea in ours:
            comment = f"{name}: {comment}"
        elif ida_name.set_name(ea, name, ida_name.SN_NOWARN | ida_name.SN_NOCHECK | ida_name.SN_FORCE):
            named += 1
        if comment:
            add = comment if comment.startswith("TCM-Murray") or theirs else "kh2coop: " + comment
            f = ida_funcs.get_func(ea)
            if f and f.start_ea == ea:
                old = idc.get_func_cmt(ea, 1) or ""
                if add not in old:
                    idc.set_func_cmt(ea, (old + "\n" + add).strip(), 1)
            else:
                old = ida_bytes.get_cmt(ea, 1) or ""
                if add not in old:
                    ida_bytes.set_cmt(ea, (old + "\n" + add).strip(), 1)
            commented += 1
print(f"KH2 labels: {named} named, {commented} comments, from {', '.join(map(os.path.basename, files))}")
if ida_kernwin.cvar.batch:
    ida_pro.qexit(0)
