#pragma once
// Text of ours in the game's own picture (Two Become One; see screen_text.cpp). GPL-3.0.

#include <cstdint>

namespace kh2coop {

enum ScreenTextSlot { kTextWaitTitle, kTextWaitLine, kTextWaitDots, kTextWaitDotsEnd = kTextWaitDots + 2, kTextSlots };
enum class TextAlign { kLeft = 0, kRight = 1, kCentre = 2 };

void ScreenTextInit();
// Game thread. The game's 2D units: the picture's middle is 256, 208; 416 high, a 16:9 picture from -114 to 626.
// `rgb` as 0xRRGGBB. The text stays until it is set again or cleared.
void ScreenTextSet(ScreenTextSlot slot, const char* text, int x, int y, int size, TextAlign align, std::uint32_t rgb);
void ScreenTextClear(ScreenTextSlot slot);
// Whether the game drew our texts just now: false = its fade step isn't running (or the hook isn't in), and a caller
// needs its window instead.
bool ScreenTextWorks();

}  // namespace kh2coop
