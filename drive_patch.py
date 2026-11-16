"""Keep the co-op partner in the world when Sora Drives: Drive forms only ever take Goofy.

When a form starts, exe+0x400B20 loops over the two party members and sends away (fade, delete, remember for
the revert) those the form uses, by character ID (2 = Donald's slot, where the partner lives; 3 = Goofy):
    form 1 Valor: ID 3     form 2 Wisdom: ID 2     form 3 Limit: nobody     forms 4-6 Master/Final/Anti: both
The patch rewrites that check (32 bytes at exe+0x400B67) to "not Limit, and ID 3", in memory only.

    python drive_patch.py on|off|status
"""
import json
import os
import sys

from memory import GameMemory

HERE = os.path.dirname(os.path.abspath(__file__))
AT = 0x400B67
ORIGINAL = bytes.fromhex("8bd783ea01740f83ea01740583fa01eb0d83f802eb0383f803"
                         "0f94c084c0740b")
# cmp edi, 3; je skip; cmp eax, 3; jne skip; jmp send_away; nop padding    (skip = +0x400B92, send away = +0x400B87)
PATCHED = (bytes.fromhex("83ff03") + b"\x74\x26" + bytes.fromhex("83f803") + b"\x75\x21" + b"\xeb\x14"
           + b"\x90" * (len(ORIGINAL) - 12))


def state(mem):
    cur = mem.read(mem.base + AT, len(ORIGINAL))
    return "on" if cur == PATCHED else "off" if cur == ORIGINAL else "unknown"


def set_patch(mem, on: bool):
    """Returns True if the code now matches the request. Refuses to touch code it doesn't recognise."""
    from anim_hook import AnimHook
    want, other = (PATCHED, ORIGINAL) if on else (ORIGINAL, PATCHED)
    cur = mem.read(mem.base + AT, len(ORIGINAL))
    if cur == want:
        return True
    if cur != other:
        return False
    AnimHook(mem)._patch([(mem.base + AT, want)])
    return True


def main():
    cfg = json.load(open(os.path.join(HERE, "config.json")))
    mem = GameMemory(cfg["process_name"])
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd in ("on", "off"):
        ok = set_patch(mem, cmd == "on")
        print("done" if ok else "the game code isn't what this patch expects; left it alone")
    print("Drive patch:", state(mem))


if __name__ == "__main__":
    main()
