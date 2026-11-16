"""Shared progress: story, chests, rooms visited, puzzle pieces, munny and items are the same in both games.

Each game watches the shared parts of its save data (exe+0x9A98B0, layout from OpenKH's SaveDataFinalMix and
the Archipelago KH2 client) and sends its own changes as small operations, which the other game applies:
  bits   (story/event flags, chests, rooms visited, puzzle pieces): bits turned on are merged in; a byte that
         changed any other way (some are counters) takes the new value
  count  (munny, item counts): add the difference, so both players' gains and spending add up
  value  (each room's map/battle/event set, which story progress changes): take the new value
Story parts (value + story bits) are held back until the next room change, so the room you're standing in
doesn't change under you. Personal parts are not shared: stats, equipment, abilities, levels, drive form
levels, play timers, settings.

Operations are numbered and resent until acknowledged (UDP loses packets), applied in order, and never echoed:
after applying one, the new value becomes our "known" value, so it isn't seen as our own change.

When player 2 connects with adopt=True, the host first sends its whole shared state, which replaces player 2's
(in memory: saving in game makes it permanent).
"""
from __future__ import annotations

import json
import struct
import time

SAVE = 0x9A98B0


class Region:
    def __init__(self, name, start, end, kind, width=1, deferred=False):
        self.name, self.start, self.end, self.kind, self.width, self.deferred = name, start, end, kind, width, deferred


REGIONS = [
    Region("rooms", 0x0010, 0x1C90, "value", 2, deferred=True),    # per room: map, battle, event set (story)
    Region("story", 0x1C90, 0x2440, "bits", 1, deferred=True),     # story/event flags, rooms visited, chests
    Region("munny", 0x2440, 0x2444, "count", 4),
    Region("puzzle", 0x24A0, 0x24D0, "bits", 1),
    Region("items", 0x3580, 0x36C0, "count", 1),                   # 320 item counts
]
LIMITS = {("count", 1): (0, 99), ("count", 4): (0, 999999)}
FMT = {1: "<B", 2: "<H", 4: "<i"}
RESEND_S = 0.3
MAX_PACKET_OPS_BYTES = 1000
WINDOW = 16  # packets per send
BLOCK = 256


class GameStore:
    """The live game's save data."""

    def __init__(self, mem):
        self.mem, self.at = mem, mem.base + SAVE

    def read(self, off, n):
        return self.mem.read(self.at + off, n)

    def write(self, off, data):
        self.mem.write(self.at + off, data)


class BufferStore:
    """A save kept in memory (for the test partner)."""

    def __init__(self, data=None):
        self.data = bytearray(data or bytes(0x10FC0))

    def read(self, off, n):
        return bytes(self.data[off:off + n])

    def write(self, off, data):
        self.data[off:off + len(data)] = data


