"""Animation sync for Donald: two small patches on the game's animation code (in memory only).

KH2 (Steam 1.0.0.2):
  SetMotion(controller, index, blend, blend)  exe+0x3C88C0  starts an animation (index into the character's
      own move set: 0 = stand, 1 = walk, 2 = run). Each character's logic calls it only when the animation it
      wants changes.
  AnimUpdate(controller, dt)                   exe+0x3C8520  advances a character's animation; runs every frame
      for every character.
(controller = character object + 0x158)

Patch 1 (SetMotion entry): for Donald with the override on, the requested index is replaced with ours, so his
  AI can't switch him back. If he already plays ours, return without restarting it (restarting every frame
  froze him on the first frame).
Patch 2 (AnimUpdate entry): if a new animation is pending for Donald, call SetMotion(controller, index) right
  there, on the game's own thread, saving every register it might change.
Never write Donald's animation pointers: +0x170 points to an object whose function table the game calls every
frame; overwriting it crashed the game (see README).

Cave layout (memory we allocate within 2 GB of the game code):
  +0x00 u64 Donald's controller   +0x08 u32 override on   +0x0C u32 index   +0x10 u32 pending
  +0x40  patch 1 code             +0x100 patch 2 code
"""
from __future__ import annotations

import ctypes
import os
import struct
import time

from memory import k32

SET_MOTION = 0x3C88C0
ANIM_UPDATE = 0x3C8520
SET_MOTION_ORIGINAL = bytes.fromhex("48895C2408")        # mov [rsp+8], rbx
SET_MOTION_NESTED_RET = 0x108                            # SetMotion+0x108: just after it calls itself (index 6 for "stand")
ANIM_UPDATE_ORIGINAL = bytes.fromhex("488BC448895808")   # mov rax, rsp; mov [rax+8], rbx
CONTROLLER_OFFSET = 0x158
ROOT_PREV = 0xEC  # controller: the animation root position last frame (AnimUpdate moves by the difference)
ROOT_MOVE = 0xFC  # controller: movement from the animation root accumulated by AnimUpdate (x, y, z)
CTRL, ON, INDEX, PENDING = 0x00, 0x08, 0x0C, 0x10
# The follower (version 2: the spawned Roxas's keyblade, a real weapon) plays the same animation number as the
# partner: a weapon has its own motion set with an entry for each of its holder's animation IDs.
CTRL2, INDEX2, PENDING2 = 0x20, 0x28, 0x2C
# The keyblade plays Roxas's animation number, so its pose matches his move. (Holding one pose instead looked wrong:
# it was another stance than his, since each animation had stance variants and the game picked them separately
# for him and for the keyblade; make_v2_mod.py now leaves one variant per animation.)
FOLLOW_ANIMATION = True
KEY_HOLDER = 0x6A0             # weapon: its holder's handle (the holder's u32 at +4)
KEY_POSE = 0
# A real weapon for the spawned Roxas, built by the game's own code the way it builds Sora's keyblade when he
# equips one (exe+0x3D5B81..0x3D5C18, arguments captured with watch_call_args.py): new(0xC10); the weapon
# constructor (memory, the weapon's loaded object entry, holder, holder's character number, slot, 0x8FD); sync its
# animation controller with the holder's; register it. Run once from patch 2, on the game's thread, during
# Roxas's AnimUpdate, when CREATE = 1; the new weapon's address goes to WEAPON.
CREATE, WEAPON, WEAPON_SOURCE = 0x34, 0x38, 0x6A0   # source: an existing weapon object whose entry to use
DEPTH = 0x6A8                  # u32: SetMotion calls on the partner currently running inside one of ours (patch 1)
CODE4 = 0xA00
GAME_NEW, WEAPON_CTOR = 0x152430, 0x3EF750
CTRL_SET_VARIANT, CTRL_SET_MOTION = 0x3C8440, 0x3C86A0    # (controller, holder +0x188) / (controller, +0x180, t +0x19C)
OBJECT_FROM_HANDLE = 0x4AD270
WEAPON_SIZE, WEAPON_ORDER, WEAPON_CHARACTER = 0xC10, 0x8FD, 1   # Sora's values (Roxas plays Sora's motions)
# His own keyblade (not Sora's): its files must be loaded first, as the equip path does (exe+0x3D5B29 calls
# exe+0x3E0A20(character, slot, weapon entry id, 0x8FD, 4), which calls exe+0x3E0660(id, 0x8FD, 4, -1)). That only
# queues the files in the game's file cache (file_cache.py); a background loader fills them in, and a record is
# loaded when its byte +1 is 3. So: LOAD_ID = id makes CODE5 (from patch 2, on the game's thread) queue them; main.py
# waits until the cache has them, then sets BUILD_ID = id and CREATE = 1, and CODE4 builds from that entry
# (exe+0x3DFEB0: id -> object entry) instead of WEAPON_SOURCE's.
LOAD_ID, LOAD_ENTRY, BUILD_ID = 0x6AC, 0x6B0, 0x6B8   # u32 / u64 (the entry CODE5 found, 0 = no such id) / u32
CODE5 = 0x2000  # (0xD00, then 0x1E00, until FILES_ONLY and its names made it outgrow those)
CAVE_SIZE = 0x4000   # (0x3000 until the puppet table moved past it: more slots)
# Removing a weapon clears its slot in its holder: [holder (+0xBF8) + slot (+0xC08) * 8 + 0xD60] = 0 (exe+0x3EF573
# and exe+0x3EFD10). The spawned Roxas's object is only 0xD50 bytes (the allocator's guard words follow it), so
# that zeroed the next memory block's link: the game crashed in its allocator (exe+0x19C366) when Sora died (and
# as a battle NPC every time). Patches 3 and 4 skip the write when the holder is Roxas (object entry 240).
SLOT_CLEAR_SITES = (0x3EF573, 0x3EFD10)
SLOT_CLEAR_ORIGINAL = bytes.fromhex("48c784c8600d000000000000")  # mov qword [rax + rcx*8 + 0xD60], 0
SLOT_CLEAR_CODE = (0x3700, 0x3800)   # (0x2300/0x2380 until the copies' entries outgrew 0x80)  # (0xE60, 0xEA0 until they also skipped the form characters)
# A stats slot (HP etc.; character +0x5C0) for the spawned Roxas, who gets none: the HUD's gauges read HP from it.
# One made by us outside the game's slot array broke the game's slot allocator when the room was torn down (it
# frees a slot by its number in the array). So CODE6 asks the allocator, as the game does for a character
# (exe+0x3A7B16: slot = exe+0x3C0620(character, id); +0x5C0 = slot; slot +0x268 = the owner's handle), with id -1
# like exe+0x3A57A7 (Roxas's +0xDE0, the id the game passes, is past the end of his object).
STATS_REQ, STATS_RESULT = 0x498, 0x4A0   # u32 request / u64 the slot (0 until done)
CODE6 = 0xEE0
NEW_STATS_SLOT, MAKE_HANDLE = 0x3C0620, 0x4AD240
# The allocator keeps one slot per character number (slot +0x260), reference counted (+0x264): character 1 gave
# him Sora's own slot. 14 is Roxas's, unused while Sora is the player, so he gets a fresh one with Roxas's base
# stats, freed when his room ends.
STATS_CHARACTER = 14
# HUD research: the party HP gauges (class vtable exe+0x5B2158, 0x1710 bytes, constructor exe+0x16B5A0) are made
# once and kept at exe+0xABD248 (Sora's), +0xABD250 / +0xABD258 (party members 1 and 2); exe+0x181D20(gauge,
# character, index) binds one to a character (it reads HP from the character's stats slot). Test (HUD_REQ): bind
# party gauge 2 to Roxas, to see whether a gauge can show him at all.
HUD_REQ = 0x4A8                # u32
CODE7 = 0x1000
PARTY_GAUGES, BIND_GAUGE = 0xABD250, 0x181D20
# His own (third) party gauge, made like the HUD makes its two (exe+0x16C441: memory from the HUD's allocator,
# [[exe+0xABCD20]+0x28] vtable +8, size 0x1710; cleared; constructor; then bound as index 2) by CODE8 when
# GAUGE_REQ is set. A gauge refreshes its character from party member [index + 1] (exe+0x182400 -> exe+0x1689A0,
# a table of 3), so patch 5 makes "party member 3" return him (ROXAS_PTR; Sora when 0). The HUD teardown
# (exe+0x16C2B0) destroys its 5 objects through vtable +0x18; patch 6 destroys ours there too. Patch 2 also keeps
# the gauge's character (+0x40) on the Roxas being updated.
ROXAS_PTR, GAUGE_OBJ, GAUGE_REQ = 0x4B0, 0x4B8, 0x4C0   # u64 / u64 / u32
# The gauge shows a stand-in character, not him: with a stats slot of his own the game took him for a target (its
# top-right enemy HP bar latched onto him, turning into a boss bar in new rooms). The stand-in is a zeroed block
# main.py allocates (STAND_IN): +0x5C0 = a stats slot from the game (CODE6, character 14), whose HP main.py keeps at
# the other player's; patch 2 keeps its position (+0x670) at Sora's, as a gauge seemed to show only near its
# character.
STAND_IN = 0x4C8               # u64
# A gauge's low-HP look: exe+0x1824A0(gauge) (called virtually on a party member's damage and heal) recomputes its
# state (exe+0x17EC50) and starts the matching animation on its sprite +0x370 (0x43 blinking red, 0x48 normal).
# main.py sets GAUGE_STATE_REQ when his HP crosses a quarter; CODE10 makes that call.
GAUGE_STATE_REQ = 0x4D0        # u32
CODE10 = 0x2680            # (0x1380, then 0x1600 until the knocked-out face made it outgrow that)
GAUGE_STATE_UPDATE = 0x1824A0
# His faces (the face sequence's animations: 3 normal, 1 hurt, 0 low HP): exe+0x17EBA0(gauge + 0x50, state) shows the
# state's face (state 0 normal, 1 low HP, 2 down), which the refresh above doesn't; a party member's damage event
# calls the gauge's hit handler (vtable +0x40, exe+0x1823B0: HP from the slot, ring flash, the hurt face, then back
# to the state's). GAUGE_STATE_REQ = 1: refresh the state and its face; 2: a hit (main.py, when his HP drops).
GAUGE_FACE, GAUGE_HIT = 0x17EBA0, 0x1823B0
# 3: knocked out (revive.py): the gauge's state 2 and its face. GAUGE_TARGET: a gauge to act on instead of his (the
# player's own, exe+0xABD248), cleared once taken.
GAUGE_TARGET, PLAYER_GAUGE, GAUGE_SHOWN_HP, GAUGE_STATE = 0x1C28, 0xABD248, 0x2C, 0x20
# A party gauge copies its character's HP into what it shows every frame (exe+0x181423: [character +0x5C0] -> +0x30,
# the old one to +0x2C), so writing those was undone at once. Patch 15 there: a character in SHOW_ZERO (two u64:
# the knocked-out player, the knocked-out partner's stand-in; revive.py / main.py) reads 0 HP (their real HP is 1).
GZ_SITE, GZ_ORIGINAL, GZ_STUB, SHOW_ZERO = 0x181423, bytes.fromhex("8b08418b4630"), 0x27A0, 0x1C30
# (mov ecx, [rax]; mov eax, [r14 + 0x30]; rdx = the character)
# Reaction commands: Sora plays animations from the enemy's own move set (Dragoon's jump: M_EX890.mset entries
# 252-254, AB90-AB92; every enemy with reaction commands has its own under those entry numbers), and his
# animation index (+0x180) is then that entry number. Such an entry is a small BAR of its own, its parts (take-off,
# hang, landing: 4 variants each) played one after another (passing the entry itself to the motion setter crashed:
# exe+0x3C8AF7, no motion in it). The spawned Roxas has none of them, so with REACT_MSET set to the entry's BAR
# (in our copy of that move set, found in the file cache by the name the other player sends, with the part they
# play), patch 2 plays part [INDEX] of it through exe+0x3C8CD0(controller, entry), the motion setter behind
# SetMotion, which looks in the controller's second move set (+8) first: CODE12 puts it there just for that call.
REACT_MSET = 0x4E0             # u64
# Enemy sync (research): puppets, characters (enemies) the other player's game drives. Patch 1 and 2's jumps land
# at PUPPET1 / PUPPET2 first, which handle the controllers listed in PUPPETS and pass everything else on to
# CODE1 / CODE2: SetMotion plays the puppet's animation, AnimUpdate starts a pending one and puts the puppet at its
# position and yaw. Entry (PUPPET_SIZE bytes): u64 controller (0 = free), u32 animation, u32 pending,
# f32 x, y, z, yaw.
PUPPETS, PUPPET_SLOTS, PUPPET_SIZE = 0x3000, 24, 0x20   # (0x1A00 with 16 until Donald's and Goofy's copies'
                                                        #  weapons needed two more: COPY_WEAPON_SLOTS)
COPY_WEAPON_SLOTS = (16, 17)   # the copies' staff and shield (party_sync), playing their holders' animations
WEAPON_TAG = 0x1C   # in a weapon slot's entry (its yaw, unused: a weapon follows its holder's hand): the holder's handle
# Lock-on: the player's lock-on picks the nearest target in front of him (exe+0x3BE2B0 mode 6 -> exe+0x3BE4B0),
# walking the targetable characters (exe+0x3BF4F0) and their lock-on points (collision type 3), which the spawned
# partner has (a player model), so the player could lock onto him like an enemy. Patch 7 (the loop's first check,
# exe+0x3BE5CB: call exe+0x3BA260) jumps to LOCK_SKIP, which skips a character whose object entry is the partner's
# (ROXAS_ENTRY, +0x914). Only that search: enemies keep him as a target (exe+0x3BDE30 is shared with them).
# The hard lock (RB) searches the same way in mode 4 (exe+0x3BEA30, the character in rsi; jump table at
# exe+0x3BE488): patch 9. Modes 3 and 5 (exe+0x3BE7F0, rdi) too, patch 8, in case they're lock-ons as well.
# Each: (site, original bytes, the character register's cmp prefix, next character, back, stub).
LOCK_CHECK = 0x3BA260
LOCK_SKIPS = (  # (stubs at 0x800-0x97F until the copies' entries outgrew 0x80 each)
    (0x3BE5CB, bytes.fromhex("e890bcffff"), b"\x66\x41\x81\xBE", 0x3BE76E, 0x3BE5D0, 0x3400),  # soft lock: r14
    (0x3BE883, bytes.fromhex("e8d8b9ffff"), b"\x66\x81\xBF", 0x3BE96F, 0x3BE888, 0x3500),      # modes 3, 5: rdi
    (0x3BEB03, bytes.fromhex("e858b7ffff"), b"\x66\x81\xBE", 0x3BEC4C, 0x3BEB08, 0x3600),      # hard lock: rsi
)
# The stubs also skip the Drive form characters (make_v2_mod FORMS: entries 259-263 and 1429), so they're 0x80 each,
# at 0x800-0x97F (free space between the data and CODE4).
LOCK_SKIP_SIZE = 0x100
FORM_ENTRY_RANGE, FORM_ENTRY_OTHER = (259, 263), 1429
PARTY_COPY_ENTRIES = (1501, 2423)   # ... and the party copies (make_v2_mod COPY_ENTRIES: clones of any member)
COPY_GUARD = (8, 9)   # the copies' puppet slots (party_sync COPY_SLOTS): only the entry in GUARD_ENTRIES (u16 each)
GUARD_ENTRIES = 0x1C50   # (party_sync writes the copy's entry: one per costume now)
ENTRY_ID = 0x914   # a character's object entry (u16)
# movzx eax, word [reg + disp32] for each stub's register (cmp prefix -> movzx prefix)
_MOVZX = {b"\x66\x41\x81\xBE": b"\x41\x0F\xB7\x86", b"\x66\x81\xBF": b"\x0F\xB7\x87", b"\x66\x81\xBE": b"\x0F\xB7\x86"}
LOCK_SKIP_SITE, LOCK_SKIP_ORIGINAL = LOCK_SKIPS[0][:2]
PARTNER_ENTRY = 240            # make_v2_mod.py's object entry for him (find_spawned ROXAS_ENTRY)
PARTNER_COSTUME_ENTRIES = (398, 2543, 2544, 2211)   # ... and his in a world costume (make_v2_mod PARTNER_COSTUMES)
PUPPET1, PUPPET2 = 0x2800, 0x2980  # (0x1800 / 0x1880 until the party guard made them outgrow that)
# Spawn a room spawn list at runtime (Drive forms): CODE13, called from patch 2 like CODE10, calls the map script's
# Spawn command's own function, exe+0x3A4E80(name, 0), name = the list's 4 letters as a u32 (SPAWN_REQ, 0 = none).
# It finds the list in the room's data (exe+0x3A2030), makes a spawn controller per spawn point and records the group
# (table at exe+0x2A10010: name, flags, controller); the game then loads and builds the characters itself.
SPAWN_REQ, SPAWN_GROUP, SPAWN_RUN_ONE, CODE13 = 0x700, 0x3A4E80, 0x3FF550, 0x1D00
SPAWN_TABLE, SPAWN_COUNT = 0x2A10010, 0x2A10418  # 16-byte records: u32 name, u32 flags, controller
# u32: non-zero while a Drive form character stands in for the partner (patch 2 hides him and his weapon); the form
# character itself is puppet slot FORM_SLOT (enemy sync uses the others).
PARTNER_HIDE, FADE = 0x704, 0xA08
CODE14 = 0xD00      # build_partner_visibility (patch 2 had no room left; CODE5's old place)
FILES_ONLY = 0x708  # u32: CODE5 queues just the entry's own files (Drive form characters)
FREE_REQ = 0x70C    # u32: a file group for CODE13 to free (exe+0x39D010), 0 = none
# CODE4 for a Drive form character's keyblade (form_standin): its holder (0: the partner, as before), slot (0 right
# hand, 1 the left: a form's second), the built weapon (not his [WEAPON]), and the form's own keyblade motion set
# (a name, empty: the character's, CHAR_MOTION_NAME) and the file group it was loaded into.
FW_HOLDER, FW_SLOT, FW_RESULT, FW_MSET_GROUP, FW_MSET_NAME = 0x710, 0x718, 0x720, 0x728, 0x740   # name: 0x40 bytes
FW_DONE = 0x730     # u32: CODE4 finished a form keyblade build (FW_RESULT then holds it, or 0)
# Reviving (co-op): ChangeStat stores the new HP (exe+0x3D2F47 call exe+0x3C0860 -> edi) and, at 0, calls the
# character's death handler (vtable +0xB0: the player's starts Game Over). Patch 10 (exe+0x3D2F4C, right after the
# store) keeps the player at 1 HP instead while REVIVE_ARMED (main.py: the other player is up, in this room) and sets
# DOWNED; main.py then holds them knocked out (puppet slot DOWN_SLOT, the death animation) until the other player's
# Cure revives them, or both are down (a real Game Over).
REVIVE_SITE, REVIVE_ORIGINAL = 0x3D2F4C, bytes.fromhex("8bf8488bcb")   # mov edi, eax; mov rcx, rbx
REVIVE_STUB, REVIVE_ARMED, DOWNED = 0x2400, 0x1C04, 0x1C08             # code / u32 / u32
DOWN_SLOT = 12        # puppet slot holding the knocked-out player
PARTY_SLOTS = (10, 11)   # puppet slots of the Roxas player's Donald and Goofy (party_sync.py; enemy sync: 0-9)
# Healing the partner from the command menu (Items / Cure: their name list). The list is built every frame by
# exe+0x3F2A20 into the menu (exe+0x2A10620): for party members 0-2, the character into the target array
# (+0xB80 + position * 8) and its target command (exe+0x3E60F0: character -> command, 1 Sora 0x2A, 14 Roxas 0x39)
# through AddCommand(list +0x228, command, 0, 1) (exe+0x3B0F20). On a pick, exe+0x3F242E reads the target array
# at the cursor. The partner on screen is no party member (no stats: the heal code reads them unchecked), so:
# patch 11 (after the party loop) adds PT_CMD (the partner's name) pointing at the player; patch 12 (the pick)
# notes PT_INDEX being picked (REDIRECT); patch 13 (ChangeStat's entry) then takes the player's next HP / MP gain
# into HEAL_HP / HEAL_MP instead (main.py sends it to the other player), and always adds the player's HP gains to
# SELF_HEAL (their Cure's amount, revive.py: Cure heals the partner standing near too).
TL_SITE, TL_ORIGINAL, MENU_LIST_DONE = 0x3F2AC0, bytes.fromhex("e86b64ffff"), 0x3E8F30   # call exe+0x3E8F30
TP_SITE, TP_ORIGINAL = 0x3F242E, bytes.fromhex("488b94d7800b0000")    # mov rdx, [rdi + rdx*8 + 0xB80]
CS_ORIGINAL = bytes.fromhex("48895c2410")                              # ChangeStat: mov [rsp+0x10], rbx
ADD_COMMAND, MENU_COUNT, MENU_LIST, MENU_TARGETS, MENU_MAX = 0x3B0F20, 0x238, 0x228, 0xB80, 8
TL_STUB, TP_STUB, CS_STUB = 0x2480, 0x2500, 0x2BC0   # (CS_STUB 0x2580 until it grew: party heals)
PT_CMD, PT_INDEX, REDIRECT, HEAL_HP, HEAL_MP, SELF_HEAL = 0x1C0C, 0x1C10, 0x1C14, 0x1C18, 0x1C1C, 0x1C20
MP_STAT = 32          # stats slot +0x180 / 12
# Donald healing the partner (revive.py): patch 13 also keeps the last HP gain of any party member in PARTY_HEAL (a
# Cure's amount: Donald's MP drops and someone gains). Donald's AI picks whom to heal at exe+0x1B3239 (himself if low,
# else the first low one of its party list exe+0xAD6A18, else none: exe+0x1B32CF clears +0xF78); patch 16 there makes
# Donald (character 2) heal the player instead while PARTNER_LOW (the partner low or knocked out, near).
AH_SITE, AH_ORIGINAL, AH_STUB = 0x1B32CF, bytes.fromhex("48c787780f000000000000"), 0x2CA0  # mov qword [rdi+0xF78], 0
PARTNER_LOW, PARTY_HEAL, HEAL_TARGET = 0x1C40, 0x1C44, 0xF78
# (Patch 16's spot never ran in battle, and Donald didn't heal: user-tested 2026-10-22.) The party AI's conditions ask
# "is this character's HP below this share of the max" through exe+0x1B3310(rcx character, xmm1 share), 9 callers in
# the AI's condition code (exe+0x1C79D0-0x1CF4AB): patch 17 answers yes for the player while PARTNER_LOW, so Donald
# casts Cure on the player as if hurt (the partner beside him gets it too: revive.py).
LH_SITE, LH_ORIGINAL, LH_STUB = 0x1B3310, bytes.fromhex("488b91c0050000"), 0x2D00   # mov rdx, [rcx + 0x5C0]
# (Patch 17 didn't make Donald heal either, user-tested 2026-10-22.) In battle his heal choice is exe+0x1B559C: the
# player first (call exe+0x3C1D30 "HP at a quarter or less" at exe+0x1B55AF, rbx = the party member deciding), then
# himself, then the others. Patch 18 points that call at BH_STUB: yes while PARTNER_LOW, for Donald (character 2).
BH_SITE, BH_STUB, LOW_QUARTER = 0x1B55AF, 0x2D40, 0x3C1D30
BH_ORIGINAL = b"\xE8" + struct.pack("<i", LOW_QUARTER - (BH_SITE + 5))   # call exe+0x3C1D30
# MP doesn't go through ChangeStat but ChangeMP(stats slot, change) (exe+0x3C0890; spells spend through it, an
# Ether refills through it, user-recorded 2026-10-22): patch 14 diverts the player's MP gains the same way.
CHANGE_MP, CM_ORIGINAL, CM_STUB = 0x3C0890, bytes.fromhex("40534883ec20"), 0x2620   # push rbx; sub rsp, 0x20
JMP, NOP = bytes([0xE9]), bytes([0x90])
PUPPET_BLEND, PUPPET_BLEND_DEFAULT = 0x1C00, 0.0  # f32: puppets' blend, frames (the game: 8, but 8 crashed the form characters
# as they walked, exe+0x1C3B08, user-tested 2026-10-21: off; free
# since the lock skips moved; not in 0x710-0x77F, which form_weapon() clears)
FW_LOAD_NAMES, QUEUE_NAME = 0x780, 0x39DF00   # 0x40-byte names for CODE5 (FILES_ONLY) to queue as well
FW_NAME_SLOTS = (0x780, 0x7C0, 0x980, 0x9C0)   # (0x800-0x97F: the lock skips)
FORM_WEAPON_SLOTS = (13, 14)   # puppet slots of a form character's keyblades (enemy sync uses 0-12)
FORM_SLOT = 15
HIDE_DEPTH = 3000.0   # y (down is +) where the hidden partner waits each frame while a form stands in
CODE12 = 0x1700
MOTION_BY_ENTRY = 0x3C8CD0
# The HUD shows and hides its elements by group (list [[exe+0xABCD20]+8], next by handle at +8, +0x10 flags with
# 0x40 = hidden, +0x14 group); a gauge's group is +0x34 + 3 + its index. Index 2 (above Goofy's) is group 6, a
# guest's boss-style HP bar's: binding his gauge showed that bar. CODE11, right after CODE8's bind (same frame, so
# nothing is drawn in between), moves his gauge's elements (all inside it) to group 100 (+0x34 to match) and hides
# group 6's others again. (main.py did this a moment later, and the bar flashed up.)
CODE11 = 0x1420
HUD_ELEMENTS = 0xABCD20
GAUGE_GROUP, GUEST_GROUP = 100, 6
CODE8, PARTY_STUB, TEARDOWN_STUB, CODE9 = 0x1100, 0x1240, 0x1280, 0x1300
HUD_ALLOCATOR, GAUGE_SIZE, GAUGE_CTOR, MEMSET = 0xABCD20, 0x1710, 0x16B5A0, 0x471A6C
PARTY_TABLE = 0xABCFE8
PARTY_MEMBER_FN = 0x1689A0
PARTY_MEMBER_ORIGINAL = bytes.fromhex("4863c1488d0d3e469500488b04c1c3")    # 15 bytes, through its ret
HUD_TEARDOWN = 0x16C2B0
HUD_TEARDOWN_ORIGINAL = bytes.fromhex("40534883ec20")                       # push rbx; sub rsp, 0x20
HUD_GAUGE = False  # patches 5/6 and his gauge: main.py turns it on for version 2 (unless KH2COOP_NO_HUD=1)
# The gauge's layout index (party gauges are 0 and 1). With 2 a boss-style HP bar showed at the top right too;
# KH2COOP_GAUGE_INDEX=1 tests whether index 2 is what brings it up (CODE9 keeps the gauge on the stand-in anyway).
GAUGE_INDEX = int(os.environ.get("KH2COOP_GAUGE_INDEX", "2"))
# The other player changed keyblades mid-room: CODE4 first hides his old weapon (+0x124 hidden bits 0x180), if it is
# still held by this holder. (The equip path removes Sora's: its manager's +0x70 unregisters it, exe+0x3EFF20 removes
# it; doing that here crashed, see CODE4.)
OLD_WEAPON = 0x490             # u64
ENTRY_FROM_ID, QUEUE_FILES, LOAD_WEAPON = 0x3DFEB0, 0x3E0660, 0x3E0A20
# Queuing alone loads nothing: the equip path then calls exe+0x39D460(0 works: other callers pass 0), which gives
# the queued records their memory and starts reading them. (Before queuing it calls exe+0x39D010(0x8FD), which
# frees everything in that file group: Sora's old keyblade.) So his files get a group of their own, ROXAS_GROUP,
# or Sora changing keyblades would free them under Roxas's weapon; the constructor gets the same group, as the
# equip path passes it the group it loaded into.
START_LOADING = 0x39D460
# A file already in the cache under another group is shared, not loaded again (exe+0x39E000 finds it by name).
# Oathkeeper shares the Kingdom Key's W_EX010.mset, so his keyblade used the copy in Sora's group, and Sora
# changing keyblades freed it under him (crash at exe+0x3B68E0, reading his weapon's animation triggers). So
# CODE5 queues with the other copies' names garbled (HIDE, as for the constructor below): the cache makes his
# own, in ROXAS_GROUP, in their sorted place. (Queuing in 0x138A, which always makes a copy, and re-tagging the
# records afterwards left them out of the list's group order, and the menu then crashed loading its own files,
# exe+0x2FED42: the cache lays files out in list order.)
# The group: the cache lays files out in list (group) order, so a group in the middle moves everything after it
# when files join it: 0x930 moved the room objects' files (0x9C4), his own motion set among them, and his
# controller crashed (exe+0x3A6425). And exe+0x39CCA0(threshold) turns every group >= threshold into a "kept" one
# (10000 and up: the game may move or evict those files; groups in a table at exe+0x749758, 0x1388 and 0x13EF, go
# to kept group 0x7148), and the menu runs it with 0x1388, then asks again for the files it still wants (limits),
# which takes them back: 0x2000 came after every group in use but was kept and moved under his keyblade (crash
# 0xC0000409 leaving the menu); adding it to that table (patching its readers) only made it 0x7148. So: just
# below 0x1388, after every other group in use below it (room objects 0x9C4); queuing there moves only the limit
# files (0x1388), which nothing holds while no limit runs, and kept ones. Below 0x1388 only the full pass (0, on
# loads: room changes) keeps it, and his keyblade is rebuilt in every room. (Not 0x8FE either: the equip path's
# group is the holder's base + slot + 1, Sora's second weapon slot.)
# 0x1387 worked for rooms, the menu and Sora changing keyblades, but nothing in the game manages it: when Sora died
# the game crashed tearing down and reloading (in its allocator, exe+0x19C366; with no keyblade built, in the file
# cache right after Continue, exe+0x1C5F10). So now the room objects' group, 0x9C4, where his own model and moves
# are: the game frees and reloads it with the room (doors, death, Continue), so his keyblade's files go with him.
# It's the last group in use below the limits, so queuing there moves only the limit files, as 0x1387 did, and
# the menu's pass (0x1388) leaves it alone. CODE5 must not free it (FREE_FIRST stays 0): it holds the room.
ROXAS_GROUP = 0x9C4
# ... but the room's enemies' files can come after it (0xA8C: Nobodies), and queuing his moved them under their
# owners: the next enemy animation update read a motion pointer into another file (exe+0x3C859E, right as his files
# loaded after a door or Continue). So main.py picks the group per room (WEAPON_GROUP): one past the last group in
# use below the limits, where his files move nothing the game holds. ROXAS_GROUP is the default.
WEAPON_GROUP = 0x4D8           # u32
FREE_GROUP = 0x39D010
FREE_FIRST = 0x6BC             # u32
# The character's weapon motion set: name from exe+0x3EF910(character, slot, buffer); the cache's record for a
# name in a group (any for -1) from exe+0x39E1E0 (0 if none); its data from exe+0x39CC40 (crashes if none). A
# controller's first field is its motion set (exe+0x3C8460).
CHAR_MOTION_NAME, FIND_FILE, FILE_DATA = 0x3EF910, 0x39E1E0, 0x39CC40
# The constructor finds files by name in any group, so other copies of his files (Sora's W_EX010.mset; his
# keyblade's files if Sora holds the same one) come first. main.py lists those records here, and CODE4 garbles
# their names (top bit of the first letter) just for the constructor call.
HIDE, HIDE_SLOTS = 0x6C0, 8
WEAPON_FILES = 4               # the equip path's last argument (sound bank related: it ends up in the .a.us record)
DMG_ANY = 0x18                 # u32: non-zero while any damage entry is pending
CODE1, CODE2 = 0x40, 0x100
DMG_TABLE, DMG_SLOTS = 0x400, 8  # entries: u64 character object, i32 HP change (cleared when applied), pad
CHANGE_STAT = 0x3D2EB0         # ChangeStat(object, change, stat, flag): applies damage and runs the death check
# The other player's spells (spells.py): their own small cave (the main one is full), reached from patch 2.
CAST_MAGIC, RELEASE_MAGIC = 0x3A9DD0, 0x3C6150   # (character, magic command id) / ([character + 0xDA0])
SPELL_HELD = 0xDA0             # character: the {spell, caster} handles of its latest cast, until it's released
SPELL_REQ, SPELL_COUNT, SPELL_DELAY, SPELL_CASTS, SPELL_RELEASES = 0x00, 0x04, 0x08, 0x0C, 0x10   # u32 each
SPELL_CODE, SPELL_CAVE_SIZE = 0x40, 0x1000
# The game's top-left INFORMATION bar ('Obtained ...'), for our own notices (notify.InfoBar): exe+0x17B710(text) shows
# a text in the game's encoding (TCM-Murray's VERIFIED_OFFSETS kInfoBar; same exe). INFO_CODE, called at the start of
# patch 2 (any character's AnimUpdate, so it runs with no partner in the room too), shows INFO_TEXT once INFO_REQ is
# set, only when it's safe (TCM-Murray's checks, scene_sync.cpp HudTakesBar): in the field (exe+0x9BA8D0), the bar
# object made (exe+0xABE828; 0 in Gummi mode), and the current HUD layer (exe+0xABCD20) not the menus' (exe+0xABCDF0)
# with its task list not freed (first word 0xEFACCAFEEFACCAFE): a bar opened then crashed at exe+0x14F79A (their
# F666, F1550). Not in the frame a room load starts either (crash exe+0x16AA77): notify.InfoBar waits for a settled room.
INFO_REQ, INFO_SHOWN = 0x14, 0x18     # u32 each (in the spell cave)
INFO_CODE, INFO_TEXT, INFO_TEXT_SIZE = 0x400, 0x800, 0x100
INFO_BAR, IN_FIELD, INFO_BAR_OBJ, HUD_SYSTEM, HUD_MENU_LAYER = 0x17B710, 0x9BA8D0, 0xABE828, 0xABCD20, 0xABCDF0
INFO_BAR_ORIGINAL = bytes.fromhex("4053 4883EC20 488BD9")
FREED_FILL = 0xEFACCAFEEFACCAFE
MAGIC_TABLE, MAGIC_SLOTS, MAGIC_STEP = 0x2A23A80, 6, 0x50   # +0x48: the slot's magic data (+0x26 its command id)
MENU_PATCHES = ((TL_SITE, TL_ORIGINAL), (TP_SITE, TP_ORIGINAL), (CHANGE_STAT, CS_ORIGINAL), (CHANGE_MP, CM_ORIGINAL),
                (GZ_SITE, GZ_ORIGINAL), (AH_SITE, AH_ORIGINAL), (LH_SITE, LH_ORIGINAL), (BH_SITE, BH_ORIGINAL))

