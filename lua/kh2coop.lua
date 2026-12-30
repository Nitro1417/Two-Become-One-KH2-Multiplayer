-- KH2 online co-op: applies the other player's position to Donald once per frame.
-- main.py writes the state into a small block of game memory (the "mailbox") and
-- puts its address in MAILBOX_FILE, refreshing the file every couple of seconds.
-- Steam 1.0.0.2 addresses; see kh2coop/README.md.

LUA_NAME = "KH2Coop"

local MAILBOX_FILE = os.getenv("USERPROFILE") .. "\\Documents\\My Games\\KINGDOM HEARTS HD 1.5+2.5 ReMIX\\kh2coop_mailbox.txt"
local MAGIC = 0x4332484B   -- "KH2C"
local PARTY = 0xABCFE8     -- [Sora, Donald, Goofy] object pointers
local ROOM = 0x717008      -- world byte, room byte
local DONALD = PARTY + 8
local POS, FACING, YAW = 0x670, 0x680, 0x68C
local POS_COPIES = {POS, 0x838, 0x878, 0x1284, 0x12C8}  -- position and the copies a move's own movement carries
-- Version 2 (mailbox +0x4C = 2): the partner is our own spawned Roxas (object entry 240, make_v2_mod.py), not a
-- party member. His object keeps only the first three position copies; +0x1284/+0x12C8 hold other data there.
local ENTRY_ID, ROXAS_ENTRY = 0x914, 240
-- ... or one of his world costume entries (make_v2_mod.py PARTNER_COSTUMES), which those worlds' rooms spawn instead
local PARTNER_ENTRIES = {[240] = true, [398] = true, [2543] = true, [2544] = true, [2211] = true}
local SPAWNED_COPIES = {POS, 0x838, 0x878}
-- (His keyblade is a real weapon the game builds and attaches itself: main.py / anim_hook.py.)
local ANIM = 0x170  -- +0x170/+0x178 animation data pointers, +0x180 index, +0x184 ID

