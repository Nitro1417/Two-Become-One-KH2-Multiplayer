// A stuck sound engine no longer eats the PC's memory (Two Become One; not in TCM-Murray's KH2 Coop). GPL-3.0.
//
// The game sends its voices' filters and volumes to XAudio2 all the time. XAudio2 queues each such command until its
// own thread's next pass. If that thread stops, every command stays queued, about 190 bytes each, and the memory isn't
// given back afterwards: a two-PC game 2026-12-29 grew to 25 GB, froze for seconds at a time and hung when closed.
// Cause, seen in two copies at once the same evening: Bluetooth headphones that went away came back, Windows moved the
// sound to them again, and the engine's thread waited for good on the old stream. No error is reported (the game's error
// callback, exe+0x95390, isn't called; it only sets exe+0x2B811E1, which nothing was found to read).
//
// So: a callback of ours counts the engine's passes. After kRestartMs without one a thread of its own calls StopEngine and
// StartEngine, which brought the sound back in 10 ms there (a thread of its own, since a call could hang), and tries again
// at longer and longer waits. Until it works the voices' parameter calls go through us: while no pass has
// come for kStuckMs, up to kMaxQueued commands queue as usual (a short break loses nothing); past that they are
// dropped, answered as if done. The first pass opens the way again. Starting, stopping and feeding voices is untouched.
// KH2COOP_SOUND_GUARD=0 turns it off.

#include "sound_guard.hpp"

#include <windows.h>
#include <psapi.h>
#include <xaudio2.h>

#include <atomic>
#include <cwchar>

#include "common.hpp"
#include "notices.hpp"

#pragma comment(lib, "psapi.lib")