k32.VirtualAllocEx.restype = ctypes.c_void_p
k32.VirtualAllocEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ulong, ctypes.c_ulong]
k32.VirtualProtectEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong)]
k32.FlushInstructionCache.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
PAGE_EXECUTE_READWRITE = 0x40


def alloc_near(mem, target, size=0x1000):
    """Executable memory within 2 GB of target, so a 5-byte relative jump can reach it."""
    for step in range(1, 0x7000):
        for addr in (target - step * 0x10000, target + step * 0x10000):
            addr &= ~0xFFFF
            got = k32.VirtualAllocEx(mem.handle, addr, size, 0x3000, PAGE_EXECUTE_READWRITE)
            if got:
                return got
    raise OSError("no free memory near the game code")


def rel32(src_next, dst):
    d = dst - src_next
    if not -2**31 <= d < 2**31:
        raise ValueError("jump target out of range")
    return struct.pack("<i", d)


class Asm:
    """Tiny helper: append instruction bytes, with RIP-relative and forward-jump fixups."""

    def __init__(self, at):
        self.at, self.c, self.fix = at, bytearray(), []

    def raw(self, b):
        self.c += b

    def rip(self, prefix, target, suffix=b""):
        end = self.at + len(self.c) + len(prefix) + 4 + len(suffix)
        self.c += prefix + rel32(end, target) + suffix

    def jne(self, label):
        self.c += b"\x75\x00"
        self.fix.append((len(self.c) - 1, label))

    def je(self, label):
        self.c += b"\x74\x00"
        self.fix.append((len(self.c) - 1, label))

    def done(self, labels):
        for pos, label in self.fix:
            d = labels[label] - (pos + 1)
            assert 0 <= d < 128
            self.c[pos] = d
        return bytes(self.c)


def build_set_motion_patch(cave, target):
    a = Asm2(cave + CODE1)
    a.rip(b"\x48\x3B\x0D", cave + CTRL)              # cmp rcx, [ctrl]
    a.j32(b"\x0F\x85", "orig")
    a.rip(b"\x83\x3D", cave + ON, b"\x01")           # cmp dword [on], 1
    a.j32(b"\x0F\x85", "orig")
    # SetMotion calls itself: "stand" across a stance change (battle <-> normal animation variants) first plays
    # the stance-change animation, index 6. Swapping our index into that inner call recursed until the stack
    # overflowed (crash on Sora's roll); skipping it left the partner frozen (after Thunder). So let the inner
    # call play 6 as the game asks.
    a.raw(b"\x48\xB8" + struct.pack("<Q", target + SET_MOTION_NESTED_RET))  # mov rax, return address of the inner call
    a.raw(b"\x48\x39\x04\x24")                       # cmp [rsp], rax
    a.j32(b"\x0F\x84", "orig")
    # v2: with a real weapon the game makes more nested SetMotion calls on him (landing after a glide overflowed
    # the stack, 0xC00000FD). So any SetMotion that runs inside ours goes to the game as asked (DEPTH > 0).
    a.rip(b"\x83\x3D", cave + DEPTH, b"\x00")        # cmp dword [depth], 0
    a.j32(b"\x0F\x85", "orig")
    a.rip(b"\x8B\x15", cave + INDEX)                 # mov edx, [index]
    a.raw(b"\x3B\x51\x28")                           # cmp edx, [rcx+0x28]   (index already playing)
    a.j32(b"\x0F\x85", "swap")
    a.raw(b"\xB0\x01\xC3")                           # mov al, 1; ret
    a.label("swap")
    a.rip(b"\xFF\x05", cave + DEPTH)                 # inc dword [depth]
    a.raw(b"\x48\x83\xEC\x28")                       # sub rsp, 0x28   (home slots + alignment)
    a.j32(b"\xE8", "orig")                           # call SetMotion (our index)
    a.raw(b"\x48\x83\xC4\x28")                       # add rsp, 0x28
    a.rip(b"\xFF\x0D", cave + DEPTH)                 # dec dword [depth]
    a.raw(b"\xC3")                                   # ret (al as SetMotion left it)
    a.label("orig")
    a.raw(SET_MOTION_ORIGINAL)
    a.rip(b"\xE9", target + len(SET_MOTION_ORIGINAL))  # jmp back
    return a.done32()


class Asm2(Asm):
    """Asm with named labels and 32-bit jumps in either direction."""

    def __init__(self, at):
        super().__init__(at)
        self.labels, self.fix32 = {}, []

    def label(self, name):
        self.labels[name] = len(self.c)

    def j32(self, opcode, name):  # opcode: b"\x0F\x85" jne, b"\x0F\x84" je, b"\x0F\x82" jb
        self.c += opcode + b"\x00\x00\x00\x00"
        self.fix32.append((len(self.c) - 4, name))

    def done32(self):
        for pos, name in self.fix32:
            self.c[pos:pos + 4] = struct.pack("<i", self.labels[name] - (pos + 4))
        return bytes(self.c)


SAVE = b"\x51\x52\x41\x50\x41\x51\x50\x41\x52\x41\x53"   # push rcx, rdx, r8, r9, rax, r10, r11
RESTORE = b"\x41\x5B\x41\x5A\x58\x41\x59\x41\x58\x5A\x59"  # pop r11, r10, rax, r9, r8, rdx, rcx


def _save_xmm(a):
    for i, off in enumerate((0x20, 0x30, 0x40, 0x50)):
        a.raw(b"\x0F\x11" + bytes([0x44 + 8 * i, 0x24, off]))  # movups [rsp+off], xmm0..3


def _restore_xmm(a):
    for i, off in enumerate((0x20, 0x30, 0x40, 0x50)):
        a.raw(b"\x0F\x10" + bytes([0x44 + 8 * i, 0x24, off]))  # movups xmm0..3, [rsp+off]


def build_spell_code(spell_cave, base):
    """SPELL_CODE, called from patch 2 on the partner's AnimUpdate (rcx = his controller): with SPELL_REQ set (a
    magic command id), start that cast on him, exe+0x3A9DD0(him, id), and count SPELL_DELAY frames; when the count
    runs out, release the spell, exe+0x3C6150([him + 0xDA0]), as the casting animation's marker would (his move
    set's markers are stripped, trim_mset.py). Tested on Donald: Reflect and Magnet show in full."""
    a = Asm2(spell_cave + SPELL_CODE)
    a.raw(SAVE + b"\x53\x56")                        # + push rbx, rsi: 9 pushes, stack 16-aligned after the call
    a.raw(b"\x48\x83\xEC\x60")                       # sub rsp, 0x60
    _save_xmm(a)
    a.raw(b"\x48\x8D\x99" + struct.pack("<i", -CONTROLLER_OFFSET))  # lea rbx, [rcx - 0x158]   (him)
    a.rip(b"\x8B\x15", spell_cave + SPELL_REQ)       # mov edx, [spell_req]
    a.raw(b"\x85\xD2")                               # test edx, edx
    a.j32(b"\x0F\x84", "release")
    a.rip(b"\xC7\x05", spell_cave + SPELL_REQ, b"\x00\x00\x00\x00")  # mov dword [spell_req], 0
    a.raw(b"\x48\x89\xD9")                           # mov rcx, rbx
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + CAST_MAGIC))  # mov rax, cast
    a.raw(b"\xFF\xD0")                               # call rax
    a.rip(b"\x8B\x05", spell_cave + SPELL_DELAY)     # mov eax, [spell_delay]
    a.rip(b"\x89\x05", spell_cave + SPELL_COUNT)     # mov [spell_count], eax
    a.rip(b"\xFF\x05", spell_cave + SPELL_CASTS)     # inc dword [spell_casts]   (for main.py's log)
    a.j32(b"\xE9", "done")
    a.label("release")
    a.rip(b"\xFF\x0D", spell_cave + SPELL_COUNT)     # dec dword [spell_count]
    a.j32(b"\x0F\x85", "done")
    a.raw(b"\x48\x8B\x8B" + struct.pack("<I", SPELL_HELD))  # mov rcx, [rbx + 0xDA0]
    a.raw(b"\x48\x85\xC9")                           # test rcx, rcx
    a.j32(b"\x0F\x84", "done")
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + RELEASE_MAGIC))  # mov rax, release
    a.raw(b"\xFF\xD0")                               # call rax
    a.rip(b"\xFF\x05", spell_cave + SPELL_RELEASES)  # inc dword [spell_releases]
    a.label("done")
    _restore_xmm(a)
    a.raw(b"\x48\x83\xC4\x60")                       # add rsp, 0x60
    a.raw(b"\x5E\x5B" + RESTORE)                     # pop rsi, rbx, then the rest
    a.raw(b"\xC3")
    return a.done32()


def build_info_code(spell_cave, base):
    """INFO_CODE: show INFO_TEXT in the game's INFORMATION bar once INFO_REQ is set, when it's safe (see INFO_REQ)."""
    a = Asm2(spell_cave + INFO_CODE)
    a.rip(b"\x83\x3D", spell_cave + INFO_REQ, b"\x00")  # cmp dword [info_req], 0   (every update: cheap)
    a.j32(b"\x0F\x85", "asked")
    a.raw(b"\xC3")                                   # ret
    a.label("asked")
    a.raw(SAVE)
    a.raw(b"\x53\x56\x57")                           # push rbx, rsi, rdi   (as CODE10: same depth in patch 2)
    a.raw(b"\x48\x81\xEC\xA0\x00\x00\x00")           # sub rsp, 0xA0
    for i in range(4):
        a.raw(b"\x0F\x11" + bytes([0x84 + 8 * i, 0x24]) + struct.pack("<I", 0x60 + 16 * i))  # movups [rsp+..], xmmi
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + IN_FIELD))      # mov rax, in_field
    a.raw(b"\x80\x38\x00")                           # cmp byte [rax], 0
    a.j32(b"\x0F\x84", "done")
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + INFO_BAR_OBJ))  # mov rax, &bar
    a.raw(b"\x48\x83\x38\x00")                       # cmp qword [rax], 0
    a.j32(b"\x0F\x84", "done")
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + HUD_SYSTEM))    # mov rax, &layer
    a.raw(b"\x48\x8B\x00")                           # mov rax, [rax]   (the current HUD layer)
    a.raw(b"\x48\x85\xC0")                           # test rax, rax
    a.j32(b"\x0F\x84", "done")
    a.raw(b"\x48\xB9" + struct.pack("<Q", base + HUD_MENU_LAYER))  # mov rcx, menus' layer
    a.raw(b"\x48\x39\xC8")                           # cmp rax, rcx
    a.j32(b"\x0F\x84", "done")
    a.raw(b"\x48\x8B\x00")                           # mov rax, [rax]   (its task list)
    a.raw(b"\x48\x85\xC0")                           # test rax, rax
    a.j32(b"\x0F\x84", "done")
    a.raw(b"\x48\x8B\x00")                           # mov rax, [rax]   (its first word)
    a.raw(b"\x48\xB9" + struct.pack("<Q", FREED_FILL))  # mov rcx, freed fill
    a.raw(b"\x48\x39\xC8")                           # cmp rax, rcx
    a.j32(b"\x0F\x84", "done")
    a.rip(b"\xC7\x05", spell_cave + INFO_REQ, b"\x00\x00\x00\x00")  # mov dword [info_req], 0
    a.rip(b"\x48\x8D\x0D", spell_cave + INFO_TEXT)    # lea rcx, [info_text]
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + INFO_BAR))
    a.raw(b"\xFF\xD0")                               # call rax   (the INFORMATION bar)
    a.rip(b"\xFF\x05", spell_cave + INFO_SHOWN)      # inc dword [info_shown]
    a.label("done")
    for i in range(4):
        a.raw(b"\x0F\x10" + bytes([0x84 + 8 * i, 0x24]) + struct.pack("<I", 0x60 + 16 * i))  # movups xmmi, [rsp+..]
    a.raw(b"\x48\x81\xC4\xA0\x00\x00\x00")           # add rsp, 0xA0
    a.raw(b"\x5F\x5E\x5B" + RESTORE)                 # pop rdi, rsi, rbx, then the rest
    a.raw(b"\xC3")
    return a.done32()


