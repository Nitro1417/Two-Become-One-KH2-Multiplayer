"""The co-op options in the game's Config menu (config_menu.py), kept working for as long as the game runs.

Started by the launcher next to the save page (one thread per game process, from the title screen on):
- puts the rows into the Config menu (once the pause menu is closed), with the choices saved last time;
- saves a changed choice (the launcher's settings, via the save callback).
The rows act in game by themselves (Enemy HP: config_menu.py's spawn hook), so nothing else is needed here.
main.py syncs the choices with the other player (OptionSync): both games must scale enemies alike (enemies.py
matches enemies by max HP); it writes theirs into the menu.
"""
from __future__ import annotations

import threading
import time

import config_menu
from memory import GameMemory

GAME = "KINGDOM HEARTS II FINAL MIX.exe"


def run(mem, log, saved, save, stop):
    menu = config_menu.ConfigMenu(mem, log)
    values = {config_menu.GAME_ROWS + i: v for i, v in enumerate(saved or [])
              if i < len(config_menu.ROWS) and v < len(config_menu.ROWS[i][1])}
    while not stop.is_set():
        ok = menu.install(values)
        if ok:
            break
        if ok is False:
            return
        stop.wait(0.5)                              # (pause menu open)
    if stop.is_set():
        return
    last = None
    while not stop.is_set():
        vals = list(menu.values())
        if vals != last:
            if last is not None:
                log(f"enemy HP: {menu.enemy_hp_percent()}%")
                if save:
                    save(vals)
            last = vals
        stop.wait(0.25)


class OptionSync:
    """main.py: keeps both players' co-op Config rows alike. The latest change wins (each change gets a number one
    past the highest seen); a tie goes to the host. Sent twice a second, as a sync message {"opts": [..], "ov": n}."""

    def __init__(self, mem, send, role, log=print):
        self.menu = config_menu.ConfigMenu(mem, log)
        self.send, self.host, self.log = send, role == "host", log
        self.vals, self.ver, self.last_send = None, 0, 0.0

    def receive(self, msg):
        """a sync message; True if it was ours"""
        if "opts" not in msg:
            return False
        theirs, ver = list(msg["opts"]), int(msg.get("ov", 0))
        if self.vals is None or theirs == self.vals:
            self.ver = max(self.ver, ver)
            return True
        if ver > self.ver or (ver == self.ver and not self.host):
            self.menu.set_values(theirs)
            self.vals, self.ver = list(self.menu.values()), ver
            names = [f"{r[0]} {r[1][v]}" for r, v in zip(config_menu.ROWS, self.vals) if v < len(r[1])]
            self.log("the other player's Config: " + ", ".join(names))
        return True

    def tick(self):
        if not self.menu.installed and not self.menu.attach():
            return                                  # (the launcher's game_options thread hasn't put it in yet)
        vals = list(self.menu.values())
        if self.vals is not None and vals != self.vals:
            self.ver += 1                           # (we changed it)
        self.vals = vals
        now = time.time()
        if now - self.last_send >= 0.5:
            self.send({"opts": vals, "ov": self.ver})
            self.last_send = now


def start(pid=None, log=print, saved=None, save=None):
    """run on a daemon thread; returns (thread, stop event). saved: our rows' choices from last time (list)."""
    stop = threading.Event()

    def go():
        mem, end = None, time.time() + 120
        while mem is None and not stop.is_set():
            try:
                mem = GameMemory(GAME, pid=pid)
                if not mem.base:
                    mem = None
                    raise OSError("the game isn't up yet")
            except Exception as e:                  # (incl. ctypes errors while the process is still starting)
                if time.time() > end:
                    log(f"game options: {e}")
                    return
                stop.wait(0.5)
        try:
            run(mem, log, saved, save, stop)
        except (RuntimeError, OSError):
            pass                                    # the game closed
    t = threading.Thread(target=go, daemon=True, name="game_options")
    t.start()
    return t, stop


if __name__ == "__main__":
    print("watching (Ctrl+C to stop)")
    try:
        t, s = start(saved=None, save=lambda v: print("save", v))
        while t.is_alive():
            t.join(0.5)
    except KeyboardInterrupt:
        pass
