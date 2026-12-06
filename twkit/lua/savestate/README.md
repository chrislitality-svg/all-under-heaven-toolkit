# twkit savestate: campaign state that survives long campaigns

Two small Lua 5.1 modules for Total War campaign scripts. Both are pure Lua, need no game patch, and are
tested in CI under LuaJIT with a mock campaign manager (`tests/lua/test_savestate.lua`).

| Module | Fixes | Install once from |
|---|---|---|
| `svchunk.lua` | Every scripted mechanic silently resets on load once the saved-values string passes ~64 KB | script load time, before `LoadingGame` |
| `svprune.lua` | Per-character / per-army keys pile up forever because dead ids are never cleaned | your first-tick callback |

## The bug svchunk fixes

`cm:set_saved_value(key, value)` does not write `key` into the save. It puts the pair into one table,
`cm.saved_values`, and when the game saves, the campaign manager serialises the whole table into **one
string** stored under the name `saved_values`. The save stores that string's length in 16 bits.

```
key:type:length:value;key:type:length:value;...      (one string, length kept in 16 bits)
```

While a mod is small nothing happens. Then a long campaign crosses 65,535 bytes: the length wraps, the
parser reads garbage, and every scripted mechanic starts from zero. No error, no log line. Players only
notice that "the mod stopped working after turn 120".

svchunk splits the table into chunks of at most 30,000 bytes, each stored under its own name, and puts
them back together on load:

```
saved_values   -> the full string while it fits in one chunk (old builds can still read it), else chunk 1
twk_sv_1..n    -> chunks, whole entries only, keys in sorted order (deterministic saves)
twk_sv_n       -> chunk count
twk_sv_cnt     -> entry count, checked on load
```

Design choices worth copying into any save-format change:

- **Old saves keep loading.** A save without `twk_sv_n` loads the vanilla way.
- **Partial damage stays partial.** Each chunk parses into a scratch table; a corrupt chunk keeps what
  parsed and logs once, instead of throwing away everything.
- **Never crash the load.** Unstorable values (tables, NaN, keys with `:`) are skipped and logged once.
- **Shrinking state clears stale slots**, so an old chunk 7 never comes back after state got smaller.

## Usage

```lua
local svchunk = require("svchunk")   -- or bundle the file, see ../bundle.py
svchunk.install(cm, { prefix = "mymod_sv_", log = function(m) out(m) end })

local svprune = require("svprune")
cm:add_first_tick_callback(function()
    svprune.install(cm, {
        families = {
            -- every key "mymod_supply_<force cqi>" belongs to an army
            { name = "supply", kind = "force", cap = 400, keep_living = true,  prefixes = { "mymod_supply_" } },
            -- per-character battle counters; old ones may be cut
            { name = "battles", kind = "char", cap = 120, keep_living = false, prefixes = { "mymod_bat_" } },
        },
        log = function(m) out(m) end,
    })
end)
```

Pick a unique `prefix` per mod. Two mods that both install svchunk with the same prefix would overwrite
each other's chunks; installing twice in one mod is a no-op.

## svprune rules

Once per human turn it takes a census of living characters and military forces, then per family:

1. drops every key whose id is no longer in the world;
2. if more than `cap` ids remain, keeps the highest-ranked ones (largest numeric value stored under that id);
   with `keep_living = true` living ids are never cut, the overflow is logged once instead;
3. an **empty census never means "everyone died"**: if the world walk fails, nothing is pruned.

Rule 3 is the one people forget. A census taken at the wrong moment (or broken by a game update) would
otherwise wipe every key in one turn.

## Test it yourself

```bash
luajit tests/lua/test_savestate.lua
```

The mock campaign manager cuts strings the way a 16-bit length field does, so the suite first reproduces
the bug ("the unpatched game loses state past 64 KB"), then shows 110 KB of state surviving with svchunk.

## Where this came from

Found in the All Under Heaven mod. In one test campaign the saved-values length field read 56,880 at turn 44
(complete, 1,378 values) and 5,927 at turn 76: the string had wrapped past 65,536 and only the tail was left.
Every mechanic re-initialised on load without an error. With svchunk, an in-game test padded to 103 KB came
back with all values across two reloads (log: "loaded 4 chunks"). Verified on Total War: ATTILA only. Other
titles built on the same campaign-manager script layer may share the design; run the test above against your
own title's behaviour before relying on the exact limit.