-- Always-on stand-in hider: scans the character arena (exe+0x2500000..0x2600000) once per room
-- to find the spawned partner object (any PARTNER_ENTRIES entry id).  Uses exe-relative reads
-- (ReadShort/ReadLong without A) so the exe base address is never needed for the scan itself,
-- then derives exe_base from Sora's known absolute pointer to construct the absolute address
-- needed for WriteFloatA/WriteIntA writes.
local frame        = 0          -- frames since load (_OnFrame)
local luaHid       = false      -- this script hid the stand-in (undone once when he's back in our room)
local ARENA_LO     = 0x2500000  -- exe-relative start of the character object arena
local ARENA_STRIDE = 0x200      -- scan step (512 bytes; covers any ≥512-byte-aligned object)
local _arena_abs   = nil        -- absolute address of the partner object (cached per room)
local _arena_room  = nil        -- room value at time of last scan
local _arena_scan  = -999       -- frame of the last scan (rescanned every second while not found)

local function _arena_hide()
    local room = ReadShort(ROOM)
    -- The cached object must still be him (the room's objects get rebuilt, e.g. after Sora goes down)
    if _arena_abs and not PARTNER_ENTRIES[ReadShortA(_arena_abs + ENTRY_ID)] then
        _arena_abs = nil
    end
    if room ~= _arena_room or (not _arena_abs and frame - _arena_scan >= 60) then
        _arena_room, _arena_abs, _arena_scan = room, nil, frame
        -- Pick a party member whose entry id is not in PARTNER_ENTRIES as the exe_base anchor.
        local ref_abs, ref_eid = 0, 0
        for _, ptr in ipairs({PARTY, DONALD, DONALD + 8}) do
            local a = ReadLong(ptr)
            if a ~= 0 then
                local e = ReadShortA(a + ENTRY_ID)
                if e ~= 0 and not PARTNER_ENTRIES[e] then
                    ref_abs, ref_eid = a, e
                    break
                end
            end
        end
        local exe_base, partner_off
        for k = 0, 2047 do
            local off = ARENA_LO + k * ARENA_STRIDE
            local eid = ReadShort(off + ENTRY_ID)
            -- Use the first matching anchor slot to pin exe_base.
            if eid == ref_eid and ref_eid ~= 0 and not exe_base then
                exe_base = ref_abs - off
            end
            -- First slot with a PARTNER_ENTRIES entry that has a live controller.
            if PARTNER_ENTRIES[eid] and ReadLong(off + 0x158) ~= 0 and not partner_off then
                partner_off = off
            end
            if exe_base and partner_off then break end
        end
        if exe_base and partner_off then
            _arena_abs = exe_base + partner_off
        end
    end
    local abs = _arena_abs
    if not abs then return end
    -- A real character's motion controller points back at it. Anything else is a false match (an entry id in the HUD's
    -- memory, 2026-12-29: written every frame, the game crashed drawing it): leave it alone.
    if ReadLongA(abs + 0x168) ~= abs then
        _arena_abs = nil
        return
    end
    luaHid = true
    WriteIntA(abs + 0x124, ReadIntA(abs + 0x124) | 0x180)
    WriteFloatA(abs + 0xA08, 0)
    for _, at in ipairs(SPAWNED_COPIES) do
        WriteFloatA(abs + at,     0)
        WriteFloatA(abs + at + 4, -10000)
        WriteFloatA(abs + at + 8, 0)
    end
end

local STATUS_FILE = os.getenv("USERPROFILE") .. "\\Documents\\My Games\\KINGDOM HEARTS HD 1.5+2.5 ReMIX\\kh2coop_status.txt"
local mailbox, startTime, lastSeq, staleFrames = nil, 0, -1, 999
local lastStatus = nil

local function status(text)
    if text ~= lastStatus then ConsolePrint(text) end
    lastStatus = text
end

-- The LuaBackend console is hidden under Panacea, so also report to a file main.py can read.
-- Rewritten once a second, so a frozen file means the script stopped running.
local function writeReport()
    local f = io.open(STATUS_FILE, "w")
    if f then
        f:write(string.format("time=%d frame=%d start=%d mailbox=%s\n%s\n",
            os.time(), frame, startTime, tostring(mailbox), tostring(lastStatus)))
        f:close()
    end
end

function _OnInit()
    startTime = os.time()
    status("loaded; waiting for main.py")
end

-- Only trust an address file written during this game session and refreshed recently,
-- so a stale file can never point us at memory that no longer exists.
local function refreshMailbox()
    local f = io.open(MAILBOX_FILE, "r")
    if not f then
        mailbox = nil
        status("no mailbox file yet")
        return
    end
    local now = os.time()
    -- Try every entry; pick the first whose magic is valid in this process
    -- (local co-op: multiple processes write their own addresses to the same file)
    for line in f:lines() do
        local addr, stamp = line:match("^(%d+)%s+(%d+)")
        addr, stamp = tonumber(addr), tonumber(stamp)
        if addr and stamp and stamp >= startTime - 5 and stamp >= now - 10 then
            if ReadIntA(addr) == MAGIC then
                mailbox = addr
                f:close()
                status("connected to main.py")
                return
            end
        end
    end
    f:close()
    mailbox = nil
    status("no valid mailbox in file")
end

-- Room sync: when we're in a different room from the other player, any door we go through takes us to
-- their room instead, entering by the door they entered by (so it's a valid entrance).
-- Same technique as the DoorRando mod: when you touch a door the game writes the destination to
-- ROOM+0x20; overwrite the location it's about to load (ROOM+0x00..0x09) and mark the request handled.
local SAVE = 0x9A98B0
local doorsCleared = false

function followThroughDoors()
    if not doorsCleared then
        WriteInt(ROOM + 0x20, -1)  -- forget the last destination so only new door touches count
        doorsCleared = true
        return
    end
    local dest = ReadInt(ROOM + 0x20)
    if dest == -1 or dest == 0xFFFFFFFF then return end
    local partnerRoom = ReadShortA(mailbox + 12)
    local myRoom = ReadShort(ROOM + 0x30)  -- the room we're leaving
    if partnerRoom == myRoom or partnerRoom == (dest & 0xFFFF) then
        WriteInt(ROOM + 0x20, -1)  -- together, or already heading to them: let the door work normally
        return
    end
    local w, r = partnerRoom & 0xFF, (partnerRoom >> 8) & 0xFF
    -- Only follow if they moved after we did (main.py decides): whoever just went somewhere new leads.
    -- Never into the World Map (0x0F) or the special worlds 0x00/0x01, which aren't normal rooms.
    if ReadIntA(mailbox + 0x48) ~= 1 or w == 0x0F or w <= 0x01 then
        WriteInt(ROOM + 0x20, -1)
        status(string.format("door used normally (partner in %02x/%02x, not following)", w, r))
        return
    end
    local door = ReadShortA(mailbox + 14)
    local entry = SAVE + 0x10 + 0x180 * w + 0x6 * r  -- that room's map/battle/event set, as Warp() in GoA does
    WriteByte(ROOM, w)
    WriteByte(ROOM + 1, r)
    WriteShort(ROOM + 2, door)
    WriteShort(ROOM + 4, ReadShort(entry))
    WriteShort(ROOM + 6, ReadShort(entry + 2))
    WriteShort(ROOM + 8, ReadShort(entry + 4))
    WriteByte(SAVE + 0x0C, w)
    WriteByte(SAVE + 0x0D, r)
    WriteShort(SAVE + 0x0E, door)
    WriteInt(ROOM + 0x20, -1)
    status(string.format("door redirected to partner's room %02x/%02x door %d", w, r, door))
end

function _OnFrame()
    frame = frame + 1
    if frame % 30 == 0 then refreshMailbox() end
    if frame % 60 == 0 then writeReport() end
    if not mailbox then
        _arena_hide()
        return
    end

    -- Stop driving Donald if main.py stops sending (AI takes over again).
    local seq = ReadIntA(mailbox + 4)
    if seq ~= lastSeq then
        lastSeq, staleFrames = seq, 0
    else
        staleFrames = staleFrames + 1
    end
    if staleFrames > 30 or ReadIntA(mailbox + 8) ~= 1 then
        status("connected, but main.py isn't sending")
        -- (only after a real silence: a room load pauses main.py's updates for a moment)
        if staleFrames > 120 or ReadIntA(mailbox + 8) ~= 1 then _arena_hide() end
        return
    end
    followThroughDoors()
    if ReadShort(ROOM) ~= ReadShortA(mailbox + 12) then
        status("connected; other player is in a different room")
        -- Hide the spawned partner the same way anim_hook's PARTNER_HIDE patch does it:
        -- zero the fade (+0xA08), set the "hidden" bits in flags (+0x124), and sink underground.
        -- All three every frame so the game can't restore any of them before the next frame.
        if ReadIntA(mailbox + 0x4C) == 2 then
            local named = ReadLongA(mailbox + 0x40)
            if named ~= 0 and PARTNER_ENTRIES[ReadShortA(named + ENTRY_ID)] then
                luaHid = true
                WriteIntA(named + 0x124, ReadIntA(named + 0x124) | 0x180)
                WriteFloatA(named + 0xA08, 0)
                for _, at in ipairs(SPAWNED_COPIES) do
                    WriteFloatA(named + at,     0)
                    WriteFloatA(named + at + 4, -10000)
                    WriteFloatA(named + at + 8, 0)
                end
            else
                -- named is 0: main.py hasn't located the partner yet; fall back to the arena scan.
                _arena_hide()
            end
        end
        return
    end

    -- main.py names the party member to drive (the party order changes); only trust it if it's in the party now.
    local named = ReadLongA(mailbox + 0x40)
    local obj, copies, who = ReadLong(DONALD), POS_COPIES, "Donald"
    if ReadIntA(mailbox + 0x4C) == 2 then
        -- only an object that really is the spawned Roxas (main.py's pointer can be from the previous room)
        obj, copies, who = 0, SPAWNED_COPIES, "Roxas"
        if named ~= 0 and PARTNER_ENTRIES[ReadShortA(named + ENTRY_ID)] then obj = named end
    elseif named ~= 0 and (named == obj or named == ReadLong(DONALD + 8)) then
        obj = named
    end
    if obj == 0 then
        status("connected; no " .. who .. " in this room")
        return
    end
    -- Undo our own hiding once he's back in our room (only then: main.py hides him too, under a Drive form)
    if luaHid and ReadIntA(mailbox + 0x4C) == 2 then
        WriteIntA(obj + 0x124, ReadIntA(obj + 0x124) & 0xFFFFFE7F)  -- clear hidden bits
        WriteFloatA(obj + 0xA08, 1.0)
        luaHid = false
    end
    status("driving " .. who)
    local yaw = ReadFloatA(mailbox + 28)
    -- The character keeps more copies of its position. Moves with their own movement (the dodge roll) carry
    -- these along the move's path, and the game snaps the character to them when the move ends, so keep them
    -- on the other player's real path too.
    local x, y, z = ReadFloatA(mailbox + 16), ReadFloatA(mailbox + 20), ReadFloatA(mailbox + 24)
    for _, at in ipairs(copies) do
        WriteFloatA(obj + at, x)
        WriteFloatA(obj + at + 4, y)
        WriteFloatA(obj + at + 8, z)
    end
    WriteFloatA(obj + FACING, math.sin(yaw))
    WriteFloatA(obj + FACING + 4, 0)
    WriteFloatA(obj + FACING + 8, math.cos(yaw))
    WriteFloatA(obj + YAW, yaw)

    -- Animation override (experimental): Donald's own animation data, chosen by main.py.
    if ReadIntA(mailbox + 0x20) == 1 then
        WriteLongA(obj + ANIM, ReadLongA(mailbox + 0x30))
        WriteLongA(obj + ANIM + 8, ReadLongA(mailbox + 0x38))
        WriteIntA(obj + ANIM + 0x10, ReadIntA(mailbox + 0x24))
        WriteIntA(obj + ANIM + 0x14, ReadIntA(mailbox + 0x28))
    end
end
