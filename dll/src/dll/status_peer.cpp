// The Start menu's Status screen with the other player on it (user's ask 2026-12-31): a row with their name under
// Donald's and Goofy's, whose page shows their level, EXP, HP, MP, AP and stats. Read only, as the game's own pages
// are. And in the friend's game Donald's, Goofy's and a guest's EXP and next level are the host's, as their level and
// stats already are (gear_share.cpp).
//
// The screen (exe+0x353020 builds the list, 0x17; exe+0x352BE0 a page, 0x18) keeps its rows as a mask of ten bits in its
// state block (+0x34): 0 our player, 1-5 the forms, 6 the summons, 7-9 the party list's entries 1-3. Our row is the bit
// of the first free entry. With a guest none is free: then it is the bit of a form we don't have yet, and for each of
// the game's calls that reads the row we stand on, the mask and the saved row say bit 9 instead (entry 3's page). The
// party list holds our entry only during such a call, the guest's is put back right after it.
// KH2COOP_STATUS_PEER=0 leaves it off.

#include "status_peer.hpp"

#include <windows.h>

#include <cstdint>
#include <cstring>

#include "avatar_link.hpp"
#include "common.hpp"
#include "game.hpp"
#include "gear_share.hpp"
#include "menu_sora.hpp"
#include "puppet.hpp"
#include "target_row.hpp"

