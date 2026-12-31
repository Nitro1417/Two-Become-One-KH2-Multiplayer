#pragma once
#include <cstdint>

// What the story gave without this player: the scenes' items and the boss fights' 'Get Bonus' (see late_rewards.cpp).

namespace kh2coop {

constexpr int kBonusBytes = 12;  // save+0x3704: one bit per 'Get Bonus' a save has had

void LateRewardsInit();  // from StorySyncInit, both games
// Story flags (save+0x1C90, `size` bytes) written into our save from the other game: before and after.
void LateRewardsFlags(const std::uint8_t* before, const std::uint8_t* after, std::uint32_t size);
void LateRewardsBonuses(const std::uint8_t* theirs);  // the other save's bonus bits, while it is the same story as ours
void LateRewardsBonusBits(std::uint8_t* out);         // ours
void LateRewardsOwnBonuses(std::uint8_t* out);        // those our save got since it was loaded
// Around the game's own item take of a treasure row: true = we gave that one already, so this second one goes again.
bool LateRewardsTaken(std::uintptr_t row);
void LateRewardsTakeBack(std::uintptr_t row);
void LateRewardsRoomLoad();              // each room load, before the host's story is copied
void LateRewardsSaveBack(bool another);  // the room's start was put back (a Continue), or another save was loaded
void LateRewardsFrame(bool mayGive);     // game thread; mayGive: in a room, no menu open

}  // namespace kh2coop