def build_anim_update_patch(cave, target, set_motion, change_stat=None, spell_cave=None):
    a = Asm2(cave + CODE2)
    # --- our notices in the INFORMATION bar (INFO_CODE), from any character's update ---
    if spell_cave is not None:
        a.rip(b"\xE8", spell_cave + INFO_CODE)                # call show_info   (returns at once with none asked)
    # --- follower: if a new animation is pending for it, call SetMotion(controller, index2); run its AnimUpdate;
    # then give it the world matrix the Lua script parked at KEYMAT (after the game's own rebuild) ---
    a.rip(b"\x48\x3B\x0D", cave + CTRL2)             # cmp rcx, [ctrl2]
    a.j32(b"\x0F\x85", "main")
    a.rip(b"\x83\x3D", cave + PENDING2, b"\x01")     # cmp dword [pending2], 1
    a.j32(b"\x0F\x85", "fupdate")
    a.rip(b"\xC7\x05", cave + PENDING2, b"\x00\x00\x00\x00")  # mov dword [pending2], 0
    a.raw(SAVE)                                      # 7 pushes: stack now 16-aligned
    a.raw(b"\x48\x83\xEC\x60")                       # sub rsp, 0x60 (shadow space + 4 saved xmm)
    _save_xmm(a)
    a.rip(b"\x8B\x15", cave + INDEX2)                # mov edx, [index2]   (rcx is still the controller)
    a.raw(b"\x0F\x57\xD2\x0F\x57\xDB")               # xorps xmm2, xmm2; xorps xmm3, xmm3 (no blend)
    a.raw(b"\x48\xB8" + struct.pack("<Q", set_motion))  # mov rax, SetMotion
    a.raw(b"\xFF\xD0")                               # call rax
    _restore_xmm(a)
    a.raw(b"\x48\x83\xC4\x60")                       # add rsp, 0x60
    a.raw(RESTORE)
    a.label("fupdate")
    a.raw(b"\x48\x83\xEC\x28")                       # sub rsp, 0x28   (home slots + alignment, as below)
    a.raw(b"\x48\x89\x4C\x24\x20")                   # mov [rsp+0x20], rcx
    a.j32(b"\xE8", "orig")                           # call AnimUpdate
    a.raw(b"\x48\x8B\x4C\x24\x20")                   # mov rcx, [rsp+0x20]
    a.raw(b"\x48\x83\xC4\x28")                       # add rsp, 0x28
    a.raw(b"\xC3")                                   # ret (rax as AnimUpdate left it)
    a.label("main")
    # --- animation: if a new animation is pending for Donald, call SetMotion(controller, index) ---
    a.rip(b"\x48\x3B\x0D", cave + CTRL)              # cmp rcx, [ctrl]
    a.j32(b"\x0F\x85", "damage")
    # --- v2: get him a stats slot from the game (once, when asked) ---
    a.rip(b"\x83\x3D", cave + STATS_REQ, b"\x00")    # cmp dword [stats_req], 0
    a.j32(b"\x0F\x84", "stats_done")
    a.rip(b"\xE8", cave + CODE6)                     # call get_stats_slot
    a.label("stats_done")
    a.rip(b"\x83\x3D", cave + HUD_REQ, b"\x00")      # cmp dword [hud_req], 0
    a.j32(b"\x0F\x84", "hud_done")
    a.rip(b"\xE8", cave + CODE7)                     # call bind_gauge
    a.label("hud_done")
    a.rip(b"\x83\x3D", cave + GAUGE_REQ, b"\x00")    # cmp dword [gauge_req], 0
    a.j32(b"\x0F\x84", "gauge_done")
    a.rip(b"\xE8", cave + CODE8)                     # call make_gauge
    a.label("gauge_done")
    a.rip(b"\x83\x3D", cave + GAUGE_STATE_REQ, b"\x00")  # cmp dword [gauge_state_req], 0
    a.j32(b"\x0F\x84", "state_done")
    a.rip(b"\xE8", cave + CODE10)                    # call gauge_state
    a.label("state_done")
    a.rip(b"\x83\x3D", cave + SPAWN_REQ, b"\x00")    # cmp dword [spawn_req], 0
    a.j32(b"\x0F\x85", "spawn_call")
    a.rip(b"\x83\x3D", cave + FREE_REQ, b"\x00")     # cmp dword [free_req], 0
    a.j32(b"\x0F\x84", "spawn_done")
    a.label("spawn_call")
    a.rip(b"\xE8", cave + CODE13)                    # call spawn_group   (and/or free a group)
    a.label("spawn_done")
    # --- v2: queue his own keyblade's files (once, when asked) ---
    a.rip(b"\x83\x3D", cave + LOAD_ID, b"\x00")      # cmp dword [load_id], 0
    a.j32(b"\x0F\x84", "queued")
    a.rip(b"\xE8", cave + CODE5)                     # call queue_weapon_files
    a.label("queued")
    # --- v2: build the spawned Roxas a real weapon (once, when asked) ---
    a.rip(b"\x83\x3D", cave + CREATE, b"\x01")       # cmp dword [create], 1
    a.j32(b"\x0F\x85", "created")
    a.rip(b"\xE8", cave + CODE4)                     # call create_weapon
    a.label("created")
    # --- the other player's spells: cast them for him, then release them (spells.py, SPELL_CODE) ---
    if spell_cave is not None:
        a.rip(b"\x83\x3D", spell_cave + SPELL_REQ, b"\x00")    # cmp dword [spell_req], 0
        a.j32(b"\x0F\x85", "spell_call")
        a.rip(b"\x83\x3D", spell_cave + SPELL_COUNT, b"\x00")  # cmp dword [spell_count], 0
        a.j32(b"\x0F\x84", "spell_done")
        a.label("spell_call")
        a.rip(b"\xE8", spell_cave + SPELL_CODE)                # call cast_or_release
        a.label("spell_done")
    # Keep his weapon shown: some animations (162, ...) set its hidden bits (+0x124 = 0x700) and only a party
    # member's own weapon slots show it again. Only if [weapon]'s holder (+0x6A0) is this Roxas (u32 at +4).
    a.raw(b"\x50\x52")                               # push rax, rdx   (AnimUpdate may take rdx)
    a.rip(b"\xE8", cave + CODE14)                    # call partner_visibility   (him and his weapon)
    a.rip(b"\xE8", cave + CODE9)                     # call gauge_follow   (his HUD gauge, CODE9)
    a.raw(b"\x5A\x58")                               # pop rdx, rax
    a.rip(b"\x83\x3D", cave + ON, b"\x01")           # cmp dword [on], 1   (partner driven by the other player)
    a.j32(b"\x0F\x85", "damage")
    a.rip(b"\x83\x3D", cave + PENDING, b"\x01")      # cmp dword [pending], 1
    a.j32(b"\x0F\x85", "partner")
    a.rip(b"\xC7\x05", cave + PENDING, b"\x00\x00\x00\x00")  # mov dword [pending], 0
    # AnimUpdate moves the character by (root now - root last frame), last frame's root kept at controller
    # +0xEC. Switching from a move with its own movement (the dodge roll ends 435 units out) left +0xEC there,
    # so the first frame of the new animation moved him 435 units back. Start the new animation from 0.
    a.raw(b"\x48\xC7\x81" + struct.pack("<I", ROOT_PREV) + b"\x00\x00\x00\x00")      # mov qword [rcx+0xEC], 0
    a.raw(b"\x48\xC7\x81" + struct.pack("<I", ROOT_PREV + 8) + b"\x00\x00\x00\x00")  # mov qword [rcx+0xF4], 0
    a.raw(SAVE)                                      # 7 pushes: stack now 16-aligned
    a.raw(b"\x48\x83\xEC\x60")                       # sub rsp, 0x60 (shadow space + 4 saved xmm)
    _save_xmm(a)
    a.rip(b"\x8B\x15", cave + INDEX)                 # mov edx, [index]   (rcx is still the controller)
    a.raw(b"\x0F\x57\xD2\x0F\x57\xDB")               # xorps xmm2, xmm2; xorps xmm3, xmm3 (no blend)
    a.rip(b"\x48\x83\x3D", cave + REACT_MSET, b"\x00")  # cmp qword [react_mset], 0
    a.j32(b"\x0F\x84", "plain_motion")
    a.rip(b"\xE8", cave + CODE12)                    # call react_motion   (a reaction command's animation)
    a.j32(b"\xE9", "motion_done")
    a.label("plain_motion")
    a.raw(b"\x48\xB8" + struct.pack("<Q", set_motion))  # mov rax, SetMotion
    a.raw(b"\xFF\xD0")                               # call rax
    a.label("motion_done")
    _restore_xmm(a)
    a.raw(b"\x48\x83\xC4\x60")                       # add rsp, 0x60
    a.raw(RESTORE)
    # --- partner: run the real AnimUpdate, then drop the movement it accumulated (controller +0xFC). Moves
    # with their own movement (the dodge roll) pushed him along it while the Lua script also moved him along
    # the other player's real path, which already includes it: he jumped ahead and back during the roll. ---
    a.label("partner")
    # AnimUpdate saves rbx/rdi into its caller's home slots (the 0x20 bytes above its return address): leave it
    # those, or it overwrites our saved rcx and the return address to its real caller (that crashed the game).
    a.raw(b"\x48\x83\xEC\x28")                       # sub rsp, 0x28   (home slots + 16-byte alignment)
    a.raw(b"\x48\x89\x4C\x24\x20")                   # mov [rsp+0x20], rcx
    a.j32(b"\xE8", "orig")                           # call AnimUpdate (stolen bytes + jump back)
    a.raw(b"\x48\x8B\x4C\x24\x20")                   # mov rcx, [rsp+0x20]
    a.raw(b"\x48\x83\xC4\x28")                       # add rsp, 0x28
    a.raw(b"\x48\xC7\x81" + struct.pack("<I", ROOT_MOVE) + b"\x00\x00\x00\x00")      # mov qword [rcx+0xFC], 0
    a.raw(b"\xC7\x81" + struct.pack("<I", ROOT_MOVE + 8) + b"\x00\x00\x00\x00")      # mov dword [rcx+0x104], 0
    a.raw(b"\xC3")                                   # ret (to AnimUpdate's caller; rax/al as AnimUpdate left it)
    # --- damage: for each pending (object, change) entry matching this character, call ChangeStat ---
    a.label("damage")
    if change_stat is not None:
        a.rip(b"\x83\x3D", cave + DMG_ANY, b"\x00")  # cmp dword [dmg_any], 0
        a.j32(b"\x0F\x84", "orig")                    # nothing pending: fast path
        a.raw(SAVE + b"\x53\x56")                     # + push rbx, rsi: 9 pushes, stack 16-aligned
        a.raw(b"\x48\x83\xEC\x60")                    # sub rsp, 0x60
        _save_xmm(a)
        a.raw(b"\x48\x89\xCE")                        # mov rsi, rcx
        a.raw(b"\x48\x81\xEE" + struct.pack("<I", CONTROLLER_OFFSET))  # sub rsi, 0x158  (character object)
        a.rip(b"\x48\x8D\x1D", cave + DMG_TABLE)      # lea rbx, [table]
        a.label("loop")
        a.raw(b"\x48\x39\x33")                        # cmp [rbx], rsi
        a.j32(b"\x0F\x85", "next")
        a.raw(b"\x8B\x53\x08")                        # mov edx, [rbx+8]   (change, negative = damage)
        a.raw(b"\x85\xD2")                            # test edx, edx
        a.j32(b"\x0F\x84", "next")
        a.raw(b"\xC7\x43\x08\x00\x00\x00\x00")        # mov dword [rbx+8], 0   (taken)
        a.raw(b"\x48\x89\xF1")                        # mov rcx, rsi
        a.raw(b"\x45\x31\xC0\x45\x31\xC9")            # xor r8d, r8d (stat 0 = HP); xor r9d, r9d
        a.raw(b"\x48\xB8" + struct.pack("<Q", change_stat))  # mov rax, ChangeStat
        a.raw(b"\xFF\xD0")                            # call rax  (runs the death check itself)
        a.label("next")
        a.raw(b"\x48\x83\xC3\x10")                    # add rbx, 16
        a.rip(b"\x48\x8D\x05", cave + DMG_TABLE + 16 * DMG_SLOTS)  # lea rax, [table end]
        a.raw(b"\x48\x39\xC3")                        # cmp rbx, rax
        a.j32(b"\x0F\x82", "loop")                    # jb loop
        _restore_xmm(a)
        a.raw(b"\x48\x83\xC4\x60")                    # add rsp, 0x60
        a.raw(b"\x5E\x5B" + RESTORE)                  # pop rsi, rbx, then the rest
    a.label("orig")
    a.raw(ANIM_UPDATE_ORIGINAL)
    a.rip(b"\xE9", target + len(ANIM_UPDATE_ORIGINAL))  # jmp back
    return a.done32()


def build_get_stats_slot(cave, base):
    """CODE6, called from patch 2 like CODE4: if the gauge's stand-in character (STAND_IN) has no stats slot, get
    one from the game's allocator (see STATS_REQ). [STATS_RESULT] = the slot."""
    a = Asm2(cave + CODE6)
    a.raw(SAVE)
    a.raw(b"\x53\x56\x57")                           # push rbx, rsi, rdi   (aligned, as in CODE4)
    a.raw(b"\x48\x81\xEC\xA0\x00\x00\x00")           # sub rsp, 0xA0
    for i in range(4):
        a.raw(b"\x0F\x11" + bytes([0x84 + 8 * i, 0x24]) + struct.pack("<I", 0x60 + 16 * i))  # movups [rsp+..], xmmi
    a.rip(b"\xC7\x05", cave + STATS_REQ, b"\x00\x00\x00\x00")  # mov dword [stats_req], 0   (once)
    a.rip(b"\x48\x8B\x3D", cave + STAND_IN)          # mov rdi, [stand_in]   (the gauge's character, not him)
    a.raw(b"\x48\x85\xFF")                           # test rdi, rdi
    a.j32(b"\x0F\x84", "done")
    a.raw(b"\x48\x8B\x87" + struct.pack("<I", 0x5C0))  # mov rax, [rdi + 0x5C0]
    a.raw(b"\x48\x85\xC0")                           # test rax, rax
    a.j32(b"\x0F\x85", "have")                       # (already has one)
    a.raw(b"\xB9" + struct.pack("<I", STATS_CHARACTER))  # mov ecx, 14   (character: Roxas)
    a.raw(b"\xBA\xFF\xFF\xFF\xFF")                   # mov edx, -1
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + NEW_STATS_SLOT))
    a.raw(b"\xFF\xD0")                               # call rax
    a.raw(b"\x48\x85\xC0")                           # test rax, rax
    a.j32(b"\x0F\x84", "done")
    a.raw(b"\x48\x89\x87" + struct.pack("<I", 0x5C0))  # mov [rdi + 0x5C0], rax   (owner +0x268 left 0)
    a.label("have")
    a.rip(b"\x48\x89\x05", cave + STATS_RESULT)      # mov [stats_result], rax
    a.label("done")
    for i in range(4):
        a.raw(b"\x0F\x10" + bytes([0x84 + 8 * i, 0x24]) + struct.pack("<I", 0x60 + 16 * i))  # movups xmmi, [rsp+..]
    a.raw(b"\x48\x81\xC4\xA0\x00\x00\x00")           # add rsp, 0xA0
    a.raw(b"\x5F\x5E\x5B")                           # pop rdi, rsi, rbx
    a.raw(RESTORE)
    a.raw(b"\xC3")                                   # ret
    return a.done32()


def build_bind_gauge(cave, base):
    """CODE7, called from patch 2 (rcx = Roxas's controller): bind party gauge [HUD_REQ] (1 or 2) to him."""
    a = Asm2(cave + CODE7)
    a.raw(SAVE)
    a.raw(b"\x53\x56\x57")                           # push rbx, rsi, rdi
    a.raw(b"\x48\x81\xEC\xA0\x00\x00\x00")           # sub rsp, 0xA0
    for i in range(4):
        a.raw(b"\x0F\x11" + bytes([0x84 + 8 * i, 0x24]) + struct.pack("<I", 0x60 + 16 * i))  # movups [rsp+..], xmmi
    a.raw(b"\x48\x8D\xB9" + struct.pack("<i", -CONTROLLER_OFFSET))  # lea rdi, [rcx - 0x158]   (Roxas)
    a.rip(b"\x8B\x1D", cave + HUD_REQ)               # mov ebx, [hud_req]   (gauge 1 or 2)
    a.rip(b"\xC7\x05", cave + HUD_REQ, b"\x00\x00\x00\x00")  # mov dword [hud_req], 0   (once)
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + PARTY_GAUGES - 8))
    a.raw(b"\x48\x8B\x0C\xD8")                       # mov rcx, [rax + rbx*8]   (the gauge)
    a.raw(b"\x48\x85\xC9")                           # test rcx, rcx
    a.j32(b"\x0F\x84", "done")
    a.raw(b"\x48\x89\xFA")                           # mov rdx, rdi           (character)
    a.raw(b"\x44\x8D\x43\xFF")                       # lea r8d, [rbx - 1]     (index 0 / 1)
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + BIND_GAUGE))
    a.raw(b"\xFF\xD0")                               # call rax
    a.label("done")
    for i in range(4):
        a.raw(b"\x0F\x10" + bytes([0x84 + 8 * i, 0x24]) + struct.pack("<I", 0x60 + 16 * i))  # movups xmmi, [rsp+..]
    a.raw(b"\x48\x81\xC4\xA0\x00\x00\x00")           # add rsp, 0xA0
    a.raw(b"\x5F\x5E\x5B")                           # pop rdi, rsi, rbx
    a.raw(RESTORE)
    a.raw(b"\xC3")                                   # ret
    return a.done32()


def build_make_gauge(cave, base):
    """CODE8, called from patch 2: make his gauge if there is none, bind it to the stand-in character (STAND_IN)."""
    a = Asm2(cave + CODE8)
    a.raw(SAVE)
    a.raw(b"\x53\x56\x57")                           # push rbx, rsi, rdi
    a.raw(b"\x48\x81\xEC\xA0\x00\x00\x00")           # sub rsp, 0xA0
    for i in range(4):
        a.raw(b"\x0F\x11" + bytes([0x84 + 8 * i, 0x24]) + struct.pack("<I", 0x60 + 16 * i))  # movups [rsp+..], xmmi
    a.rip(b"\xC7\x05", cave + GAUGE_REQ, b"\x00\x00\x00\x00")  # mov dword [gauge_req], 0   (once)
    a.rip(b"\x48\x8B\x3D", cave + STAND_IN)          # mov rdi, [stand_in]   (the gauge's character)
    a.raw(b"\x48\x85\xFF")                           # test rdi, rdi
    a.j32(b"\x0F\x84", "done")
    a.rip(b"\x48\x8B\x1D", cave + GAUGE_OBJ)         # mov rbx, [gauge_obj]
    a.raw(b"\x48\x85\xDB")                           # test rbx, rbx
    a.j32(b"\x0F\x85", "bind")
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + HUD_ALLOCATOR))
    a.raw(b"\x48\x8B\x00")                           # mov rax, [rax]
    a.raw(b"\x48\x85\xC0")                           # test rax, rax
    a.j32(b"\x0F\x84", "done")
    a.raw(b"\x48\x8B\x48\x28")                       # mov rcx, [rax + 0x28]
    a.raw(b"\x48\x8B\x01")                           # mov rax, [rcx]
    a.raw(b"\xBA" + struct.pack("<I", GAUGE_SIZE))   # mov edx, 0x1710
    a.raw(b"\x45\x31\xC0")                           # xor r8d, r8d
    a.raw(b"\xFF\x50\x08")                           # call [rax + 8]    (allocate)
    a.raw(b"\x48\x85\xC0")                           # test rax, rax
    a.j32(b"\x0F\x84", "done")
    a.raw(b"\x48\x89\xC3")                           # mov rbx, rax
    a.raw(b"\x48\x89\xC1")                           # mov rcx, rax
    a.raw(b"\x31\xD2")                               # xor edx, edx
    a.raw(b"\x41\xB8" + struct.pack("<I", GAUGE_SIZE))  # mov r8d, 0x1710
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + MEMSET))
    a.raw(b"\xFF\xD0")                               # call rax   (clear)
    a.raw(b"\x48\x89\xD9")                           # mov rcx, rbx
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + GAUGE_CTOR))
    a.raw(b"\xFF\xD0")                               # call rax   (constructor)
    a.rip(b"\x48\x89\x1D", cave + GAUGE_OBJ)         # mov [gauge_obj], rbx
    a.label("bind")
    a.rip(b"\x48\x89\x3D", cave + ROXAS_PTR)         # mov [roxas_ptr], rdi
    a.raw(b"\x48\x89\xD9")                           # mov rcx, rbx           (gauge)
    a.raw(b"\x48\x89\xFA")                           # mov rdx, rdi           (stand-in)
    a.raw(b"\x41\xB8" + struct.pack("<I", GAUGE_INDEX))  # mov r8d, index
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + BIND_GAUGE))
    a.raw(b"\xFF\xD0")                               # call rax
    a.raw(b"\x48\x89\xD9")                           # mov rcx, rbx           (gauge)
    a.rip(b"\xE8", cave + CODE11)                    # call regroup   (same frame: no boss bar flash)
    a.label("done")
    for i in range(4):
        a.raw(b"\x0F\x10" + bytes([0x84 + 8 * i, 0x24]) + struct.pack("<I", 0x60 + 16 * i))  # movups xmmi, [rsp+..]
    a.raw(b"\x48\x81\xC4\xA0\x00\x00\x00")           # add rsp, 0xA0
    a.raw(b"\x5F\x5E\x5B")                           # pop rdi, rsi, rbx
    a.raw(RESTORE)
    a.raw(b"\xC3")                                   # ret
    return a.done32()


def build_gauge_follow(cave, base):
    """CODE9, called from patch 2 (rax and rdx saved there; rcx = Roxas's controller, kept)."""
    a = Asm2(cave + CODE9)
    # His HUD gauge (GAUGE_OBJ) shows the stand-in character (STAND_IN), kept at Sora's position
    a.rip(b"\x48\x8B\x15", cave + STAND_IN)          # mov rdx, [stand_in]
    a.raw(b"\x48\x85\xD2")                           # test rdx, rdx
    a.j32(b"\x0F\x84", "gauge_kept")
    a.rip(b"\x48\x8B\x05", cave + GAUGE_OBJ)         # mov rax, [gauge_obj]
    a.raw(b"\x48\x85\xC0")                           # test rax, rax
    a.j32(b"\x0F\x84", "gauge_pos")
    a.raw(b"\x48\x89\x50\x40")                       # mov [rax + 0x40], rdx
    a.label("gauge_pos")
    a.rip(b"\x48\x89\x15", cave + ROXAS_PTR)         # mov [roxas_ptr], rdx   ("party member 3")
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + PARTY_TABLE))  # mov rax, party table
    a.raw(b"\x48\x8B\x00")                           # mov rax, [rax]         (Sora)
    a.raw(b"\x48\x85\xC0")                           # test rax, rax
    a.j32(b"\x0F\x84", "gauge_kept")
    a.raw(b"\x51")                                   # push rcx
    a.raw(b"\x48\x8B\x88\x70\x06\x00\x00")           # mov rcx, [rax + 0x670]   (Sora's position x, y)
    a.raw(b"\x48\x89\x8A\x70\x06\x00\x00")           # mov [rdx + 0x670], rcx
    a.raw(b"\x8B\x88\x78\x06\x00\x00")               # mov ecx, [rax + 0x678]   (z)
    a.raw(b"\x89\x8A\x78\x06\x00\x00")               # mov [rdx + 0x678], ecx
    a.raw(b"\x59")                                   # pop rcx
    a.label("gauge_kept")
    a.raw(b"\xC3")                                   # ret
    return a.done32()


