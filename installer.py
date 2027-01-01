"""One-click install: everything a new player needs besides KH2 itself, done by the launcher's INSTALL button.

Steps, each skipped when it's already in place (players with their own OpenKH keep it and their mods):
  dotnet    the .NET 8 Desktop runtime (OpenKH, okhbuild and the label tool run on it): Microsoft's installer, one UAC prompt
  openkh    OpenKH (the Mods Manager and Panacea): the official release from github.com/OpenKH/OpenKh, into <here>\\openkh
  panacea   what the Mods Manager's wizard copies into the game folder: OpenKH.Panacea.dll as DBGHELP.dll, its audio
            libraries in dependencies\\, and panacea_settings.txt pointing at OpenKH's mod output
  setup     the wizard's saved settings (PC edition, game folder, data folder, KH2 only), through okhbuild --setup
  extract   the wizard's 'Extract game data' for KH2 (OpenKH's own extractor, through okhbuild --extract): slow, once
  roxas     the Roxas model mod (GeminiHero/Roxas-Complete-OpenKH) from GitHub, into OpenKH's mods folder
KH1 (game="kh1") needs only openkh and panacea: its DLL works on the game as it is.
The DLL mod, the title labels and the Build come after, from the launcher's DLL mode as before (dll_mode.install).
"""
import glob
import json
import os
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
OKHBUILD = os.path.join(HERE, "tools", "okhbuild", "okhbuild.exe")
OPENKH_HOME = os.path.join(HERE, "openkh")          # where a new OpenKH goes
OPENKH_RELEASE = "https://api.github.com/repos/OpenKH/OpenKh/releases/latest"
ROXAS_MOD = "GeminiHero/Roxas-Complete-OpenKH"
ROXAS_ZIP = f"https://github.com/{ROXAS_MOD}/archive/refs/heads/main.zip"
DOTNET_URL = "https://aka.ms/dotnet/8.0/windowsdesktop-runtime-win-x64.exe"
PANACEA_DEPS = ("avcodec-vgmstream-59.dll", "avformat-vgmstream-59.dll", "avutil-vgmstream-57.dll", "bass.dll",
                "bass_vgmstream.dll", "libatrac9.dll", "libcelt-0061.dll", "libcelt-0110.dll", "libg719_decode.dll",
                "libmpg123-0.dll", "libspeex-1.dll", "libvorbis.dll", "swresample-vgmstream-4.dll")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
UA = {"User-Agent": "TwoBecomeOne-launcher"}


# --- what's there ---------------------------------------------------------------------------------------------------
def has_dotnet():
    roots = [os.path.join(os.environ.get(v, ""), "dotnet", "shared", "Microsoft.WindowsDesktop.App")
             for v in ("ProgramFiles", "ProgramW6432")]
    return any(glob.glob(os.path.join(r, "8.*")) or glob.glob(os.path.join(r, "9.*")) or glob.glob(os.path.join(r, "1?.*"))
               for r in roots if r)


def openkh_folder(game_dir):
    """The OpenKH this game uses (Panacea's mod_path), else one we installed, else None."""
    try:
        for line in open(os.path.join(game_dir, "panacea_settings.txt"), encoding="utf-8", errors="replace"):
            if line.startswith("mod_path="):
                folder = os.path.dirname(line.split("=", 1)[1].strip().rstrip("\\/"))
                if os.path.exists(os.path.join(folder, "Apps", "OpenKh.Tools.ModsManager.dll")):
                    return folder
    except OSError:
        pass
    if os.path.exists(os.path.join(OPENKH_HOME, "Apps", "OpenKh.Tools.ModsManager.dll")):
        return OPENKH_HOME
    return None


def _yml(openkh, key):
    try:
        for line in open(os.path.join(openkh, "mods-manager.yml"), encoding="utf-8"):
            if line.startswith(key + ":"):
                return line.split(":", 1)[1].strip().strip("'\"")
    except OSError:
        pass
    return ""


