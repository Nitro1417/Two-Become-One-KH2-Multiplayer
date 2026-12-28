"""IDAPython: decompile functions with Hex-Rays and write the C to decompiled.txt next to this script.

Run: idat -A -S"decompile.py 0x3C2240 0x3C12F0" KH2FM.i64   (exe offsets; a function containing it is taken)
Add 'callers' after an offset (0x3C2240:callers) to also list who calls it.
"""
import os

import ida_auto
import ida_funcs
import ida_hexrays
import ida_kernwin
import ida_nalt
import ida_name
import ida_pro
import idautils
import idc

HERE = os.path.dirname(os.path.abspath(__file__))
ida_auto.auto_wait()
base = ida_nalt.get_imagebase()
out = []
if not ida_hexrays.init_hexrays_plugin():
    out.append("// Hex-Rays decompiler not available")
for arg in idc.ARGV[1:]:
    off, _, extra = arg.partition(":")
    ea = base + int(off, 16)
    f = ida_funcs.get_func(ea)
    if not f:
        out.append(f"// ---- exe+{int(off, 16):x}: no function there\n")
        continue
    name = ida_name.get_name(f.start_ea)
    out.append(f"// ---- exe+{f.start_ea - base:x} {name}")
    if extra == "callers":
        for x in idautils.CodeRefsTo(f.start_ea, 0):
            c = ida_funcs.get_func(x)
            out.append(f"//   called from exe+{x - base:x} in {ida_name.get_name(c.start_ea) if c else '?'}")
    try:
        out.append(str(ida_hexrays.decompile(f.start_ea)) + "\n")
    except ida_hexrays.DecompilationFailure as e:
        out.append(f"// decompile failed: {e}\n")
with open(os.path.join(HERE, "decompiled.txt"), "w", encoding="utf-8") as fh:
    fh.write("\n".join(out))
print("decompiled ->", os.path.join(HERE, "decompiled.txt"))
if ida_kernwin.cvar.batch:
    ida_pro.qexit(0)
