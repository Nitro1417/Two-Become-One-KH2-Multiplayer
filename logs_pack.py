"""Copy logs: the newest co-op logs in one zip on the Desktop, put on the clipboard as a file (paste it into Discord).

What goes in: the in-game DLL's newest logs (openkh/mod/kh2/dll/kh2coop_<pid>.log, and KH1's), the launcher's own lines, the
two co-op settings files of the game folder, and what Windows noted about the game's errors in the last day. Nothing else of the PC.
"""
import glob
import os
import re
import subprocess
import time
import zipfile

import installer

NEWEST_DLL_LOGS = 3


# Windows' own notes of the game's errors: some never reach our log (a .NET error, a program Windows itself stopped).
WINDOWS_ERRORS = """Get-WinEvent -FilterHashtable @{LogName='Application'; StartTime=(Get-Date).AddDays(-1)} -EA 0 |
Where-Object { $_.ProviderName -in '.NET Runtime','Application Error','Application Hang' -and
$_.Message -match 'KINGDOM HEARTS' } | Select-Object -First 5 |
ForEach-Object { "$($_.TimeCreated) $($_.ProviderName)"; $_.Message; '' }"""


def windows_errors():
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", WINDOWS_ERRORS], capture_output=True, text=True,
                             errors="replace", timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.SubprocessError) as e:
        return f"couldn't read them: {e}\n"
    return re.sub(r"(?i)(\\Users\\)[^\\\r\n]+", r"\1<user>", out).strip() + "\n" if out.strip() else "none in the last day\n"


def make(game_dir, launcher_lines):
    """Returns the zip's path. Raises OSError if it can't be written."""
    desktop = os.path.join(os.path.expanduser("~"), "Desktop")
    if not os.path.isdir(desktop):
        desktop = os.path.expanduser("~")
    path = os.path.join(desktop, time.strftime("TwoBecomeOne-logs-%Y%m%d-%H%M%S.zip"))
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("launcher.txt", "\n".join(launcher_lines) + "\n")
        z.writestr("windows_errors.txt", windows_errors())
        if game_dir:
            mod = os.path.join(installer.openkh_folder(game_dir) or "", "mod")
            newest = []
            for game in ("kh2", "kh1"):
                logs = glob.glob(os.path.join(mod, game, "dll", f"{game}coop_*.log"))
                newest += sorted(logs, key=os.path.getmtime, reverse=True)[:NEWEST_DLL_LOGS]
            for log in newest:
                with open(log, encoding="utf-8", errors="replace") as f:   # (Steam IDs: not ours to post)
                    z.writestr(os.path.basename(log), re.sub(r"7656119\d{10}", "<steam id>", f.read()))
            for ini in ("kh2coop.ini", "kh2coop_player.ini", "kh1coop.ini"):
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
