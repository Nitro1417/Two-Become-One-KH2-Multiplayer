"""Hands the other player's state to lua/kh2coop.lua, which applies it inside the game every frame.

Layout of the mailbox (game memory we allocate):
  +0x00 u32 magic "KH2C"   +0x04 u32 sequence   +0x08 u32 active   +0x0C u16 room (world | room << 8)
  +0x0E u16 door the other player entered their room by
  +0x10 f32 x, y, z        +0x1C f32 yaw
  +0x20 u32 animation override on   +0x24 u32 animation index   +0x28 u32 animation ID
  +0x30 u64 animation data pointer  +0x38 u64 second animation data pointer
  +0x40 u64 partner's character object (the game reorders the party, so main.py picks it; 0 = second slot)
  +0x48 u32 follow: 1 if the other player moved to their room after we moved to ours (doors lead to them)
  +0x4C u32 mode: 1 = the partner is a party member (version 1), 2 = our own spawned Roxas (version 2)
  +0x50 16 bytes: unused (were the stand-in keyblade's object and anim_hook's cave)
The Lua script finds it through MAILBOX_FILE, which we refresh every 2 seconds.
"""
from __future__ import annotations

import ctypes
import os
import struct
import time

from memory import k32

MEM_COMMIT_RESERVE = 0x3000
PAGE_READWRITE = 0x04
MAGIC = 0x4332484B
MAILBOX_FILE = os.path.join(os.environ["USERPROFILE"], "Documents", "My Games",
                            "KINGDOM HEARTS HD 1.5+2.5 ReMIX", "kh2coop_mailbox.txt")

k32.VirtualAllocEx.restype = ctypes.c_void_p
k32.VirtualAllocEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ulong, ctypes.c_ulong]


class Mailbox:
    def __init__(self, mem):
        self.mem = mem
        # Never freed: if this program dies, the Lua script can still safely read it.
        self.addr = k32.VirtualAllocEx(mem.handle, None, 0x1000, MEM_COMMIT_RESERVE, PAGE_READWRITE)
        if not self.addr:
            raise OSError("couldn't allocate the mailbox in the game")
        self.seq = 0
        mem.write(self.addr, struct.pack("<IIIH", MAGIC, 0, 0, 0))
        self.last_beat = 0.0
        self.heartbeat()

    def heartbeat(self):
        """Write this mailbox's entry, preserving other processes' fresh entries (local co-op)."""
        now = int(time.time())
        entries = {}
        try:
            with open(MAILBOX_FILE) as f:
                for line in f:
                    parts = line.split()
                    if len(parts) == 2:
                        a, s = parts[0], int(parts[1])
                        if now - s < 15:        # keep entries that are still fresh
                            entries[a] = s
        except OSError:
            pass
        entries[str(self.addr)] = now           # update our own
        tmp = MAILBOX_FILE + ".tmp"
        with open(tmp, "w") as f:
            for a, s in entries.items():
                f.write(f"{a} {s}\n")
        os.replace(tmp, MAILBOX_FILE)
        self.last_beat = time.time()

    def write(self, room, pos, rot, anim=None, partner=0, follow=True, spawned=False):
        """anim: (data pointer, second data pointer, index, ID) for Donald, or None to leave his animation alone.
        partner: the party member's character object to drive (0 = the second party slot), or with spawned=True
        the spawned Roxas's object (0 = none in this room)."""
        self.mem.write(self.addr + 0x40, struct.pack("<QIIQQ", partner, 1 if follow else 0, 2 if spawned else 1, 0, 0))
        if anim:
            ptr1, ptr2, idx, aid = anim
            self.mem.write(self.addr + 0x20, struct.pack("<III4xQQ", 1, idx, aid, ptr1, ptr2))
        else:
            self.mem.write(self.addr + 0x20, struct.pack("<I", 0))
        self.seq += 1
        self.mem.write(self.addr + 4, struct.pack("<IIHH4f", self.seq, 1, room & 0xFFFF, (room >> 16) & 0xFFFF, *pos, rot))
        if time.time() - self.last_beat > 2:
            self.heartbeat()

    def write_standby(self, partner=0):
        """Keep the mailbox alive while the other player hasn't connected yet.
        Uses room 0xFFFF (not a real room) so the Lua's different-room branch fires and
        hides the spawned stand-in each frame even before anyone connects."""
        self.seq += 1
        # partner address + follow=0 + mode=2 (v2: always, so the Lua's different-room branch runs)
        self.mem.write(self.addr + 0x40, struct.pack("<QII", partner, 0, 2))
        # seq, active=1, room=0xFFFF, door=0, pos=(0,-10000,0), rot=0
        self.mem.write(self.addr + 4, struct.pack("<IIHH4f", self.seq, 1, 0xFFFF, 0, 0.0, -10000.0, 0.0, 0.0))
        if time.time() - self.last_beat > 2:
            self.heartbeat()

    def close(self):
        try:
            self.mem.write(self.addr + 8, struct.pack("<I", 0))
            os.remove(MAILBOX_FILE)
        except OSError:
            pass
