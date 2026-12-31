// What the story gave without this player (the user, 2026-12-31: 'we have to give players those items when they join later
// without them, especially when we have the server browser'). Two Become One; GPL-3.0.
//
// The host's story is copied into the friend's save (story_sync.cpp), but a scene's items came only from playing the scene:
// whoever joined after it had the story without its Drive Form, Keyblade, magic, summon charm or report, for good. The same
// went for the host, for a scene the friend saw on their own (free exploring), and for a boss's 'Get Bonus' (max HP / MP,
// Drive gauge, slots, magic, abilities).
//
//   Items: a room's script starts a scene with a setting, which sets a story flag and takes treasure rows of type 1
//          (exe+0x3F61A0). The rows' own flag field is off for more than half of them, so kRewards below is read out of the
//          area scripts (every setting with a flag and items, in the setting's order: the Keyblade goes before the form that
//          holds it). Two settings have two outcomes and one flag: 0x862, the Struggle final, gives the Champion Belt
//          here, and 0x484B one boost. Cups, Absent Silhouettes, Data bosses and the Lingering Will (the user, 2026-12-31)
//          set their flag in the fight's last setting, which starts the program that gives the items: the second part of
//          the list. They can be won again and pay every time, so 'the second one is taken out' holds for a minute only.
//          A flag that comes from the other game and is new to our save owes us its items. Drive Forms, charms, reports and
//          Keyblades are also looked for every 10 s: our save has the flag and not the item, as saves from before this.
//   Bonus: the game keeps a bit per bonus (save+0x3704) and its own giver, exe+0x3EDCA0(id), does nothing for one it has
//          given. So the other save's bits are compared with ours and the giver is called for the missing ones.
// Nothing is given for the first 5 s, in a scene, in a menu or while down: when both players see the scene or the boss's end
// our own game gives it a moment later, and then ours is dropped. One or two show the game's own boxes; more, one line.

#include "late_rewards.hpp"

#include <windows.h>

#include <cstdio>
#include <cstring>

#include "common.hpp"
#include "downed.hpp"
#include "game.hpp"
#include "story_sync.hpp"

