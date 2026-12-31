// Text of ours in the game's own picture (Two Become One; not in TCM-Murray's KH2 Coop; asked for 2026-12-31). GPL-3.0.
//
// The wait message and the MENU tag were small windows over the game's: nothing shows over a real Fullscreen game, so
// one player sat on a black screen with no word. The game has a plain pair of text functions, the ones its menus' text
// sprites (exe+0x16AE30) use: exe+0x3AED80(ctx, font, text, size, align) measures, exe+0x3AFD90(ctx, x, y, colour)
// draws. They only add to the frame being put together, so ours go in right after the screen's fade (exe+0xABB3B0,
// stepped and drawn by exe+0x156F10 every frame): above the black, with everything the game shows.

#include "screen_text.hpp"

#include <windows.h>

#include <cstring>

#include "common.hpp"
#include "link_menu.hpp"

namespace kh2coop {
namespace {

constexpr std::uintptr_t kFadeStep = 0x156F10;  // (fade object): one frame of it, drawn
constexpr std::uint8_t kFadeStepBytes[] = {0x40, 0x53, 0x48, 0x83, 0xEC, 0x20, 0x48, 0x8B, 0xD9,
                                           0x8B, 0x89, 0x08, 0x01, 0x00, 0x00, 0x85};
constexpr std::uintptr_t kScreenFade = 0xABB3B0;
constexpr std::uintptr_t kTextSetUp = 0x3AED80;
constexpr std::uint8_t kTextSetUpBytes[] = {0x48, 0x89, 0x5C, 0x24, 0x08, 0x48, 0x89, 0x6C, 0x24, 0x10, 0x48, 0x89, 0x74, 0x24, 0x18, 0x57};
constexpr std::uintptr_t kTextDraw = 0x3AFD90;
constexpr std::uint8_t kTextDrawBytes[] = {0x48, 0x8B, 0xC4, 0x48, 0x89, 0x58, 0x10, 0x48, 0x89, 0x70, 0x18, 0x48, 0x89, 0x78, 0x20, 0x55};
constexpr int kMenuFont = 1;  // the menus' (exe+0x300620 gives its sprites this one)
constexpr ULONGLONG kFreshMs = 500;

using PFN_FadeStep = void(__fastcall*)(std::uintptr_t);
using PFN_TextSetUp = void*(__fastcall*)(void*, int, const std::uint8_t*, int, int);
using PFN_TextDraw = void(__fastcall*)(void*, int, int, std::uint32_t);
PFN_FadeStep g_realFadeStep = nullptr;

struct Line {
    char ascii[80];
    std::uint8_t text[160];  // the game's encoding
    int x, y, size, align;
    std::uint32_t colour;    // the game's: A B G R from the top byte
    bool on;
};
Line g_lines[kTextSlots] = {};
bool g_on = false;
int g_faults = 0;
volatile ULONGLONG g_drawnAt = 0;

void DrawAll() {
    alignas(16) std::uint8_t ctx[0x100];  // the game's own callers keep 0x90 for it
    for (const Line& l : g_lines) {
        if (!l.on) continue;
        std::memset(ctx, 0, sizeof(ctx));
        reinterpret_cast<PFN_TextSetUp>(ExeBase() + kTextSetUp)(ctx, kMenuFont, l.text, l.size, l.align);
        reinterpret_cast<PFN_TextDraw>(ExeBase() + kTextDraw)(ctx, l.x, l.y, l.colour);
    }
}

void __fastcall HookFadeStep(std::uintptr_t fade) {
    g_realFadeStep(fade);
    if (!g_on || fade != ExeBase() + kScreenFade) return;
    __try {
        DrawAll();
        g_drawnAt = GetTickCount64();
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        if (++g_faults >= 3) g_on = false;
        Log("screen text: exception drawing%s", g_on ? "" : ": off, windows instead");
    }
}

bool Expected(std::uintptr_t rva, const std::uint8_t* bytes, std::size_t n) {
    return std::memcmp(reinterpret_cast<const void*>(ExeBase() + rva), bytes, n) == 0;
}

}  // namespace

void ScreenTextInit() {
    if (EnvInt("KH2COOP_SCREEN_TEXT", 1) != 1) return;
    g_on = Expected(kTextSetUp, kTextSetUpBytes, sizeof(kTextSetUpBytes)) &&
           Expected(kTextDraw, kTextDrawBytes, sizeof(kTextDrawBytes)) &&
           HookFunction(kFadeStep, kFadeStepBytes, sizeof(kFadeStepBytes), reinterpret_cast<void*>(HookFadeStep),
                        reinterpret_cast<void**>(&g_realFadeStep), "screen fade step (our text in the game's picture)");
    Log("screen text: %s", g_on ? "on: the wait message and the MENU tag are in the game's picture" : "OFF: windows instead");
}

void ScreenTextSet(ScreenTextSlot slot, const char* text, int x, int y, int size, TextAlign align, std::uint32_t rgb) {
    Line& l = g_lines[slot];
    if (std::strncmp(l.ascii, text, sizeof(l.ascii) - 1) != 0) {
        strncpy_s(l.ascii, text, _TRUNCATE);
        LinkMenuEncode(l.ascii, l.text, sizeof(l.text));
    }
    l.x = x, l.y = y, l.size = size, l.align = static_cast<int>(align);
    l.colour = 0xFF000000u | (rgb & 0xFF) << 16 | (rgb & 0xFF00) | (rgb >> 16 & 0xFF);
    l.on = true;
}

void ScreenTextClear(ScreenTextSlot slot) { g_lines[slot].on = false; }

bool ScreenTextWorks() { return g_on && GetTickCount64() - g_drawnAt < kFreshMs; }

}  // namespace kh2coop
