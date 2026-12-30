#pragma once
// The message on a black co-op wait (see wait_screen.cpp). Two Become One; GPL-3.0.

namespace kh2coop {

void WaitScreenInit();   // from the DLL's init, once
void WaitScreenFrame();  // from OnFrame (game thread), also while co-op is off

}  // namespace kh2coop
