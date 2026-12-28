"""Tiny hardware-breakpoint tracer (like Cheat Engine's "find out what accesses this address").

    python hwbp.py <seconds> <addr>[:len[:rw|w|x]] [more...]

Attaches to KH2 as a debugger (without killing it on detach), puts up to 4 hardware breakpoints on every thread,
and for each hit prints the instruction RVA plus likely return addresses found on the stack (exe .text only).
Detaches after <seconds>. Addresses are absolute hex, or "exe+RVA".
"""
import collections, ctypes, ctypes.wintypes as wt, os, struct, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from memory import GameMemory

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
GAME = "KINGDOM HEARTS II FINAL MIX.exe"
TEXT_LO, TEXT_HI = 0x1000, 0x5773F3 + 0x1000

EXCEPTION_DEBUG_EVENT, CREATE_THREAD_DEBUG_EVENT, CREATE_PROCESS_DEBUG_EVENT = 1, 2, 3
EXIT_THREAD_DEBUG_EVENT, EXIT_PROCESS_DEBUG_EVENT, LOAD_DLL_DEBUG_EVENT = 4, 5, 6
DBG_CONTINUE, DBG_EXCEPTION_NOT_HANDLED = 0x00010002, 0x80010001
EXCEPTION_SINGLE_STEP, EXCEPTION_BREAKPOINT = 0x80000004, 0x80000003
CONTEXT_AMD64, CONTEXT_CONTROL, CONTEXT_INTEGER, CONTEXT_DEBUG_REGISTERS = 0x100000, 0x100001, 0x100002, 0x100010
THREAD_ALL = 0x1FFFFF


class M128(ctypes.Structure):
    _fields_ = [("lo", ctypes.c_uint64), ("hi", ctypes.c_int64)]


class CONTEXT(ctypes.Structure):
    _pack_ = 16
    _fields_ = [(n, ctypes.c_uint64) for n in ("P1Home", "P2Home", "P3Home", "P4Home", "P5Home", "P6Home")] + [
        ("ContextFlags", wt.DWORD), ("MxCsr", wt.DWORD),
        ("SegCs", wt.WORD), ("SegDs", wt.WORD), ("SegEs", wt.WORD), ("SegFs", wt.WORD), ("SegGs", wt.WORD),
        ("SegSs", wt.WORD), ("EFlags", wt.DWORD)] + [(n, ctypes.c_uint64) for n in (
        "Dr0", "Dr1", "Dr2", "Dr3", "Dr6", "Dr7", "Rax", "Rcx", "Rdx", "Rbx", "Rsp", "Rbp", "Rsi", "Rdi",
        "R8", "R9", "R10", "R11", "R12", "R13", "R14", "R15", "Rip")] + [
        ("FltSave", ctypes.c_byte * 512), ("VectorRegister", M128 * 26), ("VectorControl", ctypes.c_uint64),
        ("DebugControl", ctypes.c_uint64), ("LastBranchToRip", ctypes.c_uint64),
        ("LastBranchFromRip", ctypes.c_uint64), ("LastExceptionToRip", ctypes.c_uint64),
        ("LastExceptionFromRip", ctypes.c_uint64)]


class EXCEPTION_RECORD(ctypes.Structure):
    _fields_ = [("ExceptionCode", wt.DWORD), ("ExceptionFlags", wt.DWORD), ("ExceptionRecord", ctypes.c_void_p),
                ("ExceptionAddress", ctypes.c_void_p), ("NumberParameters", wt.DWORD),
                ("ExceptionInformation", ctypes.c_uint64 * 15)]


class DEBUG_EVENT(ctypes.Structure):
    _fields_ = [("dwDebugEventCode", wt.DWORD), ("dwProcessId", wt.DWORD), ("dwThreadId", wt.DWORD),
                ("pad", wt.DWORD), ("u", ctypes.c_byte * 160)]


def ctx_buf():
    raw = ctypes.create_string_buffer(ctypes.sizeof(CONTEXT) + 16)
    addr = (ctypes.addressof(raw) + 15) & ~15
    return raw, CONTEXT.from_address(addr)


def parse(spec, base):
    parts = spec.split(":")
    a = parts[0]
    addr = base + int(a[4:], 16) if a.startswith("exe+") else int(a, 16)
    ln = int(parts[1]) if len(parts) > 1 else 4
    kind = parts[2] if len(parts) > 2 else "rw"
    return addr, ln, {"x": 0, "w": 1, "rw": 3}[kind]


