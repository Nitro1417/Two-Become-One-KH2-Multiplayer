// Player names and notices (Two Become One; not in TCM-Murray's KH2 Coop). GPL-3.0.
//
// Each player's display name (PLAYER_NAME in kh2coop_player.ini, set in the launcher) goes to the other game every 5 s
// ("KH2i"). The game's own INFORMATION bar says when the other player joined (first in play), left (link lost) and went
// down. With no name set, the character's name: the host is Sora, the friend Roxas.
// Scenes, menus and loads hold the notices back, so one that is no longer true by then is dropped, not shown late (a
// play session 2026-12-31: "left the game" and "is back!" came 4 minutes after a 46 s drop, once the scenes were over).

#include "notices.hpp"

#include <windows.h>

#include <cstdint>
#include <cstdio>
#include <cstring>

#include "avatar_link.hpp"
#include "common.hpp"
#include "downed.hpp"
#include "game.hpp"
#include "link_menu.hpp"
#include "link_watch.hpp"
#include "puppet.hpp"

namespace kh2coop {
namespace {

constexpr std::uint32_t kMagic = 0x6932484B;  // "KH2i"
constexpr ULONGLONG kSendMs = 2000, kShowMs = 4500, kNameWaitMs = 6000;
constexpr int kNameMax = 20, kQueue = 4, kTextMax = 80;

#pragma pack(push, 1)
struct NamePacket {
    std::uint32_t magic;
    char name[kNameMax + 1];
    std::uint8_t pad[3];
};
#pragma pack(pop)

using PFN_InfoBar = void(__fastcall*)(const std::uint8_t*);
PFN_InfoBar g_infoBar = nullptr;
bool g_on = false, g_host = false, g_joined = false, g_peerDown = false, g_wasHere = false;
char g_ours[kNameMax + 1] = {}, g_peer[kNameMax + 1] = {};
bool g_nameKnown = false;
ULONGLONG g_sentAt = 0, g_shownAt = 0, g_seenAt = 0;
enum Kind { kOther, kLeft, kBack, kDown };
struct Notice {
    char text[kTextMax];
    Kind kind;
    ULONGLONG until;  // not shown after this; 0 = whenever it can be
};
Notice g_queue[kQueue];
int g_queued = 0;
bool g_leftSaid = false;  // the player saw "left the game": only then "is back!" tells them something

// What the game's font has (LinkMenuEncode); anything else is left out. No spaces at the ends.
void Clean(const char* in, char* out) {
    int n = 0;
    for (; *in && n < kNameMax; ++in) {
        const char c = *in == '_' ? ' ' : *in;
        const bool ok = (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') ||
                        (c && std::strchr(" .-!?'()", c));
        if (ok && (n || c != ' ')) out[n++] = c;
    }
    while (n && out[n - 1] == ' ') --n;
    out[n] = 0;
}

void Remove(int i) {
    std::memmove(&g_queue[i], &g_queue[i + 1], sizeof(g_queue[0]) * (kQueue - 1 - i));
    --g_queued;
}

void Add(const char* text, Kind kind, ULONGLONG maxAgeMs) {
    if (!g_infoBar) return;
    if (g_queued == kQueue) Remove(0);  // full: the oldest goes
    Notice& n = g_queue[g_queued++];
    std::snprintf(n.text, sizeof(n.text), "%s", text);
    n.kind = kind;
    n.until = maxAgeMs ? GetTickCount64() + maxAgeMs : 0;
}

// Takes the waiting notices of this kind back. True = there was one.
bool Drop(Kind kind) {
    bool any = false;
    for (int i = g_queued - 1; i >= 0; --i)
        if (g_queue[i].kind == kind) {
            Log("notices: dropped, no longer true: %s", g_queue[i].text);
            Remove(i);
            any = true;
        }
    return any;
}

void Queue(const char* what, Kind kind) {
    char text[kTextMax];
    std::snprintf(text, sizeof(text), "%s %s", NoticePeerName(), what);
    Add(text, kind, 0);
}

void Watch(ULONGLONG now) {
    if (LinkLost()) {
        if (g_joined) {
            Drop(kDown);
            if (!Drop(kBack)) {  // else the last one they saw is "left the game" already
                g_leftSaid = false;
                Queue("left the game.", kLeft);
            }
        }
        g_joined = g_peerDown = false;
        g_seenAt = 0;
        return;
    }
    PeerPose p;
    if (!AvatarLinkPeerNow(p) || !p.hasActor) return;
    if (!g_joined) {
        if (!g_seenAt) g_seenAt = now;
        if (!g_nameKnown && now - g_seenAt < kNameWaitMs) return;
        g_joined = true;
        Drop(kLeft);
        if (!g_wasHere) Queue("joined the game!", kOther);
        else if (g_leftSaid) Queue("is back!", kBack);
        g_wasHere = true;
    }
    const bool here = p.world == ReadExe<std::uint8_t>(game::kNow) && p.room == ReadExe<std::uint8_t>(game::kNow + 1);
    if (p.downed && !g_peerDown && here) Queue(DownedBossFight() ? "is down! Heal them to get them up." : "is down!", kDown);
    if (!p.downed && g_peerDown) Drop(kDown);
    g_peerDown = p.downed;
}

}  // namespace

bool NoticesShown() { return g_on && g_infoBar; }

const char* NoticePeerName() { return g_peer[0] ? g_peer : g_host ? "Roxas" : "Sora"; }

void NoticeSay(const char* text, unsigned long long maxAgeMs) { Add(text, kOther, maxAgeMs); }

void NoticesInit(bool host) {
    g_host = host;
    g_on = true;
    char raw[256] = {};
    EnvStr("KH2COOP_PLAYER_NAME", raw, sizeof(raw));
    Clean(raw, g_ours);
    if (std::memcmp(reinterpret_cast<const void*>(ExeBase() + game::kInfoBar), "\x40\x53\x48\x83\xEC\x20", 6) == 0)
        g_infoBar = reinterpret_cast<PFN_InfoBar>(ExeBase() + game::kInfoBar);
    Log("notices: on (our display name: %s)%s", g_ours[0] ? "set" : "none, the character's",
        g_infoBar ? "" : "; the INFORMATION bar's function doesn't match this build: nothing shown");
}

void NoticesOnPacket(const char* buf, int n) {
    if (!g_on || n != static_cast<int>(sizeof(NamePacket))) return;
    NamePacket p;
    std::memcpy(&p, buf, sizeof(p));
    p.name[kNameMax] = 0;
    Clean(p.name, g_peer);
    g_nameKnown = true;
}

void NoticesFrame() {
    if (!g_on || !CoopActive()) return;
    __try {
        const ULONGLONG now = GetTickCount64();
        if (now - g_sentAt >= kSendMs) {
            g_sentAt = now;
            NamePacket p {};
            p.magic = kMagic;
            std::memcpy(p.name, g_ours, sizeof(g_ours));
            AvatarLinkSendRaw(&p, sizeof(p));
        }
        Watch(now);
        for (int i = g_queued - 1; i >= 0; --i)
            if (g_queue[i].until && now > g_queue[i].until) Remove(i);
        const bool field = ReadExe<std::uint8_t>(game::kInField) != 0 && ReadExe<std::uint8_t>(game::kNow) < 0x13 &&
                           ReadExe<std::int32_t>(game::kSceneState) != 3 && ReadExe<std::uint8_t>(game::kOpenMenu) == 0xFF;
        static int fieldFrames = 0;  // the bar isn't built yet in a loaded room's first frames
        fieldFrames = field ? fieldFrames + 1 : 0;
        if (!g_queued || fieldFrames < 30 || now - g_shownAt < kShowMs) return;
        static std::uint8_t line[kTextMax + 1];  // the bar keeps reading it
        LinkMenuEncode(g_queue[0].text, line, sizeof(line));
        g_infoBar(line);
        g_shownAt = now;
        if (g_queue[0].kind == kLeft) g_leftSaid = true;
        if (g_queue[0].kind == kBack) g_leftSaid = false;
        Log("notices: shown: %s", g_queue[0].text);
        Remove(0);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        static int logged = 0;
        if (logged++ < 5) Log("notices: exception in the frame update");
    }
}

}  // namespace kh2coop
