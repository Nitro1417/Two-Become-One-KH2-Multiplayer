"""Builds the player download: build/TwoBecomeOne-<version>.zip. Unzip anywhere, open "Two Become One.exe", press INSTALL.

    python tools/make_release.py [version]

What goes in:
  - the repo's files (git ls-files, plus untracked files that aren't ignored), minus the developer-only folders below
  - the built pieces git doesn't keep: dll/out/kh2coop.dll, dll/out/make_labels/, tools/okhbuild/
  - python/: a private copy of this PC's Python (3.12, with tkinter) and pywebview + Pillow in its
    site-packages, so the player installs no Python. "Two Become One.exe" uses python\\pythonw.exe first.
No game files: the launcher's INSTALL makes everything that holds something of the game on the player's own PC.
"""
import os
import shutil
import subprocess
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD = os.path.join(ROOT, "build")
SKIP_DIRS = ("tools/ghidra/", "tools/ida/", "tools/re/", "build/", "dll/build/", "dll/out/")   # developer-only
# The source is on GitHub (the release's tag), and Defender guessed "Wacatac.H!ml" at the v1.0.1 zip that held it.
SKIP_DIRS += ("dll/src/", "dll/tests/", "tools/make_labels/", "tools/okhbuild_src/", "tools/tbo_exe_src/")
BUILT = ("dll/out/kh2coop.dll", "dll/out/make_labels", "tools/okhbuild")
PY_SKIP = {"Lib/site-packages", "Lib/test", "Lib/idlelib", "Lib/ensurepip", "Lib/venv", "Lib/pydoc_data",
           "Lib/lib2to3", "Lib/tkinter/test", "Doc", "include", "libs",
           "Scripts", "Tools", "tcl/tix8.4.3"}
PACKAGES = ["pywebview", "pillow"]
# Not needed by the player (left out to keep the zip small enough to send): Pillow's AVIF codec, the test modules.
# Pillow's fonts (only the old Tk launcher's title used them, with a fallback) and WebP; sqlite; Tk's demos and the
# time zone tables (Tcl's clock). Discord's upload limit is 20 MB.
# pip's little .exe starters (site-packages/bin) are never run, and antivirus programs distrust them.
DROP = ("site-packages/bin/", "PIL/_avif.", "PIL/_imagingft.", "PIL/_webp.", "/tests/", "/__pycache__/", "DLLs/_test", "NEWS.txt",
        "DLLs/sqlite3.dll", "DLLs/_sqlite3.", "Lib/sqlite3/", "Lib/turtledemo/", "Lib/turtle.py",
        "tcl/tk8.6/demos/", "tcl/tk8.6/images/", "tcl/tcl8.6/tzdata/")
UNUSED = ("banner.png", "crown_silver.png")  # no longer shown anywhere


def git_files():
    out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout.splitlines()
    return [f for f in out if not f.startswith(SKIP_DIRS) and os.path.isfile(os.path.join(ROOT, f))]


def copy_python(dest):
    base = sys.base_prefix
    for top, dirs, files in os.walk(base):
        rel = os.path.relpath(top, base).replace("\\", "/")
        rel = "" if rel == "." else rel
        dirs[:] = [d for d in dirs if f"{rel}/{d}".lstrip("/") not in PY_SKIP and d != "__pycache__"]
        for f in files:
            if f.endswith((".pdb", ".lib")):
                continue
            os.makedirs(os.path.join(dest, rel), exist_ok=True)
            shutil.copy2(os.path.join(top, f), os.path.join(dest, rel, f))
    site = os.path.join(dest, "Lib", "site-packages")
    os.makedirs(site, exist_ok=True)
    subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--no-warn-script-location", "--target", site,
                    *PACKAGES], check=True)


def main():
    version = sys.argv[1] if len(sys.argv) > 1 else "test"
    for need in BUILT:
        if not os.path.exists(os.path.join(ROOT, need)):
            sys.exit(f"missing {need}: build it first (dll\\build.ps1, tools/make_labels, tools/okhbuild_src)")
    stage = os.path.join(BUILD, "TwoBecomeOne")
    shutil.rmtree(stage, ignore_errors=True)
    files = git_files()
    for need in BUILT:
        path = os.path.join(ROOT, need)
        files += ([need] if os.path.isfile(path) else
                  [os.path.relpath(os.path.join(t, f), ROOT).replace("\\", "/") for t, _, fs in os.walk(path) for f in fs])
    for f in sorted(set(files)):
        if f.endswith(".pdb"):
            continue
        os.makedirs(os.path.dirname(os.path.join(stage, f)) or stage, exist_ok=True)
        shutil.copy2(os.path.join(ROOT, f), os.path.join(stage, f))
    print(f"{len(set(files))} mod files")
    copy_python(os.path.join(stage, "python"))
    print("python copied, packages installed")
    if version != "test":   # the launcher compares it with the newest release's tag
        open(os.path.join(stage, "version.txt"), "w", encoding="utf-8").write(version)
    out = os.path.join(BUILD, f"TwoBecomeOne-{version}.zip")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for top, _, fs in os.walk(stage):
            for f in fs:
                full = os.path.join(top, f)
                rel = os.path.relpath(full, stage).replace("\\", "/")
                if (rel.startswith("python/") and any(d in "/" + rel for d in DROP)) or rel in UNUSED:
                    continue
                z.write(full, "TwoBecomeOne/" + rel)
    print(f"{out}  {os.path.getsize(out) / 1e6:.0f} MB")


if __name__ == "__main__":
    main()