def dr7_for(bps):
    v = 0
    for i, (addr, ln, kind) in enumerate(bps):
        lenbits = {1: 0, 2: 1, 8: 2, 4: 3}[ln] if kind else 0
        v |= 1 << (i * 2)
        v |= (kind | (lenbits << 2)) << (16 + i * 4)
    return v


def set_regs(tid, bps, clear=False):
    h = k32.OpenThread(THREAD_ALL, False, tid)
    if not h:
        return
    raw, c = ctx_buf()
    c.ContextFlags = CONTEXT_DEBUG_REGISTERS
    k32.SuspendThread(h)
    if k32.GetThreadContext(h, ctypes.byref(c)):
        regs = [0, 0, 0, 0]
        for i, (addr, _, _) in enumerate(bps):
            regs[i] = addr
        c.Dr0, c.Dr1, c.Dr2, c.Dr3 = regs if not clear else (0, 0, 0, 0)
        c.Dr7 = 0 if clear else dr7_for(bps)
        c.Dr6 = 0
        k32.SetThreadContext(h, ctypes.byref(c))
    k32.ResumeThread(h)
    k32.CloseHandle(h)


def threads(pid):
    class TE(ctypes.Structure):
        _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ThreadID", wt.DWORD),
                    ("th32OwnerProcessID", wt.DWORD), ("tpBasePri", wt.LONG), ("tpDeltaPri", wt.LONG),
                    ("dwFlags", wt.DWORD)]
    snap = k32.CreateToolhelp32Snapshot(4, 0)
    te = TE(); te.dwSize = ctypes.sizeof(TE)
    out = []
    ok = k32.Thread32First(snap, ctypes.byref(te))
    while ok:
        if te.th32OwnerProcessID == pid:
            out.append(te.th32ThreadID)
        ok = k32.Thread32Next(snap, ctypes.byref(te))
    k32.CloseHandle(snap)
    return out


