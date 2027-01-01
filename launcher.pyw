"""KH1 and KH2 co-op launcher, modern edition: the same logic as launcher_classic.pyw (setup checks, auto mod build, lobby, starting
main.py, updates) behind an HTML/CSS window (pywebview, Edge WebView2). Double-click this file.

launcher_classic.pyw's Launcher class runs unchanged on its own thread here: its Tk variables and widgets are replaced by
small stand-ins that just remember their values, and the page reads them every quarter second (Api.state). Falls
back to the classic launcher_classic.pyw if pywebview can't be installed or started.
"""
import heapq
import importlib.util
import itertools
import os
import subprocess
import sys
import threading
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "kh1")]   # (kh1: the KH1 mod's own files)
NO_WINDOW = 0x08000000
DISCORD = "https://discord.gg/CtEfZQmGVh"


def _ensure_webview():
    try:
        import webview  # noqa: F401
        return True
    except ImportError:
        pass
    exe = sys.executable
    if os.path.basename(exe).lower() == "pythonw.exe":
        exe = os.path.join(os.path.dirname(exe), "python.exe")
    try:
        subprocess.run([exe, "-m", "pip", "install", "--quiet", "pywebview"], creationflags=NO_WINDOW, timeout=600)
        import webview  # noqa: F401
        return True
    except Exception:
        return False


def _classic():
    subprocess.Popen([sys.executable, os.path.join(HERE, "launcher_classic.pyw")], cwd=HERE)
    sys.exit(0)


# --- launcher_classic.pyw, loaded as a module ---------------------------------------------------------------------
_spec = importlib.util.spec_from_file_location("kh2launcher", os.path.join(HERE, "launcher_classic.pyw"))
L = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(L)


class Var:
    """Stands in for tk.StringVar / tk.BooleanVar."""
    def __init__(self, master=None, value=None):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


# (launcher_classic.pyw writes getattr(self, "local_mode", tk.BooleanVar()): no Tk root here, so tk must make these)
L.tk = types.SimpleNamespace(StringVar=Var, BooleanVar=Var)


class Widget:
    """Stands in for the Tk widgets launcher_classic.pyw configures: remembers text / disabled / shown."""
    def __init__(self, text="", disabled=False, shown=True):
        self.text, self.disabled, self.shown = text, disabled, shown

    def configure(self, text=None, state=None, disabled=None, **_):
        if text is not None:
            self.text = text
        if state is not None:
            self.disabled = state == "disabled"
        if disabled is not None:
            self.disabled = disabled

    kh_configure = config = configure

    def kh_set_disabled(self, d):
        self.disabled = d

    def cget(self, key):
        return self.text if key == "text" else None

    def pack(self, *_, **__):
        self.shown = True

    def pack_forget(self):
        self.shown = False

    def lift(self, *_):
        pass

    def as_dict(self):
        return {"text": self.text, "disabled": self.disabled, "shown": self.shown}


class Loop:
    """Stands in for the Tk root: after() runs callbacks in order on one thread, as Tk's main loop did."""
    def __init__(self):
        self.q, self.n, self.cv, self.alive = [], itertools.count(), threading.Condition(), True
        self.on_destroy = None

    def after(self, ms, fn=None, *args):
        with self.cv:
            heapq.heappush(self.q, (time.time() + ms / 1000, next(self.n), fn, args))
            self.cv.notify()

    def run(self):
        while self.alive:
            with self.cv:
                while self.alive and (not self.q or self.q[0][0] > time.time()):
                    self.cv.wait(max(0.0, self.q[0][0] - time.time()) if self.q else None)
                if not self.alive:
                    return
                _, _, fn, args = heapq.heappop(self.q)
            try:
                fn(*args)
            except Exception as e:   # (Tk would print the traceback and keep going)
                import traceback
                traceback.print_exc()
                try:
                    app.write(f"Launcher error: {e}")
                except Exception:
                    pass

    def destroy(self):
        self.alive = False
        with self.cv:
            self.cv.notify()
        if self.on_destroy:
            self.on_destroy()

    def update_idletasks(self):
        pass

    def clipboard_clear(self):
        pass

    def clipboard_append(self, _):
        pass


