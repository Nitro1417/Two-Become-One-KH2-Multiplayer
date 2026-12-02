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

local STATUS_FILE = os.getenv("USERPROFILE") .. "\\Documents\\My Games\\KINGDOM HEARTS HD 1.5+2.5 ReMIX\\kh2coop_status.txt"
local mailbox, startTime, frame, lastSeq, staleFrames = nil, 0, 0, -1, 999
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
    if not mailbox then return end

    -- Stop driving Donald if main.py stops sending (AI takes over again).
    local seq = ReadIntA(mailbox + 4)
    if seq ~= lastSeq then
        lastSeq, staleFrames = seq, 0
    else
        staleFrames = staleFrames + 1
    end
    if staleFrames > 30 or ReadIntA(mailbox + 8) ~= 1 then
        status("connected, but main.py isn't sending")
        return
    end
    followThroughDoors()
    if ReadShort(ROOM) ~= ReadShortA(mailbox + 12) then
        status("connected; other player is in a different room")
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
