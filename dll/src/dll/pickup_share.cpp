// Munny and dropped items go to both players, whoever picks them up (Two Become One; not in TCM-Murray's KH2 Coop, whose
// notes on the prizes this uses: L174, L353, F1404). GPL-3.0. KH2COOP_SHARE_PICKUPS=0: off, each player keeps their own.
//
// Only pickups are shared. Each game keeps its own wallet and bag, so buying, selling, using and synthesizing never touch
// the other player's. Chests are story_sync.cpp's, HP/MP/Drive orbs stay each player's own.
//
// The game's two pickups, hooked in both games: a prize (munny, orbs) in exe+0x3DCA50 (types 2, 3, 4: 10, 5, 1 munny) and
// an item box in exe+0x3F8770 (its item at +0xBB0). Our own one is told to the other game, which pays its player the same.
//
// One drop is never paid twice: an enemy both see dies in both games and each game drops its own munny for it. So a pickup
// from our room takes the nearest one of the same kind on our floor (it flies to the other player's copy) as we are paid.
// Both can take theirs before hearing of the other's: each message says the last of ours its sender had heard, so an own
// pickup the other hadn't heard of yet settles against theirs, the same way in both games.
//
// An item an enemy drops lies on both floors: each game rolls its own (exe+0x3F8170, only enemies' drops call it) and tells
// the other, which makes the same box in the same place. Both rolling the same item for one enemy makes one box, not two:
// rolls that crossed settle as pickups do, and a roll shortly after the other game's box came is that box.

#include "pickup_share.hpp"

#include <windows.h>

#include <cmath>
#include <cstdio>
#include <cstring>

#include "avatar_link.hpp"
#include "common.hpp"
#include "game.hpp"
#include "link_menu.hpp"
#include "notices.hpp"
#include "puppet.hpp"
#include "story_sync.hpp"

