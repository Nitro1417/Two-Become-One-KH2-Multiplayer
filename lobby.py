"""The launcher's lobby: before the game is loaded, both players see each other (name, character, co-op version),
pick the run (a new game or their saves), press Ready, and start together after a countdown.

On the co-op's own port (UDP 27015, net.py), so nothing more needs forwarding: the host's lobby listens there, the
joiner's sends to it from a port of its own. Each side sends its state twice a second (LOBBY_MAGIC + JSON); the host
runs the countdown once both are ready and sends what's left of it, so both count down together whatever their
clocks. The lobby lets the port go before main.py takes it (close()).
"""
from __future__ import annotations

import hashlib
import json
import os
import socket
import threading
import time

LOBBY_MAGIC = b"KH2L"
PORT = 27015
SEND_EVERY = 0.5
PEER_STALE = 3.0       # seconds without a message: the other player has left the lobby
COUNTDOWN = 3.0
# What both players need the same of (a version check: a mismatch is shown, not refused)
VERSION_FILES = ("main.py", "anim_hook.py", "party_sync.py", "revive.py", "form_standin.py", "net.py",
                 "make_v2_mod.py", "lua/kh2coop.lua")
HERE = os.path.dirname(os.path.abspath(__file__))


def version():
    """A short hash of the co-op files both players must share."""
    h = hashlib.sha1()
    for f in VERSION_FILES:
        try:
            h.update(open(os.path.join(HERE, f), "rb").read())
        except OSError:
            h.update(f.encode())
    return h.hexdigest()[:8]


class Lobby:
    def __init__(self, role, address, me, port=PORT):
        """role "host" or "join"; address: the host's (joiner only); me: {"name", "play_as", "run"}."""
        self.role, self.me = role, dict(me, version=version(), ready=False)
        self.peer_state, self.peer_addr, self.peer_seen = None, None, 0.0
        self.countdown_end = None   # (host) when the countdown ends
        self.remaining = None       # seconds left of the countdown, None while not counting
        self.go = False             # the countdown ran out: start
        self.error = None
        self.lock = threading.Lock()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.settimeout(0.2)
        try:
            if role == "host":
                self.sock.bind(("0.0.0.0", port))
            else:
                self.peer_addr = (socket.gethostbyname(address), port)
        except OSError as e:
            self.error = f"couldn't open the lobby: {e}"
            self.sock.close()
            return
        self.running = True
        threading.Thread(target=self._loop, daemon=True).start()

    # --- what the launcher uses ----------------------------------------------------------------------
    def set(self, **changes):
        with self.lock:
            self.me.update(changes)
            if not self.me["ready"]:
                self.countdown_end = None

    def peer(self):
        """The other player's state, or None if they aren't in the lobby (now)."""
        with self.lock:
            return self.peer_state if time.time() - self.peer_seen < PEER_STALE else None

    def close(self):
        self.running = False
        try:
            self.sock.close()
        except OSError:
            pass

    # --- the network loop ------------------------------------------------------------------------------
    def _loop(self):
        last_send = 0.0
        while self.running:
            now = time.time()
            if now - last_send >= SEND_EVERY:
                last_send = now
                self._send()
            try:
                data, addr = self.sock.recvfrom(2048)
            except socket.timeout:
                data = None
            except OSError:
                if not self.running:
                    return
                data = None   # (a joiner's "port unreachable" until the host's lobby is up)
            if data and data.startswith(LOBBY_MAGIC):
                try:
                    state = json.loads(data[len(LOBBY_MAGIC):].decode("utf-8"))
                except ValueError:
                    state = None
                if isinstance(state, dict):
                    with self.lock:
                        self.peer_state, self.peer_seen = state, time.time()
                        if self.role == "host":
                            self.peer_addr = addr
                    if state.get("remaining") is not None and self.role == "join":
                        self._follow(state["remaining"])
            self._tick()

    def _send(self):
        with self.lock:
            if not self.peer_addr:
                return
            msg = dict(self.me, remaining=self.remaining if self.role == "host" else None)
            addr = self.peer_addr
        try:
            self.sock.sendto(LOBBY_MAGIC + json.dumps(msg).encode("utf-8"), addr)
        except OSError:
            pass

    def _tick(self):
        """The host counts down while both are ready (and stops if either isn't any more)."""
        if self.role != "host":
            return
        peer = self.peer()
        with self.lock:
            both = self.me["ready"] and peer is not None and peer.get("ready")
            if not both:
                self.countdown_end, self.remaining = None, None
                return
            if self.countdown_end is None:
                self.countdown_end = time.time() + COUNTDOWN
            self.remaining = max(0.0, self.countdown_end - time.time())
            if self.remaining <= 0:
                self.go = True

    def _follow(self, remaining):
        """The joiner takes the host's countdown."""
        with self.lock:
            if not self.me["ready"]:
                self.remaining = None
                return
            self.remaining = remaining
            if remaining <= 0.25:   # (the host's last message before it lets the port go may not be its 0)
                self.go = True