namespace kh2coop {
namespace {

constexpr std::uintptr_t kBuildList = 0x353020;  // (refresh the forms' sheets): the list of rows and the first page
constexpr std::uint8_t kBuildListBytes[] = {0x48, 0x89, 0x5C, 0x24, 0x18, 0x55, 0x56, 0x57,
                                            0x41, 0x54, 0x41, 0x55, 0x41, 0x56, 0x41, 0x57};
constexpr std::uintptr_t kBuildPage = 0x352BE0;  // (): the page of the row picked, line by line
constexpr std::uint8_t kBuildPageBytes[] = {0x48, 0x89, 0x5C, 0x24, 0x08, 0x48, 0x89, 0x6C,
                                            0x24, 0x10, 0x48, 0x89, 0x74, 0x24, 0x18, 0x57};
constexpr std::uintptr_t kShowRow = 0x3540B0;  // (): the page beside the list, of the row we stand on
constexpr std::uint8_t kShowRowBytes[] = {0x40, 0x53, 0x55, 0x56, 0x57, 0x41, 0x54, 0x41,
                                          0x55, 0x41, 0x56, 0x41, 0x57, 0x48, 0x83, 0xEC};
constexpr std::uintptr_t kHelp = 0x353C40;  // (): the help line
constexpr std::uint8_t kHelpBytes[] = {0x48, 0x89, 0x5C, 0x24, 0x10, 0x48, 0x89, 0x74,
                                       0x24, 0x18, 0x57, 0x48, 0x83, 0xEC, 0x20, 0xE8};
constexpr std::uintptr_t kFill = 0x354340;  // (): the page's numbers
constexpr std::uint8_t kFillBytes[] = {0x40, 0x55, 0x56, 0x57, 0x48, 0x83, 0xEC, 0x20,
                                       0xE8, 0x33, 0xE0, 0xDF, 0xFF, 0x48, 0x8D, 0xB0};
constexpr std::uintptr_t kNameId = 0x352610;  // (row) -> its name's message id
constexpr std::uint8_t kNameIdBytes[] = {0x48, 0x89, 0x5C, 0x24, 0x08, 0x57, 0x48, 0x83,
                                         0xEC, 0x20, 0x8B, 0xF9, 0xE8, 0x9F, 0x3F, 0x00};
constexpr std::uintptr_t kStepRow = 0x3515E0;  // (forward): a page's LT / RT, to the row before or after
constexpr std::uint8_t kStepRowBytes[] = {0x48, 0x89, 0x5C, 0x24, 0x08, 0x57, 0x48, 0x83,
                                          0xEC, 0x20, 0x0F, 0xB6, 0xF9, 0xB9, 0x17, 0x00};
constexpr std::uintptr_t kHasForm = 0x2FC880;  // (form) -> we have it
constexpr std::uint8_t kHasFormBytes[] = {0x40, 0x53, 0x48, 0x83, 0xEC, 0x20, 0x8B, 0xD9,
                                          0xE8, 0xF3, 0x5A, 0xE5, 0xFF, 0x48, 0x8D, 0x15};

constexpr std::uintptr_t kState = 0xBEFFC0;  // ptr: the screen's state block
constexpr std::uintptr_t kRows = 0x34, kForms = 0x37;  // u16 the rows' bits; u8 the forms we have (Sora's own page)
constexpr int kRowBits = 10, kFirstMember = 6, kShown = 9, kLastForm = 5;  // party entry i is bit 6 + i
constexpr std::uintptr_t kListAt = 0x2F7FB0;   // (list) -> the row it stands on
constexpr std::uintptr_t kListItem = 0x2F7F30;  // (list, row) -> its sprite, the text at +0x1F8
constexpr std::uintptr_t kItemText = 0x1F8;
constexpr std::uintptr_t kSetHeader = 0x324480;  // (line, text): the screen's title
constexpr int kStatusList = 0x17, kStatusPage = 0x18;
constexpr std::uintptr_t kEntry = 8, kEntrySize = 0x20, kEntryName = 8, kEntrySheet = 0x18;
constexpr std::uintptr_t kSheetRecordHandle = 0x250;

using PFN_Void = void(__fastcall*)();
using PFN_Byte = void(__fastcall*)(char);
using PFN_NameId = std::uint64_t(__fastcall*)(int);
using PFN_HasForm = bool(__fastcall*)(int);
using PFN_ListAt = int(__fastcall*)(std::uintptr_t);
using PFN_ListItem = std::uintptr_t(__fastcall*)(std::uintptr_t, int);
using PFN_SetHeader = void(__fastcall*)(int, const std::uint8_t*);
using PFN_Decode = std::uintptr_t(__fastcall*)(std::uint32_t);

PFN_Byte g_realBuildList = nullptr, g_realStepRow = nullptr;
PFN_Void g_realBuildPage = nullptr, g_realShowRow = nullptr, g_realHelp = nullptr, g_realFill = nullptr;
PFN_NameId g_realNameId = nullptr;
PFN_HasForm g_realHasForm = nullptr;
bool g_on = false;

int g_bit = -1;       // our row's bit as of the last list build, -1 none
int g_wantForm = 0;   // during the list build: the form whose bit is ours
alignas(16) std::uint8_t g_sheet[0x278];
int g_logs = 0;
const char* g_lastSkip = nullptr;

template <typename T>
T& At(std::uintptr_t rva) {
    return *reinterpret_cast<T*>(ExeBase() + rva);
}
template <typename F>
F Fn(std::uintptr_t rva) {
    return reinterpret_cast<F>(ExeBase() + rva);
}
std::uint16_t& Rows() { return *reinterpret_cast<std::uint16_t*>(At<std::uintptr_t>(kState) + kRows); }
std::int16_t& SavedRow() { return At<std::int16_t>(game::kCampCursors + 2 * kStatusList); }

int BitOf(int row) {  // the row'th bit set, -1 none
    const int rows = Rows();
    for (int b = 0; b < kRowBits; ++b)
        if ((rows >> b & 1) && row-- == 0) return b;
    return -1;
}
int ListRow() { return Fn<PFN_ListAt>(kListAt)(At<std::uintptr_t>(game::kCampList)); }

// The row the game's code works on now, as it finds it itself.
int CurrentBit() {
    if (!At<std::uintptr_t>(kState)) return -1;
    return At<std::int32_t>(game::kCampScreen) == kStatusList ? BitOf(ListRow()) : SavedRow();
}
bool OnOurs() { return g_bit >= 0 && At<std::uintptr_t>(kState) && (Rows() >> g_bit & 1) && CurrentBit() == g_bit; }

// Their sheet, newest numbers; nullptr when there is one to show, else why not.
const char* Refresh() {
    PeerPose peer;
    if (const char* why = MenuSoraPeerSheet(g_sheet, sizeof(g_sheet), peer)) return why;
    std::uint32_t record = 0;
    std::memcpy(&record, g_sheet + kSheetRecordHandle, 4);
    return Fn<PFN_Decode>(game::kDecodeHandle)(record) ? nullptr : "their record is gone";
}

// Our entry in the party list, and the mask and saved row that lead to it, for one call of the game's.
struct View {
    std::uintptr_t entry = 0;
    std::uint8_t kept[kEntrySize];
    bool moved = false;
    std::uint16_t rows = 0;
    std::int16_t row = 0;
};
View g_view;
bool g_viewing = false;

void PutEntry(int index) {
    const std::uintptr_t list = At<std::uintptr_t>(game::kPartyList);
    g_view.entry = list + kEntry + kEntrySize * index;
    std::memcpy(g_view.kept, reinterpret_cast<const void*>(g_view.entry), kEntrySize);
    std::memcpy(reinterpret_cast<void*>(g_view.entry), reinterpret_cast<const void*>(list + kEntry), kEntrySize);
    *reinterpret_cast<const std::uint8_t**>(g_view.entry + kEntryName) = TargetRowOtherSoraName();
    *reinterpret_cast<std::uintptr_t*>(g_view.entry + kEntrySheet) = reinterpret_cast<std::uintptr_t>(g_sheet);
}
void Leave() {
    if (!g_viewing) return;
    std::memcpy(reinterpret_cast<void*>(g_view.entry), g_view.kept, kEntrySize);
    if (g_view.moved) {
        Rows() = g_view.rows;
        SavedRow() = g_view.row;
    }
    g_view.moved = g_viewing = false;
}
// False: nothing to show, the game's call must not run on our row (it would read a sheet that isn't there).
bool Enter() {
    if (!At<std::uintptr_t>(game::kPartyList) || !TargetRowOtherSoraName() || Refresh()) return false;
    const bool form = g_bit <= kLastForm;
    PutEntry(form ? kShown - kFirstMember : g_bit - kFirstMember);
    g_view.moved = form;
    if (form) {
        g_view.rows = Rows();
        g_view.row = SavedRow();
        // The same row of the list, but the ninth bit: as many bits below it as there are rows above ours.
        int above = 0;
        for (int b = 0; b < g_bit; ++b) above += g_view.rows >> b & 1;
        Rows() = static_cast<std::uint16_t>(((1 << above) - 1) | (1 << kShown));
        SavedRow() = kShown;
    }
    g_viewing = true;
    return true;
}

void Around(PFN_Void real) {
    if (!g_on || g_viewing || !OnOurs()) {
        real();
        return;
    }
    if (!Enter()) return;
    real();
    Leave();
}

void __fastcall HookShowRow() {
    if (g_wantForm) {  // inside the list build, its rows done: the form isn't ours, no line for it on Sora's page
        *reinterpret_cast<std::uint8_t*>(At<std::uintptr_t>(kState) + kForms) &= static_cast<std::uint8_t>(~(1 << g_wantForm));
        g_wantForm = 0;
    }
    Around(g_realShowRow);
}
void __fastcall HookHelp() { Around(g_realHelp); }
void __fastcall HookBuildPage() { Around(g_realBuildPage); }

// The numbers. The EXP line and 'next level' come from our own save: the other player's for their page and, in the
// friend's game, the host's for the companions, whose levels are the host's.
void __fastcall HookFill() {
    if (!g_on) {
        g_realFill();
        return;
    }
    const bool entered = !g_viewing && OnOurs();
    if (entered && !Enter()) return;
    PeerPose peer;
    const int bit = CurrentBit();
    const bool companion = !g_viewing && bit > kFirstMember && !AvatarLinkIsHost() && GearShareOn();
    if ((g_viewing || companion) && AvatarLinkPeerLast(peer) && peer.exp >= 0) {
        std::int32_t& exp = At<std::int32_t>(game::kExp);
        const std::int32_t own = exp;
        exp = peer.exp;
        g_realFill();
        exp = own;
    } else {
        g_realFill();
    }
    if (entered) Leave();
}

std::uint64_t __fastcall HookNameId(int row) {
    if (g_on && g_bit >= 0 && At<std::uintptr_t>(kState) && BitOf(row) == g_bit) row = 0;  // our text is set after it
    return g_realNameId(row);
}

bool __fastcall HookHasForm(int form) { return (g_wantForm && form == g_wantForm) || g_realHasForm(form); }

void __fastcall HookBuildList(char refresh) {
    g_bit = -1;
    g_wantForm = 0;
    std::int32_t* count = At<std::int32_t*>(game::kPartyList);
    const char* why = !g_on ? "off"
                      : !count || *count < 1 || *count > 4 ? "no party list"
                      : !TargetRowOtherSoraName() ? "no name text"
                                                  : Refresh();
    if (!why && *count < 4) {
        g_bit = kFirstMember + *count;
    } else if (!why) {
        for (int form = kLastForm; form >= 1 && g_bit < 0; --form)
            if (!g_realHasForm(form)) g_bit = form;
        if (g_bit < 0) why = "a guest and every form: no row free";
        else g_wantForm = g_bit;
    }
    if (why != g_lastSkip && g_logs++ < 40) Log("status peer: %s%s", why ? "no row of the other player: " : "their row is in", why ? why : "");
    g_lastSkip = why;
    if (why) {
        g_realBuildList(refresh);
        return;
    }
    const std::int32_t members = *count;
    if (!g_wantForm) *count = members + 1;  // the build only counts them; the entry itself comes at each call on our row
    g_realBuildList(refresh);
    if (!g_wantForm && At<std::int32_t*>(game::kPartyList) == count) *count = members;
    g_wantForm = 0;
    int row = 0;
    for (int b = 0; b < g_bit; ++b) row += Rows() >> b & 1;
    const std::uintptr_t item = Fn<PFN_ListItem>(kListItem)(At<std::uintptr_t>(game::kCampList), row);
    if (item) *reinterpret_cast<const std::uint8_t**>(item + kItemText) = TargetRowOtherSoraName();
}

void __fastcall HookStepRow(char forward) {
    g_realStepRow(forward);
    if (g_on && g_bit >= 0 && SavedRow() == g_bit && TargetRowOtherSoraName())
        Fn<PFN_SetHeader>(kSetHeader)(1, TargetRowOtherSoraName());
}

}  // namespace

void StatusPeerInit() {
    if (EnvInt("KH2COOP_STATUS_PEER", 1) == 0) {
        Log("status peer: off (KH2COOP_STATUS_PEER=0)");
        return;
    }
    // The list build last: no row of ours unless every call that reads it is ours too.
    g_on = HookFunction(kHasForm, kHasFormBytes, sizeof(kHasFormBytes), reinterpret_cast<void*>(HookHasForm),
                        reinterpret_cast<void**>(&g_realHasForm), "status screen form check") &&
           HookFunction(kFill, kFillBytes, sizeof(kFillBytes), reinterpret_cast<void*>(HookFill),
                        reinterpret_cast<void**>(&g_realFill), "status screen numbers") &&
           HookFunction(kNameId, kNameIdBytes, sizeof(kNameIdBytes), reinterpret_cast<void*>(HookNameId),
                        reinterpret_cast<void**>(&g_realNameId), "status screen row name") &&
           HookFunction(kHelp, kHelpBytes, sizeof(kHelpBytes), reinterpret_cast<void*>(HookHelp),
                        reinterpret_cast<void**>(&g_realHelp), "status screen help line") &&
           HookFunction(kShowRow, kShowRowBytes, sizeof(kShowRowBytes), reinterpret_cast<void*>(HookShowRow),
                        reinterpret_cast<void**>(&g_realShowRow), "status screen row's page") &&
           HookFunction(kBuildPage, kBuildPageBytes, sizeof(kBuildPageBytes), reinterpret_cast<void*>(HookBuildPage),
                        reinterpret_cast<void**>(&g_realBuildPage), "status screen page") &&
           HookFunction(kStepRow, kStepRowBytes, sizeof(kStepRowBytes), reinterpret_cast<void*>(HookStepRow),
                        reinterpret_cast<void**>(&g_realStepRow), "status screen next page") &&
           HookFunction(kBuildList, kBuildListBytes, sizeof(kBuildListBytes), reinterpret_cast<void*>(HookBuildList),
                        reinterpret_cast<void**>(&g_realBuildList), "status screen list");
    Log("status peer: %s", g_on ? "on" : "OFF (a hook failed)");
}

}  // namespace kh2coop