namespace kh2coop {
namespace {

constexpr std::uint32_t kMagic = 0x7532484B;  // "KH2u"
enum : std::uint8_t { kMunny = 1, kItem = 2, kDrop = 3 };  // kDrop: an item box lies there now, nobody took it yet
#pragma pack(push, 1)
struct Packet {
    std::uint32_t magic, build;
    std::uint32_t seq;   // the sender's number of this pickup, from 1
    std::uint32_t seen;  // the last pickup of the receiver's that the sender had heard of
    std::uint8_t kind, world, room;
    std::uint16_t what;  // the prize type, or the item
    float at[3];
};
#pragma pack(pop)

constexpr std::uintptr_t kPrizeTake = 0x3DCA50;  // (manager, taker, prize): what a prize gives its taker
constexpr std::uint8_t kPrizeTakeBytes[] = {0x48, 0x89, 0x5C, 0x24, 0x08, 0x48, 0x89, 0x6C, 0x24, 0x10, 0x48, 0x89, 0x74, 0x24, 0x18, 0x57};
constexpr std::uintptr_t kTakeBox = 0x3F8770;  // (box, taker)
constexpr std::uint8_t kTakeBoxBytes[] = {0x48, 0x89, 0x5C, 0x24, 0x08, 0x57, 0x48, 0x83, 0xEC, 0x50, 0x48, 0x8B, 0xF9, 0x48, 0x89, 0x91};
constexpr std::uintptr_t kFlyTo = 0x413650;       // (prize, taker, 0)
constexpr std::uint8_t kFlyToBytes[] = {0x48, 0x89, 0x5C, 0x24, 0x08, 0x48, 0x89, 0x74, 0x24, 0x10, 0x57, 0x48, 0x83, 0xEC, 0x50};
constexpr std::uintptr_t kMunnyAdd = 0x302470;    // (n): the wallet, up to 999999
constexpr std::uint8_t kMunnyAddBytes[] = {0x48, 0x89, 0x5C, 0x24, 0x08, 0x57, 0x48, 0x83, 0xEC, 0x20, 0x8B, 0xF9};
constexpr std::uintptr_t kMunnyShow = 0x17B650;   // (n): the counter on screen; its record must be there
constexpr std::uint8_t kMunnyShowBytes[] = {0x8B, 0xD1, 0x48, 0x8B, 0x0D, 0xDF, 0x31, 0x94, 0x00, 0xE9};
constexpr std::uintptr_t kMunnyCounter = 0xABE838;
constexpr std::uintptr_t kPrizeRows = 0x5C7420;   // 8 bytes a type: +7 its munny
constexpr std::uintptr_t kPrizeManager = 0x2A24E40, kPool = 0xBF8, kPoolFirst = 0x10;
constexpr std::uintptr_t kNext = 0x24, kFlags = 0x28, kTaker = 0x48, kType = 0x14;  // of a prize
constexpr std::uintptr_t kBoxItem = 0xBB0, kBoxFlags = 0xBD0, kBoxPickable = 0x3BA970;
constexpr std::uintptr_t kActorKind = 0x6C8;       // u32: bit 18 on every prize box (exe+0x3F8170 sets it)
constexpr std::uint32_t kIsBox = 1u << 18;
constexpr std::uint32_t kPresentObj = 0x883;      // a mission's present, not an item (mission_sync.cpp)
constexpr std::uintptr_t kDropPrizes = 0x3DC3D0;  // (place, type, n)
constexpr std::uintptr_t kDropItem = 0x3F8170;    // (item, place): the new box, 0 = none; its caller ignores it
constexpr std::uint8_t kDropItemBytes[] = {0x48, 0x89, 0x5C, 0x24, 0x08, 0x48, 0x89, 0x6C, 0x24, 0x10, 0x48, 0x89, 0x74, 0x24, 0x18, 0x48, 0x89, 0x7C, 0x24, 0x20};
constexpr std::uintptr_t kItemLine = 0x3C4330;    // (item, icon or -1 for its own): "icon name", in one buffer of the game's
constexpr std::uint8_t kItemLineBytes[] = {0x40, 0x53, 0x48, 0x83, 0xEC, 0x20, 0x8B, 0xDA, 0xE8, 0x63, 0xF6, 0x01, 0x00};
constexpr std::uintptr_t kObtained = 0x1595D0;    // (text): a line for the OBTAINED box of pickups (a box's own at exe+0x3F874F)
constexpr std::uint8_t kObtainedBytes[] = {0x40, 0x53, 0x48, 0x83, 0xEC, 0x20, 0x48, 0x8B, 0x15, 0xE3, 0x2D, 0x96, 0x00};
constexpr std::uintptr_t kRandom = 0x783CA0;      // u32: the state of the random numbers a new box is thrown with
constexpr float kTwinReach = 1500.0f;             // a twin lies about where the enemy died in the other game too
constexpr ULONGLONG kCrossedMs = 10000;
constexpr ULONGLONG kSameDeathMs = 3000;          // an enemy's death in the two games is a lag apart, not more
constexpr ULONGLONG kDropLateMs = 15000;          // a box held back by a menu longer than this isn't made any more
constexpr int kSteadyFrames = 30;
constexpr int kLandFrames = 180;

using PFN_PrizeTake = void(__fastcall*)(std::uintptr_t, std::uintptr_t, std::uintptr_t);
using PFN_TakeBox = std::uint64_t(__fastcall*)(std::uintptr_t, std::uintptr_t);
PFN_PrizeTake g_realPrizeTake = nullptr;
PFN_TakeBox g_realTakeBox = nullptr;
using PFN_DropItem = std::uintptr_t(__fastcall*)(int, const float*);
PFN_DropItem g_realDropItem = nullptr;

struct Entry {
    std::uint32_t seq;
    std::uint8_t kind, world, room;
    std::uint16_t what;
    float at[3];
    ULONGLONG when;
    int held = 0;  // frames it waited for its box to land
};
struct List {
    static constexpr int kMax = 1024;  // a long stay in a menu while the other player fights
    Entry e[kMax];
    int n = 0;
    void Add(const Entry& x) {
        if (n == kMax) Remove(0);
        e[n++] = x;
    }
    void Remove(int i) { std::memmove(e + i, e + i + 1, sizeof(Entry) * static_cast<std::size_t>(--n - i)); }
    int Find(const Entry& x) const {
        for (int i = 0; i < n; ++i)
            if (e[i].kind == x.kind && e[i].what == x.what && e[i].world == x.world && e[i].room == x.room &&
                (x.kind != kDrop || std::hypot(e[i].at[0] - x.at[0], e[i].at[2] - x.at[2]) < kTwinReach))
                return i;
        return -1;
    }
};
bool g_on = false, g_giving = false, g_textOn = false;
List g_unheard;  // our own pickups the other game hasn't said it heard of
List g_waiting;  // the other player's, to be paid (a kDrop: to be made) at our next free frame
List g_theirs;   // the other game's drops of the last moments: our own roll for the same enemy is one of these
std::uint32_t g_seq = 0, g_heard = 0, g_peerRun = 0, g_logs = 0;

bool LogMore() { return g_logs++ < 400; }

int MunnyOf(int type) { return type >= 2 && type <= 4 ? ReadExe<std::uint8_t>(kPrizeRows + 8 * type + 7) : 0; }

bool Place(std::uintptr_t at, float (&p)[3]) {
    for (int i = 0; i < 3; ++i)
        if (!ReadAny(at + 4 * i, &p[i])) return false;
    return true;
}

// The other game restarted: its numbers begin again and it has heard of nothing.
void WatchPeer() {
    const std::uint32_t run = AvatarLinkPeerRun();
    if (run == g_peerRun) return;
    g_peerRun = run;
    g_heard = 0;
    g_unheard.n = g_theirs.n = 0;
}

void Tell(Entry& e) {
    e.seq = ++g_seq;
    g_unheard.Add(e);
    const Packet p {kMagic, AvatarLinkBuild(), e.seq, g_heard, e.kind, e.world, e.room, e.what, {e.at[0], e.at[1], e.at[2]}};
    AvatarLinkSendReliable(&p, sizeof(p));
}

void Own(std::uint8_t kind, std::uint16_t what, const float (&at)[3]) {
    PeerPose peer;
    if (!CoopActive() || !AvatarLinkPeerNow(peer)) return;
    WatchPeer();
    Entry e {0, kind, ReadExe<std::uint8_t>(game::kNow), ReadExe<std::uint8_t>(game::kNow + 1), what, {at[0], at[1], at[2]},
             GetTickCount64()};
    if (const int i = g_waiting.Find(e); i >= 0) {  // theirs of the same drop is here, not paid yet: this one was it
        g_waiting.Remove(i);
        return;
    }
    Tell(e);
    if (LogMore()) Log("pickups: we took %s 0x%X (#%u): told the other game", kind == kMunny ? "munny, type" : "item", what, e.seq);
}

void __fastcall HookPrizeTake(std::uintptr_t manager, std::uintptr_t taker, std::uintptr_t prize) {
    std::uint8_t type = 0;
    float at[3] {};
    const bool ours = !g_giving && prize && ReadAny(prize + kType, &type) && MunnyOf(type) > 0 && Place(prize, at);
    g_realPrizeTake(manager, taker, prize);
    if (ours) Own(kMunny, type, at);
}

std::uint64_t __fastcall HookTakeBox(std::uintptr_t box, std::uintptr_t taker) {
    std::uintptr_t row = 0;
    std::uint32_t id = kPresentObj, item = 0;
    float at[3] {};
    const bool ours = !g_giving && box && ReadAny(box + game::kObjRow, &row) && row && ReadAny(row, &id) && id != kPresentObj &&
                      ReadAny(box + kBoxItem, &item) && item && item < 0x10000 && Place(box + game::kActorPlace, at);
    const std::uint64_t result = g_realTakeBox(box, taker);
    if (ours) Own(kItem, static_cast<std::uint16_t>(item), at);
    return result;
}

// The game throws a new box in a random direction: the same one in both games for the same drop, so that it lands in the
// same place. The game's own random numbers go on as if it had not been asked.
std::uintptr_t ThrowBox(int item, const float* place) {
    auto* random = reinterpret_cast<std::uint32_t*>(ExeBase() + kRandom);
    const std::uint32_t was = *random;
    std::uint32_t h = 2166136261u;
    const auto mix = [&h](int v) { h = (h ^ static_cast<std::uint32_t>(v)) * 16777619u; };
    mix(item);
    mix(ReadExe<std::uint16_t>(game::kNow));
    *random = h | 1;
    const std::uintptr_t box = g_realDropItem(item, place);
    *random = was * 0x10DCDu;
    return box;
}

std::uintptr_t __fastcall HookDropItem(int item, const float* place) {
    PeerPose peer;
    if (g_giving || !place || item <= 0 || item >= 0x10000 || !CoopActive() || !AvatarLinkPeerNow(peer)) return g_realDropItem(item, place);
    WatchPeer();
    const ULONGLONG now = GetTickCount64();
    while (g_theirs.n && now - g_theirs.e[0].when > kSameDeathMs) g_theirs.Remove(0);
    Entry e {0, kDrop, ReadExe<std::uint8_t>(game::kNow), ReadExe<std::uint8_t>(game::kNow + 1), static_cast<std::uint16_t>(item),
             {place[0], place[1], place[2]}, now};
    if (const int i = g_theirs.Find(e); i >= 0) {
        if (LogMore()) Log("pickups: our roll of item 0x%X is the other game's drop #%u: one box", item, g_theirs.e[i].seq);
        g_theirs.Remove(i);
        return 0;
    }
    const std::uintptr_t box = ThrowBox(item, place);
    if (!box) return 0;
    Tell(e);
    if (LogMore()) Log("pickups: item 0x%X dropped here (#%u): told the other game", item, e.seq);
    return box;
}

// The nearest one on our floor of what the other player took, free and in reach; 0 = none. landing: it is an item box
// that only just appeared, which the game lets nobody take yet.
std::uintptr_t Twin(const Entry& e, bool* landing = nullptr) {
    std::uintptr_t best = 0;
    float bestD = kTwinReach;
    const auto look = [&](std::uintptr_t it, std::uintptr_t place) {
        float p[3];
        if (!Place(place, p)) return;
        const float d = std::sqrt((p[0] - e.at[0]) * (p[0] - e.at[0]) + (p[2] - e.at[2]) * (p[2] - e.at[2]));
        if (d < bestD) best = it, bestD = d;
    };
    if (e.kind == kMunny) {
        std::uintptr_t manager = 0, pool = 0, it = 0;
        if (!ReadAny(ExeBase() + kPrizeManager, &manager) || !manager || !ReadAny(manager + kPool, &pool) || !pool ||
            !ReadAny(pool + kPoolFirst, &it))
            return 0;
        for (int guard = 0; it && guard < 512; ++guard) {
            std::uint32_t flags = 0, next = 0;
            std::uintptr_t taker = 1;
            std::uint8_t type = 0;
            if (!ReadAny(it + kFlags, &flags) || !ReadAny(it + kTaker, &taker) || !ReadAny(it + kNext, &next) || !ReadAny(it + kType, &type))
                break;
            // One still flying out of the enemy (bit 0 not set yet) is as good.
            if (!taker && type == e.what) look(it, it);
            it = DecodeHandle(next);
        }
        return best;
    }
    std::uintptr_t a = 0, row = 0;
    std::uint32_t next = 0, id = 0, flags = 0, item = 0;
    ReadAny(ExeBase() + game::kListHead, &a);
    for (int guard = 0; a && guard < 512; ++guard, a = ReadAny(a + game::kNextActor, &next) ? DecodeHandle(next) : 0) {
        std::uint32_t kind = 0;
        if (!ReadAny(a + kActorKind, &kind) || !(kind & kIsBox) || !ReadAny(a + game::kObjRow, &row) || !row || !ReadAny(row, &id) ||
            id == kPresentObj || !ReadAny(a + kBoxItem, &item) || item != e.what || !ReadAny(a + kBoxFlags, &flags) || (flags & 4))
            continue;
        if (!reinterpret_cast<bool(__fastcall*)(std::uintptr_t)>(ExeBase() + kBoxPickable)(a)) {
            float p[3];
            if (landing && Place(a + game::kActorPlace, p) && std::hypot(p[0] - e.at[0], p[2] - e.at[2]) < kTwinReach) *landing = true;
            continue;
        }
        look(a, a + game::kActorPlace);
    }
    return best;
}

void ShowMunny(int n) {
    __try {
        if (ReadExe<std::uintptr_t>(kMunnyCounter)) reinterpret_cast<void(__fastcall*)(int)>(ExeBase() + kMunnyShow)(n);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        static int logged = 0;
        if (logged++ < 5) Log("pickups: the munny counter wasn't ready: %d munny added without it", n);
    }
}

// The game's own small OBTAINED line for a pickup, with whose it was: "Hi-Potion (their name)". The game's copy has room
// for kLineBytes, its end included (one more letter runs into the next line's sprite and crashes the game, bench
// 2026-12-30): the name is cut to fit. The box is made for item names alone: past kLineLetters the letters get narrower
// (the text's own width code).
constexpr int kLineBytes = 32, kLineLetters = 19;
void SayObtained(int item) {
    if (!g_textOn) return;
    const auto* in = reinterpret_cast<const std::uint8_t*(__fastcall*)(int, int)>(ExeBase() + kItemLine)(item, -1);
    if (!in) return;
    std::uint8_t text[kLineBytes];
    int k = 0;
    if (*in == 0x09) text[0] = in[0], text[1] = in[1], in += 2, k = 2;  // the item's icon
    const int width = k + 1, first = k + 2;
    text[k++] = 0x0B, text[k++] = 100;
    while (*in && k < kLineBytes - 1) text[k++] = *in++;
    text[k] = 0;
    if (const int room = kLineBytes - 1 - k - 3; room >= 3) {  // " (" and ")"
        char name[32], who[36];
        std::snprintf(name, sizeof(name), "%.*s", room, NoticePeerName());
        for (std::size_t n = std::strlen(name); n && name[n - 1] == ' ';) name[--n] = 0;
        std::snprintf(who, sizeof(who), " (%s)", name);
        LinkMenuEncode(who, text + k, static_cast<std::size_t>(kLineBytes - k));
        k += static_cast<int>(std::strlen(who));
    }
    if (const int letters = k - first; letters > kLineLetters) text[width] = static_cast<std::uint8_t>(kLineLetters * 100 / letters);
    reinterpret_cast<void(__fastcall*)(const std::uint8_t*)>(ExeBase() + kObtained)(text);
}

void Pay(const Entry& e, std::uintptr_t player) {
    const bool here = e.world == ReadExe<std::uint8_t>(game::kNow) && e.room == ReadExe<std::uint8_t>(game::kNow + 1);
    const std::uintptr_t twin = here ? Twin(e) : 0;
    const std::uintptr_t copy = PuppetCloneActor(), to = copy ? copy : player;
    if (e.kind == kMunny) {
        const int n = MunnyOf(e.what);
        if (n <= 0) return;
        const std::int32_t before = ReadExe<std::int32_t>(game::kSave + 0x2440);
        if (twin) reinterpret_cast<void(__fastcall*)(std::uintptr_t, std::uintptr_t, int)>(ExeBase() + kFlyTo)(twin, to, 0);
        reinterpret_cast<int(__fastcall*)(int)>(ExeBase() + kMunnyAdd)(n);  // first: nothing after it can lose the munny
        ShowMunny(n);
        if (LogMore())
            Log("pickups: the other player took %d munny (#%u)%s: ours %d -> %d", n, e.seq, twin ? ", its twin on our floor went too" : "",
                before, ReadExe<std::int32_t>(game::kSave + 0x2440));
        return;
    }
    bool added = true;
    if (twin) {  // our own one of the same drop: the game's pickup, for our player
        g_giving = true;
        g_realTakeBox(twin, player);
        g_giving = false;
        if (g_textOn) *reinterpret_cast<std::uint32_t*>(twin + kBoxItem) = 0;  // given: 0 = it says no line of its own
    } else {
        added = StorySyncAddToBag(e.what);
    }
    if (added) SayObtained(e.what);
    if (LogMore())
        Log("pickups: the other player took item 0x%X (#%u): %s", e.what, e.seq,
            twin ? "its twin on our floor is ours" : added ? "one for us" : "no room for one here");
}

// The other game's drop, on our floor too.
void MakeDrop(const Entry& e) {
    if (e.world != ReadExe<std::uint8_t>(game::kNow) || e.room != ReadExe<std::uint8_t>(game::kNow + 1) ||
        GetTickCount64() - e.when > kDropLateMs)
        return;
    const float at[4] {e.at[0], e.at[1], e.at[2], 1.0f};
    const std::uintptr_t box = ThrowBox(e.what, at);
    if (LogMore()) Log("pickups: item 0x%X dropped in the other game (#%u): %s", e.what, e.seq, box ? "here too" : "no room for its box here");
}

void DebugDropNow(int what, std::uintptr_t player) {
    float at[4] {0, 0, 0, 1};
    for (int i = 0; i < 3; ++i) ReadAny(player + game::kActorPlace + 4 * i, &at[i]);
    at[0] += 500.0f;
    if (what & 0x10000)
        reinterpret_cast<std::uintptr_t(__fastcall*)(int, const float*)>(ExeBase() + kDropItem)(what & 0xFFFF, at);
    else
        reinterpret_cast<void(__fastcall*)(const float*, int, int)>(ExeBase() + kDropPrizes)(at, what & 0xFF, (what >> 8) & 0xFF);
    Log("pickups: debug drop 0x%X at %.0f %.0f %.0f", what, at[0], at[1], at[2]);
}
int g_debugDrop = 0;

}  // namespace

void PickupShareInit(bool) {
    if (EnvInt("KH2COOP_SHARE_PICKUPS", 1) != 1) return Log("pickups: each player keeps their own (SHARE_PICKUPS=0)");
    const auto is = [](std::uintptr_t rva, const void* bytes, std::size_t n) {
        return std::memcmp(reinterpret_cast<const void*>(ExeBase() + rva), bytes, n) == 0;
    };
    if (!is(kFlyTo, kFlyToBytes, sizeof(kFlyToBytes)) || !is(kMunnyAdd, kMunnyAddBytes, sizeof(kMunnyAddBytes)) ||
        !is(kMunnyShow, kMunnyShowBytes, sizeof(kMunnyShowBytes)))
        return Log("pickups: the game's munny code isn't the expected one: each player keeps their own");
    g_textOn = is(kItemLine, kItemLineBytes, sizeof(kItemLineBytes)) && is(kObtained, kObtainedBytes, sizeof(kObtainedBytes));
    g_on = HookFunction(kPrizeTake, kPrizeTakeBytes, sizeof(kPrizeTakeBytes), reinterpret_cast<void*>(HookPrizeTake),
                        reinterpret_cast<void**>(&g_realPrizeTake), "a prize's take (shared munny)") &&
           HookFunction(kTakeBox, kTakeBoxBytes, sizeof(kTakeBoxBytes), reinterpret_cast<void*>(HookTakeBox),
                        reinterpret_cast<void**>(&g_realTakeBox), "an item box's take (shared items)") &&
           HookFunction(kDropItem, kDropItemBytes, sizeof(kDropItemBytes), reinterpret_cast<void*>(HookDropItem),
                        reinterpret_cast<void**>(&g_realDropItem), "an enemy's item drop (on both floors)");
    if (g_on) Log("pickups: munny and dropped items go to both players, item drops lie in both games");
}

void PickupShareFrame() {
    if (!g_on) return;
    if (!CoopActive()) {
        g_waiting.n = g_unheard.n = g_theirs.n = 0;
        return;
    }
    WatchPeer();
    const ULONGLONG now = GetTickCount64();
    while (g_unheard.n && now - g_unheard.e[0].when > kCrossedMs) g_unheard.Remove(0);
    // In the field alone, as the INFORMATION bar (notices.cpp): the munny counter is only half built on the frame a menu
    // closes (a pickup was lost there, bench 2026-12-30), and a shop's purchase is told by munny and bag changes.
    static int steady = 0;
    const bool field = ReadExe<std::uint8_t>(game::kInField) != 0 && ReadExe<std::uint8_t>(game::kNow) < 0x13 &&
                       ReadExe<std::int32_t>(game::kSceneState) != 3 && ReadExe<std::uint8_t>(game::kOpenMenu) == 0xFF &&
                       ReadExe<std::uint8_t>(game::kMenuBusy) == 0;
    steady = field ? steady + 1 : 0;
    std::uintptr_t player = 0;
    if ((!g_waiting.n && !g_debugDrop) || steady < kSteadyFrames || !ReadAny(ExeBase() + game::kPlayerPtr, &player) || !player ||
        !reinterpret_cast<bool(__fastcall*)(std::uintptr_t)>(ExeBase() + game::kIsActorValid)(player))
        return;
    __try {
        if (g_debugDrop) {
            const int what = g_debugDrop;
            g_debugDrop = 0;
            DebugDropNow(what, player);
        }
        while (g_waiting.n) {
            const Entry e = g_waiting.e[0];
            bool landing = false;
            if (e.kind == kItem && e.held < kLandFrames && e.world == ReadExe<std::uint8_t>(game::kNow) &&
                e.room == ReadExe<std::uint8_t>(game::kNow + 1) && !Twin(e, &landing) && landing) {
                ++g_waiting.e[0].held;
                break;
            }
            g_waiting.Remove(0);  // first: one that fails isn't tried again
            if (e.kind == kDrop) MakeDrop(e);
            else Pay(e, player);
        }
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        g_giving = false;
        static int logged = 0;
        if (logged++ < 5) Log("pickups: exception while paying our player");
    }
}

void PickupShareOnPacket(const char* buf, int n) {
    Packet p;
    if (!g_on || !CoopActive() || n != static_cast<int>(sizeof(p))) return;
    std::memcpy(&p, buf, sizeof(p));
    if (!std::isfinite(p.at[0]) || !std::isfinite(p.at[1]) || !std::isfinite(p.at[2])) return;
    if (p.build != AvatarLinkBuild() || p.kind < kMunny || p.kind > kDrop || !p.what) return;
    WatchPeer();
    g_heard = p.seq;
    for (int i = 0; i < g_unheard.n;)
        if (g_unheard.e[i].seq <= p.seen) g_unheard.Remove(i);
        else ++i;
    const Entry e {p.seq, p.kind, p.world, p.room, p.what, {p.at[0], p.at[1], p.at[2]}, GetTickCount64()};
    if (const int i = g_unheard.Find(e); i >= 0) {
        if (LogMore()) Log("pickups: the other game's #%u and our #%u crossed: the same drop, both have theirs", p.seq, g_unheard.e[i].seq);
        g_unheard.Remove(i);
        return;
    }
    if (e.kind == kDrop) {
        g_theirs.Add(e);
    } else if (e.kind == kItem) {  // taken before we made its box: only paid
        Entry box = e;
        box.kind = kDrop;
        if (const int i = g_waiting.Find(box); i >= 0) g_waiting.Remove(i);
    }
    g_waiting.Add(e);
}

void PickupShareDebugDrop(int what) { g_debugDrop = what; }

}  // namespace kh2coop
