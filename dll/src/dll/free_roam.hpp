// Free exploring (Two Become One): story-event offers and F6 meet-up. GPL-3.0.
#pragma once
#include <cstdint>

namespace kh2coop {

void FreeRoamInit(bool host);  // from AvatarLinkInit, once the role is known
void FreeRoamOnPeerLocation(std::uint8_t world, std::uint8_t room, std::uint8_t door, const std::uint16_t programs[3]);
void FreeRoamOnPacket(const char* buf, int n);  // "KH2w"
void FreeRoamFrame();                           // from OnFrame (game thread)

}  // namespace kh2coop
