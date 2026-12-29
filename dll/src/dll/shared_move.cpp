// A boss's move that both players play at once (TODO 1.20; you, 2026-10-14: Final Xemnas's desperation move shared,
// "both games play it"). With one brain only the host's Xemnas thinks, so only the host's game played the move (bench
// 2026-10-14: capture of Sora and Riku, the laser barrage, 'Reflect', ~88 s from scene 're_b_ex170-60' to the end of
// '-72'; VERIFIED_OFFSETS row 'Final Xemnas's desperation move'). An exception to the one-brain rule, for this move only:
//   Host:   remembers the acts its Xemnas starts (trap_obj_act_start, 1/8: the act is a name, looked up in the actor's
//           act table by exe+0x3CA700). When the move's scene starts, it sends the first act started on him in that
//           frame (the move's own act; the one a frame before is 'mode_battle_boss', his normal fight: bench
//           2026-10-14 12:16) with world sync's number for that Xemnas ("KH2X", once, over the reliable channel).
//   Friend: its Xemnas bound to that one gets its own brain back (world_sync.cpp: no brain skip, no pose or motion
//           from the host) and starts the same act by name (exe+0x3CAE60, what 1/8 calls), so its own script plays
//           the move on our Sora and our Riku. It goes back to the host's brain once its script has let go of our Sora
//           (trap_obj_hook_stop, 1/214, as at the end of '-72') and turned control back on (its own 1/43 a frame later,
//           or the frozen groups' bits 0 / 1 clear; capped by kControlWaitRuns / Frames: TODO 1.369, F1104, F1110), after
//           kMaxFrames, or when the room changes.
// KH2COOP_SHARED_MOVE=0 turns it off.
//
// His grab of Sora (Two Become One; the user's design, 2026-12-29): as in one-player play the host's Sora is held by
// nobody's pad and the host plays Riku; the friend fights on as Roxas. One-player play has one dark copy of him, for
// Riku: with the friend here the host makes a second one, for Roxas (KH2COOP_XEMNAS_TWO=0: only the one). The room has
// two of him: unit argument 1 is 1 on the real one, and his script takes any other as a dark copy (its label L9960):
// hidden until the act shout at the grab, then 'mode_dark_start'; faded out by the shout at the Rescue. A copy made by
// the actor factory has 0 there, so his own script does all of it; ours only has to be made between the capture and
// that shout, given its player, and taken away afterwards (his later moves expect one). World sync shows it to the
// friend like any object the host's scripts make. The friend is told of the grab's start and end ("KH2X" Packet, acts
// kGrabAct and kRescueAct): meanwhile the host's Sora is the one in the sphere, so its copy isn't shown.
//   Down:   a lethal hit on the played Riku leaves him down (1 HP, his collapse, no pad, both dark copies on Roxas)
//           while Roxas is up; one that comes with Roxas down, or Roxas going down after it, is his real death: the
//           mission's own rule (F988) fails the fight in both games.
//   Rescue: the game offers it only to the pad that has Riku. The friend's Roxas gets it too, near him: put into its
//           menu here, its press sent to the host (act kRescueAct), whose Sora uses it as a press of its own.

#include <windows.h>

#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>

#include "aggro.hpp"
#include "avatar_link.hpp"
#include "common.hpp"
#include "downed.hpp"
#include "game.hpp"
#include "liveness.hpp"
#include "puppet.hpp"
#include "reaction_sync.hpp"
#include "shared_move.hpp"
#include "spawn_sync.hpp"
#include "world_census.hpp"
#include "world_sync.hpp"