COLOR_NAME = {L.S_OK: "ok", L.S_WARN: "warn", L.S_INFO: "info", L.S_ERR: "err"}


class WebLauncher(L.Launcher):
    def __init__(self, root):   # (launcher_classic.pyw's __init__ builds the Tk window: this sets the same state instead)
        self.root = root
        self.proc = None
        import queue
        self.lines = queue.Queue()
        self.last_update, self.updates, self.connected_from = 0.0, 0, None
        self.waiting_since, self.openkh = None, None
        self.echo_proc, self.lobby, self.go_at = None, None, None
        self.settings = dict(L.DEFAULTS)
        try:
            import json
            self.settings.update(json.load(open(L.SETTINGS)))
        except (OSError, ValueError):
            pass
        s = self.settings
        self.play_as, self.role, self.address = Var(value=s["play_as"]), Var(value=s["role"]), Var(value=s["address"])
        self.local_mode = Var(value=s.get("local_mode", False))
        self._code_var = Var(value=s.get("address", ""))
        self.game = Var(value="kh1" if s.get("game") == "kh1" else "kh2")
        self.play_as_kh1 = Var(value=s.get("play_as_kh1", "sora"))
        self.lobby_me, self.lobby_peer, self.lobby_note = Var(value=""), Var(value=""), Var(value="")
        self.name, self.run = Var(value=s["name"]), Var(value=s["run"])
        self.share, self.adopt = Var(value=s["share"]), Var(value=s["adopt"])
        self.enemy_sync, self.together = Var(value=s["enemy_sync"]), Var(value=s["travel_together"])
        self.hud, self.check_updates = Var(value=s["hud"]), Var(value=s.get("check_updates", True))
        self.dll_mode = Var(value=s.get("dll_mode", True))
        import dll_mode as _dm
        for _k, (_ini, _d) in _dm.PLAYER_OPTIONS.items():   # the DLL's own options (kh2coop_player.ini)
            setattr(self, _k, Var(value=s.get(_k, _d)))
        self._kh2_connection = (self.role.get(), self.local_mode.get())
        self.role_from_character()
        self.kh1_camera = Var(value=s.get("kh1_camera", True))
        self.mods, self.mods_looking, self.mods_checked, self.mods_fetched = None, False, 0.0, False   # (_mods_card)
        self.mod_waiting, self.mod_open, self.mod_frac, self.mod_busy, self.mod_file = None, False, 0.0, None, None
        self.status = Var(value="Ready to play")
        self.status_color, self.note_color = "info", "info"
        self.lobby_btn, self.ready_btn, self.leave_btn = Widget("Host lobby"), Widget("Ready", True), Widget("Leave", True)
        self.start_btn, self.stop_btn, self.echo_btn = Widget("Play"), Widget("Stop", True), Widget("Echo test")
        self._code_display, self._copy_btn = Widget(""), Widget("", shown=False)
        self._update_lbl, self._update_banner = Widget(""), Widget(shown=False)
        self.adopt_box, self._addr_row, self.address_entry = Widget(), Widget(), Widget()
        self.log_lines, self.log_seq = [], 0
        # one-click install (installer.py): what's missing, and the running install's progress
        self.install_todo, self.install_checked, self.installing = None, 0.0, False
        self.install_text, self.install_frac = "", 0.0
        self._sync_role()
        self.root.after(200, self.tick)
        self._auto_check()

    # --- KH1 (kh1_mode.py) --------------------------------------------------------------------------------------
    def kh1(self):
        return self.game.get() == "kh1"

    def role_from_character(self):
        """KH1 and KH2's DLL mode: Sora hosts and the friend (Roxas; Riku or Kairi) joins; online only (for now)."""
        if self.kh1() or self.dll_mode.get():
            self.role.set("host" if self._me()["play_as"] == "sora" else "join")
            self.local_mode.set(False)

    def _me(self):
        me = dict(super()._me(), game=self.game.get())
        if self.kh1():
            me["play_as"] = self.play_as_kh1.get()
        return me

    def kh2_connection(self):
        return self._kh2_connection if self.kh1() else super().kh2_connection()

    def save_settings(self):
        self.settings.update(game=self.game.get(), play_as_kh1=self.play_as_kh1.get(), kh1_camera=self.kh1_camera.get())
        super().save_settings()

    def pick_kh(self, game):
        """The KH1 / KH2 switch at the top of the page."""
        if game not in ("kh1", "kh2") or game == self.game.get() or self.proc or self.waiting_since or self.installing \
                or self.start_btn.disabled:
            return   # (one of them is running or starting)
        if self.lobby or getattr(self, "_lobby_connecting", False):
            self.leave_lobby()
        if game == "kh1":   # KH1 sets both for itself: KH2 gets its own back
            self._kh2_connection = (self.role.get(), self.local_mode.get())
        else:
            self.role.set(self._kh2_connection[0])
            self.local_mode.set(self._kh2_connection[1])
        self.solo = False
        self.game.set(game)
        self._game_pid, self.install_todo, self.install_checked = None, None, 0.0
        self.role_from_character()
        self._sync_role()
        self.save_settings()
        self.set_status("Ready to play")

    def kh1_solo(self):
        """The arrow menu's solo test: KH1 with a copy of the player instead of a friend."""
        if self.kh1() and not self.proc and not self.lobby and not self.start_btn.disabled:
            self.solo = True
            self.start()

    # The other mods for KH1 (kh1_mode.py): what is on GitHub comes by itself, in the background. What only Nexus may hand out
    # needs the player's own click there: a card opens the page, and the launcher takes the file from Downloads. PLAY never waits.
    def _mods_card(self):
        """What the page shows about the next one of those, None = nothing to ask."""
        if not self.kh1() or self.proc or self.waiting_since or self.installing or self.install_todo or not L.kh1_installed():
            return None
        every = 3 if self.mod_waiting or self.mods is None else 600
        if not self.mods_looking and time.time() - self.mods_checked > every:
            self.mods_looking = True
            threading.Thread(target=self._mods_look, daemon=True).start()
        left = [m for m in self.mods or () if m[0] == self.mod_waiting or m[0] not in self.settings.get("kh1_mods_no", ())]
        if not left:
            return None
        now = self.mod_busy or self.mod_waiting
        key, name, why, _ = next((m for m in left if m[0] == now), left[0])
        return {"name": name, "why": why, "left": len(left), "waiting": key == self.mod_waiting,
                "done": round(self.mod_frac, 2) if key == self.mod_busy else 0}

    def _mods_look(self):
        """(background thread) Gets what it can get, takes what the player has downloaded already, and sees what is missing."""
        missing, say, waiting, fetched, gone, status = [], [], self.mod_waiting, self.mods_fetched, False, None
        picked, self.mod_file = self.mod_file, None
        try:
            import installer
            import kh1_mode
            game = L.find_game_dir(self.settings.get("game_dir", ""))
            openkh = installer.openkh_folder(game) if game else None
            if openkh and hasattr(kh1_mode, "NEXUS") and L.game_running(exe=L.KH1_EXE):   # (a running game holds its files)
                missing, self.mod_file = list(self.mods or ()), picked
                if waiting or picked:
                    status = ("Close KH1: then the launcher puts the mod in", L.S_WARN)
            elif openkh and hasattr(kh1_mode, "NEXUS"):
                if not fetched:
                    got, wrong = kh1_mode.get_mods(openkh, game, self.kh1_camera.get())
                    say += [f"KH1: {name} is in" for name in got] + [f"KH1: {w}" for w in wrong]
                    fetched = not wrong
                if picked:
                    def progress(frac):
                        self.mod_busy, self.mod_frac = waiting, frac
                    try:
                        if not kh1_mode.take_file(picked, openkh, game, progress):
                            status = ("That file isn't one of these mods: pick the one you downloaded from Nexus", L.S_ERR)
                    except Exception as e:
                        status = (str(e), L.S_ERR)
                for key, name, _, page in kh1_mode.NEXUS:   # (without a click too: who has the download wants the mod)
                    if kh1_mode.has_mod(key, openkh, game) or key != waiting and key in self.settings.get("kh1_mods_no", ()):
                        continue

                    def progress(frac, key=key):
                        self.mod_busy, self.mod_frac = key, frac
                    try:
                        if kh1_mode.take_mod(key, openkh, game, progress=progress):
                            say.append(f"KH1: {name} is in")
                        elif key == waiting and self.mod_open:
                            self.mod_open = False
                            self.root.after(0, lambda page=page: self.open_page(page))
                    except Exception as e:
                        if key == waiting:
                            raise
                        say.append(f"KH1: {name}: {e}")
                missing = [m for m in kh1_mode.NEXUS if not kh1_mode.has_mod(m[0], openkh, game)]
                gone = bool(waiting) and all(m[0] != waiting for m in missing)
        except Exception as e:
            say.append(f"KH1: the other mods: {e}")
            if waiting:
                missing, gone = list(self.mods or ()), True   # (not again and again: the card offers it once more)

        def done():
            self.mod_busy, self.mod_frac = None, 0.0
            for line in say:
                self.write(line)
            if status:
                self.set_status(*status)
            if gone and self.mod_waiting == waiting:
                self.mod_waiting = None
                if any(m[0] == waiting for m in missing):
                    self.set_status(say[-1][5:], L.S_ERR)
                else:
                    self.set_status("It's in: it counts the next time you press Play", L.S_OK)
            self.mods, self.mods_fetched, self.mods_looking, self.mods_checked = missing, fetched, False, time.time()
        self.root.after(0, done)

    def get_mod(self):
        """Get it / Open page again, on the card."""
        no = self.settings.get("kh1_mods_no", ())
        key = self.mod_waiting or next((m[0] for m in self.mods or () if m[0] not in no), None)
        if key:
            self.mod_waiting, self.mod_open, self.mods_checked = key, True, 0.0   # (the page opens if it isn't in Downloads yet)

    def pick_mod(self):
        """Choose file, on the card: wherever the download is, whatever it is called."""
        res = window.create_file_dialog(webview.FileDialog.OPEN, file_types=("Downloaded mod (*.zip;*.rar;*.7z;*.kh1pcpatch)",)) if window else None
        if res:
            self.take_picked(res[0] if isinstance(res, (list, tuple)) else res)

    def take_picked(self, path):
        import kh1_mode
        if not hasattr(kh1_mode, "take_file"):
            return self.set_status("Update KH1 first: Check for updates in the arrow menu", L.S_ERR)
        self.mod_file, self.mods_checked = path, 0.0

    def open_page(self, url):
        os.startfile(url)

    def no_mod(self):
        """Cancel the waiting, or No thanks: then it isn't asked again (the arrow menu does)."""
        if self.mod_waiting:
            self.mod_waiting, self.mod_frac = None, 0.0
            return
        no = list(self.settings.get("kh1_mods_no", ()))
        self.settings["kh1_mods_no"] = no + [m[0] for m in self.mods or () if m[0] not in no][:1]
        self.save_settings()

    def ask_mods_again(self):
        """The arrow menu's "Get the other KH1 mods"."""
        if self.install_todo or not L.kh1_installed():
            return self.set_status("Press INSTALL first")
        self.settings["kh1_mods_no"] = []
        self.save_settings()
        self.mods_fetched, self.mods_checked = False, 0.0
        if self.mods is not None and not self.mods:
            self.set_status("You have all the KH1 mods", L.S_OK)

    def not_solo(self, then):
        """PLAY or the lobby: a solo test that never got to start is forgotten."""
        self.solo = False
        then()

    def steam_mode(self):
        return (self.kh1() and getattr(self, "solo", False)) or super().steam_mode()   # (solo: no connection, only the log is watched)

    def finished(self):
        self.solo = False
        super().finished()

    def _dll_launch(self, game_dir):
        """PLAY (background thread). Whatever goes wrong, the button comes back and says so."""
        try:
            self._launch(game_dir)
        except Exception as e:
            self.solo = False
            msg = f"Couldn't start: {e}"
            self.root.after(0, lambda: (self.write(msg), self.set_status(msg, L.S_ERR),
                                        self.start_btn.configure(state="normal")))

    def _launch(self, game_dir):
        if not self.kh1():
            if L.game_running(exe=L.KH1_EXE):   # (both use the same ports)
                msg = "Close KH1 first, then press Play"
                self.root.after(0, lambda: (self.write(msg), self.set_status(msg, L.S_ERR),
                                            self.start_btn.configure(state="normal")))
                return
            return super()._dll_launch(game_dir)
        import dll_mode
        import installer

        def fail(msg):
            self.solo = False
            self.root.after(0, lambda: (self.write(f"KH1: {msg}"), self.set_status(msg, L.S_ERR),
                                        self.start_btn.configure(state="normal")))
        if not L.kh1_installed():
            return fail("The KH1 co-op files are missing: press INSTALL")
        import kh1_mode
        if kh1_mode.LAUNCHER_API > L.KH1_API:
            return fail("This KH1 version needs a newer launcher: Check for updates in the arrow menu")
        if not os.path.exists(os.path.join(game_dir, kh1_mode.GAME_EXE)):
            return fail("This game folder has no KH1 Final Mix in it")
        if L.game_running():
            return fail("Close KH2 first, then press Play")
        openkh = installer.openkh_folder(game_dir)
        if not openkh:
            return fail("Couldn't find the OpenKH folder: press INSTALL")
        running, steam = L.game_running(exe=kh1_mode.GAME_EXE), self.steam_mode()
        try:
            if kh1_mode.install(openkh) and running:
                return fail("Close KH1 first, then press Play: it started without the newest co-op files")
            if dll_mode.steam_version(game_dir) and not running:
                if not L.steam_running():
                    return fail("Open Steam and sign in first, then press Play")
                if not L.steam_signed_in():
                    return fail("Steam is open but not signed in: sign in, then press Play")
            if kh1_mode.write_game_ini(game_dir, self.play_as_kh1.get(), self.name.get(), self._code_var.get(),
                                       steam, getattr(self, "solo", False)) and running:
                return fail("Close KH1 first, then press Play: the way you connect has changed")
        except PermissionError:
            return fail("Close KH1 first, then press Play: the co-op files are in use" if running else
                        "Windows didn't let the launcher write the co-op files in the game or OpenKH folder")
        except (OSError, RuntimeError) as e:
            return fail(str(e))
        self._dll_logs = kh1_mode.dll_folder(openkh)
        self.root.after(0, lambda: self._dll_start(game_dir, steam, fail,
                                                   "Load your save: you see each other when you're in the same room"))

    # --- what the Tk version drew -------------------------------------------------------------------------------
    def write(self, text):
        for line in text.rstrip("\n").split("\n"):
            self.log_seq += 1
            self.log_lines.append((self.log_seq, line))
        del self.log_lines[:-500]

    def set_status(self, text, color=L.S_INFO):
        self.status.set(text)
        self.status_color = COLOR_NAME.get(color, "info")

    def set_lobby_note(self, text, color=L.S_INFO):
        self.lobby_note.set(text)
        self.note_color = COLOR_NAME.get(color, "info")

    def _sync_role(self):
        joining = self.role.get() == "join"
        self._addr_row.shown = joining and not self.local_mode.get()
        self.adopt_box.disabled = not (joining and self.share.get())
        self.lobby_btn.text = "Join lobby" if joining else "Host lobby"

    def pick_game(self):
        res = window.create_file_dialog(webview.FileDialog.FOLDER) if window else None
        d = res[0] if res else None
        if d and os.path.exists(os.path.join(d, L.GAME_EXE)):
            self.settings["game_dir"] = os.path.normpath(d)
            self.save_settings()
            self.set_status("Game folder set", L.S_OK)
        elif d:
            self.set_status(f"That folder doesn't have {L.GAME_EXE}", L.S_ERR)

    def _install_state(self):
        """What the INSTALL button needs: checked again every few seconds (file checks only)."""
        if not self.installing and time.time() - self.install_checked > 4:
            self.install_checked = time.time()
            game = L.find_game_dir(self.settings.get("game_dir", ""))
            if not game:
                self.install_todo = ["game"]
            else:
                try:
                    import installer
                    self.install_todo = installer.missing(game, self.game.get()) \
                        if self.dll_mode.get() or self.kh1() else []
                    if self.kh1() and not L.kh1_installed():
                        self.install_todo.append("kh1")
                except Exception:
                    self.install_todo = []
        return {"needed": bool(self.install_todo) or self.installing, "busy": self.installing,
                "noGame": self.install_todo == ["game"], "text": self.install_text, "frac": self.install_frac}

    def check_for_updates(self):
        """The arrow menu > Check for updates."""
        self.set_status("Checking for updates...", L.S_INFO)
        threading.Thread(target=self._check_update, args=(True,), daemon=True).start()

    def copy_logs(self):
        """⌄ menu > Copy logs: the newest logs in a zip on the Desktop, the file on the clipboard (logs_pack.py)."""
        import logs_pack
        game = L.find_game_dir(self.settings.get("game_dir", ""))
        lines = [line for _, line in self.log_lines]

        def work():
            try:
                path = logs_pack.make(game, lines)
                logs_pack.to_clipboard(path)
            except Exception as e:
                on_loop(lambda: self.set_status(f"Couldn't copy the logs: {e}", L.S_ERR))
                return
            on_loop(lambda: (self.write("Logs saved: " + path),
                             self.set_status("Logs copied: paste them into Discord (Ctrl+V). Also on your Desktop.",
                                             L.S_OK)))
        threading.Thread(target=work, daemon=True).start()

    def run_install(self):
        if self.installing:
            return
        game = L.find_game_dir(self.settings.get("game_dir", ""))
        if not game:
            self.set_status("Pick the game's folder first: Settings > Game folder", L.S_ERR)
            return
        import installer
        self.installing, self.install_text, self.install_frac = True, "Starting the install", 0.0
        which = self.game.get()
        self.write("Install: " + (", ".join(installer.missing(game, which)) or "nothing missing"))

        def report(text, frac):
            if text != self.install_text:
                self.write(f"Install: {text}")
            self.install_text, self.install_frac = text, frac

        def work():
            why = self._get_kh1(report) if which == "kh1" and not L.kh1_installed() else None
            why = why or installer.install(game, report, which)
            def done():
                self.installing, self.install_checked = False, 0.0
                if why:
                    self.write(f"Install: {why}")
                    self.set_status(why, L.S_ERR)
                else:
                    self.set_status("Installed: press Play", L.S_OK)
            self.root.after(0, done)
        threading.Thread(target=work, daemon=True).start()

    def _get_kh1(self, report):
        """INSTALL for KH1: its newest release into our kh1 folder. What went wrong, or None."""
        report("Downloading the KH1 co-op files", 0.0)
        try:
            tag, url = L.latest_release(L.KH1_REPO)
            if not url:
                return "KH1 co-op has no release to download yet"
            L.install_release("kh1", tag, url)
        except Exception as e:
            return f"Couldn't download the KH1 co-op files: {e}"
        self.write(f"Install: KH1 co-op {tag}")

    def state(self, since):
        busy = bool(self.proc or self.waiting_since)
        updates = getattr(self, "_updates", None)
        return {
            "status": self.status.get(), "statusColor": self.status_color, "busy": busy,
            "connected": bool(self.proc and self.last_update and time.time() - self.last_update < 3),
            "game": self.game.get(), "start": self.start_btn.as_dict(), "stop": self.stop_btn.as_dict(), "echo": self.echo_btn.as_dict(),
            "lobbyBtn": self.lobby_btn.as_dict(), "readyBtn": self.ready_btn.as_dict(),
            "leaveBtn": self.leave_btn.as_dict(),
            "inLobby": bool(self.lobby or getattr(self, "_lobby_connecting", False)),
            "code": self._code_display.text, "lobbyMe": self.lobby_me.get(), "lobbyPeer": self.lobby_peer.get(),
            "lobbyNote": self.lobby_note.get(), "noteColor": self.note_color,
            "showCode": self._addr_row.shown, "adoptDisabled": self.adopt_box.disabled,
            "update": {"tag": updates[0][1] if updates else None, "text": self._update_lbl.text.strip(), "shown": self._update_banner.shown},
            "log": [l for l in self.log_lines if l[0] > since],
            "install": self._install_state(), "kh1Version": L.local_version("kh1"),
            "mods": self._mods_card(),
        }


