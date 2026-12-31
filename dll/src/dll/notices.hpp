#pragma once
// Player names and the INFORMATION bar notices (see notices.cpp). Two Become One; GPL-3.0.

namespace kh2coop {

void NoticesInit(bool host);                      // from AvatarLinkInit, once the role is known
void NoticesOnPacket(const char* buf, int n);     // "KH2i": the other player's display name
void NoticesFrame();                              // from OnFrame, after LinkWatchFrame
void NoticeSay(const char* text, unsigned long long maxAgeMs = 0);                 // a line in the game's INFORMATION bar, once we're in the field
bool NoticesShown();                              // the bar is ours to use: joined / back / left are said here
const char* NoticePeerName();                     // the other player's display name, or their character's

}  // namespace kh2coop
