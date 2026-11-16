"""Tell the player something while they're in the game: a beep plus Windows text-to-speech (no window needed)."""
import subprocess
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
