"""DLL mode, "Steam friend": the two games connect through Steam by themselves (dll/src/dll/steam_link.cpp), so there is
no bridge to run. This only reads the running game's co-op log and tells the launcher how the connection is doing.

Prints "STATUS <info|warn|ok|err> <text>" lines. Ends when the game closes or the launcher's stop file appears.

    python steam_watch.py host|join <log folder> [--pid N] [--game kh1]
"""
import argparse
import csv
import glob
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.append(os.path.join(HERE, "kh1"))   # kh1_mode.py, if KH1 is installed
GAME_EXE = "KINGDOM HEARTS II FINAL MIX.exe"
START_WAIT = 90   # seconds for the game to appear

# What the launcher shows for a log line (text in the line, colour, host's text, joiner's text; None = not for them)
READY_JOIN = "On your friend in Steam's friends list, right-click and pick Join Game"
EVENTS = [
    ("steam link: ready as", "warn", "Steam is ready: load your save with LOAD (CO-OP)", READY_JOIN),
    ("steam link: joinable", "warn", "Your friend can now pick Join Game on you in Steam", None),
    ("steam link: not joinable", "warn", "Load your save with LOAD (CO-OP) so your friend can join", None),
    ("steam link: Join Game: connecting", "warn", None, "Joining your friend: load your save with LOAD (CO-OP)"),
    ("game connected", "ok", "Connected: playing together", "Connected: playing together"),
    ("game is back", "ok", "Connected: playing together", "Connected: playing together"),
    ("link watch: connection lost", "warn", "Your friend's connection was lost: waiting for them",
     "Connection lost: waiting for the host"),
    ("not on your Steam friends list", "err", "Someone who isn't on your Steam friends list tried to join", None),
    ("steam link: the Steam connection to", "warn", "The Steam connection dropped: waiting for it",
     "The Steam connection dropped: waiting for it"),
    ("Steam connection OFF", "err", "Steam's connection doesn't work with this game version: use a lobby code",
     "Steam's connection doesn't work with this game version: use a lobby code"),
    ("Steam still not ready", "err", "Steam isn't answering: is it open and online?",
     "Steam isn't answering: is it open and online?"),
]


def status_for(line, role, events=EVENTS):
    for text, color, host, join in events:
        if text in line:
            shown = host if role == "host" else join
            return (color, shown) if shown else None
    return None


def game_pids(exe=GAME_EXE):
    out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {exe}", "/FO", "CSV", "/NH"], capture_output=True,
                         text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    return {int(r[1]) for r in csv.reader(out.splitlines()) if len(r) > 1 and r[1].isdigit()}


def find_log(folder, pids, pid, name="kh2coop"):
    """The log of our game (kh2coop_<pid>.log); without a known pid, the newest one of a running game."""
    logs = {}
    for path in glob.glob(os.path.join(folder, f"{name}_*.log")):
        m = re.search(name + r"_(\d+)\.log$", path)
        if m and int(m.group(1)) in pids:
            logs[int(m.group(1))] = path
    if pid in logs:
        return pid, logs[pid]
    return max(logs.items(), key=lambda i: os.path.getmtime(i[1]), default=(None, None))


def say(color, text):
    print(f"STATUS {color} {text}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("role", choices=["host", "join"])
    ap.add_argument("logs")
    ap.add_argument("--pid", type=int)
    ap.add_argument("--game", choices=["kh1", "kh2"], default="kh2")
    args = ap.parse_args()
    exe, name, events, title = GAME_EXE, "kh2coop", EVENTS, "KINGDOM HEARTS II FINAL MIX"
    if args.game == "kh1":
        import kh1_mode
        exe, name, events, title = kh1_mode.GAME_EXE, kh1_mode.LOG_NAME, kh1_mode.EVENTS, "KINGDOM HEARTS FINAL MIX"
    stop_file = os.path.join(HERE, f"stop_{args.pid}.flag" if args.pid else "stop.flag")
    say("warn", "Starting: the game connects through Steam" if args.pid or game_pids(exe) else
        f"Starting through Steam. If its menu opens, pick {title}")
    began, seen, checked = time.time(), False, 0.0
    log, game, rest = None, None, ""
    while not os.path.exists(stop_file):
        if time.time() - checked > 2:
            checked, pids = time.time(), game_pids(exe)
            if log is None:
                game, path = find_log(args.logs, pids, args.pid, name)
                if path:
                    log = open(path, encoding="utf-8", errors="replace")
            seen = seen or bool(pids)
            if (game and game not in pids) or (seen and not pids):
                print("The game closed", flush=True)
                return
            if not seen and time.time() - began > START_WAIT:
                print("The game didn't start", flush=True)
                return
        if log:
            rest += log.read()
            *lines, rest = rest.split("\n")
            for line in lines:
                found = status_for(line, args.role, events)
                if found:
                    say(*found)
        time.sleep(0.25)
    print("Stopped watching (the game's own connection goes on until it's closed)", flush=True)


if __name__ == "__main__":
    main()