namespace kh2coop {
namespace {

struct Reward {
    std::uint16_t flag, row;
};
constexpr Reward kRewards[] = {
    {0x0833, 0x13F}, {0x0835, 0x120}, {0x0862, 0x185}, {0x0862, 0x207}, {0x0886, 0x121}, {0x0886, 0x1E3},
    {0x089B, 0x122}, {0x089B, 0x123}, {0x089B, 0x20E}, {0x08AA, 0x130}, {0x08AA, 0x11E}, {0x08B4, 0x126},
    {0x08B8, 0x109}, {0x08B8, 0x21F}, {0x08C3, 0x216}, {0x08C9, 0x13D}, {0x1006, 0x100}, {0x1006, 0x124},
    {0x1016, 0x10A}, {0x1026, 0x169}, {0x103B, 0x102}, {0x103C, 0x16A}, {0x103D, 0x213}, {0x104B, 0x20D},
    {0x106C, 0x114}, {0x107F, 0x11A}, {0x1098, 0x10D}, {0x1098, 0x1FF}, {0x140A, 0x210}, {0x1415, 0x12B},
    {0x1448, 0x10E}, {0x1448, 0x145}, {0x182F, 0x104}, {0x1835, 0x110}, {0x1854, 0x152}, {0x185B, 0x125},
    {0x185B, 0x211}, {0x187A, 0x127}, {0x1C14, 0x12C}, {0x1C24, 0x161}, {0x1C3B, 0x12F}, {0x2012, 0x101},
    {0x2026, 0x15E}, {0x2030, 0x1A1}, {0x2036, 0x1EF}, {0x2426, 0x11C}, {0x2426, 0x1E5}, {0x242D, 0x11D},
    {0x242D, 0x21B}, {0x2811, 0x108}, {0x2827, 0x12E}, {0x2C21, 0x117}, {0x2C21, 0x21A}, {0x2C22, 0x16F},
    {0x2C2B, 0x11F}, {0x3004, 0x14C}, {0x300F, 0x106}, {0x3414, 0x170}, {0x341A, 0x105}, {0x381A, 0x12D},
    {0x3829, 0x129}, {0x382C, 0x12A}, {0x3830, 0x113}, {0x4014, 0x149}, {0x401E, 0x107}, {0x402A, 0x128},
    {0x402A, 0x14B}, {0x402F, 0x212}, {0x4413, 0x10B}, {0x4809, 0x115}, {0x4809, 0x214}, {0x4812, 0x20F},
    {0x4814, 0x116}, {0x4814, 0x1F0}, {0x4817, 0x215}, {0x481E, 0x217}, {0x4825, 0x219}, {0x484B, 0x22B},
    {0x484D, 0x22A},
    // the flag in the fight's own setting, the items in the program it starts: the cups (he09 -> he13) ...
    {0x183E, 0x201}, {0x183E, 0x21C}, {0x1840, 0x203}, {0x1840, 0x21E}, {0x1841, 0x202}, {0x1841, 0x21D},
    {0x1844, 0x204}, {0x1844, 0x205}, {0x1851, 0x206},
    // ... the Absent Silhouettes and the Lingering Will ...
    {0x109B, 0x220}, {0x109B, 0x225}, {0x109C, 0x221}, {0x109C, 0x226}, {0x109D, 0x223}, {0x109D, 0x228},
    {0x109E, 0x222}, {0x109E, 0x227}, {0x109F, 0x224}, {0x109F, 0x229}, {0x3022, 0x24B},
    // ... and the Data bosses, some with a Silhouette's row
    {0x08DC, 0x231}, {0x10B0, 0x225}, {0x10B1, 0x226}, {0x10B2, 0x227}, {0x10B5, 0x230}, {0x10B7, 0x229},
    {0x10B8, 0x228}, {0x1427, 0x22F}, {0x484E, 0x22E}, {0x4850, 0x22C}, {0x4851, 0x22D},
};
constexpr int kCount = sizeof(kRewards) / sizeof(kRewards[0]);

constexpr std::uintptr_t kTreasures = 0x2A0F7A0;  // ptr: u16 count at +2, rows of 0xC from +4 (story_sync.cpp)
constexpr std::uint32_t kFlags = 0x1C90, kBonuses = 0x3704, kWeapon = 0x24F0, kForms = 0x32F4, kFormSize = 0x38;
constexpr int kFormCount = 5;  // Valor to Final; the later records hold fixed Keyblades (0x47, 0x2A) from a new game on
constexpr std::uintptr_t kItemBits = 0x9ACF70;  // u32s: the items the game keeps as one bit, by the item row's +0x12
constexpr std::uint8_t kTypeKeyblade = 2;
constexpr std::uint16_t kHadesTrophy = 0x219, kConnection = 0x251;  // key items kept as a number: never sold or used up
constexpr int kBonusCount = kBonusBytes * 8;

constexpr std::uintptr_t kGiveBonus = 0x3EDCA0;  // (id): once per save, all members
constexpr std::uint8_t kGiveBonusBytes[] = {0x48, 0x89, 0x5C, 0x24, 0x10, 0x56, 0x48, 0x83, 0xEC, 0x20, 0x4C, 0x8B, 0x05};
constexpr std::uintptr_t kBonusBox = 0x3EDB20;  // (lines, member, count): one member's 'Get Bonus' box
constexpr std::uint8_t kBonusBoxBytes[] = {0x48, 0x89, 0x5C, 0x24, 0x08, 0x48, 0x89, 0x74, 0x24, 0x10, 0x57, 0x48, 0x83,
                                           0xEC, 0x30, 0x44, 0x8B, 0xCA};
using PFN_BonusBox = void(__fastcall*)(void*, int, std::uint32_t);

constexpr std::uintptr_t kBonusBurst = 0x3ED350;  // (actor): the burst of light on who got it
constexpr std::uint8_t kBonusBurstBytes[] = {0x40, 0x53, 0x48, 0x83, 0xEC, 0x30, 0x48, 0x8B, 0xD9, 0xE8, 0x32, 0x92};
using PFN_BonusBurst = void(__fastcall*)(std::uintptr_t);

constexpr std::uint64_t kWait = 300, kAfterScene = 60, kLookEvery = 600, kTwice = 3600;
constexpr int kShown = 2;  // up to this many at once with the game's own boxes

enum State : std::uint8_t { kNone, kOwed, kGiven };
State g_state[kCount] = {};
bool g_sinceLoad[kCount] = {};  // given since our last room load: a Continue takes it away again
std::uint64_t g_since[kCount] = {};
std::uint64_t g_bonusSince[kBonusCount] = {};  // 0: not missing
std::uint8_t g_bonusBase[kBonusBytes] = {};    // our bits as our save was loaded
bool g_bonusBaseValid = false;
std::uint64_t g_frame = 1, g_sceneFrame = 0;
bool g_bonusOk = false, g_quiet = false;
PFN_BonusBox g_bonusBox = nullptr;
PFN_BonusBurst g_bonusBurst = nullptr;
bool g_noBurst = false;  // 20 bursts at once turned the screen white

std::uintptr_t Save() { return ExeBase() + game::kSave; }
bool Bit(const std::uint8_t* bits, int n) { return (bits[n / 8] >> (n % 8)) & 1; }

// A flag's bit: 0x400 ids and 0x20 bytes a world.
bool Flag(const std::uint8_t* flags, std::uint32_t size, std::uint16_t flag) {
    const std::uint32_t at = 0x20u * (flag >> 10) + ((flag & 0x3FF) >> 3);
    return at < size && ((flags[at] >> (flag & 7)) & 1);
}
bool OurFlag(std::uint16_t flag) { return Flag(reinterpret_cast<const std::uint8_t*>(Save() + kFlags), 0x260, flag); }

// The type 1 treasure row of this id: its item, 0 = no such row (another game version or a mod's table).
std::uint16_t ItemOf(std::uint16_t id) {
    const auto table = ReadAt<std::uintptr_t>(ExeBase() + kTreasures);
    std::uint16_t n = 0;
    if (!table || !ReadAny(table + 2, &n) || n > 2000) return 0;
    for (int i = 0; i < n; ++i) {
        const std::uintptr_t row = table + 4 + 0xCu * static_cast<std::uintptr_t>(i);
        std::uint16_t rowId = 0, item = 0;
        std::uint8_t type = 0;
        if (!ReadAny(row, &rowId) || !ReadAny(row + 4, &type) || !ReadAny(row + 2, &item)) return 0;
        if (rowId == id && type == 1) return item;
    }
    return 0;
}

int IndexOf(std::uintptr_t row) {
    std::uint16_t id = 0;
    std::uint8_t type = 0;
    if (!ReadAny(row, &id) || !ReadAny(row + 4, &type) || type != 1) return -1;
    int best = -1;  // of two with the same row the one owed or given last
    for (int i = 0; i < kCount; ++i)
        if (kRewards[i].row == id && (best < 0 || (g_state[i] != kNone && (g_state[best] == kNone || g_since[i] > g_since[best]))))
            best = i;
    return best;
}

// An item one has or hasn't: 1 ours, 0 missing, -1 one that comes in numbers.
int Unique(std::uint16_t item) {
    const auto row = reinterpret_cast<std::uintptr_t(__fastcall*)(std::uint32_t)>(ExeBase() + game::kItemRecord)(item);
    std::uint8_t type = 0, how = 0, bag = 0;
    std::uint16_t at = 0;
    if (!row || !ReadAny(row + 2, &type) || !ReadAny(row + 3, &how) || !ReadAny(row + 0x12, &at)) return -1;
    if (how & 1) return (ReadAt<std::uint32_t>(ExeBase() + kItemBits + 4u * (at >> 5)) >> (at & 31)) & 1;
    if (item == kHadesTrophy || item == kConnection) return ReadAny(ExeBase() + game::kBag + at, &bag) ? bag != 0 : -1;
    if (type != kTypeKeyblade) return -1;
    if (ReadAny(ExeBase() + game::kBag + at, &bag) && bag) return 1;
    if (ReadAt<std::uint16_t>(Save() + kWeapon) == item) return 1;
    for (int f = 0; f < kFormCount; ++f)
        if (ReadAt<std::uint16_t>(Save() + kForms + kFormSize * f) == item) return 1;
    return 0;
}

void Owe(int i, const char* why) {
    if (g_state[i] == kOwed) return;
    g_state[i] = kOwed;
    g_since[i] = g_frame;
    Log("late rewards: story flag 0x%X %s: treasure row 0x%X is owed to us", kRewards[i].flag, why, kRewards[i].row);
}

void Tell(int items, int bonuses) {
    char line[64];
    const char* const i = items == 1 ? "" : "s";
    const char* const b = bonuses == 1 ? "" : "es";
    if (items && bonuses) std::snprintf(line, sizeof(line), "Caught up: %d story item%s, %d boss bonus%s.", items, i, bonuses, b);
    else if (items) std::snprintf(line, sizeof(line), "Caught up: %d story item%s you missed.", items, i);
    else std::snprintf(line, sizeof(line), "Caught up: %d boss bonus%s you missed.", bonuses, b);
    StorySyncInfoLine(line);
}

void __fastcall HookBonusBox(void* lines, int member, std::uint32_t count) {
    if (!g_quiet) g_bonusBox(lines, member, count);
}

void __fastcall HookBonusBurst(std::uintptr_t actor) {
    if (!g_noBurst) g_bonusBurst(actor);
}

}  // namespace

void LateRewardsInit() {
    const bool on = EnvInt("KH2COOP_LATE_REWARDS", 1) == 1;
    g_bonusOk = on && std::memcmp(reinterpret_cast<const void*>(ExeBase() + kGiveBonus), kGiveBonusBytes,
                                  sizeof(kGiveBonusBytes)) == 0 &&
                HookFunction(kBonusBox, kBonusBoxBytes, sizeof(kBonusBoxBytes), reinterpret_cast<void*>(HookBonusBox),
                             reinterpret_cast<void**>(&g_bonusBox), "'Get Bonus' box (late rewards)");
    if (g_bonusOk && !HookFunction(kBonusBurst, kBonusBurstBytes, sizeof(kBonusBurstBytes), reinterpret_cast<void*>(HookBonusBurst),
                                   reinterpret_cast<void**>(&g_bonusBurst), "'Get Bonus' burst (late rewards)"))
        Log("late rewards: the burst could not be hooked: many bonuses at once flash");
    if (!on) g_frame = 0;  // off: the frame below never counts
    Log("late rewards: %s, %d story items known, boss bonuses %s", on ? "on" : "off (KH2COOP_LATE_REWARDS=0)", kCount,
        g_bonusOk ? "too" : "not");
}

void LateRewardsFlags(const std::uint8_t* before, const std::uint8_t* after, std::uint32_t size) {
    if (!g_frame) return;
    for (int i = 0; i < kCount; ++i)
        if (Flag(after, size, kRewards[i].flag) && !Flag(before, size, kRewards[i].flag)) Owe(i, "came from the other game");
}

void LateRewardsBonusBits(std::uint8_t* out) {
    std::memcpy(out, reinterpret_cast<const void*>(Save() + kBonuses), kBonusBytes);
}

void LateRewardsOwnBonuses(std::uint8_t* out) {
    LateRewardsBonusBits(out);
    for (int i = 0; i < kBonusBytes; ++i) out[i] = g_bonusBaseValid ? out[i] & static_cast<std::uint8_t>(~g_bonusBase[i]) : 0;
}

void LateRewardsBonuses(const std::uint8_t* theirs) {
    if (!g_frame || !g_bonusOk) return;
    const auto* ours = reinterpret_cast<const std::uint8_t*>(Save() + kBonuses);
    for (int i = 0; i < kBonusCount; ++i) {
        if (!Bit(theirs, i) || Bit(ours, i)) g_bonusSince[i] = 0;
        else if (!g_bonusSince[i]) g_bonusSince[i] = g_frame;
    }
}

bool LateRewardsTaken(std::uintptr_t row) {
    const int i = g_frame ? IndexOf(row) : -1;
    if (i < 0) return false;
    const bool twice = g_state[i] == kGiven && g_frame - g_since[i] < kTwice;
    if (g_state[i] == kOwed) Log("late rewards: our own game gives treasure row 0x%X: no longer owed", kRewards[i].row);
    g_state[i] = kNone;
    return twice;
}

void LateRewardsTakeBack(std::uintptr_t row) {
    std::uint16_t item = 0;
    if (!ReadAny(row + 2, &item)) return;
    const auto rec = reinterpret_cast<std::uintptr_t(__fastcall*)(std::uint32_t)>(ExeBase() + game::kItemRecord)(item);
    std::uint8_t how = 0, bag = 0;
    std::uint16_t at = 0;
    if (!rec || !ReadAny(rec + 3, &how) || (how & 1) || !ReadAny(rec + 0x12, &at)) return;  // one bit: no second one
    if (!ReadAny(ExeBase() + game::kBag + at, &bag) || !bag) return;
    *reinterpret_cast<std::uint8_t*>(ExeBase() + game::kBag + at) = static_cast<std::uint8_t>(bag - 1);
    Log("late rewards: our own game gave item 0x%X too, after us: the second one is taken out again", item);
}

void LateRewardsRoomLoad() { std::memset(g_sinceLoad, 0, sizeof(g_sinceLoad)); }

void LateRewardsSaveBack(bool another) {
    std::memset(g_bonusSince, 0, sizeof(g_bonusSince));
    if (another) {
        std::memset(g_state, 0, sizeof(g_state));
        std::memset(g_sinceLoad, 0, sizeof(g_sinceLoad));
        g_bonusBaseValid = false;
        return;
    }
    for (int i = 0; i < kCount; ++i) {
        if (!g_sinceLoad[i] || g_state[i] != kGiven) continue;
        g_state[i] = kNone;
        Owe(i, "(a Continue took the item back)");
    }
    std::memset(g_sinceLoad, 0, sizeof(g_sinceLoad));
}

void LateRewardsFrame(bool mayGive) {
    if (!g_frame) return;
    ++g_frame;
    const auto scene = ReadAt<std::uint32_t>(ExeBase() + game::kSceneState);
    if (!mayGive || scene == 3 || scene == 4 || DownedIsDown() || ReadAt<std::uintptr_t>(ExeBase() + game::kGameOver)) {
        g_sceneFrame = g_frame;
        return;
    }
    if (!g_bonusBaseValid) {
        LateRewardsBonusBits(g_bonusBase);
        g_bonusBaseValid = true;
    }
    if (g_frame - g_sceneFrame < kAfterScene) return;
    if (g_frame % kLookEvery == 0) {
        for (int i = 0; i < kCount; ++i) {
            if (g_state[i] != kNone || !OurFlag(kRewards[i].flag)) continue;
            const std::uint16_t item = ItemOf(kRewards[i].row);
            if (item && Unique(item) == 0) Owe(i, "is set and its item isn't ours");
        }
    }
    if (g_frame % 30 != 0) return;
    int items = 0, bonuses = 0;
    bool wait = false;  // all of one catch-up together
    for (int i = 0; i < kCount; ++i) {
        if (g_state[i] != kOwed) continue;
        ++items;
        wait |= g_frame - g_since[i] < kWait;
    }
    for (int i = 0; i < kBonusCount; ++i) {
        if (!g_bonusSince[i]) continue;
        ++bonuses;
        wait |= g_frame - g_bonusSince[i] < kWait;
    }
    if (wait || items + bonuses == 0) return;
    const bool quiet = items + bonuses > kShown;
    items = bonuses = 0;
    for (int i = 0; i < kCount; ++i) {
        if (g_state[i] != kOwed) continue;
        g_state[i] = kNone;
        if (!OurFlag(kRewards[i].flag)) continue;  // another save of ours by now
        const std::uint16_t item = ItemOf(kRewards[i].row);
        if (!item || Unique(item) == 1) continue;
        if (!StorySyncAddToBag(item)) {
            Log("late rewards: item 0x%X did NOT fit", item);
            continue;
        }
        g_state[i] = kGiven;
        g_since[i] = g_frame;
        g_sinceLoad[i] = true;
        ++items;
        if (!quiet) StorySyncShowItem(item);
        Log("late rewards: item 0x%X (story flag 0x%X, row 0x%X) is ours now", item, kRewards[i].flag, kRewards[i].row);
    }
    for (int i = 0; i < kBonusCount; ++i) {
        if (!g_bonusSince[i]) continue;
        g_bonusSince[i] = 0;
        if (Bit(reinterpret_cast<const std::uint8_t*>(Save() + kBonuses), i)) continue;
        g_quiet = quiet;
        g_noBurst = quiet && bonuses > 0;  // the first one's stands for all
        reinterpret_cast<void(__fastcall*)(std::uint32_t)>(ExeBase() + kGiveBonus)(i);
        g_quiet = g_noBurst = false;
        ++bonuses;
        Log("late rewards: boss bonus %d is ours now", i);
    }
    if (quiet && items + bonuses) Tell(items, bonuses);
}

}  // namespace kh2coop
