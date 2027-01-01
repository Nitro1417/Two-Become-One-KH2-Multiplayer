// The IN MENU sign (Two Become One; not in TCM-Murray's KH2 Coop; asked for 2026-12-30). GPL-3.0.
//
// Each player's Start menu is their own: the other game goes on, and their Sora only stands there. A small sign
// over his head says why, for as long as their menu is open: a dark pill between two blue clamps with the slanted letters of
// the game's menus, the same sign as in our KH1 mod (the user's pick, 2026-12-31). It is one of the game's own 2D sprites that
// stay at a point in the world (dk::Sprite3D, as the lock-on marks are). The game puts a sprite's corners on whole HUD units,
// 3 or 4 pixels of a 1440p picture, so the corners are ours: where it turns them into the card's (exe+0x197B60), they are
// written over with exact ones, and each edge runs out over about a pixel. It is all filled from a plain spot of the
// field HUD's own picture (inside its "!" balloon, the same in every world's file). It goes with the HUD, as those marks do.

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

constexpr int kSettleFrames = 12;  // their menu open this long before the sign shows
constexpr int kPopFrames = 8;
constexpr float kSizeNear = 0.7f, kSizeFar = 0.45f;  // HUD units to one of the sign's

constexpr std::uintptr_t kMarksBuild = 0x17C1E0;  // makes the lock-on marks' pool and their image, with the field's HUD
constexpr std::uint8_t kMarksBuildBytes[] = {0x40, 0x53, 0x56, 0x48, 0x83, 0xEC, 0x38};
constexpr std::uintptr_t kMarksFree = 0x17C090;   // takes them down
constexpr std::uint8_t kMarksFreeBytes[] = {0x40, 0x56, 0x48, 0x83, 0xEC, 0x30, 0x48, 0x8B, 0x0D};
constexpr std::uintptr_t kMarksImage = 0xABE898;  // ptr: the pool's dk::SpriteImage (the field picture), its image at +0x20
constexpr std::uintptr_t kSprite3DVtable = 0x5B24C0;
constexpr std::uintptr_t kSpriteSetup = 0x16A900;  // (sprite, priority, sequence, image, animation group, layer, x)
constexpr std::uint8_t kSpriteSetupBytes[] = {0x48, 0x89, 0x5C, 0x24, 0x08, 0x48, 0x89, 0x6C, 0x24, 0x10};
constexpr std::uintptr_t kPlayerActor = 0x2A105D0;  // ptr: our own player
constexpr std::uintptr_t kSpriteDraw = 0x16ABC0;   // (sprite)
constexpr std::uintptr_t kCamera = 0xABCD20, kOnPicture = 0x166A20;  // ptr; (point, camera + 0x30) -> x, y (HUD units), depth
constexpr std::uintptr_t kCorners = 0x197B60;      // (a piece of the packet, the card's 4 corners, turned, its own uv)
constexpr std::uint8_t kCornersBytes[] = {0x48, 0x8B, 0xC4, 0x55, 0x53, 0x56, 0x48, 0x8D, 0x68, 0xA1, 0x48, 0x81, 0xEC, 0xB0, 0x00, 0x00, 0x00};
constexpr int kMarksLayer = 0x11, kPriority = 0xF90;  // the marks' own are 0xFA0 on
constexpr std::uint32_t kHidden = 0x40;               // at +0x10
constexpr std::uintptr_t kPoint = 0x1F8;              // vec4 in the world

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
constexpr int kPieces = 400;  // room for the sign's pieces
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

// The sign, in its own units; its tail's tip is (0, 0), the point over the head. Made of pieces with four corners; a corner
// lies on the shape's outline, `out` pixels along the normal from it.
constexpr float kHalf = 48, kHigh = 25, kTail = 7, kTop = -(kHigh + kTail), kLetterHigh = 11, kSlant = 0.32f, kBetween = 0.17f;
struct Point { float x, y; };
struct Corner { Point at, normal; float out; std::uint32_t colour; };
struct Piece { Corner corner[4]; };
Piece g_pieces[kPieces];
int g_count = 0;

