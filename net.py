"""UDP link between the two players. Host listens; joiner connects to host's IP.

Optional bad-network simulation on the receiving side (lag, jitter, loss) for testing alone.
"""
from __future__ import annotations

import heapq
import json
import random
import socket
import struct
import time

# Packet: magic, sequence, sender time (ms), room, position xyz, rotation, animation index
PACKET = struct.Struct("<4sIIIffffI")
MAGIC = b"KH2E"
HELLO = b"KH2C-HELLO"
# Enemy packet: magic, room (u16), count (u8), then count x (slot u8, generation u8, hp u32, max hp u32)
ENEMY_MAGIC = b"KH2H"
ENEMY_HEAD = struct.Struct("<4sHB")
ENEMY_ENTRY = struct.Struct("<BBII")
SYNC_MAGIC = b"KH2S"  # shared progress (savesync.py): JSON after the magic
# Enemy states (enemy sync: the host's enemies drive the joiner's, main.py): magic, room (u32), count (u8), then
# count x (stats slot u8, object entry u16, x, y, z, yaw f32, animation u32)
PARTY_MAGIC = b"KH2P"  # the Sora player's Donald and Goofy (party_sync.py): room, then per member
PARTY_HEAD = struct.Struct("<4sIB")
PARTY_ENTRY = struct.Struct("<HffffIHHHH")  # character number, x, y, z, yaw, animation, HP, max HP, MP, max MP
FOE_MAGIC = b"KH2F"
FOE_HEAD = struct.Struct("<4sIB")
FOE_ENTRY = struct.Struct("<BHffffI")
# Gear packet: magic, equipped keyblade (object entry id, 0 = none), HP, max HP (0 = unknown), so the other
# screen's Roxas holds that keyblade and shows that HP. (An older sender sends only the keyblade.)
GEAR_MAGIC = b"KH2G"
GEAR = struct.Struct("<4sH")
GEAR_HP = struct.Struct("<4sHHH")
GEAR_MP = struct.Struct("<4sHHHHH")   # ... and MP, max MP
GEAR_RX = struct.Struct("<4sHHHHH16s")  # ... and the move set file of their latest reaction command (anim_hook)
GEAR_FORM = struct.Struct("<4sHHHHH16sH")  # ... and, in a Drive form, its off-hand keyblade (entry id; 0 none)
GEAR_DOWN = struct.Struct("<4sHHHHH16sHBB")  # ... and knocked out (1/0), and a revive count (main.py Revive)
GEAR_HEAL = struct.Struct("<4sHHHHH16sHBBBHH")  # ... and their latest heal for us: count, HP, MP (revive.py)


def now_ms() -> int:
    return int(time.monotonic() * 1000) & 0xFFFFFFFF


