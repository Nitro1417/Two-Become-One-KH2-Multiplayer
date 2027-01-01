"""KH2 co-op launcher: host or join a game without typing commands (double-click this file).

Starts main.py (version 2) with the chosen options, shows whether the other player is connected, and stops it
cleanly (stop.flag: main.py removes its in-game patches on the way out). Remembers the last address and options in
launcher.json. Uses only Python's own Tkinter.
"""
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk

VERSION = "1.0.14"

HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS = os.path.join(HERE, "launcher.json")
STOP_FLAG = os.path.join(HERE, "stop.flag")
GAME_EXE = "KINGDOM HEARTS II FINAL MIX.exe"
NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW: main.py runs without a console of its own
DEFAULTS = {"dll_mode": True, "role": "host", "play_as": "sora", "address": "", "share": True, "adopt": True, "enemy_sync": True,
            "travel_together": False, "hud": True, "name": "", "run": "new", "check_updates": True,
            "local_mode": False, "game_options": [], "conn": "",
            "game": "kh2", "play_as_kh1": "sora"}   # KH1 is only in launcher.pyw: this window always plays KH2
GO_GRACE = 1.5   # seconds the host's lobby keeps sending after the countdown, before main.py may take the port

# Set to "yourhost:7420" after deploying relay_server.py for lobby-code mode (no port forwarding).
# Leave empty to use direct UDP (requires the host to forward port 27015).
from lobby import SIGNAL_URL as RELAY_URL   # RELAY_URL kept for internal use

# KH2 color palette
BG      = "#0d0f18"
BG_TUPLE = (13, 15, 24)
SURFACE = "#141824"
BORDER  = "#1e2438"
FG      = "#e8e4d8"
FG2     = "#6a6858"
GOLD    = "#c8922a"
GOLD_HI = "#e0a830"
LOG_BG  = "#080a12"
LOG_FG  = "#a0b898"
S_OK    = "#3aaa4a"
S_WARN  = "#c87820"
S_INFO  = "#c8a040"
S_ERR   = "#c03020"

# Auto-update: set to your GitHub username/repo (e.g. "user/kh2coop") to enable, or leave "" to disable.
# The launcher checks for a new release (at startup, then every UPDATE_EVERY seconds) and offers a one-click download + install.
# Releases should be a .zip with the kh2coop files at the root (same layout as the kh2coop folder here).
GITHUB_REPO = "Nitro1417/Two-Become-One-KH2-Multiplayer"   # this launcher and the KH2 mod
UPDATE_EVERY = 600   # seconds between the update checks of an open launcher (GitHub allows 60 requests an hour)
# KH1's mod is a project of its own: its files are our kh1 folder, with its own version and its own releases.
KH1_REPO = "Nitro1417/Two-Become-One-KH1-Multiplayer"
KH1_API = 1   # the newest kh1_mode.LAUNCHER_API this launcher can work with
KH1_EXE = "KINGDOM HEARTS FINAL MIX.exe"


def python_exe():
    """The console Python next to the one running us (pythonw.exe -> python.exe), so main.py's output can be read."""
    exe = sys.executable
    if os.path.basename(exe).lower() == "pythonw.exe":
        console = os.path.join(os.path.dirname(exe), "python.exe")
        if os.path.exists(console):
            return console
    return exe


def steam_running():
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq steam.exe", "/NH"], capture_output=True, text=True,
                         creationflags=NO_WINDOW).stdout
    return "steam.exe" in out.lower()


def steam_signed_in():
    """Steam notes the signed-in account here (0: its sign-in window is up, or it is still starting). Without one the
    Steam version of the game closes a few seconds after it starts, with no message. Can't tell: yes."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam\ActiveProcess") as key:
            return winreg.QueryValueEx(key, "ActiveUser")[0] != 0
    except (ImportError, OSError):
        return True


def newer(tag, local):
    """Is release `tag` (v1.10.0) newer than ours? No version of our own: yes."""
    def nums(v):
        return [int(n) for n in re.findall(r"\d+", v)]
    a, b = nums(tag), nums(local)
    size = max(len(a), len(b))
    return not b or a + [0] * (size - len(a)) > b + [0] * (size - len(b))


def replace_file(dest, data):
    """Write an updated file. The same bytes: left alone. In use (our own python\\ folder runs this launcher): Windows
    lets a loaded file be renamed, not written, so the old one steps aside as .old (removed at the next start)."""
    try:
        with open(dest, "rb") as f:
            if f.read() == data:
                return
    except OSError:
        pass
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    try:
        with open(dest, "wb") as f:
            f.write(data)
    except PermissionError:
        old = dest + ".old"
        if os.path.exists(old):
            os.remove(old)
        os.rename(dest, old)
        with open(dest, "wb") as f:
            f.write(data)


def update_parts():
    """What updates by itself: {game: (GitHub repo, its folder)}. The launcher goes with KH2."""
    return {"kh2": (GITHUB_REPO, HERE), "kh1": (KH1_REPO, os.path.join(HERE, "kh1"))}


def local_version(game):
    """The release we have ("v1.0.7"), "" if there is none."""
    try:
        with open(os.path.join(update_parts()[game][1], "version.txt"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def kh1_installed():
    return all(os.path.exists(os.path.join(HERE, "kh1", f)) for f in ("kh1_mode.py", "kh1coop.dll"))


def latest_release(repo):
    """(tag, url of its .zip or None) of the newest release; ("", None) if the project has none yet."""
    import urllib.error
    import urllib.request
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/releases/latest",
                                 headers={"User-Agent": "kh2coop-launcher"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            data = json.loads(r.read())
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return "", None
        raise
    asset = next((a for a in data.get("assets", []) if a["name"].endswith(".zip")), None)
    return data.get("tag_name", ""), asset["browser_download_url"] if asset else None


def install_release(game, tag, url):
    """Downloads a release and puts its files over the ones in that game's folder, and nowhere else."""
    import tempfile
    import urllib.request
    import zipfile
    folder = os.path.normpath(update_parts()[game][1])
    fd, tmp = tempfile.mkstemp(suffix=".zip")
    os.close(fd)
    try:
        urllib.request.urlretrieve(url, tmp)
        with zipfile.ZipFile(tmp) as z:
            members = z.namelist()
            # Strip a single top-level folder prefix if all files share one (common release layout)
            tops = {m.split("/")[0] for m in members}
            prefix = next(iter(tops)) + "/" if len(tops) == 1 and all("/" in m for m in members) else ""
            if game == "kh1" and not {"kh1/kh1_mode.py", "kh1/kh1coop.dll"} <= set(members):
                raise RuntimeError("that release has no KH1 files in it")
            for member in members:
                rel = member[len(prefix):]
                dest = os.path.normpath(os.path.join(folder, rel))
                if not rel or not dest.startswith(folder + os.sep):
                    continue  # path traversal guard
                if member.endswith("/"):
                    os.makedirs(dest, exist_ok=True)
                else:
                    replace_file(dest, z.read(member))
    finally:
        os.remove(tmp)
    with open(os.path.join(folder, "version.txt"), "w", encoding="utf-8") as f:
        f.write(tag)
    import importlib
    importlib.invalidate_caches()   # (Python remembers that kh1 wasn't there when we started: PLAY couldn't import it)


def remove_old_files(folder):
    """The .old files an update left in our own python folder."""
    for top, _, files in os.walk(os.path.join(folder, "python")):
        for f in files:
            if f.endswith(".old"):
                try:
                    os.remove(os.path.join(top, f))
                except OSError:
                    pass


STEAM_APP_ID = "2552430"   # KINGDOM HEARTS HD 1.5+2.5 ReMIX
GAME_FOLDER = "KINGDOM HEARTS -HD 1.5+2.5 ReMIX-"
GAME_DOCS = os.path.join("My Games", "KINGDOM HEARTS HD 1.5+2.5 ReMIX")
# Who you play decides the mods: the Sora player sees the other player as Roxas (kh2coop/v2-roxas); the Roxas player
# plays with Roxas Complete on and sees the other player as Sora (kh2coop/v2-sora, make_v2_mod.py --sora).
ROXAS_COMPLETE = "GeminiHero/Roxas-Complete-OpenKH"
MODS = {"sora": "kh2coop/v2-roxas", "roxas": "kh2coop/v2-sora"}
OLD_MODS = ("kh2coop/partner-roxas", "kh2coop/partner-sora")  # version 1's: not together with version 2
MOD_FILES = ("obj/N_ZZ010.mdlx", "obj/N_ZZ010.mset", "obj/N_ZZ010.a.us")  # built into Panacea's folder when built


def steam_libraries():
    """Steam library folders on this PC (Steam's path from the registry, the others from libraryfolders.vdf)."""
    roots = []
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            roots.append(os.path.normpath(winreg.QueryValueEx(key, "SteamPath")[0]))
    except OSError:
        pass
    roots.append(r"C:\Program Files (x86)\Steam")
    libs = []
    for root in roots:
        libs.append(root)
        try:
            text = open(os.path.join(root, "steamapps", "libraryfolders.vdf"), encoding="utf-8").read()
            libs += [p.replace("\\\\", "\\") for p in re.findall(r'"path"\s+"([^"]+)"', text)]
        except OSError:
            pass
    return list(dict.fromkeys(os.path.normcase(os.path.normpath(p)) for p in libs))


def find_game_dir(saved=""):
    for d in [saved] + [os.path.join(lib, "steamapps", "common", GAME_FOLDER) for lib in steam_libraries()]:
        if d and os.path.exists(os.path.join(d, GAME_EXE)):
            return d
    return None


def documents():
    import ctypes
    buf = ctypes.create_unicode_buffer(260)
    if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0:  # CSIDL_PERSONAL: Documents
        return buf.value
    return os.path.join(os.path.expanduser("~"), "Documents")


def game_script():
    """Where LuaBackend loads the Python mode's script (lua/kh2coop.lua) from."""
    return os.path.join(documents(), GAME_DOCS, "scripts", "kh2", "kh2coop.lua")


def remove_game_script():
    """DLL mode: the Python mode's script must not run. With no main.py it looks for the partner by itself, and what
    it takes for him it moves away every frame: a HUD part in crashes on 2026-12-29. Only our own file; True if gone."""
    path = game_script()
    try:
        with open(path, "rb") as f:
            if not f.read(200).startswith(b"-- KH2 online co-op"):
                return False
    except FileNotFoundError:
        return False
    os.remove(path)
    return True


def mods_manager_exe(openkh):
    """The OpenKH Mods Manager: in the OpenKH folder, or (newer releases) its Apps folder. None if not found."""
    for d in (openkh or "", os.path.join(openkh or "", "Apps")):
        exe = os.path.join(d, "OpenKh.Tools.ModsManager.exe")
        if openkh and os.path.exists(exe):
            return exe
    return None


def headless_build(openkh):
    """Build the enabled mods the way the Mods Manager's Build button does, without its window: tools/okhbuild
    loads the Mods Manager's own code (ModsService.RunPatcherAsync). (ok, reason it couldn't)."""
    tool = os.path.join(HERE, "tools", "okhbuild", "okhbuild.exe")
    apps = next((d for d in (os.path.join(openkh or "", "Apps"), openkh or "")
                 if os.path.exists(os.path.join(d, "OpenKh.Tools.ModsManager.dll"))), None)
    if not os.path.exists(tool) or not apps:
        return False, "okhbuild or the Mods Manager's files not found"
    if mods_manager_running():
        return False, "the Mods Manager is open (close it so the launcher can build)"
    try:
        r = subprocess.run([tool, apps], capture_output=True, text=True, creationflags=NO_WINDOW, timeout=600)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)
    if r.returncode == 0:
        return True, ""
    return False, (r.stdout + r.stderr).strip()[-300:] or f"exit code {r.returncode}"


def mods_manager_running():
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq OpenKh.Tools.ModsManager.exe", "/FO", "CSV", "/NH"],
                         capture_output=True, text=True, creationflags=NO_WINDOW).stdout
    return "openkh.tools.modsmanager.exe" in out.lower()


