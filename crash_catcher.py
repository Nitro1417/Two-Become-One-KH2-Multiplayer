"""Attach to KH2 as a debugger that only listens for crashes (access violations).

No breakpoints. When the game reads or writes invalid memory, records the faulting instruction,
registers, the code around it and likely callers to crash_report.json (flushed immediately),
then lets the game handle it as it normally would. Stops on Ctrl+C or when the game exits.
"""
import ctypes
import ctypes.wintypes as wt
import json
import os
import struct
import time

from memory import GameMemory, _find_pid
from watch_writes import (CREATE_PROCESS_DEBUG_EVENT, DBG_CONTINUE, DBG_EXCEPTION_NOT_HANDLED,
                          EXCEPTION_BREAKPOINT, EXCEPTION_DEBUG_EVENT, GPR_NAMES, STATUS_WX86_BREAKPOINT, LOAD_DLL_DEBUG_EVENT, OFF_GPR, OFF_RIP,
                          THREAD_ALL_ACCESS, Context, k32)

HERE = os.path.dirname(os.path.abspath(__file__))
REPORT = os.path.join(HERE, "crash_report.json")
EXIT_PROCESS_DEBUG_EVENT = 5
ACCESS_VIOLATION = 0xC0000005
# Exceptions programs raise and handle as a matter of course: C++ throw, debug output, thread names.
ROUTINE = {0xE06D7363, 0x40010006, 0x4001000A, 0x406D1388}


def characters_near(mem, regs, rsp):
    """Characters a crash was handling: values in the registers and the stack that are a character's start or its
    +0x910 block, each with its object entry (+0x914), the entry record it builds from (+0x918: id, model name) and
    the file group at +0x910."""
    from anim_hook import ARENA
    lo, hi = mem.base + ARENA[0], mem.base + ARENA[1] + 0x200000
    values = [int(v, 16) for v in regs.values()]
    try:
        values += list(struct.unpack("<256Q", mem.read(rsp, 0x800)))
    except OSError:
        pass
    out, seen = [], set()
    for v in values:
        for obj in (v, v - 0x910):
            if not lo <= obj < hi or obj in seen:
                continue
            seen.add(obj)
            try:
                group, entry = struct.unpack("<IH", mem.read(obj + 0x910, 6))
                record = struct.unpack("<Q", mem.read(obj + 0x918, 8))[0]
                if not mem.base < record < mem.base + 0x10000000 or not 0 < entry < 0x1000:
                    continue
                rid = struct.unpack("<I", mem.read(record, 4))[0]
                model = mem.read(record + 8, 32).split(b"\0")[0].decode("latin-1")
                out.append(f"{obj:#x}: entry {entry}, record {rid} {model}, group {group:#x}")
            except OSError:
                continue
    return out[:12]


def main():
    cfg = json.load(open(os.path.join(HERE, "config.json")))
    mem = GameMemory(cfg["process_name"])
    pid = _find_pid(cfg["process_name"])
    base = mem.base
    if not k32.DebugActiveProcess(pid):
        raise SystemExit(f"Couldn't attach ({ctypes.get_last_error()}).")
    k32.DebugSetProcessKillOnExit(False)
    print("Watching for crashes. Leave this running; press Ctrl+C to stop.")
    reports = []
    ev = ctypes.create_string_buffer(176)
    try:
        while True:
            if not k32.WaitForDebugEvent(ev, 200):
                continue
            code, _, tid = struct.unpack_from("<III", ev, 0)
            status = DBG_CONTINUE
            if code in (CREATE_PROCESS_DEBUG_EVENT, LOAD_DLL_DEBUG_EVENT):
                hfile = struct.unpack_from("<Q", ev, 16)[0]
                if hfile:
                    k32.CloseHandle(wt.HANDLE(hfile))
            elif code == EXIT_PROCESS_DEBUG_EVENT:
                print("The game exited.")
                break
            elif code == EXCEPTION_DEBUG_EVENT:
                exc = struct.unpack_from("<I", ev, 16)[0]
                first_chance = struct.unpack_from("<I", ev, 16 + 0x98)[0]
                # The attach itself raises one breakpoint; that one must be continued, or the game dies.
                # Everything else is the game's own and goes back to it unhandled.
                status = DBG_CONTINUE if exc in (EXCEPTION_BREAKPOINT, STATUS_WX86_BREAKPOINT) else DBG_EXCEPTION_NOT_HANDLED
                if exc not in ROUTINE and exc not in (EXCEPTION_BREAKPOINT, STATUS_WX86_BREAKPOINT):
                    info = struct.unpack_from("<QQ", ev, 16 + 0x20)  # [0]=read(0)/write(1), [1]=address
                    h = k32.OpenThread(THREAD_ALL_ACCESS, False, tid)
                    ctx = Context()
                    regs, rip = {}, 0
                    if ctx.get(h):
                        rip = ctx.q(OFF_RIP)
                        regs = {n: hex(ctx.q(OFF_GPR + 8 * i)) for i, n in enumerate(GPR_NAMES)}
                    k32.CloseHandle(h)
                    rep = {"time": time.time(), "code": hex(exc), "first_chance": bool(first_chance),
                           "rip": hex(rip), "rip_exe_offset": hex(rip - base) if base <= rip < base + 0x4000000 else None,
                           "regs": regs}
                    if exc == ACCESS_VIOLATION:
                        rep.update(access="write" if info[0] == 1 else "read", bad_address=hex(info[1]))
                    try:
                        rep["code_bytes"] = mem.read(rip - 48, 96).hex()
                        rsp = int(regs.get("rsp", "0x0"), 16)
                        stack = mem.read(rsp, 0x200)
                        rep["callers"] = [hex(v - base) for v in struct.unpack("<64Q", stack) if base + 0x1000 <= v < base + 0x700000][:12]
                        rep["characters"] = characters_near(mem, regs, rsp)
                        # (the model path the game last looked up: exe+0x3E0B50 formats "obj/%s.mdlx" there)
                        rep["last_model_path"] = mem.read(base + 0x2A24FB0, 0x60).split(b"\0")[0].decode("latin-1")
                    except OSError:
                        pass
                    reports.append(rep)
                    json.dump(reports, open(REPORT, "w"), indent=1)
                    print(f"Exception {rep['code']} at {rep['rip_exe_offset'] or rep['rip']} ({rep.get('access')} {rep.get('bad_address')}),"
                          f" {'first' if first_chance else 'second'} chance. Saved to crash_report.json")
            k32.ContinueDebugEvent(*struct.unpack_from("<II", ev, 4), status)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            k32.DebugActiveProcessStop(pid)
        except Exception:
            pass
        print("Detached.")


if __name__ == "__main__":
    main()
