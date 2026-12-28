"""UDP link between the two players. Host listens; joiner connects to host's IP.

Optional bad-network simulation on the receiving side (lag, jitter, loss) for testing alone.

Security:
- Session token: host generates a random 4-byte token at startup; it is sent in the HELLO reply
  and both sides XOR it into the magic bytes of every packet. Packets whose first 4 bytes don't
  decode to a known magic are silently dropped — a third party scanning the port gets nothing useful.
- Peer lock: once the HELLO handshake completes the peer address is fixed; packets from any other
  IP are counted and dropped even if they carry a valid token.
- Pre-connection rate limit: before a peer is established, an address sending more than 20 packets
  per second is ignored (prevents port-scanning floods from ever touching game state).
- Sync validation: shared-progress JSON is checked for structure and size before it is applied,
  so a malformed packet can't corrupt save state.
"""
from __future__ import annotations

import heapq
import json
import os
import random
import socket
import struct
import time

# Packet: magic, sequence, sender time (ms), room, position xyz, rotation, animation index
PACKET = struct.Struct("<4sIIIffffI")
MAGIC = b"KH2E"
HELLO = b"KH2C-HELLO"
HELLO_LEN = len(HELLO)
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

# Spell packet: the sender cast a spell (spells.py), so the other screen's stand-in casts it too: magic, event
# number (u8, repeats are ignored), magic slot (u8: 0 Fire .. 4 Magnet, 5 Reflect), room (u32)
SPELL_MAGIC = b"KH2M"
SPELL = struct.Struct("<4sBBI")

