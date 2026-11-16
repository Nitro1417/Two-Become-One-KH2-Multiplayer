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

HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS = os.path.join(HERE, "launcher.json")
STOP_FLAG = os.path.join(HERE, "stop.flag")
GAME_EXE = "KINGDOM HEARTS II FINAL MIX.exe"
NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW: main.py runs without a console of its own
DEFAULTS = {"role": "host", "play_as": "sora", "address": "", "share": True, "adopt": True, "enemy_sync": True,
            "travel_together": False, "hud": True, "name": "", "run": "new", "check_updates": True}
GO_GRACE = 1.5   # seconds the host's lobby keeps sending after the countdown, before main.py may take the port

# KH2 color palette
BG      = "#0d0f18"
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
# The launcher checks for a new release on startup and offers a one-click download + install.
# Releases should be a .zip with the kh2coop files at the root (same layout as the kh2coop folder here).
GITHUB_REPO = "Nitro1417/Two-Become-One-KH2-Multiplayer"


def python_exe():
    """The console Python next to the one running us (pythonw.exe -> python.exe), so main.py's output can be read."""
    exe = sys.executable
    if os.path.basename(exe).lower() == "pythonw.exe":
        console = os.path.join(os.path.dirname(exe), "python.exe")
        if os.path.exists(console):
            return console
    return exe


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


def check_setup(game_dir, play_as="sora"):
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
    script = os.path.join(HERE, "lua", "kh2coop.lua")
    target = os.path.join(documents(), GAME_DOCS, "scripts", "kh2", "kh2coop.lua")
    try:
        if not os.path.exists(target) or open(target, "rb").read() != open(script, "rb").read():
            os.makedirs(os.path.dirname(target), exist_ok=True)
            open(target, "wb").write(open(script, "rb").read())
            notes.append(f"Installed the co-op game script ({target}).")
    except OSError as e:
        problems.append(f"Couldn't install the co-op game script to {target}: {e}")
    return problems, notes, openkh


def in_game():
    """True once a save is loaded: the party table (exe+0xABCFE8) holds Sora."""
    try:
        sys.path.insert(0, HERE)
        from memory import GameMemory
        m = GameMemory(GAME_EXE)
        import struct
        return bool(struct.unpack("<Q", m.read(m.base + 0xABCFE8, 8))[0])
    except Exception:
        return False


