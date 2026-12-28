# Two Become One — KH2 Multiplayer

![Two Become One](banner.png)

[![Discord](https://img.shields.io/badge/Discord-Join%20the%20server-5865F2?logo=discord&logoColor=white)](https://discord.gg/CtEfZQmGVh)

Two-player co-op mod for **Kingdom Hearts II Final Mix** (PC/Steam). One player runs as Sora, the other as Roxas, playing through the same game world together in real time.

**Join the Discord:** https://discord.gg/CtEfZQmGVh (help, bug reports, and finding a co-op partner)

---

## Features

- **Live co-op** — both players appear in each other's worlds as a third party member
- **Shared progress** — story flags, chests, munny, and items sync between players
- **Enemy sync** — the host's enemies drive the other player's world
- **Revive system** — getting hit to 0 HP puts you in a KO state; your partner can revive you with Cure instead of a Game Over
- **Drive Forms** — your partner's Drive forms appear on your screen
- **Partner HUD** — the other player's HP gauge shows on your screen
- **Quick boot** — starting from the launcher skips the copyright screen and the long title intro, straight to the title menu
- **Co-op saves** — a second set of 99 save slots just for co-op, on a **Co-op** tab of the Load screen (see Controls); your solo saves are never touched
- **Lobby** — both players see each other's character and readiness before starting; a countdown kicks off the run at the same time
- **Themed launcher** — double-click `launcher.pyw` to start, no terminal needed; auto-updates when a new release is out

---

## Requirements

- Kingdom Hearts II Final Mix (Steam)
- [OpenKH Mod Manager](https://github.com/OpenKH/OpenKh) with **Panacea** enabled
- [Python 3.10+](https://www.python.org/downloads/) — tick **"Add Python to PATH"** during install
- The **Roxas player** also needs [Roxas Complete](https://github.com/GeminiHero/Roxas-Complete-OpenKH) enabled in the Mod Manager

---

## Setup

### One-time (both players)

1. Install OpenKH Mod Manager and run its setup wizard — point it at your KH2 Steam install and enable Panacea
2. Install Python 3.10+ with "Add Python to PATH" checked
3. Download this repo (green **Code → Download ZIP** button) and extract it somewhere

### Build the mod files (do this once, or after any update)

The host (Roxas player) runs:
```
python make_v2_mod.py "<path to your openkh folder>" --sora
python make_v2_mod.py "<path to your openkh folder>"
```

This builds two mod folders inside `<openkh>\mods\kh2\kh2coop\`:
- `v2-sora` — for the **Roxas player** (the host)
- `v2-roxas` — for the **Sora player** (the friend)

Then in OpenKH Mod Manager:
- **Roxas player**: enable `kh2coop/v2-sora` and `GeminiHero/Roxas-Complete-OpenKH`, then press Build
- **Sora player**: enable `kh2coop/v2-roxas`, then press Build

---

## Every session

1. Double-click `launcher.pyw` on both PCs
2. Pick your character (Sora or Roxas) and role (Host or Join)
3. The **Sora player** types the host's IP address
4. Click **Open lobby** on both PCs (host first) — you'll see each other's name and character
5. Both press **Ready**, then the launcher counts down and starts automatically
6. Both players load a save (or start a new game) — co-op connects on its own once you're in

> **Tip:** The host can find their IP by opening Command Prompt and running `ipconfig`. Use the IPv4 address. If you're not on the same network, the host needs UDP port **27015** forwarded.

---

## Controls

| Key | Action |
|-----|--------|
| F6 | Teleport to the other player's location (if "Always travel together" is off) |
| L1 / R1 (Load screen) | Switch between your normal saves (**Load**) and your co-op saves (**Co-op**) |
| L2 / R2 (Load screen) | Page through the save slots (the game's own L1 / R1 paging, moved) |

**Co-op saves:** they're kept in `KHIIFM_MP.png`, next to the game's own `KHIIFM_WW.png` in `Documents\My Games\KINGDOM HEARTS HD 1.5+2.5 ReMIX\Steam\<id>\`, and Steam Cloud syncs them like your normal saves. Load a save from the Co-op tab and every save you make in that run goes to the co-op slots. The Co-op tab only works when the game is started from the launcher. Without the launcher the Load screen still shows the tab, but L1 / R1 do nothing.

---

## Updating

The launcher checks for new releases automatically on startup. When an update is available a gold banner appears at the top — click **Install** and restart.

To release an update (for the host/developer): push your changes, then create a GitHub Release with a version tag (e.g. `v1.1`) and attach a zip of this folder as an asset.

---

## Troubleshooting

| Problem | Fix |
|---------|-----|
| Launcher says mod isn't built | Run `make_v2_mod.py` and press Build in the Mod Manager |
| Can't connect | Check the IP address; make sure UDP 27015 is open on the host's firewall/router |
| Game crashes on Drive Form | Both players need to be on the same version of the mod files |
| Patches left after a crash | Click **Remove leftover patches** in the launcher before the next session |

---

## Notes

- This mod is for the **PC/Steam** version only (Kingdom Hearts HD 1.5+2.5 ReMIX)
- Both players need a copy of the game
- Tested on KH2 Final Mix; other games in the collection are not supported

---

## Credits

- **[Kingdom Hearts II Co-op Multiplayer](https://github.com/TCM-Murray/Kingdom-Hearts-II-Coop-Multiplayer)** by TCM-Murray (GPL-3.0). The two projects were started independently at about the same time (theirs in early October 2026, this one on October 12, 2026). Where this project uses code or research from theirs, that file says so, and their copyright and license notices are kept.
- **[OpenKH](https://github.com/OpenKH/OpenKh)**: the Mods Manager and the KH2 file-format work this mod builds on.

## License

Two Become One is free software under the **GNU General Public License v3.0** (see [`LICENSE`](LICENSE)): you can use, change and share it, and anything built from it must stay open under the same license.

Kingdom Hearts II and its files belong to Square Enix and Disney. This project contains none of the game's files: the mod builds what it needs on each player's PC from their own copy of the game.
