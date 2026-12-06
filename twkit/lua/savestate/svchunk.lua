--[[
twkit svchunk — store campaign saved values past the ~64 KB limit.

Problem (verified on Total War: ATTILA; other titles built on the same campaign-manager script layer may share it,
so test yours): cm:set_saved_value() puts every value into ONE string that the campaign manager writes into
the save as "saved_values". The save stores that string's length in 16 bits, and string positions past 65535
misbehave in the game's Lua build. Once your mod's state grows past about 64 KB, loading a save silently resets
every scripted mechanic. Nothing errors. Long campaigns simply forget their state.

What this module does:
  save  The entries of cm.saved_values are written in sorted key order into chunks of at most `chunk` bytes
        (30,000 by default; whole entries only), as named values <prefix>1 .. <prefix>n. The chunk count goes in
        <prefix>n and the entry count in <prefix>cnt. The vanilla slot keeps the full string only while it fits
        in one chunk, so a game without this module can still read small saves.
  load  Each chunk is parsed on its own into a scratch table. Values are copied into cm.saved_values only after
        parsing; a missing or corrupt chunk keeps whatever parsed cleanly and logs once. The vanilla parser is
        handed "" so it never sees an oversized string. A save made before the module was installed (no chunk
        count) loads the vanilla way.

Entry format (the vanilla one): <key>:<type>:<length>:<value>;   type = number | boolean | string
Unstorable entries (non-string keys, keys containing ':', tables, functions, NaN, +-inf) are skipped and logged once.

Usage, as a required module:
    local svchunk = require("svchunk")      -- or paste the file through twkit/lua/bundle.py
    svchunk.install(cm, { prefix = "mymod_sv_", log = function(msg) out(msg) end })
Install at script load time, before the game loads a save (LoadingGame). Installing twice is a no-op.

Lua 5.1 (the game's dialect). No globals except TWKIT_SVCHUNK, set for scripts that are bundled rather than required.

Two rules of the game's Lua build that this file obeys, and any serialiser you write should too:
  * never build or scan a string longer than ~30 KB in one piece (positions past 65535 are unreliable);
  * call string.find with two or three arguments only. The four-argument "plain" form returned wrong results
    on an 82 KB string in the game and the campaign crashed about 30 seconds later. ":" has no pattern magic,
    so the three-argument form is enough.
]]

local M = { VERSION = "1.0.0" }

M.DEFAULT_CHUNK = 30000

local function storable(k, v)
	local tk, tv = type(k), type(v)
	if tk ~= "string" or string.find(k, ":", 1) then return false end
	if tv == "number" then return v == v and v ~= math.huge and v ~= -math.huge end
	return tv == "boolean" or tv == "string"
end

--- Encode one entry in the vanilla saved-value format.
function M.encode(k, v)
	local sv = tostring(v)
	return k .. ":" .. type(v) .. ":" .. string.len(sv) .. ":" .. sv .. ";"
end

--- Split a saved-values table into chunk strings. Returns chunks, entry_count, skipped_keys.
function M.split(values, limit)
	limit = limit or M.DEFAULT_CHUNK
	local keys, skipped = {}, {}
	for k, v in pairs(values) do
		if storable(k, v) then keys[#keys + 1] = k else skipped[#skipped + 1] = tostring(k) end
	end
	table.sort(keys)
	local chunks, cur, curlen = {}, {}, 0
	for i = 1, #keys do
		local e = M.encode(keys[i], values[keys[i]])
		local el = string.len(e)
		if curlen + el > limit and #cur > 0 then
			chunks[#chunks + 1] = table.concat(cur)
			cur, curlen = {}, 0
		end
		cur[#cur + 1] = e
		curlen = curlen + el
	end
	if #cur > 0 then chunks[#chunks + 1] = table.concat(cur) end
	return chunks, #keys, skipped
end

--- Parse one chunk into `out`. Returns the number of entries, or nil and a reason.
-- Structural errors stop the walk; entries parsed before the error stay in `out`.
function M.parse(str, out)
	if type(str) ~= "string" then return nil, "chunk is not a string" end
	local p, n, len = 1, 0, string.len(str)
	while p <= len do
		local a = string.find(str, ":", p); if not a then return nil, "no ':' after entry " .. n end
		local b = string.find(str, ":", a + 1); if not b then return nil, "no type after entry " .. n end
		local c = string.find(str, ":", b + 1); if not c then return nil, "no length after entry " .. n end
		local name = string.sub(str, p, a - 1)
		local typ = string.sub(str, a + 1, b - 1)
		local L = tonumber(string.sub(str, b + 1, c - 1))
		if name == "" then return nil, "empty key" end
		if not L or L < 0 then return nil, "bad length in " .. name end
		if c + L > len then return nil, "value overruns " .. name end
		local raw = string.sub(str, c + 1, c + L)
		local v
		if typ == "number" then
			v = tonumber(raw)
		elseif typ == "boolean" then
			v = (raw == "true")
		elseif typ == "string" then
			v = raw
		else
			return nil, "type " .. tostring(typ) .. " of " .. name
		end
		if string.sub(str, c + L + 1, c + L + 1) ~= ";" then return nil, "missing ';' after " .. name end
		if v ~= nil then out[name] = v; n = n + 1 end
		p = c + L + 2
	end
	return n
end

--- Parse all chunks and copy the result into `saved`.
-- Returns restored_count, ok. On a missing chunk, a parse error or a count mismatch, entries that did parse are
-- still restored, ok is false, and note.log (if any) is called once.
function M.restore(saved, chunks, want, note)
	note = type(note) == "table" and note or {}
	local function once(msg)
		if note.said then return end
		note.said = true
		if type(note.log) == "function" then note.log(msg) end
	end
	if type(saved) ~= "table" then
		once("saved_values is not a table; nothing restored")
		return 0, false
	end
	local got, total, ok = {}, 0, true
	local n = type(chunks) == "table" and #chunks or 0
	for i = 1, n do
		local s = chunks[i]
		if type(s) ~= "string" or s == "" then
			ok = false
			once("chunk " .. i .. " of " .. n .. " missing; keeping the values parsed so far")
			break
		end
		local k, why = M.parse(s, got)
		if not k then
			ok = false
			once("chunk " .. i .. " of " .. n .. " unreadable (" .. tostring(why) .. "); keeping the values parsed so far")
			break
		end
		total = total + k
	end
	if ok and want ~= nil and want >= 0 and total ~= want then
		ok = false
		once("chunks hold " .. total .. " values, the save says " .. tostring(want))
	end
	for k, v in pairs(got) do saved[k] = v end
	return total, ok
end

--- Wrap cm.save_value / cm.load_value. opts: prefix (default "twk_sv_"), chunk (bytes), log (function(msg)).
function M.install(cm, opts)
	opts = opts or {}
	if type(cm) ~= "table" or cm.twkit_svchunk then return false end
	local prefix = opts.prefix or "twk_sv_"
	local limit = opts.chunk or M.DEFAULT_CHUNK
	local note = { said = false, log = opts.log }
	local function say(msg)
		if type(opts.log) == "function" then pcall(opts.log, "svchunk: " .. msg) end
	end
	local save0, load0 = cm.save_value, cm.load_value
	cm.twkit_svchunk = M.VERSION

	cm.save_value = function(self, name, value, context)
		if name ~= "saved_values" or type(self.saved_values) ~= "table" then
			return save0(self, name, value, context)
		end
		local chunks, cnt, skipped = M.split(self.saved_values, limit)
		if #skipped > 0 and not note.skip_said then
			note.skip_said = true
			say("skipped unstorable saved value(s): " .. table.concat(skipped, ", ", 1, math.min(#skipped, 5)))
		end
		local oldn = load0(self, prefix .. "n", 0, context)
		for i = 1, #chunks do save0(self, prefix .. i, chunks[i], context) end
		if type(oldn) == "number" and oldn > #chunks and oldn < 10000 then
			for i = #chunks + 1, oldn do save0(self, prefix .. i, "", context) end
		end
		save0(self, prefix .. "n", #chunks, context)
		save0(self, prefix .. "cnt", cnt, context)
		-- Keep the vanilla slot readable by a game without this module while the data still fits.
		if type(value) == "string" and string.len(value) <= limit then
			return save0(self, name, value, context)
		end
		return save0(self, name, chunks[1] or "", context)
	end

	cm.load_value = function(self, name, default, context)
		if name ~= "saved_values" then return load0(self, name, default, context) end
		local n = load0(self, prefix .. "n", 0, context)
		if type(n) ~= "number" or n < 1 then return load0(self, name, default, context) end
		if type(self.saved_values) ~= "table" then self.saved_values = {} end
		local chunks = {}
		for i = 1, n do chunks[i] = load0(self, prefix .. i, "", context) end
		local want = load0(self, prefix .. "cnt", -1, context)
		local total, ok = M.restore(self.saved_values, chunks, want, note)
		if ok then say("loaded " .. n .. " chunk(s), " .. total .. " values") end
		return "" -- everything is in place; the vanilla parser gets nothing to do
	end
	return true
end

TWKIT_SVCHUNK = M
return M
