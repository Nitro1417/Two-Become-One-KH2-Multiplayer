// The IN MENU sign over the other player's head (see menu_tag.cpp). Two Become One; GPL-3.0.
#pragma once

namespace kh2coop {

void MenuTagInit();   // from the DLL's init, once
void MenuTagFrame();  // from OnFrame (game thread), also while co-op is off

}  // namespace kh2coop
