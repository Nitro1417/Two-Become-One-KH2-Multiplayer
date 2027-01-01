"""The launcher's lobby: before the game is loaded, both players see each other (name, character, co-op version),
pick the run (a new game or their saves), press Ready, and start together after a countdown.

Direct mode (SIGNAL_URL = ""): uses UDP 27015 directly — requires port forwarding.
P2P mode   (SIGNAL_URL set): STUN + UDP hole punching via a lightweight signal server.
  Most connections go fully peer-to-peer. Strict-NAT fallback relays lobby traffic through
  the signal server (game traffic is always direct — it starts after the lobby handshake).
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
# Set to "yourhost:7420" (no https://) after deploying signal_server.py.
# Leave empty to use direct UDP (requires the host to forward port 27015).
SIGNAL_URL = "viaduct.proxy.rlwy.net:44996"
RELAY_URL  = SIGNAL_URL   # kept for backward compat with launcher imports
SEND_EVERY = 0.5
WAKE_TRIES = 5         # tries to reach the lobby server, 3 s apart
PEER_STALE = 3.0       # seconds without a message: the other player has left the lobby
COUNTDOWN = 3.0
# What both players need the same of (a version check: a mismatch is shown, not refused)
VERSION_FILES = ("main.py", "anim_hook.py", "party_sync.py", "revive.py", "form_standin.py", "net.py",
                 "make_v2_mod.py", "lua/kh2coop.lua", "dll/out/kh2coop.dll")
KH1_VERSION_FILES = ("net.py", "dll_bridge.py", "kh1/kh1_mode.py", "kh1/kh1coop.dll")
HERE = os.path.dirname(os.path.abspath(__file__))
# Sockets of a P2PLobby still connecting (its constructor blocks, up to 10 min waiting for a joiner), so the launcher
# can let go of UDP 27015 before main.py binds it.
_pending: set = set()


def close_pending():
    for s in list(_pending):
        try:
            s.close()
        except OSError:
            pass
    _pending.clear()


def version(game="kh2"):
    """A short hash of the co-op files both players must share."""
    h = hashlib.sha1()
    for f in KH1_VERSION_FILES if game == "kh1" else VERSION_FILES:
        try:
            h.update(open(os.path.join(HERE, f), "rb").read())
        except OSError:
            h.update(f.encode())
    return h.hexdigest()[:8]


class Lobby:
    def __init__(self, role, address, me, port=PORT):
        """role "host" or "join"; address: the host's (joiner only); me: {"name", "play_as", "run"}."""
        self.role, self.me = role, dict(me, version=version(me.get("game")), ready=False)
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


