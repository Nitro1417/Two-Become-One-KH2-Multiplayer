"""Self-test of the launcher's KH1 side and of the two games' separate updates: no window, no game, no network. A made-up game folder and OpenKH in a temporary
folder; every process the launcher would start is only noted. Exit 0 = PASS. Needs the kh1 folder: in the KH1 project,
python tools/make_release.py --into <this folder>.

    python tools/test_kh1_launcher.py
"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import types
from importlib.machinery import SourceFileLoader

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
loader = SourceFileLoader("tbo_launcher", os.path.join(ROOT, "launcher.pyw"))
W = importlib.util.module_from_spec(importlib.util.spec_from_loader("tbo_launcher", loader))
loader.exec_module(W)
L = W.L
failures = 0


def check(ok, what):
    global failures
    print(("ok   " if ok else "FAIL ") + what)
    failures += not ok


class Loop:   # runs the launcher's callbacks at once; the ones for later are dropped
    def after(self, ms, fn=None, *args):
        if fn and ms == 0:
            fn(*args)


class Process:
    pid, returncode, stdout = 4242, 0, ()

    def poll(self):
        return None


def updates(tmp, app):
    """Two releases, KH2's (with the launcher) and KH1's: each only touches its own files and version."""
    import io
    import urllib.error
    import urllib.request
    import zipfile

    def pack(files):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            for name, text in files.items():
                z.writestr(name, text)
        return b.getvalue()
    sites = {"kh2": ("v9.0.0", pack({"TwoBecomeOne/main.py": "new kh2", "TwoBecomeOne/dll/out/kh2coop.dll": "new kh2 dll"})),
             "kh1": ("v0.2.0", pack({"kh1/kh1_mode.py": "new kh1", "kh1/kh1coop.dll": "new kh1 dll", "kh1/../../out.txt": "no",
                                        "kh1/kh1_just_in.py": "here = True"}))}
    L.GITHUB_REPO, L.KH1_REPO = "me/kh2", "me/kh1"

    def urlopen(req, timeout=0):
        game = req.full_url.split("/")[5]
        if game not in sites:
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)
        return io.BytesIO(json.dumps({"tag_name": sites[game][0], "assets": [{"name": "x.zip", "browser_download_url": game}]}).encode())

    def retrieve(url, path):
        with open(path, "wb") as f:
            f.write(sites[url][1])
    real, urllib.request.urlopen, urllib.request.urlretrieve = (urllib.request.urlopen, urllib.request.urlretrieve), urlopen, retrieve
    read = lambda *p: open(os.path.join(tmp, *p), encoding="utf-8", errors="replace").read()
    write = lambda text, *p: open(os.path.join(tmp, *p), "w", encoding="utf-8").write(text)
    offered = lambda: (setattr(app, "_updates", None), app._check_update(True), [u[:2] for u in app._updates])[2]
    app._restart_when_idle = lambda name: app.write("restart for " + name)
    app._post_install_rebuild = lambda: None
    try:
        write("old kh2", "main.py")
        write("v9.0.0", "version.txt")
        write("v0.1.0", "kh1", "version.txt")
        check(offered() == [("kh1", "v0.2.0")], "a KH1 release is offered as KH1's only")
        app._show_update_banner()
        check("KH1 v0.2.0" in app._update_lbl.text and app._update_banner.shown, "the banner names the game")
        app._download_update(*app._updates[0])
        check(read("kh1", "kh1coop.dll") == "new kh1 dll" and read("kh1", "version.txt") == "v0.2.0", "KH1's update is installed")
        check(read("main.py") == "old kh2" and read("version.txt") == "v9.0.0", "KH1's update leaves KH2 and the launcher alone")
        check(not os.path.exists(os.path.join(os.path.dirname(tmp), "out.txt")) and not os.path.exists(os.path.join(tmp, "out.txt")),
              "a release can't write outside its folder")
        write("v8.0.0", "version.txt")
        check(offered() == [("kh2", "v9.0.0")], "a KH2 release is offered as KH2's only")
        app._download_update(*app._updates[0])
        check(read("main.py") == "new kh2" and read("version.txt") == "v9.0.0" and read("dll", "out", "kh2coop.dll") == "new kh2 dll",
              "KH2's update is installed")
        check(read("kh1", "kh1coop.dll") == "new kh1 dll" and read("kh1", "version.txt") == "v0.2.0", "KH2's update leaves KH1 alone")
        check(offered() == [] and "up to date" in app.status.get(), "then both are up to date")
        shutil.rmtree(os.path.join(tmp, "kh1"))
        write("v8.0.0", "version.txt")
        check(offered() == [("kh2", "v9.0.0")], "who never picked KH1 isn't asked to update it")
        app.game.set("kh1")
        app.install_checked = 0.0
        check(app._install_state()["needed"] and app.install_todo == ["kh1"], "picking KH1 without its files: INSTALL")
        app._dll_launch(os.path.join(tmp, "game"))
        check("press INSTALL" in app.status.get(), "PLAY without its files says so")
        sys.path.insert(0, os.path.join(tmp, "kh1"))   # (as launcher.pyw at its start, before there is such a folder)
        found = lambda: importlib.util.find_spec("kh1_just_in") is not None
        before = found()
        check(app._get_kh1(lambda *a: None) is None and L.kh1_installed(), "INSTALL downloads KH1's newest release")
        check(not before and found(), "PLAY finds those files without a restart of the launcher")
        sys.path.remove(os.path.join(tmp, "kh1"))
        app.start_btn.configure(state="disabled")
        real_folder, L.kh1_installed = L.kh1_installed, lambda: 1 / 0
        app._dll_launch(os.path.join(tmp, "game"))
        L.kh1_installed = real_folder
        check(not app.start_btn.disabled and "Couldn't start" in app.status.get(), "whatever goes wrong, PLAY comes back and says what")
        shutil.rmtree(os.path.join(tmp, "kh1"))
        del sites["kh1"]
        check("no release" in app._get_kh1(lambda *a: None), "no KH1 release yet: it says so")
        write("v8.0.0", "version.txt")
        check(offered() == [("kh2", "v9.0.0")], "no KH1 release yet: KH2's updates still work")
    finally:
        urllib.request.urlopen, urllib.request.urlretrieve = real


def main():
    import kh1_mode
    tmp = tempfile.mkdtemp(prefix="tbo_kh1_")
    game, openkh = os.path.join(tmp, "game"), os.path.join(tmp, "openkh")
    os.makedirs(game)
    os.makedirs(os.path.join(openkh, "Apps"))
    for f in ("KINGDOM HEARTS FINAL MIX.exe", "KINGDOM HEARTS II FINAL MIX.exe", "DBGHELP.dll"):
        open(os.path.join(game, f), "w").close()
    open(os.path.join(openkh, "Apps", "OpenKh.Tools.ModsManager.dll"), "w").close()
    settings = os.path.join(game, "panacea_settings.txt")
    open(settings, "w").write(f"mod_path={os.path.join(openkh, 'mod')}\nshow_console=False\n")

    import zipfile
    loads, face = os.path.join(tmp, "Downloads"), os.path.join(openkh, "mod", "kh1", "dll", "kairi.dds")
    os.makedirs(loads)
    os.makedirs(os.path.dirname(face))
    kh1_mode.downloads = lambda: loads
    desk = os.path.join(tmp, "Desktop")
    os.makedirs(desk)
    kh1_mode.desktop = lambda: desk
    check(not kh1_mode.take_kairi_face(openkh) and not os.path.exists(face), "without Playable Kairi: nothing to take")
    open(os.path.join(loads, "a Kairi half downloaded.zip"), "wb").write(b"PK\3\4 no more")
    patch = os.path.join(tmp, "Kairi.kh1pcpatch")
    with zipfile.ZipFile(patch, "w") as z:
        z.writestr("kh1_first/remastered/xa_ex_0010.mdls/-1c0.dds", b"DDS not this one")
        z.writestr("kh1_first/remastered/xa_ex_0010.mdls/-a3290.dds", b"DDS her face")
    with zipfile.ZipFile(os.path.join(loads, "KH1 Kairi-107.zip"), "w") as z:
        z.write(patch, "Playable_KH1_Kairi.kh1pcpatch")
    check(kh1_mode.take_kairi_face(openkh) and open(face, "rb").read() == b"DDS her face", "Playable Kairi in Downloads: her face is taken")
    open(face, "wb").write(b"DDS the player's own")
    check(not kh1_mode.take_kairi_face(openkh) and b"own" in open(face, "rb").read(), "a face that is there stays")
    os.remove(face)

    started, running, opened = [], set(), []
    L.SETTINGS = os.path.join(tmp, "launcher.json")
    L.GITHUB_REPO = ""
    L.find_game_dir = lambda saved="": game
    L.game_running = lambda pid=None, exe=L.GAME_EXE: exe in running
    L.steam_running = L.steam_signed_in = lambda: True
    L.subprocess = types.SimpleNamespace(**{k: getattr(L.subprocess, k) for k in ("PIPE", "STDOUT", "DEVNULL", "run")},
                                         Popen=lambda cmd, **kw: started.append(cmd) or Process())
    L.os = types.SimpleNamespace(**{k: getattr(os, k) for k in dir(os) if not k.startswith("__")})
    L.os.startfile = opened.append
    L.closed_early = lambda *a, **kw: False
    L.threading = types.SimpleNamespace(Thread=lambda **kw: types.SimpleNamespace(start=lambda: None))
    W.HERE = L.HERE = tmp   # stop files, the build lock and what updates write: not in the repo
    shutil.copytree(os.path.join(ROOT, "kh1"), os.path.join(tmp, "kh1"))
    web = {}   # what the internet has, instead of the real one
    def fetch(url, sha):
        if url not in web:
            raise OSError("no internet")
        return web[url]
    kh1_mode._fetch = fetch
    kh1_exe = os.path.join(game, "KINGDOM HEARTS FINAL MIX.exe")

    app = W.app = W.WebLauncher(Loop())
    W.loop = app.root
    api = W.Api()
    check(app.game.get() == "kh2" and not app.kh1(), "a player who updates still has KH2")
    check(app.command()[2].endswith("dll_bridge.py") and "--kh1-logs" not in app.command(), "KH2's command is as before")
    api.set("play_as", "roxas")
    api.set("game", "kh1")
    check(app.kh1() and app.role.get() == "host" and app._me()["play_as"] == "sora", "KH1 has its own character, Sora hosts")
    api.set("play_as_kh1", "kairi")
    check(app.role.get() == "join" and app._me() == {"name": "Player", "play_as": "kairi", "run": "new", "game": "kh1"},
          "Kairi joins")
    check(app._install_state()["needed"] is False, "with OpenKH there, KH1 has nothing to install")

    # The other KH1 mods: from GitHub by themselves, from Nexus after the player's click and out of Downloads
    import io
    import time
    real_threading, pages = W.threading, []
    W.threading = types.SimpleNamespace(Event=real_threading.Event, Thread=lambda target, **kw: types.SimpleNamespace(start=target))
    app.open_page = pages.append
    os.rename(os.path.join(loads, "KH1 Kairi-107.zip"), os.path.join(tmp, "Kairi.zip"))
    camera, toml = os.path.join(openkh, "mod", "kh1", "scripts", kh1_mode.CAMERA), os.path.join(game, "LuaBackend.toml")

    def card():
        app.mods_checked = 0.0
        app._mods_card()
        return app._mods_card() or {}
    app.install_todo = ["openkh"]
    check(card() == {} and app.mods is None, "no mods before INSTALL is done")
    app.install_todo = []
    first = card()
    check(first["name"] == "Critical mode" and not first["waiting"] and first["left"] == 2 and not pages, "no internet: the card is there all the same, no page opens by itself")
    check(any("no internet" in l[1] for l in app.log_lines) and not app.mods_fetched and not os.path.exists(camera), "and it is tried again later")
    backend = io.BytesIO()
    with zipfile.ZipFile(backend, "w") as z:
        z.writestr("DBGHELP.dll", b"MZ lua")
        z.writestr("LuaBackend.toml", b"[kh2]")
    web.update({kh1_mode.FACE_URL: b"DDS from GitHub", kh1_mode.CAMERA_URL: b"-- camera", kh1_mode.LUA_URL: backend.getvalue()})
    card()
    check(open(face, "rb").read() == b"DDS from GitHub" and open(camera, "rb").read() == b"-- camera", "with it: Kairi's face and the camera come by themselves")
    check(open(os.path.join(game, "LuaBackend.dll"), "rb").read() == b"MZ lua" and "[kh1]" in open(toml).read() and "[kh2]" not in open(toml).read()
          and kh1_mode._camera_folder(openkh, game) == os.path.dirname(camera), "LuaBackend runs KH1's scripts only: KH2 stays as it is")
    os.remove(os.path.join(game, "LuaBackend.dll"))
    open(toml, "w").write('[kh1]\nscripts = [{ path = "scripts/kh1/", relative = true }]\n[kh2]\nscripts = [{path = "' + os.path.dirname(camera).replace("\\", "/") + '"}]\n')
    check(kh1_mode._camera_folder(openkh, game) is None and kh1_mode.get_camera(openkh, game) is False and not os.path.exists(os.path.join(game, "LuaBackend.dll")),
          "a LuaBackend the player set up otherwise is left alone")
    os.remove(toml)

    api.action("getmod")
    check(card()["waiting"] and pages == [kh1_mode.NEXUS[0][3]] and not app.start_btn.disabled, "Get it: its page opens, the launcher waits, PLAY doesn't")
    card()
    check(len(pages) == 1, "the page opens once")
    dll = os.path.dirname(face)
    with zipfile.ZipFile(os.path.join(loads, "ReFormDifficulty 346.zip"), "w") as z:
        for f in kh1_mode.REFORM:
            z.writestr("some folder/" + f, b"new " + f.encode())
    open(os.path.join(dll, "WeaponStats.ini"), "w").write("the player's own")
    after = card()
    check(after["name"] == "HD textures" and after["left"] == 1 and "in" in app.status.get(), "downloaded: taken by itself, the next one is offered")
    check(open(os.path.join(dll, "ReFormDifficulty.dll"), "rb").read() == b"new ReFormDifficulty.dll" and os.path.exists(os.path.join(dll, "winmm.dll"))
          and not os.path.exists(os.path.join(game, "winmm.dll")) and "own" in open(os.path.join(dll, "WeaponStats.ini")).read(), "beside our DLL, never in the game's folder; the player's settings stay")
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, "w") as z:
        z.writestr("kh1_first/", b"")
        z.writestr("kh1_first/remastered/a.mdls/-1c0.dds", b"DDS one")
        z.writestr("kh1_third/remastered/worldmap/w.ps2/-e90.dds", b"DDS two")
        z.writestr("kh1_third/remastered/../../../../evil.dds", b"out")
    with zipfile.ZipFile(os.path.join(loads, "HD Textures 3.0 (STEAM)-4.zip"), "w") as z:
        z.writestr("Texture.kh1pcpatch", inner.getvalue())
    with zipfile.ZipFile(os.path.join(loads, "HD Textures 3.0 (STEAM)-3.zip"), "w") as z:
        z.writestr("Texture.kh2pcpatch", b"KH2's")
    api.action("getmod")
    pictures = os.path.join(openkh, "mod", "kh1", "remastered")
    check(card() == {} and len(pages) == 1 and open(os.path.join(pictures, "worldmap", "w.ps2", "-e90.dds"), "rb").read() == b"DDS two"
          and os.path.exists(os.path.join(pictures, "a.mdls", "-1c0.dds")), "already in Downloads: no page; KH1's textures, not KH2's, as loose files")
    check(not any("evil.dds" in f for _, _, fs in os.walk(tmp) for f in fs), "nothing outside that folder")
    os.remove(os.path.join(pictures, kh1_mode.HD_MARK))
    os.makedirs(os.path.join(game, "Image", "dt"))
    open(os.path.join(game, "Image", "dt", "kh1_first.pkg"), "w").write("patched")
    check(kh1_mode.has_mod("hd", openkh, game), "textures patched into the game's own files count too")
    os.remove(os.path.join(game, "Image", "dt", "kh1_first.pkg"))
    os.rename(os.path.join(loads, "HD Textures 3.0 (STEAM)-4.zip"), os.path.join(tmp, "hd.zip"))
    check(card()["name"] == "HD textures", "without it: asked")
    api.action("nomod")
    check(card() == {} and json.load(open(L.SETTINGS))["kh1_mods_no"] == ["hd"], "No thanks is remembered")
    api.action("kh1mods")
    check(card()["name"] == "HD textures", "the arrow menu asks again")

    # Who has the files already isn't asked for them
    mark, reform = os.path.join(pictures, kh1_mode.HD_MARK), [os.path.join(dll, f) for f in kh1_mode.REFORM_NEEDS]
    def without():
        kh1_mode._not_it.clear()
        for f in [mark] + reform:
            if os.path.exists(f):
                os.remove(f)
    zipped = os.path.join(loads, "HD Textures 3.0 (STEAM)-4.zip")
    critical = os.path.join(loads, "ReFormDifficulty 346.zip")
    without()
    shutil.copy(os.path.join(tmp, "hd.zip"), zipped)
    check(card() == {} and os.path.exists(mark) and all(map(os.path.exists, reform)) and app.mod_waiting is None and len(pages) == 1,
          "both already in Downloads, nothing pressed (the launcher was reopened): both are put in, nothing is asked")
    without()
    with zipfile.ZipFile(zipped) as z:
        z.extractall(os.path.join(loads, "HD Textures 3.0 (STEAM)-4"))
    with zipfile.ZipFile(critical) as z:
        z.extractall(os.path.join(desk, "ReFormDifficulty"))
    os.remove(zipped)
    os.rename(critical, os.path.join(tmp, "odd name.zip"))
    check(card() == {} and os.path.exists(mark) and all(map(os.path.exists, reform)), "unpacked by hand, on the Desktop too: taken as well")
    shutil.rmtree(os.path.join(loads, "HD Textures 3.0 (STEAM)-4"))
    shutil.rmtree(os.path.join(desk, "ReFormDifficulty"))
    without()
    for f in kh1_mode.REFORM_NEEDS:
        open(os.path.join(game, f), "w").write("by hand")
    check(kh1_mode.has_mod("critical", openkh, game) and card()["name"] == "HD textures", "Critical mode put in the game's folder by hand counts")
    for f in kh1_mode.REFORM_NEEDS:
        os.remove(os.path.join(game, f))
    check(card()["name"] == "Critical mode", "without it: asked")
    app.take_picked(os.path.join(tmp, "odd name.zip"))
    check(card()["name"] == "HD textures" and all(map(os.path.exists, reform)), "Choose file: any place and name")
    app.take_picked(os.path.join(tmp, "hd.zip"))
    check(card() == {} and os.path.exists(mark), "Choose file: the textures too")
    os.remove(mark)
    open(os.path.join(tmp, "other.zip"), "w").write("not a zip")
    app.take_picked(os.path.join(tmp, "other.zip"))
    check(card()["name"] == "HD textures" and "isn't one of these" in app.status.get(), "Choose file: a wrong one is said so")
    really, L.game_running = L.game_running, lambda *a, **k: True
    app.take_picked(os.path.join(tmp, "hd.zip"))
    check(card()["name"] == "HD textures" and "Close KH1" in app.status.get() and not os.path.exists(mark), "while KH1 runs: it says to close it")
    L.game_running = really
    check(card() == {} and os.path.exists(mark), "then it is put in")
    os.remove(mark)
    shutil.copy(os.path.join(tmp, "odd name.zip"), critical)
    card()
    api.action("getmod")
    card()
    api.action("nomod")
    check(card()["waiting"] is False, "Cancel: no more waiting, still offered")
    api.set("game", "kh2")
    check(app._mods_card() is None, "KH2 never shows it")
    api.set("game", "kh1")
    kh1_mode.CAMERA_SHA = __import__("hashlib").sha256(b"-- camera").hexdigest()
    api.set("kh1_camera", False)
    card()
    check(not os.path.exists(camera) and json.load(open(L.SETTINGS))["kh1_camera"] is False, "the camera's switch takes it out")
    nexus = kh1_mode.NEXUS
    del kh1_mode.NEXUS
    app.mods = None
    check(card() == {} and app.mods == [], "KH1 files from before this: nothing is asked")
    kh1_mode.NEXUS = nexus
    os.remove(face)
    os.rename(os.path.join(tmp, "Kairi.zip"), os.path.join(loads, "KH1 Kairi-107.zip"))
    W.threading = real_threading
    api.set("play_as_kh1", "kairi")

    app.name.set("Test_er")
    app._code_var.set("ABCD")
    app._dll_launch(game)   # (no steam_api64.dll in the folder: a lobby code)
    ini = open(os.path.join(game, "kh1coop.ini")).read()
    check(started[:1] == [[kh1_exe]], "PLAY starts KH1, not KH2")
    check(all(l in ini.splitlines() for l in ("PEER=local", "ROLE=friend", "CHARACTER=kairi", "JOIN_CODE=ABCDAB",
                                              "LOCAL_IP=127.0.0.1:27711", "NAME=Test er")), "the game's settings file")
    check("START=launcher" in ini and os.path.exists(os.path.join(game, "kh1coop.start")),
          "PLAY marks this start as co-op: one from Steam stays the plain game")
    check(os.path.exists(os.path.join(openkh, "mod", "kh1", "dll", "kh1coop.dll")), "the DLL is where Panacea loads it")
    check(os.path.exists(face), "PLAY takes Kairi's face along")
    check(started[1][2].endswith("dll_bridge.py") and "--kh1-logs" in started[1], "the connection starts and watches KH1's log")
    check(not os.path.exists(os.path.join(game, "kh2coop.ini")), "KH2's settings file isn't touched")
    api.set("game", "kh2")
    check(app.kh1(), "no switching while it runs")
    check(app.unpatch() is None and len(started) == 2, "KH2's unpatch never runs for KH1")

    def again():
        app.proc = app._game_pid = None
        app.start_btn.disabled = False
        del started[:]
    again()
    running.add(L.GAME_EXE)
    app._dll_launch(game)
    check(not started and "Close KH2" in app.status.get(), "not while KH2 is open")
    running.clear()
    running.add("KINGDOM HEARTS FINAL MIX.exe")
    app.play_as_kh1.set("sora")
    app._dll_launch(game)
    check(not started and "Close KH1" in app.status.get(), "a running KH1 has to restart for new settings")
    running.clear()

    open(os.path.join(game, "steam_api64.dll"), "w").close()
    again()
    app.role_from_character()
    app._dll_launch(game)
    ini = open(os.path.join(game, "kh1coop.ini")).read()
    check("PEER=steam\nROLE=host" in ini and "JOIN_CODE" not in ini, "Steam friend: the settings file")
    check(started[1][2].endswith("steam_watch.py") and started[1][-2:] == ["--game", "kh1"], "Steam friend: the log watcher")
    again()
    app.settings["start_through_steam"] = True
    app._dll_launch(game)
    check("quick_launch=kh1" in open(settings).read() and opened and len(started) == 1, "through Steam: straight into KH1")
    again()
    del app.settings["start_through_steam"]
    os.remove(os.path.join(game, "steam_api64.dll"))
    api.action("solo")
    app._dll_launch(game)   # (start() does this on a thread of its own, which finds the same)
    ini = open(os.path.join(game, "kh1coop.ini")).read()
    check("SOLO_TEST=1" in ini and "JOIN_CODE" not in ini and any(c[2:3] and c[2].endswith("steam_watch.py")
          for c in started), "the solo test: no connection, only the log is watched")
    app.solo = False
    again()
    api.set("game", "kh2")
    check(app.game.get() == "kh2" and app.role.get() == "join", "back to KH2: still Roxas, who joins")

    # KH2 is left as it was
    app.dll_mode.set(False)   # its classic mode, where the player picks both of these
    app.role.set("host")
    app.local_mode.set(True)
    api.set("game", "kh1")
    api.set("play_as_kh1", "riku")
    saved = json.load(open(L.SETTINGS))
    check(app.role.get() == "join" and saved["role"] == "host" and saved["local_mode"], "KH1 doesn't save over KH2's role")
    app.solo = True   # a solo test that never got to start
    api.set("game", "kh2")
    check(app.role.get() == "host" and app.local_mode.get(), "KH2's role and same-PC choice come back")
    check(not app.solo and not app.steam_mode(), "a solo test never reaches KH2")
    app.local_mode.set(False)
    app.dll_mode.set(True)
    running.add(kh1_mode.GAME_EXE)
    app._dll_launch(game)
    check(not started and "Close KH1" in app.status.get(), "KH2 doesn't start while KH1 is open")
    running.clear()
    import lobby
    check(not any("kh1" in f for f in lobby.VERSION_FILES) and lobby.version() != lobby.version("kh1"),
          "a KH1-only change doesn't tell KH2 players their versions differ")

    class Peer:
        remaining, go, me = None, False, dict(app._me(), ready=False, version="v")
        set = close = lambda self, **kw: None
        peer = lambda self: {"name": "Old", "play_as": "sora", "version": "v", "game": "kh1"}
    app.lobby = Peer()
    app._lobby_tick()
    check("same game" in app.lobby_note.get(), "the lobby says when the games differ")

    updates(tmp, app)
    import steam_watch
    says = lambda line, role: steam_watch.status_for(line, role, kh1_mode.EVENTS)
    check(says("[1] link: game connected: A as Riku", "host")[0] == "ok", "the game's connected line")
    check(says("[1] co-op is OFF: the game plays as normal", "join")[0] == "err", "an unknown game version is an error")
    # Every log text the launcher looks for is in the DLL, whole or as "<prefix>: %s" and the rest
    with open(kh1_mode.DLL, "rb") as f:
        dll = f.read()
    for text in (e[0] for e in kh1_mode.EVENTS):
        prefix, _, rest = text.partition(": ")
        check(text.encode() in dll or rest and f"{prefix}: %s".encode() in dll and rest.encode() in dll,
              f"the DLL can log: {text}")
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"{failures} FAILED" if failures else "PASS")
    return bool(failures)


if __name__ == "__main__":
    sys.exit(main())