# --- the page's API -----------------------------------------------------------------------------------------------
SETTING_VARS = {"game": "game", "play_as_kh1": "play_as_kh1", "kh1_camera": "kh1_camera", "play_as": "play_as", "role": "role", "local_mode": "local_mode", "code": "_code_var",
                "address": "address", "name": "name", "run": "run", "share": "share", "adopt": "adopt",
                "enemy_sync": "enemy_sync", "travel_together": "together", "hud": "hud",
                "check_updates": "check_updates", "dll_mode": "dll_mode",
                "dll_twin": "dll_twin", "dll_auto_limit": "dll_auto_limit", "dll_diag": "dll_diag",
                "dll_achievements": "dll_achievements", "dll_dev_logs": "dll_dev_logs"}


def on_loop(fn, *args, wait=False):
    """Run fn on the launcher's thread (the page calls in on its own threads)."""
    if not wait:
        loop.after(0, fn, *args)
        return None
    box, done = [], threading.Event()
    loop.after(0, lambda: (box.append(fn(*args)), done.set()))
    done.wait(5)
    return box[0] if box else None


class Api:
    def init(self):
        def get():
            d = {k: getattr(app, v).get() for k, v in SETTING_VARS.items()}
            d.update(version=L.VERSION, relay=bool(L.RELAY_URL), discord=DISCORD,
                     repo=L.GITHUB_REPO, game_dir=L.find_game_dir(app.settings.get("game_dir", "")) or "")
            import dll_mode
            d["steam_ok"] = dll_mode.steam_version(d["game_dir"])
            d["conn"] = "code" if app.settings.get("conn") == "code" else "steam"
            d["version_txt"], d["kh1_repo"] = L.local_version("kh2"), L.KH1_REPO
            return d
        return on_loop(get, wait=True)

    def state(self, since=0):
        return on_loop(app.state, since, wait=True)

    def set(self, key, value):
        def do():
            if key == "conn":   # "steam" (a Steam friend) or "code" (the lobby)
                app.settings["conn"] = value
                if value == "steam" and (app.lobby or getattr(app, "_lobby_connecting", False)):
                    app.leave_lobby()
                app.save_settings()
                return
            if key == "game":
                return app.pick_kh(value)
            getattr(app, SETTING_VARS[key]).set(value)
            if key.startswith("dll_"):
                app.settings[key] = value
            if key == "kh1_camera":
                app.mods, app.mods_fetched = None, False   # (put in or taken out at the next look)
            if key in ("play_as", "play_as_kh1", "dll_mode"):
                app.role_from_character()
            if key in ("role", "local_mode", "share", "play_as", "play_as_kh1", "dll_mode"):
                app._sync_role()
            if key in ("play_as", "play_as_kh1", "run", "name"):
                app._lobby_changed()
            app.save_settings()
        on_loop(do)

    def action(self, name):
        fn = {"start": lambda: app.not_solo(app.start), "solo": app.kh1_solo, "stop": app.stop, "echo": app.echo_test, "lobby": lambda: app.not_solo(app.open_lobby),
              "ready": app.toggle_ready, "leave": app.leave_lobby, "mods": app.open_mods_manager,
              "unpatch": app.unpatch, "update": app.do_update, "install": app.run_install, "logs": app.copy_logs,
              "check": app.check_for_updates, "getmod": app.get_mod, "nomod": app.no_mod, "kh1mods": app.ask_mods_again}.get(name)
        if fn:
            on_loop(fn)
        elif name == "pickmod":
            threading.Thread(target=app.pick_mod, daemon=True).start()   # (dialog)
        elif name == "folder":
            threading.Thread(target=app.pick_game, daemon=True).start()   # (dialog: not on the page's thread)

    def news(self, game="kh2"):
        """The latest GitHub releases of that game's mod, for the news cards."""
        import json
        import urllib.request
        try:
            repo = L.update_parts()["kh1" if game == "kh1" else "kh2"][0]
            req = urllib.request.Request(f"https://api.github.com/repos/{repo}/releases?per_page=6",
                                         headers={"User-Agent": "kh2coop-launcher"})
            with urllib.request.urlopen(req, timeout=8) as r:
                data = json.loads(r.read())
            return [{"title": d.get("name") or d.get("tag_name", ""), "tag": d.get("tag_name", ""),
                     "date": (d.get("published_at") or "")[:10], "body": (d.get("body") or "")[:8000],
                     "url": d.get("html_url", "")} for d in data]
        except Exception:
            return []

    def open_url(self, url):
        if url.startswith("https://"):
            os.startfile(url)

    def open_folder(self):
        os.startfile(HERE)

    def make_shortcut(self):
        """A 'Two Become One' shortcut on the desktop with the keyblade icon (a .pyw file can't have its own)."""
        import ctypes
        buf = ctypes.create_unicode_buffer(260)
        ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, buf)   # CSIDL_DESKTOPDIRECTORY (OneDrive too)
        desktop = buf.value or os.path.join(os.path.expanduser("~"), "Desktop")
        starter = os.path.join(HERE, "Two Become One.exe")   # (tools/tbo_exe_src: opens launcher.pyw with Python)
        if os.path.exists(starter):
            target, args = starter, ""
        else:
            target = sys.executable
            if os.path.basename(target).lower() == "python.exe":
                target = os.path.join(os.path.dirname(target), "pythonw.exe")
            args = f'"{os.path.join(HERE, "launcher.pyw")}"'
        env = dict(os.environ, TBO_LNK=os.path.join(desktop, "Two Become One.lnk"), TBO_EXE=target,
                   TBO_ARG=args, TBO_DIR=HERE, TBO_ICO=os.path.join(HERE, "icon.ico"))
        ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:TBO_LNK); $s.TargetPath=$env:TBO_EXE; "
              "$s.Arguments=$env:TBO_ARG; $s.WorkingDirectory=$env:TBO_DIR; $s.IconLocation=$env:TBO_ICO+',0'; "
              "$s.Description='Two Become One - Kingdom Hearts co-op launcher'; $s.Save()")
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], env=env, capture_output=True, text=True,
                           creationflags=NO_WINDOW)
        return r.returncode == 0

    def minimize(self):
        window.minimize()

    def close(self):
        on_loop(app.on_close)


