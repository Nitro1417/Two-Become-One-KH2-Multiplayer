"""Roxas's Keyblade: the one King Mickey carries (gold blade, silver guard) in the Kingdom Key's place.

The game has it as W_EX200, on the same bones as Sora's Keyblades, but its effects file lacks one of the effects Sora's
moves ask for (number 0). So the Kingdom Key's own effects file goes with it, under the name of an unused Keyblade the
game still lists: object 0x6A, W_EX010_Y0, a rainbow test picture that no room, mission or cutscene names. The DLL
(dll/src/dll/copy_blade.cpp) hands Roxas that object for the Kingdom Key and no other Keyblade, and only when the
model is installed. Made on each PC from the player's own game files: nothing of the game is in our download.
"""
import os
import shutil

LOOK, EFFECTS, NAME = "W_EX200", "W_EX010", "W_EX010_Y0"


def build(data_kh2, out):
    """Copy the files under out. Returns the asset lines for mod.yml. Raises when a file is missing (Roxas then keeps
    the Kingdom Key): without its HD picture the game would put the rainbow one on it."""
    pairs = [(f"obj/{LOOK}.mdlx", f"obj/{NAME}.mdlx"), (f"obj/{EFFECTS}.a.us", f"obj/{NAME}.a.us")]
    for src, dst in ((f"{LOOK}.mdlx", f"{NAME}.mdlx"), (f"{EFFECTS}.a.us", f"{NAME}.a.us")):
        top = os.path.join(data_kh2, "remastered", "obj", src)
        found = [os.path.relpath(os.path.join(d, f), top).replace(os.sep, "/") for d, _, fs in os.walk(top) for f in fs]
        if "-0.dds" not in found:
            raise FileNotFoundError(f"no HD picture for {src}")
        pairs += [(f"remastered/obj/{src}/{f}", f"remastered/obj/{dst}/{f}") for f in sorted(found)]
    for src, _ in pairs:
        if not os.path.isfile(os.path.join(data_kh2, src)):
            raise FileNotFoundError(src)
    lines = ""
    for src, dst in pairs:
        src, target = os.path.join(data_kh2, src), os.path.join(out, *dst.split("/"))
        os.makedirs(os.path.dirname(target), exist_ok=True)
        if not (os.path.exists(target) and os.path.getsize(target) == os.path.getsize(src)):
            shutil.copyfile(src, target)
        lines += (f"- name: {dst}\n  method: copy\n" + ("  platform: pc\n" if dst.startswith("remastered/") else "") +
                  f"  source:\n  - name: {dst}\n")
    return lines