def check_setup(game_dir, play_as="sora", for_dll=False):
    """(problems, notes, OpenKH folder): what keeps co-op from working for the player who plays `play_as`, read from
    Panacea's settings, the Mods Manager's list of enabled mods and the files it built. Installs the co-op game script
    if it's missing or old."""
    mod, other = MODS[play_as], MODS["roxas" if play_as == "sora" else "sora"]
    problems, notes, openkh = [], [], None
    settings = os.path.join(game_dir, "panacea_settings.txt")
    if not os.path.exists(settings):
        return ["OpenKH's Panacea isn't installed in the game folder: run the OpenKH Mods Manager setup wizard."], notes, None
    mod_path = next((line.split("=", 1)[1].strip() for line in open(settings, encoding="utf-8", errors="replace")
                     if line.startswith("mod_path=")), "")
    openkh = os.path.dirname(mod_path) if mod_path else None
    if not openkh or not os.path.isdir(openkh):
        return ["Couldn't find the OpenKH folder from Panacea's settings: run the Mods Manager setup wizard."], notes, None
    try:
        enabled = [line.strip() for line in open(os.path.join(openkh, "mods-KH2.txt"), encoding="utf-8")]
    except OSError:
        enabled = []
    source = os.path.join(openkh, "mods", "kh2", *mod.split("/"))
    if not os.path.isdir(source):
        problems.append(f"{mod} isn't made yet: run make_v2_mod.py{' --sora' if play_as == 'roxas' else ''}"
                        " (setup guide, step 4).")
    if mod not in enabled:
        problems.append(f"In the Mods Manager, enable {mod}, then press Build.")
    for off in OLD_MODS + (other,):
        if off in enabled:
            problems.append(f"In the Mods Manager, turn off {off}, then press Build.")
    if play_as == "roxas" and ROXAS_COMPLETE not in enabled:
        problems.append(f"Playing as Roxas: in the Mods Manager, enable {ROXAS_COMPLETE}, then press Build.")
    if play_as == "sora" and ROXAS_COMPLETE in enabled:
        problems.append(f"Playing as Sora: in the Mods Manager, turn off {ROXAS_COMPLETE}, then press Build.")
    if os.path.isdir(source) and mod in enabled:
        for f in MOD_FILES:
            built, mine = os.path.join(mod_path, "kh2", f), os.path.join(source, f)
            if os.path.exists(mine) and (not os.path.exists(built) or os.path.getsize(built) != os.path.getsize(mine)):
                problems.append("The mods changed since the last build: in the Mods Manager, press Build.")
                break
    try:  # the mod list changed (switching Sora / Roxas) after the last build
        built_at = os.path.getmtime(os.path.join(mod_path, "kh2", "patch-package-map.txt"))
        if os.path.getmtime(os.path.join(openkh, "mods-KH2.txt")) > built_at + 1 and \
                not any("press Build" in p for p in problems):
            problems.append("The mod list changed since the last build: in the Mods Manager, press Build.")
    except OSError:
        pass
    script = os.path.join(HERE, "lua", "kh2coop.lua")
    target = game_script()
    try:
        if for_dll:
            if remove_game_script():
                notes.append(f"Removed the Python mode's game script ({target}): DLL mode doesn't use it.")
        elif not os.path.exists(target) or open(target, "rb").read() != open(script, "rb").read():
            os.makedirs(os.path.dirname(target), exist_ok=True)
            open(target, "wb").write(open(script, "rb").read())
            notes.append(f"Installed the co-op game script ({target}).")
    except OSError as e:
        problems.append(f"Couldn't remove the Python mode's game script {target}: {e}" if for_dll else
                        f"Couldn't install the co-op game script to {target}: {e}")
    return problems, notes, openkh


def in_game(pid=None):
    """True once a save is loaded: the party table (exe+0xABCFE8) holds Sora."""
    try:
        sys.path.insert(0, HERE)
        from memory import GameMemory
        m = GameMemory(GAME_EXE, pid=pid)
        import struct
        return bool(struct.unpack("<Q", m.read(m.base + 0xABCFE8, 8))[0])
    except Exception:
        return False


def game_running(pid=None, exe=GAME_EXE):
    """True if the game (that process, if given) is running. (CSV output: the table format cuts names to 25
    characters, so the full exe name never matched and this always said "not running".)"""
    filt = f"PID eq {pid}" if pid else f"IMAGENAME eq {exe}"
    try:
        out = subprocess.run(["tasklist", "/FI", filt, "/FO", "CSV", "/NH"], capture_output=True, text=True,
                             creationflags=NO_WINDOW).stdout
    except OSError:
        return True  # can't tell: let main.py say so
    return f'"{exe.lower()}"' in out.lower()


def allow_direct_start(game_dir):
    """The Steam version closes a few seconds after a start that isn't Steam's own, unless steam_appid.txt is next to
    the game (seen 2026-12-29). OpenKH's Mods Manager makes it when it starts the game; ours has to as well."""
    path = os.path.join(game_dir, "steam_appid.txt")
    if os.path.exists(os.path.join(game_dir, "steam_api64.dll")) and not os.path.exists(path):
        with open(path, "w", encoding="ascii") as f:
            f.write(STEAM_APP_ID)


def start_through_steam(game_dir, game="kh2"):
    """Steam starts the game, like Play in its library. It would open the collection's own menu; Panacea's quick_launch
    (used once, then Panacea takes it out of the file) goes straight on to KH2 (or KH1)."""
    path = os.path.join(game_dir, "panacea_settings.txt")
    with open(path, encoding="utf-8", errors="replace") as f:
        lines = [l for l in f.read().splitlines() if l.strip() and not l.startswith("quick_launch=")]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines + [f"quick_launch={game}"]) + "\n")
    os.startfile("steam://rungameid/" + STEAM_APP_ID)


def closed_early(proc, logs, wait=20, name="kh2coop"):
    """Did a game we started ourselves close before its first frame? (Its co-op log then has no "frame 0" line.)"""
    log, until = os.path.join(logs, f"{name}_{proc.pid}.log"), time.time() + wait
    while time.time() < until:
        closed = proc.poll() is not None
        try:
            with open(log, encoding="utf-8", errors="replace") as f:
                if " frame 0 " in f.read():
                    return False
        except OSError:
            pass
        if closed:
            return True
        time.sleep(0.5)
    return False


def early_close_note(code):
    """What tells one reason for an early close from another, for Copy logs: how the game ended, and whether Steam and
    this launcher run with the same rights (a program can't always reach one that runs as administrator)."""
    import ctypes
    from ctypes import wintypes as wt
    k, a = ctypes.WinDLL("kernel32"), ctypes.WinDLL("advapi32")
    k.OpenProcess.restype = wt.HANDLE
    k.CloseHandle.argtypes = [wt.HANDLE]
    a.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
    a.GetTokenInformation.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD)]

    def admin(pid):
        process, token, up, size = k.OpenProcess(0x1000, False, pid), wt.HANDLE(), wt.DWORD(), wt.DWORD()
        if not process:
            return "can't tell"
        try:
            if not a.OpenProcessToken(process, 8, ctypes.byref(token)):   # refused: it has more rights than we do
                return "yes, or another user's"
            a.GetTokenInformation(token, 20, ctypes.byref(up), 4, ctypes.byref(size))   # 20: TokenElevation
            k.CloseHandle(token)
            return "yes" if up.value else "no"
        finally:
            k.CloseHandle(process)
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq steam.exe", "/FO", "CSV", "/NH"], capture_output=True,
                         text=True, creationflags=NO_WINDOW).stdout
    steam = re.search(r'"steam.exe","(\d+)"', out, re.I)
    return (f"The game closed while starting: exit code 0x{code & 0xffffffff:08X}. As administrator: launcher "
            f"{admin(os.getpid())}, Steam {admin(int(steam.group(1))) if steam else 'not running'}. "
            f"Signed in: {'yes' if steam_signed_in() else 'no'}. "
            f"Compatibility setting: {os.environ.get('__COMPAT_LAYER') or 'none'}")


def relaunch(app, script):
    """The last thing a launcher does: opens the updated one if an update asked for it."""
    if getattr(app, "restart", False):
        subprocess.Popen([sys.executable, os.path.join(HERE, script)], cwd=HERE, close_fds=True)


