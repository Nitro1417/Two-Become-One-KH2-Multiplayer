"""Tell the player something while they're in the game: a beep plus Windows text-to-speech (no window needed)."""
import subprocess
import time
import winsound


def say(text):
    winsound.Beep(880, 150)
    script = ("Add-Type -AssemblyName System.Speech; "
              f"(New-Object System.Speech.Synthesis.SpeechSynthesizer).Speak('{text}')")
    try:
        subprocess.Popen(["powershell", "-NoProfile", "-Command", script],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass
    print(f"  >>> {text}")


# The game's own INFORMATION bar (top left, where 'Obtained ...' shows): anim_hook.AnimHook.info shows a text there.
# The game's text encoding for it, as TCM-Murray's link_menu.cpp LinkMenuEncode (shown in that bar on the same exe):
# letters, digits 0x90+, and the punctuation below; anything else becomes a space.
_PUNCT = {" ": 0x01, ".": 0x4F, ",": 0x50, "%": 0x4A, "/": 0x4B, "!": 0x48, "?": 0x49, ":": 0x52, "-": 0x66,
          "'": 0xEC, "(": 0x5A, ")": 0x5B}


def info_text(s):
    out = bytearray()
    for c in s:
        if "A" <= c <= "Z":
            out.append(0x2E + ord(c) - 65)
        elif "a" <= c <= "z":
            out.append(0x9A + ord(c) - 97)
        elif "0" <= c <= "9":
            out.append(0x90 + ord(c) - 48)
        else:
            out.append(_PUNCT.get(c, 0x01))
    return bytes(out) + b"\0"


class Notices:
    """Co-op notices in the game's INFORMATION bar: the other player joined / left, went down / got back up, and
    our own down. One at a time, GAP seconds apart (a new text replaces the one showing), only once the room has
    been settled for SETTLE seconds (showing the bar in the frame a room load starts crashes the game)."""
    LEFT_AFTER = 10.0   # seconds without a packet: they left (a room load pauses theirs for a few seconds)
    GAP, SETTLE, MAX_AGE = 6.0, 1.5, 30.0

    def __init__(self, hook, partner, log=print):
        self.hook, self.partner, self.log = hook, partner, log
        self.queue = []                 # [(when asked, text)]
        self.pending = None             # (when asked, text) handed to the game, not shown yet
        self.shown_count = hook.info_shown()
        self.next_at = 0.0
        self.room, self.room_at = None, 0.0
        self.up = False
        self.their_down = self.my_down = False

    def say(self, text):
        if not any(t == text for _, t in self.queue):
            self.queue.append((time.time(), text))

    def tick(self, room, link, revive=None):
        now = time.time()
        # events
        heard = getattr(link, "heard_at", 0.0)
        if not self.up and heard and now - heard < 2.0:
            self.up = True
            self.say(f"{self.partner} joined the game.")
        elif self.up and now - heard > self.LEFT_AFTER:
            self.up = False
            self.say(f"{self.partner} left the game.")
        if revive is not None:
            if revive.their_down != self.their_down:
                self.their_down = revive.their_down
                self.say(f"{self.partner} is down! Use Cure to revive them." if self.their_down
                         else f"{self.partner} is back up.")
            if revive.down != self.my_down:
                self.my_down = revive.down
                if self.my_down:
                    self.say(f"You're down. Wait for {self.partner} to revive you.")
        # showing them
        if room != self.room:
            self.room, self.room_at = room, now
            if self.pending:   # not shown before the room changed: drop the request, ask again once settled
                self.hook.info_cancel()
                self.queue.insert(0, self.pending)
                self.pending = None
        try:
            shown = self.hook.info_shown()
        except OSError:
            return
        if self.pending and shown != self.shown_count:
            self.log(f"notice shown: {self.pending[1]}")
            self.pending, self.next_at = None, now + self.GAP
        self.shown_count = shown
        self.queue = [q for q in self.queue if now - q[0] < self.MAX_AGE]
        if self.pending or not self.queue or room is None or now < self.next_at or now - self.room_at < self.SETTLE:
            return
        if self.hook.info(info_text(self.queue[0][1])):
            self.pending = self.queue.pop(0)
