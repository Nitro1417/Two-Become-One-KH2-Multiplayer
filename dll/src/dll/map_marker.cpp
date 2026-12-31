// The other player on the room map (the user, 2026-12-31: 'i want to see my friends keyblade symbol on the map like mine
// has'). Two Become One; GPL-3.0.
//
// The game's map (class at exe+0x5B2340, its draw exe+0x179FE0) ends with one small turned sprite, the player's Keyblade:
// its place from the player's (exe+0x3B5B40) times the map's scale, its angle from his facing (exe+0x3B56E0). A sprite's
// draw writes it out at once, so after the game's own draw the same sprite goes once more at our copy of the other player,
// in a light blue to tell the two apart. Beyond the window's edge it stays at the edge, on the side they are.

#include "map_marker.hpp"

#include <windows.h>

#include <cmath>
#include <cstdint>

#include "common.hpp"
#include "game.hpp"
#include "puppet.hpp"

namespace kh2coop {
namespace {

constexpr std::uintptr_t kMapDraw = 0x179FE0;
constexpr std::uint8_t kMapDrawBytes[] = {0x40, 0x55, 0x48, 0x81, 0xEC, 0x90, 0x00, 0x00, 0x00, 0x80, 0xB9, 0xE4, 0x0B, 0x00, 0x00, 0x00};
constexpr std::uintptr_t kActorPlace = 0x3B5B40, kActorFacing = 0x3B56E0, kPlayerActor = 0x2A105D0;
// From the map object
constexpr std::uintptr_t kMarker = 0x190, kZoom = 0xBC0, kUnits = 0xBC4, kSlide = 0xBE0;
// From the marker sprite: s16 x, y, u8 r, g, b, a; its angle; draw = slot 1 of its table
constexpr std::uintptr_t kX = 0x0C, kY = 0x0E, kColour = 0x14, kAngle = 0x110;
constexpr int kMiddleX = 0x1C0, kMiddleY = 0x40, kHalf = 0x2A;  // the window's middle; half of it less the marker's edge
constexpr std::int16_t kUnset = 0x7FFF;

using PFN_MapDraw = void(__fastcall*)(std::uintptr_t);
PFN_MapDraw g_realMapDraw = nullptr;

int Clamp(int v, int middle) { return v < middle - kHalf ? middle - kHalf : v > middle + kHalf ? middle + kHalf : v; }

void DrawFriend(std::uintptr_t map) {
    auto* sprite = reinterpret_cast<std::uint8_t*>(map + kMarker);
    auto* x = reinterpret_cast<std::int16_t*>(sprite + kX);
    auto* y = reinterpret_cast<std::int16_t*>(sprite + kY);
    if (*x == kUnset) return;  // the game drew no map this frame
    const std::uintptr_t friendActor = PuppetCopyDrawn();
    const std::uintptr_t player = *reinterpret_cast<const std::uintptr_t*>(ExeBase() + kPlayerActor);
    const float units = *reinterpret_cast<const float*>(map + kUnits);
    if (!friendActor || !player || friendActor == player || !PuppetPeerHere() || !(units > 0.0f)) return;
    const float scale = *reinterpret_cast<const float*>(map + kZoom) / units;
    const auto place = reinterpret_cast<const float*(__fastcall*)(std::uintptr_t)>(ExeBase() + kActorPlace);
    const float* ours = place(player);
    const float* theirs = place(friendActor);
    const float dx = (theirs[0] - ours[0]) * scale, dy = (ours[2] - theirs[2]) * scale;
    if (!std::isfinite(dx) || !std::isfinite(dy) || std::fabs(dx) > 10000.0f || std::fabs(dy) > 10000.0f) return;
    const int middle = kMiddleX + *reinterpret_cast<const std::int32_t*>(map + kSlide);
    *x = static_cast<std::int16_t>(Clamp(*x + static_cast<int>(dx), middle));
    *y = static_cast<std::int16_t>(Clamp(*y + static_cast<int>(dy), kMiddleY));
    alignas(16) float facing[4] = {};
    const float* f = reinterpret_cast<const float*(__fastcall*)(std::uintptr_t, float*)>(ExeBase() + kActorFacing)(
        friendActor, facing);
    *reinterpret_cast<float*>(sprite + kAngle) = std::atan2(f[0], f[2]);
    sprite[kColour] = 0x48, sprite[kColour + 1] = 0x78, sprite[kColour + 2] = 0x80;  // 0x80 = as it is; the game sets it anew
    (*reinterpret_cast<void(__fastcall***)(void*)>(sprite))[1](sprite);
    static bool logged = false;
    if (!logged) Log("map marker: the other player's Keyblade drawn on the map, %d, %d from its middle", *x - middle, *y - kMiddleY);
    logged = true;
}

void __fastcall HookMapDraw(std::uintptr_t map) {
    if (map) *reinterpret_cast<std::int16_t*>(map + kMarker + kX) = kUnset;
    g_realMapDraw(map);
    static int faults = 0;
    if (!map || faults >= 3) return;
    __try {
        DrawFriend(map);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        ++faults;
        Log("map marker: drawing the other player's faulted (%d of 3, then off)", faults);
    }
}

}  // namespace

void MapMarkerInit() {
    if (EnvInt("KH2COOP_MAP_MARKER", 1) != 1) return;
    HookFunction(kMapDraw, kMapDrawBytes, sizeof(kMapDrawBytes), reinterpret_cast<void*>(HookMapDraw),
                 reinterpret_cast<void**>(&g_realMapDraw), "room map draw (the other player's marker)");
}

}  // namespace kh2coop
