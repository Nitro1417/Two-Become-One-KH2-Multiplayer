#pragma once
// Stops the game's sound commands from piling up in memory (see sound_guard.cpp). Two Become One; GPL-3.0.

struct IXAudio2;

namespace kh2coop {

void SoundGuardFrame();                   // from OnFrame (game thread), also while co-op is off
bool SoundGuardAttach(IXAudio2* engine);  // one step of taking an engine under guard; true once done

}  // namespace kh2coop
