# Two Become One — KH2 Multiplayer

![Two Become One](banner.png)

[![Discord](https://img.shields.io/badge/Discord-5865F2?style=for-the-badge&logo=discord&logoColor=white)](https://discord.gg/CtEfZQmGVh)
[![Twitch](https://img.shields.io/badge/Twitch-9146FF?style=for-the-badge&logo=twitch&logoColor=white)](https://www.twitch.tv/nitro14)
[![YouTube](https://img.shields.io/badge/YouTube-FF0000?style=for-the-badge&logo=youtube&logoColor=white)](https://www.youtube.com/@nitro2596)

Two-player online co-op for Kingdom Hearts on PC (Steam). One launcher, two games:

| Game | Who you play | State |
|---|---|---|
| [**Kingdom Hearts II Final Mix**](#kingdom-hearts-2) | Sora and Roxas | this repository |
| [**Kingdom Hearts Final Mix**](#kingdom-hearts-1) | Sora and Riku or Kairi | early version, [own repository](https://github.com/Nitro1417/Two-Become-One-KH1-Multiplayer) |

**Join the Discord:** https://discord.gg/CtEfZQmGVh (help, bug reports, and finding a co-op partner)

---

## Kingdom Hearts 2

One player runs as Sora, the other as Roxas, playing through the same game world together in real time.

- **Play together or apart**: explore any world on your own; press **F6** to meet up with the other player
- **Shared enemies and bosses**: both of you fight the same enemies. Walk into your partner's fight and it carries on as it was
- **Shared story**: progress either player makes reaches the other's save
- **Down instead of dead**: at 0 HP you go down and get up after 30 seconds, or sooner with a Cure or an item. **In boss fights there is no timer**: the other player, Donald or Goofy has to heal you. Both down is a Game Over, or Mickey
- **Your name in the game**: set a display name in the launcher; it shows when you join, leave or go down
- **Sora and Roxas**: the host plays Sora, the friend plays Roxas, with HD models and faces
- **Start a new game together**: both pick NEW GAME > Co-op, and the game starts for both once you've both pressed Yes
- **Co-op saves**: LOAD (CO-OP) on the title screen; your solo saves are never touched
- **Launcher**: one-click INSTALL, joining through Steam friends or a lobby code, automatic updates, and **Copy logs** for bug reports

## Kingdom Hearts 1

Early version: the host plays Sora, the friend plays Riku or Kairi.

- **Shared story, enemies, bosses, EXP, munny and drops**; walk around freely and press **F6** to meet up
- **Start a new game together**: in the opening each of you makes your own choices, and whoever is done first waits for the other
- **Same launcher**: pick **Kingdom Hearts** at the top; it downloads and updates the KH1 mod by itself. It needs the **Steam** version

Patch notes and what is still open: [Two Become One: Kingdom Hearts 1](https://github.com/Nitro1417/Two-Become-One-KH1-Multiplayer)

---

## Setup (both players)

You need Kingdom Hearts HD 1.5+2.5 ReMIX on PC and a copy of the game each.

1. Download the zip from the [latest release](https://github.com/Nitro1417/Two-Become-One-KH2-Multiplayer/releases/latest) and unzip it anywhere
2. Open **Two Become One.exe**
3. Press **INSTALL** once. It downloads and sets up what's missing (OpenKH with Panacea, .NET, Roxas Complete) and extracts the game files it needs from your own copy, which takes about 10-20 minutes

## Every session

1. Pick the game at the top, type your **display name** and pick your character: the host is Sora, the friend is Roxas (KH2) or Riku or Kairi (KH1)
2. Connect in one of two ways:

**Steam friend** (Steam version, you need to be Steam friends)
- The host presses **PLAY** and loads a save from **LOAD (CO-OP)**
- The friend presses **PLAY**, waits for the title screen, right-clicks the host in Steam and picks **Join Game**, then loads a save from **LOAD (CO-OP)**

**Lobby code** (no need to be Steam friends)
- The host presses **Host lobby** and sends the code; the friend types it in and joins
- Both press **Ready**, the game starts for both, and you each load a save from **LOAD (CO-OP)**

## Updating

The launcher looks for new releases when it opens and shows a banner. Both players need the same version.

## Something went wrong?

Open the arrow menu next to PLAY, choose **Copy logs (for bug reports)**, and paste the file in the [Discord](https://discord.gg/CtEfZQmGVh).

---

## Notes

- This mod is for the **PC/Steam** version only (Kingdom Hearts HD 1.5+2.5 ReMIX)
- Both players need a copy of the game
- Supported: KH2 Final Mix and KH1 Final Mix (early version). The other games in the collection are not

---

## Credits

- **[Kingdom Hearts II Co-op Multiplayer](https://github.com/TCM-Murray/Kingdom-Hearts-II-Coop-Multiplayer)** by TCM-Murray (GPL-3.0). The two projects were started independently at about the same time (theirs in early October 2026, this one on October 12, 2026). Where this project uses code or research from theirs, that file says so, and their copyright and license notices are kept.
- **[OpenKH](https://github.com/OpenKH/OpenKh)**: the Mods Manager and the KH2 file-format work this mod builds on.

## License

Two Become One is free software under the **GNU General Public License v3.0** (see [`LICENSE`](LICENSE)): you can use, change and share it, and anything built from it must stay open under the same license.

Kingdom Hearts II and its files belong to Square Enix and Disney. This project contains none of the game's files: the mod builds what it needs on each player's PC from their own copy of the game.
