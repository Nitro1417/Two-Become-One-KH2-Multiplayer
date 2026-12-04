# KH2 co-op (version 2): setting up a PC

Two players, each with their own copy of **KINGDOM HEARTS -HD 1.5+2.5 ReMIX-** on Steam (KH2 Final Mix).
One of you plays **Sora**, the other plays **Roxas** (with the Roxas Complete mod). Each of you sees the other
player as their character, next to your party (Donald and Goofy stay with you), holding their equipped keyblade,
with their own HP/MP gauge (their face, their real HP and MP) on your HUD.

| | Plays as | Mods to enable (step 4) | Sees the other player as |
|---|---|---|---|
| Sora player | Sora | `kh2coop/v2-roxas` | Roxas |
| Roxas player | Roxas | `kh2coop/v2-sora` and `GeminiHero/Roxas-Complete-OpenKH` | Sora |

Who plays whom and who hosts are separate choices: either player can host.

**One of you is the host.** The host's game runs the enemies: in the same room you both see the same enemies,
in the same places, doing the same attacks. Do every step below on **both** PCs.

> This is a test build. **Back up your saves first**: copy the folder
> `Documents\My Games\KINGDOM HEARTS HD 1.5+2.5 ReMIX\Steam` somewhere safe.
> Use **Re:Fined off** (not tested together with this mod).

## 1. OpenKH

