#pragma once
// Munny and dropped items either player picks up go to both (see pickup_share.cpp). Two Become One; GPL-3.0.

namespace kh2coop {

void PickupShareInit(bool host);                  // from AvatarLinkInit, once the role is known
void PickupShareFrame();                          // from OnFrame, also while co-op is off (it forgets what waits then)
void PickupShareOnPacket(const char* buf, int n);  // "KH2u": the other player picked something up
void PickupShareDebugDrop(int what);              // test: 0x10000 | item, or prize type | count << 8, dropped by our Sora

}  // namespace kh2coop
