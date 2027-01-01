"""DLL mode: install our in-game DLL (dll/, TCM-Murray's co-op DLL with our changes) as an OpenKH mod and point it
at dll_bridge.py. Used by the launcher instead of main.py's Python patches (the two must never run together: both hook
the same game code).

install(openkh): mods/kh2/kh2coop/dll-mode (the DLL, its settings, its cutscene moves, its command-list patch) and
    mods-KH2.txt with it at the top and our Python-mode mods (v2-roxas / v2-sora) taken out. True when anything
    changed, so the launcher runs a Build.
write_game_ini(game_dir, role, code): kh2coop.ini next to the game's .exe (it wins over the mod's own): PEER=local
    through the bridge on 127.0.0.1, the join code both sides share, PREPARE=0 (we keep our own Roxas files).
"""
import filecmp
import os
import shutil
import struct

HERE = os.path.dirname(os.path.abspath(__file__))
DLL = os.path.join(HERE, "dll", "out", "kh2coop.dll")
MOD_FILES = os.path.join(HERE, "dll", "openkh_mod")
MAKE_LABELS = os.path.join(HERE, "dll", "out", "make_labels", "MakeLabels.exe")   # tools/make_labels
MOD = "kh2coop/dll-mode"
PYTHON_MODS = ("kh2coop/v2-roxas", "kh2coop/v2-sora", "kh2coop/partner-roxas", "kh2coop/partner-sora")
GAME_INI = "kh2coop.ini"

MOD_YML = """title: "Two Become One (in-game DLL)"
originalAuthor: "Two Become One, from TCM-Murray's KH2 Coop (GPL-3.0)"
description: "In-game co-op DLL. Started by the Two Become One launcher in DLL mode."
assets:
- name: dll/kh2coop.dll
  method: copy
  source:
  - name: kh2coop.dll
- name: dll/kh2coop.ini
  method: copy
  source:
  - name: kh2coop.ini
- name: dll/cutscene_moves.txt
  method: copy
  source:
  - name: cutscene_moves.txt
- name: 03system.bin
  method: binarc
  source:
  - name: cmd
    method: listpatch
    type: List
    source:
    - name: cmd_other_sora.yml
      type: cmd
"""


def _copy(src, dst):
    if os.path.exists(dst) and filecmp.cmp(src, dst, shallow=False):
        return False
    shutil.copy2(src, dst)
    return True


def _data_dir(openkh):
    """The extracted game files (mods-manager.yml's extractedGameDataPath) + kh2."""
    try:
        for line in open(os.path.join(openkh, "mods-manager.yml"), encoding="utf-8"):
            if line.startswith(("extractedGameDataPath:", "gameDataPath:")):
                path = line.split(":", 1)[1].strip().strip("'\"")
                if path:
                    return os.path.join(os.path.normpath(os.path.join(openkh, path)), "kh2")
    except OSError:
        pass
    return os.path.join(openkh, "data", "kh2")


def _other_mods(openkh):
    """The folders of the other enabled mods."""
    try:
        names = open(os.path.join(openkh, "mods-KH2.txt"), encoding="utf-8").read().split()
    except OSError:
        return []
    return [os.path.join(openkh, "mods", "kh2", *n.split("/")) for n in names if n != MOD and n not in PYTHON_MODS]


