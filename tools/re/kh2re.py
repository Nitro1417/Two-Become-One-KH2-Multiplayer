"""Static reverse-engineering helpers for KH2FM PC (the Steam exe): load the image, find RIP-relative references,
disassemble functions. Used to map the save/load menu (multiplayer save page, title-menu Multiplayer option).

    python kh2re.py xref 0x716506            code that points at an RVA (lea/mov rip-relative)
    python kh2re.py dis 0x123456 [count]     disassemble at an RVA
    python kh2re.py str "text"               find an ASCII / UTF-16 string, print its RVA
    python kh2re.py func 0x123456            find the start of the function containing an RVA (via .pdata)
"""
import os, re, struct, sys
import capstone

EXE = r"c:\program files (x86)\steam\steamapps\common\KINGDOM HEARTS -HD 1.5+2.5 ReMIX-\KINGDOM HEARTS II FINAL MIX.exe"
BASE = 0x140000000


class Image:
    def __init__(self, path=EXE):
        d = open(path, "rb").read()
        pe = struct.unpack_from("<I", d, 0x3C)[0]
        n = struct.unpack_from("<H", d, pe + 6)[0]
        opt = struct.unpack_from("<H", d, pe + 20)[0]
        self.secs = []
        size = 0
        for i in range(n):
            name, vs, va, rs, ra = struct.unpack_from("<8sIIII", d, pe + 24 + opt + i * 40)
            self.secs.append((name.rstrip(b"\0").decode(), va, vs, ra, rs))
            size = max(size, va + vs)
        self.mem = bytearray(size)
        for name, va, vs, ra, rs in self.secs:
            self.mem[va:va + min(vs, rs)] = d[ra:ra + min(vs, rs)]
        self.text = next(s for s in self.secs if s[0] == ".text")
        pdata = next(s for s in self.secs if s[0] == ".pdata")
        self.funcs = sorted(struct.unpack_from("<II", self.mem, pdata[1] + i * 12)
                            for i in range(pdata[2] // 12))
        self.cs = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
        self.cs.detail = True

    def section(self, rva):
        for s in self.secs:
            if s[1] <= rva < s[1] + s[2]:
                return s[0]

    def func_of(self, rva):
        import bisect
        i = bisect.bisect_right(self.funcs, (rva, 0xFFFFFFFF)) - 1
        if i >= 0 and self.funcs[i][0] <= rva < self.funcs[i][1]:
            return self.funcs[i]
        return None

    def xrefs(self, lo, hi=None):
        """Instructions in .text with a RIP-relative operand landing in [lo, hi). Fast byte scan for the disp32,
        then confirmed by disassembling the candidate instruction."""
        hi = hi or lo + 1
        _, va, vs, _, _ = self.text
        out = []
        t = bytes(self.mem[va:va + vs])
        for i in range(0, len(t) - 4):
            disp = struct.unpack_from("<i", t, i)[0]
            # the disp32 ends the instruction or is followed by an imm (up to 4 bytes)
            for tail in (0, 1, 2, 4):
                tgt = va + i + 4 + tail + disp
                if lo <= tgt < hi:
                    for back in range(1, 8):
                        start = va + i - back
                        ins = next(self.cs.disasm(bytes(self.mem[start:start + 16]), BASE + start, 1), None)
                        if ins and ins.size == back + 4 + tail and "rip" in ins.op_str:
                            out.append((start, ins.mnemonic, ins.op_str, tgt))
                            break
        return sorted(set(out))

    def callers(self, target):
        """Direct call/jmp rel32 instructions to target (E8/E9)."""
        _, va, vs, _, _ = self.text
        t = bytes(self.mem[va:va + vs])
        out = []
        for op in (b"\xe8", b"\xe9"):
            for m in re.finditer(re.escape(op), t):
                i = m.start()
                if i + 5 <= len(t) and va + i + 5 + struct.unpack_from("<i", t, i + 1)[0] == target:
                    out.append((va + i, "call" if op == b"\xe8" else "jmp"))
        return sorted(out)

    def dis(self, rva, count=40):
        code = bytes(self.mem[rva:rva + count * 15])
        res = []
        for ins in self.cs.disasm(code, BASE + rva):
            note = ""
            m = re.search(r"\[rip ([+-]) 0x([0-9a-f]+)\]", ins.op_str)
            if m:
                tgt = ins.address + ins.size + (1 if m.group(1) == "+" else -1) * int(m.group(2), 16) - BASE
                note = f"   ; -> {tgt:#x} {self.section(tgt)} {self.peek(tgt)}"
            elif ins.mnemonic in ("call", "jmp") and ins.op_str.startswith("0x"):
                note = f"   ; -> {int(ins.op_str, 16) - BASE:#x}"
            res.append(f"{ins.address - BASE:#08x}: {ins.mnemonic:6} {ins.op_str}{note}")
            if len(res) >= count:
                break
        return res

    def peek(self, rva):
        b = bytes(self.mem[rva:rva + 48])
        s = b.split(b"\0")[0]
        if len(s) >= 4 and all(32 <= c < 127 for c in s):
            return repr(s.decode())
        return ""

    def find_str(self, text):
        hits = []
        for enc in ("ascii", "utf-16-le"):
            for m in re.finditer(re.escape(text.encode(enc)), self.mem):
                hits.append((m.start(), enc, self.section(m.start())))
        return hits


if __name__ == "__main__":
    img = Image()
    cmd = sys.argv[1]
    if cmd == "xref":
        lo = int(sys.argv[2], 16)
        hi = int(sys.argv[3], 16) if len(sys.argv) > 3 else lo + 1
        for start, mn, op, tgt in img.xrefs(lo, hi):
            f = img.func_of(start)
            print(f"{start:#x} {mn} {op}  -> {tgt:#x}   func {f[0]:#x}" if f else f"{start:#x} {mn} {op} -> {tgt:#x}")
    elif cmd == "dis":
        print("\n".join(img.dis(int(sys.argv[2], 16), int(sys.argv[3]) if len(sys.argv) > 3 else 40)))
    elif cmd == "str":
        for h in img.find_str(sys.argv[2]):
            print(f"{h[0]:#x} {h[1]} {h[2]}")
    elif cmd == "callers":
        for a, kind in img.callers(int(sys.argv[2], 16)):
            f = img.func_of(a)
            print(f"{a:#x} {kind}   func {f[0]:#x}" if f else f"{a:#x} {kind}")
    elif cmd == "func":
        f = img.func_of(int(sys.argv[2], 16))
        print(f"{f[0]:#x}-{f[1]:#x}" if f else "none")