def build_gauge_state(cave, base):
    """CODE10, called from patch 2 like CODE8: refresh his gauge's low-HP look (exe+0x1824A0), once."""
    a = Asm2(cave + CODE10)
    a.raw(SAVE)
    a.raw(b"\x53\x56\x57")                           # push rbx, rsi, rdi
    a.raw(b"\x48\x81\xEC\xA0\x00\x00\x00")           # sub rsp, 0xA0
    for i in range(4):
        a.raw(b"\x0F\x11" + bytes([0x84 + 8 * i, 0x24]) + struct.pack("<I", 0x60 + 16 * i))  # movups [rsp+..], xmmi
    a.rip(b"\x8B\x3D", cave + GAUGE_STATE_REQ)        # mov edi, [gauge_state_req]
    a.rip(b"\xC7\x05", cave + GAUGE_STATE_REQ, b"\x00\x00\x00\x00")  # mov dword [gauge_state_req], 0
    a.rip(b"\x48\x8B\x1D", cave + GAUGE_TARGET)      # mov rbx, [gauge_target]   (another gauge: the player's)
    a.rip(b"\x48\xC7\x05", cave + GAUGE_TARGET, b"\x00\x00\x00\x00")  # mov qword [gauge_target], 0
    a.raw(b"\x48\x85\xDB")                           # test rbx, rbx
    a.j32(b"\x0F\x85", "have")
    a.rip(b"\x48\x8B\x1D", cave + GAUGE_OBJ)         # mov rbx, [gauge_obj]
    a.raw(b"\x48\x85\xDB")                           # test rbx, rbx
    a.j32(b"\x0F\x84", "done")
    a.label("have")
    a.raw(b"\x48\x89\xD9")                           # mov rcx, rbx
    a.raw(b"\x83\xFF\x03")                           # cmp edi, 3
    a.j32(b"\x0F\x84", "down")
    a.raw(b"\x83\xFF\x04")                           # cmp edi, 4
    a.j32(b"\x0F\x84", "down")
    a.raw(b"\x83\xFF\x02")                           # cmp edi, 2
    a.j32(b"\x0F\x84", "hit")
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + GAUGE_STATE_UPDATE))
    a.raw(b"\xFF\xD0")                               # call rax   (state, ring)
    a.raw(b"\x48\x8D\x4B\x50")                       # lea rcx, [rbx + 0x50]   (the face)
    a.raw(b"\x8B\x53\x20")                           # mov edx, [rbx + 0x20]   (state)
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + GAUGE_FACE))
    a.raw(b"\xFF\xD0")                               # call rax   (the state's face)
    a.j32(b"\xE9", "done")
    a.label("hit")
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + GAUGE_HIT))
    a.raw(b"\xFF\xD0")                               # call rax   (hurt face, ring flash)
    a.j32(b"\xE9", "done")
    # 3: knocked out (revive.py): state 2 and its face. 4: back to normal (state 0 and its face) without the refresh
    # above, for the player's own gauge: the refresh also reset its Drive gauge's MAX (user-tested 2026-10-22).
    a.label("down")
    a.raw(b"\xBA\x02\x00\x00\x00")                   # mov edx, 2
    a.raw(b"\x83\xFF\x04")                           # cmp edi, 4
    a.j32(b"\x0F\x85", "face")
    a.raw(b"\x31\xD2")                               # xor edx, edx
    a.label("face")
    a.raw(b"\x89\x53\x20")                           # mov [rbx + 0x20], edx   (state)
    a.raw(b"\x48\x8D\x4B\x50")                       # lea rcx, [rbx + 0x50]
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + GAUGE_FACE))
    a.raw(b"\xFF\xD0")                               # call rax
    a.label("done")
    for i in range(4):
        a.raw(b"\x0F\x10" + bytes([0x84 + 8 * i, 0x24]) + struct.pack("<I", 0x60 + 16 * i))  # movups xmmi, [rsp+..]
    a.raw(b"\x48\x81\xC4\xA0\x00\x00\x00")           # add rsp, 0xA0
    a.raw(b"\x5F\x5E\x5B")                           # pop rdi, rsi, rbx
    a.raw(RESTORE)
    a.raw(b"\xC3")                                   # ret
    return a.done32()


def build_partner_visibility(cave):
    """CODE14, called from patch 2 during the partner's AnimUpdate (rcx = his controller; rax and rdx saved by the
    caller): keep his weapon shown, or (PARTNER_HIDE) hide him and it."""
    a = Asm2(cave + CODE14)
    # While a Drive form character stands in for him (PARTNER_HIDE), he and his weapon are hidden instead: his fade
    # (+0xA08) held at 0 every frame (the game raises it again; he has no delete flag, +0x9B8 bit 4, so 0 only
    # hides him) and the weapon's hidden bits set.
    a.rip(b"\x83\x3D", cave + PARTNER_HIDE, b"\x00")  # cmp dword [partner_hide], 0
    a.j32(b"\x0F\x84", "weapon")
    a.raw(b"\xC7\x81" + struct.pack("<i", FADE - CONTROLLER_OFFSET) + b"\x00\x00\x00\x00")  # mov [rcx-0x158+0xA08], 0.0
    # (and the hidden bits a weapon has, +0x124: the fade alone flickered, the game raising it between frames)
    a.raw(b"\x81\x89" + struct.pack("<i", 0x124 - CONTROLLER_OFFSET) + struct.pack("<I", 0x180))  # or [rcx-0x158+0x124], 0x180
    # The form character stands where he does, every frame: his position and facing (smoothed by the Lua script)
    # into its puppet slot (FORM_SLOT), not the other player's as they arrive (30 a second: it jittered).
    # (not when he's below the floor already: a second update in one frame copied that, and the form character
    # vanished for a frame now and then, user-tested)
    a.raw(b"\x81\xB9" + struct.pack("<i", 0x674 - CONTROLLER_OFFSET) + struct.pack("<f", HIDE_DEPTH))  # cmp [y], depth
    a.j32(b"\x0F\x84", "weapon")
    a.rip(b"\x48\x8D\x05", cave + PUPPETS + PUPPET_SIZE * FORM_SLOT)  # lea rax, [form puppet]
    a.raw(b"\x48\x8B\x91" + struct.pack("<i", 0x670 - CONTROLLER_OFFSET))  # mov rdx, [rcx-0x158+0x670]   (x, y)
    a.raw(b"\x48\x89\x50\x10")                       # mov [rax + 0x10], rdx
    a.raw(b"\x8B\x91" + struct.pack("<i", 0x678 - CONTROLLER_OFFSET))  # mov edx, [rcx-0x158+0x678]   (z)
    a.raw(b"\x89\x50\x18")                           # mov [rax + 0x18], edx
    a.raw(b"\x8B\x91" + struct.pack("<i", 0x68C - CONTROLLER_OFFSET))  # mov edx, [rcx-0x158+0x68C]   (yaw)
    a.raw(b"\x89\x50\x1C")                           # mov [rax + 0x1C], edx
    # ... and his facing (+0x680: sin, 0, cos), straight into the form character: the puppet code sets only its
    # yaw, and its own logic turned it for half a second every few seconds (user-tested 2026-10-21)
    a.raw(b"\x48\x8B\x00")                           # mov rax, [rax]   (its controller)
    a.raw(b"\x48\x85\xC0")                           # test rax, rax
    a.j32(b"\x0F\x84", "faced")
    a.raw(b"\x48\x8B\x91" + struct.pack("<i", 0x680 - CONTROLLER_OFFSET))  # mov rdx, [rcx-0x158+0x680]
    a.raw(b"\x48\x89\x90" + struct.pack("<i", 0x680 - CONTROLLER_OFFSET))  # mov [rax-0x158+0x680], rdx
    a.raw(b"\x8B\x91" + struct.pack("<i", 0x688 - CONTROLLER_OFFSET))  # mov edx, [rcx-0x158+0x688]
    a.raw(b"\x89\x90" + struct.pack("<i", 0x688 - CONTROLLER_OFFSET))  # mov [rax-0x158+0x688], edx
    a.label("faced")
    # ... then he goes below the floor until the Lua script puts him back next frame: standing where the form
    # character stands, the two pushed each other apart (both jittered, ~35 units, user-tested 2026-10-21).
    a.raw(b"\xC7\x81" + struct.pack("<i", 0x674 - CONTROLLER_OFFSET) + struct.pack("<f", HIDE_DEPTH))  # mov [y], depth
    a.label("weapon")
    a.rip(b"\x48\x8B\x05", cave + WEAPON)            # mov rax, [weapon]
    a.raw(b"\x48\x85\xC0")                           # test rax, rax
    a.j32(b"\x0F\x84", "shown")
    a.raw(b"\x8B\x91" + struct.pack("<i", 4 - CONTROLLER_OFFSET))  # mov edx, [rcx - 0x158 + 4]   (his handle)
    a.raw(b"\x39\x90" + struct.pack("<I", 0x6A0))    # cmp [rax + 0x6A0], edx
    a.j32(b"\x0F\x85", "shown")
    a.raw(b"\xC7\x80" + struct.pack("<I", 0x124) + b"\x00\x00\x00\x00")  # mov dword [rax + 0x124], 0
    a.rip(b"\x83\x3D", cave + PARTNER_HIDE, b"\x00")  # cmp dword [partner_hide], 0
    a.j32(b"\x0F\x84", "shown")
    a.raw(b"\xC7\x80" + struct.pack("<I", 0x124) + struct.pack("<I", 0x180))  # mov dword [rax + 0x124], 0x180
    a.label("shown")
    a.raw(b"\xC3")                                   # ret
    return a.done32()


def build_spawn_group(cave, base):
    """CODE13, called from patch 2 like CODE10: spawn this room's spawn list [SPAWN_REQ], once (exe+0x3A4E80)."""
    a = Asm2(cave + CODE13)
    a.raw(SAVE)
    a.raw(b"\x53\x56\x57")                           # push rbx, rsi, rdi
    a.raw(b"\x48\x81\xEC\xA0\x00\x00\x00")           # sub rsp, 0xA0
    for i in range(4):
        a.raw(b"\x0F\x11" + bytes([0x84 + 8 * i, 0x24]) + struct.pack("<I", 0x60 + 16 * i))  # movups [rsp+..], xmmi
    # First a file group to free, if asked (FREE_REQ: the last room's Drive form files, form_standin): files kept
    # past a room change sat after his keyblade's group, which then moved them under a form character (crash).
    a.rip(b"\x8B\x0D", cave + FREE_REQ)              # mov ecx, [free_req]
    a.raw(b"\x85\xC9")                               # test ecx, ecx
    a.j32(b"\x0F\x84", "no_free")
    a.rip(b"\xC7\x05", cave + FREE_REQ, b"\x00\x00\x00\x00")  # mov dword [free_req], 0   (once)
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + FREE_GROUP))
    a.raw(b"\xFF\xD0")                               # call rax   (that group's files)
    a.label("no_free")
    a.rip(b"\x83\x3D", cave + SPAWN_REQ, b"\x00")    # cmp dword [spawn_req], 0
    a.j32(b"\x0F\x84", "ran")
    a.rip(b"\x8B\x1D", base + SPAWN_COUNT)        # mov ebx, [table count]   (the groups before ours)
    a.rip(b"\x8B\x0D", cave + SPAWN_REQ)             # mov ecx, [spawn_req]   (the name)
    a.rip(b"\xC7\x05", cave + SPAWN_REQ, b"\x00\x00\x00\x00")  # mov dword [spawn_req], 0   (once)
    a.raw(b"\x31\xD2")                               # xor edx, edx
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + SPAWN_GROUP))
    a.raw(b"\xFF\xD0")                               # call rax
    # The room load then runs each group's controller (exe+0x3A4E10 -> 0x3FF550, which builds its characters);
    # mid-room nothing does. Not that pass: it ran every group of the room again (a second player, the party at
    # the entrance, the save point's characters: user-tested). Only the controllers our call added.
    a.label("run_next")
    a.rip(b"\x3B\x1D", base + SPAWN_COUNT)        # cmp ebx, [table count]
    a.j32(b"\x0F\x8D", "ran")                        # jge ran
    a.raw(b"\x48\x63\xC3")                           # movsxd rax, ebx
    a.raw(b"\x48\xC1\xE0\x04")                       # shl rax, 4
    a.raw(b"\x48\xB9" + struct.pack("<Q", base + SPAWN_TABLE + 8))  # mov rcx, table + 8
    a.raw(b"\x48\x8B\x0C\x08")                       # mov rcx, [rax + rcx]   (its controller)
    a.raw(b"\x48\x85\xC9")                           # test rcx, rcx
    a.j32(b"\x0F\x84", "skip")
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + SPAWN_RUN_ONE))
    a.raw(b"\xFF\xD0")                               # call rax
    a.label("skip")
    a.raw(b"\xFF\xC3")                               # inc ebx
    a.j32(b"\xE9", "run_next")
    a.label("ran")
    for i in range(4):
        a.raw(b"\x0F\x10" + bytes([0x84 + 8 * i, 0x24]) + struct.pack("<I", 0x60 + 16 * i))  # movups xmmi, [rsp+..]
    a.raw(b"\x48\x81\xC4\xA0\x00\x00\x00")           # add rsp, 0xA0
    a.raw(b"\x5F\x5E\x5B")                           # pop rdi, rsi, rbx
    a.raw(RESTORE)
    a.raw(b"\xC3")                                   # ret
    return a.done32()


def build_react_motion(cave, base):
    """CODE12(rcx = his controller, edx = entry), called from patch 2 instead of SetMotion while REACT_MSET is set:
    play entry `edx` of that move set (see REACT_MSET) through the game's motion setter, which looks in the
    controller's second move set (+8) first; then put his +8 back and mark the entry as playing (+0x28), so patch 1
    keeps his AI from switching away (it sees the requested index already playing)."""
    a = Asm2(cave + CODE12)
    a.raw(b"\x53\x56")                               # push rbx, rsi   (entered at 8 mod 16: now 8 again)
    a.raw(b"\x48\x83\xEC\x28")                       # sub rsp, 0x28   (aligned, home slots + one spare)
    a.raw(b"\x48\x89\xCB")                           # mov rbx, rcx
    a.raw(b"\x89\xD6")                               # mov esi, edx
    a.raw(b"\x48\x8B\x43\x08")                       # mov rax, [rbx + 8]
    a.raw(b"\x48\x89\x44\x24\x20")                   # mov [rsp + 0x20], rax   (his own second set, if any)
    a.rip(b"\x48\x8B\x05", cave + REACT_MSET)        # mov rax, [react_mset]
    a.raw(b"\x48\x89\x43\x08")                       # mov [rbx + 8], rax
    a.raw(b"\x0F\x57\xD2\x0F\x57\xDB")               # xorps xmm2, xmm2; xorps xmm3, xmm3
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + MOTION_BY_ENTRY))
    a.raw(b"\xFF\xD0")                               # call rax   (rcx, edx unchanged)
    a.raw(b"\x48\x8B\x44\x24\x20")                   # mov rax, [rsp + 0x20]
    a.raw(b"\x48\x89\x43\x08")                       # mov [rbx + 8], rax
    a.raw(b"\x89\x73\x28")                           # mov [rbx + 0x28], esi
    a.raw(b"\x48\x83\xC4\x28")                       # add rsp, 0x28
    a.raw(b"\x5E\x5B")                               # pop rsi, rbx
    a.raw(b"\xC3")                                   # ret
    return a.done32()


def _party_guard(a, cave, base, elsewhere):
    """In PUPPET1 / PUPPET2, right after a puppet is found (rax = its entry, rcx = the controller): a party slot
    (PARTY_SLOTS) whose character is no longer party member 1 or 2, or a copy slot (COPY_GUARD) whose character isn't
    that copy's object entry, is cleared and passed on as no puppet. (A Drive form removes a member, a door the copies:
    until main.py notices, a slot pointed at freed memory, where another character could be built: the game crashed
    on Valor with Donald copied, and through a door in Wisdom with the party parked, user-tested 2026-10-22.)"""
    first, last = cave + PUPPETS + PUPPET_SIZE * PARTY_SLOTS[0], cave + PUPPETS + PUPPET_SIZE * (PARTY_SLOTS[-1] + 1)
    # a copy's weapon slot: only while the weapon is still held by that copy (its +0x6A0 = the handle party_sync
    # keeps in the entry's last field, WEAPON_TAG: a door freed the weapons and the game overflowed its stack,
    # user-tested 2026-10-22)
    for n, slot in enumerate(COPY_WEAPON_SLOTS):
        a.rip(b"\x4C\x8D\x1D", cave + PUPPETS + PUPPET_SIZE * slot)  # lea r11, [weapon slot]
        a.raw(b"\x4C\x39\xD8")                       # cmp rax, r11
        a.j32(b"\x0F\x85", f"guard_weapon{n}")
        a.raw(b"\x44\x8B\x99" + struct.pack("<i", 0x6A0 - CONTROLLER_OFFSET))  # mov r11d, [rcx - 0x158 + 0x6A0]
        a.raw(b"\x44\x3B\x58" + bytes([WEAPON_TAG]))  # cmp r11d, [rax + tag]
        a.j32(b"\x0F\x84", "guard_ok")
        a.j32(b"\xE9", "guard_fail")
        a.label(f"guard_weapon{n}")
    for n, slot in enumerate(COPY_GUARD):
        a.rip(b"\x4C\x8D\x1D", cave + PUPPETS + PUPPET_SIZE * slot)  # lea r11, [copy slot]
        a.raw(b"\x4C\x39\xD8")                       # cmp rax, r11
        a.j32(b"\x0F\x85", f"guard_copy{n}")
        a.rip(b"\x44\x0F\xB7\x1D", cave + GUARD_ENTRIES + 2 * n)  # movzx r11d, word [guard entry n]
        a.raw(b"\x66\x44\x39\x99" + struct.pack("<i", ENTRY_ID - CONTROLLER_OFFSET))  # cmp [rcx - 0x158 + 0x914], r11w
        a.j32(b"\x0F\x84", "guard_ok")
        a.j32(b"\xE9", "guard_fail")
        a.label(f"guard_copy{n}")
    a.rip(b"\x4C\x8D\x1D", first)                   # lea r11, [first party slot]
    a.raw(b"\x4C\x39\xD8")                           # cmp rax, r11
    a.j32(b"\x0F\x82", "guard_ok")                   # jb   (not a party slot)
    a.rip(b"\x4C\x8D\x1D", last)                    # lea r11, [past the last]
    a.raw(b"\x4C\x39\xD8")                           # cmp rax, r11
    a.j32(b"\x0F\x83", "guard_ok")                   # jae
    for member in (1, 2):
        a.rip(b"\x4C\x8B\x1D", base + PARTY_TABLE + 8 * member)  # mov r11, [party member]
        a.raw(b"\x49\x81\xC3" + struct.pack("<I", CONTROLLER_OFFSET))  # add r11, 0x158
        a.raw(b"\x4C\x39\xD9")                       # cmp rcx, r11
        a.j32(b"\x0F\x84", "guard_ok")
    a.label("guard_fail")
    a.raw(b"\x48\xC7\x00\x00\x00\x00\x00")           # mov qword [rax], 0   (let go)
    a.rip(b"\xE9", elsewhere)                        # not a puppet
    a.label("guard_ok")


def build_puppet_set_motion(cave, target):
    """PUPPET1, where patch 1's jump lands: SetMotion on a puppet (a controller in PUPPETS) plays the puppet's
    animation instead, as patch 1 does for the partner; anything else goes on to patch 1 (CODE1)."""
    a = Asm2(cave + PUPPET1)
    a.rip(b"\x48\x8D\x05", cave + PUPPETS)           # lea rax, [puppets]
    a.raw(b"\x41\xBA" + struct.pack("<I", PUPPET_SLOTS))  # mov r10d, slots
    a.label("next")
    a.raw(b"\x48\x3B\x08")                           # cmp rcx, [rax]
    a.j32(b"\x0F\x84", "puppet")
    a.raw(b"\x48\x83\xC0" + bytes([PUPPET_SIZE]))    # add rax, size
    a.raw(b"\x41\xFF\xCA")                           # dec r10d
    a.j32(b"\x0F\x85", "next")
    a.rip(b"\xE9", cave + CODE1)                     # not a puppet: patch 1
    a.label("puppet")
    _party_guard(a, cave, target - SET_MOTION, cave + CODE1)
    a.raw(b"\x49\xBB" + struct.pack("<Q", target + SET_MOTION_NESTED_RET))  # mov r11, inner call's return address
    a.raw(b"\x4C\x39\x1C\x24")                       # cmp [rsp], r11   (the stance-change inner call: as asked)
    a.j32(b"\x0F\x84", "orig")
    a.rip(b"\x83\x3D", cave + DEPTH, b"\x00")        # cmp dword [depth], 0   (a call inside ours: as asked)
    a.j32(b"\x0F\x85", "orig")
    a.raw(b"\x8B\x50\x08")                           # mov edx, [rax + 8]   (its animation)
    a.raw(b"\x3B\x51\x28")                           # cmp edx, [rcx + 0x28]   (already playing)
    a.j32(b"\x0F\x85", "swap")
    a.raw(b"\xB0\x01\xC3")                           # mov al, 1; ret
    a.label("swap")
    a.rip(b"\xFF\x05", cave + DEPTH)                 # inc dword [depth]
    a.raw(b"\x48\x83\xEC\x28")                       # sub rsp, 0x28
    a.j32(b"\xE8", "orig")                           # call SetMotion (its animation)
    a.raw(b"\x48\x83\xC4\x28")                       # add rsp, 0x28
    a.rip(b"\xFF\x0D", cave + DEPTH)                 # dec dword [depth]
    a.raw(b"\xC3")                                   # ret
    a.label("orig")
    a.raw(SET_MOTION_ORIGINAL)
    a.rip(b"\xE9", target + len(SET_MOTION_ORIGINAL))  # jmp back
    return a.done32()


def build_puppet_anim_update(cave, target, set_motion):
    """PUPPET2, where patch 2's jump lands: AnimUpdate on a puppet: start its pending animation (as patch 2 does
    for the partner), put it where it should be (position, yaw), run the real AnimUpdate, and drop the movement
    the animation added. Anything else goes on to patch 2 (CODE2)."""
    a = Asm2(cave + PUPPET2)
    a.rip(b"\x48\x8D\x05", cave + PUPPETS)           # lea rax, [puppets]
    a.raw(b"\x41\xBA" + struct.pack("<I", PUPPET_SLOTS))  # mov r10d, slots
    a.label("next")
    a.raw(b"\x48\x3B\x08")                           # cmp rcx, [rax]
    a.j32(b"\x0F\x84", "puppet")
    a.raw(b"\x48\x83\xC0" + bytes([PUPPET_SIZE]))    # add rax, size
    a.raw(b"\x41\xFF\xCA")                           # dec r10d
    a.j32(b"\x0F\x85", "next")
    a.rip(b"\xE9", cave + CODE2)                     # not a puppet: patch 2
    a.label("puppet")
    _party_guard(a, cave, target - ANIM_UPDATE, cave + CODE2)
    a.raw(b"\x83\x78\x0C\x01")                       # cmp dword [rax + 0xC], 1   (pending)
    a.j32(b"\x0F\x85", "pose")
    a.raw(b"\xC7\x40\x0C\x00\x00\x00\x00")           # mov dword [rax + 0xC], 0
    a.raw(b"\x48\xC7\x81" + struct.pack("<I", ROOT_PREV) + b"\x00\x00\x00\x00")      # mov qword [rcx+0xEC], 0
    a.raw(b"\x48\xC7\x81" + struct.pack("<I", ROOT_PREV + 8) + b"\x00\x00\x00\x00")  # mov qword [rcx+0xF4], 0
    a.raw(SAVE)                                      # 7 pushes: stack now 16-aligned
    a.raw(b"\x48\x83\xEC\x60")                       # sub rsp, 0x60
    _save_xmm(a)
    a.raw(b"\x8B\x50\x08")                           # mov edx, [rax + 8]
    # A blend from the animation playing (SetMotion's xmm2 > 0: the controller's +0x48, exe+0x3C8B98): with none,
    # a form character snapped into each move where Sora eases in (user-tested 2026-10-21). PUPPET_BLEND, tunable.
    a.raw(b"\x0F\x57\xDB")                           # xorps xmm3, xmm3
    a.raw(b"\x0F\x57\xD2")                           # xorps xmm2, xmm2
    # (only the form character's slot: with the blend, its keyblades' animations crashed the game when it walked,
    # exe+0x1C3B08, user-tested 2026-10-21; they follow its hands anyway)
    a.rip(b"\x4C\x8D\x1D", cave + PUPPETS + PUPPET_SIZE * FORM_SLOT)  # lea r11, [form puppet]
    a.raw(b"\x4C\x39\xD8")                           # cmp rax, r11
    a.j32(b"\x0F\x85", "no_blend")
    a.rip(b"\xF3\x0F\x10\x15", cave + PUPPET_BLEND)  # movss xmm2, [puppet_blend]
    a.label("no_blend")
    a.raw(b"\x48\xB8" + struct.pack("<Q", set_motion))  # mov rax, SetMotion
    a.raw(b"\xFF\xD0")                               # call rax
    _restore_xmm(a)
    a.raw(b"\x48\x83\xC4\x60")                       # add rsp, 0x60
    a.raw(RESTORE)
    a.label("pose")
    obj = -CONTROLLER_OFFSET
    # The knocked-out player (revive.py, slot DOWN_SLOT) keeps their own height: the game drops them onto the floor
    # (held in the air where a hit or a glide left them, they floated, user-tested 2026-10-22).
    a.rip(b"\x4C\x8D\x1D", cave + PUPPETS + PUPPET_SIZE * DOWN_SLOT)  # lea r11, [down puppet]
    a.raw(b"\x4C\x39\xD8")                           # cmp rax, r11
    a.j32(b"\x0F\x85", "pose_xy")
    a.raw(b"\x44\x8B\x50\x10")                       # mov r10d, [rax + 0x10]   (x)
    a.raw(b"\x44\x89\x91" + struct.pack("<i", obj + 0x670))  # mov [rcx - 0x158 + 0x670], r10d
    a.j32(b"\xE9", "pose_z")
    a.label("pose_xy")
    a.raw(b"\x4C\x8B\x50\x10")                       # mov r10, [rax + 0x10]   (x, y)
    a.raw(b"\x4C\x89\x91" + struct.pack("<i", obj + 0x670))  # mov [rcx - 0x158 + 0x670], r10
    a.label("pose_z")
    a.raw(b"\x44\x8B\x50\x18")                       # mov r10d, [rax + 0x18]   (z)
    a.raw(b"\x44\x89\x91" + struct.pack("<i", obj + 0x678))  # mov [rcx - 0x158 + 0x678], r10d
    a.raw(b"\x44\x8B\x50\x1C")                       # mov r10d, [rax + 0x1C]   (yaw)
    a.raw(b"\x44\x89\x91" + struct.pack("<i", obj + 0x68C))  # mov [rcx - 0x158 + 0x68C], r10d
    a.raw(b"\x48\x83\xEC\x28")                       # sub rsp, 0x28   (AnimUpdate's home slots + alignment)
    a.raw(b"\x48\x89\x4C\x24\x20")                   # mov [rsp+0x20], rcx
    a.j32(b"\xE8", "orig")                           # call AnimUpdate
    a.raw(b"\x48\x8B\x4C\x24\x20")                   # mov rcx, [rsp+0x20]
    a.raw(b"\x48\x83\xC4\x28")                       # add rsp, 0x28
    a.raw(b"\x48\xC7\x81" + struct.pack("<I", ROOT_MOVE) + b"\x00\x00\x00\x00")      # mov qword [rcx+0xFC], 0
    a.raw(b"\xC7\x81" + struct.pack("<I", ROOT_MOVE + 8) + b"\x00\x00\x00\x00")      # mov dword [rcx+0x104], 0
    a.raw(b"\xC3")                                   # ret
    a.label("orig")
    a.raw(ANIM_UPDATE_ORIGINAL)
    a.rip(b"\xE9", target + len(ANIM_UPDATE_ORIGINAL))  # jmp back
    return a.done32()