struct Shape {  // convex, clockwise as seen on the picture
    Point p[40];
    int n = 0;
    void Add(float x, float y) { p[n++] = {x, y}; }
    // A quarter of a circle round (x, y), from `turn` quarters after straight up.
    void Arc(float x, float y, float r, int turn, int steps = 7) {
        for (int i = 0; i <= steps; ++i) {
            const float a = (turn + static_cast<float>(i) / steps) * 1.5707963f;
            Add(x + r * std::sin(a), y - r * std::cos(a));
        }
    }
    void Round(float half, float top, float bottom, float r) {
        Arc(half - r, top + r, r, 0);
        Arc(half - r, bottom - r, r, 1);
        Arc(-half + r, bottom - r, r, 2);
        Arc(-half + r, top + r, r, 3);
    }
    void Box(float left, float top, float right, float bottom) {
        Add(left, top), Add(right, top), Add(right, bottom), Add(left, bottom);
    }
};

// Full up to half a pixel inside the outline, nothing half a pixel outside it.
template <typename F>
void Fill(const Shape& s, F&& colour) {
    const int n = s.n;
    Corner in[40], out[40];
    for (int i = 0; i < n; ++i) {
        const Point a = s.p[(i + n - 1) % n], b = s.p[i], c = s.p[(i + 1) % n];
        const auto side = [](Point from, Point to) {
            const float x = to.x - from.x, y = to.y - from.y, l = (std::max)(std::sqrt(x * x + y * y), 1e-6f);
            return Point{y / l, -x / l};
        };
        const Point m = side(a, b), k = side(b, c);
        const float by = 1 / (std::max)(1 + m.x * k.x + m.y * k.y, 0.5f);  // both sides move out by the same
        const std::uint32_t full = colour(b.y);
        in[i] = {b, {(m.x + k.x) * by, (m.y + k.y) * by}, -0.5f, full};
        out[i] = {b, in[i].normal, 0.5f, full & 0x00FFFFFF};
    }
    const auto add = [](const Corner& a, const Corner& b, const Corner& c, const Corner& d) {
        if (g_count < kPieces) g_pieces[g_count++] = {{a, b, c, d}};
    };
    for (int i = 1; i + 1 < n; i += 2) add(in[0], in[i], in[i + 1], in[(std::min)(i + 2, n - 1)]);
    for (int i = 0; i < n; ++i) add(in[i], out[i], out[(i + 1) % n], in[(i + 1) % n]);
}

float Wide(char c) { return c == 'I' ? 0.27f : c == 'M' ? 1.16f : c == ' ' ? 0.3f : 0.86f; }

// A letter out of convex parts that reach into each other; in heights of a letter, `left` where it starts.
void Letter(char c, float left) {
    constexpr float t = 0.25f, high = 0.22f, round = 0.3f, in = 0.07f;
    const float w = Wide(c);
    const auto put = [left](const Shape& flat) {
        constexpr float kLetterTop = kTop + (kHigh - kLetterHigh) / 2;
        Shape s = flat;
        for (int i = 0; i < s.n; ++i) s.p[i] = {(left + s.p[i].x + kSlant * (1 - s.p[i].y)) * kLetterHigh, kLetterTop + s.p[i].y * kLetterHigh};
        Fill(s, [](float y) {  // blue above, nearly white below
            const float v = std::clamp((y - kLetterTop) / kLetterHigh, 0.0f, 1.0f);
            const auto mix = [v](int a, int b) { return static_cast<std::uint32_t>(a + (b - a) * v); };
            return 0x80FA0000 | mix(0x83, 0xD3) << 8 | mix(0x4E, 0xB0);
        });
    };
    const auto box = [&put](float l, float top, float r, float bottom) {
        Shape s;
        s.Box(l, top, r, bottom);
        put(s);
    };
    switch (c) {
        case 'I': return box(0, 0, w, 1);
        case 'E':
            box(0, 0, t, 1);
            box(0, 0, w, high);
            box(0, 0.4f, w * 0.88f, 0.6f);
            return box(0, 1 - high, w, 1);
        case 'M': box((w - t * 0.8f) / 2, 0.38f, (w + t * 0.8f) / 2, 1); [[fallthrough]];
        case 'N': {
            box(0, 0, t, 1);
            box(0, 0, w - round + in, high);
            box(w - t, round - in, w, 1);
            Shape s;
            s.Arc(w - round, round, round, 0);
            s.Add(w - t, round), s.Add(w - round, high);
            return put(s);
        }
        case 'U': {
            box(0, 0, t, 1);
            box(0, 1 - high, w - round + in, 1);
            box(w - t, 0, w, 1 - round + in);
            Shape s;
            s.Arc(w - round, 1 - round, round, 1);
            s.Add(w - round, 1 - high), s.Add(w - t, 1 - round);
            return put(s);
        }
    }
}