class Link:
    def __init__(self, port: int, host_ip: str | None = None, lag_ms=0.0, jitter_ms=0.0, loss=0.0):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setblocking(False)
        self.peer = None
        self.seq = 0
        self.lag, self.jitter, self.loss = lag_ms / 1000, jitter_ms / 1000, loss
        self.delayed = []  # heap of (release time, tiebreak, packet) for the simulator
        self.dropped = 0
        self.enemies = None  # (room, [(slot, gen, hp, max)]) last received from the other player
        self.sync_in = []    # shared-progress messages received (dicts), for savesync.py
        self.gear = None     # the other player's equipped keyblade (object entry id), once known
        self.form_key = 0    # ... and their Drive form's off-hand keyblade, while in one
        self.hp = None       # the other player's (HP, max HP[, MP, max MP]), once known
        self.react = ""      # the move set file their latest reaction command animation came from
        self.downed, self.revives, self.gear_at = 0, 0, 0.0   # knocked out; their revive count; when last heard
        self.heal = None     # their latest heal for us: (count, HP, MP)
        self.party = None    # their Donald and Goofy: (room, [PARTY_ENTRY], when)
        self.foes = None     # (room, [(slot, entry, x, y, z, yaw, anim)], time received): the host's enemies
        if host_ip is None:
            self.sock.bind(("0.0.0.0", port))
        else:
            self.peer = (host_ip, port)
            self.sock.sendto(HELLO, self.peer)

    def send_state(self, room: int, pos, rot: float, anim: int) -> None:
        if self.peer is None:
            return
        self.seq += 1
        self.sock.sendto(PACKET.pack(MAGIC, self.seq, now_ms(), room, *pos, rot, anim & 0xFFFFFFFF), self.peer)

    def send_enemies(self, room: int, entries) -> None:
        if self.peer is None:
            return
        data = ENEMY_HEAD.pack(ENEMY_MAGIC, room & 0xFFFF, len(entries))
        data += b"".join(ENEMY_ENTRY.pack(n, g, hp, mx) for n, g, hp, mx in entries)
        self.sock.sendto(data, self.peer)

    def send_gear(self, keyblade: int, hp: int = 0, max_hp: int = 0, mp: int = 0, max_mp: int = 0,
                  react: str = "", form_key: int = 0, downed: bool = False, revives: int = 0,
                  heal=(0, 0, 0)) -> None:
        if self.peer is not None:
            self.sock.sendto(GEAR_HEAL.pack(GEAR_MAGIC, keyblade & 0xFFFF, hp & 0xFFFF, max_hp & 0xFFFF,
                                            mp & 0xFFFF, max_mp & 0xFFFF, react.encode("latin-1")[:16],
                                            form_key & 0xFFFF, 1 if downed else 0, revives & 0xFF,
                                            heal[0] & 0xFF, heal[1] & 0xFFFF, heal[2] & 0xFFFF), self.peer)

    def send_foes(self, room: int, entries) -> None:
        if self.peer is not None:
            data = FOE_HEAD.pack(FOE_MAGIC, room & 0xFFFFFFFF, len(entries))
            self.sock.sendto(data + b"".join(FOE_ENTRY.pack(*e) for e in entries), self.peer)

    def send_party(self, room: int, entries) -> None:
        if self.peer is not None:
            data = PARTY_HEAD.pack(PARTY_MAGIC, room & 0xFFFFFFFF, len(entries))
            self.sock.sendto(data + b"".join(PARTY_ENTRY.pack(*e) for e in entries), self.peer)

    def send_sync(self, payload: bytes) -> None:
        if self.peer is not None:
            self.sock.sendto(SYNC_MAGIC + payload, self.peer)

    def _recv_raw(self):
        while True:
            try:
                data, addr = self.sock.recvfrom(4096)
            except (BlockingIOError, ConnectionResetError):
                return
            if data == HELLO:
                if self.peer != addr:
                    print(f"Player 2 connected from {addr[0]}")
                self.peer = addr
                continue
            if data[:4] == SYNC_MAGIC:
                if self.peer is None:
                    self.peer = addr
                yield data
                continue
            if (data[:4] == ENEMY_MAGIC and len(data) >= ENEMY_HEAD.size or data[:4] == GEAR_MAGIC
                    or data[:4] == FOE_MAGIC and len(data) >= FOE_HEAD.size
                    or data[:4] == PARTY_MAGIC and len(data) >= PARTY_HEAD.size):
                if self.peer is None:
                    self.peer = addr
                yield data
                continue
            if len(data) != PACKET.size or data[:4] != MAGIC:
                continue  # wrong game or an older version of this program
            if self.peer is None:
                self.peer = addr
            yield data

    def poll(self):
        """Return every state that arrived since the last call, as (seq, sender_ms, room, (x,y,z), rot, anim)."""
        t = time.monotonic()
        for data in self._recv_raw():
            if self.loss and random.random() < self.loss:
                self.dropped += 1
                continue
            release = t + self.lag + random.uniform(0, self.jitter)
            heapq.heappush(self.delayed, (release, random.random(), data))
        out = []
        while self.delayed and self.delayed[0][0] <= t:
            _, _, data = heapq.heappop(self.delayed)
            if data[:4] == SYNC_MAGIC:
                try:
                    self.sync_in.append(json.loads(data[4:]))
                except ValueError:
                    pass
                continue
            if data[:4] == GEAR_MAGIC and len(data) >= GEAR.size:
                self.gear = GEAR.unpack_from(data)[1]
                if len(data) >= GEAR_RX.size:
                    self.react = GEAR_RX.unpack_from(data)[6].split(b"\0")[0].decode("latin-1")
                if len(data) >= GEAR_FORM.size:
                    self.form_key = GEAR_FORM.unpack_from(data)[7]
                if len(data) >= GEAR_DOWN.size:
                    self.downed, self.revives = GEAR_DOWN.unpack_from(data)[8:10]
                    self.gear_at = time.time()
                if len(data) >= GEAR_HEAL.size:
                    self.heal = GEAR_HEAL.unpack_from(data)[10:13]
                if len(data) >= GEAR_MP.size:
                    _, _, hp, max_hp, mp, max_mp = GEAR_MP.unpack_from(data)
                    if max_hp:
                        self.hp = (hp, max_hp, mp, max_mp)
                elif len(data) >= GEAR_HP.size:
                    _, _, hp, max_hp = GEAR_HP.unpack_from(data)
                    if max_hp:
                        self.hp = (hp, max_hp)
                continue
            if data[:4] == PARTY_MAGIC:
                _, room, count = PARTY_HEAD.unpack_from(data)
                members = [PARTY_ENTRY.unpack_from(data, PARTY_HEAD.size + i * PARTY_ENTRY.size) for i in range(count)
                           if PARTY_HEAD.size + (i + 1) * PARTY_ENTRY.size <= len(data)]
                self.party = (room, members, time.time())
                continue
            if data[:4] == FOE_MAGIC:
                _, room, count = FOE_HEAD.unpack_from(data)
                foes = [FOE_ENTRY.unpack_from(data, FOE_HEAD.size + i * FOE_ENTRY.size) for i in range(count)
                        if FOE_HEAD.size + (i + 1) * FOE_ENTRY.size <= len(data)]
                self.foes = (room, foes, time.time())
                continue
            if data[:4] == ENEMY_MAGIC:
                _, room, count = ENEMY_HEAD.unpack_from(data)
                entries = [ENEMY_ENTRY.unpack_from(data, ENEMY_HEAD.size + i * ENEMY_ENTRY.size)
                           for i in range(count) if ENEMY_HEAD.size + (i + 1) * ENEMY_ENTRY.size <= len(data)]
                self.enemies = (room, entries)  # newest enemy list from the other player
                continue
            _, seq, ms, room, x, y, z, rot, anim = PACKET.unpack(data)
            out.append((seq, ms, room, (x, y, z), rot, anim))
        return out