def build_lock_skip(cave, base, cmp_prefix, next_char, back, at):
    """A lock skip stub (LOCK_SKIPS), where its patch jumps (cmp_prefix's register = the character the lock-on
    search looks at): the partner -> on to the next character; anyone else -> the check the jump replaced, back."""
    a = Asm2(cave + at)
    # (rax is free: the call this replaces returns in it)
    a.raw(_MOVZX[cmp_prefix] + struct.pack("<I", 0x914))  # movzx eax, word [reg + 0x914]   (its object entry)
    a.raw(b"\x3D" + struct.pack("<I", PARTNER_ENTRY))  # cmp eax, 240
    a.j32(b"\x0F\x84", "skip")
    a.raw(b"\x3D" + struct.pack("<I", FORM_ENTRY_OTHER))  # cmp eax, 1429
    a.j32(b"\x0F\x84", "skip")
    for entry in PARTY_COPY_ENTRIES + PARTNER_COSTUME_ENTRIES:
        a.raw(b"\x3D" + struct.pack("<I", entry))     # cmp eax, (a copy, or him in a world costume)
        a.j32(b"\x0F\x84", "skip")
    a.raw(b"\x2D" + struct.pack("<I", FORM_ENTRY_RANGE[0]))  # sub eax, 259
    a.raw(b"\x83\xF8" + bytes([FORM_ENTRY_RANGE[1] - FORM_ENTRY_RANGE[0]]))  # cmp eax, 4
    a.j32(b"\x0F\x87", "check")                      # ja check   (not one of ours)
    a.label("skip")
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + next_char))  # mov rax, next character
    a.raw(b"\xFF\xE0")                               # jmp rax
    a.label("check")
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + LOCK_CHECK))  # mov rax, the check   (rcx = r14 already)
    a.raw(b"\xFF\xD0")                               # call rax
    a.raw(b"\x49\xBB" + struct.pack("<Q", base + back))  # mov r11, back
    a.raw(b"\x41\xFF\xE3")                           # jmp r11
    return a.done32()


def build_regroup(cave, base):
    """CODE11(rcx = his gauge), called by CODE8 after binding it: see GAUGE_GROUP."""
    a = Asm2(cave + CODE11)
    a.raw(b"\x53\x56\x57")                           # push rbx, rsi, rdi   (entered at 8 mod 16: now aligned)
    a.raw(b"\x48\x83\xEC\x20")                       # sub rsp, 0x20
    a.raw(b"\x48\x89\xCB")                           # mov rbx, rcx           (gauge)
    a.raw(b"\xC7\x43\x34" + struct.pack("<i", GAUGE_GROUP - 3 - GAUGE_INDEX))  # mov dword [rbx + 0x34], ..
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + HUD_ELEMENTS))
    a.raw(b"\x48\x8B\x00")                           # mov rax, [rax]
    a.raw(b"\x48\x85\xC0")                           # test rax, rax
    a.j32(b"\x0F\x84", "end")
    a.raw(b"\x48\x8B\x70\x08")                       # mov rsi, [rax + 8]     (first element)
    a.raw(b"\xBF\x88\x13\x00\x00")                   # mov edi, 5000          (at most)
    a.label("loop")
    a.raw(b"\x48\x85\xF6")                           # test rsi, rsi
    a.j32(b"\x0F\x84", "end")
    a.raw(b"\xFF\xCF")                               # dec edi
    a.j32(b"\x0F\x84", "end")
    a.raw(b"\x48\x89\xF0")                           # mov rax, rsi
    a.raw(b"\x48\x29\xD8")                           # sub rax, rbx
    a.raw(b"\x48\x3D" + struct.pack("<I", GAUGE_SIZE))  # cmp rax, 0x1710   (unsigned: inside his gauge?)
    a.j32(b"\x0F\x83", "other")
    a.raw(b"\xC7\x46\x14" + struct.pack("<i", GAUGE_GROUP))  # mov dword [rsi + 0x14], 100
    a.j32(b"\xE9", "next")
    a.label("other")
    a.raw(b"\x83\x7E\x14" + bytes([GUEST_GROUP]))   # cmp dword [rsi + 0x14], 6
    a.j32(b"\x0F\x85", "next")
    a.raw(b"\x83\x4E\x10\x40")                       # or dword [rsi + 0x10], 0x40   (hidden)
    a.label("next")
    a.raw(b"\x8B\x4E\x08")                           # mov ecx, [rsi + 8]     (next element's handle)
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + OBJECT_FROM_HANDLE))
    a.raw(b"\xFF\xD0")                               # call rax
    a.raw(b"\x48\x89\xC6")                           # mov rsi, rax
    a.j32(b"\xE9", "loop")
    a.label("end")
    a.raw(b"\x48\x83\xC4\x20")                       # add rsp, 0x20
    a.raw(b"\x5F\x5E\x5B")                           # pop rdi, rsi, rbx
    a.raw(b"\xC3")                                   # ret
    return a.done32()


def build_party_stub(cave, base):
    """Patch 5: exe+0x1689A0(n) returns party member n; n = 3 (his gauge) returns him (Sora while there's none)."""
    a = Asm2(cave + PARTY_STUB)
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + PARTY_TABLE))  # mov rax, party table
    a.raw(b"\x83\xF9\x03")                           # cmp ecx, 3
    a.j32(b"\x0F\x84", "his")
    a.raw(b"\x48\x63\xC9")                           # movsxd rcx, ecx
    a.raw(b"\x48\x8B\x04\xC8")                       # mov rax, [rax + rcx*8]
    a.raw(b"\xC3")                                   # ret
    a.label("his")
    a.rip(b"\x48\x8B\x0D", cave + ROXAS_PTR)         # mov rcx, [roxas_ptr]
    a.raw(b"\x48\x85\xC9")                           # test rcx, rcx
    a.j32(b"\x0F\x84", "sora")
    a.raw(b"\x48\x89\xC8")                           # mov rax, rcx
    a.raw(b"\xC3")                                   # ret
    a.label("sora")
    a.raw(b"\x48\x8B\x00")                           # mov rax, [rax]   (Sora)
    a.raw(b"\xC3")                                   # ret
    return a.done32()


def build_teardown_stub(cave, base):
    """Patch 6, at the HUD teardown's start: destroy his gauge (vtable +0x18, 1) like its own, then carry on."""
    a = Asm2(cave + TEARDOWN_STUB)
    a.rip(b"\x48\x8B\x0D", cave + GAUGE_OBJ)         # mov rcx, [gauge_obj]
    a.raw(b"\x48\x85\xC9")                           # test rcx, rcx
    a.j32(b"\x0F\x84", "go")
    a.rip(b"\x48\xC7\x05", cave + GAUGE_OBJ, b"\x00\x00\x00\x00")  # mov qword [gauge_obj], 0
    a.raw(b"\x48\x83\xEC\x28")                       # sub rsp, 0x28   (aligned: we're at the function's start)
    a.raw(b"\x48\x8B\x01")                           # mov rax, [rcx]
    a.raw(b"\xBA\x01\x00\x00\x00")                   # mov edx, 1
    a.raw(b"\xFF\x50\x18")                           # call [rax + 0x18]
    a.raw(b"\x48\x83\xC4\x28")                       # add rsp, 0x28
    a.label("go")
    a.raw(HUD_TEARDOWN_ORIGINAL)                     # push rbx; sub rsp, 0x20
    a.rip(b"\xE9", base + HUD_TEARDOWN + len(HUD_TEARDOWN_ORIGINAL))  # jmp back
    return a.done32()


def build_slot_clear_patch(cave, code_off, site):
    """Patch 3/4 at `site`: the weapon's slot clear, skipped when the holder (rax) is the spawned Roxas or a Drive form
    character (make_v2_mod FORMS: their objects are as small as his, and the clear wrote past their end too: crash
    in the allocator, exe+0x19C4D0, as a room with a form character's keyblades was torn down, user-tested)."""
    a = Asm2(cave + code_off)
    a.raw(b"\x52")                                   # push rdx   (rax and rcx are the clear's)
    a.raw(b"\x0F\xB7\x90" + struct.pack("<I", 0x914))  # movzx edx, word [rax + 0x914]   (object entry)
    a.raw(b"\x81\xFA" + struct.pack("<I", PARTNER_ENTRY))  # cmp edx, 240
    a.j32(b"\x0F\x84", "skip")
    a.raw(b"\x81\xFA" + struct.pack("<I", FORM_ENTRY_OTHER))  # cmp edx, 1429
    a.j32(b"\x0F\x84", "skip")
    for entry in PARTY_COPY_ENTRIES + PARTNER_COSTUME_ENTRIES:   # (the copies hold weapons too: party_sync; and he
        a.raw(b"\x81\xFA" + struct.pack("<I", entry))  # cmp edx, (a copy)   in a world costume, make_v2_mod)
        a.j32(b"\x0F\x84", "skip")
    a.raw(b"\x81\xEA" + struct.pack("<I", FORM_ENTRY_RANGE[0]))  # sub edx, 259
    a.raw(b"\x83\xFA" + bytes([FORM_ENTRY_RANGE[1] - FORM_ENTRY_RANGE[0]]))  # cmp edx, 4
    a.j32(b"\x0F\x86", "skip")                       # jbe skip
    a.raw(b"\x5A")                                   # pop rdx
    a.raw(SLOT_CLEAR_ORIGINAL)                       # mov qword [rax + rcx*8 + 0xD60], 0
    a.rip(b"\xE9", site + len(SLOT_CLEAR_ORIGINAL))  # jmp back (flags aren't used after the site)
    a.label("skip")
    a.raw(b"\x5A")                                   # pop rdx
    a.rip(b"\xE9", site + len(SLOT_CLEAR_ORIGINAL))  # jmp back
    return a.done32()


def _flip_hidden(a, cave, tag):
    """Toggle the top bit of the first name letter of each file cache record listed at HIDE (0 = none), so a
    lookup by name doesn't find them. Leaves rax alone; uses rcx, rdx, r8."""
    a.rip(b"\x48\x8D\x0D", cave + HIDE)              # lea rcx, [hide]
    a.raw(b"\xBA" + struct.pack("<I", HIDE_SLOTS))   # mov edx, slots
    a.label(tag)
    a.raw(b"\x4C\x8B\x01")                           # mov r8, [rcx]
    a.raw(b"\x4D\x85\xC0")                           # test r8, r8
    a.j32(b"\x0F\x84", tag + "_next")
    a.raw(b"\x41\x80\x70\x04\x80")                   # xor byte [r8 + 4], 0x80
    a.label(tag + "_next")
    a.raw(b"\x48\x83\xC1\x08")                       # add rcx, 8
    a.raw(b"\xFF\xCA")                               # dec edx
    a.j32(b"\x0F\x85", tag)


def build_revive_stub(cave, base):
    """Patch 10: ChangeStat just stored the new value (eax) of stat esi for character rbx. The player's HP reaching 0
    while REVIVE_ARMED: HP back to 1 (the death check then passes), DOWNED = 1."""
    a = Asm2(cave + REVIVE_STUB)
    a.raw(REVIVE_ORIGINAL)                           # mov edi, eax; mov rcx, rbx
    a.raw(b"\x85\xFF")                               # test edi, edi
    a.j32(b"\x0F\x85", "back")
    a.raw(b"\x85\xF6")                               # test esi, esi   (stat 0: HP)
    a.j32(b"\x0F\x85", "back")
    a.rip(b"\x83\x3D", cave + REVIVE_ARMED, b"\x00")  # cmp dword [armed], 0
    a.j32(b"\x0F\x84", "back")
    a.rip(b"\x48\x3B\x1D", base + PARTY_TABLE)       # cmp rbx, [player]
    a.j32(b"\x0F\x85", "back")
    a.raw(b"\x48\x8B\x83\xC0\x05\x00\x00")           # mov rax, [rbx + 0x5C0]   (stats slot)
    a.raw(b"\x48\x85\xC0")                           # test rax, rax
    a.j32(b"\x0F\x84", "back")
    a.raw(b"\xC7\x00\x01\x00\x00\x00")               # mov dword [rax], 1   (HP)
    a.raw(b"\xBF\x01\x00\x00\x00")                   # mov edi, 1
    # Knocked out like a party member (their death handler, exe+0x3D2B00, sets +0x9B8 bit 2): ChangeStat then
    # ignores damage and heals. (+0x6C8 bit 14, which Donald and Goofy have, would make a heal revive them through
    # exe+0x3C3C30, playing 55: not in the player's move set, a T-pose. revive.py gets them up instead.)
    a.raw(b"\x83\x8B\xB8\x09\x00\x00\x04")           # or dword [rbx + 0x9B8], 4
    a.rip(b"\xC7\x05", cave + DOWNED, b"\x01\x00\x00\x00")  # mov dword [downed], 1
    a.label("back")
    a.rip(b"\xE9", base + REVIVE_SITE + len(REVIVE_ORIGINAL))  # jmp back
    return a.done32()


def build_target_list_stub(cave, base):
    """Patch 11: after the target list's party loop (rdi = the menu): the partner's name (PT_CMD), pointing at the
    player; its position in PT_INDEX (-1: none). Then the call the patch replaced."""
    a = Asm2(cave + TL_STUB)
    a.rip(b"\x83\x3D", cave + PT_CMD, b"\x00")       # cmp dword [pt_cmd], 0
    a.j32(b"\x0F\x84", "none")
    a.raw(b"\x48\x63\x87" + struct.pack("<I", MENU_COUNT))   # movsxd rax, dword [rdi + count]
    a.raw(b"\x83\xF8" + bytes([MENU_MAX]))           # cmp eax, max
    a.j32(b"\x0F\x8D", "none")                       # jge none
    a.rip(b"\x89\x05", cave + PT_INDEX)              # mov [pt_index], eax
    # (nothing into the target array: it has room for 3, and the 4th slot overwrote the next field, a handle:
    # the game crashed on the pick, user-tested 2026-10-22. Patch 12 hands over the player instead.)
    a.raw(b"\x48\x8D\x8F" + struct.pack("<I", MENU_LIST))      # lea rcx, [rdi + list]
    a.rip(b"\x8B\x15", cave + PT_CMD)                # mov edx, [pt_cmd]
    a.raw(b"\x45\x31\xC0\x41\xB9\x01\x00\x00\x00")   # xor r8d, r8d; mov r9d, 1
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + ADD_COMMAND))  # mov rax, AddCommand
    a.raw(b"\xFF\xD0")                               # call rax
    a.j32(b"\xE9", "done")
    a.label("none")
    a.rip(b"\xC7\x05", cave + PT_INDEX, b"\xFF\xFF\xFF\xFF")  # mov dword [pt_index], -1
    a.label("done")
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + MENU_LIST_DONE))  # mov rax, (the replaced call)
    a.raw(b"\xFF\xD0")                               # call rax
    a.rip(b"\xE9", base + TL_SITE + len(TL_ORIGINAL))  # jmp back
    return a.done32()


def build_target_pick_stub(cave, base):
    """Patch 12: a target list pick (edx = its position): the partner's entry sets REDIRECT and targets the player
    (it has no slot in the target array)."""
    a = Asm2(cave + TP_STUB)
    a.rip(b"\x3B\x15", cave + PT_INDEX)              # cmp edx, [pt_index]
    a.j32(b"\x0F\x85", "load")
    a.rip(b"\xC7\x05", cave + REDIRECT, b"\x01\x00\x00\x00")  # mov dword [redirect], 1
    a.rip(b"\x48\x8B\x15", base + PARTY_TABLE)       # mov rdx, [player]
    a.rip(b"\xE9", base + TP_SITE + len(TP_ORIGINAL))  # jmp back
    a.label("load")
    a.raw(TP_ORIGINAL)                               # mov rdx, [rdi + rdx*8 + 0xB80]
    a.rip(b"\xE9", base + TP_SITE + len(TP_ORIGINAL))  # jmp back
    return a.done32()


def build_change_stat_hook(cave, base):
    """Patch 13, ChangeStat(rcx object, edx change, r8d stat) entry: the player's HP gains add to SELF_HEAL; while
    REDIRECT, their HP / MP gains go to HEAL_HP / HEAL_MP instead (returning the stat unchanged)."""
    a = Asm2(cave + CS_STUB)
    # any party member's HP gain: PARTY_HEAL (Donald's Cure, revive.py)
    a.raw(b"\x85\xD2")                               # test edx, edx
    a.j32(b"\x0F\x8E", "orig")
    a.raw(b"\x45\x85\xC0")                           # test r8d, r8d   (HP)
    a.j32(b"\x0F\x85", "not_party")
    for member in range(3):
        a.rip(b"\x48\x3B\x0D", base + PARTY_TABLE + 8 * member)  # cmp rcx, [party member]
        a.j32(b"\x0F\x84", "party")
    a.j32(b"\xE9", "not_party")
    a.label("party")
    a.rip(b"\x89\x15", cave + PARTY_HEAL)            # mov [party_heal], edx
    a.label("not_party")
    a.rip(b"\x48\x3B\x0D", base + PARTY_TABLE)       # cmp rcx, [player]
    a.j32(b"\x0F\x85", "orig")
    a.raw(b"\x85\xD2")                               # test edx, edx
    a.j32(b"\x0F\x8E", "orig")                       # jle orig   (only gains)
    a.raw(b"\x45\x85\xC0")                           # test r8d, r8d
    a.j32(b"\x0F\x85", "mp")
    a.rip(b"\xF0\x01\x15", cave + SELF_HEAL)         # lock add [self_heal], edx
    a.rip(b"\x83\x3D", cave + REDIRECT, b"\x00")     # cmp dword [redirect], 0
    a.j32(b"\x0F\x84", "orig")
    a.rip(b"\xF0\x01\x15", cave + HEAL_HP)           # lock add [heal_hp], edx
    a.j32(b"\xE9", "taken")
    a.label("mp")
    a.raw(b"\x41\x83\xF8" + bytes([MP_STAT]))        # cmp r8d, MP
    a.j32(b"\x0F\x85", "orig")
    a.rip(b"\x83\x3D", cave + REDIRECT, b"\x00")     # cmp dword [redirect], 0
    a.j32(b"\x0F\x84", "orig")
    a.rip(b"\xF0\x01\x15", cave + HEAL_MP)           # lock add [heal_mp], edx
    a.label("taken")                                 # return the stat as it is (ChangeStat returns the new value)
    a.raw(b"\x48\x8B\x81\xC0\x05\x00\x00")           # mov rax, [rcx + 0x5C0]
    a.raw(b"\x48\x85\xC0")                           # test rax, rax
    a.j32(b"\x0F\x84", "zero")
    a.raw(b"\x4D\x63\xC0")                           # movsxd r8, r8d
    a.raw(b"\x4F\x8D\x04\x40")                       # lea r8, [r8 + r8*2]
    a.raw(b"\x42\x8B\x04\x80")                       # mov eax, [rax + r8*4]
    a.raw(b"\xC3")                                   # ret
    a.label("zero")
    a.raw(b"\x31\xC0\xC3")                           # xor eax, eax; ret
    a.label("orig")
    a.raw(CS_ORIGINAL)                               # mov [rsp+0x10], rbx
    a.rip(b"\xE9", base + CHANGE_STAT + len(CS_ORIGINAL))  # jmp back
    return a.done32()


def build_change_mp_hook(cave, base):
    """Patch 14, ChangeMP(rcx stats slot, edx change) entry: while REDIRECT, the player's MP gains go to HEAL_MP
    instead (returning MP unchanged, as ChangeMP returns it)."""
    a = Asm2(cave + CM_STUB)
    a.rip(b"\x83\x3D", cave + REDIRECT, b"\x00")     # cmp dword [redirect], 0
    a.j32(b"\x0F\x84", "orig")
    a.raw(b"\x85\xD2")                               # test edx, edx
    a.j32(b"\x0F\x8E", "orig")                       # jle orig   (only gains)
    a.rip(b"\x48\x8B\x05", base + PARTY_TABLE)       # mov rax, [player]
    a.raw(b"\x48\x85\xC0")                           # test rax, rax
    a.j32(b"\x0F\x84", "orig")
    a.raw(b"\x48\x3B\x88\xC0\x05\x00\x00")           # cmp rcx, [rax + 0x5C0]   (their stats slot)
    a.j32(b"\x0F\x85", "orig")
    a.rip(b"\xF0\x01\x15", cave + HEAL_MP)           # lock add [heal_mp], edx
    a.raw(b"\x8B\x81\x80\x01\x00\x00")               # mov eax, [rcx + 0x180]   (MP as it is)
    a.raw(b"\xC3")                                   # ret
    a.label("orig")
    a.raw(CM_ORIGINAL)                               # push rbx; sub rsp, 0x20
    a.rip(b"\xE9", base + CHANGE_MP + len(CM_ORIGINAL))  # jmp back
    return a.done32()