def main():
    secs = float(sys.argv[1])
    m = GameMemory(GAME)
    base, pid = m.base, m.pid
    bps = [parse(s, base) for s in sys.argv[2:6]]
    k32.DebugSetProcessKillOnExit.argtypes = [wt.BOOL]
    if not k32.DebugActiveProcess(pid):
        print("attach failed", ctypes.get_last_error()); return
    k32.DebugSetProcessKillOnExit(False)
    hits = collections.Counter()
    stacks = {}
    ev = DEBUG_EVENT()
    end = time.time() + secs
    armed = False
    known = set()
    try:
        while time.time() < end:
            if not k32.WaitForDebugEvent(ctypes.byref(ev), 100):
                continue
            status = DBG_CONTINUE
            try:
                code = ev.dwDebugEventCode
                if code == CREATE_THREAD_DEBUG_EVENT or code == CREATE_PROCESS_DEBUG_EVENT:
                    known.add(ev.dwThreadId)
                    if armed:
                        set_regs(ev.dwThreadId, bps)
                elif code == EXCEPTION_DEBUG_EVENT:
                    rec = EXCEPTION_RECORD.from_buffer_copy(bytes(ev.u)[:ctypes.sizeof(EXCEPTION_RECORD)])
                    if rec.ExceptionCode == EXCEPTION_BREAKPOINT and not armed:
                        for t in threads(pid):
                            set_regs(t, bps)
                        armed = True
                        print("armed", [hex(a) for a, _, _ in bps], flush=True)
                    elif rec.ExceptionCode == EXCEPTION_SINGLE_STEP:
                        h = k32.OpenThread(THREAD_ALL, False, ev.dwThreadId)
                        raw, c = ctx_buf()
                        c.ContextFlags = CONTEXT_AMD64 | 0x1F
                        k32.GetThreadContext(h, ctypes.byref(c))
                        rip = c.Rip - base
                        rng = os.environ.get("HWBP_RCX")   # "lo-hi" (hex): only calls with rcx in range, each
                        if rng:                            # (rcx, return address) once
                            lo, hi = (int(x, 16) for x in rng.split("-"))
                            if lo <= (c.Rcx & 0xFFFFFFFF) <= hi or lo <= (c.Rdx & 0xFFFFFFFF) <= hi:
                                ret = struct.unpack("<Q", m.read(c.Rsp, 8))[0] - base
                                key = (c.Rcx & 0xFFFFFFFF, ret, c.Rdx & 0xFFFFFFFF)
                                if key not in stacks:
                                    stacks[key] = 1
                                    print(f"call rcx={key[0]:#x} ret={ret:#x} rdx={c.Rdx:#x} r8={c.R8:#x}", flush=True)
                        elif rip not in stacks:
                            rets = []
                            for chunk in range(0, 0x400, 0x40):
                                try:
                                    st = m.read(c.Rsp + chunk, 0x40)
                                except OSError:
                                    break
                                for o in range(0, len(st), 8):
                                    v = struct.unpack_from("<Q", st, o)[0] - base
                                    if TEXT_LO <= v < TEXT_HI:
                                        rets.append(f"{v:#x}")
                                if len(rets) >= 12:
                                    break
                            regs = f"rcx={c.Rcx:#x} rdx={c.Rdx:#x} r8={c.R8:#x} rsi={c.Rsi:#x} rdi={c.Rdi:#x}"
                            stacks[rip] = (f"dr6={c.Dr6:#x} tid={ev.dwThreadId} {regs}", rets)
                            print(f"hit {rip:#x}  {stacks[rip][0]}\n    stack: {' '.join(rets)}", flush=True)
                        hits[rip] += 1
                        c.Dr6 = 0
                        c.EFlags |= 0x10000   # RF: an execute breakpoint doesn't fire again on the same instruction
                        c.ContextFlags = CONTEXT_DEBUG_REGISTERS | CONTEXT_CONTROL
                        k32.SetThreadContext(h, ctypes.byref(c))
                        k32.CloseHandle(h)
                    else:
                        status = DBG_EXCEPTION_NOT_HANDLED
                        first = struct.unpack_from("<I", bytes(ev.u), ctypes.sizeof(EXCEPTION_RECORD))[0]
                        if rec.ExceptionCode == 0xC0000005 or not first:
                            h = k32.OpenThread(THREAD_ALL, False, ev.dwThreadId)
                            raw, c = ctx_buf()
                            c.ContextFlags = CONTEXT_AMD64 | 0x1F
                            k32.GetThreadContext(h, ctypes.byref(c))
                            k32.CloseHandle(h)
                            rets = []
                            for chunk in range(0, 0x1000, 0x40):   # small reads: stop at the end of the stack
                                try:
                                    st = m.read(c.Rsp + chunk, 0x40)
                                except Exception:
                                    break
                                for o in range(0, len(st), 8):
                                    v = struct.unpack_from("<Q", st, o)[0] - base
                                    if TEXT_LO <= v < TEXT_HI:
                                        rets.append(f"{v:#x}@{chunk + o:#x}")
                                if len(rets) >= 24:
                                    break
                            rets.insert(0, f"rsp={c.Rsp:#x}")
                            at = rec.ExceptionAddress or 0
                            info = [f"{x:#x}" for x in rec.ExceptionInformation[:rec.NumberParameters]]
                            print(f"EXCEPTION {rec.ExceptionCode:#x} first={first} at {at:#x} (exe+{at - base:#x}) "
                                  f"info={info} tid={ev.dwThreadId}\n  rax={c.Rax:#x} rbx={c.Rbx:#x} rcx={c.Rcx:#x} "
                                  f"rdx={c.Rdx:#x} rsi={c.Rsi:#x} rdi={c.Rdi:#x} r8={c.R8:#x} r9={c.R9:#x}\n"
                                  f"  stack: {' '.join(rets)}", flush=True)
                elif code == EXIT_PROCESS_DEBUG_EVENT:
                    print("game exited"); return
            except Exception as exc:   # never leave the game stopped on an event
                print('tracer error:', exc, flush=True)
            k32.ContinueDebugEvent(ev.dwProcessId, ev.dwThreadId, status)
    finally:
        for t in threads(pid):
            set_regs(t, bps, clear=True)
        # drain pending events, then detach
        while k32.WaitForDebugEvent(ctypes.byref(ev), 50):
            k32.ContinueDebugEvent(ev.dwProcessId, ev.dwThreadId, DBG_CONTINUE)
        k32.DebugActiveProcessStop(pid)
        print("detached. hit counts:")
        for rip, n in hits.most_common():
            print(f"  {rip:#x} x{n}")


if __name__ == "__main__":
    main()
