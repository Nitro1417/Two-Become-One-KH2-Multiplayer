"""Find instructions in .text that use a 32-bit immediate.  python imm.py <hex value> [<hex value>...]"""
import struct, sys
from kh2re import Image, BASE

img = Image()
_, va, vs, _, _ = img.text
t = bytes(img.mem[va:va + vs])
for v in (int(a, 16) for a in sys.argv[1:]):
    pat = struct.pack("<I", v)
    i = t.find(pat)
    while i >= 0:
        for back in range(1, 8):
            start = va + i - back
            ins = next(img.cs.disasm(bytes(img.mem[start:start + 16]), BASE + start, 1), None)
            if ins and start + ins.size >= va + i + 4 and hex(v) in ins.op_str:
                f = img.func_of(start)
                print(f"{start:#x}  {ins.mnemonic:6} {ins.op_str:40} func {f[0]:#x}" if f else f"{start:#x}  {ins.mnemonic} {ins.op_str}")
                break
        i = t.find(pat, i + 1)