def game_running():
    try:
        out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {GAME_EXE}"], capture_output=True, text=True,
                             creationflags=NO_WINDOW).stdout
    except OSError:
        return True  # can't tell: let main.py say so
    return GAME_EXE.lower() in out.lower()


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
        root.title("KH2 Co-op")
        root.configure(bg=BG)
        root.minsize(460, 540)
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
        self._bg_photo = None
        self._hdr_photo = None
        try:
            from PIL import Image
            _bg_path = os.path.join(HERE, "bg.png")
            if os.path.exists(_bg_path):
                self._bg_tile = Image.open(_bg_path).convert("RGB")
        except Exception:
            pass
        self._setup_style()
        self._build()
        self._sync_role()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.after(200, self.tick)
        if GITHUB_REPO and self.settings.get("check_updates", True):
            threading.Thread(target=self._check_update, daemon=True).start()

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
    def _make_tiled_photo(self, w, h):
        from PIL import Image, ImageTk
        tw, th = self._bg_tile.size
        out = Image.new("RGB", (w, h))
        for y in range(0, h, th):
            for x in range(0, w, tw):
                out.paste(self._bg_tile, (x, y))
        return ImageTk.PhotoImage(out)

    def _on_bg_resize(self, event):
        if event.widget is not self.root or not self._bg_tile:
            return
        w, h = event.width, event.height
        if w < 2 or h < 2:
            return
        self._bg_photo = self._make_tiled_photo(w, h)
        self._bg_canvas.delete("all")
        self._bg_canvas.create_image(0, 0, image=self._bg_photo, anchor="nw")

    def _on_hdr_resize(self, event):
        if not self._bg_tile:
            return
        w, h = event.width, event.height
        if w < 2 or h < 2:
            return
        self._hdr_photo = self._make_tiled_photo(w, h)
        self._hdr.delete("hdr_bg")
        self._hdr.create_image(0, 0, image=self._hdr_photo, anchor="nw", tags="hdr_bg")
        self._hdr.tag_lower("hdr_bg")

    # --- window -----------------------------------------------------------------------------------------
    def _build(self):
        # Tiled background canvas (placed behind all packed content)
        if self._bg_tile:
            self._bg_canvas = tk.Canvas(self.root, highlightthickness=0, bd=0)
            self._bg_canvas.place(x=0, y=0, relwidth=1, relheight=1)
            self.root.bind("<Configure>", self._on_bg_resize)

        # Header
        hdr = tk.Canvas(self.root, height=72, bg=BG, highlightthickness=0)
        hdr.pack(fill="x")
        if self._bg_tile:
            self._hdr = hdr
            hdr.bind("<Configure>", self._on_hdr_resize)
        hdr.create_line(0, 71, 2000, 71, fill=BORDER)
        hdr.create_text(16, 24, text="\u265b  KH2 Co-op", font=("Segoe UI", 16, "bold"), fill=GOLD, anchor="w")
        hdr.create_text(16, 50, text="Both players: start the game first and load a save.",
                        font=("Segoe UI", 9), fill=FG2, anchor="w")

        # Update banner (hidden until an update is found)
        self._update_banner = tk.Frame(self.root, bg="#141008", highlightthickness=1,
                                       highlightbackground=GOLD)
        self._update_lbl = tk.Label(self._update_banner, text="", bg="#141008", fg=GOLD_HI,
                                    font=("Segoe UI", 9), anchor="w")
        self._update_lbl.pack(side="left", padx=10, pady=5)
        tk.Button(self._update_banner, text="Install", bg=GOLD, fg=BG, font=("Segoe UI", 8, "bold"),
                  relief="flat", bd=0, padx=8, pady=2, activebackground=GOLD_HI,
                  command=self.do_update).pack(side="right", padx=8, pady=4)

        pad = {"padx": 12, "pady": 5}

        playing = ttk.LabelFrame(self.root, text="  I play as  ")
        playing.pack(fill="x", **pad)
        self.play_as = tk.StringVar(value=self.settings["play_as"])
        ttk.Radiobutton(playing, text="Sora  (I see the other player as Roxas)", value="sora",
                        variable=self.play_as).pack(anchor="w", padx=10, pady=(4, 2))
        ttk.Radiobutton(playing, text="Roxas  (Roxas Complete on; I see the other player as Sora)", value="roxas",
                        variable=self.play_as).pack(anchor="w", padx=10, pady=(2, 8))

        role = ttk.LabelFrame(self.root, text="  Connection  ")
        role.pack(fill="x", **pad)
        self.role = tk.StringVar(value=self.settings["role"])
        ttk.Radiobutton(role, text="Host  (my game runs the enemies)", value="host", variable=self.role,
                        command=self._sync_role).pack(anchor="w", padx=10, pady=(4, 2))
        ttk.Radiobutton(role, text="Join a friend", value="join", variable=self.role,
                        command=self._sync_role).pack(anchor="w", padx=10, pady=2)
        row = ttk.Frame(role)
        row.pack(fill="x", padx=10, pady=(2, 8))
        ttk.Label(row, text="Friend's address:").pack(side="left")
        self.address = tk.StringVar(value=self.settings["address"])
        self.address_entry = ttk.Entry(row, textvariable=self.address, width=26)
        self.address_entry.pack(side="left", padx=8, fill="x", expand=True)

        opts = ttk.LabelFrame(self.root, text="  Options  ")
        opts.pack(fill="x", **pad)
        self.share = tk.BooleanVar(value=self.settings["share"])
        self.adopt = tk.BooleanVar(value=self.settings["adopt"])
        self.enemy_sync = tk.BooleanVar(value=self.settings["enemy_sync"])
        self.together = tk.BooleanVar(value=self.settings["travel_together"])
        self.hud = tk.BooleanVar(value=self.settings["hud"])
        self.check_updates = tk.BooleanVar(value=self.settings.get("check_updates", True))
        ttk.Checkbutton(opts, text="Share progress (story, chests, munny, items)", variable=self.share,
                        command=self._sync_role).pack(anchor="w", padx=10, pady=(4, 2))
        self.adopt_box = ttk.Checkbutton(opts, text="Start from the host's progress (replaces mine in memory)",
                                         variable=self.adopt)
        self.adopt_box.pack(anchor="w", padx=28, pady=2)
        ttk.Checkbutton(opts, text="Share enemies (the host's enemies drive the other player's)",
                        variable=self.enemy_sync).pack(anchor="w", padx=10, pady=2)
        ttk.Checkbutton(opts, text="Always travel together (instead of F6 to meet up)",
                        variable=self.together).pack(anchor="w", padx=10, pady=2)
        ttk.Checkbutton(opts, text="Show the other player's HP gauge on my HUD",
                        variable=self.hud).pack(anchor="w", padx=10, pady=2)
        ttk.Checkbutton(opts, text="Check for updates on startup",
                        variable=self.check_updates).pack(anchor="w", padx=10, pady=(2, 8))

        # The lobby: see each other, pick the run, Ready, and start together after a countdown (lobby.py)
        lob = ttk.LabelFrame(self.root, text="  Lobby â€” start together  ")
        lob.pack(fill="x", **pad)
        row = ttk.Frame(lob)
        row.pack(fill="x", padx=10, pady=(6, 2))
        ttk.Label(row, text="My name:").pack(side="left")
        self.name = tk.StringVar(value=self.settings["name"])
        ttk.Entry(row, textvariable=self.name, width=16).pack(side="left", padx=8)
        self.run = tk.StringVar(value=self.settings["run"])
        ttk.Radiobutton(row, text="New game", value="new", variable=self.run,
                        command=self._lobby_changed).pack(side="left", padx=(8, 2))
        ttk.Radiobutton(row, text="Our saves", value="continue", variable=self.run,
                        command=self._lobby_changed).pack(side="left", padx=2)
        self.lobby_me = tk.StringVar(value="")
        self.lobby_peer = tk.StringVar(value="")
        self.lobby_note = tk.StringVar(value="Open the lobby on both PCs (the host first).")
        ttk.Label(lob, textvariable=self.lobby_me, style="Muted.TLabel").pack(anchor="w", padx=10)
        ttk.Label(lob, textvariable=self.lobby_peer, style="Muted.TLabel").pack(anchor="w", padx=10)
        self.lobby_note_label = tk.Label(lob, textvariable=self.lobby_note, font=("Segoe UI", 9, "bold"),
                                         anchor="w", bg=BG, fg=S_INFO)
        self.lobby_note_label.pack(fill="x", padx=10, pady=2)
        lrow = ttk.Frame(lob)
        lrow.pack(fill="x", padx=10, pady=(2, 8))
        self.lobby_btn = ttk.Button(lrow, text="Open lobby", command=self.open_lobby)
        self.lobby_btn.pack(side="left")
        self.ready_btn = ttk.Button(lrow, text="Ready", command=self.toggle_ready, state="disabled",
                                    style="Gold.TButton")
        self.ready_btn.pack(side="left", padx=8)
        self.leave_btn = ttk.Button(lrow, text="Leave", command=self.leave_lobby, state="disabled")
        self.leave_btn.pack(side="left")

        buttons = ttk.Frame(self.root)
        buttons.pack(fill="x", padx=12, pady=(6, 2))
        self.start_btn = ttk.Button(buttons, text="\u25b6  Start", command=self.start, style="Gold.TButton")
        self.start_btn.pack(side="left")
        self.stop_btn = ttk.Button(buttons, text="\u25a0  Stop", command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=8)
        self.echo_btn = ttk.Button(buttons, text="Solo echo test", command=self.echo_test)
        self.echo_btn.pack(side="left")
        ttk.Button(buttons, text="Remove leftover patches", command=self.unpatch).pack(side="right")

        tools = ttk.Frame(self.root)
        tools.pack(fill="x", padx=12, pady=(0, 6))
        ttk.Button(tools, text="Open Mods Manager", command=self.open_mods_manager).pack(side="left")
        ttk.Button(tools, text="Game folder...", command=self.pick_game).pack(side="left", padx=8)

        sep = tk.Frame(self.root, height=1, bg=BORDER)
        sep.pack(fill="x")
        status = ttk.Frame(self.root)
        status.pack(fill="x", padx=12, pady=4)
        ttk.Label(status, text="STATUS", style="Muted.TLabel",
                  font=("Segoe UI", 7, "bold")).pack(side="left")
        self.status = tk.StringVar(value="Not running")
        self.status_label = tk.Label(status, textvariable=self.status, font=("Segoe UI", 9, "bold"),
                                     anchor="w", bg=BG, fg=FG2)
        self.status_label.pack(side="left", padx=8, fill="x", expand=True)

        logf = ttk.Frame(self.root)
        logf.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        self.log = tk.Text(logf, height=7, wrap="word", font=("Consolas", 8), state="disabled",
                           bg=LOG_BG, fg=LOG_FG, insertbackground=FG, relief="flat",
                           selectbackground=GOLD, selectforeground=BG, padx=6, pady=4,
                           highlightthickness=1, highlightbackground=BORDER)
        scroll = ttk.Scrollbar(logf, command=self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.log.pack(side="left", fill="both", expand=True)

    def _sync_role(self):
        joining = self.role.get() == "join"
        self.address_entry.configure(state="normal" if joining else "disabled")
        self.adopt_box.configure(state="normal" if joining and self.share.get() else "disabled")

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
    def _check_update(self):
        try:
            import urllib.request
            url = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
            req = urllib.request.Request(url, headers={"User-Agent": "kh2coop-launcher"})
            with urllib.request.urlopen(req, timeout=10) as r:
                data = json.loads(r.read())
            tag = data.get("tag_name", "")
            try:
                local = open(os.path.join(HERE, "version.txt"), encoding="utf-8").read().strip()
            except OSError:
                local = ""
            if tag and tag != local:
                asset = next((a for a in data.get("assets", []) if a["name"].endswith(".zip")), None)
                dl_url = asset["browser_download_url"] if asset else None
                self._update_info = (tag, dl_url)
                self.root.after(0, self._show_update_banner)
        except Exception:
            pass

    def _show_update_banner(self):
        tag, dl_url = getattr(self, "_update_info", (None, None))
        if not tag:
            return
        self._update_lbl.configure(text=f"  \u2726 Update available: {tag}  \u2014  click Install to download")
        self._update_banner.pack(fill="x", padx=0, pady=0)
        # Move banner to just below the header (it was created but not packed)
        self._update_banner.lift()

    def do_update(self):
        tag, dl_url = getattr(self, "_update_info", (None, None))
        if not tag:
            return
        if not dl_url:
            self.write(f"Update {tag}: no .zip asset found in the GitHub release")
            return
        self._update_lbl.configure(text=f"  Downloading {tag}...")
        self.root.update_idletasks()
        threading.Thread(target=self._download_update, args=(tag, dl_url), daemon=True).start()

    def _download_update(self, tag, url):
        import tempfile, zipfile, urllib.request
        try:
            tmp = tempfile.mktemp(suffix=".zip")
            self.root.after(0, lambda: self._update_lbl.configure(text=f"  Downloading {tag}..."))
            urllib.request.urlretrieve(url, tmp)
            self.root.after(0, lambda: self._update_lbl.configure(text=f"  Installing {tag}..."))
            norm_here = os.path.normpath(HERE)
            with zipfile.ZipFile(tmp, "r") as z:
                members = z.namelist()
                # Strip a single top-level folder prefix if all files share one (common release layout)
                prefix = ""
                tops = {m.split("/")[0] for m in members if "/" in m}
                if len(tops) == 1 and all(m.startswith(next(iter(tops)) + "/") for m in members if m != next(iter(tops)) + "/"):
                    prefix = next(iter(tops)) + "/"
                for member in members:
                    rel = member[len(prefix):] if prefix and member.startswith(prefix) else member
                    if not rel:
                        continue
                    dest = os.path.normpath(os.path.join(HERE, rel))
                    if not dest.startswith(norm_here):
                        continue  # path traversal guard
                    if member.endswith("/"):
                        os.makedirs(dest, exist_ok=True)
                    else:
                        os.makedirs(os.path.dirname(dest), exist_ok=True)
                        with z.open(member) as src, open(dest, "wb") as dst:
                            shutil.copyfileobj(src, dst)
            os.remove(tmp)
            open(os.path.join(HERE, "version.txt"), "w", encoding="utf-8").write(tag)
            self.root.after(0, lambda: self._update_lbl.configure(
                text=f"  \u2713 Updated to {tag} \u2014 restart the launcher to use the new version"))
        except Exception as e:
            self.root.after(0, lambda: self._update_lbl.configure(text=f"  Update failed: {e}"))

    # --- the lobby ----------------------------------------------------------------------------------------
    def _me(self):
        return {"name": self.name.get().strip()[:20] or "Player", "play_as": self.play_as.get(),
                "run": self.run.get()}

    def open_lobby(self):
        if getattr(self, "lobby", None) or self.proc:
            return
        if self.role.get() == "join" and not re.match(r"^[\w.\-:]+$", self.address.get().strip()):
            self.set_lobby_note("Type your friend's address first (for example 192.168.1.20)", S_ERR)
            return
        sys.path.insert(0, HERE)
        from lobby import Lobby
        self.save_settings()
        self.lobby = Lobby(self.role.get(), self.address.get().strip(), self._me())
        if self.lobby.error:
            self.set_lobby_note(self.lobby.error, S_ERR)
            self.lobby = None
            return
        self.go_at = None
        self.lobby_btn.configure(state="disabled")
        self.ready_btn.configure(state="normal", text="Ready")
        self.leave_btn.configure(state="normal")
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
        self.ready_btn.configure(text="Not ready" if ready else "Ready")

    def leave_lobby(self):
        if getattr(self, "lobby", None):
            self.lobby.close()
        self.lobby, self.go_at = None, None
        self.lobby_btn.configure(state="normal")
        self.ready_btn.configure(state="disabled", text="Ready")
        self.leave_btn.configure(state="disabled")
        self.lobby_me.set("")
        self.lobby_peer.set("")
        self.set_lobby_note("Left the lobby.")

    def set_lobby_note(self, text, color=S_INFO):
        self.lobby_note.set(text)
        self.lobby_note_label.configure(fg=color)

    def _lobby_tick(self):
        """Show both players, and start once the countdown has run out (the host's lobby lets the port go a moment
        later, so the joiner hears the end too)."""
        lobby = getattr(self, "lobby", None)
        if not lobby:
            return
        lobby.set(**self._me())   # (name, character, run: changed in the window)
        who = {"sora": "Sora", "roxas": "Roxas"}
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
            if peer.get("play_as") == me["play_as"]:
                problems.append("you both picked the same character: one plays Sora, the other Roxas")
            if peer.get("version") != me["version"]:
                problems.append("your co-op files differ: both use the same kh2coop package")
            if peer.get("run") != me["run"]:
                problems.append("pick the same: New game or Our saves")
            if problems and not self.go_at:
                self.set_lobby_note("Fix first: " + "; ".join(problems), S_ERR)
            elif lobby.remaining is not None and not lobby.go:
                self.set_lobby_note(f"Starting in {int(lobby.remaining) + 1}...", S_OK)
            elif not lobby.go:
                self.set_lobby_note("Both here: press Ready when you are." if not (me["ready"] and peer.get("ready"))
                                    else "Both ready!", S_INFO)
        if lobby.go and not self.go_at:
            self.go_at = time.time()
            what = "choose NEW GAME" if me["run"] == "new" else "load your save"
            self.set_lobby_note(f"Go! Both of you: {what} now.", S_OK)
            self.write(f"Lobby: starting together ({what}); co-op starts by itself once you're in the game")
        if self.go_at and time.time() - self.go_at > GO_GRACE:
            lobby.close()
            self.lobby = None
            self.lobby_btn.configure(state="normal")
            self.ready_btn.configure(state="disabled", text="Ready")
            self.leave_btn.configure(state="disabled")
            self.start()   # (the game started if it isn't running; co-op once the save is loaded)

    # --- running main.py ----------------------------------------------------------------------------------
    def command(self):
        cmd = [python_exe(), "-u", os.path.join(HERE, "main.py"), self.role.get()]
        if self.role.get() == "join":
            cmd.append(self.address.get().strip())
        cmd.append("--v2")
        cmd += ["--play-as", self.play_as.get()]
        if not self.share.get():
            cmd.append("--no-share")
        elif self.role.get() == "join":
            cmd += ["--adopt", "yes" if self.adopt.get() else "no"]
        cmd += ["--enemy-sync", "auto" if self.enemy_sync.get() else "off"]
        if self.together.get():
            cmd += ["--travel", "together"]
        return cmd

    def start(self):
        """Check the setup, start the game if it isn't running, and start co-op once a save is loaded."""
        if self.proc or self.waiting_since:
            return
        if self.role.get() == "join" and not re.match(r"^[\w.\-:]+$", self.address.get().strip()):
            self.set_status("Type your friend's address first (for example 192.168.1.20)", S_ERR)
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
        if not game_running():
            try:
                subprocess.Popen([os.path.join(game_dir, GAME_EXE)], cwd=game_dir)
            except OSError as e:
                self.set_status(f"Couldn't start the game: {e}", S_ERR)
                return
            self.write("Starting KH2 (with the mods from your last Mods Manager build)")
        self.waiting_since = time.time()
        self.start_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self.set_status("Waiting for you to load a save in the game...", S_WARN)

    def open_mods_manager(self):
        openkh = self.openkh
        if not openkh:
            game_dir = find_game_dir(self.settings.get("game_dir", ""))
            openkh = check_setup(game_dir, self.play_as.get())[2] if game_dir else None
        exe = os.path.join(openkh or "", "OpenKh.Tools.ModsManager.exe")
        running = subprocess.run(["tasklist", "/FI", "IMAGENAME eq OpenKh.Tools.ModsManager.exe"],
                                 capture_output=True, text=True, creationflags=NO_WINDOW).stdout
        if "openkh.tools.modsmanager.exe" in running.lower():
            self.set_status("The Mods Manager is already open")
        elif openkh and os.path.exists(exe):
            subprocess.Popen([exe], cwd=openkh)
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
        try:
            os.remove(STOP_FLAG)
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
        self.set_status("Echo test running â€” load a save and walk through a door", S_WARN)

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
        self.set_status("Stopping (removing the in-game patches)...")
        open(STOP_FLAG, "w").close()
        self.stop_btn.configure(state="disabled")
        self.stopping_since = time.time()

    def unpatch(self):
        if self.proc:
            self.set_status("Stop first, then remove leftover patches", S_ERR)
            return
        out = subprocess.run([python_exe(), os.path.join(HERE, "unpatch.py")], cwd=HERE, capture_output=True,
                             text=True, creationflags=NO_WINDOW)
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
            if in_game():
                self.write("Save loaded: starting co-op")
                self.launch_main()
            elif not game_running() and time.time() - self.waiting_since > 60:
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
            os.remove(STOP_FLAG)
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
        self.settings.update(role=self.role.get(), play_as=self.play_as.get(), address=self.address.get().strip(),
                             share=self.share.get(),
                             adopt=self.adopt.get(), enemy_sync=self.enemy_sync.get(),
                             travel_together=self.together.get(), hud=self.hud.get(),
                             name=self.name.get().strip(), run=self.run.get(),
                             check_updates=self.check_updates.get())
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
    Launcher(root)
    root.mainloop()