def _labels(openkh, folder):
    """The title's LOAD (CO-OP) row label (instead of THEATER), drawn once per PC from the player's own textures:
    the highest texture mod in the list that has them, else the game's own. Returns the files made (relative paths);
    none when the tool or the game's files aren't there (the row then still reads THEATER)."""
    listing = os.path.join(folder, "labels.txt")
    if not os.path.exists(listing) and os.path.exists(MAKE_LABELS):
        data = _data_dir(openkh)
        try:
            names = open(os.path.join(openkh, "mods-KH2.txt"), encoding="utf-8").read().split()
        except OSError:
            names = []
        mods = [os.path.join(openkh, "mods", "kh2", *n.split("/")) for n in names if n != MOD]
        import subprocess
        try:
            subprocess.run([MAKE_LABELS, data, folder] + [m for m in mods if os.path.isdir(m)], timeout=300,
                           capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        return [l.strip() for l in open(listing, encoding="utf-8") if l.strip()]
    except OSError:
        return []


def install(openkh):
    if not os.path.exists(DLL):
        raise RuntimeError("dll\\out\\kh2coop.dll isn't built yet: run dll\\build.ps1")
    folder = os.path.join(openkh, "mods", "kh2", *MOD.split("/"))
    os.makedirs(folder, exist_ok=True)
    changed = False
    yml_text = MOD_YML + "".join(f"- name: {rel}\n  method: copy\n  source:\n  - name: {rel}\n"
                                 for rel in _labels(openkh, folder))
    try:   # our Roxas (Roxas Complete's models) as the DLL's twin rows: the other player / the friend shows as Roxas
        import roxas_twins
        twins, _ = roxas_twins.build(openkh, _data_dir(openkh), folder)
        yml_text += twins
    except (OSError, KeyError, ValueError):
        pass   # no Roxas Complete or no extracted table: both players show as Sora
    try:   # Roxas's Kingdom Key: King Mickey's Keyblade, from the player's own game files
        import roxas_blade
        yml_text += roxas_blade.build(_data_dir(openkh), folder)
    except OSError:
        pass   # no such files: Roxas keeps the Kingdom Key
    try:   # the downed player's motions, from the player's own game files
        import rescue_motions
        yml_text += rescue_motions.build(_data_dir(openkh), folder, _other_mods(openkh))
    except (OSError, ValueError, IndexError, StopIteration, struct.error):
        pass   # not the expected files: the downed player keeps the old pose
    yml = os.path.join(folder, "mod.yml")
    if not os.path.exists(yml) or open(yml, encoding="utf-8").read() != yml_text:
        open(yml, "w", encoding="utf-8").write(yml_text)
        changed = True
    changed |= _copy(DLL, os.path.join(folder, "kh2coop.dll"))
    for name in ("cutscene_moves.txt", "cmd_other_sora.yml"):
        changed |= _copy(os.path.join(MOD_FILES, name), os.path.join(folder, name))
    ini = os.path.join(folder, "kh2coop.ini")
    if not os.path.exists(ini):
        open(ini, "w", encoding="utf-8").write("[kh2coop]\nPEER=local\nPREPARE=0\n")
        changed = True
    # The built output Panacea loads from: a new DLL works on the next start even without a Build.
    built = os.path.join(openkh, "mod", "kh2", "dll")
    if os.path.isdir(os.path.dirname(built)):
        os.makedirs(built, exist_ok=True)
        try:
            _copy(DLL, os.path.join(built, "kh2coop.dll"))
        except PermissionError:
            pass   # the game is running with it loaded
    mods_txt = os.path.join(openkh, "mods-KH2.txt")
    try:
        lines = open(mods_txt, encoding="utf-8").read().splitlines()
    except OSError:
        lines = []
    new = [MOD] + [l for l in lines if l.strip() and l.strip() not in PYTHON_MODS and l.strip() != MOD]
    if new != lines:
        open(mods_txt, "w", encoding="utf-8").write("\n".join(new) + "\n")
        changed = True
    return changed


def uninstall(openkh):
    """Back to Python mode: take the DLL mod out of the list (the launcher's own mod fix adds ours back)."""
    mods_txt = os.path.join(openkh, "mods-KH2.txt")
    try:
        lines = open(mods_txt, encoding="utf-8").read().splitlines()
    except OSError:
        return False
    new = [l for l in lines if l.strip() != MOD]
    if new != lines:
        open(mods_txt, "w", encoding="utf-8").write("\n".join(new) + "\n")
        return True
    return False


def steam_version(game_dir):
    """The Steam version of the game (the Epic one has no Steam in it, so no Steam friends)."""
    return bool(game_dir) and os.path.exists(os.path.join(game_dir, "steam_api64.dll"))


def join_code(code):
    """What both games sign with, made of the lobby's code: at least 6 letters."""
    code = "".join(c for c in (code or "") if c.isalnum()) or "twobecomeone"
    return code if len(code) >= 6 else (code * 6)[:6]


def write_game_ini(game_dir, role, code="", local_port=27711, steam=False):
    """kh2coop.ini next to the game's .exe: the settings the DLL reads at its start. True if it changed."""
    if steam:   # the games connect by themselves (steam_link.cpp): the friend picks Join Game on the host in Steam
        return write_ini(game_dir, ["[kh2coop]", "PEER=steam", "PREPARE=0",
                                    "ROLE=" + ("friend" if role == "join" else "host")])
    lines = ["[kh2coop]", "PEER=local", "PREPARE=0", f"JOIN_CODE={join_code(code)}"]
    if role == "join":
        lines.append(f"LOCAL_IP=127.0.0.1:{local_port}")
    return write_ini(game_dir, lines)


def write_ini(game_dir, lines, name=GAME_INI):
    path, text = os.path.join(game_dir, name), "\n".join(lines) + "\n"
    try:
        with open(path, encoding="utf-8") as f:
            if f.read() == text:
                return False
    except OSError:
        pass
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return True


def remove_game_ini(game_dir):
    try:
        os.remove(os.path.join(game_dir, GAME_INI))
    except OSError:
        pass


# --- the DLL's own per-player options (kh2coop_player.ini next to the game exe), set from the launcher's Settings ---
PLAYER_INI = "kh2coop_player.ini"
# launcher setting -> (ini key, default)
PLAYER_OPTIONS = {"dll_twin": ("CUTSCENE_TWIN", True), "dll_auto_limit": ("AUTO_LIMIT", True),
                  "dll_diag": ("DIAG_HUD", False), "dll_achievements": ("ACHIEVEMENTS", False),
                  "dll_dev_logs": ("DEV_LOGS", True)}


def display_name(name):
    """What the game's font can show (notices.cpp leaves the rest out)."""
    keep = "".join(c for c in name.replace("_", " ") if c.isascii() and (c.isalnum() or c in " .-!?'()"))
    return keep.strip()[:20].strip()


def write_player_ini(game_dir, settings):
    """Set our options in kh2coop_player.ini, keeping its comments and every other key (the DLL fills the rest)."""
    path = os.path.join(game_dir, PLAYER_INI)
    want = {key: "1" if settings.get(name, default) else "0" for name, (key, default) in PLAYER_OPTIONS.items()}
    want["PLAYER_NAME"] = display_name(settings.get("name", ""))
    try:
        lines = open(path, encoding="utf-8").read().splitlines()
    except OSError:
        lines = ["[player]"]
    for i, line in enumerate(lines):
        key = line.split("=", 1)[0].strip()
        if "=" in line and not line.lstrip().startswith(";") and key in want:
            lines[i] = f"{key}={want.pop(key)}"
    lines += [f"{k}={v}" for k, v in want.items()]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
