// Co-op entries in the game's own menus (Two Become One; not in TCM-Murray's KH2 Coop). GPL-3.0.
//
// "Buy 4 Partner" (KH2COOP_BUY_FOR_PARTNER=0: off). A shop's top menu is a fixed table of 4 entries (exe+0x5B8010, 0x24
// bytes each: Buy, Sell, Synthesize, Quit) and a 4-bit mask of the ones offered (exe+0x29F210). Ours is a table of 5
// with a copy of Buy before Quit; the loops go to 5, and the masks start with 5 bits while the other player is here and
// 4 with the extra one skipped otherwise. Picking it opens the buy list as Buy does and sets kPartner. While that is
// set, munny going down with an item going up is a purchase: the item leaves our bag and goes to the other game.
//
// "Enemy HP" (Normal, x2, x3) is a 9th row of the Config menu (table exe+0x5BC340, 0x14 bytes a row). The host's choice
// rules in both games and is kept in kh2coop_player.ini (ENEMY_HP; x2 until the host picks one). It is applied where the
// game makes an enemy's stats (exe+0x3C2240): the function runs as usual, then its 30 HP pools are multiplied, so the limits on each hit stay those
// of the normal HP. An enemy already in the room keeps the HP it was made with.

#include "coop_menus.hpp"

#include <windows.h>

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <initializer_list>

#include "avatar_link.hpp"
#include "common.hpp"
#include "game.hpp"
#include "link_menu.hpp"
#include "link_watch.hpp"
#include "notices.hpp"
#include "puppet.hpp"