class P2PLobby:
    """STUN + UDP hole-punching lobby via signal_server.py.

    Host: code assigned by signal server, available as self.code after __init__.
    Joiner: pass the host's code as the `code` argument.

    After a successful lobby (self.go = True):
      self.peer_public_ip  — host's STUN-discovered IP (joiner passes this to main.py)
    """

    _PUNCH_MSG = b"KH2PUNCH"

    def __init__(self, role: str, code: str, me: dict, signal_url: str = SIGNAL_URL, on_code=None):
        self.role    = role
        self.me      = dict(me, version=version(me.get("game")), ready=False)
        self.peer_state, self.peer_seen = None, 0.0
        self.countdown_end   = None
        self.remaining       = None
        self.go              = False
        self.error           = None
        self.code            = None
        self.peer_public_ip  = None   # filled after hole punch; joiner passes to main.py
        self.lock            = threading.Lock()
        self._udp            = None   # UDP socket (direct mode)
        self._tcp            = None   # TCP socket (relay fallback)
        self._mode           = None   # "direct" | "relay"
        self._peer_ep        = None   # (ip, port)
        self._buf            = b""
        self.running         = False
        self._mine           = []   # sockets registered in _pending while connecting
        try:
            self._setup(role, code, signal_url, on_code)
        finally:
            for s in self._mine:
                _pending.discard(s)

    def _setup(self, role, code, signal_url, on_code):
        # ── connect to signal server ──────────────────────────────────────
        sig_host, _, sig_port_s = signal_url.rpartition(":")
        sig_host = sig_host or signal_url
        sig_port = int(sig_port_s) if sig_port_s.isdigit() else 7420
        # ── create UDP socket and discover our public endpoint via STUN ──
        try:
            udp_port = PORT if role == "host" else 0
            udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self._mine.append(udp)
            _pending.add(udp)
            udp.bind(("0.0.0.0", udp_port))
            from stun import get_public_endpoint
            my_ip, my_port = get_public_endpoint(udp)
            my_ep = f"{my_ip}:{my_port}"
        except OSError as exc:
            self.error = f"STUN failed: {exc}"
            for s in self._mine:
                s.close()
            return

        # ── connect to signal server ──────────────────────────────────────
        # Asleep (a free host stops a quiet server), it can refuse or drop the first tries while it starts.
        first = {"role": "host", "ep": my_ep} if role == "host" else {"role": "join", "code": code.upper(), "ep": my_ep}
        sig = r = None
        for attempt in range(WAKE_TRIES):
            if udp.fileno() < 0:   # (Leave was pressed)
                self.error = "left the lobby"
                return
            try:
                sig = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                self._mine.append(sig)
                _pending.add(sig)
                sig.settimeout(10)
                sig.connect((socket.gethostbyname(sig_host), sig_port))
                self._jsend(sig, first)
                r = self._jrecv(sig, timeout=10)
                if r:
                    break
                exc = "no answer"
            except OSError as e:
                exc = e
            sig.close()
            if attempt < WAKE_TRIES - 1:
                time.sleep(3)
        if not r:
            udp.close()
            self.error = f"the lobby server is down right now, try again later ({exc})"
            return

        # ── handshake with signal server ──────────────────────────────────
        try:
            if role == "host":
                if "error" in r:
                    self.error = f"server: {r['error']}"
                    sig.close(); udp.close(); return
                if not r.get("code"):   # it took the connection and hung up: the host is up, our server on it isn't
                    raise OSError("no code")
                self.code = r["code"]
                if on_code:
                    on_code(self.code)
                # wait for joiner (server sends peer ep once they connect)
                r = self._jrecv(sig, timeout=600)
                if "error" in r or "peer" not in r:
                    self.error = "no one joined the lobby"
                    sig.close(); udp.close(); return
            else:
                if "error" in r:
                    self.error = "lobby not found — check the code"
                    sig.close(); udp.close(); return
                if "peer" not in r:
                    raise OSError("no answer")
                self.code = code.upper()
        except OSError as exc:
            self.error = ("lost the lobby server while waiting: press Host lobby again" if self.code and role == "host"
                          else f"the lobby server is down right now, try again later ({exc})")
            sig.close(); udp.close()
            return

        peer_ep_str = r.get("peer", "")
        peer_ip, peer_port_s = peer_ep_str.rsplit(":", 1)
        peer_port = int(peer_port_s)
        # Same public IP = same machine or hairpin NAT; loopback always works
        if peer_ip == my_ip:
            peer_ip = "127.0.0.1"
        self._peer_ep       = (peer_ip, peer_port)
        self.peer_public_ip = peer_ip

        # ── hole punch ────────────────────────────────────────────────────
        punched = self._punch(udp, self._peer_ep)
        self._jsend(sig, {"ok": punched})
        r = self._jrecv(sig, timeout=10)

        if r.get("direct"):
            self._udp  = udp
            self._mode = "direct"
            sig.close()
        else:
            # relay fallback: lobby traffic goes through signal server TCP
            self._tcp  = sig
            self._mode = "relay"
            udp.close()

        self.running = True
        threading.Thread(target=self._loop, daemon=True).start()

    # ── helpers ───────────────────────────────────────────────────────────

    @staticmethod
    def _jsend(sock: socket.socket, obj: dict):
        sock.sendall((json.dumps(obj) + "\n").encode())

    @staticmethod
    def _jrecv(sock: socket.socket, timeout: float = 15.0) -> dict:
        buf = b""
        sock.settimeout(timeout)
        while b"\n" not in buf:
            c = sock.recv(1)
            if not c:
                return {}
            buf += c
        try:
            return json.loads(buf.decode("utf-8", errors="replace").strip())
        except ValueError:
            return {}

    def _punch(self, udp: socket.socket, peer: tuple, attempts: int = 25,
               interval: float = 0.1) -> bool:
        """Send UDP punch packets; return True when we receive one back."""
        udp.settimeout(interval)
        for _ in range(attempts):
            try:
                udp.sendto(self._PUNCH_MSG, peer)
            except OSError:
                pass
            try:
                data, addr = udp.recvfrom(64)
                if data == self._PUNCH_MSG and addr == peer:
                    for _ in range(3):   # a few more for NAT table stability
                        udp.sendto(self._PUNCH_MSG, peer)
                    return True
            except socket.timeout:
                pass
            except OSError:
                pass
        return False

    # ── public interface (matches Lobby) ──────────────────────────────────

    def set(self, **changes):
        with self.lock:
            self.me.update(changes)
            if not self.me["ready"]:
                self.countdown_end = None

    def peer(self):
        with self.lock:
            return self.peer_state if time.time() - self.peer_seen < PEER_STALE else None

    def close(self):
        self.running = False
        for s in (self._udp, self._tcp):
            if s:
                try:
                    s.close()
                except OSError:
                    pass

    # ── network loop ──────────────────────────────────────────────────────

    def _loop(self):
        last_send = 0.0
        while self.running:
            now = time.time()
            if now - last_send >= SEND_EVERY:
                last_send = now
                self._send_msg()
            if self._mode == "direct":
                self._recv_udp()
            else:
                self._recv_tcp()
            self._tick()

    def _send_msg(self):
        with self.lock:
            payload = LOBBY_MAGIC + json.dumps(
                dict(self.me, remaining=self.remaining if self.role == "host" else None)
            ).encode()
        if self._mode == "direct":
            try:
                self._udp.sendto(payload, self._peer_ep)
            except OSError:
                pass
        else:
            try:
                self._tcp.sendall(len(payload).to_bytes(4, "big") + payload)
            except OSError:
                pass

    def _recv_udp(self):
        self._udp.settimeout(0.1)
        try:
            data, _ = self._udp.recvfrom(2048)
            if not data.startswith(LOBBY_MAGIC):
                return   # ignore punch packets and stray datagrams
            self._process(data[len(LOBBY_MAGIC):])
        except (socket.timeout, OSError):
            pass

    def _recv_tcp(self):
        self._tcp.settimeout(0.1)
        try:
            chunk = self._tcp.recv(4096)
            if not chunk:
                self.running = False
                return
            self._buf += chunk
        except socket.timeout:
            return
        except OSError:
            if self.running:
                self.running = False
            return
        while len(self._buf) >= 4:
            n = int.from_bytes(self._buf[:4], "big")
            if len(self._buf) < 4 + n:
                break
            data, self._buf = self._buf[4:4 + n], self._buf[4 + n:]
            if data.startswith(LOBBY_MAGIC):
                self._process(data[len(LOBBY_MAGIC):])

    def _process(self, raw: bytes):
        try:
            state = json.loads(raw.decode("utf-8"))
        except ValueError:
            return
        if not isinstance(state, dict):
            return
        with self.lock:
            self.peer_state, self.peer_seen = state, time.time()
        if state.get("remaining") is not None and self.role == "join":
            self._follow(state["remaining"])

    def _tick(self):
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
        with self.lock:
            if not self.me["ready"]:
                self.remaining = None
                return
            self.remaining = remaining
            if remaining <= 0.25:
                self.go = True


# Keep old name as alias for any code that imported it directly.
RelayLobby = P2PLobby
