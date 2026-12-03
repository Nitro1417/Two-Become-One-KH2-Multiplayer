"""Shared progress: story, chests, rooms visited, puzzle pieces, munny and items are the same in both games.

Each game watches the shared parts of its save data (exe+0x9A98B0, layout from OpenKH's SaveDataFinalMix and
the Archipelago KH2 client) and sends its own changes as small operations, which the other game applies:
  bits   (story/event flags, chests, rooms visited, puzzle pieces): bits turned on are merged in; a byte that
         changed any other way (some are counters) takes the new value
  count  (munny, item counts): add the difference, so both players' gains and spending add up. Munny is
         gains only: munny the other player picks up is added to yours, munny they spend is not taken from you
         (each spends their own wallet). Shop trades are personal: a munny drop with an item gain in the same
         moment is a purchase, and the item stays with whoever paid (unless F7 was pressed first: then it goes
         to the other player instead, a "gift" op); a munny gain with an item loss is a sale, and neither side
         of it is shared. Items found or used are still shared. Synthesis is personal: materials used up are
         not taken from the other player (MATERIALS: getting one is shared, spending one isn't), and an item
         gained in the same moment as a material drop (what was synthesized) stays with whoever made it.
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
    def __init__(self, name, start, end, kind, width=1, deferred=False, gains_only=False):
        self.name, self.start, self.end, self.kind, self.width, self.deferred = name, start, end, kind, width, deferred
        self.gains_only = gains_only  # count: only the other player's increases are added, not their decreases


REGIONS = [
    Region("rooms", 0x0010, 0x1C90, "value", 2, deferred=True),    # per room: map, battle, event set (story)
    Region("story", 0x1C90, 0x2440, "bits", 1, deferred=True),     # story/event flags, rooms visited, chests
    Region("munny", 0x2440, 0x2444, "count", 4, gains_only=True),  # their pickups add up, their spending doesn't
    Region("puzzle", 0x24A0, 0x24D0, "bits", 1),
    Region("items", 0x3580, 0x36C0, "count", 1),                   # 320 item counts
]
LIMITS = {("count", 1): (0, 99), ("count", 4): (0, 999999)}
FMT = {1: "<B", 2: "<H", 4: "<i"}
# Synthesis materials (shards, stones, gems, crystals...): their slots in "items" (03system.bin's item table, type 16,
# its slot field = the index here). Getting one is shared; using one (synthesis) is not taken from the other player.
MATERIALS = frozenset([143, 144, 145, 146, *range(151, 188), 203, 204, 205, 206, 207, 234, 235, 236, 237,
                       *range(296, 306)])
TRADE = ("munny", "items")   # changes held back to tell shop trades (personal) from pickups (shared)
HOLD_S = 0.6                 # how long a munny/item change waits for its pair (a purchase changes both)
GIFT_KEY = 0x76              # F7 (Windows virtual-key code): the next purchase goes to the other player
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
        # Shop trades stay personal: munny and item changes wait HOLD_S here, and a munny drop together with an
        # item gain is a purchase (the item stays with whoever paid), a munny gain with an item loss is a sale.
        self.held = []           # [(time, op)] our munny/item changes, not yet classified
        self.marks = {"spend": [], "earn": [], "item_up": [], "item_down": [], "mat_down": []}   # times each kind seen
        self.gift_armed = False  # F7: the next purchase goes to the other player
        self.gift_t = None       # the spend that is being gifted (several items can come from one purchase)
        self.gift_key_down = False
        self.gifts_sent = self.gifts_got = 0
        self.partner_mode = lambda: False   # main.py: shop_menu's "Buy for Partner" list is open (every purchase)

    # ---- our changes ----
    def scan(self, now=None):
        """Find changes the game made since we last looked and queue them for the other player."""
        now = time.time() if now is None else now
        for r in REGIONS:
            cur = self.store.read(r.start, r.end - r.start)
            old = self.known[r.name]
            if cur == bytes(old):
                continue
            for i in range(0, len(cur), r.width):
                a, b = old[i:i + r.width], cur[i:i + r.width]
                if a != b:
                    fmt = FMT[r.width]
                    op = ["op", r.name, i, struct.unpack(fmt, a)[0], struct.unpack(fmt, b)[0]]
                    if r.name in TRADE:
                        up = op[4] > op[3]
                        self.marks[("earn" if up else "spend") if r.name == "munny"
                                   else ("item_up" if up else "item_down")].append(now)
                        if r.name == "items" and not up and i in MATERIALS:
                            self.marks["mat_down"].append(now)
                        self.held.append((now, op))
                    else:
                        self._queue(op)
            self.known[r.name] = bytearray(cur)
        self._release(now)

    def _near(self, kind, t):
        return next((m for m in self.marks[kind] if abs(m - t) <= HOLD_S), None)

    def _release(self, now):
        """Classify held munny/item changes once their HOLD_S window has passed."""
        keep = []
        for t, op in self.held:
            name, up = op[1], op[4] > op[3]
            spend = self._near("spend", t) if name == "items" and up else None
            if name == "items" and up and spend is not None:          # bought
                if self.gift_armed or self.gift_t == spend or self.partner_mode():
                    self._gift(op, spend)
                continue                                              # (otherwise: ours only)
            if name == "items" and up and self._near("mat_down", t) is not None:
                continue                                              # synthesized: ours only
            if name == "items" and not up and self._near("earn", t) is not None:
                continue                                              # sold: ours only
            if name == "items" and not up and op[2] in MATERIALS:
                continue                                              # material used up: ours only
            if name == "munny" and up and self._near("item_down", t) is not None:
                continue                                              # sale money: ours only
            if now - t < HOLD_S:
                keep.append((t, op))                                  # wait: its pair may still come
                continue
            self._queue(op)
        self.held = keep
        for k in self.marks:
            self.marks[k] = [m for m in self.marks[k] if now - m <= 3 * HOLD_S]
        if self.gift_t is not None and now - self.gift_t > 2 * HOLD_S:
            self.gift_t = None

    def _gift(self, op, spend):
        """A purchase made with F7 on: the item goes to the other player, out of our inventory."""
        _, name, i, old, new = op
        r = self._region(name)
        fmt = FMT[r.width]
        cur = struct.unpack(fmt, self.store.read(r.start + i, r.width))[0]
        val = max(0, cur - (new - old))
        data = struct.pack(fmt, val)
        self.store.write(r.start + i, data)
        self.known[name][i:i + r.width] = data
        self._queue(["gift", name, i, new - old])
        self.gift_armed, self.gift_t = False, spend
        self.gifts_sent += 1
        self.log(f"gift: item {i} x{new - old} sent to the other player")
        say_safe("Sent to your partner")

    def poll_keys(self):
        """F7 toggles 'the next thing I buy is for my partner'."""
        try:
            import ctypes
            down = bool(ctypes.windll.user32.GetAsyncKeyState(GIFT_KEY) & 0x8000)
        except Exception:
            return
        if down and not self.gift_key_down:
            self.gift_armed = not self.gift_armed
            say_safe("Next thing you buy goes to your partner" if self.gift_armed else "Gift cancelled")
        self.gift_key_down = down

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
        elif kind == "gift":   # the other player bought this for us
            _, name, i, n = op
            r = self._region(name)
            fmt = FMT[r.width]
            cur = struct.unpack(fmt, self.store.read(r.start + i, r.width))[0]
            lo, hi = LIMITS[("count", r.width)]
            data = struct.pack(fmt, max(lo, min(hi, cur + n)))
            self.store.write(r.start + i, data)
            self.known[name][i:i + r.width] = data
            self.gifts_got += 1
            self.log(f"gift from partner: item {i} x{n}")
            say_safe("Your partner bought you something")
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
            delta = new - old
            if r.gains_only and delta < 0:
                delta = 0  # they spent it: comes out of their wallet only
            val = max(lo, min(hi, cur + delta))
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
