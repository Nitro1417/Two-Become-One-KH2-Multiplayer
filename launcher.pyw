"""KH2 co-op launcher, modern edition: the same logic as launcher_classic.pyw (setup checks, auto mod build, lobby, starting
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
sys.path.insert(0, HERE)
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
        self.lobby_me, self.lobby_peer, self.lobby_note = Var(value=""), Var(value=""), Var(value="")
        self.name, self.run = Var(value=s["name"]), Var(value=s["run"])
        self.share, self.adopt = Var(value=s["share"]), Var(value=s["adopt"])
        self.enemy_sync, self.together = Var(value=s["enemy_sync"]), Var(value=s["travel_together"])
        self.hud, self.check_updates = Var(value=s["hud"]), Var(value=s.get("check_updates", True))
        self.dll_mode = Var(value=s.get("dll_mode", True))
        import dll_mode as _dm
        for _k, (_ini, _d) in _dm.PLAYER_OPTIONS.items():   # the DLL's own options (kh2coop_player.ini)
            setattr(self, _k, Var(value=s.get(_k, _d)))
        if self.dll_mode.get():   # DLL mode: the host is Sora and the friend Roxas; online only (for now)
            self.role.set("join" if self.play_as.get() == "roxas" else "host")
            self.local_mode.set(False)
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
        if L.GITHUB_REPO and s.get("check_updates", True):
            threading.Thread(target=self._check_update, daemon=True).start()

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
                    self.install_todo = installer.missing(game) if self.dll_mode.get() else []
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
            self.set_status("Pick the KH2 folder first: Settings > Game folder", L.S_ERR)
            return
        import installer
        self.installing, self.install_text, self.install_frac = True, "Starting the install", 0.0
        self.write("Install: " + (", ".join(installer.missing(game)) or "nothing missing"))

        def report(text, frac):
            if text != self.install_text:
                self.write(f"Install: {text}")
            self.install_text, self.install_frac = text, frac

        def work():
            why = installer.install(game, report)
            def done():
                self.installing, self.install_checked = False, 0.0
                if why:
                    self.write(f"Install: {why}")
                    self.set_status(why, L.S_ERR)
                else:
                    self.set_status("Installed: press Play", L.S_OK)
            self.root.after(0, done)
        threading.Thread(target=work, daemon=True).start()

    def state(self, since):
        busy = bool(self.proc or self.waiting_since)
        tag, url = getattr(self, "_update_info", (None, None))
        return {
            "status": self.status.get(), "statusColor": self.status_color, "busy": busy,
            "connected": bool(self.proc and self.last_update and time.time() - self.last_update < 3),
            "start": self.start_btn.as_dict(), "stop": self.stop_btn.as_dict(), "echo": self.echo_btn.as_dict(),
            "lobbyBtn": self.lobby_btn.as_dict(), "readyBtn": self.ready_btn.as_dict(),
            "leaveBtn": self.leave_btn.as_dict(),
            "inLobby": bool(self.lobby or getattr(self, "_lobby_connecting", False)),
            "code": self._code_display.text, "lobbyMe": self.lobby_me.get(), "lobbyPeer": self.lobby_peer.get(),
            "lobbyNote": self.lobby_note.get(), "noteColor": self.note_color,
            "showCode": self._addr_row.shown, "adoptDisabled": self.adopt_box.disabled,
            "update": {"tag": tag, "text": self._update_lbl.text.strip(), "shown": self._update_banner.shown},
            "log": [l for l in self.log_lines if l[0] > since],
            "install": self._install_state(),
        }


# --- the page's API -----------------------------------------------------------------------------------------------
SETTING_VARS = {"play_as": "play_as", "role": "role", "local_mode": "local_mode", "code": "_code_var",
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
            try:
                d["version_txt"] = open(os.path.join(HERE, "version.txt"), encoding="utf-8").read().strip()
            except OSError:
                d["version_txt"] = ""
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
            getattr(app, SETTING_VARS[key]).set(value)
            if key.startswith("dll_"):
                app.settings[key] = value
            if app.dll_mode.get() and key in ("play_as", "dll_mode"):   # Sora hosts, Roxas joins
                app.role.set("join" if app.play_as.get() == "roxas" else "host")
                app.local_mode.set(False)
            if key in ("role", "local_mode", "share", "play_as", "dll_mode"):
                app._sync_role()
            if key in ("play_as", "run", "name"):
                app._lobby_changed()
            app.save_settings()
        on_loop(do)

    def action(self, name):
        fn = {"start": app.start, "stop": app.stop, "echo": app.echo_test, "lobby": app.open_lobby,
              "ready": app.toggle_ready, "leave": app.leave_lobby, "mods": app.open_mods_manager,
              "unpatch": app.unpatch, "update": app.do_update, "install": app.run_install, "logs": app.copy_logs,
              "check": app.check_for_updates}.get(name)
        if fn:
            on_loop(fn)
        elif name == "folder":
            threading.Thread(target=app.pick_game, daemon=True).start()   # (dialog: not on the page's thread)

    def news(self):
        """The latest GitHub releases, for the news cards."""
        import json
        import urllib.request
        try:
            req = urllib.request.Request(f"https://api.github.com/repos/{L.GITHUB_REPO}/releases?per_page=6",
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
              "$s.Description='Two Become One - KH2 co-op launcher'; $s.Save()")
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
    window = webview.create_window(f"KH2 Co-op  v{L.VERSION}", os.path.join(HERE, "launcher_ui", "index.html"),
                                   js_api=Api(), width=1280, height=760, min_size=(1080, 680), frameless=True,
                                   easy_drag=False, background_color="#07080f")
    loop.on_destroy = lambda: window.destroy()
    window.events.closing += lambda: (on_loop(app.on_close) if loop.alive else None) or (not loop.alive)
    try:
        webview.start(gui="edgechromium", icon=os.path.join(HERE, "icon.ico"))
    except Exception:
        _classic()
    L.relaunch(app, "launcher.pyw")
