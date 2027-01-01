"""DLL mode: carry the in-game DLL's packets over our own connection (lobby, room codes, NAT punching, relay).

The DLL (dll/, from TCM-Murray's KH2 co-op) talks plain UDP. dll_mode.write_game_ini points it at this bridge on
127.0.0.1, and the bridge passes each packet through net.Link as a DLL_MAGIC packet, both ways:
  host: the host's DLL listens on GAME_PORT; the bridge sends the other side's packets to it from its own socket,
        so the DLL learns the bridge as "the other player's address" and answers there.
  join: the joiner's DLL sends to 127.0.0.1:BRIDGE_PORT (its LOCAL_IP); the bridge notes where they come from.

Usage (the launcher starts it in DLL mode, with main.py's first arguments):
    python dll_bridge.py host
    python dll_bridge.py join <host address>
"""
import argparse
import json
import os
import socket
import sys
import time

from net import Link

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.append(os.path.join(HERE, "kh1"))   # kh1_mode.py, if KH1 is installed
GAME_PORT = 27701     # the DLL's own port (dll/src/dll/common.hpp kDefaultPort)
BRIDGE_PORT = 27711   # the joiner's DLL sends here (dll_mode.write_game_ini: LOCAL_IP=127.0.0.1:27711)


class Kh1Log:
    """The running KH1's own log, a look twice a second. tick() is False once the game has closed."""
    def __init__(self, folder, pid, role):
        self.folder, self.pid, self.role = folder, pid, role
        self.log, self.rest, self.seen, self.at, self.alive_at = None, "", False, 0.0, 0.0

    def tick(self):
        import kh1_mode
        import steam_watch
        now = time.time()
        if now - self.at < 0.5:
            return True
        self.at = now
        if now - self.alive_at > 3:
            self.alive_at, pids = now, steam_watch.game_pids(kh1_mode.GAME_EXE)
            if self.seen and not pids:
                return False
            self.seen = self.seen or bool(pids)
            if self.log is None:
                path = steam_watch.find_log(self.folder, pids, self.pid, kh1_mode.LOG_NAME)[1]
                self.log = open(path, encoding="utf-8", errors="replace") if path else None
        if self.log:
            *lines, self.rest = (self.rest + self.log.read()).split("\n")
            for line in lines:
                found = steam_watch.status_for(line, self.role, kh1_mode.EVENTS)
                if found:
                    steam_watch.say(*found)
        return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("role", choices=["host", "join"])
    ap.add_argument("host_ip", nargs="?")
    ap.add_argument("--pid", type=int)
    ap.add_argument("--kh1-logs", help="KH1: the folder its log is in, to say how the game itself is doing")
    args, _ = ap.parse_known_args()
    with open(os.path.join(HERE, "config.json")) as f:
        port = json.load(f)["network"]["port"]
    link = Link(port, args.host_ip if args.role == "join" else None)
    local = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    if args.role == "join":
        local.bind(("127.0.0.1", BRIDGE_PORT))
        dll = None                         # learned from the DLL's first packet
    else:
        local.bind(("127.0.0.1", 0))
        dll = ("127.0.0.1", GAME_PORT)
    local.setblocking(False)
    stop_file = os.path.join(HERE, f"stop_{args.pid}.flag" if args.pid else "stop.flag")
    print(f"DLL bridge ({args.role}) on {local.getsockname()[1]}, game port {GAME_PORT}", flush=True)
    up, sent, got, shown = False, 0, 0, time.time()
    watch = Kh1Log(args.kh1_logs, args.pid, args.role) if args.kh1_logs else None
    while not os.path.exists(stop_file):
        busy = False
        while True:   # our DLL -> the other player
            try:
                data, addr = local.recvfrom(65536)
            except (BlockingIOError, ConnectionResetError):
                break
            if args.role == "join":
                dll = addr
            link.send_dll(data)
            sent += 1
            busy = True
        link.poll()   # the other player -> our DLL
        for data in link.dll_in:
            if dll:
                try:
                    local.sendto(data, dll)
                except OSError:
                    pass
            got += 1
            busy = True
        link.dll_in.clear()
        if link.heard_at and not up and time.time() - link.heard_at < 2:
            up = True
            print("Other player connected", flush=True)
        elif up and time.time() - link.heard_at > 10:
            up = False
            print("Other player gone", flush=True)
        if watch and not watch.tick():
            print("The game closed", flush=True)
            return
        if time.time() - shown > 10:
            print(f"bridge: {sent} sent, {got} received", flush=True)
            shown = time.time()
        if not busy:
            time.sleep(0.002)
    print("stop.flag found, stopping", flush=True)


if __name__ == "__main__":
    main()
