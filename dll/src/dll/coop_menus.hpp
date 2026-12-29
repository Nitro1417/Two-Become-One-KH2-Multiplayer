#pragma once
// The co-op entries in the game's own menus: "Buy 4 Partner" in the shops and "Enemy HP" in the Config menu (see
// coop_menus.cpp). Two Become One; GPL-3.0.

#include <cstdint>

namespace kh2coop {

void CoopMenusInit(bool host);                    // from AvatarLinkInit, once the role is known
void CoopMenusFrame();                            // from OnFrame, also while co-op is off (it hides the entries then)
void CoopMenusOnPacket(const char* buf, int n);   // "KH2m": a gift, or the host's Enemy HP
const std::uint8_t* CoopMenusText(int message);   // our entries' words, or 0 (link_menu.cpp)

}  // namespace kh2coop
