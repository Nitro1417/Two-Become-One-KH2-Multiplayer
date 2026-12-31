// The IN MENU bubble (Two Become One; not in TCM-Murray's KH2 Coop; asked for 2026-12-30). GPL-3.0.
//
// Each player's Start menu is their own: the other game goes on, and their Sora only stands there. A small speech bubble
// over his head says why, for as long as their menu is open. It is one of the game's own 2D sprites that stay at a point
// in the world (dk::Sprite3D, as the lock-on marks are), made of the field HUD's own picture: the balloon its "!" uses and
// its italic letters (the same spot in every world's file). It goes with the HUD, as those marks do.

#include "menu_tag.hpp"

#include <windows.h>

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>

#include "common.hpp"
#include "game.hpp"
#include "pause_sync.hpp"
#include "puppet.hpp"

namespace kh2coop {
namespace {

constexpr int kSettleFrames = 12;  // their menu open this long before the bubble shows
constexpr int kPopFrames = 8;

constexpr std::uintptr_t kMarksBuild = 0x17C1E0;  // makes the lock-on marks' pool and their image, with the field's HUD
constexpr std::uint8_t kMarksBuildBytes[] = {0x40, 0x53, 0x56, 0x48, 0x83, 0xEC, 0x38};
constexpr std::uintptr_t kMarksFree = 0x17C090;   // takes them down
constexpr std::uint8_t kMarksFreeBytes[] = {0x40, 0x56, 0x48, 0x83, 0xEC, 0x30, 0x48, 0x8B, 0x0D};
constexpr std::uintptr_t kMarksImage = 0xABE898;  // ptr: the pool's dk::SpriteImage (the field picture), its image at +0x20
constexpr std::uintptr_t kSprite3DVtable = 0x5B24C0;
constexpr std::uintptr_t kSpriteSetup = 0x16A900;  // (sprite, priority, sequence, image, animation group, layer, x)
constexpr std::uint8_t kSpriteSetupBytes[] = {0x48, 0x89, 0x5C, 0x24, 0x08, 0x48, 0x89, 0x6C, 0x24, 0x10};
constexpr int kMarksLayer = 0x11, kPriority = 0xF90;  // the marks' own are 0xFA0 on
constexpr std::uint32_t kHidden = 0x40;               // at +0x10
constexpr std::uintptr_t kOffsetY = 0x1CC, kScale = 0x1D0, kPoint = 0x1F8;  // i32, f32, vec4 in the world

// A sequence (SEQD) of one still picture that loops: read in place, so it lives here.
struct Uv { std::int32_t palette, l, t, r, b; float move[2]; std::uint32_t colour[4]; };  // colour: 0xAABBGGRR, 0x80 = as is
struct Part { std::int32_t l, t, r, b, sprite; };
struct Anim {
    std::uint32_t flags;
    std::int16_t group, texture;
    std::int32_t start, end, move[8];
    float turn[6], scale[6], rest[8];
    std::uint32_t blend[2], colour[2];
};
struct AnimGroup { std::uint16_t first, count, loop, pad; std::int32_t loopStart, loopEnd, unknown[5]; };
static_assert(sizeof(Uv) == 0x2C && sizeof(Part) == 0x14 && sizeof(Anim) == 0x90 && sizeof(AnimGroup) == 0x24);
// The letters lean and stand close: each is cut in slices that follow its lean, so none loses a corner or shows its
// neighbour's (whole texels only, the HD picture has 4 pixels in each).
constexpr int kSlices = 5, kLetters = 6, kPieces = 2 + kLetters * kSlices;
constexpr int kSliceTop[kSlices + 1] = {0, 2, 4, 5, 7, 9};
constexpr int kFine = 16;  // the picture is laid out this much finer than the HUD's units, and scaled back
struct Letter {
    int left, top;            // on the picture: its left in HD pixels, its top in texels
    int x, y, advance;        // its word's place in the balloon, and how far into the word it stands (HD pixels)
    int from[kSlices], to[kSlices];
};
constexpr Letter kWord[kLetters] = {
    {185, 64, 20, 8, 0, {48, 47, 47, 46, 46}, {52, 52, 51, 51, 50}},   // I
    {202, 64, 20, 8, 17, {52, 51, 51, 51, 50}, {60, 60, 59, 59, 59}},  // N
    {317, 64, 8, 22, 0, {81, 80, 80, 79, 79}, {88, 88, 88, 88, 87}},   // M
    {296, 84, 8, 22, 33, {75, 75, 75, 74, 74}, {83, 83, 82, 82, 82}},  // E
    {202, 64, 8, 22, 66, {52, 51, 51, 51, 50}, {60, 60, 59, 59, 59}},  // N
    {349, 64, 8, 22, 99, {89, 88, 88, 87, 87}, {97, 97, 96, 96, 96}},  // U
};
struct Sequence {
    std::uint32_t head[12];
    Uv uv[kPieces];
    Part part[kPieces];
    std::uint16_t group[2];
    Anim anim;
    AnimGroup animGroup;
};
alignas(16) Sequence g_seq;
alignas(16) std::uint8_t g_sprite[0x220];
bool g_built = false;
int g_logs = 0;

void MakeSequence() {
    constexpr std::uint32_t kBlue = 0x80963418, kWhite = 0x80FAFAFA, kShade = 0x40000000;
    std::memset(&g_seq, 0, sizeof(g_seq));
    const std::uint32_t head[12] = {0x44514553, 0x160, kPieces, offsetof(Sequence, uv), kPieces, offsetof(Sequence, part),
                                    1, offsetof(Sequence, group), 1, offsetof(Sequence, anim), 1, offsetof(Sequence, animGroup)};
    std::memcpy(g_seq.head, head, sizeof(head));
    int n = 0;
    auto add = [&n](int l, int t, int r, int b, std::uint32_t colour, int x0, int y0, int x1, int y1) {
        // Its tail's tip is the point over the head.
        constexpr int kLeft = -18 * kFine, kTop = -57 * kFine;
        g_seq.uv[n] = {0, l, t, r, b, {0, 0}, {colour, colour, colour, colour}};
        g_seq.part[n] = {kLeft + x0, kTop + y0, kLeft + x1, kTop + y1, n};
        ++n;
    };
    constexpr int kSize = 56 * kFine;
    add(129, 1, 185, 57, kShade, 2 * kFine, 3 * kFine, 2 * kFine + kSize, 3 * kFine + kSize);
    add(129, 1, 185, 57, kBlue, 0, 0, kSize, kSize);
    for (const Letter& c : kWord)
        for (int i = 0; i < kSlices; ++i) {  // drawn 1.25 times its size
            const auto x = [&c](int texel) { return c.x * kFine + (texel * 4 - c.left + c.advance) * kFine * 5 / 16; };
            const auto y = [&c](int row) { return c.y * kFine + kSliceTop[row] * kFine * 5 / 4; };
            add(c.from[i], c.top + kSliceTop[i], c.to[i], c.top + kSliceTop[i + 1], kWhite, x(c.from[i]), y(i), x(c.to[i]), y(i + 1));
        }
    g_seq.group[1] = kPieces;
    g_seq.anim.flags = 0x6B71;  // a still one, as the field HUD's own first ones
    g_seq.anim.end = 9;
    for (float& s : g_seq.anim.scale) s = 1.0f;
    g_seq.anim.colour[0] = g_seq.anim.colour[1] = 0x80808080;
    g_seq.animGroup.count = 1;
}

using PFN_Void = void(__fastcall*)();
PFN_Void g_realMarksBuild = nullptr, g_realMarksFree = nullptr;

template <typename T>
T& Field(std::uintptr_t offset) { return *reinterpret_cast<T*>(g_sprite + offset); }

void Show(bool on) {
    if (on) Field<std::uint32_t>(0x10) &= ~kHidden;
    else Field<std::uint32_t>(0x10) |= kHidden;
}

void __fastcall HookMarksBuild() {
    g_realMarksBuild();
    g_built = false;
    __try {
        const std::uintptr_t exe = ExeBase();
        const auto image = *reinterpret_cast<const std::uintptr_t*>(exe + kMarksImage);
        if (!image) return;
        MakeSequence();
        std::memset(g_sprite, 0, sizeof(g_sprite));
        reinterpret_cast<void(__fastcall*)(void*)>(exe + game::kSpriteSeqNew)(g_sprite + 0x20);
        Field<std::uintptr_t>(0) = exe + kSprite3DVtable;
        Field<float>(kPoint + 12) = 1.0f;
        using PFN_Setup = void(__fastcall*)(void*, std::uintptr_t, void*, std::uintptr_t, int, int, int);
        reinterpret_cast<PFN_Setup>(exe + kSpriteSetup)(g_sprite, kPriority, &g_seq, image + 0x20, 0, kMarksLayer, 0);
        Show(false);
        g_built = true;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        Log("menu tag: building the bubble faulted; none in this room");
    }
}

void __fastcall HookMarksFree() {
    if (g_built) {
        g_built = false;
        __try {  // as the game does with its marks: the destructor, no free bit (our memory)
            using PFN_Dtor = void*(__fastcall*)(void*, std::uintptr_t);
            (*reinterpret_cast<PFN_Dtor**>(g_sprite))[3](g_sprite, 0);
        } __except (EXCEPTION_EXECUTE_HANDLER) {
        }
    }
    g_realMarksFree();
}

// Over the head: the body shape of kind 0x10 (the knocked-out stars go there too), else a man's height.
void HeadPoint(std::uintptr_t a, float* out) {
    const std::uintptr_t exe = ExeBase();
    std::memcpy(out, reinterpret_cast<const void*>(a + game::kActorPlace), 12);
    const auto row = reinterpret_cast<std::uintptr_t(__fastcall*)(std::uintptr_t, int, int)>(exe + 0x3B5650)(a, 0x10, -1);
    if (row) {
        alignas(16) float shape[16] = {};
        reinterpret_cast<void(__fastcall*)(void*, std::uintptr_t, std::uintptr_t)>(exe + 0x3C9C00)(shape, a, row);
        std::memcpy(out, shape + 6, 12);
        out[1] += 26.0f;  // that point is above the hair; up is minus
    } else {
        out[1] -= 190.0f;
    }
    out[3] = 1.0f;
}

}  // namespace

void MenuTagInit() {
    if (std::memcmp(reinterpret_cast<const void*>(ExeBase() + kSpriteSetup), kSpriteSetupBytes, sizeof(kSpriteSetupBytes)) != 0) {
        Log("menu tag: off (the sprite set-up isn't where it was)");
        return;
    }
    const bool ok = HookFunctionAlways(kMarksFree, kMarksFreeBytes, sizeof(kMarksFreeBytes), reinterpret_cast<void*>(HookMarksFree),
                                       reinterpret_cast<void**>(&g_realMarksFree), "lock-on marks freed (menu bubble)") &&
                    HookFunctionAlways(kMarksBuild, kMarksBuildBytes, sizeof(kMarksBuildBytes), reinterpret_cast<void*>(HookMarksBuild),
                                       reinterpret_cast<void**>(&g_realMarksBuild), "lock-on marks built (menu bubble)");
    if (!ok) Log("menu tag: off: a hook failed");
}

void MenuTagFrame() {
    static int frames = 0;
    if (!g_built) {
        frames = 0;
        return;
    }
    const std::uintptr_t copy = CoopActive() && PauseSyncPeerInMenu() && PuppetPeerHere() && ReadExe<std::uint32_t>(game::kSceneState) != 3
                                    ? PuppetCopyDrawn() : 0;
    frames = copy ? (std::min)(frames + 1, 1 << 20) : 0;
    const int up = frames - kSettleFrames;
    if (up <= 0) {
        Show(false);
        return;
    }
    __try {
        float at[4];
        HeadPoint(copy, at);
        std::memcpy(&Field<float>(kPoint), at, sizeof(at));
        const float t = (std::min)(1.0f, static_cast<float>(up) / kPopFrames);
        Field<float>(kScale) = 0.6f / kFine * (t < 1.0f ? t * (1.0f + 0.6f * (1.0f - t)) : 1.0f);  // pops up a little past its size
        Field<std::int32_t>(kOffsetY) = static_cast<std::int32_t>(std::lround(1.4 * std::sin(up * 0.07)));
        Show(true);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        Show(false);
    }
    if (up == 1 && g_logs++ < 20)
        Log("menu tag: the other player is in their menu: the bubble is over their head (%.0f above their place)",
            *reinterpret_cast<const float*>(copy + game::kActorPlace + 4) - Field<float>(kPoint + 4));
}

}  // namespace kh2coop
