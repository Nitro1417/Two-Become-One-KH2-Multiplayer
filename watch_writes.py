"""Find which game code writes to an address (like Cheat Engine's "find out what writes").

Attaches as a debugger for a few seconds, sets a hardware write breakpoint on every thread,
records the instruction and registers on each hit, then removes the breakpoint and detaches.
The game keeps running afterwards.

    python watch_writes.py 0x82b8e8f8 [seconds]
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import os
import struct
import sys
import time
from collections import Counter

from memory import GameMemory, _find_pid

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.OpenThread.restype = wt.HANDLE
k32.CreateToolhelp32Snapshot.restype = wt.HANDLE

TH32CS_SNAPTHREAD = 0x4
THREAD_ALL_ACCESS = 0x1F03FF
CONTEXT_FLAGS = 0x100000 | 0x1 | 0x2 | 0x10  # AMD64: control, integer, debug registers
DBG_CONTINUE = 0x00010002
DBG_EXCEPTION_NOT_HANDLED = 0x80010001
EXCEPTION_DEBUG_EVENT, CREATE_PROCESS_DEBUG_EVENT, LOAD_DLL_DEBUG_EVENT = 1, 3, 6
EXCEPTION_BREAKPOINT, EXCEPTION_SINGLE_STEP = 0x80000003, 0x80000004
STATUS_WX86_BREAKPOINT = 0x4000001F

# Offsets inside the AMD64 CONTEXT structure (1232 bytes, 16-byte aligned).
CTX_SIZE = 1232
OFF_FLAGS = 0x30
OFF_DR = 0x48     # Dr0, Dr1, Dr2, Dr3, Dr6, Dr7
OFF_GPR = 0x78    # Rax Rcx Rdx Rbx Rsp Rbp Rsi Rdi R8..R15
OFF_RIP = 0xF8
OFF_EFLAGS = 0x44
GPR_NAMES = ["rax", "rcx", "rdx", "rbx", "rsp", "rbp", "rsi", "rdi",
             "r8", "r9", "r10", "r11", "r12", "r13", "r14", "r15"]


class THREADENTRY32(ctypes.Structure):
    _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ThreadID", wt.DWORD),
                ("th32OwnerProcessID", wt.DWORD), ("tpBasePri", ctypes.c_long),
                ("tpDeltaPri", ctypes.c_long), ("dwFlags", wt.DWORD)]


class Context:
    """An aligned CONTEXT buffer."""

    def __init__(self):
        self._raw = ctypes.create_string_buffer(CTX_SIZE + 16)
        self.addr = (ctypes.addressof(self._raw) + 15) & ~15

    def get(self, h):
        struct.pack_into("<I", (ctypes.c_char * CTX_SIZE).from_address(self.addr), OFF_FLAGS, CONTEXT_FLAGS)
        return k32.GetThreadContext(h, ctypes.c_void_p(self.addr))

    def set(self, h):
        return k32.SetThreadContext(h, ctypes.c_void_p(self.addr))

    def q(self, off):
        return ctypes.c_uint64.from_address(self.addr + off).value

    def set_q(self, off, v):
        ctypes.c_uint64.from_address(self.addr + off).value = v


def thread_ids(pid):
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0)
    te = THREADENTRY32()
    te.dwSize = ctypes.sizeof(te)
    ids = []
    ok = k32.Thread32First(snap, ctypes.byref(te))
    while ok:
        if te.th32OwnerProcessID == pid:
            ids.append(te.th32ThreadID)
        ok = k32.Thread32Next(snap, ctypes.byref(te))
    k32.CloseHandle(snap)
    return ids


def set_breakpoint(pid, addr, execute=False, access=False):
    """addr=None clears it. Write breakpoints watch 4 bytes; execute ones fire before an instruction runs.
    Returns how many threads were updated."""
    n = 0
    for tid in thread_ids(pid):
        h = k32.OpenThread(THREAD_ALL_ACCESS, False, tid)
        if not h:
            continue
        k32.SuspendThread(h)
        ctx = Context()
        if ctx.get(h):
            if addr is None:
                ctx.set_q(OFF_DR + 5 * 8, 0)
            else:
                # Up to 4 addresses, one per debug register. Execute: RW = LEN = 00;
                # write: RW = 01; access (read or write): RW = 11; LEN = 11 (4 bytes).
                dr7 = 0
                for i, a in enumerate(addr if isinstance(addr, (list, tuple)) else [addr]):
                    ctx.set_q(OFF_DR + 8 * i, a)
                    dr7 |= 1 << (2 * i)
                    if not execute:
                        dr7 |= ((0b11 if access else 0b01) << (16 + 4 * i)) | (0b11 << (18 + 4 * i))
                ctx.set_q(OFF_DR + 5 * 8, dr7)
            ctx.set_q(OFF_DR + 4 * 8, 0)
            n += bool(ctx.set(h))
        k32.ResumeThread(h)
        k32.CloseHandle(h)
    return n


# Create this file to end a watch early (the breakpoints are removed and the debugger detaches cleanly;
# killing the watcher instead would leave breakpoints in the game and crash it).
STOP_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "stop_watch.flag")


def watch(proc_name, addr, seconds, execute=False, on_hit=None, access=False):
    """on_hit(ctx) is called for each hit; return True to stop early."""
    pid = _find_pid(proc_name)
    if not k32.DebugActiveProcess(pid):
        raise OSError(f"DebugActiveProcess failed ({ctypes.get_last_error()}). Try running as administrator.")
    k32.DebugSetProcessKillOnExit(False)  # if this script dies, the game keeps running
    hits = Counter()
    regs_by_rip = {}
    ev = ctypes.create_string_buffer(176)
    armed = False
    deadline = time.time() + seconds + 5
    try:
        while time.time() < deadline:
            if armed and os.path.exists(STOP_FILE):  # early stop: still detaches cleanly below
                os.remove(STOP_FILE)
                arm_end = 0
            if not k32.WaitForDebugEvent(ev, 100):
                if armed and time.time() > arm_end:
                    break
                continue
            code, _, tid = struct.unpack_from("<III", ev, 0)
            status = DBG_CONTINUE
            if code in (CREATE_PROCESS_DEBUG_EVENT, LOAD_DLL_DEBUG_EVENT):
                hfile = struct.unpack_from("<Q", ev, 16)[0]
                if hfile:
                    k32.CloseHandle(wt.HANDLE(hfile))
            elif code == EXCEPTION_DEBUG_EVENT:
                exc = struct.unpack_from("<I", ev, 16)[0]
                if exc in (EXCEPTION_BREAKPOINT, STATUS_WX86_BREAKPOINT) and not armed:
                    # The attach breakpoint: arm the hardware breakpoint now.
                    print(f"Attached. Breakpoint set on {set_breakpoint(pid, addr, execute, access)} threads.")
                    armed, arm_end = True, time.time() + seconds
                elif exc == EXCEPTION_SINGLE_STEP:
                    h = k32.OpenThread(THREAD_ALL_ACCESS, False, tid)
                    ctx = Context()
                    if ctx.get(h):
                        rip = ctx.q(OFF_RIP)
                        hits[rip] += 1
                        if rip not in regs_by_rip:
                            regs_by_rip[rip] = {n: ctx.q(OFF_GPR + 8 * i) for i, n in enumerate(GPR_NAMES)}
                        try:  # (an error here must not skip the rest: an unhandled hit kills the game)
                            stop = on_hit and on_hit(ctx)
                        except Exception as e:
                            print(f"on_hit failed: {e!r}")
                            stop = True
                        if stop:
                            arm_end = 0
                        ctx.set_q(OFF_DR + 4 * 8, 0)  # clear DR6
                        if execute:  # resume flag, so the instruction runs instead of re-triggering
                            ctypes.c_uint32.from_address(ctx.addr + OFF_EFLAGS).value |= 0x10000
                        ctx.set(h)
                    k32.CloseHandle(h)
                else:
                    status = DBG_EXCEPTION_NOT_HANDLED  # the game's own exceptions
            k32.ContinueDebugEvent(*struct.unpack_from("<II", ev, 4), status)
            if armed and time.time() > arm_end:
                break
    finally:
        set_breakpoint(pid, None)
        # Hits already queued would reach the game as unhandled exceptions after we detach and
        # crash it, so swallow every single-step event still in flight before detaching.
        quiet_since = time.time()
        while time.time() - quiet_since < 0.5:
            if not k32.WaitForDebugEvent(ev, 50):
                continue
            quiet_since = time.time()
            code = struct.unpack_from("<I", ev, 0)[0]
            status = DBG_CONTINUE
            if code == EXCEPTION_DEBUG_EVENT:
                exc = struct.unpack_from("<I", ev, 16)[0]
                if exc not in (EXCEPTION_SINGLE_STEP, EXCEPTION_BREAKPOINT, STATUS_WX86_BREAKPOINT):
                    status = DBG_EXCEPTION_NOT_HANDLED
            elif code in (CREATE_PROCESS_DEBUG_EVENT, LOAD_DLL_DEBUG_EVENT):
                hfile = struct.unpack_from("<Q", ev, 16)[0]
                if hfile:
                    k32.CloseHandle(wt.HANDLE(hfile))
            k32.ContinueDebugEvent(*struct.unpack_from("<II", ev, 4), status)
        set_breakpoint(pid, None)  # again, in case a thread started meanwhile
        k32.DebugActiveProcessStop(pid)
        print("Breakpoint removed, detached.")
    return hits, regs_by_rip


def disassemble(mem, rip):
    """Find the instruction that ends at rip (the breakpoint fires after the write)."""
    import capstone

    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    code = mem.read(rip - 64, 96)
    best = None
    for start in range(0, 64):
        insns = list(md.disasm(code[start:], rip - 64 + start))
        ends = [i for i in insns if i.address + i.size == rip]
        if ends:
            best = insns
            break
    if not best:
        return []
    idx = next(n for n, i in enumerate(best) if i.address + i.size == rip)
    return [(i.address, f"{i.mnemonic} {i.op_str}", n == idx) for n, i in enumerate(best[max(0, idx - 12): idx + 3], max(0, idx - 12))]


def main():
    addr = int(sys.argv[1], 16)
    seconds = float(sys.argv[2]) if len(sys.argv) > 2 else 2
    cfg = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")))
    mem = GameMemory(cfg["process_name"])
    hits, regs = watch(cfg["process_name"], addr, seconds)
    if not hits:
        print("No writes seen.")
    for rip, count in hits.most_common():
        print(f"\n== {count} writes from exe+{rip - mem.base:#x} ({rip:#x})")
        for a, text, here in disassemble(mem, rip):
            print(f"  {'>>' if here else '  '} exe+{a - mem.base:#x}  {text}")
        print("   regs:", " ".join(f"{k}={v:#x}" for k, v in regs[rip].items()))


if __name__ == "__main__":
    main()
