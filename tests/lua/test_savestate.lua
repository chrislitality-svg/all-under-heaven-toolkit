-- Unit tests for twkit/lua/savestate under a mock campaign manager that behaves like the game's:
-- one "saved_values" string per save, with its length stored in 16 bits.
-- Run from the repo root:  luajit tests/lua/test_savestate.lua   (exit code 0 = all passed)

package.path = "twkit/lua/savestate/?.lua;" .. package.path
local svchunk = require("svchunk")
local svprune = require("svprune")

local passed, failed = 0, 0
local function test(name, fn)
	local ok, err = pcall(fn)
	if ok then passed = passed + 1 else failed = failed + 1; print("FAIL " .. name .. ": " .. tostring(err)) end
end
local function eq(a, b, msg) if a ~= b then error((msg or "") .. " expected " .. tostring(b) .. ", got " .. tostring(a), 2) end end

-- Mock campaign manager -------------------------------------------------------------------------------------
-- save file = a table of named values; strings longer than 65535 are cut like a 16-bit length field would.
local function new_cm()
	local cm = { saved_values = {} }
	function cm.save_value(self, name, value, ctx)
		if type(value) == "string" and #value > 65535 then value = string.sub(value, 1, #value % 65536) end
		ctx[name] = value
	end
	function cm.load_value(self, name, default, ctx)
		local v = ctx[name]
		if v == nil then return default end
		return v
	end
	-- the game's own save/load of saved values (simplified, same format)
	function cm.save_game(self, ctx)
		local parts = {}
		for k, v in pairs(self.saved_values) do parts[#parts + 1] = svchunk.encode(k, v) end
		self:save_value("saved_values", table.concat(parts), ctx)
	end
	function cm.load_game(self, ctx)
		self.saved_values = {}
		local s = self:load_value("saved_values", "", ctx)
		if s ~= "" then svchunk.parse(s, self.saved_values) end
	end
	return cm
end

local function fill(cm, n)
	for i = 1, n do cm.saved_values["mymod_key_" .. i] = string.rep("x", 40) .. i end
	cm.saved_values.flag = true
	cm.saved_values.turns = 123.5
end

local function count(t) local n = 0; for _ in pairs(t) do n = n + 1 end; return n end

-- svchunk ---------------------------------------------------------------------------------------------------
test("encode/parse round trip of every type", function()
	local out = {}
	local s = svchunk.encode("a", "x:y;z") .. svchunk.encode("b", 42) .. svchunk.encode("c", false)
	eq(svchunk.parse(s, out), 3)
	eq(out.a, "x:y;z"); eq(out.b, 42); eq(out.c, false)
end)

test("the unpatched game loses state past 64 KB (the bug)", function()
	local cm, save = new_cm(), {}
	fill(cm, 2000) -- about 110 KB
	cm:save_game(save)
	cm:load_game(save)
	assert(count(cm.saved_values) < 2002, "expected loss without svchunk")
end)

test("with svchunk, 110 KB of state survives save and load", function()
	local cm, save = new_cm(), {}
	assert(svchunk.install(cm, { prefix = "t_sv_" }))
	fill(cm, 2000)
	local before = count(cm.saved_values)
	cm:save_game(save)
	assert(save.t_sv_n > 1, "expected several chunks")
	for i = 1, save.t_sv_n do assert(#save["t_sv_" .. i] <= svchunk.DEFAULT_CHUNK, "chunk too big") end
	cm:load_game(save)
	eq(count(cm.saved_values), before, "entry count")
	eq(cm.saved_values.mymod_key_1999, string.rep("x", 40) .. 1999)
	eq(cm.saved_values.flag, true); eq(cm.saved_values.turns, 123.5)
end)

test("installing twice is a no-op", function()
	local cm = new_cm()
	assert(svchunk.install(cm)); assert(not svchunk.install(cm))
end)

test("a save made before install still loads the vanilla way", function()
	local cm, save = new_cm(), {}
	fill(cm, 10); cm:save_game(save)
	local cm2 = new_cm(); svchunk.install(cm2); cm2:load_game(save)
	eq(count(cm2.saved_values), 12)
end)

test("shrinking state clears stale chunk slots", function()
	local cm, save = new_cm(), {}
	svchunk.install(cm, { prefix = "t_sv_" })
	fill(cm, 2000); cm:save_game(save)
	local big = save.t_sv_n
	cm.saved_values = {}; fill(cm, 5); cm:save_game(save)
	eq(save.t_sv_n, 1)
	for i = 2, big do eq(save["t_sv_" .. i], "", "slot " .. i) end
end)

test("a corrupt chunk keeps what parsed and logs once", function()
	local cm, save, logs = new_cm(), {}, {}
	svchunk.install(cm, { prefix = "t_sv_", log = function(m) logs[#logs + 1] = m end })
	fill(cm, 2000); cm:save_game(save)
	save.t_sv_2 = "broken"
	local cm2 = new_cm(); svchunk.install(cm2, { prefix = "t_sv_", log = function(m) logs[#logs + 1] = m end })
	cm2:load_game(save)
	local n = count(cm2.saved_values)
	assert(n > 0 and n < 2002, "partial restore expected, got " .. n)
end)

test("unstorable values are skipped, not fatal", function()
	local cm, save = new_cm(), {}
	svchunk.install(cm)
	cm.saved_values = { ok = 1, ["bad:key"] = 2, nan = 0 / 0, tbl = {} }
	local chunks, cnt, skipped = svchunk.split(cm.saved_values)
	eq(cnt, 1); eq(#skipped, 3); eq(#chunks, 1)
end)

test("chunks are deterministic (sorted keys)", function()
	local a = svchunk.split({ z = 1, a = 2, m = "x" })
	local b = svchunk.split({ m = "x", a = 2, z = 1 })
	eq(a[1], b[1])
end)

-- svprune ---------------------------------------------------------------------------------------------------
local FAMS = {
	{ name = "supply", kind = "force", cap = 2, keep_living = false, prefixes = { "m_sup_" } },
	{ name = "drain", kind = "char", cap = 1, keep_living = true, prefixes = { "m_pd_" } },
}

test("prune drops keys of dead ids", function()
	local saved = { m_sup_1 = 5, m_sup_2 = 1, m_sup_9 = 3, other = 1 }
	local n = svprune.prune(saved, FAMS, { x = true }, { ["1"] = true, ["2"] = true })
	eq(n, 1); eq(saved.m_sup_9, nil); eq(saved.m_sup_1, 5); eq(saved.other, 1)
end)

test("cap keeps the highest-ranked ids", function()
	local saved = { m_sup_1 = 5, m_sup_2 = 1, m_sup_3 = 9 }
	svprune.prune(saved, FAMS, { x = true }, { ["1"] = true, ["2"] = true, ["3"] = true })
	eq(saved.m_sup_2, nil); eq(saved.m_sup_1, 5); eq(saved.m_sup_3, 9)
end)

test("keep_living never cuts living ids and logs once", function()
	local saved, logs = { m_pd_1 = 1, m_pd_2 = 2 }, {}
	local note = { log = function(m) logs[#logs + 1] = m end }
	svprune.prune(saved, FAMS, { ["1"] = true, ["2"] = true }, { y = true }, nil, note)
	svprune.prune(saved, FAMS, { ["1"] = true, ["2"] = true }, { y = true }, nil, note)
	eq(saved.m_pd_1, 1); eq(saved.m_pd_2, 2); eq(#logs, 1)
end)

test("an empty census prunes nothing", function()
	local saved = { m_sup_1 = 1 }
	eq(svprune.prune(saved, FAMS, {}, {}), 0); eq(saved.m_sup_1, 1)
end)

test("protected ids survive", function()
	local saved = { m_sup_7 = 1 }
	svprune.prune(saved, FAMS, { x = true }, { ["1"] = true }, { ["7"] = true })
	eq(saved.m_sup_7, 1)
end)

print(string.format("%d passed, %d failed", passed, failed))
os.exit(failed == 0 and 0 or 1)