if __name__ == "__main__":
    if not _ensure_webview():
        _classic()
    import webview
    try:   # (its own taskbar entry with the keyblade icon, instead of being grouped under Python's)
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("TwoBecomeOne.Launcher")
    except Exception:
        pass
    loop = Loop()
    window = None
    app = WebLauncher(loop)
    threading.Thread(target=loop.run, daemon=True).start()
    if not app.settings.get("shortcut_made"):   # first run: the desktop shortcut with the keyblade icon, once
        def _first_shortcut():
            if Api().make_shortcut():
                def done():
                    app.settings["shortcut_made"] = True
                    app.save_settings()
                    app.write("Added a \"Two Become One\" shortcut to your desktop")
                on_loop(done)
        loop.after(1500, lambda: threading.Thread(target=_first_shortcut, daemon=True).start())
    window = webview.create_window(f"Two Become One  v{L.VERSION}", os.path.join(HERE, "launcher_ui", "index.html"),
                                   js_api=Api(), width=1280, height=760, min_size=(1080, 680), frameless=True,
                                   easy_drag=False, background_color="#07080f")
    loop.on_destroy = lambda: window.destroy()
    window.events.closing += lambda: (on_loop(app.on_close) if loop.alive else None) or (not loop.alive)
    try:
        webview.start(gui="edgechromium", icon=os.path.join(HERE, "icon.ico"))
    except Exception:
        _classic()
    L.relaunch(app, "launcher.pyw")