def build_gauge_zero(cave, base):
    """Patch 15: a party gauge's per-frame HP copy (rdx = its character, rax = their stats slot): 0 for a character
    in SHOW_ZERO."""
    a = Asm2(cave + GZ_STUB)
    a.raw(b"\x8B\x08")                               # mov ecx, [rax]   (HP)
    a.rip(b"\x48\x3B\x15", cave + SHOW_ZERO)         # cmp rdx, [show_zero]
    a.j32(b"\x0F\x84", "zero")
    a.rip(b"\x48\x3B\x15", cave + SHOW_ZERO + 8)     # cmp rdx, [show_zero + 8]
    a.j32(b"\x0F\x85", "keep")
    a.label("zero")
    a.raw(b"\x31\xC9")                               # xor ecx, ecx
    # (and its trailing bar, +0x2C, which the game only sets when the HP changes: it stayed at the 1 HP of the
    # knock-out hit, a sliver of green, user-tested 2026-10-22)
    a.raw(b"\x41\xC7\x46\x2C\x00\x00\x00\x00")       # mov dword [r14 + 0x2C], 0
    a.label("keep")
    a.raw(b"\x41\x8B\x46\x30")                       # mov eax, [r14 + 0x30]
    a.rip(b"\xE9", base + GZ_SITE + len(GZ_ORIGINAL))  # jmp back
    return a.done32()


def build_ally_heal(cave, base):
    """Patch 16, where Donald's AI found nobody to heal (rdi = the party member): while PARTNER_LOW, Donald
    (stats slot +0x260 = 2) heals the player instead (the partner beside him gets it too: revive.py)."""
    a = Asm2(cave + AH_STUB)
    a.rip(b"\x83\x3D", cave + PARTNER_LOW, b"\x00")  # cmp dword [partner_low], 0
    a.j32(b"\x0F\x84", "none")
    a.raw(b"\x4C\x8B\x9F\xC0\x05\x00\x00")           # mov r11, [rdi + 0x5C0]   (stats slot)
    a.raw(b"\x4D\x85\xDB")                           # test r11, r11
    a.j32(b"\x0F\x84", "none")
    a.raw(b"\x41\x83\xBB\x60\x02\x00\x00\x02")       # cmp dword [r11 + 0x260], 2   (Donald)
    a.j32(b"\x0F\x85", "none")
    a.rip(b"\x4C\x8B\x1D", base + PARTY_TABLE)       # mov r11, [player]
    a.raw(b"\x4C\x89\x9F" + struct.pack("<I", HEAL_TARGET))  # mov [rdi + 0xF78], r11
    a.rip(b"\xE9", base + AH_SITE + len(AH_ORIGINAL))  # jmp back
    a.label("none")
    a.raw(AH_ORIGINAL)                               # mov qword [rdi + 0xF78], 0
    a.rip(b"\xE9", base + AH_SITE + len(AH_ORIGINAL))  # jmp back
    return a.done32()


def build_low_hp(cave, base):
    """Patch 17, exe+0x1B3310(rcx character, xmm1 share) "HP below the share": yes for the player while
    PARTNER_LOW."""
    a = Asm2(cave + LH_STUB)
    a.rip(b"\x83\x3D", cave + PARTNER_LOW, b"\x00")  # cmp dword [partner_low], 0
    a.j32(b"\x0F\x84", "orig")
    a.rip(b"\x48\x3B\x0D", base + PARTY_TABLE)       # cmp rcx, [player]
    a.j32(b"\x0F\x85", "orig")
    a.raw(b"\xB0\x01\xC3")                           # mov al, 1; ret
    a.label("orig")
    a.raw(LH_ORIGINAL)                               # mov rdx, [rcx + 0x5C0]
    a.rip(b"\xE9", base + LH_SITE + len(LH_ORIGINAL))  # jmp back
    return a.done32()


def build_battle_heal(cave, base):
    """Patch 18, called instead of exe+0x3C1D30 (rcx = the player's stats slot) where a party member's battle AI
    (rbx) asks whether the player is low: yes while PARTNER_LOW if it's Donald."""
    a = Asm2(cave + BH_STUB)
    a.rip(b"\x83\x3D", cave + PARTNER_LOW, b"\x00")  # cmp dword [partner_low], 0
    a.j32(b"\x0F\x84", "orig")
    a.raw(b"\x48\x8B\x83\xC0\x05\x00\x00")           # mov rax, [rbx + 0x5C0]   (its stats slot)
    a.raw(b"\x48\x85\xC0")                           # test rax, rax
    a.j32(b"\x0F\x84", "orig")
    a.raw(b"\x83\xB8\x60\x02\x00\x00\x02")           # cmp dword [rax + 0x260], 2   (Donald)
    a.j32(b"\x0F\x85", "orig")
    a.raw(b"\xB0\x01\xC3")                           # mov al, 1; ret
    a.label("orig")
    a.rip(b"\xE9", base + LOW_QUARTER)               # jmp exe+0x3C1D30 (it returns to the caller)
    return a.done32()


def build_create_weapon(cave, base):
    """CODE4, called (not jumped to) from patch 2 with rcx = the holder's animation controller. Builds a weapon
    for the holder exactly as the game does for Sora (see CREATE above); the result goes to [WEAPON] (0 if the
    allocation failed). Preserves every register patch 2 relies on."""
    a = Asm2(cave + CODE4)
    a.raw(SAVE)                                      # rcx, rdx, r8, r9, rax, r10, r11
    a.raw(b"\x53\x56\x57")                           # push rbx, rsi, rdi   (10 pushes + return address: aligned)
    a.raw(b"\x48\x81\xEC\xA0\x00\x00\x00")           # sub rsp, 0xA0   (shadow space, 2 stack arguments, xmm0-3)
    for i in range(4):                               # AnimUpdate (which runs after us) may use xmm0-3
        a.raw(b"\x0F\x11" + bytes([0x84 + 8 * i, 0x24]) + struct.pack("<I", 0x60 + 16 * i))  # movups [rsp+..], xmmi
    a.rip(b"\xC7\x05", cave + CREATE, b"\x00\x00\x00\x00")  # mov dword [create], 0   (once)
    a.raw(b"\x48\x8D\xB9" + struct.pack("<i", -CONTROLLER_OFFSET))  # lea rdi, [rcx - 0x158]   (the holder)
    a.rip(b"\x48\x8B\x05", cave + FW_HOLDER)         # mov rax, [fw_holder]   (a Drive form character's keyblade)
    a.raw(b"\x48\x85\xC0")                           # test rax, rax
    a.j32(b"\x0F\x84", "partner_holds")
    a.raw(b"\x48\x89\xC7")                           # mov rdi, rax
    a.label("partner_holds")
    a.rip(b"\x48\x8B\x35", cave + OLD_WEAPON)        # mov rsi, [old_weapon]
    a.raw(b"\x48\x85\xF6")                           # test rsi, rsi
    a.j32(b"\x0F\x84", "no_old")
    a.rip(b"\x48\xC7\x05", cave + OLD_WEAPON, b"\x00\x00\x00\x00")  # mov qword [old_weapon], 0
    a.raw(b"\x8B\x47\x04")                           # mov eax, [rdi + 4]     (holder's handle)
    a.raw(b"\x39\x86" + struct.pack("<I", KEY_HOLDER))  # cmp [rsi + 0x6A0], eax   (still his weapon)
    a.j32(b"\x0F\x85", "no_old")
    # Hidden, not removed: removing it here (as the equip path does, from the paused menu) crashed the game in the
    # same frame (exe+0x1A8E65, from exe+0x1D417F): this frame's lists still held it. It goes with the room.
    a.raw(b"\x81\x8E" + struct.pack("<I", 0x124) + struct.pack("<I", 0x180))  # or dword [rsi + 0x124], 0x180
    a.label("no_old")
    # The weapon's entry: BUILD_ID's (main.py saw its files loaded), or else the one of a weapon that exists now
    # (Sora's), whose files are surely loaded; building one whose files aren't loaded made the game wait for them
    # inside us until the stack overflowed.
    a.raw(b"\xBB" + struct.pack("<I", WEAPON_ORDER))  # mov ebx, 0x8FD   (the file group: Sora's weapon's)
    a.rip(b"\x8B\x0D", cave + BUILD_ID)              # mov ecx, [build_id]
    a.raw(b"\x85\xC9")                               # test ecx, ecx
    a.j32(b"\x0F\x84", "from_source")
    a.rip(b"\x8B\x1D", cave + WEAPON_GROUP)          # mov ebx, [weapon_group]   (his own files' group)
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + ENTRY_FROM_ID))
    a.raw(b"\xFF\xD0")                               # call rax   (id -> entry)
    a.j32(b"\xE9", "have_entry")
    a.label("from_source")
    a.rip(b"\x48\x8B\x05", cave + WEAPON_SOURCE)     # mov rax, [weapon_source]
    a.raw(b"\x48\x85\xC0")                           # test rax, rax
    a.j32(b"\x0F\x84", "done")
    a.raw(b"\x8B\x48\x08")                           # mov ecx, [rax + 8]   (its object entry's handle)
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + OBJECT_FROM_HANDLE))
    a.raw(b"\xFF\xD0")                               # call rax
    a.label("have_entry")
    a.raw(b"\x48\x85\xC0")                           # test rax, rax
    a.j32(b"\x0F\x84", "done")
    a.raw(b"\x48\x89\xC6")                           # mov rsi, rax          (the entry; rsi is saved above)
    a.raw(b"\xB9" + struct.pack("<I", WEAPON_SIZE))  # mov ecx, 0xC10
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + GAME_NEW))  # mov rax, new
    a.raw(b"\xFF\xD0")                               # call rax
    a.raw(b"\x48\x85\xC0")                           # test rax, rax
    a.j32(b"\x0F\x84", "done")
    _flip_hidden(a, cave, "hide")                    # Sora's copies of his files out of the constructor's sight
    a.raw(b"\x48\x89\xC1")                           # mov rcx, rax          (memory)
    a.raw(b"\x48\x89\xF2")                           # mov rdx, rsi          (the weapon's entry)
    a.raw(b"\x49\x89\xF8")                           # mov r8, rdi           (holder)
    a.raw(b"\x41\xB9" + struct.pack("<I", WEAPON_CHARACTER))  # mov r9d, 1
    a.rip(b"\x8B\x05", cave + FW_SLOT)               # mov eax, [fw_slot]   (0 right hand; a form's second: 1)
    a.raw(b"\x48\x89\x44\x24\x20")                   # mov [rsp+0x20], rax   (slot)
    a.raw(b"\x48\x89\x5C\x24\x28")                   # mov [rsp+0x28], rbx   (file group)
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + WEAPON_CTOR))  # mov rax, constructor
    a.raw(b"\xFF\xD0")                               # call rax
    _flip_hidden(a, cave, "unhide")                  # and back
    a.rip(b"\x48\x83\x3D", cave + FW_HOLDER, b"\x00")  # cmp qword [fw_holder], 0
    a.j32(b"\x0F\x84", "his_weapon")
    a.rip(b"\x48\x89\x05", cave + FW_RESULT)         # mov [fw_result], rax   (a form's: not his keyblade)
    a.j32(b"\xE9", "stored")
    a.label("his_weapon")
    a.rip(b"\x48\x89\x05", cave + WEAPON)            # mov [weapon], rax
    a.label("stored")
    a.raw(b"\x48\x89\xC3")                           # mov rbx, rax          (the weapon)
    # His own keyblade: the constructor took the motion set (the character's, CHAR_MOTION_NAME) from the cache in
    # any group (exe+0x3EF825: FILE_DATA(name, -1)), so Sora's copy, which comes first. Give his controller ours.
    a.rip(b"\x83\x3D", cave + BUILD_ID, b"\x00")     # cmp dword [build_id], 0
    a.j32(b"\x0F\x84", "own_motion")
    a.rip(b"\x8B\x05", cave + WEAPON_GROUP)          # mov eax, [weapon_group]
    a.raw(b"\x89\x44\x24\x30")                       # mov [rsp+0x30], eax   (the motion set's group)
    # A Drive form's keyblade plays the form's own motion set (FW_MSET_NAME, e.g. obj/W_EX010_BTLF_R.mset, loaded
    # with the form's files into FW_MSET_GROUP), not the one for this player's current form.
    a.rip(b"\x80\x3D", cave + FW_MSET_NAME, b"\x00")  # cmp byte [fw_mset_name], 0
    a.j32(b"\x0F\x84", "char_name")
    a.rip(b"\x48\x8D\x35", cave + FW_MSET_NAME)      # lea rsi, [fw_mset_name]
    a.rip(b"\x8B\x05", cave + FW_MSET_GROUP)         # mov eax, [fw_mset_group]
    a.raw(b"\x89\x44\x24\x30")                       # mov [rsp+0x30], eax
    a.j32(b"\xE9", "find")
    a.label("char_name")
    a.raw(b"\xB9" + struct.pack("<I", WEAPON_CHARACTER))  # mov ecx, 1
    a.raw(b"\x31\xD2")                               # xor edx, edx          (slot 0)
    a.raw(b"\x45\x31\xC0")                           # xor r8d, r8d          (its own buffer)
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + CHAR_MOTION_NAME))
    a.raw(b"\xFF\xD0")                               # call rax   (-> "obj/W_EX010.mset")
    a.raw(b"\x48\x85\xC0")                           # test rax, rax
    a.j32(b"\x0F\x84", "own_motion")
    a.raw(b"\x48\x89\xC6")                           # mov rsi, rax          (the name; the entry isn't needed now)
    a.label("find")
    a.raw(b"\x48\x89\xF1")                           # mov rcx, rsi
    a.raw(b"\x8B\x54\x24\x30")                       # mov edx, [rsp+0x30]
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + FIND_FILE))
    a.raw(b"\xFF\xD0")                               # call rax   (record or 0: FILE_DATA crashes on a miss)
    a.raw(b"\x48\x85\xC0")                           # test rax, rax
    a.j32(b"\x0F\x84", "own_motion")
    a.raw(b"\x48\x89\xF1")                           # mov rcx, rsi
    a.raw(b"\x8B\x54\x24\x30")                       # mov edx, [rsp+0x30]
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + FILE_DATA))
    a.raw(b"\xFF\xD0")                               # call rax   (its data, counted as in use)
    a.raw(b"\x48\x89\x83" + struct.pack("<I", CONTROLLER_OFFSET))  # mov [rbx + 0x158], rax   (controller's set)
    a.label("own_motion")
    a.raw(b"\x48\x8D\x8B" + struct.pack("<I", CONTROLLER_OFFSET))  # lea rcx, [rbx + 0x158]
    a.raw(b"\x8B\x97\x88\x01\x00\x00")               # mov edx, [rdi + 0x188]
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + CTRL_SET_VARIANT))
    a.raw(b"\xFF\xD0")                               # call rax
    a.raw(b"\x48\x8D\x8B" + struct.pack("<I", CONTROLLER_OFFSET))  # lea rcx, [rbx + 0x158]
    a.raw(b"\x8B\x97\x80\x01\x00\x00")               # mov edx, [rdi + 0x180]
    a.raw(b"\xF3\x0F\x10\x9F\x9C\x01\x00\x00")       # movss xmm3, [rdi + 0x19C]
    a.raw(b"\x0F\x57\xD2")                           # xorps xmm2, xmm2
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + CTRL_SET_MOTION))
    a.raw(b"\xFF\xD0")                               # call rax
    a.raw(b"\x8B\x0B")                               # mov ecx, [rbx]       (its manager handle)
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + OBJECT_FROM_HANDLE))
    a.raw(b"\xFF\xD0")                               # call rax
    a.raw(b"\x48\x89\xDA")                           # mov rdx, rbx
    a.raw(b"\x48\x89\xC1")                           # mov rcx, rax
    a.raw(b"\x4C\x8B\x00")                           # mov r8, [rax]
    a.raw(b"\x41\xFF\x90\x88\x00\x00\x00")           # call [r8 + 0x88]     (register it)
    a.label("done")
    # A form keyblade's build is over (CREATE goes to 0 at the start: Python took that for the end, reset the
    # request mid-build, and the constructor looked for the files in the wrong group: crash, user-tested).
    a.rip(b"\x48\x83\x3D", cave + FW_HOLDER, b"\x00")  # cmp qword [fw_holder], 0
    a.j32(b"\x0F\x84", "not_form")
    a.rip(b"\xC7\x05", cave + FW_DONE, b"\x01\x00\x00\x00")  # mov dword [fw_done], 1
    a.label("not_form")
    for i in range(4):
        a.raw(b"\x0F\x10" + bytes([0x84 + 8 * i, 0x24]) + struct.pack("<I", 0x60 + 16 * i))  # movups xmmi, [rsp+..]
    a.raw(b"\x48\x81\xC4\xA0\x00\x00\x00")           # add rsp, 0xA0
    a.raw(b"\x5F\x5E\x5B")                           # pop rdi, rsi, rbx
    a.raw(RESTORE)
    a.raw(b"\xC3")                                   # ret
    return a.done32()


def build_queue_weapon_files(cave, base):
    """CODE5, called from patch 2 like CODE4: queue the files of weapon entry [LOAD_ID] the way the equip path does
    (see LOAD_ID above), once. [LOAD_ENTRY] = its object entry (0: no such id, nothing queued)."""
    a = Asm2(cave + CODE5)
    a.raw(SAVE)
    a.raw(b"\x53\x56\x57")                           # push rbx, rsi, rdi   (aligned, as in CODE4)
    a.raw(b"\x48\x81\xEC\xA0\x00\x00\x00")           # sub rsp, 0xA0
    for i in range(4):
        a.raw(b"\x0F\x11" + bytes([0x84 + 8 * i, 0x24]) + struct.pack("<I", 0x60 + 16 * i))  # movups [rsp+..], xmmi
    a.rip(b"\x8B\x1D", cave + LOAD_ID)               # mov ebx, [load_id]
    a.rip(b"\xC7\x05", cave + LOAD_ID, b"\x00\x00\x00\x00")  # mov dword [load_id], 0   (once)
    a.raw(b"\x89\xD9")                               # mov ecx, ebx
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + ENTRY_FROM_ID))
    a.raw(b"\xFF\xD0")                               # call rax   (id -> entry)
    a.rip(b"\x48\x89\x05", cave + LOAD_ENTRY)        # mov [load_entry], rax
    a.raw(b"\x48\x85\xC0")                           # test rax, rax
    a.j32(b"\x0F\x84", "done")
    a.rip(b"\x83\x3D", cave + FREE_FIRST, b"\x00")   # cmp dword [free_first], 0
    a.j32(b"\x0F\x84", "kept_old")
    a.rip(b"\xC7\x05", cave + FREE_FIRST, b"\x00\x00\x00\x00")  # mov dword [free_first], 0
    a.rip(b"\x8B\x0D", cave + WEAPON_GROUP)          # mov ecx, [weapon_group]
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + FREE_GROUP))
    a.raw(b"\xFF\xD0")                               # call rax   (his last room's files)
    a.label("kept_old")
    # The equip path's loader, not just its QUEUE_FILES step: it also queues the holder character's weapon motion
    # set (exe+0x3EF910(character, slot): Sora's W_EX010.mset, which every keyblade he holds plays).
    a.raw(b"\xB9" + struct.pack("<I", WEAPON_CHARACTER))  # mov ecx, 1          (character)
    a.raw(b"\x31\xD2")                               # xor edx, edx          (slot 0)
    a.raw(b"\x41\x89\xD8")                           # mov r8d, ebx          (weapon entry id)
    a.rip(b"\x44\x8B\x0D", cave + WEAPON_GROUP)      # mov r9d, [weapon_group]
    a.raw(b"\x48\xC7\x44\x24\x20" + struct.pack("<I", WEAPON_FILES))  # mov qword [rsp+0x20], 4
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + LOAD_WEAPON))
    # FILES_ONLY (Drive form characters): just the entry's own files, QUEUE_FILES(entry, group, 4, -1), the
    # loader's first step; its second, the holder's weapon motion set (exe+0x3EF910), overflowed the stack while
    # this player was in Limit Form (main.py _real_weapon), and a character needs none.
    a.rip(b"\x83\x3D", cave + FILES_ONLY, b"\x00")   # cmp dword [files_only], 0
    a.j32(b"\x0F\x84", "both_steps")
    a.raw(b"\x89\xD9")                               # mov ecx, ebx          (entry id)
    a.raw(b"\x44\x89\xCA")                           # mov edx, r9d          (group)
    a.raw(b"\x41\xB8" + struct.pack("<I", WEAPON_FILES))  # mov r8d, 4
    a.raw(b"\x41\xB9\xFF\xFF\xFF\xFF")               # mov r9d, -1
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + QUEUE_FILES))
    a.label("both_steps")
    a.raw(b"\x49\x89\xC3")                           # mov r11, rax   (the flips use rcx, rdx, r8)
    a.raw(b"\x51\x52\x41\x50")                       # push rcx, rdx, r8
    _flip_hidden(a, cave, "load_hide")               # other copies out of sight: the cache makes new ones
    a.raw(b"\x41\x58\x5A\x59")                       # pop r8, rdx, rcx
    a.raw(b"\x41\xFF\xD3")                           # call r11
    # FILES_ONLY: up to two more files by name into the same group (a Drive form's keyblade motion sets,
    # FW_LOAD_NAMES), as the loader's second step queues a holder's (exe+0x39DF00(name, group, 0)). Still with the
    # other copies out of sight: the copies' weapons' motion sets exist elsewhere (his own Donald's and Goofy's), and
    # queued by name with those in view they were shared instead of loaded (party_sync, user-tested 2026-10-22).
    a.rip(b"\x83\x3D", cave + FILES_ONLY, b"\x00")   # cmp dword [files_only], 0
    a.j32(b"\x0F\x84", "no_names")
    for n, at in enumerate(FW_NAME_SLOTS):
        a.rip(b"\x80\x3D", cave + at, b"\x00")       # cmp byte [name n], 0
        a.j32(b"\x0F\x84", f"name{n}_done")
        a.rip(b"\x48\x8D\x0D", cave + at)            # lea rcx, [name n]
        a.rip(b"\x8B\x15", cave + WEAPON_GROUP)      # mov edx, [weapon_group]
        a.raw(b"\x45\x31\xC0")                       # xor r8d, r8d
        a.raw(b"\x48\xB8" + struct.pack("<Q", base + QUEUE_NAME))
        a.raw(b"\xFF\xD0")                           # call rax
        a.label(f"name{n}_done")
    a.label("no_names")
    _flip_hidden(a, cave, "load_unhide")
    a.raw(b"\x31\xC9")                               # xor ecx, ecx
    a.raw(b"\x48\xB8" + struct.pack("<Q", base + START_LOADING))
    a.raw(b"\xFF\xD0")                               # call rax   (start reading them)
    a.label("done")
    for i in range(4):
        a.raw(b"\x0F\x10" + bytes([0x84 + 8 * i, 0x24]) + struct.pack("<I", 0x60 + 16 * i))  # movups xmmi, [rsp+..]
    a.raw(b"\x48\x81\xC4\xA0\x00\x00\x00")           # add rsp, 0xA0
    a.raw(b"\x5F\x5E\x5B")                           # pop rdi, rsi, rbx
    a.raw(RESTORE)
    a.raw(b"\xC3")                                   # ret
    return a.done32()