namespace kh2coop {
namespace {

constexpr std::uint32_t kMagic = 0x6D32484B;  // "KH2m"
enum : std::uint8_t { kGift = 1, kEnemyHp = 2 };
#pragma pack(push, 1)
struct Packet {
    std::uint32_t magic;
    std::uint8_t kind;
    std::uint8_t count;   // kGift: how many; kEnemyHp: the choice
    std::uint16_t slot;   // kGift: the item's place in the bag
    std::uint32_t build;  // the link drops anything under 10 bytes
};
#pragma pack(pop)

bool g_host = false;

// ---- code patches ----

std::uint8_t* g_cave = nullptr;  // within a jump's reach of the exe
constexpr std::size_t kCaveSize = 0x1000;
constexpr int kAtDispatch = 0x000, kAtFill = 0x080, kAtPartner = 0x100, kAtShop = 0x200, kAtRows = 0x400;

bool MakeCave() {
    for (std::uintptr_t at = (ExeBase() + 0x3000000) & ~std::uintptr_t(0xFFFF); at < ExeBase() + 0x70000000; at += 0x10000)
        if (void* p = VirtualAlloc(reinterpret_cast<void*>(at), kCaveSize, MEM_RESERVE | MEM_COMMIT, PAGE_EXECUTE_READWRITE)) {
            g_cave = static_cast<std::uint8_t*>(p);
            return true;
        }
    return false;
}

bool Is(std::uintptr_t rva, const void* bytes, std::size_t n) {
    return std::memcmp(reinterpret_cast<const void*>(ExeBase() + rva), bytes, n) == 0;
}

void Patch(std::uintptr_t rva, const void* bytes, std::size_t n) {
    void* at = reinterpret_cast<void*>(ExeBase() + rva);
    DWORD old = 0;
    if (!VirtualProtect(at, n, PAGE_EXECUTE_READWRITE, &old)) return;
    std::memcpy(at, bytes, n);
    VirtualProtect(at, n, old, &old);
    FlushInstructionCache(GetCurrentProcess(), at, n);
}

std::int32_t Rel(std::uintptr_t next, const void* to) {
    return static_cast<std::int32_t>(reinterpret_cast<std::intptr_t>(to) - static_cast<std::intptr_t>(next));
}

struct Code {  // a few bytes of x64
    std::uint8_t* p;
    void Raw(std::initializer_list<int> bytes) {
        for (int b : bytes) *p++ = static_cast<std::uint8_t>(b);
    }
    // An instruction ending in a rel32 (and `tail` more bytes after it) to `to`.
    void To(std::initializer_list<int> op, const void* to, std::initializer_list<int> tail = {}) {
        Raw(op);
        const std::int32_t rel = Rel(reinterpret_cast<std::uintptr_t>(p) + 4 + tail.size(), to);
        std::memcpy(p, &rel, 4);
        p += 4;
        Raw(tail);
    }
};

const void* Exe(std::uintptr_t rva) { return reinterpret_cast<const void*>(ExeBase() + rva); }

// ---- texts ----

constexpr int kMsgName = 0x7F70, kMsgDesc = 0x7F71;  // ids the game doesn't use
constexpr int kMsgRow = 0x7F80;                      // the row's label, 3 choices, 3 descriptions
std::uint8_t g_shopText[2][40], g_rowText[7][48];

void Put(const char* text, std::uint8_t* out, std::size_t size) {
    LinkMenuEncode(text, out, size);
    for (; *out; ++out)
        if (*out >= 0x90 && *out <= 0x99) *out = static_cast<std::uint8_t>(*out - 0x90 + 0x21);  // full-size digits
}

// ---- Buy 4 Partner ----

constexpr std::uintptr_t kShopTable = 0x5B8010;
constexpr int kEntry = 0x24;
constexpr std::uintptr_t kDispatch = 0x29DB65, kSynthPath = 0x29DB72, kBuyPath = 0x29DBCD, kQuitPath = 0x29DC10;
constexpr std::uint8_t kDispatchBytes[] = {0x3B, 0xC6, 0x76, 0x64, 0x83, 0xF8, 0x02, 0x0F, 0x85, 0x9E, 0, 0, 0};
constexpr std::uintptr_t kGate = 0x2A19A0, kGateEnd = 0x2A19CF, kGateSkip = 0x2A1A97, kMaskFn = 0x29F210;
constexpr std::uint8_t kGateBytes[] = {0x0F, 0xB6, 0x48, 0x0C, 0xF6, 0xC1, 0x01, 0x75, 0x09, 0x83, 0xFE, 0x01,
                                       0x0F, 0x86, 0xE5, 0,    0,    0,    0xF6, 0xC1, 0x02, 0x75, 0x09, 0x83,
                                       0xFE, 0x02, 0x0F, 0x84, 0xD7, 0,    0,    0,    0x83, 0xFE, 0x01, 0x77,
                                       0x0A, 0x66, 0x39, 0x68, 0x0A, 0x0F, 0x84, 0xC8, 0,    0,    0};
static_assert(sizeof(kGateBytes) == kGateEnd - kGate);
struct Small {
    std::uintptr_t rva;
    std::uint8_t n, was[5], now[5];
};
constexpr Small kSmall[] = {
    {0x2A1AA1, 3, {0x83, 0xFE, 0x04}, {0x83, 0xFE, 0x05}},  // the build loop: 5 entries
    {0x2A1971, 3, {0x83, 0xF8, 0x04}, {0x83, 0xF8, 0x05}},  // ... the remembered cursor's place
    {0x2A1ACE, 3, {0x83, 0xF8, 0x04}, {0x83, 0xF8, 0x05}},
    {0x29F219, 4, {0x0F, 0xBA, 0xE9, 0x00}, {0xB1, 0x17, 0x90, 0x90}},              // the mask: 5 bits (kMaskSites)
    {0x29F234, 3, {0x83, 0xE2, 0xFC}, {0x83, 0xE2, 0xF4}},                          // ... ours goes with Buy's
    {0x29F24A, 3, {0x83, 0xE0, 0xFC}, {0x83, 0xE0, 0xF4}},
    {0x29DC60, 5, {0x41, 0x0F, 0xBA, 0xE8, 0x00}, {0x41, 0xB0, 0x17, 0x90, 0x90}},  // place -> entry: the same
    {0x29DC7F, 3, {0x83, 0xE1, 0xFC}, {0x83, 0xE1, 0xF4}},
    {0x29DC98, 3, {0x83, 0xE2, 0xFC}, {0x83, 0xE2, 0xF4}},
    {0x29DCB8, 3, {0x83, 0xF9, 0x04}, {0x83, 0xF9, 0x05}},
    {0x2A1D50, 5, {0x41, 0x0F, 0xBA, 0xE8, 0x00}, {0x41, 0xB0, 0x17, 0x90, 0x90}},  // entry -> place: the same
    {0x2A1D6F, 3, {0x83, 0xE1, 0xFC}, {0x83, 0xE1, 0xF4}},
    {0x2A1D88, 3, {0x83, 0xE2, 0xFC}, {0x83, 0xE2, 0xF4}},
    {0x2A1DA8, 3, {0x83, 0xF9, 0x04}, {0x83, 0xF9, 0x05}},
};
constexpr std::uintptr_t kMaskSites[] = {0x29F21A, 0x29DC62, 0x2A1D52};  // the masks' first value
constexpr std::uint8_t kMaskWith = 0x1F, kMaskWithout = 0x17;            // bit 3: ours
struct Lea {
    std::uintptr_t rva;
    std::uint8_t op[3];
    int at;  // from the table's start
};
constexpr Lea kShopLeas[] = {{0x2A1982, {0x48, 0x8D, 0x3D}, 0x12}, {0x2A1990, {0x4C, 0x8D, 0x2D}, 0x00},
                             {0x2A20F2, {0x48, 0x8D, 0x0D}, 0x14}};

bool g_shopOn = false, g_offered = false;
constexpr int kBagSlots = 320;
constexpr std::uint32_t kPairFrames = 10;  // a purchase's munny and item change this close together
struct Purse {
    bool valid;
    std::int32_t munny;
    std::uint8_t bag[kBagSlots];
} g_was {};
std::uint32_t g_changedFrames = 0;

std::uint8_t& Partner() { return g_cave[kAtPartner]; }

bool LeaIs(std::uintptr_t rva, const std::uint8_t* op, std::uintptr_t target) {
    return Is(rva, op, 3) && rva + 7 + ReadExe<std::int32_t>(rva + 3) == target;
}

void PatchRel(std::uintptr_t rva, int before, const void* to) {  // the rel32 after `before` bytes of instruction
    const std::int32_t rel = Rel(ExeBase() + rva + before + 4, to);
    Patch(rva + before, &rel, 4);
}

void ShopInit() {
    if (EnvInt("KH2COOP_BUY_FOR_PARTNER", 1) != 1) return Log("coop menus: Buy 4 Partner off (BUY_FOR_PARTNER=0)");
    bool ok = Is(kDispatch, kDispatchBytes, sizeof(kDispatchBytes)) && Is(kGate, kGateBytes, sizeof(kGateBytes));
    for (const Small& s : kSmall) ok = ok && Is(s.rva, s.was, s.n);
    for (const Lea& l : kShopLeas) ok = ok && LeaIs(l.rva, l.op, kShopTable + l.at);
    if (!ok) return Log("coop menus: the shop code isn't the expected one: no Buy 4 Partner");

    std::uint8_t* table = g_cave + kAtShop;
    std::memcpy(table, Exe(kShopTable), 3 * kEntry);
    std::memcpy(table + 3 * kEntry, Exe(kShopTable), kEntry);  // ours: Buy's, with our words
    std::memcpy(table + 4 * kEntry, Exe(kShopTable + 3 * kEntry), kEntry);
    table[3 * kEntry + 0x10] = 0;
    const std::uint16_t words[] = {0x8000 | kMsgName, 0x8000 | kMsgDesc};
    std::memcpy(table + 3 * kEntry + 0x12, words, 4);
    Put("Buy 4 Partner", g_shopText[0], sizeof(g_shopText[0]));
    Put("Buy Items for your partner.", g_shopText[1], sizeof(g_shopText[1]));

    // The pick (ebx = the entry): 0 Buy, 1 Sell, 2 Synthesize, 3 ours, else Quit.
    Code c {g_cave + kAtDispatch};
    c.Raw({0x83, 0xFB, 0x02});                          // cmp ebx, 2
    c.To({0x0F, 0x84}, Exe(kSynthPath));                // je synthesize
    c.Raw({0x83, 0xFB, 0x03});                          // cmp ebx, 3
    c.To({0x0F, 0x87}, Exe(kQuitPath));                 // ja quit
    c.Raw({0x0F, 0x94, 0xC0});                          // sete al
    c.To({0x88, 0x05}, &Partner());                     // mov [partner], al
    c.Raw({0x75, 0x02, 0x31, 0xDB});                    // jne +2; xor ebx, ebx  (ours: the buy list)
    c.To({0xE9}, Exe(kBuyPath));

    for (const Small& s : kSmall) Patch(s.rva, s.now, s.n);
    for (const Lea& l : kShopLeas) PatchRel(l.rva, 3, table + l.at);
    std::uint8_t code[sizeof(kGateBytes)];
    std::memset(code, 0x90, sizeof(code));
    Code d {code};
    d.Raw({0xE9});
    std::int32_t rel = Rel(ExeBase() + kDispatch + 5, g_cave + kAtDispatch);
    std::memcpy(d.p, &rel, 4);
    Patch(kDispatch, code, sizeof(kDispatchBytes));
    // The build loop asks the mask function instead of its own copy of the checks: call mask; bt eax, esi; jae skip.
    std::memset(code, 0x90, sizeof(code));
    code[0] = 0xE8;
    rel = static_cast<std::int32_t>(kMaskFn - (kGate + 5));
    std::memcpy(code + 1, &rel, 4);
    const std::uint8_t test[] = {0x0F, 0xA3, 0xF0, 0x0F, 0x83};
    std::memcpy(code + 5, test, sizeof(test));
    rel = static_cast<std::int32_t>(kGateSkip - (kGate + 14));
    std::memcpy(code + 10, &rel, 4);
    code[14] = 0xEB;
    code[15] = static_cast<std::uint8_t>(kGateEnd - (kGate + 16));
    Patch(kGate, code, sizeof(kGateBytes));
    g_shopOn = true;
    Log("coop menus: Buy 4 Partner is in the shops while the other player is here");
}

bool PeerHere() {
    PeerPose p;
    return CoopActive() && !LinkLost() && AvatarLinkPeerNow(p) && p.hasActor;
}

// The item at this place of the bag: its name in plain letters ("something" if it has none we can write).
void ItemName(int slot, char* out, std::size_t size) {
    std::snprintf(out, size, "something");
    for (int item = 1; item < 0x300; ++item) {
        const auto row = reinterpret_cast<std::uintptr_t(__fastcall*)(int)>(ExeBase() + game::kItemRecord)(item);
        std::uint16_t at = 0, name = 0;
        if (!row || !ReadAny(row + 0x12, &at) || at != slot || !ReadAny(row + 8, &name) || !name) continue;
        const auto text = reinterpret_cast<const std::uint8_t*(__fastcall*)(int)>(ExeBase() + game::kMessage)(name);
        std::size_t n = 0;
        char word[32];
        std::uint8_t b = 0;
        for (int i = 0; n + 1 < sizeof(word) && ReadAny(reinterpret_cast<std::uintptr_t>(text) + i, &b) && b; ++i) {
            const char c = b >= 0x9A && b <= 0xB3   ? static_cast<char>('a' + b - 0x9A)
                           : b >= 0x2E && b <= 0x47 ? static_cast<char>('A' + b - 0x2E)
                           : b >= 0x90 && b <= 0x99 ? static_cast<char>('0' + b - 0x90)
                           : b >= 0x21 && b <= 0x2A ? static_cast<char>('0' + b - 0x21)
                           : b == 0x01              ? ' '
                           : b == 0x66 || b == 0x54 ? '-'
                           : b == 0xEC || b == 0x57 ? '\''
                                                    : 0;
            if (c) word[n++] = c;
        }
        word[n] = 0;
        if (n > 1) std::snprintf(out, size, "%s", word);
        return;
    }
}

std::uint8_t* Bag() { return reinterpret_cast<std::uint8_t*>(ExeBase() + game::kBag); }

void TakePurse() {
    g_was.valid = true;
    g_was.munny = ReadExe<std::int32_t>(game::kSave + 0x2440);
    std::memcpy(g_was.bag, Bag(), kBagSlots);
    g_changedFrames = 0;
}

void ShopFrame() {
    if (!g_shopOn) return;
    const bool open = ReadExe<std::uint8_t>(game::kOpenMenu) != 0xFF || ReadExe<std::uint8_t>(game::kMenuBusy) != 0;
    const bool here = PeerHere();
    if (here != g_offered && !open) {  // never under an open shop: its places would move
        g_offered = here;
        const std::uint8_t mask = here ? kMaskWith : kMaskWithout;
        for (std::uintptr_t site : kMaskSites) Patch(site, &mask, 1);
        Log("coop menus: Buy 4 Partner %s", here ? "offered" : "hidden: no other player");
    }
    if (!open) Partner() = 0;
    if (!Partner() || !CoopActive()) {
        g_was.valid = false;
        return;
    }
    if (!g_was.valid) return TakePurse();
    const bool paid = ReadExe<std::int32_t>(game::kSave + 0x2440) < g_was.munny;
    bool got = false;
    for (int i = 0; i < kBagSlots; ++i) got = got || Bag()[i] > g_was.bag[i];
    if (!paid || !got) {
        if ((paid || got) && ++g_changedFrames < kPairFrames) return;
        return TakePurse();
    }
    for (int i = 0; i < kBagSlots; ++i) {
        const int n = Bag()[i] - g_was.bag[i];
        if (n <= 0) continue;
        char name[32], line[80];
        ItemName(i, name, sizeof(name));
        if (!here) {
            Log("coop menus: %s x%d bought for the other player, who is gone: it stays with us", name, n);
            continue;
        }
        Bag()[i] = g_was.bag[i];
        const Packet p {kMagic, kGift, static_cast<std::uint8_t>(n), static_cast<std::uint16_t>(i), AvatarLinkBuild()};
        AvatarLinkSendReliable(&p, sizeof(p));
        std::snprintf(line, sizeof(line), "Sent %s to %s.", name, NoticePeerName());
        NoticeSay(line);
        Log("coop menus: %s x%d (bag place %d) bought for the other player", name, n, i);
    }
    TakePurse();
}

void OnGift(const Packet& p) {
    if (p.slot >= kBagSlots || !p.count || p.count > 99) return;
    std::uint8_t& have = Bag()[p.slot];
    const int before = have;
    have = static_cast<std::uint8_t>(before + p.count > 99 ? 99 : before + p.count);
    char name[32], line[80];
    ItemName(p.slot, name, sizeof(name));
    std::snprintf(line, sizeof(line), "%s bought you %s!", NoticePeerName(), name);
    NoticeSay(line);
    Log("coop menus: the other player bought us %s x%u (bag place %u): %d -> %u", name, p.count, p.slot, before, have);
}

// ---- Enemy HP ----

constexpr std::uintptr_t kRowTable = 0x5BC340, kValues = 0xBF0150, kRowList = 0xBEECD8;
constexpr int kRow = 0x14, kGameRows = 8;
constexpr std::uintptr_t kRowLeas[] = {0x364971, 0x364987, 0x364FEB, 0x365001, 0x365093, 0x3652F7, 0x365843, 0x365A07,
                                       0x365A98, 0x365ADC, 0x365B15, 0x365BDB, 0x365BFA, 0x365C1C, 0x365C64};
constexpr std::uintptr_t kRowAlloc = 0x365399, kRowFill = 0x3656A2, kBuildList = 0x364A10, kConfigUpdate = 0x364D70;
constexpr std::uint8_t kRowAllocBytes[] = {0xB9, 0x08, 0, 0, 0}, kRowFillBytes[] = {0xE8, 0x69, 0xF3, 0xFF, 0xFF};
constexpr std::uint8_t kConfigUpdateBytes[] = {0x48, 0x89, 0x5C, 0x24, 0x08, 0x48, 0x89, 0x74, 0x24, 0x10, 0x57};
constexpr std::uintptr_t kDrawRows = 0x365A20, kDrawHelp = 0x3659E0;  // what a left or right ends with (exe+0x365038)
constexpr std::uint8_t kDrawCalls[] = {0xE8, 0xE3, 0x09, 0, 0, 0xE8, 0x9E, 0x09, 0, 0};
constexpr std::uintptr_t kEnemyStats = 0x3C2240;
constexpr std::uint8_t kEnemyStatsBytes[] = {0x48, 0x89, 0x5C, 0x24, 0x08, 0x48, 0x89, 0x74, 0x24, 0x10, 0x57};
using PFN_Four = std::uint64_t(__fastcall*)(std::uint64_t, std::uint64_t, std::uint64_t, std::uint64_t);
PFN_Four g_realConfigUpdate = nullptr, g_realEnemyStats = nullptr;
bool g_hpOn = false, g_rowOn = false, g_redraw = false;
std::uint8_t g_hpChoice = 0;  // 0 Normal, 1 x2, 2 x3: the host's
std::uint32_t g_hpFrame = 0, g_hpLogs = 0;

std::uint64_t __fastcall HookEnemyStats(std::uint64_t stats, std::uint64_t entry, std::uint64_t c, std::uint64_t d) {
    const std::uint64_t result = g_realEnemyStats(stats, entry, c, d);
    if (!g_hpChoice || !stats) return result;
    std::int32_t first = 0;
    for (int group = 0; group < 2; ++group)
        for (int pool = 0; pool < 15; ++pool) {
            auto* hp = reinterpret_cast<std::int32_t*>(stats + 0xC0 * group + 12 * pool);  // now, max, 0
            if (hp[1] <= 0) continue;
            hp[1] *= g_hpChoice + 1;
            hp[0] = hp[1];
            if (!first) first = hp[1];
        }
    if (g_hpLogs++ < 30) Log("coop menus: an enemy's HP x%d: %d", g_hpChoice + 1, first);
    return result;
}

// The enemy's HP bar (exe+0x183520 show, 0x183220 set, 0x1832A0 hit) has 200 HP a bar and 16 stacked ones under it (0x3F0
// each from +0xC08, exe+0x182D40): with more it starts parts past the object's end, and the game closed (exe+0x192085:
// Data Xaldin with x2 HP, 6800; bench 2026-12-31). An enemy above 3400 HP has all 17 bars (the user's pick, 2026-12-31):
// the last 16 are the usual 200 each, the first one holds all the rest.
constexpr std::uintptr_t kBarShow = 0x183520, kBarSet = 0x183220, kBarHit = 0x1832A0;
constexpr std::uint8_t kBarShowBytes[] = {0x48, 0x89, 0x5C, 0x24, 0x08, 0x48, 0x89, 0x74, 0x24, 0x10, 0x57, 0x48, 0x83, 0xEC, 0x20};
constexpr std::uint8_t kBarSetBytes[] = {0x48, 0x83, 0xEC, 0x28, 0x8B, 0x81, 0x0C, 0x4B, 0x00, 0x00, 0x3B, 0xD0};
constexpr std::uint8_t kBarHitBytes[] = {0x48, 0x89, 0x5C, 0x24, 0x10, 0x48, 0x89, 0x6C, 0x24, 0x18, 0x48, 0x89, 0x74, 0x24, 0x20};
constexpr int kBarMost = 3400, kBarPlain = kBarMost - 200;
using PFN_BarShow = std::uintptr_t(__fastcall*)(int, int);
using PFN_BarChange = void(__fastcall*)(std::uintptr_t, int);
PFN_BarShow g_realBarShow = nullptr;
PFN_BarChange g_realBarSet = nullptr, g_realBarHit = nullptr;
int g_barMax = 0;  // the shown enemy's own maximum

int OnBar(int hp) {
    if (g_barMax <= kBarMost || hp <= kBarPlain) return hp;
    if (hp >= g_barMax) return kBarMost;
    return kBarPlain + 1 + static_cast<int>(static_cast<std::int64_t>(hp - kBarPlain - 1) * 199 / (g_barMax - kBarPlain - 1));
}

std::uintptr_t __fastcall HookBarShow(int hp, int max) {
    g_barMax = max;
    static std::uint32_t logs = 0;
    if (max > kBarMost && logs++ < 20) Log("coop menus: an enemy with %d of %d HP: its first bar holds all above %d", hp, max, kBarPlain);
    return g_realBarShow(OnBar(hp), max > kBarMost ? kBarMost : max);
}
void __fastcall HookBarSet(std::uintptr_t bar, int hp) { g_realBarSet(bar, OnBar(hp)); }
void __fastcall HookBarHit(std::uintptr_t bar, int hp) { g_realBarHit(bar, OnBar(hp)); }

std::uint64_t __fastcall HookBuildList(std::uint64_t a, std::uint64_t b, std::uint64_t c, std::uint64_t d) {
    if (auto values = ReadExe<std::uintptr_t>(kValues)) reinterpret_cast<std::uint8_t*>(values)[kGameRows] = g_hpChoice;
    return reinterpret_cast<PFN_Four>(ExeBase() + kBuildList)(a, b, c, d);
}

// The list is built with the game's 8 rows; its row count is read again each update.
std::uint64_t __fastcall HookConfigUpdate(std::uint64_t a, std::uint64_t b, std::uint64_t c, std::uint64_t d) {
    std::uint16_t rows = 0;
    const auto list = ReadExe<std::uintptr_t>(kRowList);
    if (g_hpOn && CoopActive() && list && ReadAny(list + 0x16, &rows) && rows == kGameRows)
        *reinterpret_cast<std::uint16_t*>(list + 0x16) = kGameRows + 1;
    const std::uint64_t result = g_realConfigUpdate(a, b, c, d);
    // The friend can't change the host's choice: put it back and draw the rows again, as the game does after a left or
    // right (before, the picked choice stayed lit). The host's new choice shows in an open menu this way too.
    const auto values = ReadExe<std::uintptr_t>(kValues);  // 0 once the menu is closed
    std::uint8_t shown = 0;
    if (!g_host && g_redraw && g_rowOn && CoopActive() && values && ReadExe<std::uintptr_t>(kRowList) &&
        ReadAny(values + kGameRows, &shown) && shown != g_hpChoice) {
        reinterpret_cast<std::uint8_t*>(values)[kGameRows] = g_hpChoice;
        reinterpret_cast<void(__fastcall*)()>(ExeBase() + kDrawRows)();
        reinterpret_cast<void(__fastcall*)()>(ExeBase() + kDrawHelp)();
    }
    return result;
}

void SetHp(std::uint8_t choice, const char* who) {
    if (choice > 2 || choice == g_hpChoice) return;
    g_hpChoice = choice;
    Log("coop menus: Enemy HP is %s now (%s)", choice == 0 ? "Normal" : choice == 1 ? "x2" : "x3", who);
}

void HpInit() {
    if (EnvInt("KH2COOP_ENEMY_HP_ROW", 1) != 1) return Log("coop menus: Enemy HP off (ENEMY_HP_ROW=0)");
    bool ok = Is(kRowAlloc, kRowAllocBytes, sizeof(kRowAllocBytes)) && Is(kRowFill, kRowFillBytes, sizeof(kRowFillBytes));
    std::int32_t at[sizeof(kRowLeas) / sizeof(kRowLeas[0])] = {};
    int n = 0;
    for (std::uintptr_t rva : kRowLeas) {
        at[n] = static_cast<std::int32_t>(rva + 7 + ReadExe<std::int32_t>(rva + 3) - kRowTable);
        ok = ok && at[n] >= 0 && at[n] < kGameRows * kRow;
        ++n;
    }
    ok = ok && !ReadExe<std::uintptr_t>(kValues);
    // The show last: without the other two nothing is scaled.
    if (HookFunction(kBarSet, kBarSetBytes, sizeof(kBarSetBytes), reinterpret_cast<void*>(HookBarSet),
                     reinterpret_cast<void**>(&g_realBarSet), "enemy HP bar set") &&
        HookFunction(kBarHit, kBarHitBytes, sizeof(kBarHitBytes), reinterpret_cast<void*>(HookBarHit),
                     reinterpret_cast<void**>(&g_realBarHit), "enemy HP bar hit"))
        HookFunction(kBarShow, kBarShowBytes, sizeof(kBarShowBytes), reinterpret_cast<void*>(HookBarShow),
                     reinterpret_cast<void**>(&g_realBarShow), "enemy HP bar show");
    g_hpOn = HookFunction(kEnemyStats, kEnemyStatsBytes, sizeof(kEnemyStatsBytes), reinterpret_cast<void*>(HookEnemyStats),
                          reinterpret_cast<void**>(&g_realEnemyStats), "an enemy's stats (Enemy HP)");
    if (g_host && g_hpOn) SetHp(static_cast<std::uint8_t>(EnvInt("KH2COOP_ENEMY_HP", 1)), "kh2coop_player.ini");
    if (!g_hpOn || !ok ||
        !HookFunctionAlways(kConfigUpdate, kConfigUpdateBytes, sizeof(kConfigUpdateBytes),
                            reinterpret_cast<void*>(HookConfigUpdate), reinterpret_cast<void**>(&g_realConfigUpdate),
                            "Config menu update (Enemy HP row)"))
        return Log("coop menus: the Config menu's code isn't the expected one: no Enemy HP row");

    std::uint8_t* rows = g_cave + kAtRows;
    std::memcpy(rows, Exe(kRowTable), kGameRows * kRow);
    const std::uint16_t m = 0x8000 | kMsgRow;
    const std::uint16_t row[10] = {3,
                                   m,
                                   static_cast<std::uint16_t>(m + 1), static_cast<std::uint16_t>(m + 2),
                                   static_cast<std::uint16_t>(m + 3), 0,
                                   static_cast<std::uint16_t>(m + 4), static_cast<std::uint16_t>(m + 5),
                                   static_cast<std::uint16_t>(m + 6), 0};
    std::memcpy(rows + kGameRows * kRow, row, sizeof(row));
    const char* words[] = {"Enemy HP", "Normal", "x2", "x3", "Enemies have their normal HP.", "Enemies have double HP.",
                           "Enemies have triple HP."};
    for (int i = 0; i < 7; ++i) Put(!g_host && i > 3 ? "Only the host can change this." : words[i], g_rowText[i], sizeof(g_rowText[i]));

    const auto hook = reinterpret_cast<std::uint64_t>(HookBuildList);
    Code c {g_cave + kAtFill};
    c.Raw({0xFF, 0x25, 0, 0, 0, 0});  // jmp [next 8 bytes]
    std::memcpy(c.p, &hook, 8);
    for (int i = 0; i < n; ++i) PatchRel(kRowLeas[i], 3, rows + at[i]);
    const std::uint8_t room = 0x40;  // the values' buffer
    Patch(kRowAlloc + 1, &room, 1);
    PatchRel(kRowFill, 1, g_cave + kAtFill);
    g_redraw = Is(0x365038, kDrawCalls, sizeof(kDrawCalls));
    g_rowOn = true;
    Log("coop menus: Enemy HP is in the Config menu%s", g_host ? "" : " (the host's choice)");
}

void HpFrame() {
    if (!g_hpOn || !CoopActive()) return;
    std::uint8_t shown = 0;
    const auto values = g_rowOn ? ReadExe<std::uintptr_t>(kValues) : 0;
    const auto list = ReadExe<std::uintptr_t>(kRowList);
    if (values && list && ReadAny(values + kGameRows, &shown) && shown != g_hpChoice) {
        if (g_host && shown <= 2) {
            SetHp(shown, "picked in the Config menu");
            char text[4];
            std::snprintf(text, sizeof(text), "%u", shown);
            PlayerSettingSave("ENEMY_HP", text);
            g_hpFrame = 0;
        } else if (g_host || !g_redraw) {  // (the friend's: HookConfigUpdate, which also draws it)
            reinterpret_cast<std::uint8_t*>(values)[kGameRows] = g_hpChoice;
        }
    }
    if (g_host && g_hpFrame++ % 60 == 0) {
        const Packet p {kMagic, kEnemyHp, g_hpChoice, 0, AvatarLinkBuild()};
        AvatarLinkSendRaw(&p, sizeof(p));
    }
}

}  // namespace

const std::uint8_t* CoopMenusText(int message) {
    if (g_shopOn && (message == kMsgName || message == kMsgDesc)) return g_shopText[message - kMsgName];
    if (g_rowOn && message >= kMsgRow && message < kMsgRow + 7) return g_rowText[message - kMsgRow];
    return nullptr;
}

void CoopMenusInit(bool host) {
    g_host = host;
    if (!MakeCave()) return Log("coop menus: no room for our code near the exe: off");
    ShopInit();
    HpInit();
}

void CoopMenusFrame() {
    if (!g_cave) return;
    __try {
        ShopFrame();
        HpFrame();
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        static int logged = 0;
        if (logged++ < 5) Log("coop menus: exception in the frame update");
    }
}

void CoopMenusOnPacket(const char* buf, int n) {
    if (n != static_cast<int>(sizeof(Packet)) || !g_cave) return;
    Packet p;
    std::memcpy(&p, buf, sizeof(p));
    if (p.build != AvatarLinkBuild()) return;
    if (p.kind == kGift) OnGift(p);
    if (p.kind == kEnemyHp && !g_host) SetHp(p.count, "the host's");
}

}  // namespace kh2coop