namespace kh2coop {
namespace {

constexpr std::uintptr_t kEngine = 0x2B81230;  // the game's IXAudio2* (its only one)
constexpr ULONGLONG kStuckMs = 1000;
constexpr long kMaxQueued = 500000;  // about 100 MB
constexpr ULONGLONG kRestartMs = 2000;  // counted in frames we saw it stuck: a PC waking from sleep gets that long too
constexpr ULONGLONG kTellMs = 15000;

std::atomic<ULONGLONG> g_lastPass {0};
std::atomic<long> g_passes {0}, g_queued {0}, g_error {0};
std::atomic<long long> g_dropped {0};

struct Watcher : IXAudio2EngineCallback {
    void STDMETHODCALLTYPE OnProcessingPassStart() override {
        g_lastPass = GetTickCount64();
        g_queued = 0;
        ++g_passes;
    }
    void STDMETHODCALLTYPE OnProcessingPassEnd() override {}
    void STDMETHODCALLTYPE OnCriticalError(HRESULT error) override { g_error = error; }
} g_watcher;

std::atomic<bool> g_restarting {false};

DWORD WINAPI Restart(void* p) {
    auto engine = static_cast<IXAudio2*>(p);
    engine->StopEngine();
    const HRESULT hr = engine->StartEngine();
    Log("sound guard: sound engine started again (0x%08lX)", hr);
    engine->Release();
    g_restarting = false;
    return 0;
}

// One try at a time; one that hangs is the last.
bool TryRestart(IXAudio2* engine) {
    if (g_restarting.exchange(true)) return false;
    engine->AddRef();  // the game may close its engine meanwhile
    HANDLE thread = CreateThread(nullptr, 0, Restart, engine, 0, nullptr);
    if (!thread) {
        engine->Release();
        g_restarting = false;
        return false;
    }
    CloseHandle(thread);
    return true;
}

// Whether this command must not be queued: runs on whichever thread sends it.
bool Drop() {
    if (g_queued.load(std::memory_order_relaxed) < kMaxQueued) {
        ++g_queued;
        return false;
    }
    if (GetTickCount64() - g_lastPass <= kStuckMs) return false;
    ++g_dropped;
    return true;
}

// The voices' methods by their place in the vtable (xaudio2.h, IXAudio2Voice and IXAudio2SourceVoice).
enum Slot { kEffect = 6, kFilter = 8, kOutFilter = 10, kVolume = 12, kChannels = 14, kMatrix = 16, kRatio = 26 };

template <int Kind>  // 0 a source voice, 1 a submix voice: two classes, two tables
struct Hooks {
    static inline void* real[32] = {};
    static HRESULT STDMETHODCALLTYPE Effect(void* v, UINT32 i, const void* p, UINT32 n, UINT32 set) {
        return Drop() ? S_OK : reinterpret_cast<decltype(&Effect)>(real[kEffect])(v, i, p, n, set);
    }
    static HRESULT STDMETHODCALLTYPE Filter(void* v, const void* p, UINT32 set) {
        return Drop() ? S_OK : reinterpret_cast<decltype(&Filter)>(real[kFilter])(v, p, set);
    }
    static HRESULT STDMETHODCALLTYPE OutFilter(void* v, void* to, const void* p, UINT32 set) {
        return Drop() ? S_OK : reinterpret_cast<decltype(&OutFilter)>(real[kOutFilter])(v, to, p, set);
    }
    static HRESULT STDMETHODCALLTYPE Volume(void* v, float x, UINT32 set) {
        return Drop() ? S_OK : reinterpret_cast<decltype(&Volume)>(real[kVolume])(v, x, set);
    }
    static HRESULT STDMETHODCALLTYPE Channels(void* v, UINT32 n, const float* x, UINT32 set) {
        return Drop() ? S_OK : reinterpret_cast<decltype(&Channels)>(real[kChannels])(v, n, x, set);
    }
    static HRESULT STDMETHODCALLTYPE Matrix(void* v, void* to, UINT32 a, UINT32 b, const float* x, UINT32 set) {
        return Drop() ? S_OK : reinterpret_cast<decltype(&Matrix)>(real[kMatrix])(v, to, a, b, x, set);
    }
    static HRESULT STDMETHODCALLTYPE Ratio(void* v, float x, UINT32 set) {
        return Drop() ? S_OK : reinterpret_cast<decltype(&Ratio)>(real[kRatio])(v, x, set);
    }
    static bool Install(void* voice) {
        void** table = *reinterpret_cast<void***>(voice);
        const struct { int slot; void* ours; } all[] = {
            {kEffect, reinterpret_cast<void*>(&Effect)},     {kFilter, reinterpret_cast<void*>(&Filter)},
            {kOutFilter, reinterpret_cast<void*>(&OutFilter)}, {kVolume, reinterpret_cast<void*>(&Volume)},
            {kChannels, reinterpret_cast<void*>(&Channels)}, {kMatrix, reinterpret_cast<void*>(&Matrix)},
            {kRatio, reinterpret_cast<void*>(&Ratio)},
        };
        const int count = Kind == 0 ? 7 : 6;  // a submix voice has no frequency ratio
        if (table[kEffect] == all[0].ours) return true;
        DWORD old = 0;
        if (!VirtualProtect(table, sizeof(void*) * (kRatio + 1 - (Kind ? 10 : 0)), PAGE_READWRITE, &old)) return false;
        for (int i = 0; i < count; ++i) real[all[i].slot] = table[all[i].slot];
        for (int i = 0; i < count; ++i)
            InterlockedExchangePointer(reinterpret_cast<void* volatile*>(&table[all[i].slot]), all[i].ours);
        VirtualProtect(table, sizeof(void*) * (kRatio + 1 - (Kind ? 10 : 0)), old, &old);
        return true;
    }
};

// The layout above is XAudio2 2.9's, so nothing else is touched.
bool IsXAudio29(IXAudio2* engine) {
    HMODULE module = nullptr;
    wchar_t path[MAX_PATH] = {};
    if (!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                            *reinterpret_cast<const wchar_t* const*>(engine), &module) ||
        !GetModuleFileNameW(module, path, MAX_PATH))
        return false;
    const wchar_t* name = std::wcsrchr(path, L'\\');
    return _wcsicmp(name ? name + 1 : path, L"XAudio2_9.dll") == 0;
}

IXAudio2* g_engine = nullptr;  // the one our watcher is on
bool g_done = false;
int g_tries = 0;

void Memory() {
    static ULONGLONG next = 0;
    static SIZE_T told = 4ull << 30;
    const ULONGLONG now = GetTickCount64();
    if (now < next) return;
    next = now + 5000;
    PROCESS_MEMORY_COUNTERS_EX m {};
    m.cb = sizeof(m);
    if (!GetProcessMemoryInfo(GetCurrentProcess(), reinterpret_cast<PROCESS_MEMORY_COUNTERS*>(&m), sizeof(m)) ||
        m.PrivateUsage < told)
        return;
    Log("memory: the game holds %.1f GB (usual: 2 to 3)", m.PrivateUsage / 1073741824.0);
    told = m.PrivateUsage + (1ull << 30);
}

}  // namespace