void MakeSign() {
    g_count = 0;
    const auto blue = [](float) { return 0x80BC562Du; };
    const auto dark = [](float) { return 0x80191211u; };
    Shape s;
    s.Round(kHalf, kTop, kTop + kHigh, 11);
    Fill(s, blue);
    s.n = 0;
    s.Add(-7.5f, -kTail - 0.5f), s.Add(7.5f, -kTail - 0.5f), s.Add(0, 0);
    Fill(s, blue);
    s.n = 0;
    s.Round(kHalf - 5, kTop + 4.5f, kTop + kHigh - 4.5f, 7);  // between the clamps' round insides,
    Fill(s, dark);
    s.n = 0;
    s.Box(-kHalf + 12, kTop + 1.7f, kHalf - 12, kTop + kHigh - 1.7f);  // up to the thin bars,
    Fill(s, dark);
    s.n = 0;
    s.Box(-kHalf, kTop + kHigh / 2 - 0.9f, kHalf, kTop + kHigh / 2 + 0.9f);  // and through the gap on either side
    Fill(s, dark);
    constexpr char kText[] = "IN MENU";
    float wide = kSlant - kBetween;
    for (const char* c = kText; *c; ++c) wide += Wide(*c) + kBetween;
    float left = -wide / 2;
    for (const char* c = kText; *c; ++c) {
        Letter(*c, left);
        left += Wide(*c) + kBetween;
    }
}

void MakeSequence() {
    std::memset(&g_seq, 0, sizeof(g_seq));
    const std::uint32_t head[12] = {0x44514553, 0x160, 0, offsetof(Sequence, uv), 0, offsetof(Sequence, part),
                                    1, offsetof(Sequence, group), 1, offsetof(Sequence, anim), 1, offsetof(Sequence, animGroup)};
    std::memcpy(g_seq.head, head, sizeof(head));
    MakeSign();
    g_seq.head[2] = g_seq.head[4] = static_cast<std::uint32_t>(g_count);
    g_seq.group[1] = static_cast<std::uint16_t>(g_count);
    for (int i = 0; i < g_count; ++i) {
        g_seq.uv[i] = {0, 152, 22, 160, 30, {0, 0}, {0x80808080, 0x80808080, 0x80808080, 0x80808080}};  // the plain spot
        g_seq.part[i] = {-8, -8, 8, 8, i};  // the corners are ours (HookCorners)
    }
    g_seq.anim.flags = 0x6B71;  // a still one, as the field HUD's own first ones
    g_seq.anim.end = 9;
    for (float& s : g_seq.anim.scale) s = 1.0f;
    g_seq.anim.colour[0] = g_seq.anim.colour[1] = 0x80808080;
    g_seq.animGroup.count = 1;
}

// The sign while it is drawn: where its tip is, its size, and how large a pixel is (HUD units).
bool g_drawing = false;
int g_next = 0, g_signs = 0;
float g_x = 0, g_y = 0, g_size = 0, g_bob = 0, g_pixel = 0.3f;

struct CardCorner { float x, y, z; std::uint32_t colour; float u, v, fog; };
static_assert(sizeof(CardCorner) == 0x1C);
using PFN_Corners = std::uint64_t(__fastcall*)(const void*, CardCorner*, int, int);
PFN_Corners g_realCorners = nullptr;

std::uint64_t __fastcall HookCorners(const void* piece, CardCorner* to, int turned, int own) {
    const std::uint64_t r = g_realCorners(piece, to, turned, own);
    if (g_drawing && g_next < g_count) {
        const Piece& p = g_pieces[g_next++];
        for (int i = 0; i < 4; ++i) {
            const Corner& c = p.corner[i];
            to[i].x = g_x + c.at.x * g_size + c.normal.x * c.out * g_pixel;
            to[i].y = g_y + c.at.y * g_size + c.normal.y * c.out * g_pixel;
            to[i].colour = c.colour;
            to[i].u = to[0].u, to[i].v = to[0].v;
        }
    }
    return r;
}

using PFN_Void = void(__fastcall*)();
PFN_Void g_realMarksBuild = nullptr, g_realMarksFree = nullptr;

template <typename T>
T& Field(std::uintptr_t offset) { return *reinterpret_cast<T*>(g_sprite + offset); }

// The sprite's own table, with our draw in it: [2] draws.
std::uintptr_t g_table[6];