def data_folder(openkh):
    own = _yml(openkh, "extractedGameDataPath")
    return os.path.normpath(os.path.join(openkh, own)) if own else os.path.join(openkh, "data")


def panacea_ok(game_dir, openkh):
    if not os.path.exists(os.path.join(game_dir, "panacea_settings.txt")):
        return False
    if not any(os.path.exists(os.path.join(game_dir, n)) for n in ("DBGHELP.dll", "version.dll")):
        return False
    return openkh_folder(game_dir) == openkh


def missing(game_dir, game="kh2"):
    """The steps still to do, in order."""
    if game == "kh1":
        openkh = openkh_folder(game_dir)
        return ["openkh", "panacea"] if not openkh else [] if panacea_ok(game_dir, openkh) else ["panacea"]
    todo = []
    if not has_dotnet():
        todo.append("dotnet")
    openkh = openkh_folder(game_dir)
    if not openkh:
        return todo + ["openkh", "panacea", "setup", "extract", "roxas"]
    if not panacea_ok(game_dir, openkh):
        todo.append("panacea")
    if _yml(openkh, "gameEdition") != "2" or not _yml(openkh, "pcReleaseLocation"):
        todo.append("setup")
    if not os.path.exists(os.path.join(data_folder(openkh), "kh2", "00objentry.bin")):
        todo.append("extract")
    if not os.path.exists(os.path.join(openkh, "mods", "kh2", *ROXAS_MOD.split("/"), "mod.yml")):
        todo.append("roxas")
    return todo


# --- doing it -------------------------------------------------------------------------------------------------------
STEP_TEXT = {"dotnet": "Installing .NET 8 (Windows asks to allow it)", "openkh": "Downloading OpenKH",
             "panacea": "Installing Panacea into the game", "setup": "Setting up the Mods Manager",
             "extract": "Extracting the game files (10-20 min, once)", "roxas": "Downloading the Roxas model mod"}


def _download(url, path, progress):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=60) as r, open(path, "wb") as out:
        total, done = int(r.headers.get("Content-Length") or 0), 0
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            out.write(chunk)
            done += len(chunk)
            if total:
                progress(done / total)


def _unzip_into(zip_path, dest, strip_top):
    """Unzip; strip_top drops the archive's single top folder (GitHub's repo-branch/). Refuses paths that leave dest."""
    dest = os.path.abspath(dest)
    with zipfile.ZipFile(zip_path) as z:
        names = z.namelist()
        top = names[0].split("/")[0] + "/" if strip_top and names else ""
        for name in names:
            rel = name[len(top):] if top and name.startswith(top) else name
            if not rel or rel.endswith("/"):
                continue
            target = os.path.abspath(os.path.join(dest, rel))
            if not target.startswith(dest + os.sep):
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with z.open(name) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)


def _okhbuild(openkh, *args, progress=None):
    p = subprocess.Popen([OKHBUILD, os.path.join(openkh, "Apps"), *args], stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True, creationflags=NO_WINDOW)
    tail = []
    for line in p.stdout:
        line = line.strip()
        if line.startswith("progress ") and progress:
            try:
                progress(float(line.split()[1]))
            except ValueError:
                pass
        elif line:
            tail = (tail + [line])[-5:]
    if p.wait() != 0:
        raise RuntimeError("; ".join(tail) or f"okhbuild {' '.join(args)} failed")


def do_dotnet(game_dir, progress):
    tmp = os.path.join(tempfile.gettempdir(), "tbo_windowsdesktop-runtime-8.exe")
    _download(DOTNET_URL, tmp, lambda f: progress(f * 0.5))
    # /install /passive: Microsoft's own progress window; Windows asks the player to allow it (admin)
    r = subprocess.run(["powershell", "-NoProfile", "-Command",
                        f"(Start-Process -FilePath '{tmp}' -ArgumentList '/install','/passive','/norestart' "
                        f"-Verb RunAs -Wait -PassThru).ExitCode"], capture_output=True, text=True, creationflags=NO_WINDOW)
    if not has_dotnet():
        raise RuntimeError(".NET 8 wasn't installed (was the Windows prompt declined?)")


