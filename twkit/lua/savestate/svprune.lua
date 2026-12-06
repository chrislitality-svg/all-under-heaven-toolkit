--[[
twkit svprune — keep per-character and per-army saved values from growing forever.

Problem: mechanics often store state under keys built from a command-queue index (cqi), e.g.
"mymod_supply_1234". Characters die and armies disband, but their keys stay in the save. In a long campaign
the saved-value string only grows. It slows saving, and without svchunk.lua it eventually crosses ~64 KB and
wipes every mechanic on load.

What this module does: once per human turn it takes a census of living characters and armies, then for each
declared key family
  1. drops every key whose id no longer exists in the world;
  2. if more than `cap` ids remain, keeps the `cap` highest-ranked ids (rank = largest numeric value under any of
     the id's keys, then the larger id). With keep_living = true a family is never cut below its living ids:
     dropping a living id would make the next tick treat that army or character as new. The overflow is logged once.
An empty census (the world walk failed) never counts as "everyone died": the prune is skipped.

Usage:
    local svprune = require("svprune")
    svprune.install(cm, {
        families = {
            { name = "supply", kind = "force", cap = 400, keep_living = true, prefixes = { "mymod_sup_" } },
            { name = "battle", kind = "char",  cap = 120, keep_living = false, prefixes = { "mymod_bat_" } },
        },
        protect = function() return { ["1234"] = true } end,  -- optional: ids another mechanic still accounts for
        log = function(msg) out(msg) end,
    })

`kind` is "char" or "force". `id_pattern` (optional, a Lua pattern with one capture) extracts the id from the key
suffix; the default is "^(%d+)$". Lua 5.1.
]]

local M = { VERSION = "1.0.0" }

local function id_of(pattern, suffix)
	return string.match(suffix, pattern or "^(%d+)$")
end

--- Pure prune over a saved-values table (no game calls; unit-testable).
-- living_char / living_force: sets of id strings. protect: set of id strings never dropped.
-- dropper(key) is called for each removed key. Returns the number of keys dropped.
function M.prune(saved, families, living_char, living_force, protect, note, dropper)
	if type(saved) ~= "table" then return 0 end
	living_char, living_force, protect = living_char or {}, living_force or {}, protect or {}
	note = type(note) == "table" and note or {}
	note.said = type(note.said) == "table" and note.said or {}
	local dropped = 0
	local function drop(keys)
		for i = 1, #keys do
			saved[keys[i]] = nil
			if dropper then dropper(keys[i]) end
			dropped = dropped + 1
		end
	end
	for _, fam in ipairs(families or {}) do
		local living = (fam.kind == "char") and living_char or living_force
		if next(living) then
			local groups = {}
			for k, v in pairs(saved) do
				if type(k) == "string" then
					for _, pfx in ipairs(fam.prefixes) do
						if string.sub(k, 1, string.len(pfx)) == pfx then
							local id = id_of(fam.id_pattern, string.sub(k, string.len(pfx) + 1))
							if id then
								local g = groups[id]
								if not g then g = { keys = {}, rank = 0 }; groups[id] = g end
								g.keys[#g.keys + 1] = k
								if type(v) == "number" and v > g.rank then g.rank = v end
							end
							break
						end
					end
				end
			end
			local keep = {}
			for id, g in pairs(groups) do
				if protect[id] or living[id] then
					keep[#keep + 1] = { id = id, g = g, prot = protect[id] and true or false }
				else
					drop(g.keys)
				end
			end
			local cap = fam.cap or 0
			if cap > 0 and #keep > cap then
				table.sort(keep, function(a, b)
					if a.prot ~= b.prot then return a.prot end
					if a.g.rank ~= b.g.rank then return a.g.rank > b.g.rank end
					return (tonumber(a.id) or 0) > (tonumber(b.id) or 0)
				end)
				local limit = cap
				if fam.keep_living then
					if not note.said[fam.name] then
						note.said[fam.name] = true
						if type(note.log) == "function" then
							note.log("family " .. tostring(fam.name) .. ": " .. #keep .. " living ids over cap " .. cap .. "; kept")
						end
					end
					limit = #keep
				end
				for i = limit + 1, #keep do
					if not keep[i].prot then drop(keep[i].g.keys) end
				end
			end
		end
	end
	return dropped
end

--- Walk the world: returns sets of living character and military-force cqis (as strings).
function M.census(cm)
	local chars, forces = {}, {}
	local function mark(set, obj)
		local cq = obj:cqi()
		if cq ~= nil then set[tostring(cq)] = true end
	end
	local fl = cm:model():world():faction_list()
	for i = 0, fl:num_items() - 1 do
		local f = fl:item_at(i)
		pcall(function()
			local cl = f:character_list()
			for j = 0, cl:num_items() - 1 do
				local c = cl:item_at(j)
				local okn, isnull = pcall(function() return c:is_null_interface() end)
				if not (okn and isnull) then mark(chars, c) end
			end
		end)
		pcall(function()
			local ml = f:military_force_list()
			for j = 0, ml:num_items() - 1 do
				local m = ml:item_at(j)
				local okn, isnull = pcall(function() return m:is_null_interface() end)
				if not (okn and isnull) then
					mark(forces, m)
					pcall(function() if m:has_general() then mark(chars, m:general_character()) end end)
				end
			end
		end)
	end
	return chars, forces
end

--- Register the once-per-human-turn prune. opts: families, protect (function -> set), log.
-- Call it once the campaign manager accepts listeners (e.g. from your first-tick callback). Skipped in multiplayer,
-- where every client would prune on its own turn.
function M.install(cm, opts)
	opts = opts or {}
	if cm.is_multiplayer and cm:is_multiplayer() then return false end
	local note = { said = {}, log = opts.log }
	local last_turn
	local function log(msg) if type(opts.log) == "function" then pcall(opts.log, "svprune: " .. msg) end end
	local function run()
		local turn = cm:model():turn_number()
		if last_turn == turn or type(cm.saved_values) ~= "table" then return end
		local chars, forces = M.census(cm)
		if not next(chars) and not next(forces) then log("census empty; prune skipped"); return end
		local protect = type(opts.protect) == "function" and opts.protect() or {}
		local n = M.prune(cm.saved_values, opts.families, chars, forces, protect, note, function(k)
			pcall(function() cm:set_saved_value(k, nil) end)
		end)
		last_turn = turn
		if n > 0 then log("turn " .. tostring(turn) .. ": dropped " .. n .. " keys") end
	end
	cm:add_listener("twkit_svprune", "FactionTurnStart", true, function(context)
		local ok, err = pcall(function()
			if context:faction() and context:faction():is_human() then run() end
		end)
		if not ok then log("error " .. tostring(err)) end
	end, true)
	return true
end

TWKIT_SVPRUNE = M
return M