void __fastcall DrawSign(std::uint8_t* sprite) {
    const std::uintptr_t exe = ExeBase();
    // As its step does (exe+0x16B350), less the rounding. The picture's corner is at 0x700, 0x730 for the card.
    const auto camera = *reinterpret_cast<const std::uintptr_t*>(exe + kCamera);
    const float* at = reinterpret_cast<const float*(__fastcall*)(const void*, std::uintptr_t)>(exe + kOnPicture)(sprite + kPoint, camera + 0x30);
    g_x = at[0] + 0x700 + 0.5f, g_y = at[1] + 0x730 + 0.5f + g_bob;
    g_next = 0;
    g_drawing = true;
    reinterpret_cast<void(__fastcall*)(void*)>(exe + kSpriteDraw)(sprite);
    g_drawing = false;
    if (g_next && g_signs++ == 0) Log("menu tag: first sign drawn: %d of %d pieces at %.1f %.1f, size %.2f, a pixel is %.2f", g_next, g_count, at[0], at[1], g_size, g_pixel);
}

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
        std::memcpy(g_table, reinterpret_cast<const void*>(exe + kSprite3DVtable), sizeof(g_table));
        if (!g_realCorners || g_table[2] != exe + kSpriteDraw) return;
        g_table[2] = reinterpret_cast<std::uintptr_t>(&DrawSign);
        Field<std::uintptr_t>(0) = reinterpret_cast<std::uintptr_t>(g_table);
        Field<float>(kPoint + 12) = 1.0f;
        using PFN_Setup = void(__fastcall*)(void*, std::uintptr_t, void*, std::uintptr_t, int, int, int);
        reinterpret_cast<PFN_Setup>(exe + kSpriteSetup)(g_sprite, kPriority, &g_seq, image + 0x20, 0, kMarksLayer, 0);
        Show(false);
        g_built = true;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        Log("menu tag: building the sign faulted; none in this room");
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

// A pixel of the picture in HUD units (416 of them high).
float PixelSize() {
    RECT r{};
    static HWND w = nullptr;
    if (!w || !IsWindow(w))
        EnumWindows([](HWND h, LPARAM to) -> BOOL {
            DWORD pid = 0;
            RECT size{};
            GetWindowThreadProcessId(h, &pid);
            if (pid != GetCurrentProcessId() || !IsWindowVisible(h) || !GetClientRect(h, &size) || size.bottom < 300) return TRUE;
            *reinterpret_cast<HWND*>(to) = h;
            return FALSE;
        }, reinterpret_cast<LPARAM>(&w));
    return w && GetClientRect(w, &r) && r.bottom > 0 ? std::clamp(416.0f / r.bottom, 0.1f, 1.0f) : 0.3f;
}

// Smaller the farther they stand from our own player (the camera is right behind him).
float SizeFor(std::uintptr_t copy) {
    const auto own = ReadExe<std::uintptr_t>(kPlayerActor);
    if (!own) return kSizeNear;
    const auto* a = reinterpret_cast<const float*>(own + game::kActorPlace);
    const auto* b = reinterpret_cast<const float*>(copy + game::kActorPlace);
    const float x = a[0] - b[0], y = a[1] - b[1], z = a[2] - b[2];
    return std::clamp(kSizeNear * 1000.0f / (600.0f + std::sqrt(x * x + y * y + z * z)), kSizeFar, kSizeNear);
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
                                       reinterpret_cast<void**>(&g_realMarksFree), "lock-on marks freed (menu sign)") &&
                    HookFunctionAlways(kMarksBuild, kMarksBuildBytes, sizeof(kMarksBuildBytes), reinterpret_cast<void*>(HookMarksBuild),
                                       reinterpret_cast<void**>(&g_realMarksBuild), "lock-on marks built (menu sign)") &&
                    HookFunctionAlways(kCorners, kCornersBytes, sizeof(kCornersBytes), reinterpret_cast<void*>(HookCorners),
                                       reinterpret_cast<void**>(&g_realCorners), "a sprite piece's corners (menu sign)");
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
        g_size = SizeFor(copy) * (t < 1.0f ? t * (1.0f + 0.6f * (1.0f - t)) : 1.0f);  // pops up a little past its size
        g_bob = 1.2f * std::sin(up * 0.07f);
        if (up % 60 == 1) g_pixel = PixelSize();
        Show(true);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        Show(false);
    }
    if (up == 1 && g_logs++ < 20)
        Log("menu tag: the other player is in their menu: the sign is over their head (%.0f above their place, %d pieces)",
            *reinterpret_cast<const float*>(copy + game::kActorPlace + 4) - Field<float>(kPoint + 4), g_count);
}

}  // namespace kh2coop