namespace kh2coop {
namespace {

constexpr std::uint32_t kMagic = 0x5832484B;  // "KH2X"
constexpr std::uint16_t kVersion = 1;
constexpr std::uintptr_t kActStart = 0x3CAE60;   // (actor + 0x390, act name): trap_obj_act_start's work
constexpr std::uint64_t kMaxFrames = 60 * 180;   // the move took ~88 s on the bench
// TODO 1.369: after its let-go our Xemnas keeps its own brain until its script's control_on, a frame later (F1104,
// F1110); handed back at once, its 1/43 never ran and our Sora stayed frozen to the fight's end. The cap counts runs of
// its held main thread (no runs while paused) and frames, whichever ends first. shortcut: the cap is unbenched (your
// pick 2026-12-04); a test switch that skips his 1/43 would bench it.
constexpr std::uint32_t kControlWaitRuns = 60;
constexpr std::uint64_t kControlWaitFrames = 300;
using PFN_ActStart = void(__fastcall*)(std::uintptr_t, const char*);

// The moves both players play: the scene that starts it, the boss's model, the act that holds our Sora (F198).
struct Move {
    const char* scene;
    const char* model;
    const char* act;
};
// A boss model matches its Data version too (B_EX170_LAST_LV99 = Data Xemnas's second part).
const Move kMoves[] = {{"re_b_ex170-60", "B_EX170_LAST", "btl_super_hard"}};  // Final Xemnas's desperation move

#pragma pack(push, 1)
struct Packet {
    std::uint32_t magic;
    std::uint16_t version;
    std::uint32_t build;
    std::uint32_t id;
    std::uint16_t netId, instance;  // the host's Xemnas (world sync's number and room instance)
    char act[32];
};
#pragma pack(pop)

constexpr const char* kXemnas = "B_EX170_LAST";
constexpr const char* kDarkAct = "atk_dark";  // ends in the grab
constexpr const char* kGrabAct = "rc_invitation_to_dark2";
constexpr const char* kRescueAct = "rc_invitation_to_dark2_finish";
constexpr int kGrabMotion = 261;                // the capture his callback starts on the Sora it takes
constexpr int kWindUpMotion = 224;              // motion slot 56 as the actor has it (+0x180; sampled 2026-12-29)
constexpr int kHoldMotion = 225;                // he holds Sora in the sphere
constexpr int kRescueMotion = 223;              // the first motion of kRescueAct
constexpr std::uint32_t kRescueCommand = 654, kRescuePart = 7;  // 'Rescue' on him, his part that offers it
constexpr float kRescueReach = 350.0f;          // the friend's: across the floor (he floats ~340 up)
constexpr int kRikuCollapse = 54, kRikuGetUp = 55;  // a companion's knock-out
constexpr std::uint64_t kDarkActFrames = 150;   // from his act's start to the callback, with room
constexpr std::uint64_t kDarkFadeFrames = 90;   // from the Rescue to the second dark copy's removal: faded by then
constexpr std::uint16_t kStart = 0x0008;        // raw slot button bit (PS2 layout)
bool g_twoDarks = false;
std::uintptr_t g_darkBoss = 0;                  // host: his act that ends in the grab, begun on this frame
std::uint64_t g_darkSince = 0;
// He holds the host's Sora since this frame (0: no), in this load epoch. Host: he himself. Friend: as told.
std::uint64_t g_grab = 0;
std::uint32_t g_grabEpoch = 0;
std::uintptr_t g_grabBoss = 0;
bool g_grabTold = false;
// Host: the second dark copy; the frame of the Rescue.
std::uintptr_t g_second = 0;
live::Held g_secondHeld;
bool g_secondTried = false;
std::uint64_t g_freed = 0;
// Host: the played Riku is down since this frame (0: up).
std::uint64_t g_rikuDown = 0;
bool g_rikuRises = false;  // in his get-up, which the game doesn't end for a played one
// Host: the friend's Roxas pressed Rescue on this frame (0: no); our Sora used it on that one.
std::uint64_t g_rescueAsked = 0, g_rescueUsed = 0;
// Friend: the host's numbers of him.
std::uint16_t g_grabNet = 0, g_grabInstance = 0;
std::uint64_t g_pressed = 0;

bool g_on = false, g_host = false;
bool g_testMiss = false;  // KH2COOP_TEST_SHARED_MOVE_MISS=1: the friend refuses every start (Start's checks' bench)
std::uint64_t g_frame = 0;

// Host: the last acts started on each boss of a shared move.
struct Act {
    std::uintptr_t actor;
    std::uint64_t frame;
    char name[32];
};
Act g_acts[8];
int g_actNext = 0;
std::uint32_t g_sendId = 0;
std::uint32_t g_actLogs = 0;  // research: act names seen (first kActLogs)
// Host: the move holds our own Sora (its act started, no let-go yet); 0 = not.
std::uint64_t g_hostHoldSince = 0;
std::uint32_t g_hostHoldEpoch = 0;  // the load epoch it began in
constexpr std::uint32_t kActLogs = 60;

// Friend.
Packet g_inbox {};
bool g_pending = false;
std::uintptr_t g_own = 0;          // our Xemnas running its own brain, or 0
live::Held g_ownHeld;              // taken at the move's start: freed or remade since, the move is over (SharedMoveFrame)
std::uint64_t g_ownSince = 0;
std::uint32_t g_ownEpoch = 0;  // the load epoch it began in: a reload of the same room ends it too
std::uint64_t g_letGo = 0;          // frame its script let go of our Sora (1/214); 0 = not yet
std::uint32_t g_letGoRuns = 0;      // g_heldRuns then
bool g_controlOn = false;           // its own 1/43 seen after the let-go
char g_ownAct[32] = "";
std::uint32_t g_heldRuns = 0;      // runs of its main thread held this move (SharedMoveHoldsThread)
constexpr std::uintptr_t kActLock = 0x4BC;     // actor + 0x4BC bit 0: its act controller ignores starts (L331)

// A script's actor argument: a handle to an object whose +4 is the actor's handle.
std::uintptr_t ActorArg(std::uint64_t arg) {
    __try {
        std::uintptr_t x = DecodeHandle(static_cast<std::uint32_t>(arg));
        return x ? DecodeHandle(ReadAt<std::uint32_t>(x + 4)) : 0;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return 0;
    }
}

bool IsModel(std::uintptr_t a, const char* model) {
    std::uintptr_t row = 0;  // ReadAny, not a try block (F335)
    if (!a || !ReadAny(a + game::kObjRow, &row) || row <= ExeBase() || row >= ExeBase() + 0x3000000) return false;
    const char* name = reinterpret_cast<const char*>(row + 8);
    std::size_t n = std::strlen(model);
    return std::strncmp(name, model, n) == 0 && (name[n] == 0 || std::strncmp(name + n, "_LV99", 6) == 0);
}

bool InMoves(std::uintptr_t a) {
    for (const Move& m : kMoves)
        if (IsModel(a, m.model)) return true;
    return false;
}

// Host: an act started on a boss of a shared move.
void NoteActOn(std::uintptr_t actor, const char* name) {
    Act& a = g_acts[g_actNext++ % 8];
    a.actor = actor;
    a.frame = g_frame;
    std::snprintf(a.name, sizeof(a.name), "%s", name);
    if (g_actLogs < kActLogs) {
        ++g_actLogs;
        Log("shared move: act '%s' started on %s (exe+0x%llX) by %s", a.name, kMoves[0].model,
            static_cast<unsigned long long>(actor - ExeBase()),
            WorldCensusScriptActor() == actor ? "its own script" : "another script");
    }
    if (std::strcmp(a.name, kDarkAct) == 0) {
        g_darkBoss = actor;
        g_darkSince = g_frame;
        AggroRetargetNow(actor);  // SharedMoveWindsUp: from its first line on he goes for our Sora
    }
    // The move's act: its script captures our Sora next (in this run, F198), which a down would block (TODO 1.320).
    if (std::strcmp(a.name, kMoves[0].act) == 0) {
        g_hostHoldSince = g_frame ? g_frame : 1;
        g_hostHoldEpoch = live::RoomEpoch();
        DownedReviveNow("Final Xemnas's desperation move takes our Sora: up at once");
    }
}

// The same from its script: 1/8 trap_obj_act_start(actor, act name).
void NoteAct(const std::uint64_t* args) {
    const std::uintptr_t actor = ActorArg(args[0]);
    if (!actor || !InMoves(actor)) return;
    char act[sizeof(Act::name)] = "";
    __try {
        auto name = reinterpret_cast<const char*>(DecodeHandle(static_cast<std::uint32_t>(args[1])));
        if (name) std::snprintf(act, sizeof(act), "%s", name);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        act[0] = 0;
    }
    NoteActOn(actor, act);
}

void SendStart(const Move& m) {
    const Act* pick = nullptr;  // the first act started on that boss in this frame (the ring holds them in order)
    for (int k = 0; k < 8; ++k) {
        const Act& a = g_acts[(g_actNext + k) % 8];
        if (a.actor && a.name[0] && a.frame == g_frame && IsModel(a.actor, m.model)) {
            pick = &a;
            break;
        }
    }
    if (!pick) {
        Log("shared move: scene '%s' started, but no act of %s seen in this frame: not sent", m.scene, m.model);
        return;
    }
    // The row's own act on that same boss (it ran an act this frame: alive, the same object) in the last second: the
    // scene can start frames after it, with a later act of the move ('rc_crowd_laser' 13 frames on, F1093), and started
    // there the friend's script skipped the capture of its Sora and waited forever (bench 2026-12-03).
    const Act* now = pick;
    for (int k = 0; k < 8; ++k) {  // oldest to newest: the last match is the newest
        const Act& a = g_acts[(g_actNext + k) % 8];
        if (a.actor == now->actor && std::strcmp(a.name, m.act) == 0 && g_frame - a.frame <= 60) pick = &a;
    }
    if (pick != now)
        Log("shared move: scene '%s' started with act '%s'; its move began with '%s' %llu frames before: that one sent",
            m.scene, now->name, pick->name, static_cast<unsigned long long>(g_frame - pick->frame));
    std::uint16_t instance = 0;
    std::uint16_t netId = WorldSyncNetIdOf(pick->actor, &instance);
    if (!netId) {
        Log("shared move: scene '%s': %s isn't tracked by world sync: not sent", m.scene, m.model);
        return;
    }
    Packet p {kMagic, kVersion, AvatarLinkBuild(), ++g_sendId, netId, instance, {}};
    std::snprintf(p.act, sizeof(p.act), "%s", pick->name);
    AvatarLinkSendReliable(&p, sizeof(p));
    Log("shared move: scene '%s' started: the friend's %s (host#%u) plays it too, from act '%s'", m.scene, m.model,
        netId, p.act);
}

// Friend: our Xemnas bound to the host's starts the act with its own brain.
void Start() {
    g_pending = false;
    std::uintptr_t actor = WorldSyncBoundActor(g_inbox.netId, g_inbox.instance);
    if (!actor) {
        Log("shared move: the host's move (host#%u, act '%s') not played: no enemy of ours bound to it",
            g_inbox.netId, g_inbox.act);
        return;
    }
    // The act start's crash checks, as SharedMoveStartAct's (F403, F407; L331): refused, our Xemnas stays on the host's
    // brain, as with no bound enemy. KH2COOP_TEST_SHARED_MOVE_MISS=1 (bench only) refuses every start.
    const char* why = g_testMiss ? "TEST (KH2COOP_TEST_SHARED_MOVE_MISS)" : WorldSyncScriptGone(actor);
    if (!why && !ReadAt<std::uintptr_t>(actor + game::kActorMainScript)) why = "no main AI thread (+0x5B0)";
    if (why) {
        Log("shared move: the host's move (host#%u, act '%s') not played on our Xemnas: %s", g_inbox.netId, g_inbox.act, why);
        return;
    }
    std::uint8_t lock = 0;  // logged only: refusing the start here would change the move (yours to pick)
    if (ReadAny(actor + kActLock, &lock) && (lock & 1))
        Log("shared move: our Xemnas's act controller ignores starts (+0x4BC bit 0) as act '%s' starts", g_inbox.act);
    std::snprintf(g_ownAct, sizeof(g_ownAct), "%s", g_inbox.act);
    DownedReviveNow("Final Xemnas's desperation move takes our Sora: up at once");  // TODO 1.320, before its capture
    g_own = actor;  // from now on its brain runs (WorldSyncSkipsBrain) and world sync leaves it alone
    g_ownHeld = live::TakeActor(actor);
    g_ownSince = g_frame;
    g_ownEpoch = live::RoomEpoch();
    g_letGo = 0;
    g_controlOn = false;
    bool ok = true;
    __try {
        reinterpret_cast<PFN_ActStart>(ExeBase() + kActStart)(actor + game::kActorActScript, g_ownAct);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        ok = false;
    }
    Log("shared move: our %s (bound to host#%u) runs its own brain and starts act '%s'%s", "B_EX170_LAST",
        g_inbox.netId, g_ownAct, ok ? "" : ": the act start faulted, back to the host's brain");
    if (!ok) g_own = 0;
}

void End(const char* why) {
    char wait[64] = "";
    if (g_letGo)
        std::snprintf(wait, sizeof(wait), ", %llu frames after its let-go",
                      static_cast<unsigned long long>(g_frame - g_letGo));
    Log("shared move: our Xemnas back on the host's brain after %llu frames (%s%s); its main thread held %u runs",
        static_cast<unsigned long long>(g_frame - g_ownSince), why, wait, g_heldRuns);
    g_own = 0;
    g_heldRuns = 0;
    g_letGo = 0;
    g_controlOn = false;
}

// The Sora in his sphere and its let-go, for the friend's game.
void TellGrab(const char* act) {
    std::uint16_t instance = 0;
    const std::uint16_t netId = WorldSyncNetIdOf(g_grabBoss, &instance);
    if (!netId) return;
    Packet p {kMagic, kVersion, AvatarLinkBuild(), ++g_sendId, netId, instance, {}};
    std::snprintf(p.act, sizeof(p.act), "%s", act);
    AvatarLinkSendReliable(&p, sizeof(p));
}

// Host: his capture of our own Sora, before the game's.
void NoteGrab(std::uintptr_t boss) {
    g_grab = g_frame ? g_frame : 1;
    g_grabBoss = boss;
    g_grabEpoch = live::RoomEpoch();
    g_secondTried = false;
    g_freed = g_rikuDown = g_rescueAsked = 0;
    g_rikuRises = false;
    Log("shared move: Xemnas took our Sora: we play Riku");
    TellGrab(kGrabAct);
}

std::uintptr_t Second() {
    if (g_second && !live::Kept(g_secondHeld, g_second)) g_second = 0;
    return g_second;
}

// Host: a dark copy of him for the friend's Roxas, hidden by its own script until his shout.
void MakeSecond() {
    g_secondTried = true;
    if (!g_twoDarks || Second() || !PuppetCloneActor() || !PuppetPeerHere()) return;
    std::uintptr_t row = 0;
    std::uint32_t id = 0;
    float pos[4] = {0, 0, 0, 1.0f}, yaw = 0;
    if (!ReadAny(g_grabBoss + game::kObjRow, &row) || !row || !ReadAny(row, &id)) return;
    const std::uintptr_t entity = g_grabBoss + game::kActorEntity;
    for (int i = 0; i < 3; ++i) ReadAny(entity + game::kEntityPos + 4 * i, &pos[i]);
    ReadAny(entity + game::kEntityAngle, &yaw);
    g_second = SpawnSyncMake(id, pos, yaw);
    if (g_second) g_secondHeld = live::TakeActor(g_second);
    Log("shared move: a second dark copy of him for the other player: %s", g_second ? "made" : "NOT made");
}

void RemoveSecond(const char* why) {
    const std::uintptr_t a = Second();
    g_second = 0;
    if (!a) return;
    // 'leave' is his own act: a fade-out, then trap_obj_leave.
    Log("shared move: the second dark copy goes (%s): %s", why, SharedMoveStartAct(a, "leave"));
}

std::uintptr_t Riku() {
    for (int slot = 0; slot < 2; ++slot) {
        std::uintptr_t a = 0;
        if (ReadAny(ExeBase() + game::kFriendSlots + 8 * slot, &a) && a && IsModel(a, "P_EH000_LAST")) return a;
    }
    return 0;
}

bool FriendUp() {
    PeerPose p;
    return PuppetCloneActor() && PuppetPeerHere() && AvatarLinkPeerNow(p) && !p.downed;
}

int HpOf(std::uintptr_t a) {
    std::uintptr_t stats = 0;
    int hp = 0;
    return ReadAny(a + game::kActorStats, &stats) && stats && ReadAny(stats, &hp) ? hp : 0;
}

int MaxHpOf(std::uintptr_t a) {
    std::uintptr_t stats = 0;
    int hp = 0;
    return ReadAny(a + game::kActorStats, &stats) && stats && ReadAny(stats + 4, &hp) ? hp : 0;
}

// Friend: no command of Riku's own ('Dark Shield') in our menu while the host plays him: the game's list of them skips
// an actor with this flag (trap_obj_set_flag's bit 6 of +0x120).
std::uintptr_t g_quietRiku = 0;
void QuietRiku(bool on) {
    constexpr std::uintptr_t kFlags = 0x120;
    constexpr std::uint32_t kNoCommands = 1u << 6;
    const std::uintptr_t riku = Riku();
    std::uint32_t flags = 0;
    if (g_quietRiku && g_quietRiku != riku) g_quietRiku = 0;  // he went with his room
    if (!riku || on == (g_quietRiku != 0) || !ReadAny(riku + kFlags, &flags) || (on && (flags & kNoCommands))) return;
    __try {
        *reinterpret_cast<std::uint32_t*>(riku + kFlags) = on ? flags | kNoCommands : flags & ~kNoCommands;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
    }
    g_quietRiku = on ? riku : 0;
}

void RikuUp(const char* why) {
    if (!g_rikuDown) return;
    g_rikuDown = 0;
    InputBlock(0);
    Log("shared move: Riku is up again (%s)", why);
}

// The Rescue ends his down: before its script runs, whose motions for him the down would block, and with half his HP,
// as the next hit on 1 HP would fail the fight (F988).
void RikuFreed() {
    const std::uintptr_t riku = g_rikuDown ? Riku() : 0;
    if (!riku) return;
    RikuUp("Sora's rescue");
    PuppetApplyHp(riku, MaxHpOf(riku) / 2, 0);
}

// Host, each frame while the played Riku is down.
void RikuDownFrame() {
    const std::uintptr_t riku = Riku();
    if (!riku) return RikuUp("he is gone");
    if (!FriendUp()) {
        RikuUp("the other player is down too: the fight is lost");
        PuppetApplyHp(riku, -HpOf(riku), 0);
        return;
    }
    if (HpOf(riku) > 1) {  // healed
        RikuUp("healed");
        g_rikuRises = PuppetHasMotion(riku, kRikuGetUp);
        if (g_rikuRises) PuppetSetMotion(riku, kRikuGetUp);
        return;
    }
    InputBlock(static_cast<std::uint16_t>(~kStart));
    std::int32_t motion = 0;
    if (ReadAny(riku + game::kActorMotion, &motion) && motion != kRikuCollapse && PuppetHasMotion(riku, kRikuCollapse))
        PuppetSetMotion(riku, kRikuCollapse);
}

// Host, each frame of the hold: his two dark copies never stand in each other. They come out of him at the same spot and
// know nothing of one another, so when they are closer than kApart both slide aside, a part of the way each frame.
void KeepApart() {
    constexpr float kApart = 260.0f, kStep = 14.0f;
    const std::uintptr_t second = Second();
    std::uintptr_t first = 0;
    std::uintptr_t a = second ? ReadAt<std::uintptr_t>(ExeBase() + game::kListHead) : 0;
    for (int n = 0; a && n < 512 && !first; ++n, a = DecodeHandle(ReadAt<std::uint32_t>(a + game::kNextActor)))
        if (a != second && a != g_grabBoss && IsModel(a, kXemnas)) first = a;
    if (!first) return;
    const std::uintptr_t both[2] = {first, second};
    float at[2][3] = {};
    for (int k = 0; k < 2; ++k) {
        std::uint32_t parent = 0;
        float fade = 0;
        if (!ReadAny(both[k] + game::kActorParent, &parent) || DecodeHandle(parent)) return;  // still in him
        if (!ReadAny(both[k] + game::kActorFade, &fade) || fade <= 0.0f) return;              // away
        for (int i = 0; i < 3; ++i)
            if (!ReadAny(both[k] + game::kActorEntity + game::kEntityPos + 4 * i, &at[k][i])) return;
    }
    float dx = at[1][0] - at[0][0], dz = at[1][2] - at[0][2];
    float d = std::sqrt(dx * dx + dz * dz);
    if (d >= kApart || std::fabs(at[1][1] - at[0][1]) > 400.0f) return;
    if (d < 1.0f) {  // the same spot: to his left and right
        float yaw = 0;
        ReadAny(first + game::kActorEntity + game::kEntityAngle, &yaw);
        dx = std::cos(yaw), dz = -std::sin(yaw), d = 1.0f;
    }
    const float step = (kApart - d) / 2 < kStep ? (kApart - d) / 2 : kStep;
    __try {
        for (int k = 0; k < 2; ++k) {
            auto* pos = reinterpret_cast<float*>(both[k] + game::kActorEntity + game::kEntityPos);
            pos[0] += (k ? step : -step) * dx / d;
            pos[2] += (k ? step : -step) * dz / d;
        }
    } __except (EXCEPTION_EXECUTE_HANDLER) {
    }
}

// Friend, each frame of the hold: Rescue in our menu while our Roxas is near him.
void OfferRescue() {
    if (DownedIsDown() || (g_pressed && g_frame - g_pressed < 60)) return;
    const std::uintptr_t boss = WorldSyncBoundActor(g_grabNet, g_grabInstance);
    const std::uintptr_t us = ReadAt<std::uintptr_t>(ExeBase() + game::kListHead);
    if (!boss || !us) return;
    std::int32_t motion = 0;
    if (!ReadAny(boss + game::kActorMotion, &motion) || motion != kHoldMotion) return;
    float d2 = 0;
    for (int i = 0; i < 3; i += 2) {
        float a = 0, b = 0;
        if (!ReadAny(boss + game::kActorEntity + game::kEntityPos + 4 * i, &a) ||
            !ReadAny(us + game::kActorEntity + game::kEntityPos + 4 * i, &b)) return;
        d2 += (a - b) * (a - b);
    }
    if (d2 < kRescueReach * kRescueReach) ReactionSyncOfferUs(boss, kRescueCommand);
}

// Host, each frame from the capture on.
void GrabFrame() {
    if (live::RoomEpoch() != g_grabEpoch) {  // the copy went with its room
        RikuUp("room changed or reloaded");
        g_grab = g_freed = 0;
        g_second = 0;
        return;
    }
    if (g_freed) {
        if (g_frame - g_freed < kDarkFadeFrames) return;
        g_freed = 0;
        RemoveSecond("Sora is free");
        return;
    }
    if (!g_secondTried) MakeSecond();
    KeepApart();
    if (g_rikuDown) RikuDownFrame();
    if (const std::uintptr_t riku = g_rikuRises ? Riku() : 0) {
        std::int32_t at = 0;
        std::uint32_t state = 0;
        if (!ReadAny(riku + game::kActorMotion, &at) || at != kRikuGetUp) g_rikuRises = false;
        else if (ReadAny(riku + 0x18C, &state) && (state & 2)) {  // its last frame
            PuppetSetMotion(riku, 0, 8.0f);
            g_rikuRises = false;
        }
    }
    std::int32_t motion = 0;
    if (!ReadAny(g_grabBoss + game::kActorMotion, &motion) || motion != kRescueMotion) return;
    Log("shared move: Riku got our Sora out after %llu frames", static_cast<unsigned long long>(g_frame - g_grab));
    RikuFreed();
    TellGrab(kRescueAct);
    g_grab = g_rescueAsked = 0;
    g_freed = g_frame;
}

}  // namespace

bool SharedMoveWindsUp(std::uintptr_t actor) {
    if (!g_on || !g_host || !actor || !CoopActive() || !IsModel(actor, kXemnas)) return false;
    std::int32_t motion = 0;
    return (actor == g_darkBoss && g_frame - g_darkSince < kDarkActFrames) ||
           (ReadAny(actor + game::kActorMotion, &motion) && motion == kWindUpMotion);
}
std::uintptr_t SharedMoveDarkTarget(std::uintptr_t actor) {
    if (!g_on || !g_grab || !actor || !IsModel(actor, kXemnas)) return 0;
    if (!g_host) return WorldSyncHostTargetOf(actor) == 2 ? 0 : Riku();  // 2: the host's is on our own player
    if (actor == g_grabBoss) return 0;
    const std::uintptr_t copy = PuppetCloneActor();
    if (g_rikuDown) return copy;
    return actor == Second() && FriendUp() ? copy : Riku();
}
bool SharedMoveRikuDown(std::uintptr_t actor) { return g_on && g_host && g_rikuDown && actor && actor == Riku(); }
bool SharedMoveRikuHit(std::uintptr_t actor, int delta, int react, int* hpOut) {
    if (!g_on || !g_host || !g_grab || delta >= 0 || !actor || actor != Riku()) return false;
    const int hp = HpOf(actor);
    if (!g_rikuDown) {
        if (hp + delta > 0 || hp <= 0 || !FriendUp()) return false;  // alive, or both down now: his real death
        if (hp > 1) PuppetApplyHp(actor, -(hp - 1), react);
        g_rikuDown = g_frame ? g_frame : 1;
        Log("shared move: Riku took a lethal hit (%d at HP %d): down, the other player is still up (motion %d: %s)", -delta,
            hp, kRikuCollapse, PuppetHasMotion(actor, kRikuCollapse) ? "his" : "not in his set");
    }
    *hpOut = HpOf(actor);
    return true;
}
bool SharedMoveRescuePress(std::uintptr_t target, std::uint32_t command) {
    if (!g_on || g_host || !g_grab || command != kRescueCommand || !target || !IsModel(target, kXemnas)) return false;
    g_pressed = g_frame;
    Packet p {kMagic, kVersion, AvatarLinkBuild(), ++g_sendId, g_grabNet, g_grabInstance, {}};
    std::snprintf(p.act, sizeof(p.act), "%s", kRescueAct);
    AvatarLinkSendReliable(&p, sizeof(p));
    Log("shared move: our Roxas used Rescue: sent to the host");
    return true;
}
// Host, in our Sora's tick before the game's. His script lets go of Sora and Riku in the command's own handler, so
// starting its act alone would leave both held.
void SharedMoveOurTick(std::uintptr_t sora) {
    if (!g_rescueAsked || !g_grab || !sora || sora != ReadAt<std::uintptr_t>(ExeBase() + game::kListHead)) return;
    if (g_rescueUsed && g_frame - g_rescueUsed < 30) return;
    RikuFreed();
    if (g_frame - g_rescueAsked < 60) {
        if (!ReactionSyncPress(sora, kRescueCommand, g_grabBoss, kRescuePart)) return;
        g_rescueUsed = g_frame;
        Log("shared move: our Sora uses the friend's Rescue");
        return;
    }
    g_rescueUsed = g_frame;
    Log("shared move: the Rescue command didn't run: sent to his script directly");
    ReactionSyncRunEvent(g_grabBoss, sora, kRescueCommand, kRescuePart);
    if (g_frame - g_rescueAsked > 300) g_rescueAsked = 0;
}
bool SharedMoveHidesCopy() { return g_on && !g_host && g_grab != 0; }

void SharedMoveInit(bool host) {
    g_host = host;
    g_on = EnvInt("KH2COOP_SHARED_MOVE", 1) == 1;
    g_twoDarks = EnvInt("KH2COOP_XEMNAS_TWO", 1) == 1;
    g_testMiss = EnvInt("KH2COOP_TEST_SHARED_MOVE_MISS", 0) != 0;
    if (g_on)
        Log("shared move: on (%s)", host ? "Final Xemnas's desperation move is sent to the friend's game"
                                         : "the host's Final Xemnas desperation move plays in our game too");
}

void SharedMoveOnCall(int table, int index, const std::uint64_t* args) {
    if (!g_on || table != 1 || !CoopActive()) return;
    if (g_host) {
        if (index == 8) NoteAct(args);
        if (index == 29 && static_cast<std::int32_t>(args[2]) == kGrabMotion && !g_grab &&
            IsModel(WorldCensusScriptActor(), kXemnas) &&
            ActorArg(args[1]) == ReadAt<std::uintptr_t>(ExeBase() + game::kListHead))
            NoteGrab(WorldCensusScriptActor());
        if (index == 214 && g_hostHoldSince && InMoves(WorldCensusScriptActor()) &&
            ActorArg(args[0]) == ReadAt<std::uintptr_t>(ExeBase() + game::kListHead)) {
            Log("shared move: its script let go of our Sora after %llu frames",
                static_cast<unsigned long long>(g_frame - g_hostHoldSince));
            g_hostHoldSince = 0;
        }
        return;
    }
    // Friend: our Xemnas's script lets go of our Sora (1/214 trap_obj_hook_stop): its move is over, but its brain
    // stays ours until its control_on (1/43) a frame later (TODO 1.369).
    if (!g_own || WorldCensusScriptActor() != g_own) return;
    if (index == 214 && !g_letGo && ActorArg(args[0]) == ReadAt<std::uintptr_t>(ExeBase() + game::kListHead)) {
        g_letGo = g_frame ? g_frame : 1;
        g_letGoRuns = g_heldRuns;
        Log("shared move: its script let go of our Sora; its brain stays ours until its control_on (TODO 1.369)");
    } else if (index == 43 && g_letGo) {
        g_controlOn = true;  // this call runs right after this hook; End waits for the next frame, its other 1/43 too
    }
}

void SharedMoveOnScene(const char* name) {
    if (!g_on || !g_host || !name || !CoopActive()) return;
    for (const Move& m : kMoves)
        if (std::strncmp(name, m.scene, 20) == 0) SendStart(m);
}

void SharedMoveOnPacket(const char* buf, int n) {
    if (!g_on || n != static_cast<int>(sizeof(Packet))) return;
    Packet p;
    std::memcpy(&p, buf, sizeof(p));
    if (p.version != kVersion || p.build != AvatarLinkBuild()) return;
    p.act[sizeof(p.act) - 1] = 0;
    if (g_host) {
        if (g_grab && !g_rescueAsked && std::strcmp(p.act, kRescueAct) == 0)
            g_rescueAsked = g_frame ? g_frame : 1, g_rescueUsed = 0;
        return;
    }
    if (std::strcmp(p.act, kGrabAct) == 0 || std::strcmp(p.act, kRescueAct) == 0) {
        g_grab = std::strcmp(p.act, kGrabAct) == 0 ? (g_frame ? g_frame : 1) : 0;
        g_grabEpoch = live::RoomEpoch();
        g_grabNet = p.netId;
        g_grabInstance = p.instance;
        g_pressed = 0;
        Log("shared move: Xemnas %s the host's Sora", g_grab ? "holds" : "let go of");
        return;
    }
    g_inbox = p;
    g_pending = true;
}

void SharedMoveFrame() {
    if (!g_on) return;
    ++g_frame;
    // TODO 1.320: a down that began before the move's start (a hit in that same frame) is ended too.
    if (SharedMoveHoldsOurSora() && DownedIsDown()) DownedReviveNow("a boss move holds our Sora: up at once");
    if (g_host) {
        if (g_grab || g_freed) GrabFrame();
        if (g_hostHoldSince && (live::RoomEpoch() != g_hostHoldEpoch || g_frame - g_hostHoldSince > kMaxFrames)) {
            Log("shared move: our Sora's hold ended without a let-go (%s)",
                live::RoomEpoch() != g_hostHoldEpoch ? "room changed or reloaded" : "time limit");
            g_hostHoldSince = 0;
        }
        return;
    }
    if (g_grab && (live::RoomEpoch() != g_grabEpoch || !PuppetPeerHere())) g_grab = 0;
    if (g_grab) OfferRescue();
    QuietRiku(g_grab != 0);
    if (g_pending && !g_own) Start();
    if (!g_own) return;
    std::uint32_t frozen = 3;  // unread: still off
    if (live::RoomEpoch() != g_ownEpoch) End("room changed or reloaded");
    else if (!live::Kept(g_ownHeld, g_own, live::kTestSharedMove)) End("he is gone from our game");
    else if (g_letGo && g_controlOn) End("its script let go of our Sora and turned control back on");
    else if (g_letGo && ReadAny(ExeBase() + game::kFrozenGroups, &frozen) && !(frozen & 3))
        End("its script let go of our Sora; control back on (frozen groups clear)");
    else if (g_letGo && (g_heldRuns - g_letGoRuns >= kControlWaitRuns || g_frame - g_letGo >= kControlWaitFrames)) {
        Log("shared move: its control_on not seen after its let-go (frozen groups %X)", frozen);
        End("its script let go of our Sora; control_on not seen");
    } else if (g_frame - g_ownSince > kMaxFrames) End("time limit");
}

bool SharedMoveOwnBrain(std::uintptr_t actor) { return g_on && !g_host && actor && actor == g_own; }

// The friend's hold ends at its let-go, as the host's does (no lethal hit kept at 1 HP while it waits for control_on).
bool SharedMoveHoldsOurSora() {
    return g_on && CoopActive() && (g_host ? g_hostHoldSince != 0 || g_grab != 0 : g_own != 0 && !g_letGo);
}

bool SharedMoveHoldsThread(std::uintptr_t thread) {
    std::uintptr_t root = 0;
    if (!g_on || g_host || !g_own || !thread || !live::Kept(g_ownHeld, g_own) || !ReadAny(g_own + game::kActorMainScript, &root) ||
        thread != root)
        return false;
    ++g_heldRuns;
    return true;
}

const char* SharedMoveDebugAct(std::uintptr_t actor, const char* name) {
    __try {
        std::uintptr_t row = ReadAt<std::uintptr_t>(actor + game::kObjRow);
        if (row <= ExeBase() || row >= ExeBase() + 0x3000000 ||
            (std::strncmp(reinterpret_cast<const char*>(row + 8), "B_", 2) != 0 &&
             std::strncmp(reinterpret_cast<const char*>(row + 8), "M_", 2) != 0 &&
             std::strncmp(reinterpret_cast<const char*>(row + 8), "N_", 2) != 0))
            return "error: not a boss or enemy (model B_... / M_... / N_..., as Sephiroth's)";
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return "error: the act start faulted";
    }
    if (g_on && g_host && InMoves(actor)) NoteActOn(actor, name);  // as its own script's start would be
    return SharedMoveStartAct(actor, name);
}

const char* SharedMoveStartAct(std::uintptr_t actor, const char* name) {
    // The start looks the name up in its labels (exe+0x3CA700), the lookup that crashed at exe+0x3CA743 (F403, F407).
    if (const char* gone = WorldSyncScriptGone(actor)) return gone;
    bool started = false;
    __try {
        // exe+0x3CAD00 reads *(actor + 0x5B0) + 0x38 unchecked (L331).
        if (!ReadAt<std::uintptr_t>(actor + game::kActorMainScript)) return "error: no main AI thread (+0x5B0)";
        std::uint8_t lock = 0;
        if (!ReadAny(actor + kActLock, &lock)) return "error: the act start faulted";
        if (lock & 1) return "busy: its act controller ignores starts (+0x4BC bit 0)";
        reinterpret_cast<PFN_ActStart>(ExeBase() + kActStart)(actor + game::kActorActScript, name);
        started = true;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
    }
    if (!started) return "error: the act start faulted";
    Log("shared move: act '%s' started on exe+0x%llX", name, static_cast<unsigned long long>(actor - ExeBase()));
    return "started (a name its act table lacks does nothing)";
}

}  // namespace kh2coop