class AnimHook:
    def __init__(self, mem):
        self.mem = mem
        self.set_motion = mem.base + SET_MOTION
        self.anim_update = mem.base + ANIM_UPDATE
        self.cave = None
        self.spell_cave = None
        self.installed = False

    def code(self):
        return (build_set_motion_patch(self.cave, self.set_motion),
                build_anim_update_patch(self.cave, self.anim_update, self.set_motion, self.mem.base + CHANGE_STAT,
                                        self.spell_cave))

    def disassembly(self):
        import capstone
        md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
        out = []
        for name, code, off in zip(("patch 1 (SetMotion)", "patch 2 (AnimUpdate)"), self.code(), (CODE1, CODE2)):
            out.append(name)
            out += [f"  {i.address - self.cave:#06x}  {i.mnemonic} {i.op_str}" for i in md.disasm(code, self.cave + off)]
        return out

    def prepare(self):
        if self.mem.read(self.set_motion, 5) != SET_MOTION_ORIGINAL or \
                self.mem.read(self.anim_update, 7) != ANIM_UPDATE_ORIGINAL or \
                any(self.mem.read(self.mem.base + s, 12) not in (SLOT_CLEAR_ORIGINAL, None) and
                    not (self.mem.read(self.mem.base + s, 1) == b"\xE9" and self.mem.read(self.mem.base + s + 5, 7)
                         == b"\x90" * 7) for s in SLOT_CLEAR_SITES):  # (or an earlier run's patch 3/4: replaced)
            raise SystemExit("The game code isn't what this patch expects (different version, or already patched).")
        if HUD_GAUGE:
            for site, orig in ((PARTY_MEMBER_FN, PARTY_MEMBER_ORIGINAL), (HUD_TEARDOWN, HUD_TEARDOWN_ORIGINAL)):
                now = self.mem.read(self.mem.base + site, len(orig))
                if now != orig and now[:1] != b"\xE9":
                    raise SystemExit(f"The HUD code at exe+{site:#x} isn't what this patch expects.")
        self.cave = alloc_near(self.mem, self.set_motion, CAVE_SIZE)  # (second page: CODE7; third: CODE5)
        self.mem.write(self.cave, bytes(0x40))
        self.spell_cave = alloc_near(self.mem, self.anim_update, SPELL_CAVE_SIZE)
        self.mem.write(self.spell_cave, struct.pack("<IIIII", 0, 0, 8, 0, 0))
        self.mem.write(self.spell_cave + SPELL_CODE, build_spell_code(self.spell_cave, self.mem.base))
        if self.mem.read(self.mem.base + INFO_BAR, len(INFO_BAR_ORIGINAL)) == INFO_BAR_ORIGINAL:
            info = build_info_code(self.spell_cave, self.mem.base)
            assert INFO_CODE + len(info) <= INFO_TEXT
            self.mem.write(self.spell_cave + INFO_CODE, info)
        else:   # (another version of the game: no notices, patch 2's call just returns)
            self.mem.write(self.spell_cave + INFO_CODE, b"\xC3")
            self.info_off = True
        code1, code2 = self.code()
        code4 = build_create_weapon(self.cave, self.mem.base)
        code5 = build_queue_weapon_files(self.cave, self.mem.base)
        assert CODE2 + len(code2) <= DMG_TABLE and CODE4 + len(code4) <= CODE14 \
            and CODE5 + len(code5) <= CAVE_SIZE
        self.mem.write(self.cave + CODE5, code5)
        self.mem.write(self.cave + WEAPON_GROUP, struct.pack("<I", ROXAS_GROUP))
        for off, site in zip(SLOT_CLEAR_CODE, SLOT_CLEAR_SITES):
            stub = build_slot_clear_patch(self.cave, off, self.mem.base + site)
            assert len(stub) <= 0x100 and off + len(stub) <= CAVE_SIZE
            self.mem.write(self.cave + off, stub)
        code6 = build_get_stats_slot(self.cave, self.mem.base)
        assert CODE6 + len(code6) <= 0x1000
        self.mem.write(self.cave + CODE6, code6)
        code7 = build_bind_gauge(self.cave, self.mem.base)
        assert CODE7 + len(code7) <= 0x2000
        self.mem.write(self.cave + CODE7, code7)
        code8 = build_make_gauge(self.cave, self.mem.base)
        party = build_party_stub(self.cave, self.mem.base)
        teardown = build_teardown_stub(self.cave, self.mem.base)
        assert CODE8 + len(code8) <= PARTY_STUB and PARTY_STUB + len(party) <= TEARDOWN_STUB \
            and TEARDOWN_STUB + len(teardown) <= 0x2000
        self.mem.write(self.cave + CODE8, code8)
        self.mem.write(self.cave + PARTY_STUB, party)
        self.mem.write(self.cave + TEARDOWN_STUB, teardown)
        code9 = build_gauge_follow(self.cave, self.mem.base)
        code10 = build_gauge_state(self.cave, self.mem.base)
        assert TEARDOWN_STUB + len(teardown) <= CODE9 and CODE9 + len(code9) <= 0x1380
        self.mem.write(self.cave + CODE9, code9)
        self.mem.write(self.cave + CODE10, code10)
        code11 = build_regroup(self.cave, self.mem.base)
        assert CODE11 + len(code11) <= 0x1600 and CM_STUB + 0x60 <= CODE10 and CODE10 + len(code10) <= CAVE_SIZE
        self.mem.write(self.cave + CODE11, code11)
        p1 = build_puppet_set_motion(self.cave, self.set_motion)
        p2 = build_puppet_anim_update(self.cave, self.anim_update, self.set_motion)
        assert GZ_STUB + 0x40 <= PUPPET1 and PUPPET1 + len(p1) <= PUPPET2 and PUPPET2 + len(p2) <= CAVE_SIZE
        self.mem.write(self.cave + PUPPETS, bytes(PUPPET_SLOTS * PUPPET_SIZE))
        self.mem.write(self.cave + PUPPET1, p1)
        self.mem.write(self.cave + PUPPET2, p2)
        for _, _, cmp_prefix, next_char, back, at in LOCK_SKIPS:
            lock = build_lock_skip(self.cave, self.mem.base, cmp_prefix, next_char, back, at)
            assert PUPPETS + PUPPET_SLOTS * PUPPET_SIZE <= at and len(lock) <= LOCK_SKIP_SIZE \
                and at + LOCK_SKIP_SIZE <= SLOT_CLEAR_CODE[0]
            self.mem.write(self.cave + at, lock)
        code12 = build_react_motion(self.cave, self.mem.base)
        assert CODE12 + len(code12) <= 0x2000
        self.mem.write(self.cave + REACT_MSET, struct.pack("<Q", 0))
        self.mem.write(self.cave + CODE12, code12)
        code13 = build_spawn_group(self.cave, self.mem.base)
        assert PUPPETS + PUPPET_SLOTS * PUPPET_SIZE <= CAVE_SIZE and CODE13 + len(code13) <= 0x2000
        self.mem.write(self.cave + SPAWN_REQ, struct.pack("<I", 0))
        self.mem.write(self.cave + PARTNER_HIDE, struct.pack("<I", 0))
        self.mem.write(self.cave + FREE_REQ, struct.pack("<I", 0))
        self.mem.write(self.cave + FW_HOLDER, bytes(FW_LOAD_NAMES + 0x80 - FW_HOLDER))
        self.mem.write(self.cave + FW_NAME_SLOTS[2], bytes(0x80))
        self.mem.write(self.cave + PUPPET_BLEND, struct.pack("<f", PUPPET_BLEND_DEFAULT))
        self.mem.write(self.cave + CODE13, code13)
        code14 = build_partner_visibility(self.cave)
        assert CODE4 + 0x200 <= CODE14 and CODE14 + len(code14) <= CODE6
        self.mem.write(self.cave + CODE14, code14)
        revive = build_revive_stub(self.cave, self.mem.base)
        assert CODE5 + len(code5) <= REVIVE_STUB and REVIVE_STUB + len(revive) <= TL_STUB
        self.mem.write(self.cave + REVIVE_ARMED, struct.pack("<II", 0, 0))
        self.mem.write(self.cave + REVIVE_STUB, revive)
        for at, code in ((TL_STUB, build_target_list_stub(self.cave, self.mem.base)),
                         (TP_STUB, build_target_pick_stub(self.cave, self.mem.base)),
                         (CS_STUB, build_change_stat_hook(self.cave, self.mem.base)),
                         (CM_STUB, build_change_mp_hook(self.cave, self.mem.base)),
                         (GZ_STUB, build_gauge_zero(self.cave, self.mem.base)),
                         (AH_STUB, build_ally_heal(self.cave, self.mem.base)),
                         (LH_STUB, build_low_hp(self.cave, self.mem.base)),
                         (BH_STUB, build_battle_heal(self.cave, self.mem.base))):
            assert REVIVE_STUB + len(revive) <= TL_STUB and at + len(code) <= {
                TL_STUB: TP_STUB, TP_STUB: CM_STUB, CM_STUB: CODE10, GZ_STUB: PUPPET1, CS_STUB: AH_STUB,
                AH_STUB: LH_STUB, LH_STUB: BH_STUB, BH_STUB: PUPPETS}[at], at
            self.mem.write(self.cave + at, code)
        assert CODE10 + len(build_gauge_state(self.cave, self.mem.base)) <= GZ_STUB
        self.mem.write(self.cave + SHOW_ZERO, bytes(16))
        self.mem.write(self.cave + PARTNER_LOW, bytes(8))
        assert PUPPET2 + len(build_puppet_anim_update(self.cave, self.set_motion - SET_MOTION + ANIM_UPDATE,
                                                      self.set_motion)) <= CS_STUB
        self.mem.write(self.cave + PT_CMD, struct.pack("<IiIIII", 0, -1, 0, 0, 0, 0))
        # An earlier run's patches 5/6 (left in while its gauge lived): adopt that gauge, so our teardown stub
        # destroys it.
        site = self.mem.base + PARTY_MEMBER_FN
        if self.mem.read(site, 1) == b"\xE9":
            old_cave = site + 5 + struct.unpack("<i", self.mem.read(site + 1, 4))[0] - PARTY_STUB
            self.mem.write(self.cave + GAUGE_OBJ, self.mem.read(old_cave + GAUGE_OBJ, 8))
        self.mem.write(self.cave + CODE1, code1)
        self.mem.write(self.cave + CODE2, code2)
        self.mem.write(self.cave + CODE4, code4)

    def install(self):
        jump1 = b"\xE9" + rel32(self.set_motion + 5, self.cave + PUPPET1)  # (puppets first, then CODE1 / CODE2)
        jump2 = b"\xE9" + rel32(self.anim_update + 5, self.cave + PUPPET2) + b"\x90\x90"
        slots = [(self.mem.base + site, b"\xE9" + rel32(self.mem.base + site + 5, self.cave + off) + b"\x90" * 7)
                 for off, site in zip(SLOT_CLEAR_CODE, SLOT_CLEAR_SITES)]
        if HUD_GAUGE:  # patches 5/6: his HUD gauge
            b = self.mem.base
            slots += [(b + PARTY_MEMBER_FN, b"\xE9" + rel32(b + PARTY_MEMBER_FN + 5, self.cave + PARTY_STUB)
                       + b"\x90" * (len(PARTY_MEMBER_ORIGINAL) - 5)),
                      (b + HUD_TEARDOWN, b"\xE9" + rel32(b + HUD_TEARDOWN + 5, self.cave + TEARDOWN_STUB) + b"\x90")]
        for site, original, _, _, _, at in LOCK_SKIPS:  # patches 7 and 8: the partner isn't a lock-on target
            if self.mem.read(self.mem.base + site, 5) == original:
                slots.append((self.mem.base + site, b"\xE9" + rel32(self.mem.base + site + 5, self.cave + at)))
        # patch 10: knocked out instead of Game Over (reviving); an earlier run's is replaced (its cave may still
        # say armed)
        site = self.mem.base + REVIVE_SITE
        if self.mem.read(site, 5) == REVIVE_ORIGINAL or self.mem.read(site, 1) == b"\xE9":
            slots.append((site, b"\xE9" + rel32(site + 5, self.cave + REVIVE_STUB)))
        # patches 11-13: healing the partner from the command menu (an earlier run's are replaced)
        for site, original, at in ((TL_SITE, TL_ORIGINAL, TL_STUB), (TP_SITE, TP_ORIGINAL, TP_STUB),
                                   (CHANGE_STAT, CS_ORIGINAL, CS_STUB), (CHANGE_MP, CM_ORIGINAL, CM_STUB),
                                   (GZ_SITE, GZ_ORIGINAL, GZ_STUB)):
            # (patches 16 and 17, AH_SITE / LH_SITE, didn't make Donald heal and 17 told every party member's AI
            # the player was low: no longer put in; MENU_PATCHES still restores an earlier run's)
            site += self.mem.base
            if self.mem.read(site, len(original)) == original or self.mem.read(site, 1) == JMP:
                slots.append((site, JMP + rel32(site + 5, self.cave + at) + NOP * (len(original) - 5)))
        # patch 18: a call, not a jump (an earlier run's points into its cave: replaced too)
        site = self.mem.base + BH_SITE
        if self.mem.read(site, 1) == b"\xE8":
            slots.append((site, b"\xE8" + rel32(site + 5, self.cave + BH_STUB)))
        self._patch([(self.set_motion, jump1), (self.anim_update, jump2)] + slots)
        self.installed = True

    def uninstall(self):
        if self.installed:
            self.mem.write(self.cave + CTRL2, struct.pack("<QII", 0, 0, 0))
            self.mem.write(self.cave + ON, struct.pack("<II", 0, 0))
            self.mem.write(self.cave + PENDING, struct.pack("<I", 0))
            # (patches 3/4 stay out: a weapon of his removed after we leave would write past him again; harmless
            # for everyone else, and unpatch.py restores them. Patches 5/6 too, while his gauge lives: the HUD
            # teardown must destroy it. Patch 2 stops keeping it on him, so it shows Sora until then.)
            gauge = struct.unpack("<Q", self.mem.read(self.cave + GAUGE_OBJ, 8))[0]
            self.mem.write(self.cave + ROXAS_PTR, struct.pack("<Q", 0))
            if gauge:
                self.mem.write(gauge + 0x40, self.mem.read(self.mem.base + PARTY_TABLE, 8))
            self._patch([(self.anim_update, ANIM_UPDATE_ORIGINAL), (self.set_motion, SET_MOTION_ORIGINAL)]
                        + [(self.mem.base + site, original) for site, original, *_ in LOCK_SKIPS]
                        + [(self.mem.base + REVIVE_SITE, REVIVE_ORIGINAL)]  # (dying works as usual again)
                        + [(self.mem.base + site, original) for site, original in MENU_PATCHES])
            self.installed = False

    def _patch(self, writes):
        """Write code with every game thread paused and none of them inside the bytes being changed."""
        from memory import _find_pid
        from watch_writes import OFF_RIP, THREAD_ALL_ACCESS, Context, thread_ids

        # This game's threads (same-PC co-op runs two games: by name we'd pause the other one and patch this one live)
        pid = getattr(self.mem, "pid", None) or _find_pid("KINGDOM HEARTS II FINAL MIX.exe")
        for attempt in range(50):
            handles = []
            for tid in thread_ids(pid):
                h = k32.OpenThread(THREAD_ALL_ACCESS, False, tid)
                if h:
                    k32.SuspendThread(h)
                    handles.append(h)
            try:
                busy = False
                for h in handles:
                    ctx = Context()
                    if ctx.get(h):
                        rip = ctx.q(OFF_RIP)
                        if any(addr < rip < addr + len(data) for addr, data in writes):
                            busy = True
                if not busy:
                    for addr, data in writes:
                        old = ctypes.c_ulong()
                        k32.VirtualProtectEx(self.mem.handle, addr, len(data), PAGE_EXECUTE_READWRITE, ctypes.byref(old))
                        self.mem.write(addr, data)
                        k32.VirtualProtectEx(self.mem.handle, addr, len(data), old.value, ctypes.byref(old))
                        k32.FlushInstructionCache(self.mem.handle, addr, len(data))
                    return
            finally:
                for h in handles:
                    k32.ResumeThread(h)
                    k32.CloseHandle(h)
            time.sleep(0.001)
        raise OSError("couldn't find a safe moment to patch")

    def request(self, index, donald_obj):
        """Make Donald play `index` (switches on his next animation update), or None to give him back to his AI."""
        self.mem.write(self.cave + REACT_MSET, struct.pack("<Q", 0))
        if index is None:
            self.mem.write(self.cave + ON, struct.pack("<I", 0))
            self.mem.write(self.cave + PENDING, struct.pack("<I", 0))
        else:
            self.mem.write(self.cave, struct.pack("<QIII", donald_obj + CONTROLLER_OFFSET, 1, index, 1))

    def request_react(self, entry, mset, donald_obj):
        """Make him play entry `entry` of move set `mset` (a reaction command's animation, see REACT_MSET)."""
        self.mem.write(self.cave + REACT_MSET, struct.pack("<Q", mset))
        self.mem.write(self.cave, struct.pack("<QIII", donald_obj + CONTROLLER_OFFSET, 1, entry, 1))

    def damage(self, obj, change):
        """Have the game apply `change` HP (negative = damage) to character object `obj` on its next update,
        through its own ChangeStat, so a killing blow really kills. Returns False if the table is full."""
        table = self.mem.read(self.cave + DMG_TABLE, 16 * DMG_SLOTS)
        free = None
        for i in range(DMG_SLOTS):
            o, c = struct.unpack_from("<Qi", table, 16 * i)
            if o == obj and c:
                return True  # already queued; wait until it's applied
            if free is None and (c == 0):
                free = i
        if free is None:
            return False
        self.mem.write(self.cave + DMG_TABLE + 16 * free, struct.pack("<Qi", obj, change))
        self.mem.write(self.cave + DMG_ANY, struct.pack("<I", 1))
        return True

    def magic_command(self, slot):
        """This game's command id for magic slot `slot` (0 Fire .. 4 Magnet, 5 Reflect), or 0 if it isn't loaded
        (casting it then would read a null pointer)."""
        if not 0 <= slot < MAGIC_SLOTS:
            return 0
        data = struct.unpack("<Q", self.mem.read(self.mem.base + MAGIC_TABLE + MAGIC_STEP * slot + 0x48, 8))[0]
        return struct.unpack("<H", self.mem.read(data + 0x26, 2))[0] if data else 0

    def cast(self, slot, delay_frames=None):
        """Have the partner cast magic slot `slot` on his next update and release it `delay_frames` updates later.
        False if not possible (no spell cave, or the spell isn't loaded here). A cast still waiting (he wasn't
        updating: hidden, loading) is replaced, so an old one doesn't go off late."""
        if not (self.installed and self.spell_cave):
            return False
        cmd = self.magic_command(slot)
        if not cmd:
            return False
        if delay_frames is not None:
            self.mem.write(self.spell_cave + SPELL_DELAY, struct.pack("<I", max(1, delay_frames)))
        self.mem.write(self.spell_cave + SPELL_REQ, struct.pack("<I", cmd))
        return True

    def spell_counts(self):
        """(casts started, spells released) on the partner so far."""
        if not self.spell_cave:
            return 0, 0
        return struct.unpack("<II", self.mem.read(self.spell_cave + SPELL_CASTS, 8))

    def damage_pending(self):
        table = self.mem.read(self.cave + DMG_TABLE, 16 * DMG_SLOTS)
        busy = any(struct.unpack_from("<Qi", table, 16 * i)[1] for i in range(DMG_SLOTS))
        if not busy:
            self.mem.write(self.cave + DMG_ANY, struct.pack("<I", 0))
        return busy

    def create_weapon(self, source=0, entry_id=0, hide=(), replace=0):
        """Have the game build the partner a weapon during his next AnimUpdate (CODE4): weapon entry `entry_id`
        (its files must be loaded: load_weapon_files), or else one like the existing weapon object `source`
        (Sora's: its files are loaded). `hide`: file cache records the constructor mustn't find (HIDE).
        `replace`: his current weapon, removed first (if he still holds it). Poll weapon() for the result."""
        self.mem.write(self.cave + OLD_WEAPON, struct.pack("<Q", replace))
        hide = list(hide)[:HIDE_SLOTS]
        self.mem.write(self.cave + HIDE, struct.pack(f"<{HIDE_SLOTS}Q", *(hide + [0] * (HIDE_SLOTS - len(hide)))))
        self.mem.write(self.cave + WEAPON, struct.pack("<Q", 0))
        self.mem.write(self.cave + WEAPON_SOURCE, struct.pack("<Q", source))
        self.mem.write(self.cave + BUILD_ID, struct.pack("<I", entry_id))
        self.mem.write(self.cave + CREATE, struct.pack("<I", 1))

    def create_form_weapon(self, holder, entry_id, slot, motion, motion_group, hide=()):
        """Have CODE4 build a Drive form character's keyblade (form_standin): weapon entry `entry_id` (its files
        loaded in WEAPON_GROUP, his keyblade's), held by `holder` in `slot`, playing motion set `motion` (a file
        name, loaded in `motion_group`). Poll form_weapon() for it; his own keyblade ([WEAPON]) is left alone."""
        self.mem.write(self.cave + OLD_WEAPON, struct.pack("<Q", 0))
        hide = list(hide)[:HIDE_SLOTS]
        self.mem.write(self.cave + HIDE, struct.pack(f"<{HIDE_SLOTS}Q", *(hide + [0] * (HIDE_SLOTS - len(hide)))))
        self.mem.write(self.cave + FW_DONE, struct.pack("<I", 0))
        self.mem.write(self.cave + FW_HOLDER, struct.pack("<QIIQI", holder, slot, 0, 0, motion_group))
        self.mem.write(self.cave + FW_MSET_NAME, motion.encode("latin-1")[:0x3F].ljust(0x40, b"\0"))
        self.mem.write(self.cave + BUILD_ID, struct.pack("<I", entry_id))
        self.mem.write(self.cave + CREATE, struct.pack("<I", 1))

    def cancel_create(self):
        """Take back a weapon build (CODE4) not run yet: its holder is gone with a room. True if one was waiting."""
        if not self.create_pending():
            return False
        self.mem.write(self.cave + CREATE, struct.pack("<I", 0))
        self.mem.write(self.cave + FW_HOLDER, bytes(FW_MSET_NAME + 0x40 - FW_HOLDER))
        return True

    def cancel_load(self):
        """Take back a file request (CODE5) not run yet: its group is freed with a room. True if one was waiting."""
        if not self.load_pending():
            return False
        self.mem.write(self.cave + LOAD_ID, struct.pack("<I", 0))
        return True

    def form_weapon(self):
        """The form keyblade CODE4 built (0 until then); clears the request so his own builds are as before."""
        if self.create_pending() or not struct.unpack("<I", self.mem.read(self.cave + FW_DONE, 4))[0]:
            return 0
        built = struct.unpack("<Q", self.mem.read(self.cave + FW_RESULT, 8))[0]
        self.mem.write(self.cave + FW_HOLDER, bytes(FW_MSET_NAME + 0x40 - FW_HOLDER))
        return built or -1

    def load_weapon_files(self, entry_id, hide=(), free_first=False, group=ROXAS_GROUP, files_only=False, names=()):
        """Have the game queue weapon entry `entry_id`'s files (CODE5) during the partner's next AnimUpdate, with
        the file cache records `hide` out of sight (HIDE), after freeing his group's old files if `free_first`
        (only once no weapon uses them). queued_entry() then gives its object entry; file_cache.py says when the
        files are in."""
        self.mem.write(self.cave + FREE_FIRST, struct.pack("<I", 1 if free_first else 0))
        self.mem.write(self.cave + FILES_ONLY, struct.pack("<I", 1 if files_only else 0))
        for at, n in zip(FW_NAME_SLOTS, (list(names) + [""] * len(FW_NAME_SLOTS))[:len(FW_NAME_SLOTS)]):
            self.mem.write(self.cave + at, n.encode("latin-1")[:0x3F].ljust(0x40, b"\0"))
        self.mem.write(self.cave + WEAPON_GROUP, struct.pack("<I", group))  # (CODE4 reads it too)
        hide = list(hide)[:HIDE_SLOTS]
        self.mem.write(self.cave + HIDE, struct.pack(f"<{HIDE_SLOTS}Q", *(hide + [0] * (HIDE_SLOTS - len(hide)))))
        self.mem.write(self.cave + LOAD_ENTRY, struct.pack("<Q", 0))
        self.mem.write(self.cave + LOAD_ID, struct.pack("<I", entry_id))

    def request_stats_slot(self):
        """Have CODE6 give the partner a stats slot from the game during his next AnimUpdate."""
        self.mem.write(self.cave + STATS_RESULT, struct.pack("<Q", 0))
        self.mem.write(self.cave + STATS_REQ, struct.pack("<I", 1))

    def free_group(self, group):
        """Have CODE13 free file group `group` during the partner's next AnimUpdate."""
        self.mem.write(self.cave + FREE_REQ, struct.pack("<I", group))

    def free_pending(self):
        return struct.unpack("<I", self.mem.read(self.cave + FREE_REQ, 4))[0] != 0

    def create_pending(self):
        """True while a weapon build (CODE4) waits for the partner's next AnimUpdate."""
        return struct.unpack("<I", self.mem.read(self.cave + CREATE, 4))[0] != 0

    def weapon_group(self):
        return struct.unpack("<I", self.mem.read(self.cave + WEAPON_GROUP, 4))[0]

    def set_weapon_group(self, group):
        self.mem.write(self.cave + WEAPON_GROUP, struct.pack("<I", group))

    def load_pending(self):
        """True while a file request (load_weapon_files) waits for CODE5."""
        return struct.unpack("<I", self.mem.read(self.cave + LOAD_ID, 4))[0] != 0

    def spawn_pending(self):
        return struct.unpack("<I", self.mem.read(self.cave + SPAWN_REQ, 4))[0] != 0

    def set_guard_entry(self, n, entry):
        """The object entry copy slot COPY_GUARD[n] may drive (the party guard)."""
        self.mem.write(self.cave + GUARD_ENTRIES + 2 * n, struct.pack("<H", entry))

    def spawn_group(self, name):
        """Have CODE13 spawn this room's spawn list `name` (4 letters, e.g. "m_cp") during the partner's next
        AnimUpdate."""
        self.mem.write(self.cave + SPAWN_REQ, name.encode("latin-1")[:4].ljust(4, b"\0"))

    def cancel_spawn(self, names):
        """Drop a spawn request not run yet if it's one of `names` (4 letters each). True if one was dropped."""
        pending = self.mem.read(self.cave + SPAWN_REQ, 4)
        if pending.rstrip(b"\0").decode("latin-1") in names:
            self.mem.write(self.cave + SPAWN_REQ, struct.pack("<I", 0))
            return True
        return False

    def request_gauge(self):
        """Have CODE8 make (once) and bind the partner's own HUD gauge during his next AnimUpdate."""
        self.mem.write(self.cave + GAUGE_REQ, struct.pack("<I", 1))

    def gauge_pending(self):
        """True while a gauge request (make or bind) waits for CODE8."""
        return struct.unpack("<I", self.mem.read(self.cave + GAUGE_REQ, 4))[0] != 0

    def refresh_gauge_state(self):
        """Have CODE10 refresh his gauge's low-HP look and face during the partner's next AnimUpdate."""
        self.mem.write(self.cave + GAUGE_TARGET, struct.pack("<Q", 0))
        self.mem.write(self.cave + GAUGE_STATE_REQ, struct.pack("<I", 1))

    def gauge_hit(self):
        """Have CODE10 play his gauge's hit (hurt face, ring flash) during the partner's next AnimUpdate."""
        self.mem.write(self.cave + GAUGE_TARGET, struct.pack("<Q", 0))
        self.mem.write(self.cave + GAUGE_STATE_REQ, struct.pack("<I", 2))

    def set_partner_low(self, low):
        """Patch 16: Donald heals the player (and so the partner beside him) while `low`."""
        self.mem.write(self.cave + PARTNER_LOW, struct.pack("<I", 1 if low else 0))

    def party_heal(self):
        """The last HP gain of a party member since the last call (0 if none)."""
        v = struct.unpack("<i", self.mem.read(self.cave + PARTY_HEAL, 4))[0]
        if v:
            self.mem.write(self.cave + PARTY_HEAL, struct.pack("<i", 0))
        return v

    def show_zero(self, which, character):
        """Party gauges show 0 HP for `character` (0: nobody) in place `which` (0 the player, 1 the partner's
        stand-in), patch 15."""
        self.mem.write(self.cave + SHOW_ZERO + 8 * which, struct.pack("<Q", character))

    def gauge_request(self, kind, gauge=0):
        """CODE10 request `kind` (1 refresh, 2 hit, 3 knocked out, 4 normal face) for `gauge` (0: his) during the partner's next
        AnimUpdate; False while another is still waiting."""
        if struct.unpack("<I", self.mem.read(self.cave + GAUGE_STATE_REQ, 4))[0]:
            return False
        self.mem.write(self.cave + GAUGE_TARGET, struct.pack("<Q", gauge))
        self.mem.write(self.cave + GAUGE_STATE_REQ, struct.pack("<I", kind))
        return True

    def gauge(self):
        return struct.unpack("<Q", self.mem.read(self.cave + GAUGE_OBJ, 8))[0]

    def bind_party_gauge(self, which):
        """HUD test: have CODE7 bind party gauge `which` (1 or 2) to the partner during his next AnimUpdate."""
        self.mem.write(self.cave + HUD_REQ, struct.pack("<I", which))

    def stats_slot(self):
        """His stats slot once CODE6 ran (0 before)."""
        return struct.unpack("<Q", self.mem.read(self.cave + STATS_RESULT, 8))[0]

    def queued_entry(self):
        """None while the request is still waiting for CODE5, else the entry it found (0 = no such id)."""
        if struct.unpack("<I", self.mem.read(self.cave + LOAD_ID, 4))[0]:
            return None
        return struct.unpack("<Q", self.mem.read(self.cave + LOAD_ENTRY, 8))[0]

    def weapon(self):
        return struct.unpack("<Q", self.mem.read(self.cave + WEAPON, 8))[0]

    def forget_weapon(self):
        """Room change: the weapon is gone with the old room; stop the patch from writing to it."""
        self.mem.write(self.cave + CREATE, struct.pack("<I", 0))
        self.mem.write(self.cave + LOAD_ID, struct.pack("<I", 0))
        self.mem.write(self.cave + OLD_WEAPON, struct.pack("<Q", 0))
        self.mem.write(self.cave + WEAPON, struct.pack("<Q", 0))
        self.mem.write(self.cave + STATS_REQ, struct.pack("<I", 0))
        self.mem.write(self.cave + STATS_RESULT, struct.pack("<Q", 0))
        self.follow(None, 0)

    def follow(self, index, obj, start=True):
        """The follower `obj` (0 = none) plays animation `index` too (start=True restarts it on its next update)."""
        if not obj or index is None:
            self.mem.write(self.cave + CTRL2, struct.pack("<QII", 0, 0, 0))
        elif start:
            self.mem.write(self.cave + CTRL2, struct.pack("<QII", obj + CONTROLLER_OFFSET, index, 1))
        else:
            self.mem.write(self.cave + CTRL2, struct.pack("<QI", obj + CONTROLLER_OFFSET, index))

    def puppet(self, slot, obj, anim, pos, yaw, restart):
        """Puppet `slot` (0..PUPPET_SLOTS-1): character `obj` plays animation `anim` (from the start if `restart`)
        at position `pos`, facing `yaw`; obj 0 frees the slot (the character's own logic takes over again)."""
        at = self.cave + PUPPETS + PUPPET_SIZE * slot
        if not obj:
            self.mem.write(at, bytes(PUPPET_SIZE))
            return
        self.mem.write(at + 8, struct.pack("<I", anim))
        if pos is not None:  # (None: something else keeps it placed, anim_hook CODE14 for the form character)
            self.mem.write(at + 0x10, struct.pack("<4f", *pos, yaw))
        if restart:
            self.mem.write(at + 0xC, struct.pack("<I", 1))
        self.mem.write(at, struct.pack("<Q", obj + CONTROLLER_OFFSET))

    def set_revive(self, armed):
        """Patch 10 on (the player is knocked out at 0 HP instead of dying) or off."""
        self.mem.write(self.cave + REVIVE_ARMED, struct.pack("<I", 1 if armed else 0))

    def set_partner_target(self, command):
        """The partner's name in the command menu's target lists (a target command id, 0: none)."""
        self.mem.write(self.cave + PT_CMD, struct.pack("<I", command))

    def take_heals(self):
        """(HP, MP) the player gave the partner from the menu since the last call (patch 13), and whether a pick
        is still waiting for its heal."""
        redirect, hp, mp = struct.unpack("<IiI", self.mem.read(self.cave + REDIRECT, 12))
        if hp or mp:
            self.mem.write(self.cave + HEAL_HP, struct.pack("<ii", 0, 0))  # (a gain landing in between: next call)
        return hp, mp, bool(redirect)

    def clear_redirect(self):
        self.mem.write(self.cave + REDIRECT, struct.pack("<I", 0))

    def self_heal(self):
        """The player's HP gains since the last call (their Cure's amount)."""
        v = struct.unpack("<i", self.mem.read(self.cave + SELF_HEAL, 4))[0]
        if v:
            self.mem.write(self.cave + SELF_HEAL, struct.pack("<i", 0))
        return v

    def info(self, text):
        """Show `text` (game encoding, 0-terminated; notify.info_text) in the INFORMATION bar at the next safe frame.
        False while an earlier one is still waiting."""
        if not self.spell_cave or getattr(self, "info_off", False) or \
                struct.unpack("<I", self.mem.read(self.spell_cave + INFO_REQ, 4))[0]:
            return False
        self.mem.write(self.spell_cave + INFO_TEXT, text[:INFO_TEXT_SIZE - 1] + b"\0")
        self.mem.write(self.spell_cave + INFO_REQ, struct.pack("<I", 1))
        return True

    def info_shown(self):
        """How many of our notices the game has shown (INFO_SHOWN)."""
        return struct.unpack("<I", self.mem.read(self.spell_cave + INFO_SHOWN, 4))[0] if self.spell_cave else 0

    def info_cancel(self):
        """Drop a notice still waiting (e.g. when leaving the game)."""
        if self.spell_cave:
            self.mem.write(self.spell_cave + INFO_REQ, struct.pack("<I", 0))

    def downed(self):
        return struct.unpack("<I", self.mem.read(self.cave + DOWNED, 4))[0] != 0

    def clear_downed(self):
        self.mem.write(self.cave + DOWNED, struct.pack("<I", 0))

    def tag_puppet(self, slot, tag):
        """A copy's weapon slot: the handle its holder must have (WEAPON_TAG, the party guard), after puppet()."""
        self.mem.write(self.cave + PUPPETS + PUPPET_SIZE * slot + WEAPON_TAG, tag)

    def keep(self, index, donald_obj):
        """Refresh the controller address (it moves when rooms change) without re-requesting."""
        self.mem.write(self.cave, struct.pack("<QII", donald_obj + CONTROLLER_OFFSET, 1, index))


