# Reverse-engineering tools (not needed to play)

What the co-op save page (`save_page.py`, `coop_tab.py` at the top level) was worked out with. The game must be the
Steam `KINGDOM HEARTS II FINAL MIX.exe`; addresses are RVAs in it.

| tool | what it does |
|---|---|
| `kh2re.py` | static analysis of the exe: `xref`, `callers`, `dis`, `str`, `func` |
| `imm.py` | find instructions using a 32-bit immediate |
| `hwbp.py` | hardware-breakpoint tracer (read / write breakpoints; with none it logs crashes with registers and stack) |
| `menu_log.py`, `pad_log.py` | log the title menu's mode / phase / step, and pad 0's buttons |
| `pad_inject.py` | inject button presses into pad 0 (`install`, `press <hex bits> [frames]`, `uninstall`) |
| `coop_file.py` | make `KHIIFM_MP.png` and the co-op save object by hand (`prepare`, `make`, `show`) |
| `page_switch.py` | the page switch hooks by hand (`install`, `watch`, `solo` / `coop`, `uninstall`) |
| `tab_light.py` | light the "Load" or "Co-op" tab in the running game's layout |
| `bar.py` | list / extract BAR archives (`.2ld`, `.bar`) |

Don't run `page_switch.py` / `coop_file.py` together with the launcher's save page: they install the same hooks.
