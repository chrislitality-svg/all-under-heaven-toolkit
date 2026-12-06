# twkit.lua: campaign Lua for Total War mods

| Piece | What it is for |
|---|---|
| [`savestate/`](savestate) | Keep scripted state past the ~64 KB saved-values limit (`svchunk.lua`), and stop per-character keys from piling up (`svprune.lua`). Pure Lua 5.1, tested under LuaJIT. |
| [`bundle.py`](bundle.py) | Pack several mechanics into one script block where each loads in its own `loadstring` + `pcall`, with feature switches that are byte-identical when off. |
| [`lint.py`](lint.py) | Static checks for the engine pitfalls in handbook chapter 03 (below). |

A typical setup: write each mechanic as its own file, run `lint.py` over them, bundle them with
`bundle.py` (svchunk first in the manifest, so state is safe before anything else runs), and run the
bundle in a mock campaign manager before you spend a game launch. See
[handbook chapter 03](../../docs/handbook/03-campaign-scripting.md).

---

# twkit.lua.lint

Static checks for Total War campaign Lua (Lua 5.1: Rome II, ATTILA, Thrones of Britannia, Warhammer, Three Kingdoms).
It reads source text only. It never runs Lua and never edits files. Standard library only, Python 3.10+.

```bash
python -m twkit.lua.lint path/to/script/ more.lua            # print findings, exit 1 on any "error"
python -m twkit.lua.lint script/ --csv lint.csv              # also write a CSV (file,line,rule,severity,snippet)
python -m twkit.lua.lint script/ --rules nil_call,find_plain # run only these rules
python -m twkit.lua.lint script/ --fail-on warning           # stricter gate (error|warning|info|never)
python -m twkit.lua.lint script/ --config lint.toml          # project names, limits, severities
```

Directories are searched for `*.lua`; files named on the command line are read whatever their extension.
Long strings passed to `loadstring()` are linted as Lua too, with file line numbers.

## Rules

| Rule | Default | What it flags |
|---|---|---|
| `global_assign` | warning | assignment to a name that is not `local` (all campaign scripts share one Lua state) |
| `nil_call` | warning | `get_faction(x):name()` and similar chains on getters that may return nothing; a `local` from such a getter used as `x:method` before an `if` |
| `listener_no_pcall` | warning | `add_listener` callback or function condition without `pcall`/`xpcall` or a wrapper that calls it |
| `duplicate_listener` | warning | the same literal listener name registered twice across the scanned files |
| `unbounded_saved_key` | error | saved-value key built from a cqi, command-queue index or turn number (the save grows forever) |
| `saved_concat_growth` | error | `set_saved_value(k, get_saved_value(k) .. x)`: a saved string that grows every run |
| `missing_api` | error | calls to methods that do not exist in the target build (default list is for ATTILA) |
| `long_string` | error | a string literal over 60000 characters |
| `find_plain` | error | 4-argument `string.find(s, p, init, true)` or `s:find(p, init, true)`; wrong results in ATTILA's Lua |

The module docstring explains why each rule matters in the engine and what the checker cannot see.

## Config

TOML needs Python 3.11+; JSON works everywhere. Lists replace the defaults.

```toml
nil_funcs = ["get_faction", "faction_by_key", "region_by_key", "character", "military_force"]
missing_api = ["remove_unit_from_character", "force_remove_trait"]
guard_funcs = ["pcall", "xpcall", "my_safe_call"]   # wrappers defined in other files
long_string_limit = 60000
rules = ["global_assign", "nil_call", "listener_no_pcall", "find_plain"]

[severity]
global_assign = "info"
```

Other keys: `nil_assign_funcs`, `saved_key_funcs`, `saved_payload_funcs`, `saved_read_funcs`, `unbounded_names`,
`listener_funcs`, `loadstring_funcs`.

## From Python

```python
from twkit.lua.lint import LintConfig, lint_source, lint_files

for f in lint_source(open("script.lua").read(), "script.lua"):
    print(f.path, f.line, f.rule, f.severity, f.message)
```