DLL_MAGIC = b"KH2D"  # dll_bridge.py: one raw packet of the in-game DLL, passed through as it is
_KNOWN_MAGICS = {DLL_MAGIC, MAGIC, ENEMY_MAGIC, SYNC_MAGIC, PARTY_MAGIC, FOE_MAGIC, GEAR_MAGIC, SPELL_MAGIC}
_RATE_WINDOW = 1.0   # seconds per rate-limit bucket
_RATE_MAX    = 20    # max packets per window from an unknown source
_SYNC_MAX    = 65536 # max bytes for a sync JSON payload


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
        self.dll_in = []     # the other DLL's packets (dll_bridge.py), oldest first
        self.spells = []     # their new casts: (magic slot, room), oldest first; main.py empties it
        self._spell_seen = []    # the latest spell event numbers taken
        # Security state
        self._token: bytes | None = os.urandom(4) if host_ip is None else None
        self._blocked = 0    # packets dropped due to wrong token or non-peer source
        self._rate: dict = {}  # addr -> [count, window_start] for pre-connection rate limiting
        self.heard_at = 0.0       # when a valid packet from the other player last arrived
        self._last_hello = 0.0   # joiner: time of last HELLO send (retries until token arrives)
        if host_ip is None:
            # The launcher's lobby uses this port until just before main.py starts: wait a moment for it to let go.
            for attempt in range(20):
                try:
                    self.sock.bind(("0.0.0.0", port))
                    break
                except OSError:
                    if attempt == 19:
                        raise OSError(f"UDP port {port} is still in use (is a lobby open in the launcher, "
                                      f"or another co-op window hosting?)")
                    time.sleep(0.25)
        else:
            self.peer = (host_ip, port)
            self.sock.sendto(HELLO, self.peer)
            self._last_hello = time.monotonic()

    def _xm(self, magic: bytes) -> bytes:
        """XOR a 4-byte magic with the session token (identity if token not yet known)."""
        if self._token:
            return bytes(a ^ b for a, b in zip(magic, self._token))
        return magic

    def send_state(self, room: int, pos, rot: float, anim: int) -> None:
        if self.peer is None:
            return
        self.seq += 1
        self.sock.sendto(PACKET.pack(self._xm(MAGIC), self.seq, now_ms(), room, *pos, rot, anim & 0xFFFFFFFF),
                         self.peer)

    def send_enemies(self, room: int, entries) -> None:
        if self.peer is None:
            return
        data = ENEMY_HEAD.pack(self._xm(ENEMY_MAGIC), room & 0xFFFF, len(entries))
        data += b"".join(ENEMY_ENTRY.pack(n, g, hp, mx) for n, g, hp, mx in entries)
        self.sock.sendto(data, self.peer)

    def send_gear(self, keyblade: int, hp: int = 0, max_hp: int = 0, mp: int = 0, max_mp: int = 0,
                  react: str = "", form_key: int = 0, downed: bool = False, revives: int = 0,
                  heal=(0, 0, 0)) -> None:
        if self.peer is not None:
            self.sock.sendto(GEAR_HEAL.pack(self._xm(GEAR_MAGIC), keyblade & 0xFFFF, hp & 0xFFFF, max_hp & 0xFFFF,
                                            mp & 0xFFFF, max_mp & 0xFFFF, react.encode("latin-1")[:16],
                                            form_key & 0xFFFF, 1 if downed else 0, revives & 0xFF,
                                            heal[0] & 0xFF, heal[1] & 0xFFFF, heal[2] & 0xFFFF), self.peer)

    def send_foes(self, room: int, entries) -> None:
        if self.peer is not None:
            data = FOE_HEAD.pack(self._xm(FOE_MAGIC), room & 0xFFFFFFFF, len(entries))
            self.sock.sendto(data + b"".join(FOE_ENTRY.pack(*e) for e in entries), self.peer)

    def send_party(self, room: int, entries) -> None:
        if self.peer is not None:
            data = PARTY_HEAD.pack(self._xm(PARTY_MAGIC), room & 0xFFFFFFFF, len(entries))
            self.sock.sendto(data + b"".join(PARTY_ENTRY.pack(*e) for e in entries), self.peer)

    def send_spell(self, event: int, slot: int, room: int) -> None:
        if self.peer is not None:
            self.sock.sendto(SPELL.pack(self._xm(SPELL_MAGIC), event & 0xFF, slot & 0xFF, room & 0xFFFFFFFF),
                             self.peer)

    def send_dll(self, payload: bytes) -> None:
        if self.peer is not None:
            self.sock.sendto(self._xm(DLL_MAGIC) + payload, self.peer)

    def send_sync(self, payload: bytes) -> None:
        if self.peer is not None:
            self.sock.sendto(self._xm(SYNC_MAGIC) + payload, self.peer)

    def _recv_raw(self):
        t = time.monotonic()
        # Joiner: keep resending HELLO every second until the host replies with the token
        if self._last_hello and self._token is None and t - self._last_hello >= 1.0:
            self.sock.sendto(HELLO, self.peer)
            self._last_hello = t
        while True:
            try:
                data, addr = self.sock.recvfrom(65536)
            except (BlockingIOError, ConnectionResetError):
                return

            # --- HELLO handshake (no token required) ---
            if data == HELLO:
                if self.peer is not None and addr != self.peer:
                    self._blocked += 1
                    continue
                if self.peer != addr:
                    print(f"Player 2 connected from {addr[0]}")
                self.peer = addr
                # Host sends its token back so the joiner can authenticate future packets
                if self._token:
                    self.sock.sendto(HELLO + self._token, addr)
                continue

            # Joiner learns the session token from the host's HELLO reply
            if data[:HELLO_LEN] == HELLO and len(data) == HELLO_LEN + 4:
                if self._token is None:
                    self._token = data[HELLO_LEN:]
                    if self.peer is None:
                        self.peer = addr
                        print(f"Connected to host at {addr[0]}")
                continue

            # --- Peer lock: reject everything from non-peer addresses once connected ---
            if self.peer is not None and addr != self.peer:
                self._blocked += 1
                continue

            # --- Pre-connection rate limit ---
            if self.peer is None:
                bucket = self._rate.get(addr)
                if bucket is None:
                    self._rate[addr] = [1, t]
                else:
                    if t - bucket[1] > _RATE_WINDOW:
                        bucket[0], bucket[1] = 1, t
                    else:
                        bucket[0] += 1
                        if bucket[0] > _RATE_MAX:
                            continue

            # --- Token validation: decode magic and check it's a known type ---
            if self._token is None:
                continue  # joiner hasn't received the token yet; discard data packets
            decoded_magic = bytes(a ^ b for a, b in zip(data[:4], self._token))
            if decoded_magic not in _KNOWN_MAGICS:
                self._blocked += 1
                continue
            # Reconstruct packet with the real magic for downstream processing
            data = decoded_magic + data[4:]

            if self.peer is None:
                self.peer = addr
            self.heard_at = time.time()   # any valid packet from the other player (notify.Notices: joined / left)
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
            if data[:4] == DLL_MAGIC:
                self.dll_in.append(data[4:])
                continue
            if data[:4] == SYNC_MAGIC:
                try:
                    if len(data) - 4 <= _SYNC_MAX:
                        payload = json.loads(data[4:])
                        if isinstance(payload, dict):  # reject arrays, strings, etc.
                            self.sync_in.append(payload)
                except (ValueError, UnicodeDecodeError):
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
            if data[:4] == SPELL_MAGIC and len(data) >= SPELL.size:
                _, event, slot, room = SPELL.unpack_from(data)
                if event not in self._spell_seen:  # each event is sent a few times against loss (any order)
                    self._spell_seen = (self._spell_seen + [event])[-16:]
                    self.spells.append((slot, room))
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
            if len(data) == PACKET.size:
                _, seq, ms, room, x, y, z, rot, anim = PACKET.unpack(data)
                out.append((seq, ms, room, (x, y, z), rot, anim))
        return out