1. Install the **OpenKH Mods Manager**, set it up for KH2 (PC, Steam), and in the setup wizard:
   - **extract the game data** (needed to build the mod; also extract the HD assets if it offers them, for
     Roxas's HD face),
   - install **Panacea** and **LuaBackend**.
2. In the Mods Manager, **Add a mod** from GitHub: `GeminiHero/Roxas-Complete-OpenKH` (about 100 MB). The Sora
   player needs it downloaded for Roxas's model (not enabled); the Roxas player enables it (step 4).
3. **Build and Run** once to check the game starts.

## 2. Python

1. Install **Python 3.8 or newer** from python.org (tick **"Add Python to PATH"** in the installer).
2. Open a terminal (Start menu, type `cmd`) and run: `python -m pip install numpy pillow pywebview` (pywebview is for the launcher's window; the launcher
   installs it itself if it's missing)
3. Unzip the **`kh2coop`** folder onto the PC, for example to `Documents\kh2coop`. Both of you need **this same
   version** of the folder (an older one won't understand everything the newer one sends).

## 3. The co-op game script

Copy `kh2coop\lua\kh2coop.lua` to
`Documents\My Games\KINGDOM HEARTS HD 1.5+2.5 ReMIX\scripts\kh2\`
(create the `scripts\kh2` folders if they don't exist). **Updating from an older package: copy it again** (it
changed for the world costumes) and restart the game, or the other player stands still at the room's entrance in a
costume world.

## 4. The Roxas mod

In a terminal **inside the `kh2coop` folder** (`cd Documents\kh2coop`), run this with **your** OpenKH folder
(the one with `OpenKh.Tools.ModsManager.exe` in it):

- **Sora player:** `python make_v2_mod.py "D:\path\to\openkh"` (makes `kh2coop/v2-roxas`)
- **Roxas player:** `python make_v2_mod.py "D:\path\to\openkh" --sora` (makes `kh2coop/v2-sora`)

It takes a minute or two and ends with `Built ... in 286 rooms` (it also prints `Drive forms: 6 characters`). (If your Roxas Complete download is somewhere else, add
its folder after the OpenKH folder.)

Then in the Mods Manager: refresh and enable the mods for your character from the table at the top. Make sure the
other co-op mods (`kh2coop/partner-roxas`, `kh2coop/partner-sora`, and the other v2 one) are **off**, and that the
Sora player has Roxas Complete **off**. Then **Build and Run**. (The launcher checks all of this for you.)

## 5. Connecting

The other player connects to the host on **UDP port 27015**. Pick one:

- **Same home network:** nothing to set up; use the host's local IP (`ipconfig` in a terminal, "IPv4 Address").
- **Over the internet, easiest:** both install a free virtual LAN such as **Tailscale** or **Radmin VPN**, join the
  same network, and use the host's address shown in that app. No router changes needed.
- **Over the internet, without a VPN:** the host forwards **UDP port 27015** on their router to their PC.

The first time Python runs, Windows may ask whether to allow it through the firewall: **allow** it (private
networks, and public too if you use a VPN that shows up as public).

## 6. Playing

**Easiest: the launcher.** Double-click **`Two Become One.exe`** (the keyblade icon) in the `kh2coop` folder, or `launcher.pyw`. The first time, it adds a **Two Become One** shortcut to your desktop. (Windows may say "Windows protected your PC" the first time: press **More info**, then **Run anyway**.) Pick who you **play as**
(Sora or Roxas), then **Host** or **Join a friend** (type their address), check the options, press **Start**. It checks your mods (it tells you if something
needs enabling or a Build in the Mods Manager), installs the co-op game script (step 3), starts the game, and
starts co-op as soon as you load a save. **Stop** ends it cleanly; the status line says when you're connected; it
remembers your choices for next time. The steps below are the same thing by hand.

**Starting together: the lobby.** In the launcher, both type a name, pick **New game** or **Our saves**, and press
**Open lobby** (the host first). Each sees the other's name and character, and the lobby warns if you picked the
same character, different runs, or different co-op files. Both press **Ready**: after a 3-second countdown it says
**Go!**, starts the game if it isn't running, and starts co-op by itself once you're in (pick **New Game** or load
your save right then, at the same time). It uses the same port as the co-op (UDP 27015), nothing more to forward.

1. Both of you start the game (Build and Run) and load a save. Being in the **same world** makes meeting easy.
2. **Host**, in the `kh2coop` folder (add `--play-as roxas` if the host plays Roxas):

       python main.py host --v2

3. **Other player**, in the `kh2coop` folder (with the host's IP; `--play-as roxas` if they play Roxas):

       python main.py join 192.168.1.20 --v2 --play-as roxas

4. When the other player connects, they're asked whether to **start from the host's progress**: answer **y**
   (recommended). That gives them the host's story, chests, munny and items.
5. Play. In the same room you see each other, and the host's enemies.
   - **Meet up:** press **F6**: the next door you go through takes you to the other player. F6 again cancels.
   - Prefer always travelling together? Add `--travel together` on both sides.
6. **To stop:** press **Ctrl+C** in the terminal (this removes the in-game patches). If the terminal was
   closed another way, run `python unpatch.py` while the game is open, or restart the game.

## What's shared

- **Same room:** positions, moves (combos, magic, reaction commands), each other's keyblade.
- **Drive forms:** when the other player drives, you see them in that form (Sora's forms on the Roxas player's
  screen, Roxas Complete's on the Sora player's), with the form's own moves and its keyblades (the second one is
  the keyblade they equipped to that form). Their two most recent forms are kept ready in each room, so they
  appear even while you're in a form yourself; another form appears once yours ends. At most two different forms
  per room (a third shows them normally until the next door). Anti Form is silent, as in the game.
- **Different rooms:** while the other player is in another room, their character in yours is hidden, and each of
  you fights your own room's enemies normally.
- **Reviving:** while the other player is up and in your room, reaching 0 HP knocks you out instead of a Game Over:
  you lie where you fell, enemies ignore you, and the other player casts **Cure** near you to get you back up (half
  your HP). Both down, or the other player gone (another room, disconnected) for a few seconds: a normal Game Over.
  In a Drive form you die as usual.
- **Healing each other:** the other player's name is a 4th entry in the command menu's target list (Items, and Cure),
  so a Potion, Ether or Elixir or Cure picked for them heals them instead of you (the sparkle still shows on you).
  Your Cure cast with them standing near you heals them too, as it does Donald and Goofy.
- **Party (Donald, Goofy and world guests):** the Sora player's are the real ones. The Roxas player sees them too,
  following Sora (copies in his game of whoever is in his own party there: Donald, Goofy, Jack, Auron, Tron, ...,
  in the world's costume, with their weapons); his own party stays in it, out of sight (his Drives still work).
  Keep both parties the same (swap the same members) so the copies match. Swapping members mid-room works; the new
  member's copy comes about two seconds after the swap. During a Limit the copies step out and come back after it.
  Jack's copy only walks (his attacks crashed the game when copied). In different rooms, the Roxas player is on his
  own. Donald's Cure heals the Roxas player when he's near Donald, and revives him if he's knocked out; while the
  Roxas player is low or down, Donald heals Sora (and so him) even at full HP. (`--no-party` turns this off: each
  keeps their own party.)
- **World costumes:** in Halloween Town, Christmas Town, Space Paranoids and Timeless River the other player wears
  that world's costume (Roxas Complete's on the Sora player's screen, Sora's with his costume HUD face on the Roxas
  player's). Not in Pride Lands (no Roxas lion). Drive forms there still show the normal form.
- **Enemies:** the host's game runs them; the other player's enemies copy them (position, facing, moves), so
  attacks aimed at Roxas on the host's screen hit the other player for real. Damage and kills count in both games.
- **HUD:** the other player's HP and MP, live, in Roxas's gauge (his face, hurt and low-HP looks).
- **Munny:** munny your partner picks up is added to yours too, but what they spend comes out of their wallet
  only (and yours out of yours).
- **Shops:** what you buy stays with you, and what you sell (and the munny for it) is yours only. To buy
  something **for your partner**, pick **Buy 4 Partner** in the shop menu: everything you buy from that list
  goes to them. (Or press **F7** before buying: the next purchase goes to them; F7 again cancels.)
- **Synthesis:** a material either of you picks up is added for both, but synthesizing is yours alone: the
  materials you use come out of your inventory only, and the item you make stays with you.
- **Progress:** story, chests, rooms visited, puzzle pieces and items. Story changes from your partner
  arrive when you next go through a door. Personal: level, HP/MP, equipment, abilities, Drive form levels.
  (`--no-share` turns sharing off.)

## If something goes wrong

- **Crash or odd behaviour:** note what you were doing (which room, which move, after a death, ...) and send the
  file `kh2coop\anim_log.txt` right after; its last lines show what the co-op code did last.
- **Enemies acting on their own on the other player's side:** check both games are in the same room. To turn enemy
  sharing off, start both with `--enemy-sync off` (each game then runs its own enemies; HP and kills still count in
  both).
- **Roxas's HUD gauge causing trouble:** set `KH2COOP_NO_HUD=1` before starting (`set KH2COOP_NO_HUD=1` in the
  terminal), then run main.py.
- **"no data from other player yet":** the connection isn't through: check the IP, the firewall prompt, and the
  port forwarding or VPN.
