#pragma once
// The other player's Sora on the pause menu's top screen: its status box and its model, second in line (TODO 3.19;
// see menu_sora.cpp).

#include <cstddef>
#include <cstdint>

#include "puppet.hpp"

namespace kh2coop {

void MenuSoraInit();  // from PuppetInit, after TargetRowInit (the box's name); KH2COOP_MENU_SORA=0 leaves it off
// The other player's sheet (0x278 bytes into `out`) with the last HP and MP they sent, and that pose; nullptr when it
// is there, else why not. Also for the Status screen (status_peer.cpp).
const char* MenuSoraPeerSheet(std::uint8_t* out, std::size_t size, PeerPose& peer);

}  // namespace kh2coop