# When Donald lacks Sora's animation, the closest ones he has (tried in order). Anything else: his own AI.
GLIDE = set(range(200, 210))
FALLBACK = {i: (4, 5) for i in GLIDE}   # glide -> jump, fall (Donald can't glide)
FALLBACK.update({183: (182, 181), 184: (182, 181)})  # combo finishers -> his attacks
FALLBACK.update({i: (192, 191) for i in range(193, 200)})  # Sora's 193-199 (air attacks?) -> his 192/191
FALLBACK.update({154: (165, 153), 155: (166, 153)})  # Drive form combo hits 4/5 (Final, Valor) -> finisher
PARTY = 0xABCFE8
STUCK_AFTER = 0.6  # seconds the partner may play something other than requested (a stance change is shorter)


def available_indices(mem, obj):
    """Animation indices a character really has, read from its move-set files (BAR archives) at
    controller +0x00/+0x08. Animation ID = entry number = index * 4 + variant (the game tries 4 variants).
    Only indices from this set are ever requested, so a missing animation can't reach the game."""
    found = set()
    ctrl = obj + CONTROLLER_OFFSET
    for k in (0, 8):
        ptr = struct.unpack("<Q", mem.read(ctrl + k, 8))[0]
        if not ptr or mem.read(ptr, 3) != b"BAR":
            continue
        count = struct.unpack("<i", mem.read(ptr + 4, 4))[0]
        table = mem.read(ptr + 0x10, 16 * count)
        for i in range(count):
            _, _, name, _, size = struct.unpack_from("<HH4sII", table, 16 * i)
            if size and name not in (b"DUMM", bytes(4)):
                found.add(i // 4)
    return found


# Animations only the partner (who carries Sora's moves) has, best first. 56 = casting a spell: in the partner's
# set and Sora's lion set (Pride Lands), not in Donald's, Goofy's, Simba's or any guest's. 201 = glide: also
# Riku's (a party member in the last world), so it only counts when no party member has 56.
PARTNER_MARKS = (56, 201)
_marks = {}  # (object, move-set pointer) -> its animation indices


def partner_object(mem):
    """The party member showing the other player. The game reorders the party ([Sora, Goofy, Donald] happens,
    and Drive forms empty it), so look for the one carrying Sora's moves; else the second slot. 0 if none."""
    slots = struct.unpack("<QQ", mem.read(mem.base + PARTY + 8, 16))
    found = []
    for obj in slots:
        if not obj:
            continue
        key = (obj, struct.unpack("<Q", mem.read(obj + CONTROLLER_OFFSET, 8))[0])
        if key not in _marks:
            _marks[key] = available_indices(mem, obj)
        found.append((obj, _marks[key]))
    for mark in PARTNER_MARKS:
        for obj, indices in found:
            if mark in indices:
                return obj
    return slots[0]


REACT_BASE = 1 << 20  # AnimDriver.current for a reaction animation: REACT_BASE + entry
# The partner's voice lines that take turns (AnimDriver._next_voice, at random): animation index -> clips of his voice bank
# (make_v2_mod PARTNER_VOICE), by the moves Sora shouts on (his P_EX100.mset shout situations): combo hits (4),
# finishers (5 combo, 6 ability), the dodge roll (7, index 209). Roxas (n_roxas): picked by the user, the roll by ear in
# game; Sora (n_sora, his party bank): his voice table's clips. PARTNER: who the other player is shown as (main.py).
PARTNER = "roxas"
_HIT_MOVES = (151, 152, 153, 161, 162, 163, 164, 169, 170, 171, 172, 181, 182, 191, 192, 193, 196)
_FINISHER_MOVES = (154, 155, 183, 184, 194, 165, 166, 167, 197)


def _voice_cycle(hits, finishers, roll):
    return {**{i: hits for i in _HIT_MOVES}, **{i: finishers for i in _FINISHER_MOVES}, 209: roll}


VOICE_CYCLES = {"roxas": _voice_cycle([10, 11, 17], [15, 16, 18, 19], [10, 11, 12, 14]),
                "sora": _voice_cycle([9, 10, 11, 12, 13], [14, 15, 16, 17, 18, 19, 20], [12, 9, 22, 21, 11])}

def bar_entry(mem, bar, i):
    """(address, size) of entry `i` of a loaded BAR archive (its offsets are handles once loaded), or None."""
    from file_cache import pointer
    try:
        if mem.read(bar, 3) != b"BAR" or not 0 <= i < struct.unpack("<i", mem.read(bar + 4, 4))[0]:
            return None
        _, _, name, handle, size = struct.unpack("<HH4sII", mem.read(bar + 0x10 + 16 * i, 16))
        return (pointer(mem, handle), size) if size and name != b"DUMM" else None
    except OSError:
        return None


def react_part(mem, mset, entry, motion):
    """Which part of reaction entry `entry` of move set `mset` holds animation data address `motion` (Sora's
    controller +0x18 points into the playing one), or -1. A reaction entry is a small BAR of its own: its parts
    (take-off, hang, landing, ...) in 4 variants each, played one after another."""
    sub = bar_entry(mem, mset, entry)
    if not sub:
        return -1
    for j in range(64):
        part = bar_entry(mem, sub[0], j)
        if part is None and j >= struct.unpack("<i", mem.read(sub[0] + 4, 4))[0]:
            break
        if part and part[0] <= motion < part[0] + part[1]:
            return j
    return -1


def react_target(mem, mset, entry, part):
    """(the reaction entry's own BAR, part number) to play for reaction entry `entry` of `mset` at part `part`
    (-1: unknown, the first one there), or None if this move set lacks it."""
    sub = bar_entry(mem, mset, entry)
    if not sub:
        return None

    def playable(j):  # an animation: a BAR with a motion (type 9), as the motion setter needs (exe+0x3C8AC8)
        e = bar_entry(mem, sub[0], j)
        try:
            if not e or mem.read(e[0], 3) != b"BAR":
                return False
            n = struct.unpack("<i", mem.read(e[0] + 4, 4))[0]
            return any(struct.unpack("<H", mem.read(e[0] + 0x10 + 16 * k, 2))[0] == 9 for k in range(min(n, 8)))
        except OSError:
            return False
    if part >= 0:
        return (sub[0], part) if playable(part) else None
    for j in range(64):
        if playable(j):
            return sub[0], j
    return None


def map_index(sora_index, available):
    if sora_index in available:
        return sora_index
    for alt in FALLBACK.get(sora_index, ()):
        if alt in available:
            return alt
    return None
LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "anim_log.txt")


class AnimDriver:
    """Makes Donald play the animation the other player's Sora is playing (where Donald has one).

    Every action is logged to anim_log.txt and flushed to disk immediately, so the last lines after a crash
    show what it did last.
    """

    def __init__(self, mem):
        self.logf = open(LOG, "w")
        self.mem = mem
        self.hook = AnimHook(mem)
        self.hook.prepare()
        self.hook.install()
        self.log(f"patches installed, cave {self.hook.cave:#x}")
        self.current = None
        self.donald = None
        self.available = set()
        self.stuck_since = None
        self.follower = 0
        self.no_glide = False
        self._voice_turn = {}  # animation index -> the clip it last played (_next_voice)

    def log(self, text):
        self.logf.write(f"{time.time():.3f} {text}\n")
        self.logf.flush()
        os.fsync(self.logf.fileno())

    def apply(self, sora_index, donald, follower=0, react_mset=0, react_at=-1):
        """sora_index: the other player's animation index, or None to let Donald's AI decide.
        donald: the partner's character object (partner_object()).
        follower: an object that plays the same animation number (v2: the spawned Roxas's keyblade), or 0.
        react_mset: the move set the other player's reaction command animations come from (REACT_MSET), or 0;
        react_at: the part of the reaction entry they play (react_part), -1 if unknown."""
        if donald and donald != self.donald:
            self.available = available_indices(self.mem, donald)  # new room: re-read his move set
            if self.no_glide:  # v2: the game never lets the spawned Roxas glide, and with his real weapon the
                self.available -= GLIDE  # refused glide overflowed the stack: jump/fall stand in (FALLBACK)
            self.log(f"Donald {donald:#x} has {len(self.available)} animation indices")
        want = map_index(sora_index, self.available) if donald and sora_index is not None else None
        react = None
        if want is None and donald and sora_index is not None and react_mset:
            react = react_target(self.mem, react_mset, sora_index, react_at)  # (its own BAR, part)
        if react:
            want = REACT_BASE + sora_index * 64 + react[1]  # (a number of its own: each part is a change)
        if want != self.current or donald != self.donald:
            self.log(f"request {self.current} -> {want} (sora {sora_index}) donald={donald:#x}"
                     + (f": reaction part {react[1]} of {react[0]:#x}" if react else ""))
            if react:
                self.hook.request_react(react[1], react[0], donald)
                self._follow(None, follower, True)  # (his keyblade's move set has no reaction entries)
            else:
                if want in VOICE_CYCLES[PARTNER]:
                    self._next_voice(want, donald)
                self.hook.request(want, donald)
                self._follow(want, follower, True)
        elif react:
            self.hook.keep(react[1], donald)
        elif want is not None:
            self.hook.keep(want, donald)
            self._follow(want, follower, follower != self.follower)
            self._recheck(want, donald)
        self.current, self.donald = want, donald
        self.follower = follower

    def _next_voice(self, index, donald):
        """Before animation `index` starts, set the clip of its voice trigger (frame trigger 13, make_v2_mod
        voice_shouts) in his loaded move set to one of VOICE_CYCLES[PARTNER][index] at random, so the line varies the way Sora's
        does (the party voice table picks among several at random; a guest's trigger names one clip)."""
        try:
            import random
            clip = random.choice(VOICE_CYCLES[PARTNER][index])  # (at random, repeats too, as Sora's do)
            force = os.path.join(os.path.dirname(os.path.abspath(__file__)), "voice_force.txt")
            if os.path.exists(force):  # research: "<animation index> <clip>" plays that clip every time
                for line in open(force).read().splitlines():
                    a, _, c = line.partition(" ")
                    if a.strip() == str(index) and c.strip().lstrip("-").isdigit():
                        clip = int(c)
            self._voice_turn[index] = clip
            mset = struct.unpack("<Q", self.mem.read(donald + CONTROLLER_OFFSET, 8))[0]
            # Every present variant: the roll (209) has only variant 2 (entries 836/837 are DUMM, 839 is past the end).
            count = struct.unpack("<i", self.mem.read(mset + 4, 4))[0]
            for e in range(4 * index, min(4 * index + 4, count)):
                anim = bar_entry(self.mem, mset, e)
                if anim:
                    self._set_voice_clip(anim, clip)
        except (OSError, struct.error):
            pass

    def _set_voice_clip(self, anim, clip):
        n = struct.unpack("<i", self.mem.read(anim[0] + 4, 4))[0]
        for j in range(n):
            kind = struct.unpack("<H", self.mem.read(anim[0] + 0x10 + 16 * j, 2))[0]
            block = bar_entry(self.mem, anim[0], j) if kind == 0x10 else None
            if not block:
                continue
            head = self.mem.read(block[0], 4)
            pos = struct.unpack_from("<H", head, 2)[0]
            for _ in range(head[1]):
                frame, typ, count = struct.unpack("<hBB", self.mem.read(block[0] + pos, 4))
                if typ == 13 and count >= 1:
                    self.mem.write(block[0] + pos + 4, struct.pack("<h", clip))
                pos += 4 + 2 * count

    def _follow(self, want, follower, start):
        """The follower copies the partner's animation number (FOLLOW_ANIMATION), or holds KEY_POSE: the
        spawned Roxas's keyblade, placed in his hand by its world matrix (patch 3), stays in the pose the hand
        offset was measured in, so it stays in his fist in every move."""
        if want is None or not follower:
            self.hook.follow(None, 0)
        elif FOLLOW_ANIMATION:
            self.hook.follow(want, follower, start)
        else:
            self.hook.follow(KEY_POSE, follower, start and follower != self.follower)

    def _recheck(self, want, donald):
        """Safety net: if the game didn't switch (or switched back) and the partner keeps playing something
        else for STUCK_AFTER seconds (a looping spell pose, say), ask again."""
        playing = struct.unpack("<I", self.mem.read(donald + CONTROLLER_OFFSET + 0x28, 4))[0]
        if playing == want:
            self.stuck_since = None
            return
        now = time.time()
        if self.stuck_since is None:
            self.stuck_since = now
        elif now - self.stuck_since > STUCK_AFTER:
            self.log(f"still playing {playing} instead of {want}: asking again")
            self.hook.request(want, donald)
            if FOLLOW_ANIMATION:
                self._follow(want, self.follower, True)
            self.stuck_since = None

    def close(self):
        try:
            self.hook.uninstall()
            self.log("patches removed")
        except OSError:
            pass  # the game is already gone


ARENA = (0x2500000, 0x2600000)  # character objects live in this block of the game's memory (exe-relative)
STATS_PTR = 0x5C0                # character object -> its stat slot


def object_for_slot(mem, slot_addr):
    """The character object whose stat slot is slot_addr, found by scanning the character arena."""
    lo, hi = ARENA
    raw = mem.read(mem.base + lo, hi - lo)
    want = slot_addr.to_bytes(8, "little")
    at = raw.find(want)
    while at >= 0:
        obj = mem.base + lo + at - STATS_PTR
        if at % 8 == 0 and obj % 16 == 0:
            return obj
        at = raw.find(want, at + 1)
    return None