class Launcher:
    def __init__(self, root):
        self.root = root
        self.proc = None
        self.lines = queue.Queue()
        self.last_update = 0.0
        self.updates = 0
        self.connected_from = None
        self.waiting_since = None  # Start pressed, waiting for a save to be loaded
        self.openkh = None
        self.settings = dict(DEFAULTS)
        try:
            self.settings.update(json.load(open(SETTINGS)))
        except (OSError, ValueError):
            pass
        root.title(f"KH2 Co-op  v{VERSION}")
        root.configure(bg=BG)
        root.geometry("740x480")
        root.minsize(640, 400)
        root.wm_attributes("-alpha", 0.95)
        try:
            icon_path = os.path.join(HERE, "icon.ico")
            if os.path.exists(icon_path):
                root.iconbitmap(icon_path)
            else:
                img = tk.PhotoImage(file=os.path.join(HERE, "icon.png"))
                root.iconphoto(True, img)
        except Exception:
            pass
        self._bg_tile = None
        self._bg_cache = {}
        try:
            from PIL import Image
            _p = os.path.join(HERE, "bg.png")
            if os.path.exists(_p):
                self._bg_tile = Image.open(_p).convert("RGB")
        except Exception:
            pass
        self._setup_style()
        self._build()
        self._sync_role()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.after(200, self.tick)
        self._auto_check()

    # --- style -------------------------------------------------------------------------------------------
    def _setup_style(self):
        s = ttk.Style()
        s.theme_use("clam")
        s.configure(".", background=BG, foreground=FG, font=("Segoe UI", 9),
                    troughcolor=BG, bordercolor=BORDER, focuscolor=GOLD, relief="flat")
        s.configure("TFrame", background=BG)
        s.configure("TLabel", background=BG, foreground=FG)
        s.configure("Muted.TLabel", background=BG, foreground=FG2, font=("Segoe UI", 8))
        s.configure("TLabelframe", background=BG, bordercolor=BORDER, padding=4)
        s.configure("TLabelframe.Label", background=BG, foreground=GOLD, font=("Segoe UI", 8, "bold"))
        s.configure("TButton", background=SURFACE, foreground=FG, bordercolor=BORDER,
                    lightcolor=SURFACE, darkcolor=SURFACE, relief="flat", padding=(10, 4), focusthickness=0)
        s.map("TButton",
              background=[("active", BORDER), ("disabled", BG)],
              foreground=[("active", GOLD_HI), ("disabled", FG2)],
              bordercolor=[("active", GOLD)])
        s.configure("Gold.TButton", background=GOLD, foreground=BG,
                    font=("Segoe UI", 9, "bold"), padding=(12, 5), bordercolor=GOLD)
        s.map("Gold.TButton",
              background=[("active", GOLD_HI), ("pressed", GOLD), ("disabled", BORDER)],
              foreground=[("disabled", FG2)],
              bordercolor=[("active", GOLD_HI)])
        s.configure("TCheckbutton", background=BG, foreground=FG, indicatorbackground=SURFACE,
                    indicatorforeground=GOLD, focusthickness=0, focuscolor="")
        s.map("TCheckbutton",
              background=[("active", BG)],
              indicatorbackground=[("selected", GOLD), ("!selected", SURFACE)])
        s.configure("TRadiobutton", background=BG, foreground=FG, indicatorbackground=SURFACE,
                    indicatorforeground=GOLD, focusthickness=0, focuscolor="")
        s.map("TRadiobutton",
              background=[("active", BG)],
              indicatorbackground=[("selected", GOLD), ("!selected", SURFACE)])
        s.configure("TEntry", fieldbackground=SURFACE, foreground=FG, bordercolor=BORDER,
                    insertcolor=FG, selectbackground=GOLD, selectforeground=BG)
        s.map("TEntry", bordercolor=[("focus", GOLD)])
        s.configure("TScrollbar", background=SURFACE, troughcolor=BG, arrowcolor=FG2, bordercolor=BORDER)
        s.map("TScrollbar", background=[("active", BORDER)])

    # --- background image -------------------------------------------------------------------------------
    def _panel_photo(self, w, h):
        if not self._bg_tile or w < 2 or h < 2:
            return None
        key = (w, h)
        if key in self._bg_cache:
            return self._bg_cache[key]
        from PIL import Image, ImageTk
        tw, th = self._bg_tile.size
        out = Image.new("RGB", (w, h))
        for y in range(0, h, th):
            for x in range(0, w, tw):
                out.paste(self._bg_tile, (x, y))
        dark = Image.new("RGB", (w, h), BG_TUPLE)
        blended = Image.blend(out, dark, alpha=0.60)
        photo = ImageTk.PhotoImage(blended)
        if len(self._bg_cache) > 40:
            self._bg_cache.clear()
        self._bg_cache[key] = photo
        return photo

    def _set_canvas_bg(self, canvas, event):
        if event.widget is not canvas or not self._bg_tile:
            return
        photo = self._panel_photo(event.width, event.height)
        if photo:
            canvas.delete("_bg")
            canvas.create_image(0, 0, image=photo, anchor="nw", tags="_bg")
            canvas.tag_lower("_bg")
            canvas._bg_ref = photo  # prevent GC
        if getattr(self, "_kb_canvas", None) is canvas:
            cx = event.width // 2
            if self._kb_item:
                canvas.coords(self._kb_item, cx, 50)
            if self._title_item:
                canvas.coords(self._title_item, cx, 97)

    # --- window -----------------------------------------------------------------------------------------
    def _build(self):
        # Header
        hdr = tk.Canvas(self.root, height=112, bg=BG, highlightthickness=0)
        hdr.pack(fill="x")
        hdr.bind("<Configure>", lambda e, c=hdr: self._set_canvas_bg(c, e))
        hdr.create_rectangle(0, 0, 9999, 3, fill=GOLD, outline="")
        self._crown_photo    = None
        self._keyblade_photo = None
        self._title_photo    = None
        try:
            from PIL import Image, ImageTk, ImageDraw, ImageFont
            import urllib.request
            _cp = os.path.join(HERE, "crown_bronze.png")
            if os.path.exists(_cp):
                _ci = Image.open(_cp).convert("RGBA").resize((62, 62), Image.LANCZOS)
                _ci.putalpha(_ci.getchannel("A").point(lambda v: 255 if v > 80 else 0))
                self._crown_photo = ImageTk.PhotoImage(_ci)
            _kp = os.path.join(HERE, "keyblade_tbo.png")
            if os.path.exists(_kp):
                _ki = Image.open(_kp).convert("RGBA")
                _kh = 82
                _kw = int(_ki.width * _kh / _ki.height)
                _ki = _ki.resize((_kw, _kh), Image.LANCZOS)
                self._keyblade_photo = ImageTk.PhotoImage(_ki)
            # Kingdom Hearts font from DaFont
            _fp = os.path.join(HERE, "title_font.ttf")
            if not os.path.exists(_fp):
                import zipfile, io
                _req = urllib.request.Request(
                    "https://dl.dafont.com/dl/?f=kingdom_hearts",
                    headers={"User-Agent": "Mozilla/5.0"})
                _zdata = urllib.request.urlopen(_req, timeout=10).read()
                with zipfile.ZipFile(io.BytesIO(_zdata)) as _zf:
                    for _name in _zf.namelist():
                        if _name.lower().endswith(".ttf"):
                            with open(_fp, "wb") as _out:
                                _out.write(_zf.read(_name))
                            break
            _fnt = ImageFont.truetype(_fp, 56)
            _txt = "2B1 Launcher"
            # measure text (compatible with old and new Pillow)
            try:
                _bb = _fnt.getbbox(_txt)
                tw, th, ox, oy = _bb[2]-_bb[0], _bb[3]-_bb[1], _bb[0], _bb[1]
            except AttributeError:
                tw, th = _fnt.getsize(_txt)
                ox, oy = 0, 0
            pad = 6
            _ti = Image.new("RGBA", (tw + pad*2, th + pad*2), (0, 0, 0, 0))
            _td = ImageDraw.Draw(_ti)
            _gc = (200, 146, 42, 60)
            for _dx, _dy in [(-2,0),(2,0),(0,-2),(0,2),(-1,-1),(1,-1),(-1,1),(1,1)]:
                _td.text((pad+_dx-ox, pad+_dy-oy), _txt, font=_fnt, fill=_gc)
            _td.text((pad-ox, pad-oy), _txt, font=_fnt, fill=(200, 146, 42, 255))
            self._title_photo = ImageTk.PhotoImage(_ti)
        except Exception:
            pass
        if self._crown_photo:
            hdr.create_image(12, 44, image=self._crown_photo, anchor="w")
        else:
            hdr.create_text(16, 44, text="\u265b", font=("Segoe UI", 20, "bold"), fill=GOLD, anchor="w")
        self._kb_item    = None
        self._title_item = None
        self._kb_canvas  = None
        if self._keyblade_photo:
            self._kb_item   = hdr.create_image(370, 50, image=self._keyblade_photo, anchor="center")
        if self._title_photo:
            self._title_item = hdr.create_image(370, 97, image=self._title_photo, anchor="center")
        else:
            self._title_item = hdr.create_text(370, 97, text="2B1 Launcher",
                                               font=("Segoe UI", 14, "bold"), fill=GOLD, anchor="center")
        self._kb_canvas = hdr
        hdr.create_line(0, 111, 9999, 111, fill=BORDER)

        # Update banner (hidden until needed)
        self._update_banner = tk.Frame(self.root, bg="#141008", highlightthickness=1,
                                       highlightbackground=GOLD)
        self._update_lbl = tk.Label(self._update_banner, text="", bg="#141008", fg=GOLD_HI,
                                    font=("Segoe UI", 9), anchor="w")
        self._update_lbl.pack(side="left", padx=10, pady=4)
        tk.Button(self._update_banner, text="Install", bg=GOLD, fg=BG,
                  font=("Segoe UI", 8, "bold"), relief="flat", bd=0, padx=8, pady=2,
                  activebackground=GOLD_HI, command=self.do_update).pack(side="right", padx=8, pady=3)

        # Middle: sidebar + content
        mid = tk.Frame(self.root, bg=BG)
        mid.pack(fill="both", expand=True)

        self._sidebar = tk.Canvas(mid, width=220, bg=BG, highlightthickness=0)
        self._sidebar.pack(side="left", fill="y")
        self._sidebar.bind("<Configure>", lambda e, c=self._sidebar: self._set_canvas_bg(c, e))
        tk.Frame(mid, width=1, bg=BORDER).pack(side="left", fill="y")
        self._content = tk.Canvas(mid, bg=BG, highlightthickness=0)
        self._content.pack(side="left", fill="both", expand=True)
        self._content.bind("<Configure>", lambda e, c=self._content: self._set_canvas_bg(c, e))

        self._pages = {}
        self._nav_items = {}
        self._current_page = ""
        for name in ("play", "options", "log"):
            cv = tk.Canvas(self._content, bg=BG, highlightthickness=0)
            cv.bind("<Configure>", lambda e, c=cv: self._set_canvas_bg(c, e))
            self._pages[name] = cv

        self._build_play(self._pages["play"])
        self._build_options(self._pages["options"])
        self._build_log(self._pages["log"])
        self._build_sidebar()
        self._show_page("play")

        # Footer
        tk.Frame(self.root, height=1, bg=BORDER).pack(fill="x")
        _foot_cv = tk.Canvas(self.root, height=50, bg=BG, highlightthickness=0)
        _foot_cv.pack(fill="x")
        _foot_cv.bind("<Configure>", lambda e, c=_foot_cv: self._set_canvas_bg(c, e))
        foot = tk.Frame(_foot_cv, bg=BG)
        foot.place(x=4, y=4, relwidth=1.0, relheight=1.0, width=-8, height=-8)

        self.start_btn = ttk.Button(foot, text="\u25b6  Start", command=self.start,
                                    style="Gold.TButton")
        self.start_btn.pack(side="left", padx=(8, 4), pady=6)
        self.stop_btn = ttk.Button(foot, text="\u25a0  Stop", command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=4, pady=6)
        self.echo_btn = ttk.Button(foot, text="Echo test", command=self.echo_test)
        self.echo_btn.pack(side="left", padx=4, pady=6)
        ttk.Label(foot, text="STATUS", style="Muted.TLabel",
                  font=("Segoe UI", 7, "bold")).pack(side="left", padx=(16, 0), pady=6)
        self.status = tk.StringVar(value="Not running")
        self.status_label = tk.Label(foot, textvariable=self.status,
                                     font=("Segoe UI", 9, "bold"), anchor="w", bg=BG, fg=FG2)
        self.status_label.pack(side="left", padx=6, pady=6, fill="x", expand=True)
        ttk.Button(foot, text="Remove patches", command=self.unpatch).pack(
            side="right", padx=8, pady=6)
        ttk.Button(foot, text="Game folder...", command=self.pick_game).pack(
            side="right", padx=4, pady=6)
        ttk.Button(foot, text="Mods Manager", command=self.open_mods_manager).pack(
            side="right", padx=4, pady=6)

    def _build_sidebar(self):
        for i, (key, label) in enumerate([("play", "Play"), ("options", "Options"), ("log", "Log")]):
            y = 14 + i * 52
            self._nav_items[key] = self._draw_nav_item(key, label, y)

    @staticmethod
    def _rr(x1, y1, x2, y2, r=10):
        return [x1+r,y1, x2-r,y1, x2,y1, x2,y1+r,
                x2,y2-r, x2,y2, x2-r,y2, x1+r,y2,
                x1,y2, x1,y2-r, x1,y1+r, x1,y1]

    def _draw_nav_item(self, key, label, y):
        c = self._sidebar
        x1, x2, y1, y2, r = 6, 214, y, y + 42, 10
        cx = (y1 + y2) // 2

        glow_o = c.create_polygon(self._rr(x1-4,y1-4,x2+4,y2+4,r+4),
                                   smooth=True, fill="", outline="#003a55", width=5, state="hidden")
        glow_m = c.create_polygon(self._rr(x1-1,y1-1,x2+1,y2+1,r+1),
                                   smooth=True, fill="", outline="#0094b8", width=2, state="hidden")
        btn    = c.create_polygon(self._rr(x1,y1,x2,y2,r),
                                   smooth=True, fill="#07090f", outline="#1e2840", width=1)
        txt    = c.create_text(x1+18, cx, text=label,
                               font=("Segoe UI", 10, "bold"), fill=FG2, anchor="w")

        def on_enter(e, go=glow_o, gm=glow_m, b=btn, t=txt):
            c.itemconfig(go, state="normal")
            c.itemconfig(gm, state="normal")
            c.itemconfig(b, outline="#00c8e8", fill="#0a1830")
            c.itemconfig(t, fill="#e0f8ff")

        def on_leave(e, go=glow_o, gm=glow_m, b=btn, t=txt, k=key):
            active = self._current_page == k
            c.itemconfig(go, state="normal" if active else "hidden")
            c.itemconfig(gm, state="normal" if active else "hidden")
            c.itemconfig(b, outline="#00c8e8" if active else "#1e2840",
                          fill="#0a1830"      if active else "#07090f")
            c.itemconfig(t, fill=GOLD if active else FG2)

        for item in (glow_o, glow_m, btn, txt):
            c.tag_bind(item, "<Button-1>", lambda e, k=key: self._show_page(k))
            c.tag_bind(item, "<Enter>", on_enter)
            c.tag_bind(item, "<Leave>", on_leave)

        return glow_o, glow_m, btn, txt

    def _show_page(self, name):
        for page in self._pages.values():
            page.place_forget()
        self._pages[name].place(x=0, y=0, relwidth=1.0, relheight=1.0)
        for key, (glow_o, glow_m, btn, txt) in self._nav_items.items():
            active = (key == name)
            self._sidebar.itemconfig(glow_o, state="normal" if active else "hidden")
            self._sidebar.itemconfig(glow_m, state="normal" if active else "hidden")
            self._sidebar.itemconfig(btn, outline="#00c8e8" if active else "#1e2840",
                                      fill="#0a1830"       if active else "#07090f")
            self._sidebar.itemconfig(txt, fill=GOLD if active else FG2)
        self._current_page = name

    def _kh_card(self, parent, title, side=None, expand=False, padx=0, pady=0):
        """Styled section card with gold top line. Returns inner content Frame."""
        CARD = "#0a0d18"
        outer = tk.Frame(parent, bg=CARD, highlightthickness=1, highlightbackground="#1e2848")
        pk = {"fill": "both" if expand else "x", "padx": padx, "pady": pady}
        if side:
            pk["side"] = side
            if expand:
                pk["expand"] = True
        outer.pack(**pk)
        tk.Frame(outer, height=2, bg=GOLD).pack(fill="x")
        hdr = tk.Frame(outer, bg=CARD)
        hdr.pack(fill="x", padx=10, pady=(5, 0))
        tk.Label(hdr, text=title.upper(), bg=CARD, fg=GOLD,
                 font=("Segoe UI", 7, "bold")).pack(side="left")
        inner = tk.Frame(outer, bg=CARD)
        inner.pack(fill="both", expand=True, padx=8, pady=(2, 8))
        return inner

    def _kh_section_hdr(self, parent, text, top_pad=6):
        if top_pad:
            tk.Frame(parent, height=top_pad, bg=BG).pack(fill="x")
        row = tk.Canvas(parent, height=20, bg=BG, highlightthickness=0)
        row.pack(fill="x")
        row.create_text(2, 10, text=text.upper(), font=("Segoe UI", 7, "bold"), fill=GOLD, anchor="w")
        row.bind("<Configure>", lambda e, r=row: (r.delete("_ln"),
                 r.create_line(0, 19, e.width, 19, fill=BORDER, tags="_ln")))

    def _kh_opt(self, parent, text, value, var, peers, cmd=None, side=None, width=None, bg=None):
        """Slim elegant option row — no box, left gold bar + diamond on select."""
        h = 30
        kw = {"height": h, "bg": bg or BG, "highlightthickness": 0}
        if width:
            kw["width"] = width
        c = tk.Canvas(parent, **kw)
        if side:
            c.pack(side=side, padx=(0, 0), pady=(0, 2))
        else:
            c.pack(fill="x", pady=(0, 2))
        peers.append(c)

        def _draw(hover=False):
            w = c.winfo_width()
            if w < 4:
                return
            c.delete("all")
            active = var.get() == value
            mid = h // 2
            if active:
                c.create_rectangle(0, 4, 3, h-4, fill=GOLD, outline="")
                c.create_text(11, mid, text="◆", font=("Segoe UI", 6), fill=GOLD, anchor="w")
                c.create_text(22, mid, text=text, font=("Segoe UI", 9, "bold"), fill=FG, anchor="w")
            elif hover:
                c.create_rectangle(0, 4, 2, h-4, fill=FG2, outline="")
                c.create_text(11, mid, text="◇", font=("Segoe UI", 6), fill=FG2, anchor="w")
                c.create_text(22, mid, text=text, font=("Segoe UI", 9), fill="#b8b4a4", anchor="w")
            else:
                c.create_text(11, mid, text="◇", font=("Segoe UI", 6), fill="#2a2c3a", anchor="w")
                c.create_text(22, mid, text=text, font=("Segoe UI", 9), fill=FG2, anchor="w")

        c._draw = _draw

        def _click(e):
            var.set(value)
            for p in peers:
                if hasattr(p, "_draw"):
                    p._draw()
            if cmd:
                cmd()

        c.bind("<Configure>", lambda e: _draw())
        c.bind("<Button-1>", _click)
        c.bind("<Enter>",    lambda e: _draw(hover=True))
        c.bind("<Leave>",    lambda e: _draw(hover=False))
        return c

    def _kh_toggle(self, parent, text, value, var, peers, cmd=None, side=None, width=None):
        h = 52
        kw = {"height": h, "bg": BG, "highlightthickness": 0}
        if width:
            kw["width"] = width
        c = tk.Canvas(parent, **kw)
        if side:
            c.pack(side=side, padx=(0, 4), pady=(0, 3))
        else:
            c.pack(fill="x", pady=(0, 3))
        peers.append(c)

        def _draw(hover=False):
            w = c.winfo_width()
            if w < 4:
                return
            c.delete("all")
            active = var.get() == value
            x1, x2, y1, y2, r = 1, w-2, 1, h-2, 9
            c.create_polygon(self._rr(x1,y1,x2,y2,r),
                             smooth=True,
                             fill="#0e1420" if active else ("#0a0e18" if hover else "#07090f"),
                             outline=GOLD if active else ("#2a3858" if hover else "#1e2840"), width=1)
            c.create_text(16, h//2, text=text,
                          font=("Segoe UI", 9, "bold") if active else ("Segoe UI", 9),
                          fill=FG if active else (FG if hover else FG2),
                          anchor="w")

        c._draw = _draw

        def _click(e):
            var.set(value)
            for p in peers:
                if hasattr(p, "_draw"):
                    p._draw()
            if cmd:
                cmd()

        c.bind("<Configure>", lambda e: _draw())
        c.bind("<Button-1>", _click)
        c.bind("<Enter>",    lambda e: _draw(hover=True))
        c.bind("<Leave>",    lambda e: _draw(hover=False))
        return c

    def _kh_action_btn(self, parent, text, cmd, style="normal", width=None, side=None, bg=None):
        h = 46
        kw = {"height": h, "bg": bg or BG, "highlightthickness": 0}
        if width:
            kw["width"] = width
        c = tk.Canvas(parent, **kw)
        pk = {}
        if side:
            pk["side"] = side
            pk["padx"] = (0, 5)
        else:
            pk["fill"] = "x"
        c.pack(**pk)
        c._text = text
        c._style = style
        c._disabled = False

        def _draw(hover=False):
            w = c.winfo_width()
            if w < 4:
                return
            c.delete("all")
            is_gold = c._style == "gold"
            x1, x2, y1, y2, r = 1, w-2, 1, h-2, 8
            if c._disabled:
                c.create_polygon(self._rr(x1,y1,x2,y2,r), smooth=True,
                                 fill="#050709", outline="#0d1428", width=1)
                c.create_text(w//2, h//2, text=c._text, font=("Segoe UI", 9, "bold"),
                              fill=FG2, anchor="center")
                return
            if hover:
                gc = "#504010" if is_gold else "#003a55"
                mc = "#a07020" if is_gold else "#0094b8"
                c.create_polygon(self._rr(x1-4,y1-4,x2+4,y2+4,r+4),
                                 smooth=True, fill="", outline=gc, width=6)
                c.create_polygon(self._rr(x1-1,y1-1,x2+1,y2+1,r+1),
                                 smooth=True, fill="", outline=mc, width=2)
            c.create_polygon(self._rr(x1,y1,x2,y2,r), smooth=True,
                             fill="#0a1830" if hover else "#07090f",
                             outline=(GOLD_HI if is_gold else "#00c8e8") if hover
                                     else (GOLD if is_gold else "#1e2840"),
                             width=1)
            c.create_text(w//2, h//2, text=c._text, font=("Segoe UI", 9, "bold"),
                          fill=(GOLD_HI if hover else GOLD) if is_gold
                               else ("#e0f8ff" if hover else FG),
                          anchor="center")

        def kh_configure(disabled=None, text=None, style=None):
            if disabled is not None:
                c._disabled = disabled
            if text is not None:
                c._text = text
            if style is not None:
                c._style = style
            _draw()

        c.kh_configure = kh_configure
        c.bind("<Configure>", lambda e: _draw())
        c.bind("<Enter>",     lambda e: not c._disabled and _draw(hover=True))
        c.bind("<Leave>",     lambda e: _draw())
        c.bind("<Button-1>",  lambda e: not c._disabled and cmd())
        return c

    def _build_play(self, p):
        self.play_as    = tk.StringVar(value=self.settings["play_as"])
        self.role       = tk.StringVar(value=self.settings["role"])
        self.address    = tk.StringVar(value=self.settings["address"])
        self.local_mode = tk.BooleanVar(value=self.settings.get("local_mode", False))

        # Fixed-width content block — does not stretch to fill the window
        w = tk.Frame(p, bg=BG)
        w.pack(anchor="nw", padx=20, pady=20)
        tk.Frame(w, width=760, height=1, bg=BG).pack()  # invisible spacer forces width

        def sec_lbl(text):
            tk.Label(w, text=text, bg=BG, fg=GOLD,
                     font=("Segoe UI", 7, "bold")).pack(anchor="w", padx=4, pady=(6, 3))

        def divider():
            tk.Frame(w, height=1, bg=BORDER).pack(fill="x")

        # ── I PLAY AS ───────────────────────────────────────────────────────
        divider()
        sec_lbl("I PLAY AS")
        top_pa = tk.Frame(w, bg=BG)
        top_pa.pack(fill="x")
        top_pa.columnconfigure(0, weight=1)
        top_pa.columnconfigure(1, weight=1)
        pa_peers = []
        pa_l = tk.Frame(top_pa, bg=BG)
        pa_l.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
        pa_r = tk.Frame(top_pa, bg=BG)
        pa_r.grid(row=0, column=1, sticky="nsew")
        self._kh_toggle(pa_l, "Sora", "sora", self.play_as, pa_peers)
        self._kh_toggle(pa_r, "Roxas  (Roxas Complete on)", "roxas", self.play_as, pa_peers)

        # ── CONNECTION ──────────────────────────────────────────────────────
        divider()
        sec_lbl("CONNECTION")
        top_cn = tk.Frame(w, bg=BG)
        top_cn.pack(fill="x")
        top_cn.columnconfigure(0, weight=1)
        top_cn.columnconfigure(1, weight=1)
        cn_peers = []
        cn_l = tk.Frame(top_cn, bg=BG)
        cn_l.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
        cn_r = tk.Frame(top_cn, bg=BG)
        cn_r.grid(row=0, column=1, sticky="nsew")
        self._kh_toggle(cn_l, "Host  (my game runs the enemies)", "host",
                        self.role, cn_peers, self._sync_role)
        self._kh_toggle(cn_r, "Join a friend", "join",
                        self.role, cn_peers, self._sync_role)
        self._local_check = self._kh_check(
            w, "Same PC  (two launcher windows on this computer — no internet needed)",
            self.local_mode, self._sync_role)

        self._addr_row = tk.Frame(w, bg=BG)
        self._addr_row.pack(anchor="w", pady=(5, 0))
        if RELAY_URL:
            self._code_var = tk.StringVar(value=self.settings.get("address", ""))
            tk.Label(self._addr_row, text="Lobby code:", bg=BG, fg=FG2,
                     font=("Segoe UI", 8)).pack(side="left", padx=(4, 0))
            self.address_entry = ttk.Entry(self._addr_row, textvariable=self._code_var,
                                           width=7, font=("Segoe UI", 11, "bold"))
            self.address_entry.pack(side="left", padx=(6, 0))
        else:
            tk.Label(self._addr_row, text="Friend's address:", bg=BG, fg=FG2,
                     font=("Segoe UI", 8)).pack(side="left", padx=(4, 0))
            self.address_entry = ttk.Entry(self._addr_row, textvariable=self.address, width=18)
            self.address_entry.pack(side="left", padx=(6, 0))

        # ── LOBBY ───────────────────────────────────────────────────────────
        divider()
        self.lobby_me   = tk.StringVar(value="")
        self.lobby_peer = tk.StringVar(value="")
        self.lobby_note = tk.StringVar(value="")
        # Big code display (relay mode: host shows their code here)
        if RELAY_URL:
            _code_row = tk.Frame(w, bg=BG)
            _code_row.pack(anchor="w", padx=4)
            self._code_display = tk.Label(_code_row, text="", bg=BG, fg=GOLD,
                                          font=("Segoe UI", 28, "bold"), anchor="w")
            self._code_display.pack(side="left")
            self._copy_btn = tk.Label(_code_row, text="⧉", bg=BG, fg=FG2,
                                      font=("Segoe UI", 15), cursor="hand2")
            self._copy_btn.bind("<Button-1>", self._copy_code)
            self._copy_btn.bind("<Enter>", lambda e: self._copy_btn.configure(fg=GOLD_HI))
            self._copy_btn.bind("<Leave>", lambda e: self._copy_btn.configure(fg=FG2))
        else:
            self._code_display = tk.Label(w, text="", bg=BG, fg=GOLD,
                                          font=("Segoe UI", 28, "bold"), anchor="w")
        ttk.Label(w, textvariable=self.lobby_me,   style="Muted.TLabel").pack(anchor="w", padx=4, pady=(4, 0))
        ttk.Label(w, textvariable=self.lobby_peer, style="Muted.TLabel").pack(anchor="w", padx=4)
        self.lobby_note_label = tk.Label(w, textvariable=self.lobby_note,
                                         font=("Segoe UI", 9, "bold"), anchor="w", bg=BG, fg=S_INFO)
        self.lobby_note_label.pack(fill="x", padx=4, pady=(2, 4))

        brow = tk.Frame(w, bg=BG)
        brow.pack(anchor="w")
        lbl0 = "Host lobby" if self.role.get() == "host" else "Join lobby"
        self.lobby_btn = self._kh_action_btn(brow, lbl0, self.open_lobby,
                                              width=130, side="left")
        self.ready_btn = self._kh_action_btn(brow, "Ready", self.toggle_ready,
                                              style="gold", width=110, side="left")
        self.leave_btn = self._kh_action_btn(brow, "Leave", self.leave_lobby,
                                              width=90, side="left")
        self.ready_btn.kh_configure(disabled=True)
        self.leave_btn.kh_configure(disabled=True)

    def _kh_check(self, parent, text, var, cmd=None):
        """Single on/off KH-style toggle for a BooleanVar."""
        h = 52
        c = tk.Canvas(parent, height=h, bg=BG, highlightthickness=0)
        c.pack(fill="x", pady=(0, 3))
        c._disabled = False

        def _draw(hover=False):
            cw = c.winfo_width()
            if cw < 4:
                return
            c.delete("all")
            active = var.get()
            x1, x2, y1, y2, r = 1, cw-2, 1, h-2, 9
            if c._disabled:
                c.create_polygon(self._rr(x1,y1,x2,y2,r), smooth=True,
                                 fill="#050709", outline="#0d1428", width=1)
                c.create_text(cw//2, h//2, text=text, font=("Segoe UI", 9),
                              fill=FG2, anchor="center")
                return
            if active:
                c.create_polygon(self._rr(x1,y1,x2,y2,r), smooth=True,
                                 fill="#0e1420", outline=GOLD, width=1)
                c.create_text(cw//2, h//2, text=text, font=("Segoe UI", 9, "bold"),
                              fill=FG, anchor="center")
            elif hover:
                c.create_polygon(self._rr(x1,y1,x2,y2,r), smooth=True,
                                 fill="#0a0e18", outline="#2a3858", width=1)
                c.create_text(cw//2, h//2, text=text, font=("Segoe UI", 9),
                              fill=FG, anchor="center")
            else:
                c.create_polygon(self._rr(x1,y1,x2,y2,r), smooth=True,
                                 fill="#07090f", outline="#1e2840", width=1)
                c.create_text(cw//2, h//2, text=text, font=("Segoe UI", 9),
                              fill=FG2, anchor="center")

        def _click(e):
            if c._disabled:
                return
            var.set(not var.get())
            _draw()
            if cmd:
                cmd()

        def kh_set_disabled(state):
            c._disabled = state
            _draw()

        c.kh_set_disabled = kh_set_disabled
        c.bind("<Configure>", lambda e: _draw())
        c.bind("<Button-1>", _click)
        c.bind("<Enter>",    lambda e: _draw(hover=True))
        c.bind("<Leave>",    lambda e: _draw(hover=False))
        return c

    def _build_options(self, p):
        self.name = tk.StringVar(value=self.settings["name"])
        self.run  = tk.StringVar(value=self.settings["run"])
        self.share        = tk.BooleanVar(value=self.settings["share"])
        self.adopt        = tk.BooleanVar(value=self.settings["adopt"])
        self.enemy_sync   = tk.BooleanVar(value=self.settings["enemy_sync"])
        self.together     = tk.BooleanVar(value=self.settings["travel_together"])
        self.dll_mode     = tk.BooleanVar(value=self.settings.get("dll_mode", True))
        self.hud          = tk.BooleanVar(value=self.settings["hud"])
        self.check_updates = tk.BooleanVar(value=self.settings.get("check_updates", True))

        w = tk.Frame(p, bg=BG)
        w.pack(anchor="nw", padx=20, pady=20)
        tk.Frame(w, width=760, height=1, bg=BG).pack()

        def sec_lbl(text):
            tk.Label(w, text=text, bg=BG, fg=GOLD,
                     font=("Segoe UI", 7, "bold")).pack(anchor="w", padx=4, pady=(6, 3))

        def divider():
            tk.Frame(w, height=1, bg=BORDER).pack(fill="x")

        # ── SESSION ─────────────────────────────────────────────────────────
        divider()
        sec_lbl("SESSION")
        nrow = tk.Frame(w, bg=BG)
        nrow.pack(anchor="w", pady=(0, 6))
        tk.Label(nrow, text="My name:", bg=BG, fg=FG2,
                 font=("Segoe UI", 9)).pack(side="left", padx=(4, 0))
        ttk.Entry(nrow, textvariable=self.name, width=16).pack(side="left", padx=8)

        # ── PROGRESS ────────────────────────────────────────────────────────
        divider()
        sec_lbl("PROGRESS")
        self._kh_check(w, "Share progress  (story, chests, munny, items)",
                       self.share, self._sync_role)
        self.adopt_box = self._kh_check(
            w, "Start from the host's progress  (replaces mine in memory)", self.adopt)
        self._kh_check(w, "Share enemies  (the host's enemies drive the other player's)",
                       self.enemy_sync)

        # ── GAMEPLAY ────────────────────────────────────────────────────────
        divider()
        sec_lbl("GAMEPLAY")
        self._kh_check(w, "Always travel together  (instead of F6 to meet up)", self.together)
        self._kh_check(w, "Show the other player's HP gauge on my HUD", self.hud)
        self._kh_check(w, "In-game DLL mode  (new co-op engine, testing: both players must use it)", self.dll_mode)

        # ── APP ─────────────────────────────────────────────────────────────
        divider()
        sec_lbl("APP")
        self._kh_check(w, "Check for updates automatically", self.check_updates)

    def _build_log(self, p):
        logf = ttk.Frame(p)
        logf.pack(fill="both", expand=True)
        self.log = tk.Text(logf, wrap="word", font=("Consolas", 8), state="disabled",
                           bg=LOG_BG, fg=LOG_FG, insertbackground=FG, relief="flat",
                           selectbackground=GOLD, selectforeground=BG, padx=6, pady=4,
                           highlightthickness=1, highlightbackground=BORDER)
        scroll = ttk.Scrollbar(logf, command=self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.log.pack(side="left", fill="both", expand=True)

    def _sync_role(self):
        joining = self.role.get() == "join"
        local   = getattr(self, "local_mode", tk.BooleanVar()).get()
        if local:
            # Local mode: no code or address needed — always loopback
            self._addr_row.pack_forget()
        elif RELAY_URL:
            # P2P mode: code entry only shown for joiner
            if joining:
                self._addr_row.pack(anchor="w", pady=(5, 0))
            else:
                self._addr_row.pack_forget()
            self.address_entry.configure(state="normal")
        else:
            self.address_entry.configure(state="normal" if joining else "disabled")
        self.adopt_box.kh_set_disabled(not (joining and self.share.get()))
        if hasattr(self, "lobby_btn"):
            self.lobby_btn.kh_configure(text="Join lobby" if joining else "Host lobby")

    def write(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text.rstrip("\n") + "\n")
        if int(self.log.index("end-1c").split(".")[0]) > 400:
            self.log.delete("1.0", "100.0")
        self.log.see("end")
        self.log.configure(state="disabled")

    def set_status(self, text, color=S_INFO):
        self.status.set(text)
        self.status_label.configure(fg=color)

    # --- auto-update --------------------------------------------------------------------------------------
    def _auto_check(self):
        """Looks for an update now and again every UPDATE_EVERY seconds, so the banner also shows in a launcher that
        stays open. Not while an update installs, or waits for the end of the game to restart."""
        if GITHUB_REPO and self.check_updates.get() and not getattr(self, "_updating", False):
            threading.Thread(target=self._check_update, daemon=True).start()
        self.root.after(UPDATE_EVERY * 1000, self._auto_check)

    def _check_update(self, asked=False):
        """Looks for newer releases of KH2 (with the launcher) and KH1, each by its own version: the banner shows if there
        is one. asked = the menu's "Check for updates", which says the result either way. The project folder (git) is
        never updated: a release would overwrite the source. KH1 only counts for who has it (INSTALL downloads it)."""
        def say(text, color):
            if asked:
                self.root.after(0, lambda: self.set_status(text, color))
        remove_old_files(HERE)
        found, have = [], []
        try:
            for game, (repo, _) in update_parts().items():
                if not repo or game == "kh1" and not kh1_installed():
                    continue
                tag, url = latest_release(repo)
                if tag and newer(tag, local_version(game)):
                    found.append((game, tag, url))
                have.append(f"{game.upper()} {local_version(game)}")
        except Exception:
            return say("Couldn't check for updates: is the internet working?", S_ERR)
        if os.path.exists(os.path.join(HERE, ".git")):
            return say("This is the project folder: update it with git", S_INFO)
        self._updates = found
        if found:
            self.root.after(0, self._show_update_banner)
            say("Update available: " + " and ".join(f"{g.upper()} {t}" for g, t, _ in found) + ". Press Install in the banner", S_INFO)
        else:
            say(f"You're up to date ({', '.join(have)})", S_OK)

    def _show_update_banner(self):
        if not getattr(self, "_updates", None) or getattr(self, "_updating", False):   # (a check that ended after Install was pressed)
            return
        game, tag, _ = self._updates[0]   # (one at a time: the launcher restarts after each and finds the other)
        self._update_lbl.configure(text=f"  \u2726 Update available: {game.upper()} {tag}  \u2014  click Install to download")
        self._update_banner.pack(fill="x", padx=0, pady=0)
        # Move banner to just below the header (it was created but not packed)
        self._update_banner.lift()

    def do_update(self):
        if not getattr(self, "_updates", None) or getattr(self, "_updating", False):
            return
        game, tag, url = self._updates[0]
        if not url:
            self.write(f"Update {game.upper()} {tag}: no .zip asset found in the GitHub release")
            return
        self._updating = True
        self._update_lbl.configure(text=f"  Downloading {game.upper()} {tag}...")
        self.root.update_idletasks()
        threading.Thread(target=self._download_update, args=(game, tag, url), daemon=True).start()

    def _download_update(self, game, tag, url):
        name = f"{game.upper()} {tag}"
        try:
            install_release(game, tag, url)
            note = None
            if game == "kh2":
                self.root.after(0, lambda: self._update_lbl.configure(text="  Rebuilding OpenKH mod files..."))
                note = self._post_install_rebuild()
            if note:
                self.root.after(0, lambda: self._update_lbl.configure(text=f"  \u2713 Updated to {name} \u2014 {note}"))
            else:
                self.root.after(0, lambda: self._restart_when_idle(name))
        except Exception as e:
            text = f"  Update failed: {e}"   # (e is gone by the time the lambda runs)
            self.root.after(0, lambda: self._update_lbl.configure(text=text))
            self._updating = False   # (the next check offers it again)

    def _restart_when_idle(self, tag):
        """After an update: close and open again as the new version, but not in the middle of a game or a lobby."""
        if (self.proc or self.waiting_since or self.lobby or getattr(self, "_lobby_connecting", False)
                or getattr(self, "installing", False)):
            self._update_lbl.configure(text=f"  \u2713 Updated to {tag} \u2014 the launcher restarts once you're done playing")
            self.root.after(2000, lambda: self._restart_when_idle(tag))
            return
        self._update_lbl.configure(text=f"  \u2713 Updated to {tag} \u2014 restarting...")

        def go():
            if self.proc or self.waiting_since:   # PLAY was pressed in the meantime
                self._restart_when_idle(tag)
                return
            self.restart = True   # (relaunch() below, once the window is gone)
            self.on_close()
        self.root.after(1500, go)

    def _post_install_rebuild(self):
        """Rebuild both kh2coop OpenKH mod variants then trigger a silent Mods Manager build.
        Returns None on full success, or a short string to show in the update banner."""
        if self.dll_mode.get():
            return None   # (PLAY installs the new DLL and its files itself)
        py = python_exe()
        game_dir = find_game_dir(self.settings.get("game_dir", ""))
        if not game_dir:
            return "press Build in the Mods Manager, then restart"
        _, _, openkh = check_setup(game_dir, self.settings.get("play_as", "sora"))
        if not openkh:
            return "press Build in the Mods Manager, then restart"
        # Rebuild both Sora and Roxas variants so either character works after update
        for extra in ([], ["--sora"]):
            try:
                r = subprocess.run([py, os.path.join(HERE, "make_v2_mod.py"), openkh] + extra,
                                   cwd=HERE, capture_output=True, text=True,
                                   creationflags=NO_WINDOW, timeout=60)
                if r.returncode != 0:
                    return "press Build in the Mods Manager, then restart"
            except Exception:
                return "press Build in the Mods Manager, then restart"
        return "mod files rebuilt \u2014 press Build in the Mods Manager, then restart"  # (no command-line build)

    def kh1(self):
        """Playing KH1? (launcher.pyw's choice; this window only knows KH2)"""
        return False

    def kh2_connection(self):
        """(role, same PC) to remember: KH2's, also while launcher.pyw is on KH1."""
        return self.role.get(), self.local_mode.get()

    # --- the lobby ----------------------------------------------------------------------------------------
    def _me(self):
        return {"name": self.name.get().strip()[:20] or "Player", "play_as": self.play_as.get(),
                "run": self.run.get()}

    def open_lobby(self):
        if getattr(self, "lobby", None) or self.proc or getattr(self, "_lobby_connecting", False):
            return
        sys.path.insert(0, HERE)
        self.save_settings()
        local = self.local_mode.get()
        if local:
            from lobby import Lobby
            joining = self.role.get() == "join"
            address = "127.0.0.1" if joining else ""
            lob = Lobby(self.role.get(), address, self._me())
            self._on_lobby_connected(lob)
            return
        if RELAY_URL:
            from lobby import P2PLobby
            joining = self.role.get() == "join"
            code = self._code_var.get().strip().upper() if joining else ""
            if joining and not re.match(r"^[A-Z]{4}$", code):
                self.set_lobby_note("Enter the 4-letter code your friend shared", S_ERR)
                return
            self.set_lobby_note("Connecting — discovering your public address...", S_WARN)
            self.lobby_btn.kh_configure(disabled=True)
            self._lobby_connecting = True
            self.leave_btn.kh_configure(disabled=False)   # (the wait for a joiner can be long: let them back out)
            self._lobby_try = getattr(self, "_lobby_try", 0) + 1
            attempt = self._lobby_try
            role = self.role.get()
            me = self._me()
            def _on_code(c):
                def _show():
                    if attempt != self._lobby_try:
                        return   # (left meanwhile)
                    self._code_display.configure(text=c)
                    self._copy_btn.pack(side="left", padx=(8, 0), pady=(6, 0))
                    self.lobby_me.set("")
                    self.lobby_peer.set("Friend: not joined yet")
                    self.set_lobby_note("Share this code with your friend and wait for them to join. "
                                        "(Both windows on this PC? Press Leave and pick Same PC in both.)", S_WARN)
                self.root.after(0, _show)
            def _connect():
                lob = P2PLobby(role, code, me, on_code=_on_code if not joining else None)
                self.root.after(0, lambda: self._on_lobby_connected(lob, attempt))
            threading.Thread(target=_connect, daemon=True).start()
        else:
            from lobby import Lobby
            if self.role.get() == "join" and not re.match(r"^[\w.\-:]+$", self.address.get().strip()):
                self.set_lobby_note("Type your friend's address first (for example 192.168.1.20)", S_ERR)
                return
            lob = Lobby(self.role.get(), self.address.get().strip(), self._me())
            self._on_lobby_connected(lob)

    def _on_lobby_connected(self, lob, attempt=None):
        if attempt is not None and attempt != getattr(self, "_lobby_try", 0):
            try:   # the player left (or started over) while this one was still connecting
                lob.close()
            except Exception:
                pass
            return
        self._lobby_connecting = False
        if lob.error:
            self.set_lobby_note(lob.error, S_ERR)
            self.lobby_btn.kh_configure(disabled=False)
            return
        self.lobby = lob
        self.go_at = None
        self.lobby_btn.kh_configure(disabled=True)
        self.ready_btn.kh_configure(disabled=False, text="Ready")
        self.leave_btn.kh_configure(disabled=False)
        if RELAY_URL and self.role.get() == "host":
            pass  # code + note already set by on_code callback
        elif RELAY_URL:
            self.set_lobby_note("Connected — waiting for host to open the lobby...", S_WARN)
        else:
            self.set_lobby_note("In the lobby: waiting for your friend..." if self.role.get() == "host"
                                else "Looking for your friend's lobby...", S_WARN)

    def _lobby_changed(self):
        if getattr(self, "lobby", None):
            self.lobby.set(**self._me())

    def toggle_ready(self):
        if not getattr(self, "lobby", None):
            return
        ready = not self.lobby.me["ready"]
        self.lobby.set(ready=ready, **self._me())
        self.ready_btn.kh_configure(text="Not ready" if ready else "Ready")

    def leave_lobby(self):
        self._lobby_try = getattr(self, "_lobby_try", 0) + 1   # (a lobby still connecting is dropped when it ends)
        if getattr(self, "lobby", None):
            self.lobby.close()
        try:
            from lobby import close_pending
            close_pending()   # (a P2P lobby still waiting for a joiner holds UDP 27015 too)
        except ImportError:
            pass
        self.lobby, self.go_at, self._lobby_connecting = None, None, False
        self.lobby_btn.kh_configure(disabled=False)
        self.ready_btn.kh_configure(disabled=True, text="Ready")
        self.leave_btn.kh_configure(disabled=True)
        self.lobby_me.set("")
        self.lobby_peer.set("")
        if RELAY_URL:
            self._code_display.configure(text="")
            self._copy_btn.pack_forget()
        self.set_lobby_note("Left the lobby.")

    def set_lobby_note(self, text, color=S_INFO):
        self.lobby_note.set(text)
        self.lobby_note_label.configure(fg=color)

    def _copy_code(self, event=None):
        code = self._code_display.cget("text")
        if not code:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(code)
        self._copy_btn.configure(text="✓", fg=S_OK)
        self.root.after(1200, lambda: self._copy_btn.configure(text="⧉", fg=FG2))

    def _lobby_tick(self):
        """Show both players, and start once the countdown has run out (the host's lobby lets the port go a moment
        later, so the joiner hears the end too)."""
        lobby = getattr(self, "lobby", None)
        if not lobby:
            return
        lobby.set(**self._me())   # (name, character, run: changed in the window)
        who = {"sora": "Sora", "roxas": "Roxas", "riku": "Riku", "kairi": "Kairi"}
        me = lobby.me
        self.lobby_me.set(f"You: {me['name']} as {who.get(me['play_as'], '?')}"
                          f" ({'ready' if me['ready'] else 'not ready'})")
        peer = lobby.peer()
        if not peer:
            self.lobby_peer.set("Friend: not in the lobby yet")
            if not self.go_at:
                self.set_lobby_note("Waiting for your friend to open the lobby...", S_WARN)
        else:
            self.lobby_peer.set(f"Friend: {peer.get('name', '?')} as {who.get(peer.get('play_as'), '?')}"
                                f" ({'ready' if peer.get('ready') else 'not ready'})")
            problems = []
            if peer.get("game", "kh2") != me.get("game", "kh2"):
                problems.append("one of you picked KH1 and the other KH2: pick the same game")
            elif peer.get("play_as") == me["play_as"]:
                problems.append("you both picked the same character: one plays Sora, the other Roxas")
            if peer.get("version") != me["version"]:
                problems.append("your co-op files differ: both use the same kh2coop package")
            if problems and not self.go_at:
                self.set_lobby_note("Fix first: " + "; ".join(problems), S_ERR)
            elif lobby.remaining is not None and not lobby.go:
                self.set_lobby_note(f"Starting in {int(lobby.remaining) + 1}...", S_OK)
            elif not lobby.go:
                self.set_lobby_note("Both here: press Ready when you are." if not (me["ready"] and peer.get("ready"))
                                    else "Both ready!", S_INFO)
        if lobby.go and not self.go_at:
            self.go_at = time.time()
            what = "start a new game or load a co-op save"
            self.set_lobby_note(f"Go! Both of you: {what} now.", S_OK)
            self.write(f"Lobby: starting together ({what}); co-op starts by itself once you're in the game")
        if self.go_at and time.time() - self.go_at > GO_GRACE:
            lobby.close()
            self.lobby = None
            self.lobby_btn.kh_configure(disabled=False)
            self.ready_btn.kh_configure(disabled=True, text="Ready")
            self.leave_btn.kh_configure(disabled=True)
            self.start()   # (the game started if it isn't running; co-op once the save is loaded)

    # --- running main.py ----------------------------------------------------------------------------------
    def steam_mode(self):
        """DLL mode through a Steam friend (the default on the Steam version), not a lobby code."""
        import dll_mode
        return bool((self.dll_mode.get() or self.kh1()) and self.settings.get("conn") != "code"
                    and dll_mode.steam_version(find_game_dir(self.settings.get("game_dir", ""))))

    def command(self):
        if self.steam_mode():
            pid = getattr(self, "_game_pid", None)
            return [python_exe(), "-u", os.path.join(HERE, "steam_watch.py"), self.role.get(),
                    getattr(self, "_dll_logs", HERE)] + (["--pid", str(pid)] if pid else []) \
                + (["--game", "kh1"] if self.kh1() else [])
        cmd = [python_exe(), "-u", os.path.join(HERE, "dll_bridge.py" if self.dll_mode.get() or self.kh1() else "main.py"),
               self.role.get()]
        if self.role.get() == "join":
            if self.local_mode.get():
                cmd.append("127.0.0.1")
            else:
                # In P2P mode use the STUN-discovered host IP; fall back to typed address
                p2p_ip = getattr(getattr(self, "lobby", None), "peer_public_ip", None)
                cmd.append(p2p_ip or (self._code_var.get().strip() if RELAY_URL else self.address.get().strip()))
        if self.dll_mode.get() or self.kh1():   # (dll_bridge.py: the connection; the DLL in the game does the rest)
            pid = getattr(self, "_game_pid", None)
            return cmd + (["--pid", str(pid)] if pid else []) \
                + (["--kh1-logs", getattr(self, "_dll_logs", HERE)] if self.kh1() else [])
        cmd.append("--v2")
        cmd += ["--play-as", self.play_as.get()]
        if not self.share.get():
            cmd.append("--no-share")
        elif self.role.get() == "join":
            cmd += ["--adopt", "yes" if self.adopt.get() else "no"]
        cmd += ["--enemy-sync", "auto" if self.enemy_sync.get() else "off"]
        if self.together.get():
            cmd += ["--travel", "together"]
        pid = getattr(self, "_game_pid", None)
        if pid:
            cmd += ["--pid", str(pid)]
        if getattr(self, "local_mode", tk.BooleanVar()).get():
            cmd += ["--interp", "30"]
        return cmd

    # --- mod auto-fix + windowed config helpers ---------------------------------------------------

    def _kh_config_path(self):
        """Find config1525.dat (KH2's display settings) in the user's My Games folder."""
        base = os.path.join(documents(), GAME_DOCS, "Steam")
        if not os.path.isdir(base):
            return None
        for entry in os.listdir(base):
            cfg = os.path.join(base, entry, "config1525.dat")
            if os.path.exists(cfg):
                return cfg
        return None

    def _patch_windowed_config(self, windowed=True):
        """Set display mode in config1525.dat: windowed (0x00) or fullscreen (0x03)."""
        cfg = self._kh_config_path()
        if not cfg:
            return
        try:
            data = bytearray(open(cfg, "rb").read())
            if len(data) > 0x1E:
                data[0x1E] = 0x00 if windowed else 0x03
                open(cfg, "wb").write(data)
        except OSError:
            pass

    def _auto_fix_mods(self, game_dir, play_as):
        """Enable the right kh2coop mod, disable conflicting ones, build. Returns (ok, msg)."""
        # Local mode: both launchers share one game folder, so they must agree on the same mod config.
        # Always use sora config (v2-roxas) to avoid the two launchers writing conflicting mods-KH2.txt
        # entries and running competing builds at the same time.
        local = getattr(self, "local_mode", tk.BooleanVar()).get()
        if local:
            play_as = "sora"
        # Serialise builds across launcher instances (local co-op: two launchers, one OpenKH folder)
        lock = os.path.join(HERE, ".building")
        deadline = time.time() + 90
        while True:
            try:
                fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.close(fd)
                break
            except FileExistsError:
                try:
                    if time.time() - os.path.getmtime(lock) > 240:  # stale lock
                        os.remove(lock)
                        continue
                except OSError:
                    pass
                if time.time() > deadline:
                    return False, "Another build is still running — try again in a moment"
                time.sleep(2)
        try:
            return self._auto_fix_mods_locked(game_dir, play_as)
        finally:
            try:
                os.remove(lock)
            except OSError:
                pass

    def _auto_fix_mods_locked(self, game_dir, play_as):
        """Inner body of _auto_fix_mods, called with the build lock held."""
        _, _, openkh = check_setup(game_dir, play_as)
        if not openkh:
            return False, "Couldn't find OpenKH folder"
        mod       = MODS[play_as]
        other     = MODS["roxas" if play_as == "sora" else "sora"]
        to_remove = set(OLD_MODS) | {other}
        if play_as == "sora":
            to_remove.add(ROXAS_COMPLETE)
        mods_txt  = os.path.join(openkh, "mods-KH2.txt")
        try:
            try:
                lines = open(mods_txt, encoding="utf-8").read().splitlines()
            except OSError:
                lines = []
            new_lines = [l for l in lines if l.strip() not in to_remove]
            if mod not in new_lines:
                new_lines.append(mod)
            if play_as == "roxas" and ROXAS_COMPLETE not in new_lines:
                if not os.path.isdir(os.path.join(openkh, "mods", "kh2", *ROXAS_COMPLETE.split("/"))):
                    return False, f"Playing as Roxas needs {ROXAS_COMPLETE}: add it in the Mods Manager first"
                new_lines.append(ROXAS_COMPLETE)
            if new_lines != lines:
                open(mods_txt, "w", encoding="utf-8").write("\n".join(new_lines) + "\n")
        except OSError as e:
            return False, f"Couldn't update mods list: {e}"
        # Rebuild mod source files
        py = python_exe()
        make_script = os.path.join(HERE, "make_v2_mod.py")
        mod_out = os.path.join(openkh, "mods", "kh2", *mod.split("/"))
        if not os.path.isdir(mod_out) and os.path.exists(make_script):
            extra = ["--sora"] if play_as == "roxas" else []
            r = subprocess.run([py, make_script, openkh] + extra, cwd=HERE,
                               capture_output=True, text=True, creationflags=NO_WINDOW, timeout=60)
            if r.returncode != 0:
                return False, (r.stderr.strip() or r.stdout.strip() or "make_v2_mod.py failed")
        # Never rebuild under a running game: the build rewrites the mod's files, and a game that starts (or loads a
        # room) meanwhile misses some for good (same-PC co-op: the second game booted during the first launcher's
        # build and its Roxas never got his motion set, N_ZZ010.mset: a T-pose in every room).
        if game_running():
            return False, ("KH2 is already running with the other mod setup: close the game, then press Start "
                           "(rebuilding now would change its files while it runs)")
        # First choice: tools/okhbuild runs the Mods Manager's own Build without its window (it must be closed).
        name = "Roxas" if play_as == "roxas" else "Sora"
        built, why = headless_build(openkh)
        if built:
            return True, mod
        print(f"headless build: {why}")
        # Otherwise open the Mods Manager with the new list for the player to press Build. (It reads mods-KH2.txt
        # when it opens, so an open one must be closed first.)
        mm_exe = mods_manager_exe(openkh)
        if not mm_exe:
            return False, f"Mod list set for {name}: open the Mods Manager, press Build, then Start here"
        if mods_manager_running():
            return False, f"Mod list set for {name}: close the Mods Manager, open it again, press Build, then Start"
        subprocess.Popen([mm_exe], cwd=os.path.dirname(mm_exe))
        return False, f"Mod list set for {name}: in the Mods Manager window press Build, then Start here again"

    def _dll_launch(self, game_dir):
        """DLL mode (background thread): install the DLL mod, Build if it changed, write the game's kh2coop.ini, then
        start the game and the bridge at once (the DLL does the rest in the game: no save page, no Python patches)."""
        import dll_mode
        def fail(msg):
            self.root.after(0, lambda: (self.write(f"DLL mode: {msg}"), self.set_status(msg, S_ERR),
                                        self.start_btn.configure(state="normal")))
        openkh = check_setup(game_dir, self.play_as.get(), for_dll=True)[2]
        if not openkh:
            return fail("Couldn't find the OpenKH folder")
        if os.path.exists(game_script()):
            try:
                remove_game_script()
            except OSError as e:
                return fail(f"Couldn't remove the old game script {game_script()}: {e}")
        try:
            changed = dll_mode.install(openkh)
        except (OSError, RuntimeError) as e:
            return fail(str(e))
        if changed:
            if game_running():
                return fail("Close KH2 first: the mod list changed and needs a Build")
            self.root.after(0, lambda: self.set_status("DLL mode: building the mods...", S_WARN))
            built, why = headless_build(openkh)
            if not built:
                return fail(f"Build failed ({why}): open the Mods Manager, press Build, then Start")
        code = self._code_var.get().strip() if RELAY_URL else ""
        steam = self.steam_mode()
        # (a lobby code too: the Steam version of the game itself needs Steam)
        if (steam or dll_mode.steam_version(game_dir)) and not game_running():
            if not steam_running():
                return fail("Open Steam and sign in first, then press Play")
            if not steam_signed_in():
                return fail("Steam is open but not signed in: sign in, then press Play")
        self._dll_logs = os.path.join(openkh, "mod", "kh2", "dll")
        try:
            changed = dll_mode.write_game_ini(game_dir, self.role.get(), code, steam=steam)
            if changed and game_running():   # (the game reads it only when it starts)
                return fail("Close KH2 first, then press Play: the way you connect has changed")
            dll_mode.write_player_ini(game_dir, self.settings)
        except OSError as e:
            return fail(f"Couldn't write kh2coop.ini: {e}")
        self.root.after(0, lambda: self._dll_start(game_dir, steam, fail, "DLL mode: on the title screen pick "
                                                   "LOAD (CO-OP), or NEW GAME > Co-op"))

    def _dll_game(self):
        """(name, exe, its log's name) of the game that DLL mode starts."""
        return ("KH1", "KINGDOM HEARTS FINAL MIX.exe", "kh1coop") if self.kh1() else ("KH2", GAME_EXE, "kh2coop")

    def _dll_start(self, game_dir, steam, fail, next_step):
        """Everything is in place (main thread): the game, then what connects it or watches it."""
        import dll_mode
        title, exe, log = self._dll_game()
        steam_copy = dll_mode.steam_version(game_dir)
        if game_running(exe=exe):
            if not game_running(getattr(self, "_game_pid", None), exe):
                self._game_pid = None   # (not the one we started before: started from Steam, say)
        elif steam_copy and self.settings.get("start_through_steam"):
            return self._dll_steam_start(game_dir)
        else:
            try:
                allow_direct_start(game_dir)
                game = subprocess.Popen([os.path.join(game_dir, exe)], cwd=game_dir)
                self._game_pid = game.pid
                self.write(f"Starting {title} (DLL mode)")
            except OSError as e:
                return fail(f"Couldn't start the game: {e}")
            if steam_copy:
                def check():
                    if closed_early(game, self._dll_logs, name=log):
                        try:
                            note = early_close_note(game.returncode)
                        except (OSError, AttributeError) as e:
                            note = f"{title} closed while starting ({game.returncode}; {e})"
                        self.root.after(0, lambda: (self.write(note), self._dll_steam_start(
                            game_dir, "It closed while starting: ")))
                threading.Thread(target=check, daemon=True).start()
        self.launch_main()
        if not steam:   # (steam_watch.py says what to do next)
            self.set_status(next_step, S_WARN)

    def _dll_steam_start(self, game_dir, why="", tries=20):
        """Some PCs' Steam only accepts the game when Steam itself starts it (a friend's, 2026-12-29: ours closed at
        once, Steam's Play worked). Remembered, so the next PLAY goes this way at once."""
        if self.proc and tries:   # the closed game's watcher is about to end
            self.root.after(500, lambda: self._dll_steam_start(game_dir, why, tries - 1))
            return
        title, exe, _ = self._dll_game()
        if self.proc or game_running(exe=exe):
            return
        self._game_pid = None   # (Steam's: found by name)
        try:
            start_through_steam(game_dir, title.lower())
        except OSError as e:
            self.write(f"DLL mode: {e}")
            self.start_btn.configure(state="normal")
            self.set_status("Couldn't start it through Steam: press Play in Steam, then pick " + title, S_ERR)
            return
        self.settings["start_through_steam"] = True
        self.save_settings()
        self.launch_main()
        self.write(why + f"Starting {title} through Steam")
        self.set_status(why + f"Starting {title} through Steam...", S_WARN)

    def _dll_off(self, game_dir):
        """Python mode: make sure the DLL can't load next to main.py's patches (both hook the same game code)."""
        try:
            import dll_mode
            openkh = check_setup(game_dir, self.play_as.get())[2]
            dll_mode.remove_game_ini(game_dir)
            if openkh:
                dll_mode.uninstall(openkh)
                if not game_running():
                    built_dll = os.path.join(openkh, "mod", "kh2", "dll", "kh2coop.dll")
                    if os.path.exists(built_dll):
                        os.remove(built_dll)
        except OSError:
            pass

    def _auto_fix_then_launch(self, game_dir):
        """Background thread: auto-enable mod + build, then continue launch."""
        play_as = self.play_as.get()
        self.root.after(0, lambda: self.set_status("Enabling the right mod and building...", S_WARN))
        ok, msg = self._auto_fix_mods(game_dir, play_as)
        if ok:
            self.root.after(0, lambda: self.write(f"Auto-enabled {msg} and rebuilt successfully"))
            self.root.after(0, lambda: self._do_launch(game_dir))
        else:
            self.root.after(0, lambda: (self.write(f"Auto-fix: {msg}"),
                                        self.set_status(msg, S_ERR),
                                        self.start_btn.configure(state="normal"),
                                        self.stop_btn.configure(state="disabled")))

    def _pid_alive(self, pid):
        """True if the given process is still running."""
        try:
            out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"],
                                 capture_output=True, text=True, creationflags=NO_WINDOW)
            return str(pid) in out.stdout
        except OSError:
            return False

    def _start_save_page(self, pid):
        """The co-op save page on the Load screen (save_page.py): runs on a thread for as long as the game does,
        from the title screen on (main.py only starts once a save is loaded). One per game process."""
        pages = self.__dict__.setdefault("_save_pages", {})
        t = pages.get(pid)
        if t and t.is_alive():
            return
        try:
            import save_page
            pages[pid] = save_page.start(pid, log=lambda s: self.root.after(0, self.write, s))[0]
        except Exception as e:                          # never let it stop the launch
            self.write(f"save page: {e}")
        try:                                            # the co-op rows in the game's Config menu (Enemy HP, ...)
            import game_options
            opts = self.__dict__.setdefault("_game_options", {})
            if not (opts.get(pid) and opts[pid].is_alive()):
                opts[pid] = game_options.start(pid, log=lambda s: self.root.after(0, self.write, s),
                                               saved=self.settings.get("game_options") or [],
                                               save=lambda v: self.root.after(0, self._save_game_options, v))[0]
        except Exception as e:
            self.write(f"game options: {e}")

    def _save_game_options(self, vals):
        """a co-op row in the game's Config menu changed: keep it for next time"""
        self.settings["game_options"] = list(vals)
        self.save_settings()

    def _do_launch(self, game_dir):
        """Actually launch the game exe and begin waiting for a save (main thread)."""
        local = getattr(self, "local_mode", tk.BooleanVar()).get()
        if local:
            self._patch_windowed_config(True)
        # In local mode, reuse the KH2 process we already started this session rather than
        # launching a third instance every time the user presses Start after a disconnect.
        existing_pid = getattr(self, "_game_pid", None)
        if local and existing_pid and self._pid_alive(existing_pid):
            self.write("KH2 already running (reusing existing window)")
            self._start_save_page(existing_pid)
        elif not game_running() or local:
            try:
                allow_direct_start(game_dir)
                gp = subprocess.Popen([os.path.join(game_dir, GAME_EXE)], cwd=game_dir)
                self._game_pid = gp.pid
            except OSError as e:
                self.set_status(f"Couldn't start the game: {e}", S_ERR)
                self.start_btn.configure(state="normal")
                self.stop_btn.configure(state="disabled")
                return
            self.write("Starting KH2" + (" (windowed)" if local else ""))
            self._start_save_page(gp.pid)
        else:
            self._start_save_page(None)                 # (the game was already running: found by name)
        self.waiting_since = time.time()
        self.start_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self.set_status("Waiting for you to load a save in the game...", S_WARN)

    # --- start / stop ------------------------------------------------------------------------------------

    def start(self):
        """Check the setup, start the game if it isn't running, and start co-op once a save is loaded."""
        if self.proc or self.waiting_since:
            return
        # Another launcher (same-PC co-op) is building the mod: starting the game now would boot it on half-written
        # files. Wait for that build, then check again.
        lock = os.path.join(HERE, ".building")
        try:
            building = time.time() - os.path.getmtime(lock) < 240   # (older: left by a launcher that died mid-build)
        except OSError:
            building = False
        if building:
            self.set_status("Waiting for the other launcher's mod build to finish...", S_WARN)
            self.root.after(1000, self.start)
            return
        game_dir = find_game_dir(self.settings.get("game_dir", ""))
        if not game_dir:
            self.set_status("Couldn't find KH2: press \"Game folder...\" and pick the game's folder", S_ERR)
            return
        if self.dll_mode.get() or self.kh1():
            self.save_settings()
            self.start_btn.configure(state="disabled")
            self.stop_btn.configure(state="disabled")
            threading.Thread(target=self._dll_launch, args=(game_dir,), daemon=True).start()
            return
        self._dll_off(game_dir)
        # Same PC: both games share one build, always the Sora setup (_auto_fix_mods), so check against that one;
        # checking against Roxas's made this launcher see a fine setup and launch while the other one rebuilt.
        local = getattr(self, "local_mode", tk.BooleanVar()).get()
        problems, notes, self.openkh = check_setup(game_dir, "sora" if local else self.play_as.get())
        for line in notes:
            self.write(line)
        # Auto-fix any problem that only requires Mods Manager actions or make_v2_mod
        fixable = problems and all(
            ("Mods Manager" in p or "make_v2_mod" in p) and "setup wizard" not in p
            for p in problems
        )
        if fixable:
            self.save_settings()
            self.start_btn.configure(state="disabled")
            self.stop_btn.configure(state="disabled")
            threading.Thread(target=self._auto_fix_then_launch, args=(game_dir,), daemon=True).start()
            return
        if problems:
            for line in problems:
                self.write("Setup: " + line)
            self.set_status(problems[0], S_ERR)
            return
        self.save_settings()
        self._do_launch(game_dir)

    def open_mods_manager(self):
        openkh = self.openkh
        if not openkh:
            game_dir = find_game_dir(self.settings.get("game_dir", ""))
            openkh = check_setup(game_dir, self.play_as.get(),
                                 for_dll=self.dll_mode.get())[2] if game_dir else None
        exe = mods_manager_exe(openkh)
        if mods_manager_running():
            self.set_status("The Mods Manager is already open")
        elif exe:
            subprocess.Popen([exe], cwd=os.path.dirname(exe))
            self.set_status("Opened the Mods Manager: fix what the log says, press Build, then Start here")
        else:
            self.set_status("Couldn't find the OpenKH Mods Manager", S_ERR)

    def pick_game(self):
        from tkinter import filedialog
        d = filedialog.askdirectory(title=f"The game's folder ({GAME_FOLDER})")
        if d and os.path.exists(os.path.join(d, GAME_EXE)):
            self.settings["game_dir"] = os.path.normpath(d)
            self.save_settings()
            self.set_status("Game folder set")
        elif d:
            self.set_status(f"That folder doesn't have {GAME_EXE}", S_ERR)

    def launch_main(self):
        self.waiting_since = None
        # main.py binds the lobby's port (27015): an open or still-connecting lobby must let it go first
        if getattr(self, "lobby", None) or getattr(self, "_lobby_connecting", False):
            self.leave_lobby()
        pid = getattr(self, "_game_pid", None)   # (main.py --pid uses its own stop file: same-PC co-op)
        self._stop_path = os.path.join(HERE, f"stop_{pid}.flag") if pid else STOP_FLAG
        try:
            os.remove(self._stop_path)
        except OSError:
            pass
        env = dict(os.environ)
        if self.hud.get():
            env.pop("KH2COOP_NO_HUD", None)
        else:
            env["KH2COOP_NO_HUD"] = "1"
        cmd = self.command()
        self.write("> " + " ".join(f'"{c}"' if " " in c else c for c in cmd[2:]))
        try:
            self.proc = subprocess.Popen(cmd, cwd=HERE, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                         stderr=subprocess.STDOUT, text=True, bufsize=1, creationflags=NO_WINDOW)
        except OSError as e:
            self.set_status(f"Couldn't start Python: {e}", S_ERR)
            self.proc = None
            return
        self.echo_proc = None
        self.updates, self.last_update, self.connected_from = 0, 0.0, None
        threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()
        self.start_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self.set_status("Starting...")

    def _read(self, proc):
        for line in proc.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def echo_test(self):
        """Start both host (--send-only) and join (127.0.0.1 --delay 1000) on this PC for a solo echo test."""
        if self.proc or self.waiting_since:
            return
        game_dir = find_game_dir(self.settings.get("game_dir", ""))
        if not game_dir:
            self.set_status("Couldn't find KH2: press \"Game folder...\" and pick the game's folder", S_ERR)
            return
        problems, notes, self.openkh = check_setup(game_dir, self.play_as.get())
        for line in notes:
            self.write(line)
        if problems:
            for line in problems:
                self.write("Setup: " + line)
            self.set_status(problems[0], S_ERR)
            return
        self.save_settings()
        self._stop_path = STOP_FLAG   # (the echo test's main.py runs without --pid)
        try:
            os.remove(STOP_FLAG)
        except OSError:
            pass
        py = python_exe()
        host_cmd = [py, "-u", os.path.join(HERE, "main.py"), "host", "--v2",
                    "--play-as", self.play_as.get(), "--send-only"]
        join_cmd = [py, "-u", os.path.join(HERE, "main.py"), "join", "127.0.0.1", "--v2", "--delay", "1000"]
        self.write("> echo test: host --send-only + join 127.0.0.1 --delay 1000")
        try:
            self.proc = subprocess.Popen(host_cmd, cwd=HERE, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                         stderr=subprocess.STDOUT, text=True, bufsize=1, creationflags=NO_WINDOW)
            self.echo_proc = subprocess.Popen(join_cmd, cwd=HERE, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                              stderr=subprocess.STDOUT, text=True, bufsize=1, creationflags=NO_WINDOW)
        except OSError as e:
            self.set_status(f"Couldn't start Python: {e}", S_ERR)
            return
        self.updates, self.last_update, self.connected_from = 0, 0.0, None
        threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()
        self.start_btn.configure(state="disabled")
        self.echo_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self.set_status("Echo test running \u2014 load a save and walk through a door", S_WARN)

    def stop(self):
        if self.waiting_since and not self.proc:  # still waiting for a save: just stop waiting
            self.waiting_since = None
            self.start_btn.configure(state="normal")
            self.stop_btn.configure(state="disabled")
            self.set_status("Not running")
            return
        if not self.proc:
            return
        if self.echo_proc:
            try:
                self.echo_proc.kill()
            except OSError:
                pass
            self.echo_proc = None
        self.set_status("Stopping..." if self.kh1() else "Stopping (removing the in-game patches)...")
        open(getattr(self, "_stop_path", STOP_FLAG), "w").close()
        self.stop_btn.configure(state="disabled")
        self.stopping_since = time.time()

    def unpatch(self):
        if self.kh1():
            return   # (nothing of ours is written into KH1 from outside, and unpatch.py is KH2's)
        if self.proc:
            self.set_status("Stop first, then remove leftover patches", S_ERR)
            return
        pid = getattr(self, "_game_pid", None)
        if pid and not game_running(pid):
            self.set_status("The game is closed: nothing to unpatch")
            return
        out = subprocess.run([python_exe(), os.path.join(HERE, "unpatch.py")] + (["--pid", str(pid)] if pid else []),
                             cwd=HERE, capture_output=True, text=True, creationflags=NO_WINDOW)
        self.write((out.stdout + out.stderr).strip() or "unpatch.py finished")
        self.set_status("Leftover patches checked")

    def tick(self):
        self._lobby_tick()
        while True:
            try:
                line = self.lines.get_nowait()
            except queue.Empty:
                break
            if line is None:
                self.finished()
                break
            self.on_line(line)
        if self.waiting_since and not self.proc and time.time() - getattr(self, "_last_check", 0) > 1:
            self._last_check = time.time()
            if in_game(getattr(self, "_game_pid", None)):
                self.write("Save loaded: starting co-op")
                self.launch_main()
            elif not game_running(getattr(self, "_game_pid", None)) and time.time() - self.waiting_since > 60:
                self.waiting_since = None
                self.start_btn.configure(state="normal")
                self.stop_btn.configure(state="disabled")
                self.set_status("The game isn't running (closed, or it didn't start)", S_ERR)
        if self.proc:
            if self.last_update and time.time() - self.last_update < 3:
                pass  # status set by on_line
            elif getattr(self, "stopping_since", None) and time.time() - self.stopping_since > 15:
                self.write("main.py didn't stop in 15 s: closing it (then removing leftover patches)")
                self.proc.kill()
        self.root.after(200, self.tick)

    def on_line(self, line):
        m = re.match(r"STATUS (info|warn|ok|err) (.+)", line)   # steam_watch.py
        if m:
            self.set_status(m.group(2), {"info": S_INFO, "warn": S_WARN, "ok": S_OK, "err": S_ERR}[m.group(1)])
            self.write(m.group(2))
            return
        m = re.search(r"\[(\d+) updates received\]", line)
        if m:
            n = int(m.group(1))
            if n > self.updates:
                self.updates, self.last_update = n, time.time()
                self.set_status("Connected: playing together", S_OK)
            elif time.time() - self.last_update > 3:
                self.set_status("Running, waiting for the other player...", S_WARN)
            if "no data" not in line:
                return  # (once a second: too much for the log)
        if "connected from" in line:
            self.connected_from = line.strip()
        if line.startswith(("Hosting on port", "Joining ")):
            self.set_status("Running, waiting for the other player...", S_WARN)
        self.write(line)

    def finished(self):
        code = self.proc.poll() if self.proc else None
        self.proc = None
        killed = getattr(self, "stopping_since", None) and code not in (0, None)
        self.stopping_since = None
        try:
            os.remove(getattr(self, "_stop_path", STOP_FLAG))
        except OSError:
            pass
        if killed or (code not in (0, None)):
            self.unpatch()
            self.set_status("Stopped (with an error: see the log)", S_ERR)
        else:
            self.set_status("Not running")
        self.start_btn.configure(state="normal")
        self.echo_btn.configure(state="normal")
        self.stop_btn.configure(state="disabled")

    def save_settings(self):
        addr = self._code_var.get().strip().upper() if RELAY_URL else self.address.get().strip()
        role, local = self.kh2_connection()
        self.settings.update(role=role, play_as=self.play_as.get(), address=addr,
                             share=self.share.get(),
                             adopt=self.adopt.get(), enemy_sync=self.enemy_sync.get(),
                             travel_together=self.together.get(), hud=self.hud.get(),
                             dll_mode=self.dll_mode.get(),
                             name=self.name.get().strip(), run=self.run.get(),
                             check_updates=self.check_updates.get(),
                             local_mode=local)
        try:
            json.dump(self.settings, open(SETTINGS, "w"), indent=1)
        except OSError:
            pass

    def on_close(self):
        if getattr(self, "lobby", None):
            self.lobby.close()
        if self.proc:
            self.stop()
            self.root.after(500, self._close_when_done)
        else:
            self.root.destroy()

    def _close_when_done(self):
        if self.proc and time.time() - self.stopping_since < 15:
            self.root.after(500, self._close_when_done)
            return
        if self.proc:
            self.proc.kill()
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    launcher = Launcher(root)
    root.geometry("1280x800")
    root.resizable(False, False)
    root.mainloop()
    relaunch(launcher, "launcher_classic.pyw")
