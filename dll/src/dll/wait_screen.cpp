// The message on a black co-op wait (Two Become One; not in TCM-Murray's KH2 Coop). GPL-3.0.
//
// Our game stays black while the other player is still in the scene we finished (follow.cpp's held move), still loading
// (load_barrier.cpp) or not yet at the story spot we stand at (scene_sync.cpp). With only the loading heart turning it
// looked like a crash (a two-PC game 2026-12-29), so this says who we wait for. The game thread picks the message; a
// game draws it itself (screen_text.cpp). Only when it can't (its fade step isn't running), a thread of its own shows it
// in a small black window over the game's, which takes no focus and no clicks and shows only while the game is in front
// (the way of diag_hud.cpp); a real Fullscreen game covers that one.

#include "wait_screen.hpp"

#include <windows.h>

#include <algorithm>
#include <cstdio>
#include <cwchar>

#include "common.hpp"
#include "follow.hpp"
#include "link_watch.hpp"
#include "load_barrier.hpp"
#include "notices.hpp"
#include "scene_sync.hpp"
#include "screen_text.hpp"

namespace kh2coop {
namespace {

constexpr ULONGLONG kDelayMs = 1000;  // short waits show nothing
constexpr int kFadeStep = 24;         // of 255, each 33 ms tick

enum Wait { kNone, kScene, kLoad, kSpot };

struct Text {
    wchar_t title[80], line[80];
};
SRWLOCK g_lock = SRWLOCK_INIT;
Text g_text {};
volatile LONG g_show = 0;    // the message is up
volatile LONG g_window = 0;  // ... in our window, as the game isn't drawing it

// ---- Game thread ----

Wait g_wait = kNone;
ULONGLONG g_since = 0, g_shownAt = 0;
char g_title[80], g_line[80];

// The message in the game's picture: the title, three dots taking turns, the line under them.
void InPicture(bool on, ULONGLONG now) {
    if (!on) {
        for (int s = kTextWaitTitle; s <= kTextWaitDotsEnd; ++s) ScreenTextClear(static_cast<ScreenTextSlot>(s));
        return;
    }
    ScreenTextSet(kTextWaitTitle, g_title, 256, 184, 18, TextAlign::kCentre, 0xF0F0F5);
    ScreenTextSet(kTextWaitLine, g_line, 256, 222, 13, TextAlign::kCentre, 0x969BAA);
    const int lit = static_cast<int>(now / 400 % 3);
    for (int i = 0; i < 3; ++i)
        ScreenTextSet(static_cast<ScreenTextSlot>(kTextWaitDots + i), ".", 256 + (i - 1) * 12, 199, 18, TextAlign::kCentre,
                      i == lit ? 0xF0C85A : 0x464852);
}

// ---- Panel thread ----

HWND g_game = nullptr, g_panel = nullptr;
int g_alpha = 0;

BOOL CALLBACK FindGame(HWND hwnd, LPARAM) {
    DWORD pid = 0;
    GetWindowThreadProcessId(hwnd, &pid);
    if (pid != GetCurrentProcessId() || !IsWindowVisible(hwnd) || GetWindow(hwnd, GW_OWNER) ||
        (GetWindowLongPtrW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW))  // our own panels
        return TRUE;
    g_game = hwnd;
    return FALSE;
}

HFONT Font(int height, int weight) {
    return CreateFontW(-height, 0, 0, 0, weight, FALSE, FALSE, FALSE, DEFAULT_CHARSET, OUT_DEFAULT_PRECIS,
                       CLIP_DEFAULT_PRECIS, ANTIALIASED_QUALITY, DEFAULT_PITCH, L"Segoe UI");
}

// h: the panel's height, an eighth of the game's. Title, three dots taking turns, the line under them.
void Draw(HDC dc, int w, int h, const Text& t, ULONGLONG ms) {
    RECT all {0, 0, w, h};
    FillRect(dc, &all, static_cast<HBRUSH>(GetStockObject(BLACK_BRUSH)));
    SetBkMode(dc, TRANSPARENT);
    HFONT titleFont = Font(h * 26 / 100, FW_SEMIBOLD), lineFont = Font(h * 17 / 100, FW_NORMAL);
    HGDIOBJ old = SelectObject(dc, titleFont);
    SetTextColor(dc, RGB(240, 240, 245));
    RECT r {0, 0, w, h * 40 / 100};
    DrawTextW(dc, t.title, -1, &r, DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX | DT_END_ELLIPSIS);
    SelectObject(dc, lineFont);
    SetTextColor(dc, RGB(150, 155, 170));
    r = {0, h * 70 / 100, w, h};
    DrawTextW(dc, t.line, -1, &r, DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX | DT_END_ELLIPSIS);
    SelectObject(dc, old);
    DeleteObject(titleFont);
    DeleteObject(lineFont);
    const int size = (std::max)(4, h / 14), gap = size * 3, lit = static_cast<int>(ms / 400 % 3);
    HGDIOBJ oldPen = SelectObject(dc, GetStockObject(NULL_PEN));
    for (int i = 0; i < 3; ++i) {
        HBRUSH b = CreateSolidBrush(i == lit ? RGB(240, 200, 90) : RGB(70, 72, 82));
        HGDIOBJ oldBrush = SelectObject(dc, b);
        const int x = w / 2 + (i - 1) * gap - size / 2, y = h * 55 / 100 - size / 2;
        Ellipse(dc, x, y, x + size + 1, y + size + 1);
        SelectObject(dc, oldBrush);
        DeleteObject(b);
    }
    SelectObject(dc, oldPen);
}

void Tick() {
    const bool wanted = g_window != 0;
    if (!wanted && !IsWindowVisible(g_panel)) return;
    if (!g_game || !IsWindow(g_game)) {
        g_game = nullptr;
        EnumWindows(FindGame, 0);
    }
    RECT client {};
    const bool front = g_game && static_cast<HWND>(RealForegroundWindow()) == g_game && !IsIconic(g_game) &&
                       GetClientRect(g_game, &client) && client.bottom > 0;
    // The wait's end shows at once: the game fades in and the black window would stay over it.
    if (!wanted || !front) {
        g_alpha = 0;
        if (IsWindowVisible(g_panel)) ShowWindow(g_panel, SW_HIDE);
        return;
    }
    g_alpha = (std::min)(255, g_alpha + kFadeStep);
    SetLayeredWindowAttributes(g_panel, 0, static_cast<BYTE>(g_alpha), LWA_ALPHA);
    POINT origin {0, 0};
    ClientToScreen(g_game, &origin);
    const int h = (std::max)(80, static_cast<int>(client.bottom / 8)), w = (std::min)(static_cast<int>(client.right), h * 9);
    SetWindowPos(g_panel, HWND_TOPMOST, origin.x + (client.right - w) / 2, origin.y + (client.bottom - h) / 2, w, h,
                 SWP_NOACTIVATE | SWP_SHOWWINDOW);
    InvalidateRect(g_panel, nullptr, FALSE);
}

void Paint(HWND hwnd) {
    PAINTSTRUCT ps;
    HDC dc = BeginPaint(hwnd, &ps);
    RECT r;
    GetClientRect(hwnd, &r);
    HDC mem = CreateCompatibleDC(dc);
    HBITMAP bmp = CreateCompatibleBitmap(dc, r.right, r.bottom);
    HGDIOBJ old = SelectObject(mem, bmp);
    AcquireSRWLockShared(&g_lock);
    Text t = g_text;
    ReleaseSRWLockShared(&g_lock);
    Draw(mem, r.right, r.bottom, t, GetTickCount64());
    BitBlt(dc, 0, 0, r.right, r.bottom, mem, 0, 0, SRCCOPY);
    SelectObject(mem, old);
    DeleteObject(bmp);
    DeleteDC(mem);
    EndPaint(hwnd, &ps);
}

LRESULT CALLBACK PanelProc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    switch (msg) {
        case WM_TIMER: Tick(); return 0;
        case WM_PAINT: Paint(hwnd); return 0;
        case WM_ERASEBKGND: return 1;
        case WM_NCHITTEST: return HTTRANSPARENT;
        case WM_MOUSEACTIVATE: return MA_NOACTIVATE;
    }
    return DefWindowProcW(hwnd, msg, wp, lp);
}

DWORD WINAPI PanelThread(void*) {
    using PFN_SetDpi = HANDLE(WINAPI*)(HANDLE);  // the game's window is measured in real pixels
    if (auto setDpi = reinterpret_cast<PFN_SetDpi>(GetProcAddress(GetModuleHandleW(L"user32.dll"), "SetThreadDpiAwarenessContext")))
        setDpi(reinterpret_cast<HANDLE>(static_cast<LONG_PTR>(-4)));  // per monitor, v2
    WNDCLASSEXW wc {sizeof(wc)};
    wc.lpfnWndProc = PanelProc;
    wc.hInstance = GetModuleHandleW(nullptr);
    wc.lpszClassName = L"kh2coop_wait_panel";
    wc.hCursor = LoadCursorW(nullptr, IDC_ARROW);
    if (RegisterClassExW(&wc))
        g_panel = CreateWindowExW(WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST,
                                  wc.lpszClassName, L"KH2 Co-op wait", WS_POPUP, 0, 0, 10, 10, nullptr, nullptr,
                                  wc.hInstance, nullptr);
    if (!g_panel) {
        Log("wait screen: no window (error %lu): a black wait shows no message", GetLastError());
        return 0;
    }
    SetTimer(g_panel, 1, 33, nullptr);
    MSG msg;
    while (GetMessageW(&msg, nullptr, 0, 0) > 0) {
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }
    return 0;
}

}  // namespace

