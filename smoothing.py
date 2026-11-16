"""Show the other player slightly in the past and glide between their updates.

Updates arrive unevenly (lag, jitter, lost packets). Showing the player `interp_ms` behind
lets us almost always have an update on each side of the moment we display, so we can blend
between them instead of jumping.
"""
from __future__ import annotations

import bisect
import math
from collections import deque

KEEP_MS = 1000         # how much history to keep
OFFSET_WINDOW_MS = 2000  # clock offset = smallest delay seen over this window
MAX_EXTRAPOLATE_MS = 100


def lerp_angle(a, b, t):
    d = (b - a + math.pi) % (2 * math.pi) - math.pi
    return a + d * t


class Smoother:
    def __init__(self, interp_ms=100.0, extra_delay_ms=0.0):
        self.delay = interp_ms + extra_delay_ms
        self.times = []    # sender ms, sorted
        self.states = []   # (room, (x, y, z), rot, anim)
        self.offsets = deque()  # (receive ms, receive - sender)

    def add(self, sender_ms, room, pos, rot, anim, recv_ms):
        i = bisect.bisect_left(self.times, sender_ms)
        if i < len(self.times) and self.times[i] == sender_ms:
            return  # duplicate
        self.times.insert(i, sender_ms)
        self.states.insert(i, (room, pos, rot, anim))
        self.offsets.append((recv_ms, recv_ms - sender_ms))
        while self.offsets and recv_ms - self.offsets[0][0] > OFFSET_WINDOW_MS:
            self.offsets.popleft()

    def offset(self):
        """Our clock minus theirs (plus the smallest network delay seen lately), in ms. None before any update."""
        return min(o for _, o in self.offsets) if self.offsets else None

    def sample(self, now_ms):
        """The other player's state to show right now, or None if nothing has arrived."""
        if not self.times:
            return None
        offset = min(o for _, o in self.offsets)
        target = now_ms - offset - self.delay

        # Drop history we no longer need (keep two samples before the target).
        cut = bisect.bisect_left(self.times, target - KEEP_MS)
        if cut > 0 and len(self.times) - cut >= 2:
            del self.times[:cut], self.states[:cut]

        i = bisect.bisect_right(self.times, target)
        if i == 0:
            return self.states[0]
        if i == len(self.times):
            # Ran out of updates (late or lost): continue briefly along the last direction, then hold.
            if len(self.times) < 2:
                return self.states[-1]
            (r0, p0, a0, _), (r1, p1, a1, m1) = self.states[-2], self.states[-1]
            t0, t1 = self.times[-2], self.times[-1]
            if r0 != r1 or t1 == t0:
                return self.states[-1]
            ahead = min(target - t1, MAX_EXTRAPOLATE_MS) / (t1 - t0)
            pos = tuple(b + (b - a) * ahead for a, b in zip(p0, p1))
            return r1, pos, a1, m1
        t0, t1 = self.times[i - 1], self.times[i]
        (r0, p0, a0, m0), (r1, p1, a1, m1) = self.states[i - 1], self.states[i]
        if r0 != r1:
            return self.states[i]  # room change: don't blend across it
        t = (target - t0) / (t1 - t0)
        pos = tuple(a + (b - a) * t for a, b in zip(p0, p1))
        return r1, pos, lerp_angle(a0, a1, t), m0  # animation: the one already reached, not the upcoming one
