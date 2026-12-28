// Free exploring (Two Become One; not in TCM-Murray's KH2 Coop). GPL-3.0.
//
// Both players go where they like, in any world (follow.cpp: FREE_ROAM=1 lets our own doors through and stops the
// friend's auto-follow; story_sync.cpp: story either player makes reaches the other's save). Here:
//   - when a story cutscene starts in our game while the other player is in another room, the other game is told
//     ("KH2w" kind 1: our room and its programs) and shows in its INFORMATION bar
//     "<name> is at a story event: press F6 to join"; F6 within 60 s loads that room, in that version.
//   - F6 at any other time loads the other player's current room ("meet up").
// The other player's room comes from its avatar packets (FreeRoamOnPeerLocation, both PCs).

#include "free_roam.hpp"

#include <windows.h>

#include <cstdint>
#include <cstring>

#include "avatar_link.hpp"
#include "common.hpp"
#include "follow.hpp"
#include "game.hpp"
#include "link_menu.hpp"
#include "link_watch.hpp"

namespace kh2coop {
namespace {

constexpr std::uint32_t kMagic = 0x7732484B;  // "KH2w"
constexpr ULONGLONG kOfferMs = 60000;

#pragma pack(push, 1)
struct EventPacket {
    std::uint32_t magic;
    std::uint8_t kind;  // 1: a story event started in the sender's game
    std::uint8_t world, room, door;
    std::uint16_t programs[3];
};
#pragma pack(pop)

struct Place {
    std::uint8_t world = 0xFF, room = 0xFF, door = 0;
    std::uint16_t programs[3] = {0xFFFF, 0xFFFF, 0xFFFF};
};

using PFN_InfoBar = void(__fastcall*)(const std::uint8_t*);
PFN_InfoBar g_infoBar = nullptr;
bool g_on = false, g_host = false;
Place g_peer, g_offer;
ULONGLONG g_offerAt = 0;
bool g_offerShown = true;
bool g_inScene = false, g_f6Down = false;
HWND g_game = nullptr;

BOOL CALLBACK FindGame(HWND hwnd, LPARAM) {
    DWORD pid = 0;
    GetWindowThreadProcessId(hwnd, &pid);
    if (pid != GetCurrentProcessId() || !IsWindowVisible(hwnd) || GetWindow(hwnd, GW_OWNER)) return TRUE;
    g_game = hwnd;
    return FALSE;
}

bool Front() {
    if (!g_game || !IsWindow(g_game)) {
        g_game = nullptr;
        EnumWindows(FindGame, 0);
    }
    return g_game && static_cast<HWND>(RealForegroundWindow()) == g_game;
}

Place Ours() {
    Place p;
    p.world = ReadExe<std::uint8_t>(game::kNow);
    p.room = ReadExe<std::uint8_t>(game::kNow + 1);
    p.door = ReadExe<std::uint8_t>(game::kNow + 2);
    for (int i = 0; i < 3; ++i) p.programs[i] = ReadExe<std::uint16_t>(game::kNow + 4 + 2 * i);
    return p;
}

bool InField() { return ReadExe<std::uint8_t>(game::kInField) != 0 && ReadExe<std::uint8_t>(game::kNow) < 0x13; }

bool Apart() {
    Place o = Ours();
    return g_peer.world != 0xFF && (g_peer.world != o.world || g_peer.room != o.room);
}

void Say(const char* text) {
    static std::uint8_t buf[96];
    if (!g_infoBar) return;
    LinkMenuEncode(text, buf, sizeof(buf));
    g_infoBar(buf);
}

void Join() {
    const bool offer = g_offerAt && GetTickCount64() - g_offerAt < kOfferMs;
    const Place to = offer ? g_offer : g_peer;
    if (to.world == 0xFF) {
        Log("free roam: F6: the other player's room isn't known yet");
        return;
    }
    Place o = Ours();
    if (to.world == o.world && to.room == o.room) {
        Log("free roam: F6: we're in the other player's room already");
        return;
    }
    const char* why = nullptr;
    if (FollowGoTo(to.world, to.room, to.door, to.programs, &why)) {
        Log("free roam: F6: joining the other player%s in 0x%02X/0x%02X", offer ? " at its story event" : "", to.world,
            to.room);
        g_offerAt = 0;
    } else {
        Log("free roam: F6: can't join now: %s", why ? why : "?");
        Say("You can't travel right now.");
    }
}

}  // namespace

void FreeRoamInit(bool host) {
    g_host = host;
    g_on = EnvInt("KH2COOP_FREE_ROAM", 1) == 1;
    if (!g_on) {
        Log("free roam: off (FREE_ROAM=0): the friend follows the host's rooms");
        return;
    }
    if (std::memcmp(reinterpret_cast<const void*>(ExeBase() + game::kInfoBar), "\x40\x53\x48\x83\xEC\x20", 6) == 0)
        g_infoBar = reinterpret_cast<PFN_InfoBar>(ExeBase() + game::kInfoBar);
    Log("free roam: on: both players explore on their own; story events offer F6 to the other player; F6 meets up");
}

void FreeRoamOnPeerLocation(std::uint8_t world, std::uint8_t room, std::uint8_t door, const std::uint16_t programs[3]) {
    if (!g_on || world == 0xFF) return;
    g_peer.world = world;
    g_peer.room = room;
    g_peer.door = door;
    std::memcpy(g_peer.programs, programs, sizeof(g_peer.programs));
}

void FreeRoamOnPacket(const char* buf, int n) {
    if (!g_on || n != static_cast<int>(sizeof(EventPacket))) return;
    EventPacket p;
    std::memcpy(&p, buf, sizeof(p));
    if (p.kind != 1) return;
    g_offer.world = p.world;
    g_offer.room = p.room;
    g_offer.door = p.door;
    std::memcpy(g_offer.programs, p.programs, sizeof(g_offer.programs));
    g_offerAt = GetTickCount64();
    g_offerShown = false;
    Log("free roam: the other player is at a story event in 0x%02X/0x%02X (programs %u/%u/%u): F6 joins for %llu s",
        p.world, p.room, p.programs[0], p.programs[1], p.programs[2], kOfferMs / 1000);
}

void FreeRoamFrame() {
    if (!g_on || !CoopActive()) return;
    __try {
        const bool scene = ReadExe<std::int32_t>(game::kSceneState) == 3;
        if (scene && !g_inScene && Apart() && !LinkLost()) {
            Place o = Ours();
            EventPacket p {kMagic, 1, o.world, o.room, o.door, {o.programs[0], o.programs[1], o.programs[2]}};
            AvatarLinkSendRaw(&p, sizeof(p));
            Log("free roam: a story event started here (0x%02X/0x%02X) with the other player elsewhere: offered to it",
                o.world, o.room);
        }
        g_inScene = scene;
        if (!g_offerShown && InField() && !scene) {
            g_offerShown = true;
            if (Apart())
                Say(g_host ? "Roxas is at a story event: press F6 to join." : "Sora is at a story event: press F6 to join.");
        }
        const bool f6 = Front() && (GetAsyncKeyState(VK_F6) & 0x8000) != 0;
        if (f6 && !g_f6Down && InField() && !LinkLost()) Join();
        g_f6Down = f6;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        static int logged = 0;
        if (logged++ < 5) Log("free roam: exception in the frame update");
    }
}

}  // namespace kh2coop