void WaitScreenInit() {
    HANDLE t = CreateThread(nullptr, 0, PanelThread, nullptr, 0, nullptr);
    if (t) CloseHandle(t);
}

void WaitScreenFrame() {
    bool scene = false;
    Wait wait = kNone;
    if (CoopActive() && !LinkLost()) {  // link lost: the 'Connection lost' screen speaks
        if (SceneSyncWaitsAtSpot()) wait = kSpot;
        else if (FollowWaitsForScene()) wait = kScene;
        else if (LoadBarrierHolds(&scene)) wait = scene ? kScene : kLoad;
    }
    const ULONGLONG now = GetTickCount64();
    if (wait != g_wait) {
        if (g_show) Log("wait screen: gone after %llu ms", static_cast<unsigned long long>(now - g_since));
        // One wait going over into another (the scene's, then its room's load) keeps the message up.
        if (g_wait == kNone || wait == kNone) {
            g_since = now;
            InterlockedExchange(&g_show, 0);
        }
        g_wait = wait;
        if (wait != kNone) {
            Text t {};
            const char* name = NoticePeerName();
            const wchar_t* what = wait == kScene ? L"Waiting for %hs to finish the scene"
                                  : wait == kSpot ? L"Waiting for %hs to come here too"
                                                  : L"Waiting for %hs to load in";
            std::swprintf(t.title, sizeof(t.title) / sizeof(t.title[0]), what, name);
            std::swprintf(t.line, sizeof(t.line) / sizeof(t.line[0]), L"%ls",
                          wait == kSpot ? L"Circle: go back" : L"You'll continue together");
            std::snprintf(g_title, sizeof(g_title), "%ls", t.title);
            std::snprintf(g_line, sizeof(g_line), "%ls", t.line);
            AcquireSRWLockExclusive(&g_lock);
            g_text = t;
            ReleaseSRWLockExclusive(&g_lock);
        }
    }
    if (g_wait != kNone && !g_show && now - g_since >= kDelayMs) {
        InterlockedExchange(&g_show, 1);
        g_shownAt = now;
        Log("wait screen: %s", g_wait == kScene ? "the other player is still in the scene"
                               : g_wait == kSpot ? "the other player isn't at this story spot yet"
                                                 : "the other player is still loading");
    }
    InPicture(g_show != 0, now);
    const LONG window = g_show && now - g_shownAt > 300 && !ScreenTextWorks();
    if (InterlockedExchange(&g_window, window) != window && window) Log("wait screen: the game isn't drawing it: our window instead");
}

}  // namespace kh2coop