def do_openkh(game_dir, progress):
    req = urllib.request.Request(OPENKH_RELEASE, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        release = json.load(r)
    asset = next(a for a in release["assets"] if a["name"].lower() == "openkh.zip")
    tmp = os.path.join(tempfile.gettempdir(), "tbo_openkh.zip")
    _download(asset["browser_download_url"], tmp, lambda f: progress(f * 0.8))
    os.makedirs(OPENKH_HOME, exist_ok=True)
    with zipfile.ZipFile(tmp) as z:   # the release zip holds an openkh\ folder (or the files directly)
        strip = all(n.lower().startswith("openkh/") for n in z.namelist())
    _unzip_into(tmp, OPENKH_HOME, strip)
    os.remove(tmp)
    if not os.path.exists(os.path.join(OPENKH_HOME, "Apps", "OpenKh.Tools.ModsManager.dll")):
        raise RuntimeError("the OpenKH download didn't have the Mods Manager in it")


def do_panacea(game_dir, progress):
    openkh = openkh_folder(game_dir) or OPENKH_HOME
    apps = os.path.join(openkh, "Apps")
    shutil.copy2(os.path.join(apps, "OpenKH.Panacea.dll"), os.path.join(game_dir, "DBGHELP.dll"))
    try:
        os.remove(os.path.join(game_dir, "version.dll"))   # (the wizard's other name for it: only one may load)
    except OSError:
        pass
    deps = os.path.join(game_dir, "dependencies")
    os.makedirs(deps, exist_ok=True)
    for name in PANACEA_DEPS:
        if os.path.exists(os.path.join(apps, name)):
            shutil.copy2(os.path.join(apps, name), os.path.join(deps, name))
    with open(os.path.join(game_dir, "panacea_settings.txt"), "w", encoding="utf-8") as f:
        f.write(f"mod_path={os.path.join(openkh, 'mod')}\nshow_console=False\n")


def do_setup(game_dir, progress):
    openkh = openkh_folder(game_dir)
    data = os.path.join(openkh, "data") if not _yml(openkh, "extractedGameDataPath") else data_folder(openkh)
    store = "Steam" if os.path.exists(os.path.join(game_dir, "steam_api64.dll")) else "EGS"
    _okhbuild(openkh, "--setup", game_dir, data, store)


def do_extract(game_dir, progress):
    _okhbuild(openkh_folder(game_dir), "--extract", progress=progress)


def do_roxas(game_dir, progress):
    openkh = openkh_folder(game_dir)
    dest = os.path.join(openkh, "mods", "kh2", *ROXAS_MOD.split("/"))
    tmp = os.path.join(tempfile.gettempdir(), "tbo_roxas_mod.zip")
    _download(ROXAS_ZIP, tmp, progress)
    os.makedirs(dest, exist_ok=True)
    _unzip_into(tmp, dest, strip_top=True)
    os.remove(tmp)


DO = {"dotnet": do_dotnet, "openkh": do_openkh, "panacea": do_panacea, "setup": do_setup, "extract": do_extract,
      "roxas": do_roxas}


def install(game_dir, report, game="kh2"):
    """Run every missing step. report(text, fraction 0..1 of the whole install). Returns None, or why it stopped."""
    steps = missing(game_dir, game)
    # the extraction is most of the time: weigh it so the bar moves evenly
    weight = {s: (8 if s == "extract" else 2 if s in ("openkh", "dotnet") else 1) for s in steps}
    total, done = sum(weight.values()) or 1, 0
    for step in steps:
        def progress(f, step=step, base=done):
            report(STEP_TEXT[step], (base + weight[step] * max(0.0, min(1.0, f))) / total)
        progress(0)
        try:
            DO[step](game_dir, progress)
        except Exception as e:   # (a network error, a declined prompt, a full disk: say which step)
            return f"{STEP_TEXT[step].split(' (')[0]} failed: {e}"
        done += weight[step]
    report("Installed", 1.0)
    return None
