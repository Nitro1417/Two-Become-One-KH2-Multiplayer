"""Remove leftover animation patches from the running game (after main.py was killed instead of stopped).

Restores the original bytes of SetMotion, AnimUpdate, the weapon slot clears and the HUD gauge patches (patches 3-6,
which main.py leaves in; restore those only with the game's HUD freshly rebuilt, e.g. after a room change, or his
gauge isn't destroyed), and of the matrix rebuild an older version patched, with
all game threads paused. Safe to run when nothing is patched (it then does nothing).
"""
import json
import os
import sys

from anim_hook import (ANIM_UPDATE, ANIM_UPDATE_ORIGINAL, HUD_TEARDOWN, HUD_TEARDOWN_ORIGINAL, PARTY_MEMBER_FN,
                       LOCK_SKIPS, MENU_PATCHES, REVIVE_ORIGINAL, REVIVE_SITE,
                       PARTY_MEMBER_ORIGINAL, SET_MOTION, SET_MOTION_ORIGINAL, SLOT_CLEAR_ORIGINAL, SLOT_CLEAR_SITES,
                       AnimHook)
from memory import GameMemory

HERE = os.path.dirname(os.path.abspath(__file__))
# The stand-in keyblade's patch 3 (removed 2026-10-15) sat here: restore it too, in case such a version was killed.
MATRIX_REBUILT = 0x3CCFEE
MATRIX_REBUILT_ORIGINAL = bytes.fromhex("488BCFE84AD9FEFF")  # Steam 1.0.0.2


def main():
    cfg = json.load(open(os.path.join(HERE, "config.json")))
    # --pid <n>: that game only (same-PC co-op runs two games; the other may still be playing, patched)
    pid = int(sys.argv[sys.argv.index("--pid") + 1]) if "--pid" in sys.argv else None
    mem = GameMemory(cfg["process_name"], pid=pid)
    hook = AnimHook(mem)
    writes = []
    for addr, orig in ((mem.base + MATRIX_REBUILT, MATRIX_REBUILT_ORIGINAL), (mem.base + ANIM_UPDATE, ANIM_UPDATE_ORIGINAL),
                       (mem.base + SET_MOTION, SET_MOTION_ORIGINAL),
                       *((mem.base + site, SLOT_CLEAR_ORIGINAL) for site in SLOT_CLEAR_SITES),
                       (mem.base + PARTY_MEMBER_FN, PARTY_MEMBER_ORIGINAL), (mem.base + HUD_TEARDOWN, HUD_TEARDOWN_ORIGINAL),
                       *((mem.base + site, orig) for site, orig, *_ in LOCK_SKIPS),
                       (mem.base + REVIVE_SITE, REVIVE_ORIGINAL),
                       *((mem.base + site, orig) for site, orig in MENU_PATCHES)):
        if mem.read(addr, len(orig)) != orig:
            writes.append((addr, orig))
    if not writes:
        print("Nothing patched.")
        return
    hook._patch(writes)
    print(f"Restored {len(writes)} patched function(s).")


if __name__ == "__main__":
    main()