bool SoundGuardAttach(IXAudio2* engine) {
    if (engine != g_engine) {
        g_engine = engine;
        g_done = false;
        g_tries = 0;
        g_passes = 0;
        if (!IsXAudio29(engine)) {
            Log("sound guard: OFF: not XAudio2 2.9");
            g_tries = 100;
        } else if (FAILED(engine->RegisterForCallbacks(&g_watcher))) {
            Log("sound guard: OFF: the engine refused our callback");
            g_tries = 100;
        }
        return false;
    }
    if (g_done || g_tries >= 100 || g_passes < 20) return g_done;  // running first: making a voice waits for its thread
    ++g_tries;
    // A voice of each kind of our own, never started, only to learn where their methods are.
    WAVEFORMATEX format {WAVE_FORMAT_IEEE_FLOAT, 1, 48000, 192000, 4, 32, 0};
    IXAudio2SourceVoice* source = nullptr;
    IXAudio2SubmixVoice* submix = nullptr;
    const HRESULT a = engine->CreateSourceVoice(&source, &format), b = engine->CreateSubmixVoice(&submix, 1, 48000);
    if (SUCCEEDED(a) && SUCCEEDED(b)) g_done = Hooks<0>::Install(source) && Hooks<1>::Install(submix);
    if (source) source->DestroyVoice();
    if (submix) submix->DestroyVoice();
    if (g_done)
        Log("sound guard: on (at most %ld sound commands wait for a stuck sound engine)", kMaxQueued);
    else if (g_tries == 100)
        Log("sound guard: OFF: no voice to learn from (0x%08lX, 0x%08lX)", a, b);
    return g_done;
}

void SoundGuardFrame() {
    static const bool on = EnvInt("KH2COOP_SOUND_GUARD", 1) != 0;
    Memory();
    if (!on) return;
    static std::uint32_t frame = 0;
    std::uintptr_t engine = 0;
    if (++frame % 30 != 0 || !ReadAny(ExeBase() + kEngine, &engine) || !engine) return;
    if (!SoundGuardAttach(reinterpret_cast<IXAudio2*>(engine))) return;

    static ULONGLONG stuckAt = 0, seenAt = 0, nextTry = 0, wait = 0;
    static long errorTold = 0;
    static bool told = false;
    const ULONGLONG now = GetTickCount64(), last = g_lastPass;
    if (const long error = g_error; error != errorTold) {
        errorTold = error;
        Log("sound guard: XAudio2 reports the sound device failed (0x%08lX)", error);
    }
    if (now > last + kStuckMs) {
        if (!stuckAt) {
            stuckAt = last;
            seenAt = now;
            wait = kRestartMs;
            nextTry = now + wait;
            Log("sound guard: the sound engine stopped (%ld commands waiting)", g_queued.load());
        }
        if (now >= nextTry) {
            wait = wait * 2 < 30000 ? wait * 2 : 30000;
            nextTry = now + wait;
            TryRestart(reinterpret_cast<IXAudio2*>(engine));
        }
        if (!told && now - seenAt > kTellMs) {
            told = true;
            NoticeSay("The sound stopped. Save, then restart KH2.");
        }
    } else if (stuckAt) {
        Log("sound guard: the sound engine runs again after %.1f s; %lld commands dropped so far",
            (last - stuckAt) / 1000.0, g_dropped.load());
        stuckAt = 0;
        told = false;
    }
}

}  // namespace kh2coop