class SaveSync:
    def __init__(self, store, send, role, adopt=False, log=print, verbose=False):
        self.store, self.send, self.role, self.log, self.verbose = store, send, role, log, verbose
        self.known = {r.name: bytearray(store.read(r.start, r.end - r.start)) for r in REGIONS}
        self.out = []            # [(seq, op)] not yet acknowledged
        self.next_seq = 1
        self.expect = 1          # next sequence number we apply from them
        self.early = {}          # out-of-order ops: seq -> op
        self.pending = []        # deferred ops waiting for a room change
        self.last_send = 0.0
        self.need_ack = False
        self.want_snapshot = adopt and role == "join"
        self.sent_snapshot = False
        self.room = None
        self.applied = self.sent = 0

    # ---- our changes ----
    def scan(self):
        """Find changes the game made since we last looked and queue them for the other player."""
        for r in REGIONS:
            cur = self.store.read(r.start, r.end - r.start)
            old = self.known[r.name]
            if cur == bytes(old):
                continue
            for i in range(0, len(cur), r.width):
                a, b = old[i:i + r.width], cur[i:i + r.width]
                if a != b:
                    fmt = FMT[r.width]
                    self._queue(["op", r.name, i, struct.unpack(fmt, a)[0], struct.unpack(fmt, b)[0]])
            self.known[r.name] = bytearray(cur)

    def _queue(self, op):
        self.out.append((self.next_seq, op))
        self.next_seq += 1

    def queue_snapshot(self):
        """Host: send our whole shared state (player 2 adopts it)."""
        for r in REGIONS:
            data = bytes(self.known[r.name])
            for i in range(0, len(data), BLOCK):
                self._queue(["blk", r.name, i, data[i:i + BLOCK].hex()])
        self._queue(["blk_end"])
        self.sent_snapshot = True
        self.log(f"sending our progress to the other player ({self.next_seq - 1} parts)")

    # ---- their changes ----
    def receive(self, msg):
        ack = msg.get("a", 0)
        self.out = [(s, op) for s, op in self.out if s > ack]
        if msg.get("want") and self.role == "host" and not self.sent_snapshot:
            self.queue_snapshot()
        for seq, op in msg.get("o", []):
            if seq >= self.expect:
                self.early[seq] = op
            self.need_ack = True
        while self.expect in self.early:
            self._handle(self.early.pop(self.expect))
            self.expect += 1

    def _handle(self, op):
        kind = op[0]
        if kind == "blk":
            if self.want_snapshot:
                r = self._region(op[1])
                data = bytes.fromhex(op[3])
                self.store.write(r.start + op[2], data)
                self.known[r.name][op[2]:op[2] + len(data)] = data
        elif kind == "blk_end":
            if self.want_snapshot:
                self.want_snapshot = False
                self.log("now using the host's progress (story, chests, munny, items)")
                say_safe("Progress copied from your partner. Go through a door to see story changes.")
        elif kind == "op":
            r = self._region(op[1])
            if r.deferred:
                self.pending.append(op)
            else:
                self._apply(op)

    def _apply(self, op):
        _, name, i, old, new = op
        r = self._region(name)
        fmt = FMT[r.width]
        cur = struct.unpack(fmt, self.store.read(r.start + i, r.width))[0]
        if r.kind == "bits":
            # Only turning bits on (a chest opened, an event seen): merge, so both players' flags survive.
            # Anything else (some story bytes are counters or scores): take the new value.
            val = (cur | new) & 0xFF if old & ~new == 0 else new
        elif r.kind == "count":
            lo, hi = LIMITS[("count", r.width)]
            val = max(lo, min(hi, cur + new - old))
        else:
            val = new
        if val != cur:
            data = struct.pack(fmt, val)
            self.store.write(r.start + i, data)
            self.known[r.name][i:i + r.width] = data
            self.applied += 1
            if self.verbose:
                self.log(f"from partner: {name} +{i:#x}: {cur} -> {val}")

    def _region(self, name):
        return next(r for r in REGIONS if r.name == name)

    # ---- every frame-ish ----
    def tick(self, room=None):
        if room is not None and room != self.room:
            if self.room is not None and self.pending:
                for op in self.pending:  # new room: safe to apply story changes now
                    self._apply(op)
                self.log(f"applied {len(self.pending)} story changes from the other player")
                self.pending = []
            self.room = room
        if not self.want_snapshot:
            self.scan()
        now = time.time()
        if self.out and now - self.last_send >= RESEND_S or self.need_ack or (
                self.want_snapshot and now - self.last_send >= 1.0):
            self._send()
            self.last_send = now

    def _send(self):
        """Send unacknowledged operations, several packets at once (the snapshot is ~40 of them)."""
        batches, ops, size = [], [], 0
        for seq, op in self.out:
            n = len(json.dumps(op))
            if ops and size + n > MAX_PACKET_OPS_BYTES:
                batches.append(ops)
                if len(batches) == WINDOW:
                    break
                ops, size = [], 0
            ops.append([seq, op])
            size += n
        if (ops or not batches) and len(batches) < WINDOW:
            batches.append(ops)
        for ops in batches:
            msg = {"a": self.expect - 1, "o": ops}
            if self.want_snapshot:
                msg["want"] = 1
            self.send(json.dumps(msg, separators=(",", ":")).encode())
            self.sent += len(ops)
        self.need_ack = False


def say_safe(text):
    try:
        from notify import say
        say(text)
    except Exception:
        pass
