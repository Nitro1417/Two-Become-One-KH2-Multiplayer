"""Copy logs: the newest co-op logs in one zip on the Desktop, put on the clipboard as a file (paste it into Discord).

What goes in: the in-game DLL's newest logs (openkh/mod/kh2/dll/kh2coop_<pid>.log), the launcher's own lines, and the
two co-op settings files of the game folder. Nothing else of the PC.
"""
import glob
import os
import re
import subprocess
import time
import zipfile

import installer

NEWEST_DLL_LOGS = 3


def make(game_dir, launcher_lines):
    """Returns the zip's path. Raises OSError if it can't be written."""
    desktop = os.path.join(os.path.expanduser("~"), "Desktop")
    if not os.path.isdir(desktop):
        desktop = os.path.expanduser("~")
    path = os.path.join(desktop, time.strftime("TwoBecomeOne-logs-%Y%m%d-%H%M%S.zip"))
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("launcher.txt", "\n".join(launcher_lines) + "\n")
        if game_dir:
            logs = glob.glob(os.path.join(installer.openkh_folder(game_dir), "mod", "kh2", "dll", "kh2coop_*.log"))
            for log in sorted(logs, key=os.path.getmtime, reverse=True)[:NEWEST_DLL_LOGS]:
                with open(log, encoding="utf-8", errors="replace") as f:   # (Steam IDs: not ours to post)
                    z.writestr(os.path.basename(log), re.sub(r"7656119\d{10}", "<steam id>", f.read()))
            for ini in ("kh2coop.ini", "kh2coop_player.ini"):
                if os.path.exists(os.path.join(game_dir, ini)):
                    z.write(os.path.join(game_dir, ini), ini)
    return path


def to_clipboard(path):
    """The file itself on the clipboard (Ctrl+V pastes it as an attachment), and shown in Explorer."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    quoted = "'" + path.replace("'", "''") + "'"
    subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", f"Set-Clipboard -LiteralPath {quoted}"],
                   creationflags=flags, timeout=15)
    subprocess.Popen(["explorer", "/select,", path])
